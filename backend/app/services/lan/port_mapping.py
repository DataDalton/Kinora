"""
Router port mapping over UPnP IGD, kept by the LAN announcer.

When the backend asks for it (see app.core.host_network.PORT_MAPPING_FILE), which it does only
while the public domain points at the internet, the announcer asks the router to forward port 443
on its public address to this host, for TCP and for UDP (HTTP/3). The mapping is leased and
renewed before the lease ends, so it lapses on its own when Kinora stops. When the request goes
away the mapping Kinora made is removed. A router without UPnP, or one that refuses, leaves the
port to be forwarded by hand, and the state says so.

The client covers the few IGD calls this needs. The router is found with an SSDP search, its
description lists the WANIPConnection or WANPPPConnection service, and the calls are SOAP posts
to that service's control URL.
"""

import asyncio
import ipaddress
import logging
import socket
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urljoin, urlsplit

logger = logging.getLogger("kinora.lan.port_mapping")

SSDP_ADDRESS = ("239.255.255.250", 1900)
SEARCH_TARGETS = (
    "urn:schemas-upnp-org:device:InternetGatewayDevice:2",
    "urn:schemas-upnp-org:device:InternetGatewayDevice:1",
)
SERVICE_TYPES = (
    "urn:schemas-upnp-org:service:WANIPConnection:2",
    "urn:schemas-upnp-org:service:WANIPConnection:1",
    "urn:schemas-upnp-org:service:WANPPPConnection:1",
)
SEARCH_SECONDS = 3
REQUEST_TIMEOUT_SECONDS = 8
EXTERNAL_PORT = 443
PROTOCOLS = ("TCP", "UDP")
DESCRIPTION = "Kinora"
LEASE_SECONDS = 3600
# The mapping is renewed once this share of its lease has passed.
RENEW_AFTER_SECONDS = LEASE_SECONDS // 2
# A router that cannot be found or refused is asked again after this long.
RETRY_SECONDS = 10 * 60

# IGD error codes this client acts on.
ERROR_CONFLICT = 718
ERROR_ONLY_PERMANENT_LEASES = 725

STATE_OFF = "off"
STATE_MAPPED = "mapped"
STATE_UNAVAILABLE = "unavailable"
STATE_TAKEN = "taken"
STATE_REFUSED = "refused"


class UpnpError(Exception):
    """A SOAP fault from the router, with the IGD error code when it sent one."""

    def __init__(self, message: str, code: Optional[int] = None):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Gateway:
    """A router's IGD connection service."""

    controlUrl: str
    serviceType: str
    host: str


def searchMessage(target: str) -> bytes:
    return (
        "M-SEARCH * HTTP/1.1\r\n"
        f"HOST: {SSDP_ADDRESS[0]}:{SSDP_ADDRESS[1]}\r\n"
        'MAN: "ssdp:discover"\r\n'
        f"MX: {SEARCH_SECONDS - 1}\r\n"
        f"ST: {target}\r\n\r\n"
    ).encode("ascii")


def parseLocation(response: bytes) -> Optional[str]:
    """The LOCATION header of an SSDP response."""
    for line in response.decode("latin-1", errors="replace").split("\r\n"):
        name, _, value = line.partition(":")
        if name.strip().lower() == "location" and value.strip():
            return value.strip()
    return None


async def searchLocations(timeout: float = SEARCH_SECONDS) -> List[str]:
    """The description URLs of the gateways that answer an SSDP search."""
    loop = asyncio.get_running_loop()
    found: List[str] = []

    class Listener(asyncio.DatagramProtocol):
        def datagram_received(self, data: bytes, addr: Tuple[str, int]) -> None:
            location = parseLocation(data)
            if location and location not in found:
                found.append(location)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
    sock.bind(("0.0.0.0", 0))
    transport, _ = await loop.create_datagram_endpoint(Listener, sock=sock)
    try:
        for target in SEARCH_TARGETS:
            transport.sendto(searchMessage(target), SSDP_ADDRESS)
        await asyncio.sleep(timeout)
    finally:
        transport.close()
    return found


def parseXml(text: bytes):
    from lxml import etree

    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    return etree.fromstring(text, parser=parser)


