"""
The server's identity, which apps use to recognise the same server at any address.

serverId is a UUID created once and kept in app_settings. The name, the local name and the public
address are admin settings. The name defaults to the host name the LAN announcer reports. The local
name is the mDNS host name the announcer answers for, <localName>.local. The public address is the
domain Caddy serves, see app.services.caddy_site. The local addresses come from the host's
interfaces (see app.core.host_network). The root certificate is the trust anchor apps pin for the
local addresses (see app.core.lan_tls).
"""

import asyncio
import ipaddress
import logging
import re
import uuid
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

import asyncpg
from fastapi import Request

from app.core import lan_tls
from app.core.client_addresses import isDockerGateway, normalizeAddress
from app.core.config import settings
from app.core.forward_auth import get_client_ip
from app.core.host_network import localAddressUrls, readHostInfo, writeIdentityFile
from app.services.app_settings import INTERNAL_CATEGORY

logger = logging.getLogger(__name__)

SERVER_ID_KEY = "server_id"
SERVER_NAME_KEY = "server_name"
PUBLIC_ADDRESS_KEY = "public_address"
LOCAL_NAME_KEY = "local_name"
NETWORK_CATEGORY = "network"

FALLBACK_NAME = "Kinora"
NAME_MAX_LENGTH = 63
DEFAULT_LOCAL_NAME = "kinora"
# One DNS label of letters, digits and inner hyphens.
LOCAL_NAME_PATTERN = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
LOCAL_SUFFIX = ".local"
# How often the announced identity is checked against the current root certificate.
ROOT_PUBLISH_CHECK_SECONDS = 10 * 60
# Sign-ins inside this many days count toward the addresses the server sees clients at.
RECENT_SIGN_IN_DAYS = 30
RECENT_SIGN_IN_LIMIT = 200

# Suffixes of names that only resolve inside a home network, so they never make a public address.
PRIVATE_NAME_SUFFIXES = (".local", ".localhost", ".internal", ".lan", ".home", ".home.arpa", ".test", ".invalid")

NETWORK_SETTINGS: Dict[str, Dict[str, Any]] = {
    SERVER_NAME_KEY: {
        "value_type": "string",
        "category": NETWORK_CATEGORY,
        "description": "The name apps show for this server",
    },
    PUBLIC_ADDRESS_KEY: {
        "value_type": "string",
        "category": NETWORK_CATEGORY,
        "description": "The domain Caddy serves and apps use to reach this server",
    },
    LOCAL_NAME_KEY: {
        "value_type": "string",
        "category": NETWORK_CATEGORY,
        "description": "The name this server answers to on the local network, before .local",
    },
}


async def serverId(conn: asyncpg.Connection) -> str:
    """The stored server id, created on first use. Concurrent first calls agree on one id."""
    await conn.execute(
        """
        INSERT INTO app_settings (key, value, value_type, is_encrypted, category, description)
        VALUES ($1, $2, 'string', FALSE, $3, 'Stable id apps use to recognise this server')
        ON CONFLICT (key) DO NOTHING
        """,
        SERVER_ID_KEY,
        str(uuid.uuid4()),
        INTERNAL_CATEGORY,
    )
    return await conn.fetchval("SELECT value FROM app_settings WHERE key = $1", SERVER_ID_KEY)


async def storedNetworkSettings(conn: asyncpg.Connection) -> Dict[str, str]:
    rows = await conn.fetch(
        "SELECT key, value FROM app_settings WHERE key = ANY($1::text[])",
        [SERVER_NAME_KEY, PUBLIC_ADDRESS_KEY, LOCAL_NAME_KEY],
    )
    return {row["key"]: (row["value"] or "").strip() for row in rows}


def defaultName() -> str:
    info = readHostInfo()
    hostname = (info.hostname if info else "").split(".")[0].strip()
    return hostname or FALLBACK_NAME


