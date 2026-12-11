"""
Sign-in of a TV or another keyboardless browser by approval from a signed-in phone.

The TV starts a link and gets a long random device code, which it keeps to itself, and a
short user code, which it shows on screen with a QR code of the /link page. Only the SHA-256
of the device code is stored. A signed-in account opens the link by its user code and
approves it for one of its profiles, or denies it. Approval creates the TV's sign-in session
right away, so it shows in the account's signed-in devices and can be signed out from there.
The TV polls with its device code and receives tokens for that session once, after which the
link is marked used.

A TV that starts a link over a local network address sends the SHA-256 fingerprint of the root
certificate its connection was verified against. When it differs from the server's own root
certificate (see app.core.lan_tls), something between the TV and the server answered with another
certificate, so approval is refused and the TV's poll answers certificate_mismatch.

Rate limits live in Dragonfly as fixed windows. Starting links and polling are limited per
client address, polling is limited per device code to one request per poll interval, and
user codes that match nothing count as failures against the account from that address.
When Dragonfly cannot be reached no limit applies.
"""

import hashlib
import logging
import re
import secrets
from datetime import timedelta
from typing import Any, Dict, Optional, Tuple

import asyncpg

from app.core.cache import getCacheClient
from app.core.login_limits import KEY_PREFIX as LOGIN_KEY_PREFIX
from app.core.login_limits import addressPart
from app.core.sessions import createSession, describeUserAgent, revokeSessions

logger = logging.getLogger(__name__)

# How long a link can be approved and picked up after it was started.
LINK_TTL = timedelta(minutes=10)
# Seconds the TV waits between two polls.
POLL_INTERVAL_SECONDS = 5
# Characters of a user code. Vowels and characters that read alike are left out, which are
# 0, O, 1, I, L, 5, S, Z and B. The 2 and 8 stay since Z and B are gone.
USER_CODE_ALPHABET = "CDFGHJKMNPQRTVWXY2346789"
USER_CODE_LENGTH = 8
DEVICE_NAME_MAX_LENGTH = 200

STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_DENIED = "denied"
STATUS_USED = "used"
# A poll answer for a link whose reported root certificate is not the server's.
STATUS_CERTIFICATE_MISMATCH = "certificate_mismatch"

CERTIFICATE_REFUSAL = (
    "This TV reached the server with a certificate that is not the server's, so someone on the network "
    "may be intercepting it. Check the TV's network, then start again on the TV."
)

LIMIT_PREFIX = "kinora:device-link"
# Links one client address may start inside START_WINDOW_SECONDS.
START_LIMIT = 30
START_WINDOW_SECONDS = 10 * 60
# Polls one client address may send inside POLL_WINDOW_SECONDS, across every link.
POLL_ADDRESS_LIMIT = 120
POLL_WINDOW_SECONDS = 60
# User codes matching no open link allowed for one account from one address inside the login lockout window.
WRONG_CODE_LIMIT = 10

# Session kind of a sign-in made through a device link.
SESSION_KIND = "tv"

# Device markers in User-Agent headers of TV browsers, checked in order, with the name shown.
_TV_MARKERS = [
    (re.compile(r"AFT[A-Z]"), "Fire TV"),
    (re.compile(r"Tizen|SMART-TV|SmartTV.*Samsung", re.I), "Samsung TV"),
    (re.compile(r"Web0S|webOS|NetCast", re.I), "LG TV"),
    (re.compile(r"BRAVIA", re.I), "Sony TV"),
    (re.compile(r"Roku", re.I), "Roku"),
    (re.compile(r"CrKey"), "Chromecast"),
    (re.compile(r"GoogleTV|Android TV|AndroidTV|\bTV\b.*Android|Android.*\bTV\b", re.I), "Android TV"),
    (re.compile(r"AppleTV|tvOS", re.I), "Apple TV"),
    (re.compile(r"Xbox", re.I), "Xbox"),
    (re.compile(r"PlayStation", re.I), "PlayStation"),
    (re.compile(r"SmartTV|Smart TV|HbbTV", re.I), "Smart TV"),
]


