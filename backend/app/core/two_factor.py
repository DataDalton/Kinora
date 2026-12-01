"""
Two-factor authentication utilities for TOTP and WebAuthn
"""

import pyotp
import secrets
import hashlib
import hmac
import json
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
import io
import base64

import asyncpg

from app.core.clock import utcNow

# Digits in an authenticator code.
TOTP_CODE_LENGTH = 6
# Hex characters in a backup code. Each code is this many characters of uppercase hex.
BACKUP_CODE_LENGTH = 8
# Backup codes generated when TOTP is set up.
BACKUP_CODE_COUNT = 10
# How long the second step of a sign-in stays open after the password was accepted.
LOGIN_SESSION_TTL = timedelta(minutes=5)
# Wrong codes or security key answers allowed before the sign-in has to start over.
LOGIN_SESSION_MAX_ATTEMPTS = 5
# app_settings category and key prefix of a pending second step, one row per user.
LOGIN_SESSION_CATEGORY = "2fa_challenge"
LOGIN_SESSION_KEY_PREFIX = "2fa_challenge_"


def generate_totp_secret() -> str:
    """
    Generate a random TOTP secret
    """
    return pyotp.random_base32()


def generate_totp_uri(secret: str, username: str, issuer: str = "Kinora") -> str:
    """
    Generate TOTP provisioning URI for QR code
    """
    totp = pyotp.TOTP(secret, digits=TOTP_CODE_LENGTH)
    return totp.provisioning_uri(name=username, issuer_name=issuer)


def verify_totp_code(secret: str, code: str) -> bool:
    """
    Verify a TOTP code against the secret
    """
    totp = pyotp.TOTP(secret, digits=TOTP_CODE_LENGTH)
    return totp.verify(code, valid_window=1)


