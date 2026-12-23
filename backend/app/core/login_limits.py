"""
Failed sign-in limits kept in Dragonfly.

Each failed password or second-factor answer counts against the username from that client
address and against the address alone. A failed second-factor answer also counts against the
account from that address. A counter starts its lockout window at its first failure. Once a
counter reaches its limit, sign-in for that username or account from that address, or any
sign-in from that address, is refused until the window ends. Every counter includes the address,
so failures from one address never lock the account for a user signing in from another. A
successful sign-in clears the username and account counters for its address. The address counter
only expires, so signing in to one account cannot clear the failures made against others. When
Dragonfly cannot be reached no limit applies. An IPv6 client address counts as its /64, since one
device can use any address in the /64 its network hands out.

A shared address is the default gateway of the container's network. Docker Desktop and rootless
Docker hand every published port connection to the container from that gateway, so every visitor
arrives with the same address and an address lockout would lock out everyone. A shared address is
never locked. Its failures are still counted, and once they pass SHARED_ADDRESS_THROTTLE_START,
sign-ins from it are let through one at a time with a wait between them that doubles every
SHARED_ADDRESS_WAIT_STEP further failures, up to SHARED_ADDRESS_MAX_WAIT_SECONDS. The username and
account counters still lock each account on their own.
"""

import functools
import ipaddress
import logging
import socket
import struct
from typing import FrozenSet, Iterable, Optional, Tuple

from fastapi import HTTPException, Request, status

from app.core.cache import getCacheClient
from app.core.client_addresses import normalizeAddress, throttleKey
from app.core.config import settings
from app.core.forward_auth import get_client_ip

logger = logging.getLogger(__name__)

KEY_PREFIX = "kinora:login-failures"
# Length of the lockout window, counted from a counter's first failure.
LOCKOUT_SECONDS = 15 * 60
# Failed password or code answers allowed for one username from one address inside the window.
USERNAME_FAILURE_LIMIT = 10
# Failed answers allowed from one client address inside the window, across every username.
ADDRESS_FAILURE_LIMIT = 30
# Wrong second-factor answers allowed for one account from one address inside the window, across sign-ins.
SECOND_FACTOR_FAILURE_LIMIT = 10
# Accounts one address may create inside the window.
SIGN_UP_LIMIT = 10

# Failures from a shared address before its sign-ins start waiting for a turn.
SHARED_ADDRESS_THROTTLE_START = ADDRESS_FAILURE_LIMIT
# Further failures from a shared address that double the wait between its sign-ins.
SHARED_ADDRESS_WAIT_STEP = 10
SHARED_ADDRESS_MAX_WAIT_SECONDS = 30

SIGN_UP_DETAIL = "Too many accounts were created from here. Try again in {minutes} minutes."
LOCKED_DETAIL = "Too many failed sign-in attempts. Try again in {minutes} minutes."
THROTTLED_DETAIL = "Too many failed sign-in attempts. Try again in {seconds} seconds."

ROUTE_TABLE_PATH = "/proc/net/route"
IPV6_ROUTE_TABLE_PATH = "/proc/net/ipv6_route"


def ipv6DefaultGateways(path: str) -> set:
    """The next hops of IPv6 default routes in a kernel ipv6_route table."""
    gateways = set()
    try:
        with open(path) as table:
            for line in table:
                fields = line.split()
                if len(fields) < 10 or fields[0] != "0" * 32 or fields[1] != "00":
                    continue
                if fields[4] != "0" * 32:
                    gateways.add(str(ipaddress.IPv6Address(bytes.fromhex(fields[4]))))
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as e:
        logger.warning(f"Could not read the IPv6 default gateway. {e}")
    return gateways


@functools.lru_cache(maxsize=1)
def defaultGateways() -> FrozenSet[str]:
    """The IPv4 and IPv6 default gateway addresses of this container, read from the kernel route tables."""
    gateways = set()
    try:
        with open(ROUTE_TABLE_PATH) as table:
            next(table, None)
            for line in table:
                fields = line.split()
                if len(fields) > 2 and fields[1] == "00000000" and fields[2] != "00000000":
                    gateways.add(socket.inet_ntoa(struct.pack("<L", int(fields[2], 16))))
    except (OSError, ValueError) as e:
        logger.warning(f"Could not read the default gateway, so no sign-in address is treated as shared. {e}")
    gateways |= ipv6DefaultGateways(IPV6_ROUTE_TABLE_PATH)
    return frozenset(gateways)


def isSharedAddress(address: Optional[str]) -> bool:
    """True when the address is a default gateway that every visitor may arrive from."""
    return bool(address) and normalizeAddress(address) in defaultGateways()


def addressPart(address: Optional[str]) -> str:
    """The address as counters key it, with IPv6 grouped by its /64."""
    return throttleKey(address) or "unknown"