class DeviceLinkError(Exception):
    """A link cannot be opened or decided. status is the HTTP status, the message is shown to the user."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def hashDeviceCode(deviceCode: str) -> str:
    """SHA-256 of a device code. Only the hash is stored."""
    return hashlib.sha256((deviceCode or "").encode()).hexdigest()


def newUserCode() -> str:
    return "".join(secrets.choice(USER_CODE_ALPHABET) for _ in range(USER_CODE_LENGTH))


def normalizeUserCode(value: Optional[str]) -> Optional[str]:
    """The user code as stored, from text typed with any case, spaces or dashes. None when it cannot be one."""
    cleaned = "".join(ch for ch in (value or "") if ch not in " -").upper()
    if len(cleaned) != USER_CODE_LENGTH or any(ch not in USER_CODE_ALPHABET for ch in cleaned):
        return None
    return cleaned


def formatUserCode(userCode: str) -> str:
    """The user code split in two halves with a dash, as the TV shows it."""
    half = len(userCode) // 2
    return f"{userCode[:half]}-{userCode[half:]}"


def deviceNameFor(requested: Optional[str], userAgent: Optional[str]) -> str:
    """
    The name the link and its session carry. A name sent by the device wins, then a TV named
    from its User-Agent, then the browser and device read from it, such as Chrome on Windows computer.
    """
    name = " ".join((requested or "").split())[:DEVICE_NAME_MAX_LENGTH]
    if name:
        return name
    agent = userAgent or ""
    for pattern, tvName in _TV_MARKERS:
        if pattern.search(agent):
            return tvName
    described = describeUserAgent(agent)
    if described["browser"].startswith("Unknown"):
        return described["deviceName"]
    return f"{described['browser']} on {described['deviceName']}"


# Rate limits


async def takeWindowSlot(key: str, limit: int, windowSeconds: int) -> int:
    """
    Count one request against a fixed window counter. Returns 0 when the request fits, else the
    seconds until the window ends.
    """
    try:
        client = await getCacheClient()
        if client is None:
            return 0
        count = await client.incr(key)
        if count == 1 or await client.ttl(key) < 0:
            await client.expire(key, windowSeconds)
        if count <= limit:
            return 0
        return max(1, int(await client.ttl(key)))
    except Exception as e:
        logger.warning(f"Could not read the device sign-in limit {key}. {e}")
        return 0


def startLimitKey(address: Optional[str]) -> str:
    return f"{LIMIT_PREFIX}:start:{addressPart(address)}"


def pollAddressKey(address: Optional[str]) -> str:
    return f"{LIMIT_PREFIX}:poll:{addressPart(address)}"


def pollCodeKey(codeHash: str) -> str:
    return f"{LIMIT_PREFIX}:poll-code:{codeHash}"


def wrongCodeCounters(userId: int, address: Optional[str]) -> list[Tuple[str, int]]:
    """The login_limits counter for user codes matching no open link, per account and address."""
    return [(f"{LOGIN_KEY_PREFIX}:device-code:{userId}:{addressPart(address)}", WRONG_CODE_LIMIT)]


async def pollTooSoon(codeHash: str) -> bool:
    """
    True when the link was polled less than a poll interval ago. A poll that is on time takes the
    slot for the next interval, so parallel polls cannot share one.
    """
    try:
        client = await getCacheClient()
        if client is None:
            return False
        # A little under the interval, so a TV polling on schedule never lands just before the slot frees.
        slotMs = POLL_INTERVAL_SECONDS * 1000 - 500
        return not await client.set(pollCodeKey(codeHash), "1", px=slotMs, nx=True)
    except Exception as e:
        logger.warning(f"Could not read the device sign-in poll slot. {e}")
        return False


# Links


async def pruneExpiredLinks(conn: asyncpg.Connection) -> None:
    """
    Delete links whose time ran out. A session created by an approval the TV never picked up is
    revoked with its link, so it leaves the signed-in devices list.
    """
    rows = await conn.fetch(
        "DELETE FROM device_links WHERE expires_at < NOW() RETURNING status, session_id",
    )
    unused = [str(row["session_id"]) for row in rows if row["status"] == STATUS_APPROVED and row["session_id"]]
    if unused:
        await revokeSessions(conn, unused)


def normalizeFingerprint(value: Optional[str]) -> Optional[str]:
    """A SHA-256 fingerprint as lowercase hex, from text with any case, colons or spaces. None when it is not one."""
    cleaned = "".join(ch for ch in (value or "") if ch not in ": ").lower()
    if len(cleaned) != 64 or any(ch not in "0123456789abcdef" for ch in cleaned):
        return None
    return cleaned


async def certificateRefusal(reportedSha256: Optional[str]) -> Optional[str]:
    """
    CERTIFICATE_REFUSAL when a link carries a reported fingerprint that is not the server's root
    certificate, or when the server cannot read its own root certificate to compare. None for a
    link without one.
    """
    if not reportedSha256:
        return None
    from app.core.lan_tls import rootCertificate

    root = await rootCertificate()
    if root is None or root.sha256 != reportedSha256:
        return CERTIFICATE_REFUSAL
    return None


async def startLink(
    conn: asyncpg.Connection,
    deviceName: Optional[str],
    userAgent: Optional[str],
    ipAddress: Optional[str],
    tlsRootSha256: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Open a new link and return its device code, user code and lifetime in seconds. tlsRootSha256
    is the root certificate fingerprint the TV reported, kept for the check at approval and pickup.
    """
    await pruneExpiredLinks(conn)
    agent = (userAgent or "")[:1000] or None
    name = deviceNameFor(deviceName, agent)
    deviceCode = secrets.token_urlsafe(32)
    codeHash = hashDeviceCode(deviceCode)
    for _ in range(10):
        userCode = newUserCode()
        inserted = await conn.fetchval(
            """
            INSERT INTO device_links (code_hash, user_code, device_name, user_agent, ip_address, expires_at, tls_root_sha256)
            VALUES ($1, $2, $3, $4, $5, NOW() + $6::interval, $7)
            ON CONFLICT (user_code) DO NOTHING
            RETURNING user_code
            """,
            codeHash,
            userCode,
            name,
            agent,
            ipAddress[:64] if ipAddress else None,
            LINK_TTL,
            tlsRootSha256,
        )
        if inserted:
            return {
                "deviceCode": deviceCode,
                "userCode": userCode,
                "deviceName": name,
                "expiresIn": int(LINK_TTL.total_seconds()),
                "interval": POLL_INTERVAL_SECONDS,
            }
    raise RuntimeError("no free user code for a device link")