def validateServerName(value: str) -> str:
    """The stored form of a server name, empty for the default. Raises ValueError for anything else."""
    name = " ".join(str(value).split())
    if len(name.encode("utf-8")) > NAME_MAX_LENGTH:
        raise ValueError(f"The name can be at most {NAME_MAX_LENGTH} bytes long.")
    if any(ord(character) < 32 for character in name):
        raise ValueError("The name cannot hold control characters.")
    return name


def validateLocalName(value: str) -> str:
    """
    The stored form of a local name, one lowercase DNS label, empty for the default. A trailing
    .local is dropped. Raises ValueError for anything else.
    """
    name = str(value).strip().lower().rstrip(".")
    if name.endswith(LOCAL_SUFFIX):
        name = name[: -len(LOCAL_SUFFIX)]
    if not name:
        return ""
    if not LOCAL_NAME_PATTERN.match(name):
        raise ValueError(
            "The local name uses letters, digits and hyphens, up to 63 of them, and starts and ends with a letter or digit."
        )
    return name


def localName(stored: Dict[str, str]) -> str:
    return stored.get(LOCAL_NAME_KEY, "") or DEFAULT_LOCAL_NAME


def isPublicHostName(host: str) -> bool:
    """True when the host is a domain name that can resolve on the internet."""
    host = (host or "").strip().lower().rstrip(".")
    if not host or "." not in host or host == "localhost":
        return False
    try:
        ipaddress.ip_address(host.strip("[]"))
        return False
    except ValueError:
        pass
    return not any(host == suffix[1:] or host.endswith(suffix) for suffix in PRIVATE_NAME_SUFFIXES)


def validatePublicAddress(value: str) -> str:
    """
    The stored form of a public address, an origin such as https://watch.example.com with an
    optional port and path. Empty clears it. Raises ValueError for anything else.
    """
    text = str(value).strip()
    if not text:
        return ""
    if "://" not in text:
        text = f"https://{text}"
    parts = urlsplit(text)
    if parts.scheme not in ("https", "http"):
        raise ValueError("The public address starts with https://")
    if not parts.hostname:
        raise ValueError("The public address needs a host name, such as https://watch.example.com")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("The public address is only a scheme, a host, an optional port and an optional path.")
    try:
        port = parts.port
    except ValueError:
        raise ValueError("The port in the public address is not a number from 1 to 65535.")
    host = parts.hostname
    hostText = f"[{host}]" if ":" in host else host
    path = parts.path.rstrip("/")
    return f"{parts.scheme}://{hostText}{f':{port}' if port else ''}{path}"


def announcedLocalHost() -> Optional[str]:
    """The .local host name the announcer answers for, such as kinora.local, None while it announces none."""
    info = readHostInfo()
    return info.localHost if info is not None and info.supported and info.localHost else None


async def networkSettings(conn: asyncpg.Connection, request: Optional[Request] = None) -> Dict[str, Any]:
    """The name, local name and public address as stored, with the defaults that apply when they are empty."""
    stored = await storedNetworkSettings(conn)
    return {
        "name": stored.get(SERVER_NAME_KEY, ""),
        "defaultName": defaultName(),
        "publicAddress": stored.get(PUBLIC_ADDRESS_KEY, ""),
        "localName": stored.get(LOCAL_NAME_KEY, ""),
        "defaultLocalName": DEFAULT_LOCAL_NAME,
        "localHost": announcedLocalHost(),
    }


async def identity(conn: asyncpg.Connection, request: Optional[Request] = None) -> Dict[str, Any]:
    """
    The public identity. It holds no secret, since any client on the network may read it. The root
    certificate fields are None while Caddy's root certificate cannot be read.
    """
    network = await networkSettings(conn, request)
    root = await lan_tls.rootCertificate()
    return {
        "serverId": await serverId(conn),
        "name": network["name"] or network["defaultName"],
        "version": settings.APP_VERSION,
        "localAddresses": localAddressUrls(),
        "publicAddress": network["publicAddress"] or None,
        "localHost": network["localHost"],
        "rootCertificate": root.pem if root else None,
        "rootCertificateSha256": root.sha256 if root else None,
    }


