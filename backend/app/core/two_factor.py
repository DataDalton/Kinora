"""
Two-factor authentication utilities for TOTP and WebAuthn
"""

import pyotp
import secrets
from typing import List, Optional
import io
import base64

import asyncpg

# Digits in an authenticator code.
TOTP_CODE_LENGTH = 6
# Hex characters in a backup code. Each code is this many characters of uppercase hex.
BACKUP_CODE_LENGTH = 8
# Backup codes generated when TOTP is set up.
BACKUP_CODE_COUNT = 10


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
