"""
HTTPS at the server's local network addresses.

Caddy serves every name other than the public domain over HTTPS with certificates from its
internal CA, issued on the first handshake that names one (on-demand TLS). Before issuing, Caddy asks
GET /api/v1/server/certificate-check?domain=<name>, and isCertificateName decides. Only the
host's own local network addresses pass, so nobody can make Caddy issue a certificate for any
other name.

A TLS client never sends an IP address as the server name, and behind Docker's port publishing
Caddy only sees its own container address as the address the client connected to. An app on the
local network therefore names the address it connects to as a host under LAN_NAME_SUFFIX, so
Caddy knows which address the certificate is for. 192.168.1.20 is 192-168-1-20 under the suffix,
and an IPv6 address is its eight four digit groups joined by dashes. A client that does send an
IP address as the server name gets a certificate holding that IP address. A browser opened at an
address sends no server name at all, so Caddy's default_sni names the host's first local IPv4
address in its place (see app.services.caddy_site).

The trust anchor is the root certificate of Caddy's internal CA. Caddy keeps it readable by root
only, so Caddy serves it on a port the published ports never reach, and the backend reads it from
there. The server identity carries its PEM and SHA-256 fingerprint, which apps pin.
"""

import hashlib
import ipaddress
import logging
import time
from dataclasses import dataclass
from typing import Dict, Optional, Union

from app.core.config import settings
from app.core.host_network import isReachableLanAddress, usableHostInfo

logger = logging.getLogger(__name__)

LAN_NAME_SUFFIX = ".lan.kinora.internal"
# How long a fetched root certificate is used before it is read again.
ROOT_REFRESH_SECONDS = 5 * 60
ROOT_FETCH_TIMEOUT_SECONDS = 5
# Distinct names approved while the host's addresses are unknown, kept for FALLBACK_WINDOW_SECONDS.
FALLBACK_NAME_LIMIT = 16
FALLBACK_WINDOW_SECONDS = 24 * 60 * 60
FALLBACK_KEY = "kinora:lan-tls:fallback-names"

IpAddress = Union[ipaddress.IPv4Address, ipaddress.IPv6Address]

PRIVATE_FALLBACK_NETWORKS = tuple(
    ipaddress.ip_network(network) for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")
)


@dataclass(frozen=True)
class RootCertificate:
    """The internal CA's root certificate as PEM text and the SHA-256 of its DER bytes in lowercase hex."""

    pem: str
    sha256: str


def lanName(address: str) -> str:
    """The host name an app sends for a local network address, such as 192-168-1-20.lan.kinora.internal."""
    parsed = ipaddress.ip_address(address)
    if parsed.version == 4:
        label = str(parsed).replace(".", "-")
    else:
        label = parsed.exploded.replace(":", "-")
    return f"{label}{LAN_NAME_SUFFIX}"


def addressOfName(name: Optional[str]) -> Optional[IpAddress]:
    """
    The IP address a certificate name stands for. A name under LAN_NAME_SUFFIX must be spelled
    exactly as lanName spells it. A bare IP address stands for itself. None for any other name.
    """
    text = (name or "").strip().lower().rstrip(".")
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    if text.endswith(LAN_NAME_SUFFIX):
        label = text[: -len(LAN_NAME_SUFFIX)]
        if not label or "." in label:
            return None
        parts = label.split("-")
        try:
            if len(parts) == 4:
                parsed: IpAddress = ipaddress.IPv4Address(".".join(parts))
            elif len(parts) == 8:
                parsed = ipaddress.IPv6Address(":".join(parts))
            else:
                return None
        except ValueError:
            return None
        return parsed if lanName(str(parsed)) == text else None
    try:
        parsed = ipaddress.ip_address(text)
    except ValueError:
        return None
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        return None
    return parsed


def hostLanAddresses() -> Optional[frozenset]:
    """The host's local network addresses from the LAN announcer, or None when they are unknown."""
    info = usableHostInfo()
    if info is None or not info.addresses:
        return None
    return frozenset(
        str(ipaddress.ip_address(entry.address)) for entry in info.addresses if isReachableLanAddress(entry.address)
    )


