"""
Limits on joining watch parties, kept in Dragonfly.

Join attempts count per client address in a fixed window and, for guests, per party in the
same window, so many addresses together cannot flood one party with guests. Wrong PINs count
per party and address and per party alone, each locking PIN entry for its counter until its
window ends, so a short PIN cannot be guessed from many addresses. Unknown invite links count
per address. A shared address, the container gateway every visitor may arrive from, has no
address counters, the same as for sign-in, and the party counters still hold. Without
Dragonfly no limit applies.
"""

import logging
from typing import Optional

from fastapi import HTTPException, status

from app.core.cache import getCacheClient
from app.core.device_links import takeWindowSlot
from app.core.login_limits import addressPart, isSharedAddress

logger = logging.getLogger(__name__)

KEY_PREFIX = "kinora:party-limits"
WINDOW_SECONDS = 10 * 60
JOIN_ADDRESS_LIMIT = 20
GUEST_JOIN_PARTY_LIMIT = 60
PIN_ADDRESS_LIMIT = 5
PIN_PARTY_LIMIT = 20
BAD_INVITE_ADDRESS_LIMIT = 20
PIN_LOCK_SECONDS = 15 * 60

JOIN_DETAIL = "Too many join attempts. Try again in {minutes} minutes."
PIN_DETAIL = "Too many wrong PINs. Try again in {minutes} minutes."
INVITE_DETAIL = "Too many unknown party links. Try again in {minutes} minutes."


def tooMany(seconds: int, template: str) -> HTTPException:
    minutes = max(1, -(-seconds // 60))
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=template.format(minutes=minutes),
        headers={"Retry-After": str(seconds)},
    )


def joinAddressKey(address: Optional[str]) -> str:
    return f"{KEY_PREFIX}:join:{addressPart(address)}"


def guestPartyKey(partyId: int) -> str:
    return f"{KEY_PREFIX}:guest-joins:{partyId}"


def pinAddressKey(partyId: int, address: Optional[str]) -> str:
    return f"{KEY_PREFIX}:pin:{partyId}:{addressPart(address)}"


def pinPartyKey(partyId: int) -> str:
    return f"{KEY_PREFIX}:pin:{partyId}"


def badInviteKey(address: Optional[str]) -> str:
    return f"{KEY_PREFIX}:bad-invite:{addressPart(address)}"


async def takeJoinSlot(address: Optional[str], partyId: Optional[int] = None) -> int:
    """Count one join attempt. Returns 0 when it fits, else the seconds until it may be tried again."""
    if not isSharedAddress(address):
        wait = await takeWindowSlot(joinAddressKey(address), JOIN_ADDRESS_LIMIT, WINDOW_SECONDS)
        if wait:
            return wait
    if partyId is not None:
        return await takeWindowSlot(guestPartyKey(partyId), GUEST_JOIN_PARTY_LIMIT, WINDOW_SECONDS)
    return 0


async def _count(key: str) -> int:
    client = await getCacheClient()
    if client is None:
        return 0
    value = await client.get(key)
    return int(value or 0)


async def _ttl(key: str) -> int:
    client = await getCacheClient()
    if client is None:
        return 0
    return max(1, int(await client.ttl(key)))


async def pinLockedSeconds(partyId: int, address: Optional[str]) -> int:
    """Seconds left on a PIN lockout for this party from this address, or 0."""
    try:
        if await _count(pinPartyKey(partyId)) >= PIN_PARTY_LIMIT:
            return await _ttl(pinPartyKey(partyId))
        if not isSharedAddress(address) and await _count(pinAddressKey(partyId, address)) >= PIN_ADDRESS_LIMIT:
            return await _ttl(pinAddressKey(partyId, address))
    except Exception as error:
        logger.warning(f"Could not read the PIN limits of watch party {partyId}. {error}")
    return 0


async def recordWrongPin(partyId: int, address: Optional[str]) -> None:
    keys = [pinPartyKey(partyId)]
    if not isSharedAddress(address):
        keys.append(pinAddressKey(partyId, address))
    try:
        client = await getCacheClient()
        if client is None:
            return
        for key in keys:
            count = await client.incr(key)
            if count == 1 or await client.ttl(key) < 0:
                await client.expire(key, PIN_LOCK_SECONDS)
    except Exception as error:
        logger.warning(f"Could not count a wrong PIN for watch party {partyId}. {error}")


async def badInviteLockedSeconds(address: Optional[str]) -> int:
    if isSharedAddress(address):
        return 0
    try:
        if await _count(badInviteKey(address)) >= BAD_INVITE_ADDRESS_LIMIT:
            return await _ttl(badInviteKey(address))
    except Exception as error:
        logger.warning(f"Could not read the invite link limit. {error}")
    return 0


async def recordBadInvite(address: Optional[str]) -> None:
    if isSharedAddress(address):
        return
    try:
        client = await getCacheClient()
        if client is None:
            return
        key = badInviteKey(address)
        count = await client.incr(key)
        if count == 1 or await client.ttl(key) < 0:
            await client.expire(key, WINDOW_SECONDS)
    except Exception as error:
        logger.warning(f"Could not count an unknown invite link. {error}")