def generate_backup_codes(count: int = BACKUP_CODE_COUNT) -> List[str]:
    """
    Generate backup recovery codes of BACKUP_CODE_LENGTH uppercase hex characters
    """
    return [secrets.token_hex(BACKUP_CODE_LENGTH // 2).upper() for _ in range(count)]


async def saveTotpSetup(conn: asyncpg.Connection, userId: int, secret: str, backupCodes: List[str]) -> None:
    """
    Store a new, not yet enabled TOTP secret and its backup codes for a user, replacing any
    earlier setup. The codes are stored as a jsonb array.
    """
    await conn.execute(
        """
        INSERT INTO user_totp (user_id, secret, enabled, backup_codes, verified_at)
        VALUES ($1, $2, FALSE, $3, NULL)
        ON CONFLICT (user_id) DO UPDATE
        SET secret = EXCLUDED.secret, enabled = FALSE, backup_codes = EXCLUDED.backup_codes, verified_at = NULL
        """,
        userId,
        secret,
        backupCodes,
    )


def storedBackupCodes(value) -> List[str]:
    """The backup codes of a user_totp row, stored as a jsonb array."""
    return list(value or [])


def normalizeCode(code: str) -> str:
    """Code as typed with spaces and dashes removed and letters uppercased."""
    return "".join(ch for ch in code if ch not in " -").upper()


async def verifyTotpOrBackupCode(conn: asyncpg.Connection, userId: int, code: str, consumeBackupCode: bool) -> bool:
    """
    True when the code is the user's current authenticator code or one of their unused backup
    codes. A matched backup code is removed when consumeBackupCode is set. A user without
    enabled TOTP never matches.
    """
    totpRow = await conn.fetchrow("SELECT secret, enabled, backup_codes FROM user_totp WHERE user_id = $1", userId)
    if not totpRow or not totpRow["enabled"]:
        return False

    normalized = normalizeCode(code)
    if len(normalized) == TOTP_CODE_LENGTH and normalized.isdigit():
        if verify_totp_code(totpRow["secret"], normalized):
            return True

    backupCodes = storedBackupCodes(totpRow["backup_codes"])
    if normalized not in backupCodes:
        return False
    if consumeBackupCode:
        backupCodes.remove(normalized)
        await conn.execute("UPDATE user_totp SET backup_codes = $1 WHERE user_id = $2", backupCodes, userId)
    return True


# Sign-in sessions between the password step and the second factor


class LoginSessionError(Exception):
    """The second sign-in step cannot go on. The message is shown to the user."""


def loginSessionKey(userId: int) -> str:
    return f"{LOGIN_SESSION_KEY_PREFIX}{userId}"


def hashLoginToken(token: str) -> str:
    """SHA-256 of a sign-in session token. Only the hash is stored."""
    return hashlib.sha256(token.encode()).hexdigest()


async def createLoginSession(conn: asyncpg.Connection, userId: int, webauthnChallenge: Optional[str] = None) -> str:
    """
    Open the second sign-in step for a user whose password was accepted, replacing any earlier
    one, and return the random token the client sends back with the code. webauthnChallenge is
    the base64url challenge of the security key options handed out with it.
    """
    token = secrets.token_urlsafe(32)
    session = {
        "tokenHash": hashLoginToken(token),
        "expiresAt": (utcNow() + LOGIN_SESSION_TTL).isoformat(),
        "attempts": 0,
        "webauthnChallenge": webauthnChallenge,
    }
    await conn.execute(
        """
        INSERT INTO app_settings (key, value, value_type, category, is_encrypted)
        VALUES ($1, $2, 'json', $3, FALSE)
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()
        """,
        loginSessionKey(userId),
        json.dumps(session),
        LOGIN_SESSION_CATEGORY,
    )
    return token


async def openLoginSession(conn: asyncpg.Connection, userId: int, token: str) -> Dict[str, Any]:
    """
    The pending second step for a user, locked for update, when token matches it. Must run
    inside a transaction. Raises LoginSessionError when there is none, it expired, or the token
    does not match. An expired session is deleted.
    """
    value = await conn.fetchval("SELECT value FROM app_settings WHERE key = $1 FOR UPDATE", loginSessionKey(userId))
    if not value:
        raise LoginSessionError("No pending sign-in. Please sign in again.")
    try:
        session = json.loads(value)
        expiresAt = datetime.fromisoformat(session["expiresAt"])
    except ValueError, KeyError, TypeError:
        await deleteLoginSession(conn, userId)
        raise LoginSessionError("No pending sign-in. Please sign in again.")
    if expiresAt <= utcNow():
        await deleteLoginSession(conn, userId)
        raise LoginSessionError("The sign-in expired. Please sign in again.")
    if not hmac.compare_digest(session.get("tokenHash") or "", hashLoginToken(token or "")):
        raise LoginSessionError("No pending sign-in. Please sign in again.")
    return session


async def recordFailedAttempt(conn: asyncpg.Connection, userId: int, session: Dict[str, Any]) -> int:
    """
    Count a wrong code against the pending sign-in and return the attempts left. The session is
    deleted once none are left.
    """
    attempts = int(session.get("attempts") or 0) + 1
    remaining = LOGIN_SESSION_MAX_ATTEMPTS - attempts
    if remaining <= 0:
        await deleteLoginSession(conn, userId)
        return 0
    session["attempts"] = attempts
    await conn.execute(
        "UPDATE app_settings SET value = $2, updated_at = NOW() WHERE key = $1",
        loginSessionKey(userId),
        json.dumps(session),
    )
    return remaining


async def deleteLoginSession(conn: asyncpg.Connection, userId: int) -> None:
    await conn.execute("DELETE FROM app_settings WHERE key = $1", loginSessionKey(userId))


def generate_qr_code_data_url(uri: str) -> str:
    """
    Generate QR code as data URL for frontend display
    """
    try:
        import qrcode

        qr = qrcode.QRCode(
            version=1,
            error_correction=qrcode.constants.ERROR_CORRECT_L,
            box_size=10,
            border=4,
        )
        qr.add_data(uri)
        qr.make(fit=True)

        img = qr.make_image(fill_color="black", back_color="white")

        buffer = io.BytesIO()
        img.save(buffer, format="PNG")
        buffer.seek(0)

        img_data = base64.b64encode(buffer.getvalue()).decode()
        return f"data:image/png;base64,{img_data}"
    except Exception as e:
        return None
