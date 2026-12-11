"""
Caddy's configuration, written from Settings > Network.

Caddy runs with --watch on SITE_FILE in the folder both containers mount, CADDY_SITE_DIR, and
reloads whenever its content changes. A reload that fails keeps the configuration Caddy already
runs, and Caddy's entrypoint starts from the bundled configuration when the file does not
validate. The file holds the global options and the public domain's site. Every other site, the
routes they share and the local network handling come from the bundled sites file it imports.

default_sni names the host's first local IPv4 address. A browser opened at an IP address sends no
server name, so without it Caddy has no name to pick a certificate for and drops the connection.
With it, the browser gets a certificate holding that address from Kinora's own authority.

How the public domain gets its certificate depends on where its DNS records point:

    public address         Let's Encrypt, which needs port 443 forwarded to this server. Kinora's
                           own certificate stands in while Let's Encrypt cannot reach it.
    local network address  Kinora's own certificate, since Let's Encrypt can never reach it.
    with a Cloudflare token  Let's Encrypt through a DNS record, wherever the domain points.

Certificate events go to CERTIFICATE_LOG in the same folder, which the Network settings read for
the reason a certificate could not be issued.
"""

import asyncio
import ipaddress
import logging
import os
import re
import socket
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional
from urllib.parse import urlsplit

import asyncpg

from app.core.config import settings
from app.core.host_network import usableHostInfo, writePortMappingFile
from app.core.security import getSecretSetting

logger = logging.getLogger(__name__)

SITE_FILE = "Caddyfile"
CERTIFICATE_LOG = "certificates.log"
# The bundled sites file inside the Caddy container, holding the kinoraRoutes snippet.
BUNDLED_SITES = "/etc/caddy/sites.caddy"
CERTIFICATE_CHECK_URL = "http://backend:8000/api/v1/server/certificate-check"
CLOUDFLARE_TOKEN_KEY = "cloudflare_api_token"
# Cloudflare API tokens are letters, digits, hyphens and underscores, which keeps the token one
# Caddyfile token without quoting.
CLOUDFLARE_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{20,200}$")
# How often the file is checked against the settings, the host's addresses and the domain's DNS.
REFRESH_SECONDS = 60
RESOLVE_TIMEOUT_SECONDS = 8

SCOPE_INTERNET = "internet"
SCOPE_HOME = "home"
SCOPE_UNRESOLVED = "unresolved"

# Private ranges, link-local ranges and the shared address space carriers and overlays such as
# Tailscale use. A domain pointing into them only works from inside.
HOME_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "100.64.0.0/10",
        "169.254.0.0/16",
        "fc00::/7",
        "fe80::/10",
    )
)

_refresh = asyncio.Event()


@dataclass(frozen=True)
class DomainPlacement:
    """Where a domain's DNS records point, and the addresses they hold."""

    scope: str
    addresses: tuple


def siteDir() -> Path:
    return Path(settings.CADDY_SITE_DIR)


def domainHost(publicAddress: str) -> Optional[str]:
    """The host name of a saved public address, None for none or for an IP address."""
    host = (urlsplit(publicAddress).hostname or "").lower().rstrip(".") if publicAddress else ""
    if not host:
        return None
    try:
        ipaddress.ip_address(host)
        return None
    except ValueError:
        return host


def firstLanIpv4() -> Optional[str]:
    """The host's first local IPv4 address, the one a browser most likely typed."""
    info = usableHostInfo()
    if info is None:
        return None
    for entry in info.addresses:
        if ":" not in entry.address:
            return entry.address
    return None


def isPublicAddress(address: str) -> bool:
    """False for addresses only a home network or a private overlay reaches."""
    parsed = ipaddress.ip_address(address)
    return not (
        parsed.is_loopback or any(parsed in network for network in HOME_NETWORKS if network.version == parsed.version)
    )


async def resolveAddresses(host: str) -> List[str]:
    loop = asyncio.get_running_loop()
    try:
        records = await asyncio.wait_for(
            loop.getaddrinfo(host, 443, type=socket.SOCK_STREAM), timeout=RESOLVE_TIMEOUT_SECONDS
        )
    except OSError, asyncio.TimeoutError:
        return []
    found: List[str] = []
    for _family, _type, _proto, _name, sockaddr in records:
        if sockaddr[0] not in found:
            found.append(sockaddr[0])
    return found


