"""
Keeps the public domain's A record on Cloudflare pointed at this server, with an optional API token.

The record keeps the kind of address it already holds. A record pointing at a public address is
moved to this server's current public IPv4 address when the internet provider changes it. A record
pointing at a local network address is moved to the host's current local IPv4 address. The record
must exist already, Kinora never creates or deletes one. The token needs the Edit zone DNS
permission for the domain's zone, which is also what Caddy uses to prove the domain through a DNS
record (see app.services.caddy_site).

The latest result is kept in the cache for the Network settings.
"""

import json
import logging
import time
from typing import Any, Dict, List, Optional

import asyncpg
from curl_cffi.requests import AsyncSession

from app.services import caddy_site

logger = logging.getLogger(__name__)

API_ROOT = "https://api.cloudflare.com/client/v4"
# Cloudflare's trace page answers with the address a request came from, as ip=<address>.
TRACE_URL = "https://cloudflare.com/cdn-cgi/trace"
REQUEST_TIMEOUT_SECONDS = 15
CHECK_INTERVAL_SECONDS = 5 * 60
CHECK_LOCK_KEY = "kinora:cloudflare-dns:check"
STATUS_KEY = "kinora:cloudflare-dns:status"
STATUS_TTL_SECONDS = 24 * 60 * 60


class CloudflareError(Exception):
    """A Cloudflare API answer that was not a success, with Cloudflare's own message."""


def apiMessage(body: Any, statusCode: int) -> str:
    errors = body.get("errors") if isinstance(body, dict) else None
    if errors:
        return "; ".join(str(error.get("message") or error) for error in errors if error)
    return f"Cloudflare answered with HTTP status {statusCode}"


async def call(token: str, method: str, path: str, payload: Optional[Dict[str, Any]] = None) -> Any:
    """One Cloudflare API call, returning its result field. Raises CloudflareError on failure."""
    async with AsyncSession(timeout=REQUEST_TIMEOUT_SECONDS) as session:
        answer = await session.request(
            method,
            f"{API_ROOT}{path}",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            data=json.dumps(payload) if payload is not None else None,
        )
    try:
        body = answer.json()
    except ValueError:
        body = None
    if answer.status_code >= 400 or not isinstance(body, dict) or not body.get("success"):
        raise CloudflareError(apiMessage(body, answer.status_code))
    return body.get("result")


async def verifyToken(token: str) -> None:
    """Raises CloudflareError when Cloudflare does not accept the token as active."""
    result = await call(token, "GET", "/user/tokens/verify")
    if not isinstance(result, dict) or result.get("status") != "active":
        raise CloudflareError("Cloudflare does not list this token as active.")


def zoneCandidates(host: str) -> List[str]:
    """The names host's zone can have, longest first, such as a.b.example.com, b.example.com, example.com."""
    labels = host.split(".")
    return [".".join(labels[index:]) for index in range(len(labels) - 1)]


async def findZoneId(token: str, host: str) -> str:
    for name in zoneCandidates(host):
        zones = await call(token, "GET", f"/zones?name={name}")
        if zones:
            return str(zones[0]["id"])
    raise CloudflareError(f"The token cannot see a Cloudflare zone holding {host}.")


async def findRecord(token: str, zoneId: str, host: str) -> Optional[Dict[str, Any]]:
    records = await call(token, "GET", f"/zones/{zoneId}/dns_records?type=A&name={host}")
    return records[0] if records else None


async def publicIpv4() -> str:
    """This server's public IPv4 address as Cloudflare sees it."""
    async with AsyncSession(timeout=REQUEST_TIMEOUT_SECONDS) as session:
        answer = await session.get(TRACE_URL)
    for line in answer.text.splitlines():
        if line.startswith("ip="):
            address = line[3:].strip()
            if ":" not in address:
                return address
    raise CloudflareError("Cloudflare's trace page did not report a public IPv4 address.")


async def targetAddress(scope: str) -> Optional[str]:
    if scope == caddy_site.SCOPE_INTERNET:
        return await publicIpv4()
    if scope == caddy_site.SCOPE_HOME:
        return caddy_site.firstLanIpv4()
    return None


async def saveStatus(status: Dict[str, Any]) -> None:
    from app.core.cache import getCacheClient

    try:
        client = await getCacheClient()
        if client is not None:
            await client.set(STATUS_KEY, json.dumps(status), ex=STATUS_TTL_SECONDS)
    except Exception as error:
        logger.debug(f"The Cloudflare DNS status was not cached. {error}")


async def latestStatus() -> Optional[Dict[str, Any]]:
    from app.core.cache import getCacheClient

    try:
        client = await getCacheClient()
        raw = await client.get(STATUS_KEY) if client is not None else None
    except Exception:
        return None
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


async def takeTurn() -> bool:
    """True for one caller per check interval across the API processes. True without the cache."""
    from app.core.cache import getCacheClient

    try:
        client = await getCacheClient()
        if client is None:
            return True
        return bool(await client.set(CHECK_LOCK_KEY, "1", ex=CHECK_INTERVAL_SECONDS, nx=True))
    except Exception:
        return True


async def updateRecord(token: str, host: str, scope: str) -> Dict[str, Any]:
    """Point host's A record at this server's current address of the same kind. Returns the outcome."""
    address = await targetAddress(scope)
    if not address:
        return {"state": "failed", "error": "This server's address is not known yet.", "address": None}
    zoneId = await findZoneId(token, host)
    record = await findRecord(token, zoneId, host)
    if record is None:
        return {"state": "failed", "error": f"Cloudflare has no A record for {host}.", "address": address}
    if record.get("content") == address:
        return {"state": "current", "error": None, "address": address}
    await call(token, "PATCH", f"/zones/{zoneId}/dns_records/{record['id']}", {"content": address})
    logger.info(f"Moved the A record of {host} from {record.get('content')} to {address}")
    return {"state": "updated", "error": None, "address": address, "previous": record.get("content")}


async def keepRecord(conn: asyncpg.Connection, placement: Optional["caddy_site.DomainPlacement"]) -> None:
    """Check the record once per interval when a token is saved and the domain resolves."""
    if placement is None or placement.scope == caddy_site.SCOPE_UNRESOLVED:
        return
    token = await caddy_site.cloudflareToken(conn)
    if not token or not await takeTurn():
        return
    from app.services.server_identity import PUBLIC_ADDRESS_KEY, storedNetworkSettings

    host = caddy_site.domainHost((await storedNetworkSettings(conn)).get(PUBLIC_ADDRESS_KEY, ""))
    if not host:
        return
    try:
        outcome = await updateRecord(token, host, placement.scope)
    except Exception as error:
        outcome = {"state": "failed", "error": str(error), "address": None}
        logger.warning(f"The Cloudflare record for {host} was not checked. {error}")
    await saveStatus({**outcome, "host": host, "checkedAt": time.time()})