def linkView(row: asyncpg.Record) -> Dict[str, Any]:
    """An open link as the approving phone sees it."""
    described = describeUserAgent(row["user_agent"])
    return {
        "userCode": row["user_code"],
        "deviceName": row["device_name"],
        "browser": described["browser"],
        "os": described["os"],
        "ipAddress": row["ip_address"],
        "createdAt": row["created_at"],
        "expiresAt": row["expires_at"],
    }


async def openLink(conn: asyncpg.Connection, userCode: str, forUpdate: bool = False) -> asyncpg.Record:
    """
    The pending, unexpired link with this user code. Raises DeviceLinkError 404 when there is
    none, and 409 when it was already approved, denied or used.
    """
    normalized = normalizeUserCode(userCode)
    if normalized is None:
        raise DeviceLinkError(404, "That code is not valid. Check the code on the TV and try again.")
    row = await conn.fetchrow(
        "SELECT *, expires_at <= NOW() AS expired FROM device_links WHERE user_code = $1"
        + (" FOR UPDATE" if forUpdate else ""),
        normalized,
    )
    if row is None or row["expired"]:
        raise DeviceLinkError(404, "That code is not valid or has expired. Check the code on the TV and try again.")
    if row["status"] != STATUS_PENDING:
        raise DeviceLinkError(409, "This code was already used. Start again on the TV for a new code.")
    return row