async def publishIdentity(conn: asyncpg.Connection, rootSha256: Optional[str] = None) -> bool:
    """
    Write what the LAN announcer puts in its DNS-SD records. An empty name lets the announcer use
    the host name it reads itself. rootSha256 is the fingerprint the announcement carries as a
    hint, the cached root certificate's when left out.
    """
    stored = await storedNetworkSettings(conn)
    if rootSha256 is None:
        cached = lan_tls.cachedRootCertificate()
        rootSha256 = cached.sha256 if cached else ""
    return writeIdentityFile(
        {
            "serverId": await serverId(conn),
            "name": stored.get(SERVER_NAME_KEY, ""),
            "localName": localName(stored),
            "version": settings.APP_VERSION,
            "path": "/",
            "rootSha256": rootSha256,
        }
    )


async def publishRootFingerprint() -> None:
    """
    Keeps the announced fingerprint in step with Caddy's root certificate. Caddy starts after the
    backend, so the first read usually fails and is tried again until the certificate is there.
    """
    from app.db import get_pool

    published: Optional[str] = None
    while True:
        try:
            root = await lan_tls.rootCertificate()
            if root is not None and root.sha256 != published:
                async with (await get_pool()).acquire() as conn:
                    await publishIdentity(conn, root.sha256)
                published = root.sha256
        except Exception as error:
            logger.warning(f"The root certificate fingerprint for the LAN announcer was not written. {error}")
        await asyncio.sleep(ROOT_PUBLISH_CHECK_SECONDS if published else lan_tls.ROOT_FETCH_TIMEOUT_SECONDS * 6)


async def saveNetworkSettings(conn: asyncpg.Connection, values: Dict[str, str]) -> None:
    """Store validated name and public address values, then refresh the announced identity."""
    for key, value in values.items():
        known = NETWORK_SETTINGS[key]
        await conn.execute(
            """
            INSERT INTO app_settings (key, value, value_type, is_encrypted, category, description)
            VALUES ($1, $2, $3, FALSE, $4, $5)
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()
            """,
            key,
            value,
            known["value_type"],
            known["category"],
            known["description"],
        )
    await publishIdentity(conn)


def addressesForDisplay() -> Dict[str, Any]:
    """What the announcer reports, for the Network settings section."""
    info = readHostInfo()
    return {
        "announcerRunning": info is not None,
        "announcerSupported": bool(info and info.supported),
        "localAddresses": localAddressUrls(info) if info else [],
    }


async def clientAddressesSeen(conn: asyncpg.Connection, request: Optional[Request] = None) -> Dict[str, Any]:
    """
    The client addresses of recent sign-ins and of this request, and whether every one of them is
    a Docker network gateway. That means Docker replaces the source address of every connection,
    as Docker Desktop and the userland proxy do, and no client counts as local.
    """
    rows = await conn.fetch(
        """
        SELECT DISTINCT ip_address FROM (
            SELECT ip_address FROM user_sessions
            WHERE ip_address IS NOT NULL AND created_at > NOW() - make_interval(days => $1)
            ORDER BY created_at DESC
            LIMIT $2
        ) recent
        """,
        RECENT_SIGN_IN_DAYS,
        RECENT_SIGN_IN_LIMIT,
    )
    addresses: List[str] = []
    for value in [row["ip_address"] for row in rows] + [
        get_client_ip(request, settings.CLIENT_ADDRESS_TRUSTED_PROXIES) if request is not None else None
    ]:
        address = normalizeAddress(value) if value else None
        if address and address not in addresses:
            addresses.append(address)
    gateways = [address for address in addresses if isDockerGateway(address)]
    return {
        "gatewayAddresses": gateways,
        "onlyGatewayAddresses": bool(addresses) and len(gateways) == len(addresses),
    }


def identityUrl(publicAddress: str) -> str:
    return f"{publicAddress.rstrip('/')}/api/v1/server/identity"
