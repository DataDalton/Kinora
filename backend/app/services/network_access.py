"""
How the public domain reaches this server, for Settings > Network.

Three checks, each from the server itself:

    dns          where the domain's records point, and whether that is this server
    port         the router port mapping the announcer keeps, and whether port 443 at the public
                 address answers. A router that does not loop its own public address back inside
                 fails that test even when the port is forwarded, so a failure only means it could
                 not be confirmed from inside.
    certificate  who issued the certificate Caddy serves for the domain, and when a certificate
                 could not be issued, the reason from Caddy's certificate log in plain words.
"""

import asyncio
import json
import logging
import ssl
from collections import deque
from datetime import timezone
from typing import Any, Dict, Optional

from app.core.config import settings
from app.core.host_network import usableHostInfo
from app.services import caddy_site, cloudflare_dns

logger = logging.getLogger(__name__)

CONNECT_TIMEOUT_SECONDS = 5
# Caddy's internal authority names its certificates after itself.
INTERNAL_ISSUER_MARK = "Caddy Local Authority"
# Log lines read from the end of the certificate log.
LOG_TAIL_LINES = 400

CERTIFICATE_PUBLIC = "public"
CERTIFICATE_KINORA = "kinora"
CERTIFICATE_NONE = "none"

# Pieces of Let's Encrypt and Caddy errors, with the plain reason shown for them. The first match wins.
FAILURE_REASONS = (
    ("Timeout during connect", "Let's Encrypt couldn't reach this server. Forward port 443 on the router to it."),
    ("Connection refused", "Let's Encrypt couldn't reach this server. Forward port 443 on the router to it."),
    ("Connection reset", "Let's Encrypt couldn't reach this server. Forward port 443 on the router to it."),
    ("NXDOMAIN", "The domain has no DNS record. Add an A record pointing at this server."),
    ("no valid A records", "The domain has no DNS record. Add an A record pointing at this server."),
    ("rateLimited", "Let's Encrypt's limit for this domain was reached. Kinora tries again later on its own."),
    ("unauthorized", "Let's Encrypt reached a different server at this domain. Check the A record."),
    ("dns", "The Cloudflare token couldn't create the DNS record Let's Encrypt checks. Check its permissions."),
)


def plainReason(error: str) -> str:
    for piece, reason in FAILURE_REASONS:
        if piece.lower() in error.lower():
            return reason
    return error.strip()[:300]


def readLogTail() -> list:
    path = caddy_site.siteDir() / caddy_site.CERTIFICATE_LOG
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            return list(deque(handle, maxlen=LOG_TAIL_LINES))
    except OSError:
        return []


def entryNames(entry: Dict[str, Any]) -> set:
    names = set()
    for key in ("identifier", "subject"):
        if entry.get(key):
            names.add(str(entry[key]).lower())
    for key in ("identifiers", "subjects", "names"):
        for value in entry.get(key) or []:
            names.add(str(value).lower())
    return names


def latestFailure(host: str, lines: Optional[list] = None) -> Optional[str]:
    """
    The plain reason of the latest certificate failure for host, None when the latest event for
    it succeeded or there is none.
    """
    failure: Optional[str] = None
    for line in lines if lines is not None else readLogTail():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or host not in entryNames(entry):
            continue
        if entry.get("level") == "error" and entry.get("error"):
            failure = plainReason(str(entry["error"]))
        elif "obtained successfully" in str(entry.get("msg") or ""):
            failure = None
    return failure


def readServedCertificate(host: str) -> Optional[bytes]:
    """The DER certificate Caddy presents for host, without checking it. None when none is served."""
    import socket

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection((settings.CADDY_TLS_HOST, 443), timeout=CONNECT_TIMEOUT_SECONDS) as raw:
            with context.wrap_socket(raw, server_hostname=host) as connection:
                return connection.getpeercert(binary_form=True)
    except OSError, ssl.SSLError:
        return None


def describeCertificate(der: Optional[bytes]) -> Dict[str, Any]:
    if not der:
        return {"kind": CERTIFICATE_NONE, "issuer": None, "expiresAt": None}
    from cryptography import x509
    from cryptography.x509.oid import NameOID

    certificate = x509.load_der_x509_certificate(der)
    issuerNames = certificate.issuer.get_attributes_for_oid(NameOID.ORGANIZATION_NAME) or (
        certificate.issuer.get_attributes_for_oid(NameOID.COMMON_NAME)
    )
    issuer = str(issuerNames[0].value) if issuerNames else certificate.issuer.rfc4514_string()
    internal = INTERNAL_ISSUER_MARK in certificate.issuer.rfc4514_string()
    return {
        "kind": CERTIFICATE_KINORA if internal else CERTIFICATE_PUBLIC,
        "issuer": "Kinora" if internal else issuer,
        "expiresAt": certificate.not_valid_after_utc.astimezone(timezone.utc).isoformat(),
    }


def portAnswers(address: str, host: str) -> bool:
    """Whether a TLS handshake with host as the name completes at address on port 443."""
    import socket

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection((address, 443), timeout=CONNECT_TIMEOUT_SECONDS) as raw:
            with context.wrap_socket(raw, server_hostname=host):
                return True
    except OSError, ssl.SSLError:
        return False


def hostLanAddresses() -> set:
    info = usableHostInfo()
    return {entry.address for entry in info.addresses} if info else set()


async def accessStatus(publicAddress: str, tokenSet: bool) -> Dict[str, Any]:
    """The domain, port and certificate checks for a saved public address."""
    host = caddy_site.domainHost(publicAddress)
    info = usableHostInfo()
    portMapping = dict(info.portMapping) if info else {}
    if not host:
        return {"host": None, "dns": None, "port": {"mapping": portMapping, "answers": None}, "certificate": None}

    placement = await caddy_site.placeDomain(host)
    publicIp: Optional[str] = None
    if placement.scope == caddy_site.SCOPE_INTERNET:
        try:
            publicIp = await cloudflare_dns.publicIpv4()
        except Exception as error:
            logger.debug(f"The public address could not be read. {error}")
    if placement.scope == caddy_site.SCOPE_INTERNET:
        pointsHere: Optional[bool] = publicIp in placement.addresses if publicIp else None
    elif placement.scope == caddy_site.SCOPE_HOME:
        pointsHere = bool(hostLanAddresses() & set(placement.addresses)) if info else None
    else:
        pointsHere = False

    answers: Optional[bool] = None
    if placement.scope == caddy_site.SCOPE_INTERNET and publicIp:
        answers = await asyncio.to_thread(portAnswers, publicIp, host)

    served = describeCertificate(await asyncio.to_thread(readServedCertificate, host))
    failure = latestFailure(host) if served["kind"] != CERTIFICATE_PUBLIC else None
    return {
        "host": host,
        "dns": {
            "scope": placement.scope,
            "addresses": list(placement.addresses),
            "publicAddress": publicIp,
            "pointsHere": pointsHere,
        },
        "port": {"mapping": portMapping, "answers": answers},
        "certificate": {**served, "failure": failure},
        "cloudflare": {"tokenSet": tokenSet, "record": await cloudflare_dns.latestStatus() if tokenSet else None},
    }
