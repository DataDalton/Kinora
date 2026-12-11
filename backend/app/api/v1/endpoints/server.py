"""
Server identity and network settings.

GET /server/identity is public. Apps read it to recognise the same server at any address, before
any token is sent. GET /server/root-certificate is public as well, so any device can download the
certificate it needs to trust this server. The network routes are for administrators.
GET /server/certificate-check is Caddy's on-demand TLS question, answered only to a caller inside
the Docker networks.
"""

import asyncio
import logging
import socket
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

import asyncpg
from curl_cffi.requests import AsyncSession
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from app.api.v1.endpoints.auth import require_permission
from app.core import lan_tls
from app.core.security import encrypt_value
from app.db import get_db
from app.schemas.user import UserWithPermissions
from app.services import caddy_site, cloudflare_dns, network_access, server_identity

logger = logging.getLogger(__name__)

router = APIRouter()

# How long the public address check waits for DNS and for the identity answer.
CHECK_TIMEOUT_SECONDS = 8


class ServerIdentityResponse(BaseModel):
    serverId: str
    name: str
    version: str
    localAddresses: List[str]
    publicAddress: Optional[str] = None
    # The .local host name the server answers to on the local network, None while it announces none.
    localHost: Optional[str] = None
    # PEM of the root certificate the local addresses are served under, and the lowercase hex
    # SHA-256 of its DER bytes. None while the server cannot read it.
    rootCertificate: Optional[str] = None
    rootCertificateSha256: Optional[str] = None


class NetworkSettingsResponse(BaseModel):
    serverId: str
    name: str
    defaultName: str
    publicAddress: str
    localName: str
    defaultLocalName: str
    localHost: Optional[str] = None
    cloudflareTokenSet: bool = False
    localAddresses: List[str]
    announcerRunning: bool
    announcerSupported: bool
    rootCertificateSha256: Optional[str] = None
    # Docker network gateways among the addresses recent sign-ins and this request came from.
    gatewayAddresses: List[str] = []
    # True when every such address is a gateway, so Docker hides the real address of every client.
    onlyGatewayAddresses: bool = False


class NetworkSettingsUpdate(BaseModel):
    name: Optional[str] = Field(None, description="Server name, empty for the host name")
    publicAddress: Optional[str] = Field(None, description="Public address, empty for none")
    localName: Optional[str] = Field(None, description="Name before .local, empty for the default")
    cloudflareToken: Optional[str] = Field(None, description="Cloudflare API token, empty to remove it")


class PublicAddressCheckRequest(BaseModel):
    publicAddress: Optional[str] = Field(None, description="Address to check, the saved one when left out")


class PublicAddressCheckResponse(BaseModel):
    publicAddress: Optional[str] = None
    host: Optional[str] = None
    ipv4: List[str] = []
    ipv6: List[str] = []
    resolves: bool = False
    answers: bool = False
    sameServer: bool = False
    detail: str


@router.get("/identity", response_model=ServerIdentityResponse)
async def get_server_identity(request: Request, response: Response, conn: asyncpg.Connection = Depends(get_db)):
    """
    The server id, name, version, LAN addresses and public address. Needs no sign-in and holds no
    secret. Any origin may read it, so a page served from one address can check another.
    """
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Cache-Control"] = "no-store"
    return await server_identity.identity(conn, request)


@router.get("/root-certificate")
async def download_root_certificate():
    """
    The root certificate of this server's own authority, as a file a device installs to trust
    the server. Needs no sign-in, since a certificate holds no secret.
    """
    root = await lan_tls.rootCertificate()
    if root is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="The certificate is not available yet"
        )
    return Response(
        content=root.pem,
        media_type="application/x-x509-ca-cert",
        headers={"Content-Disposition": 'attachment; filename="kinora-root.crt"', "Cache-Control": "no-store"},
    )


@router.get("/certificate-check", include_in_schema=False)
async def check_certificate_name(request: Request, domain: str = ""):
    """
    Caddy's on-demand TLS question. 200 lets Caddy issue a certificate for domain, which must
    stand for one of the host's local network addresses (see app.core.lan_tls). Caddy asks
    directly, so a request that passed through Caddy's proxy, which adds X-Forwarded-For, is
    refused.
    """
    if request.headers.get("x-forwarded-for") is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
    if not await lan_tls.isCertificateName(domain):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not a local network address of this server")
    return Response(status_code=status.HTTP_200_OK)


async def cloudflareTokenSet(conn: asyncpg.Connection) -> bool:
    return bool(await conn.fetchval("SELECT value FROM app_settings WHERE key = $1", caddy_site.CLOUDFLARE_TOKEN_KEY))


async def saveCloudflareToken(conn: asyncpg.Connection, token: str) -> None:
    """Store the token encrypted after Cloudflare accepts it. An empty token removes it."""
    token = token.strip()
    if not token:
        await conn.execute("DELETE FROM app_settings WHERE key = $1", caddy_site.CLOUDFLARE_TOKEN_KEY)
        return
    if not caddy_site.CLOUDFLARE_TOKEN_PATTERN.match(token):
        raise ValueError("That doesn't look like a Cloudflare API token.")
    try:
        await cloudflare_dns.verifyToken(token)
    except Exception as error:
        raise ValueError(f"Cloudflare didn't accept the token. {error}")
    await conn.execute(
        """
        INSERT INTO app_settings (key, value, value_type, is_encrypted, category, description)
        VALUES ($1, $2, 'string', TRUE, $3, 'Cloudflare API token for the public domain')
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, is_encrypted = TRUE, updated_at = NOW()
        """,
        caddy_site.CLOUDFLARE_TOKEN_KEY,
        encrypt_value(token),
        server_identity.NETWORK_CATEGORY,
    )