def usernameKey(username: str, address: Optional[str]) -> Tuple[str, int]:
    name = (username or "").strip().lower()
    return f"{KEY_PREFIX}:user:{name}:{addressPart(address)}", USERNAME_FAILURE_LIMIT


def addressKey(address: Optional[str]) -> Tuple[str, Optional[int]]:
    """The address counter. A shared address has no limit and is throttled by requireSharedAddressTurn."""
    limit = None if isSharedAddress(address) else ADDRESS_FAILURE_LIMIT
    return f"{KEY_PREFIX}:address:{addressPart(address)}", limit


def sharedTurnKey(address: str) -> str:
    return f"{KEY_PREFIX}:shared-turn:{address}"


def secondFactorKey(userId: int, address: Optional[str]) -> Tuple[str, int]:
    return f"{KEY_PREFIX}:second-factor:{userId}:{addressPart(address)}", SECOND_FACTOR_FAILURE_LIMIT


def signUpKey(address: Optional[str]) -> Tuple[str, int]:
    """The accounts created from one address. It limits a shared address too, where sign-ups are rare."""
    return f"{KEY_PREFIX}:sign-up:{addressPart(address)}", SIGN_UP_LIMIT


def clientAddress(request: Request) -> Optional[str]:
    """
    The client address used for sign-in limits. X-Forwarded-For is read only when the peer is in
    CLIENT_ADDRESS_TRUSTED_PROXIES, and then the rightmost hop outside that list is the client.
    Caddy replaces the header with the address it received the request from, so a header sent by
    the client itself never reaches this point unchanged.
    """
    return get_client_ip(request, settings.CLIENT_ADDRESS_TRUSTED_PROXIES)


async def lockedSeconds(counters: Iterable[Tuple[str, Optional[int]]]) -> int:
    """Seconds left on the longest lockout among the counters, or 0 when none is locked."""
    try:
        client = await getCacheClient()
        if client is None:
            return 0
        longest = 0
        for key, limit in counters:
            if limit is None:
                continue
            count = await client.get(key)
            if count is not None and int(count) >= limit:
                longest = max(longest, int(await client.ttl(key)), 1)
        return longest
    except Exception as e:
        logger.warning(f"Could not read sign-in failure counters. {e}")
        return 0


async def requireNotLocked(counters: Iterable[Tuple[str, Optional[int]]], detail: str = LOCKED_DETAIL) -> None:
    """Raise a 429 when any of the counters has reached its limit."""
    seconds = await lockedSeconds(counters)
    if seconds > 0:
        minutes = max(1, -(-seconds // 60))
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=detail.format(minutes=minutes),
            headers={"Retry-After": str(seconds)},
        )


async def recordFailure(counters: Iterable[Tuple[str, Optional[int]]]) -> None:
    """Count one failure against each counter, starting the lockout window on a counter's first failure."""
    try:
        client = await getCacheClient()
        if client is None:
            return
        for key, _limit in counters:
            count = await client.incr(key)
            if count == 1 or await client.ttl(key) < 0:
                await client.expire(key, LOCKOUT_SECONDS)
    except Exception as e:
        logger.warning(f"Could not record a failed sign-in attempt. {e}")


async def clearFailures(counters: Iterable[Tuple[str, Optional[int]]]) -> None:
    """Remove the counters after a successful sign-in."""
    try:
        client = await getCacheClient()
        if client is None:
            return
        keys = [key for key, _limit in counters]
        if keys:
            await client.delete(*keys)
    except Exception as e:
        logger.warning(f"Could not clear sign-in failure counters. {e}")


def sharedAddressWaitSeconds(failures: int) -> int:
    """Seconds between sign-ins from a shared address with this many failures, or 0 below the start."""
    excess = failures - SHARED_ADDRESS_THROTTLE_START
    if excess < 0:
        return 0
    return min(SHARED_ADDRESS_MAX_WAIT_SECONDS, 2 ** (excess // SHARED_ADDRESS_WAIT_STEP))


async def requireSharedAddressTurn(address: Optional[str]) -> None:
    """
    Raise a 429 when a throttled shared address already had a sign-in inside its current wait.
    The first sign-in after the wait takes the turn, so parallel requests cannot share one.
    """
    if not isSharedAddress(address):
        return
    try:
        client = await getCacheClient()
        if client is None:
            return
        failures = await client.get(addressKey(address)[0])
        waitSeconds = sharedAddressWaitSeconds(int(failures or 0))
        if waitSeconds == 0:
            return
        key = sharedTurnKey(address)
        if await client.set(key, "1", ex=waitSeconds, nx=True):
            return
        seconds = max(1, int(await client.ttl(key)))
    except Exception as e:
        logger.warning(f"Could not read the shared address sign-in turn. {e}")
        return
    raise HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=THROTTLED_DETAIL.format(seconds=seconds),
        headers={"Retry-After": str(seconds)},
    )