async def approveLink(
    conn: asyncpg.Connection, link: asyncpg.Record, userId: int, profileId: Optional[int]
) -> Dict[str, Any]:
    """
    Approve an open link for an account and optional profile. Creates the TV's session with kind
    tv, the link's device name and the chosen profile, and binds it to the link. The link must
    have been read with openLink(forUpdate=True) inside the same transaction.
    """
    sessionId = await createSession(conn, userId, link["user_agent"], link["ip_address"], kind=SESSION_KIND)
    await conn.execute(
        "UPDATE user_sessions SET device_name = $2, profile_id = $3 WHERE id = $1::uuid",
        sessionId,
        link["device_name"],
        profileId,
    )
    await conn.execute(
        """
        UPDATE device_links SET status = $2, user_id = $3, profile_id = $4, session_id = $5::uuid, decided_at = NOW()
        WHERE code_hash = $1
        """,
        link["code_hash"],
        STATUS_APPROVED,
        userId,
        profileId,
        sessionId,
    )
    return {"sessionId": sessionId, "deviceName": link["device_name"]}


async def denyLink(conn: asyncpg.Connection, link: asyncpg.Record, userId: int) -> None:
    await conn.execute(
        "UPDATE device_links SET status = $2, user_id = $3, decided_at = NOW() WHERE code_hash = $1",
        link["code_hash"],
        STATUS_DENIED,
        userId,
    )


async def takeLinkForPoll(conn: asyncpg.Connection, deviceCode: str) -> Dict[str, Any]:
    """
    The state of a link for the TV polling it, as {status} with status pending, denied or
    expired, or approved with userId, username and sessionId. An approved link is marked used in
    the same statement, so its tokens are handed out once. An approval whose session was signed
    out or whose account was disabled since reads as denied. A link whose reported root
    certificate is not the server's answers certificate_mismatch and is never handed out.
    """
    codeHash = hashDeviceCode(deviceCode)
    reported = await conn.fetchval(
        "SELECT tls_root_sha256 FROM device_links WHERE code_hash = $1 AND expires_at > NOW()", codeHash
    )
    if await certificateRefusal(reported):
        return {"status": STATUS_CERTIFICATE_MISMATCH}
    taken = await conn.fetchrow(
        """
        UPDATE device_links SET status = $2
        WHERE code_hash = $1 AND status = $3 AND expires_at > NOW()
        RETURNING user_id, session_id
        """,
        codeHash,
        STATUS_USED,
        STATUS_APPROVED,
    )
    if taken is not None:
        account = await conn.fetchrow(
            """
            SELECT u.username, u.is_active, s.revoked_at IS NULL AS session_open
            FROM users u JOIN user_sessions s ON s.user_id = u.id AND s.id = $2::uuid
            WHERE u.id = $1
            """,
            taken["user_id"],
            str(taken["session_id"]),
        )
        if account is None or not account["is_active"] or not account["session_open"]:
            return {"status": STATUS_DENIED}
        return {
            "status": STATUS_APPROVED,
            "userId": taken["user_id"],
            "username": account["username"],
            "sessionId": str(taken["session_id"]),
        }

    row = await conn.fetchrow(
        "SELECT status, expires_at <= NOW() AS expired FROM device_links WHERE code_hash = $1", codeHash
    )
    if row is None or row["expired"] or row["status"] == STATUS_USED:
        return {"status": "expired"}
    if row["status"] == STATUS_DENIED:
        return {"status": STATUS_DENIED}
    return {"status": STATUS_PENDING}
