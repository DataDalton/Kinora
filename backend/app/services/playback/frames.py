"""
Links to single frames of a video file, shared by the API and the stream service.

Bookmark, clip and quote cards show the picture at the moment they point to. A frame link
has the form /stream/frames/{fileId}/{second}.webp?v={version}&t={token}. The API signs it
only after the play permission and the active profile's content filter allow the item, and
the token names the user and the file. Tokens are issued in windows the way font tokens are,
so a card keeps the same link through a window and the browser caches the picture.

The stream service has no database, so the API stores what it needs under
playback:framesource:{fileId}: the file's path, version, duration, video details and, while
the file's seek bar sheets are current, their layout. The version is the sheet key, which
changes with the file's size and modification time, so a replaced file never shows an old
picture.

The stream service answers from its frames folder when the picture was made before. Otherwise
it crops the tile of that moment out of the file's thumbnail sheet when the sheets exist, and
runs ffmpeg for one frame at that time when they do not. This module imports nothing beyond
the stream token signing, so the stream service can load it with only its signing key.
"""

import json
import time
from typing import Any, Dict, List, Optional, Tuple

from app.core.stream_tokens import StreamTokenError, signStreamTokenUntil, verifyStreamToken

FRAME_TOKEN_KIND = "frame"
FOLDER = "frames"
EXTENSION = ".webp"
CONTENT_TYPE = "image/webp"
# Width of a frame taken from the file, wide enough for the largest card at twice its size.
FRAME_WIDTH = 640
# Length of the window one frame token is issued in, and how many windows a token covers.
TOKEN_WINDOW_SECONDS = 24 * 3600
TOKEN_WINDOWS = 2
SOURCE_TTL_SECONDS = TOKEN_WINDOW_SECONDS * TOKEN_WINDOWS
CACHE_CONTROL = ("cache-control", f"private, max-age={SOURCE_TTL_SECONDS}, immutable")
# Most items one batch request may name.
MAX_BATCH = 60


def sourceKey(fileId: int) -> str:
    return f"playback:framesource:{fileId}"


def tokenExpiry(now: Optional[float] = None) -> int:
    """The expiry shared by every frame token issued in the current window."""
    current = time.time() if now is None else now
    window = int(current // TOKEN_WINDOW_SECONDS)
    return (window + TOKEN_WINDOWS) * TOKEN_WINDOW_SECONDS


def frameToken(userId: int, fileId: int, now: Optional[float] = None) -> str:
    return signStreamTokenUntil({"k": FRAME_TOKEN_KIND, "u": int(userId), "f": int(fileId)}, tokenExpiry(now))


def readFrameToken(token: Optional[str], fileId: int) -> Dict[str, Any]:
    """The claims of a valid frame token for fileId. Raises ValueError otherwise."""
    try:
        claims = verifyStreamToken(token)
    except StreamTokenError as error:
        raise ValueError(str(error))
    if claims.get("k") != FRAME_TOKEN_KIND or claims.get("f") != fileId:
        raise ValueError("The frame link belongs to another file.")
    return claims


def clampSecond(at: float, duration: Optional[float]) -> int:
    """The whole second a frame is taken at, kept inside the file so the last frame still shows."""
    second = max(0, int(at))
    if duration and duration > 1:
        second = min(second, int(duration) - 1)
    return second


def frameLink(fileId: int, second: int, version: str, token: str) -> str:
    return f"/stream/frames/{fileId}/{second}{EXTENSION}?v={version}&t={token}"


def tileOf(layout: Dict[str, Any], second: int) -> Tuple[int, int, int]:
    """The sheet index and the tile's left and top pixel of the tile showing a second."""
    tile = int(second // max(1, float(layout["interval"])))
    perSheet = int(layout["columns"]) * int(layout["rows"])
    column = tile % int(layout["columns"])
    row = (tile // int(layout["columns"])) % int(layout["rows"])
    return tile // perSheet, column * int(layout["tileWidth"]), row * int(layout["tileHeight"])


async def saveSource(client, entry: Dict[str, Any]) -> None:
    await client.set(sourceKey(entry["fileId"]), json.dumps(entry), ex=SOURCE_TTL_SECONDS)


async def saveSources(client, entries: List[Dict[str, Any]]) -> None:
    """Store several frame sources in one round trip."""
    if not entries:
        return
    async with client.pipeline(transaction=False) as pipe:
        for entry in entries:
            pipe.set(sourceKey(entry["fileId"]), json.dumps(entry), ex=SOURCE_TTL_SECONDS)
        await pipe.execute()


async def loadSource(client, fileId: int) -> Optional[Dict[str, Any]]:
    raw = await client.get(sourceKey(fileId))
    if not raw:
        return None
    try:
        entry = json.loads(raw)
    except ValueError:
        return None
    return entry if isinstance(entry, dict) else None
