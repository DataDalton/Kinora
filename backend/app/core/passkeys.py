"""
The site passkeys are bound to. A passkey belongs to the host name the browser used, so the
relying party id and origin come from that request, whether Kinora is reached at localhost,
a LAN address or a public domain behind Caddy.
"""

from typing import Tuple
from urllib.parse import urlsplit

from fastapi import Request

RP_NAME = "Kinora"


def passkeySite(request: Request) -> Tuple[str, str]:
    """The relying party id and the origin for passkey options and verification."""
    origin = request.headers.get("origin")
    if not origin:
        scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
        host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
        origin = f"{scheme}://{host}"
    origin = origin.rstrip("/")
    return urlsplit(origin).hostname or "localhost", origin