def localName(element) -> str:
    return element.tag.rsplit("}", 1)[-1] if isinstance(element.tag, str) else ""


def childText(element, name: str) -> str:
    for child in element:
        if localName(child) == name:
            return (child.text or "").strip()
    return ""


def findService(description: bytes, location: str) -> Optional[Gateway]:
    """The first WAN connection service in a device description, preferring newer versions."""
    root = parseXml(description)
    base = location
    for element in root.iter():
        if localName(element) == "URLBase" and (element.text or "").strip():
            base = element.text.strip()
    services: Dict[str, str] = {}
    for element in root.iter():
        if localName(element) != "service":
            continue
        serviceType = childText(element, "serviceType")
        controlUrl = childText(element, "controlURL")
        if serviceType in SERVICE_TYPES and controlUrl:
            services.setdefault(serviceType, urljoin(base, controlUrl))
    for serviceType in SERVICE_TYPES:
        if serviceType in services:
            return Gateway(services[serviceType], serviceType, urlsplit(location).hostname or "")
    return None


def soapEnvelope(serviceType: str, action: str, arguments: Sequence[Tuple[str, Any]]) -> bytes:
    from xml.sax.saxutils import escape

    body = "".join(f"<{name}>{escape(str(value))}</{name}>" for name, value in arguments)
    return (
        '<?xml version="1.0"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
        f'<s:Body><u:{action} xmlns:u="{serviceType}">{body}</u:{action}></s:Body></s:Envelope>'
    ).encode("utf-8")


def parseFault(text: bytes) -> UpnpError:
    try:
        root = parseXml(text)
    except Exception:
        return UpnpError("The router answered with an error.")
    code: Optional[int] = None
    description = ""
    for element in root.iter():
        name = localName(element)
        if name == "errorCode":
            try:
                code = int((element.text or "").strip())
            except ValueError:
                pass
        elif name == "errorDescription":
            description = (element.text or "").strip()
    return UpnpError(description or "The router answered with an error.", code)


class IgdClient:
    """The IGD calls the announcer uses, against one gateway."""

    def __init__(self, gateway: Gateway):
        self.gateway = gateway

    async def call(self, action: str, arguments: Sequence[Tuple[str, Any]] = ()) -> bytes:
        import aiohttp

        headers = {
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPAction": f'"{self.gateway.serviceType}#{action}"',
        }
        timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SECONDS)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                self.gateway.controlUrl,
                data=soapEnvelope(self.gateway.serviceType, action, arguments),
                headers=headers,
            ) as answer:
                text = await answer.read()
                if answer.status >= 400:
                    raise parseFault(text)
                return text

    async def addMapping(self, protocol: str, internalPort: int, internalClient: str, lease: int) -> None:
        await self.call(
            "AddPortMapping",
            (
                ("NewRemoteHost", ""),
                ("NewExternalPort", EXTERNAL_PORT),
                ("NewProtocol", protocol),
                ("NewInternalPort", internalPort),
                ("NewInternalClient", internalClient),
                ("NewEnabled", 1),
                ("NewPortMappingDescription", DESCRIPTION),
                ("NewLeaseDuration", lease),
            ),
        )

    async def deleteMapping(self, protocol: str) -> None:
        await self.call(
            "DeletePortMapping",
            (("NewRemoteHost", ""), ("NewExternalPort", EXTERNAL_PORT), ("NewProtocol", protocol)),
        )

    async def externalAddress(self) -> Optional[str]:
        text = await self.call("GetExternalIPAddress")
        for element in parseXml(text).iter():
            if localName(element) == "NewExternalIPAddress":
                return (element.text or "").strip() or None
        return None


async def findGateway() -> Optional[Gateway]:
    import aiohttp

    timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SECONDS)
    for location in await searchLocations():
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(location) as answer:
                    description = await answer.read()
            gateway = findService(description, location)
        except Exception as error:
            logger.debug(f"The device description at {location} could not be read. {error}")
            continue
        if gateway is not None:
            return gateway
    return None