async def networkResponse(conn: asyncpg.Connection, request: Request) -> Dict[str, Any]:
    root = await lan_tls.rootCertificate()
    return {
        "serverId": await server_identity.serverId(conn),
        "cloudflareTokenSet": await cloudflareTokenSet(conn),
        **await server_identity.networkSettings(conn, request),
        **server_identity.addressesForDisplay(),
        **await server_identity.clientAddressesSeen(conn, request),
        "rootCertificateSha256": root.sha256 if root else None,
    }


@router.get("/network", response_model=NetworkSettingsResponse)
async def get_network_settings(
    request: Request,
    conn: asyncpg.Connection = Depends(get_db),
    current_user: UserWithPermissions = Depends(require_permission("system.admin")),
):
    """The server name, public address and the LAN addresses the announcer reports."""
    return await networkResponse(conn, request)


@router.put("/network", response_model=NetworkSettingsResponse)
async def update_network_settings(
    body: NetworkSettingsUpdate,
    request: Request,
    conn: asyncpg.Connection = Depends(get_db),
    current_user: UserWithPermissions = Depends(require_permission("system.admin")),
):
    """
    Save the server name, local name, public address and Cloudflare token. An empty value returns
    to the default. Caddy's configuration follows the saved values at once.
    """
    values: Dict[str, str] = {}
    try:
        if body.name is not None:
            values[server_identity.SERVER_NAME_KEY] = server_identity.validateServerName(body.name)
        if body.localName is not None:
            values[server_identity.LOCAL_NAME_KEY] = server_identity.validateLocalName(body.localName)
        if body.publicAddress is not None:
            values[server_identity.PUBLIC_ADDRESS_KEY] = server_identity.validatePublicAddress(body.publicAddress)
        if body.cloudflareToken is not None:
            await saveCloudflareToken(conn, body.cloudflareToken)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error))
    await server_identity.saveNetworkSettings(conn, values)
    try:
        await caddy_site.apply(conn)
    except Exception as error:
        logger.warning(f"Caddy's configuration was not written after saving. {error}")
    caddy_site.requestRefresh()
    return await networkResponse(conn, request)


@router.get("/network/access")
async def get_network_access(
    conn: asyncpg.Connection = Depends(get_db),
    current_user: UserWithPermissions = Depends(require_permission("system.admin")),
):
    """Where the public domain points, whether port 443 answers, and the certificate Caddy serves for it."""
    stored = await server_identity.storedNetworkSettings(conn)
    return await network_access.accessStatus(
        stored.get(server_identity.PUBLIC_ADDRESS_KEY, ""), await cloudflareTokenSet(conn)
    )


async def resolveHost(host: str) -> Dict[str, List[str]]:
    """The IPv4 and IPv6 addresses a host name resolves to from this server."""
    loop = asyncio.get_running_loop()
    found: Dict[str, List[str]] = {"ipv4": [], "ipv6": []}
    try:
        records = await asyncio.wait_for(
            loop.getaddrinfo(host, 443, type=socket.SOCK_STREAM), timeout=CHECK_TIMEOUT_SECONDS
        )
    except OSError, asyncio.TimeoutError:
        return found
    for family, _type, _proto, _name, sockaddr in records:
        bucket = "ipv6" if family == socket.AF_INET6 else "ipv4"
        if sockaddr[0] not in found[bucket]:
            found[bucket].append(sockaddr[0])
    return found


async def fetchIdentity(publicAddress: str) -> Optional[Dict[str, Any]]:
    """The identity the public address answers with, or None when it does not answer one."""
    async with AsyncSession(timeout=CHECK_TIMEOUT_SECONDS, allow_redirects=True, max_redirects=3) as session:
        answer = await session.get(server_identity.identityUrl(publicAddress))
    if answer.status_code != 200:
        return None
    try:
        data = answer.json()
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


@router.post("/network/check", response_model=PublicAddressCheckResponse)
async def check_public_address(
    body: PublicAddressCheckRequest,
    request: Request,
    conn: asyncpg.Connection = Depends(get_db),
    current_user: UserWithPermissions = Depends(require_permission("system.admin")),
):
    """
    Whether the public address resolves and answers as this server, checked from the server itself.
    A router without NAT loopback can fail this check while the address still works from outside.
    """
    try:
        if body.publicAddress is not None and body.publicAddress.strip():
            publicAddress = server_identity.validatePublicAddress(body.publicAddress)
        else:
            publicAddress = (await server_identity.identity(conn, request))["publicAddress"] or ""
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error))
    if not publicAddress:
        return PublicAddressCheckResponse(detail="No public address is set.")

    host = urlsplit(publicAddress).hostname or ""
    addresses = await resolveHost(host)
    result = PublicAddressCheckResponse(publicAddress=publicAddress, host=host, detail="", **addresses)
    result.resolves = bool(addresses["ipv4"] or addresses["ipv6"])
    if not result.resolves:
        result.detail = f"{host} does not resolve from this server."
        return result
    try:
        answered = await fetchIdentity(publicAddress)
    except Exception as error:
        result.detail = f"{publicAddress} did not answer from this server. {error}"
        return result
    if answered is None:
        result.detail = f"{publicAddress} answered, but not as a Kinora server."
        return result
    result.answers = True
    result.sameServer = answered.get("serverId") == await server_identity.serverId(conn)
    result.detail = (
        f"{publicAddress} answers as this server."
        if result.sameServer
        else f"{publicAddress} answers as a different Kinora server."
    )
    return result
