"""
Cacheable links for the font attachments of a file.

A font link has the form /stream/fonts/{fileId}/{attachmentIndex}?v={version}&t={token}. It
names the file, the attachment and a version of the file, and carries a font token instead of
a session token. The token is signed for one user and one file and expires at the end of the
FONT_TOKEN_WINDOW_SECONDS window after the one it was issued in, so every session of that user
and file within a window gets the same link and the browser serves the font from its cache.
The version changes when the file does, which keeps a cached font of an older file out of use.

The stream service has no database, so the API stores the file's path, version and fonts
under playback:fontsource:{fileId} whenever it opens a session with fonts. The font routes
read that entry and need no live session.
"""

import hashlib
import json
import os
import time
from typing import Any, Dict, List, Optional

from app.core.stream_tokens import signStreamTokenUntil

# Length of the window one font token is issued in.
FONT_TOKEN_WINDOW_SECONDS = 24 * 3600
# A token issued in one window stays valid to the end of the next, so a session opened late
# in a window keeps its fonts through the window change.
FONT_TOKEN_WINDOWS = 2
FONT_SOURCE_TTL_SECONDS = FONT_TOKEN_WINDOW_SECONDS * FONT_TOKEN_WINDOWS
# Browser cache lifetime of one font. The link changes when its token does, so this only
# needs to cover the token's own lifetime.
FONT_CACHE_CONTROL = ("cache-control", f"private, max-age={FONT_SOURCE_TTL_SECONDS}, immutable")
FONT_TOKEN_KIND = "font"


def fontSourceKey(fileId: int) -> str:
    return f"playback:fontsource:{fileId}"


def fileVersion(path: str, fileSize: Optional[int] = None) -> str:
    """A short hash of the file's size and modification time, or of the stored size when the file can't be read."""
    try:
        info = os.stat(path)
        identity = f"{info.st_size}|{info.st_mtime_ns}"
    except OSError:
        identity = f"{fileSize}|unknown"
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]


def fontTokenExpiry(now: Optional[float] = None) -> int:
    """The expiry shared by every font token issued in the current window."""
    current = time.time() if now is None else now
    window = int(current // FONT_TOKEN_WINDOW_SECONDS)
    return (window + FONT_TOKEN_WINDOWS) * FONT_TOKEN_WINDOW_SECONDS


def fontToken(userId: int, fileId: int, now: Optional[float] = None) -> str:
    return signStreamTokenUntil({"k": FONT_TOKEN_KIND, "u": userId, "f": fileId}, fontTokenExpiry(now))


def fontLinks(
    userId: int, fileId: int, version: str, fonts: List[Dict[str, Any]], now: Optional[float] = None
) -> List[Dict[str, Any]]:
    """The fonts as [{name, mimetype, url}] with links that stay the same for this user and file through the window."""
    token = fontToken(userId, fileId, now)
    return [
        {
            "name": font.get("name"),
            "mimetype": font.get("mimetype"),
            "url": f"/stream/fonts/{fileId}/{font['index']}?v={version}&t={token}",
        }
        for font in fonts
    ]


async def saveFontSource(client, fileId: int, path: str, version: str, fonts: List[Dict[str, Any]]) -> None:
    """Store what the stream service needs to serve the file's fonts without a session."""
    entry = {"fileId": fileId, "path": path, "version": version, "fonts": fonts}
    await client.set(fontSourceKey(fileId), json.dumps(entry), ex=FONT_SOURCE_TTL_SECONDS)


async def loadFontSource(client, fileId: int) -> Optional[Dict[str, Any]]:
    raw = await client.get(fontSourceKey(fileId))
    if not raw:
        return None
    try:
        entry = json.loads(raw)
    except ValueError:
        return None
    return entry if isinstance(entry, dict) else None
