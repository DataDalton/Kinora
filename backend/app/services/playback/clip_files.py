"""
File links of clips, shared by the API and the stream service.

The stream service sends a finished clip at /stream/clips/{clipId}/file to anyone holding a
valid stream token of kind clip for that clip. The token names the clip's rendition key, so
the stream service finds the file without the database. This module imports nothing beyond
the stream token signing, so the stream service can load it with only its signing key.
"""

import time
from typing import Any, Dict, Optional

from app.core.stream_tokens import signStreamTokenUntil, verifyStreamToken

FILE_KIND = "clip"
# Seconds a file link handed out with a clip stays valid.
FILE_TOKEN_SECONDS = 4 * 3600


def fileToken(row: Dict[str, Any], expiresAt: Optional[int] = None) -> str:
    until = int(time.time()) + FILE_TOKEN_SECONDS
    if expiresAt is not None:
        until = min(until, int(expiresAt))
    return signStreamTokenUntil({"kind": FILE_KIND, "c": int(row["id"]), "k": row["rendition_key"]}, until)


def readFileToken(token: Optional[str], clipId: int) -> Dict[str, Any]:
    """The claims of a valid clip file token for clipId. Raises ValueError otherwise."""
    try:
        claims = verifyStreamToken(token)
    except Exception as error:
        raise ValueError(str(error))
    if claims.get("kind") != FILE_KIND or claims.get("c") != clipId or not str(claims.get("k") or "").isalnum():
        raise ValueError("The clip link belongs to another clip.")
    return claims


def fileUrl(row: Dict[str, Any], expiresAt: Optional[int] = None) -> str:
    return f"/stream/clips/{row['id']}/file?t={fileToken(row, expiresAt)}"