async def placeDomain(host: str) -> DomainPlacement:
    """Where host's records point. Any public address makes it reachable from the internet."""
    addresses = await resolveAddresses(host)
    if not addresses:
        return DomainPlacement(SCOPE_UNRESOLVED, ())
    if any(isPublicAddress(address) for address in addresses):
        return DomainPlacement(SCOPE_INTERNET, tuple(addresses))
    return DomainPlacement(SCOPE_HOME, tuple(addresses))


def tlsBlock(scope: str, cloudflareToken: Optional[str]) -> List[str]:
    """The tls directive lines of the domain's site."""
    if cloudflareToken:
        return ["\ttls {", f"\t\tdns cloudflare {cloudflareToken}", "\t}"]
    if scope == SCOPE_HOME:
        return ["\ttls internal"]
    # Issuers are tried in order, so Kinora's own certificate covers the domain while Let's
    # Encrypt cannot reach it, and the next renewal tries Let's Encrypt again.
    return ["\ttls {", "\t\tissuer acme", "\t\tissuer internal", "\t}"]


def render(defaultSni: Optional[str], host: Optional[str], scope: str, cloudflareToken: Optional[str]) -> str:
    """The Caddyfile for the given settings."""
    lines = [
        "# Written by Kinora from Settings > Network. Changes made here are replaced.",
        "{",
    ]
    if defaultSni:
        lines.append(f"\tdefault_sni {defaultSni}")
    lines += [
        "\ton_demand_tls {",
        f"\t\task {CERTIFICATE_CHECK_URL}",
        "\t}",
        "\tlog certificates {",
        "\t\tinclude tls",
        f"\t\toutput file {settings.CADDY_SITE_DIR}/{CERTIFICATE_LOG} {{",
        "\t\t\troll_size 1MiB",
        "\t\t\troll_keep 1",
        "\t\t\tmode 0644",
        "\t\t}",
        "\t\tformat json",
        "\t}",
        "}",
        "",
        f"import {BUNDLED_SITES}",
    ]
    if host:
        lines += ["", f"{host} {{", *tlsBlock(scope, cloudflareToken), "\timport kinoraRoutes", "}"]
    return "\n".join(lines) + "\n"


def writeIfChanged(path: Path, content: str) -> bool:
    """Replace the file when its content differs. True when it was written."""
    try:
        if path.read_text(encoding="utf-8") == content:
            return False
    except OSError:
        pass
    descriptor, temporary = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(content)
        # The file can hold a Cloudflare token, so only the owner and Caddy, which runs as root, read it.
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return True


async def cloudflareToken(conn: asyncpg.Connection) -> Optional[str]:
    token = await getSecretSetting(conn, CLOUDFLARE_TOKEN_KEY)
    return token if token and CLOUDFLARE_TOKEN_PATTERN.match(token) else None


async def apply(conn: asyncpg.Connection) -> Optional[DomainPlacement]:
    """
    Write Caddy's configuration and the port mapping request for the current settings. Returns
    where the public domain points, None without one.
    """
    from app.services.server_identity import PUBLIC_ADDRESS_KEY, storedNetworkSettings

    stored = await storedNetworkSettings(conn)
    host = domainHost(stored.get(PUBLIC_ADDRESS_KEY, ""))
    placement = await placeDomain(host) if host else None
    token = await cloudflareToken(conn) if host else None
    # The router only forwards the port once the domain points at the internet.
    writePortMappingFile({"enabled": bool(placement and placement.scope == SCOPE_INTERNET)})
    folder = siteDir()
    if not folder.is_dir():
        return placement
    content = render(firstLanIpv4(), host, placement.scope if placement else SCOPE_UNRESOLVED, token)
    try:
        if writeIfChanged(folder / SITE_FILE, content):
            logger.info(f"Caddy's configuration was updated{f' for {host}' if host else ''}")
    except OSError as error:
        logger.warning(f"Could not write Caddy's configuration. {error}")
    return placement


def requestRefresh() -> None:
    """Rewrite the configuration now rather than at the next scheduled check."""
    _refresh.set()


async def keepCaddySite() -> None:
    """Keeps Caddy's configuration and the public domain's DNS record in step with the settings."""
    from app.db import get_pool
    from app.services import cloudflare_dns

    while True:
        _refresh.clear()
        try:
            async with (await get_pool()).acquire() as conn:
                placement = await apply(conn)
                await cloudflare_dns.keepRecord(conn, placement)
        except Exception as error:
            logger.warning(f"Caddy's configuration was not refreshed. {error}")
        try:
            await asyncio.wait_for(_refresh.wait(), timeout=REFRESH_SECONDS)
        except asyncio.TimeoutError:
            pass
