"""
Licences and download links of device downloads.

A licence is a stream token (see app.core.stream_tokens) bound to the user, the viewer
profile, the device's sign-in session, the download and its file. Its exp claim says how
long the device may play the download without reaching the server, and its refreshAfter
claim when the device asks for a new one while online. The server answers a refresh only
while the session is active, the account can sign in, the download exists and the account
still holds the permissions to download and play it, so revoking the device session or
removing the permission ends the right to play at the device's next check.

A download link token lets the stream service send one download's file. It is short lived,
names the session so a revoked device is refused at once, and the stream service finds the
file through the source record the API writes beside it in Dragonfly.
"""

import json
import time
from typing import Any, Dict, Optional

from app.core.stream_tokens import signStreamToken, signStreamTokenUntil, verifyStreamToken

LICENCE_KIND = "offlineLicence"
DOWNLOAD_KIND = "offlineDownload"
# Seconds a licence plays without reaching the server.
LICENCE_SECONDS = 14 * 24 * 3600
# Seconds after which an online device asks for a new licence.
REFRESH_AFTER_SECONDS = 24 * 3600
# Seconds a download link and its source record stay valid.
DOWNLOAD_TOKEN_SECONDS = 2 * 3600

SOURCE_PREFIX = "offline:source:"


class LicenceError(Exception):
    """A licence or download token that is malformed, forged or of another kind."""


def sourceKey(downloadId: int) -> str:
    return f"{SOURCE_PREFIX}{int(downloadId)}"


def signLicence(download: Dict[str, Any], now: Optional[float] = None) -> str:
    """A licence for a device_downloads row."""
    issued = int(now if now is not None else time.time())
    claims = {
        "kind": LICENCE_KIND,
        "u": int(download["user_id"]),
        "p": int(download["profile_id"]),
        "s": str(download["user_session_id"]),
        "d": int(download["id"]),
        "f": int(download["media_file_id"]),
        "mt": download["media_type"],
        "mi": int(download["media_id"]),
        "iat": issued,
        "refreshAfter": issued + REFRESH_AFTER_SECONDS,
    }
    return signStreamTokenUntil(claims, issued + LICENCE_SECONDS)


def readLicence(token: Optional[str]) -> Dict[str, Any]:
    """
    The claims of a licence with a valid signature, expired or not, since an expired licence
    is renewed while its session stays active. Raises LicenceError otherwise.
    """
    try:
        claims = verifyStreamToken(token, allowExpired=True)
    except Exception as error:
        raise LicenceError(str(error))
    if claims.get("kind") != LICENCE_KIND or not isinstance(claims.get("d"), int):
        raise LicenceError("This is not a download licence.")
    return claims


def signDownloadToken(download: Dict[str, Any]) -> str:
    claims = {
        "kind": DOWNLOAD_KIND,
        "u": int(download["user_id"]),
        "s": str(download["user_session_id"]),
        "d": int(download["id"]),
        "f": int(download["media_file_id"]),
    }
    return signStreamToken(claims, DOWNLOAD_TOKEN_SECONDS)


def readDownloadToken(token: Optional[str], downloadId: int) -> Dict[str, Any]:
    """The claims of a valid, unexpired download token for downloadId. Raises LicenceError otherwise."""
    try:
        claims = verifyStreamToken(token)
    except Exception as error:
        raise LicenceError(str(error))
    if claims.get("kind") != DOWNLOAD_KIND or claims.get("d") != downloadId:
        raise LicenceError("The download link belongs to another download.")
    return claims


async def saveSource(client, downloadId: int, source: Dict[str, Any]) -> None:
    """Write the record the stream service serves a download from, for as long as its links last."""
    await client.set(sourceKey(downloadId), json.dumps(source), ex=DOWNLOAD_TOKEN_SECONDS)


async def loadSource(client, downloadId: int) -> Optional[Dict[str, Any]]:
    raw = await client.get(sourceKey(downloadId))
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


async def dropSource(client, downloadId: int) -> None:
    await client.delete(sourceKey(downloadId))