def addressFacing(gatewayHost: str, addresses: Sequence[Any]) -> Optional[str]:
    """The host's IPv4 address on the router's subnet, else the first IPv4 address."""
    ipv4 = [entry for entry in addresses if ":" not in entry.address]
    try:
        router = ipaddress.ip_address(gatewayHost)
        for entry in ipv4:
            if router in entry.network:
                return entry.address
    except ValueError:
        pass
    return ipv4[0].address if ipv4 else None


class PortMapper:
    """Keeps the router mapping matching the backend's request, one pass at a time."""

    def __init__(self) -> None:
        self.client: Optional[IgdClient] = None
        self.mappedFor: Optional[Tuple[str, int]] = None
        self.lease = LEASE_SECONDS
        self.renewAt = 0.0
        self.retryAt = 0.0
        self.status: Dict[str, Any] = {"state": STATE_OFF, "error": None, "externalAddress": None}

    async def gatewayClient(self) -> Optional[IgdClient]:
        if self.client is None:
            gateway = await findGateway()
            self.client = IgdClient(gateway) if gateway else None
        return self.client

    async def mapAll(self, client: IgdClient, internalClient: str, internalPort: int) -> None:
        for protocol in PROTOCOLS:
            try:
                await client.addMapping(protocol, internalPort, internalClient, self.lease)
            except UpnpError as error:
                if error.code != ERROR_ONLY_PERMANENT_LEASES or self.lease == 0:
                    raise
                # Routers that only keep permanent mappings get one, removed again when Kinora stops asking.
                self.lease = 0
                await client.addMapping(protocol, internalPort, internalClient, self.lease)

    async def keep(
        self, enabled: bool, internalPort: int, addresses: Sequence[Any], now: Optional[float] = None
    ) -> None:
        moment = now if now is not None else time.monotonic()
        if not enabled:
            await self.remove()
            self.status = {"state": STATE_OFF, "error": None, "externalAddress": None}
            return
        if moment < self.retryAt:
            return
        try:
            client = await self.gatewayClient()
            if client is None:
                self.status = {
                    "state": STATE_UNAVAILABLE,
                    "error": "No router on this network answered a UPnP search. Forward port 443 on the router by hand.",
                    "externalAddress": None,
                }
                self.retryAt = moment + RETRY_SECONDS
                return
            internalClient = addressFacing(client.gateway.host, addresses)
            if internalClient is None:
                return
            wanted = (internalClient, internalPort)
            if self.mappedFor == wanted and moment < self.renewAt:
                return
            await self.mapAll(client, internalClient, internalPort)
            self.mappedFor = wanted
            self.renewAt = moment + (RENEW_AFTER_SECONDS if self.lease else RETRY_SECONDS)
            externalAddress = None
            try:
                externalAddress = await client.externalAddress()
            except Exception:
                pass
            self.status = {"state": STATE_MAPPED, "error": None, "externalAddress": externalAddress}
            logger.info(f"The router forwards port {EXTERNAL_PORT} to {internalClient}:{internalPort}")
        except UpnpError as error:
            taken = error.code == ERROR_CONFLICT
            self.status = {
                "state": STATE_TAKEN if taken else STATE_REFUSED,
                "error": (
                    f"Another device already has port {EXTERNAL_PORT} on the router."
                    if taken
                    else f"The router refused to forward port {EXTERNAL_PORT}. {error}"
                ),
                "externalAddress": None,
            }
            self.retryAt = moment + RETRY_SECONDS
        except Exception as error:
            self.client = None
            self.status = {
                "state": STATE_UNAVAILABLE,
                "error": f"The router could not be reached over UPnP. {error}",
                "externalAddress": None,
            }
            self.retryAt = moment + RETRY_SECONDS

    async def remove(self) -> None:
        """Remove the mapping Kinora made, if any."""
        if self.mappedFor is None or self.client is None:
            self.mappedFor = None
            return
        for protocol in PROTOCOLS:
            try:
                await self.client.deleteMapping(protocol)
            except Exception as error:
                logger.debug(f"The {protocol} port mapping was not removed. {error}")
        logger.info(f"The router no longer forwards port {EXTERNAL_PORT} for Kinora")
        self.mappedFor = None
        self.lease = LEASE_SECONDS
