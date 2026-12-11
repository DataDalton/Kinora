"""
Invite links and guest tokens of watch parties.

An invite token is {partyId}.{mac}, where mac is an HMAC-SHA256 of the party id and its random
invite nonce under the server's secret key. The database keeps only the nonce, so the host can
show the link again at any time, a copy of the database alone cannot rebuild it, and a new
nonce makes every earlier link of the party stop working.

A guest token is random and the database keeps only its SHA-256 hash. It identifies one guest
of one party and is accepted by the guest routes and the guest socket only. It is no JWT, so
every route that signs in with a bearer token refuses it.
"""

import hashlib
import hmac
import base64
import re
import secrets
from typing import Optional, Tuple

from app.core.config import settings

NONCE_BYTES = 18
GUEST_TOKEN_BYTES = 32
MAC_LENGTH = 32
INVITE_PATTERN = re.compile(r"^(\d{1,10})\.([A-Za-z0-9_-]{" + str(MAC_LENGTH) + r"})$")
GUEST_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{40,64}$")
# Largest id the integer id column of watch_parties holds.
MAX_PARTY_ID = 2**31 - 1


def newNonce() -> str:
    return secrets.token_urlsafe(NONCE_BYTES)


def _mac(partyId: int, nonce: str) -> str:
    digest = hmac.new(
        settings.SECRET_KEY.encode("utf-8"), f"watch-party:{partyId}:{nonce}".encode("utf-8"), hashlib.sha256
    ).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")[:MAC_LENGTH]


def inviteToken(partyId: int, nonce: str) -> str:
    return f"{partyId}.{_mac(partyId, nonce)}"


def parseInvite(token: Optional[str]) -> Optional[Tuple[int, str]]:
    """The party id and mac of a well formed invite token, or None."""
    match = INVITE_PATTERN.match(token or "")
    if not match or int(match.group(1)) > MAX_PARTY_ID:
        return None
    return int(match.group(1)), match.group(2)


def inviteMatches(partyId: int, nonce: str, mac: str) -> bool:
    return hmac.compare_digest(_mac(partyId, nonce), mac)


def newGuestToken() -> str:
    return secrets.token_urlsafe(GUEST_TOKEN_BYTES)


def hashGuestToken(token: Optional[str]) -> Optional[str]:
    """The stored hash of a well formed guest token, or None for anything else."""
    if not token or not GUEST_TOKEN_PATTERN.match(token):
        return None
    return hashlib.sha256(token.encode("ascii")).hexdigest()