async def fallbackNameAllowed(address: str) -> bool:
    """
    True while fewer than FALLBACK_NAME_LIMIT distinct addresses were approved inside the window,
    or when the address is already one of them. Allowed when Dragonfly cannot be reached.
    """
    from app.core.cache import getCacheClient

    try:
        client = await getCacheClient()
        if client is None:
            return True
        if await client.sismember(FALLBACK_KEY, address):
            return True
        if await client.scard(FALLBACK_KEY) >= FALLBACK_NAME_LIMIT:
            return False
        await client.sadd(FALLBACK_KEY, address)
        if await client.ttl(FALLBACK_KEY) < 0:
            await client.expire(FALLBACK_KEY, FALLBACK_WINDOW_SECONDS)
        return True
    except Exception as error:
        logger.warning(f"Could not read the list of approved local network names. {error}")
        return True


def isAnnouncedLocalHost(name: Optional[str]) -> bool:
    """Whether name is the .local host name the LAN announcer answers for, such as kinora.local."""
    info = usableHostInfo()
    text = (name or "").strip().lower().rstrip(".")
    return bool(info is not None and info.localHost and text == info.localHost.lower())


async def isCertificateName(name: Optional[str]) -> bool:
    """
    Whether Caddy may issue a certificate for name. The name must be the announced .local host
    name or stand for one of the host's local network addresses. When the LAN announcer cannot see the host's addresses, as on Docker
    Desktop, any private IPv4 or unique local IPv6 address passes, up to FALLBACK_NAME_LIMIT of
    them inside a day.
    """
    if isAnnouncedLocalHost(name):
        return True
    parsed = addressOfName(name)
    if parsed is None or not isReachableLanAddress(str(parsed)):
        return False
    known = hostLanAddresses()
    if known is not None:
        return str(parsed) in known
    if not any(parsed in network for network in PRIVATE_FALLBACK_NETWORKS if network.version == parsed.version):
        return False
    return await fallbackNameAllowed(str(parsed))


def parseRootCertificate(pem: str) -> Optional[RootCertificate]:
    """The root certificate in pem, or None when it is not a single CA certificate."""
    from cryptography import x509
    from cryptography.hazmat.primitives.serialization import Encoding

    try:
        certificate = x509.load_pem_x509_certificate(pem.encode("ascii"))
        constraints = certificate.extensions.get_extension_for_class(x509.BasicConstraints).value
    except ValueError, UnicodeEncodeError, x509.ExtensionNotFound:
        return None
    if not constraints.ca:
        return None
    der = certificate.public_bytes(Encoding.DER)
    return RootCertificate(
        pem=certificate.public_bytes(Encoding.PEM).decode("ascii"), sha256=hashlib.sha256(der).hexdigest()
    )


_rootCache: Dict[str, object] = {"root": None, "fetchedAt": 0.0}


def cachedRootCertificate() -> Optional[RootCertificate]:
    """The root certificate read last, without asking Caddy. None before it was ever read."""
    cached = _rootCache["root"]
    return cached if isinstance(cached, RootCertificate) else None


async def fetchRootCertificate() -> Optional[RootCertificate]:
    """The root certificate as Caddy serves it now, or None when Caddy does not answer with one."""
    from curl_cffi.requests import AsyncSession

    try:
        async with AsyncSession(timeout=ROOT_FETCH_TIMEOUT_SECONDS) as session:
            answer = await session.get(settings.LAN_CERTIFICATE_ROOT_URL)
    except Exception as error:
        logger.debug(f"Caddy's root certificate could not be read. {error}")
        return None
    if answer.status_code != 200:
        return None
    return parseRootCertificate(answer.text)


async def rootCertificate(now: Optional[float] = None) -> Optional[RootCertificate]:
    """
    The internal CA's root certificate, read again once ROOT_REFRESH_SECONDS passed. The last one
    read stays in use while Caddy cannot be reached. None before it was ever read.
    """
    moment = now if now is not None else time.monotonic()
    cached = _rootCache["root"]
    if cached is not None and moment - float(_rootCache["fetchedAt"]) < ROOT_REFRESH_SECONDS:
        return cached  # type: ignore[return-value]
    fetched = await fetchRootCertificate()
    if fetched is not None:
        _rootCache["root"], _rootCache["fetchedAt"] = fetched, moment
        return fetched
    return cached  # type: ignore[return-value]
