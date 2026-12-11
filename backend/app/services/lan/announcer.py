"""
LAN announcer. Run with python -m app.services.lan.announcer in a container on the host network.

Each pass reads the host's LAN interface addresses, writes them to the host file the backend
reads (see app.core.host_network), and announces the server over mDNS/DNS-SD as a _kinora._tcp
service with A and AAAA records for those addresses. The TXT record holds:

    id       the server id
    name     the server name
    path     the path the server root is served under
    tls         1, since the announced port speaks HTTPS
    version     the Kinora version
    rootsha256  the SHA-256 fingerprint of the root certificate apps pin, when the backend knows it
    host        the .local host name the server answers to, such as kinora.local

The service's host is <localName>.local, the local name from Settings > Network, so a browser on
the network opens https://kinora.local by default. When another Kinora server on the network
already answers to that name, the next free one of <localName>-2 up to <localName>-9 is used. The
name in use goes back to the backend in the host file, as localHost.

The announcer also keeps the router port mapping the backend asks for, see
app.services.lan.port_mapping, and reports its state in the host file.

The announced port is the host port Caddy's HTTPS port is published on, HTTPS_PORT in the
environment. Caddy serves the local network addresses with certificates from its internal CA (see
app.core.lan_tls). The fingerprint is only a hint an app can compare against, since anyone on the
network can announce anything. Apps take the certificate itself from the server.

Docker Desktop on Windows and macOS runs containers in a virtual machine, so the host network
there is the machine's network, which other devices cannot reach. The announcer detects it from
the kernel release, writes the host file marked unsupported, and announces nothing. LAN_ANNOUNCE
set to on announces anyway, for setups such as WSL with mirrored networking, and off turns the
announcement off everywhere.
"""

import asyncio
import ipaddress
import logging
import os
import signal
import socket
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.core.host_network import (
    HOST_FILE,
    HostAddress,
    discoveryDir,
    isReachableLanAddress,
    readIdentityFile,
    readPortMappingFile,
    writeJsonAtomically,
)
from app.services.lan.port_mapping import PortMapper

logger = logging.getLogger("kinora.lan.announcer")

SERVICE_TYPE = "_kinora._tcp.local."
# Seconds between passes. A changed address or name reaches the network within one pass.
PASS_SECONDS = 30
# DNS-SD instance names are a single DNS label.
INSTANCE_NAME_MAX_BYTES = 63
DEFAULT_LOCAL_NAME = "kinora"
# Suffixes tried after the local name when another server already answers to it.
LOCAL_NAME_SUFFIXES = ("",) + tuple(f"-{number}" for number in range(2, 10))
# How long a query for a .local name waits for another responder.
NAME_QUERY_MILLISECONDS = 1500

IF_INET6_PATH = "/proc/net/if_inet6"
KERNEL_RELEASE_PATH = "/proc/sys/kernel/osrelease"
# IPv6 address flags in if_inet6 that rule an address out of the announcement.
IFA_F_TEMPORARY = 0x01
IFA_F_DADFAILED = 0x08
IFA_F_DEPRECATED = 0x20
IFA_F_TENTATIVE = 0x40
EXCLUDED_IPV6_FLAGS = IFA_F_TEMPORARY | IFA_F_DADFAILED | IFA_F_DEPRECATED | IFA_F_TENTATIVE

# Interfaces that are not the LAN. Container bridges and veth pairs, virtual machine bridges, and
# VPN tunnels.
EXCLUDED_INTERFACE_PREFIXES = (
    "lo",
    "docker",
    "br-",
    "veth",
    "virbr",
    "vnet",
    "cni",
    "flannel",
    "cali",
    "vxlan",
    "kube",
    "tun",
    "tap",
    "wg",
    "tailscale",
    "zt",
)


def isLanInterface(name: str) -> bool:
    return bool(name) and not name.startswith(EXCLUDED_INTERFACE_PREFIXES)


def parseIfInet6(text: str) -> List[HostAddress]:
    """
    The stable IPv6 addresses in the text of /proc/net/if_inet6. Each line holds the address in
    hex, the interface index, the prefix length, the scope, the flags and the interface name.
    Temporary privacy addresses, deprecated addresses and addresses still in duplicate address
    detection are left out.
    """
    addresses = []
    for line in text.splitlines():
        fields = line.split()
        if len(fields) < 6:
            continue
        try:
            address = str(ipaddress.IPv6Address(bytes.fromhex(fields[0])))
            prefixLength = int(fields[2], 16)
            flags = int(fields[4], 16)
        except ValueError:
            continue
        if flags & EXCLUDED_IPV6_FLAGS or not isLanInterface(fields[5]):
            continue
        addresses.append(HostAddress(address, prefixLength, fields[5]))
    return addresses


def ipv4Addresses() -> List[HostAddress]:
    """The IPv4 addresses of the host's LAN interfaces."""
    import ifaddr

    addresses = []
    for adapter in ifaddr.get_adapters():
        name = str(adapter.nice_name or adapter.name)
        if not isLanInterface(name):
            continue
        for entry in adapter.ips:
            if isinstance(entry.ip, str):
                addresses.append(HostAddress(entry.ip, int(entry.network_prefix), name))
    return addresses


def ipv6Addresses() -> List[HostAddress]:
    try:
        return parseIfInet6(Path(IF_INET6_PATH).read_text())
    except OSError:
        return []


def lanAddresses() -> List[HostAddress]:
    """The host's LAN addresses that other devices can connect to, IPv4 first."""
    found = [entry for entry in ipv4Addresses() + ipv6Addresses() if isReachableLanAddress(entry.address)]
    unique = {(entry.address, entry.interface): entry for entry in found}
    return sorted(unique.values(), key=lambda entry: (":" in entry.address, entry.interface, entry.address))


def runsOnVirtualMachineHost(kernelRelease: str) -> bool:
    """True when the kernel is Docker Desktop's virtual machine or WSL, whose network is not the LAN."""
    release = kernelRelease.lower()
    return "linuxkit" in release or "microsoft" in release or "wsl" in release


def announceMode() -> str:
    mode = (os.environ.get("LAN_ANNOUNCE") or "auto").strip().lower()
    return mode if mode in ("auto", "on", "off") else "auto"


def isSupported(mode: str, kernelRelease: str) -> bool:
    if mode == "off":
        return False
    if mode == "on":
        return True
    return not runsOnVirtualMachineHost(kernelRelease)


def kernelRelease() -> str:
    try:
        return Path(KERNEL_RELEASE_PATH).read_text().strip()
    except OSError:
        return ""


def httpsPort() -> int:
    try:
        port = int(os.environ.get("HTTPS_PORT") or 443)
    except ValueError:
        return 443
    return port if 0 < port < 65536 else 443


def hostFileContent(
    hostname: str,
    port: int,
    supported: bool,
    addresses: Sequence[HostAddress],
    localHost: str = "",
    portMapping: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    return {
        "hostname": hostname,
        "httpsPort": port,
        "supported": supported,
        "addresses": [
            {"address": entry.address, "prefixLength": entry.prefixLength, "interface": entry.interface}
            for entry in addresses
        ],
        "localHost": localHost,
        "portMapping": portMapping or {},
        "updatedAt": time.time(),
    }


def instanceName(name: str) -> str:
    """The DNS-SD instance label for a server name, cut to the label length limit on a character boundary."""
    label = " ".join(name.replace(".", " ").split()) or "Kinora"
    encoded = label.encode("utf-8")[:INSTANCE_NAME_MAX_BYTES]
    return encoded.decode("utf-8", errors="ignore").strip() or "Kinora"


def txtRecord(serverId: str, name: str, path: str, tls: bool, version: str, rootSha256: str = "") -> Dict[str, str]:
    """The TXT keys of the announcement. rootsha256 is left out when the fingerprint is unknown."""
    record = {"id": serverId, "name": name, "path": path or "/", "tls": "1" if tls else "0", "version": version}
    if rootSha256:
        record["rootsha256"] = rootSha256
    return record


@dataclass(frozen=True)
class Announcement:
    """Everything one DNS-SD registration holds, compared between passes to spot a change."""

    instance: str
    localName: str
    port: int
    addresses: Tuple[str, ...]
    txt: Tuple[Tuple[str, str], ...]


def buildAnnouncement(
    identity: Optional[Dict[str, Any]], hostname: str, port: int, addresses: Sequence[HostAddress]
) -> Optional[Announcement]:
    """The announcement for the current identity and addresses, or None when there is nothing to announce."""
    if not identity or not identity.get("serverId") or not addresses:
        return None
    serverId = str(identity["serverId"])
    name = str(identity.get("name") or "").strip() or hostname.split(".")[0] or "Kinora"
    txt = txtRecord(
        serverId,
        name,
        str(identity.get("path") or "/"),
        True,
        str(identity.get("version") or ""),
        str(identity.get("rootSha256") or ""),
    )
    return Announcement(
        instance=instanceName(name),
        localName=str(identity.get("localName") or "").strip().lower() or DEFAULT_LOCAL_NAME,
        port=port,
        addresses=tuple(entry.address for entry in addresses),
        txt=tuple(sorted(txt.items())),
    )


def interfaceChoice(addresses: Sequence[HostAddress]) -> List[Any]:
    """The zeroconf interfaces to answer on, IPv4 addresses and IPv6 interface indexes."""
    choice: List[Any] = []
    for entry in addresses:
        if ":" in entry.address:
            try:
                index = socket.if_nametoindex(entry.interface)
            except OSError:
                continue
            if index not in choice:
                choice.append(index)
        elif entry.address not in choice:
            choice.append(entry.address)
    return choice


class Announcer:
    """Keeps one DNS-SD registration matching the latest identity and host addresses."""

    def __init__(self) -> None:
        self.zeroconf = None
        self.info = None
        self.current: Optional[Announcement] = None
        self.interfaces: List[Any] = []
        # The .local label in use, such as kinora or kinora-2, and the local name it was chosen for.
        self.hostLabel = ""
        self.labelFor = ""

    @property
    def localHost(self) -> str:
        return f"{self.hostLabel}.local" if self.current is not None and self.hostLabel else ""

    async def nameTakenByOther(self, label: str, ownAddresses: Sequence[str]) -> bool:
        """Whether another responder answers for <label>.local with addresses that are not this host's."""
        try:
            from zeroconf import AddressResolver
        except ImportError:
            return False
        resolver = AddressResolver(f"{label}.local.")
        try:
            await resolver.async_request(self.zeroconf.zeroconf, NAME_QUERY_MILLISECONDS)
        except Exception as error:
            logger.debug(f"The query for {label}.local failed. {error}")
            return False
        answered = set(resolver.parsed_addresses())
        return bool(answered - set(ownAddresses))

    async def chooseHostLabel(self, announcement: Announcement) -> str:
        """The local name, or the first free numbered one when another server answers to it."""
        if self.labelFor == announcement.localName and self.hostLabel:
            return self.hostLabel
        for suffix in LOCAL_NAME_SUFFIXES:
            label = f"{announcement.localName}{suffix}"[:INSTANCE_NAME_MAX_BYTES]
            if not await self.nameTakenByOther(label, announcement.addresses):
                if suffix:
                    logger.info(
                        f"Another server answers to {announcement.localName}.local, so this one uses {label}.local"
                    )
                return label
        return announcement.localName

    def serviceInfo(self, announcement: Announcement, registeredName: Optional[str] = None):
        """
        The zeroconf record. registeredName keeps the name the service holds on the network, which
        differs from the instance name when another responder already used it and zeroconf renamed it.
        """
        from zeroconf import ServiceInfo

        properties = dict(announcement.txt)
        properties["host"] = f"{self.hostLabel}.local"
        return ServiceInfo(
            SERVICE_TYPE,
            registeredName or f"{announcement.instance}.{SERVICE_TYPE}",
            port=announcement.port,
            properties=properties,
            server=f"{self.hostLabel}.local.",
            parsed_addresses=list(announcement.addresses),
        )

    async def stop(self) -> None:
        if self.zeroconf is not None:
            try:
                await self.zeroconf.async_close()
            except Exception as error:
                logger.warning(f"Closing the mDNS responder failed. {error}")
        self.zeroconf, self.info, self.current = None, None, None
        self.hostLabel, self.labelFor = "", ""

    async def apply(self, announcement: Optional[Announcement], interfaces: List[Any]) -> None:
        """Register, update or withdraw the announcement so it matches the arguments."""
        if announcement is None:
            if self.current is not None:
                logger.info("Stopped announcing on the local network")
            await self.stop()
            return
        if self.zeroconf is not None and interfaces != self.interfaces:
            await self.stop()
        if self.zeroconf is None:
            from zeroconf import IPVersion
            from zeroconf.asyncio import AsyncZeroconf

            self.zeroconf = AsyncZeroconf(interfaces=interfaces, ip_version=IPVersion.All)
            self.interfaces = list(interfaces)
        if self.current == announcement:
            return
        label = await self.chooseHostLabel(announcement)
        labelChanged = label != self.hostLabel
        self.hostLabel, self.labelFor = label, announcement.localName
        if (
            self.info is not None
            and self.current is not None
            and self.current.instance == announcement.instance
            and not labelChanged
        ):
            info = self.serviceInfo(announcement, self.info.name)
            await self.zeroconf.async_update_service(info)
        else:
            if self.info is not None:
                await self.zeroconf.async_unregister_service(self.info)
            info = self.serviceInfo(announcement)
            await self.zeroconf.async_register_service(info, allow_name_change=True)
        self.info, self.current = info, announcement
        logger.info(
            f"Announcing {announcement.instance} as {SERVICE_TYPE} and {self.hostLabel}.local on port "
            f"{announcement.port} at {', '.join(announcement.addresses)}"
        )


async def runPass(announcer: Announcer, mode: str, release: str, mapper: Optional[PortMapper] = None) -> None:
    supported = isSupported(mode, release)
    hostname = socket.gethostname()
    port = httpsPort()
    addresses = lanAddresses() if mode != "off" else []
    announcement = buildAnnouncement(readIdentityFile(), hostname, port, addresses) if supported else None
    try:
        await announcer.apply(announcement, interfaceChoice(addresses))
    finally:
        if mapper is not None and supported:
            wanted = bool(readPortMappingFile().get("enabled"))
            await mapper.keep(wanted, port, [entry for entry in addresses if ":" not in entry.address])
        writeHostFile(hostname, port, supported, addresses, announcer.localHost, mapper.status if mapper else None)


def writeHostFile(
    hostname: str,
    port: int,
    supported: bool,
    addresses: Sequence[HostAddress],
    localHost: str,
    portMapping: Optional[Dict[str, Any]],
) -> None:
    folder = discoveryDir()
    if not folder.is_dir():
        return
    try:
        writeJsonAtomically(
            folder / HOST_FILE, hostFileContent(hostname, port, supported, addresses, localHost, portMapping)
        )
    except OSError as error:
        logger.warning(f"Could not write the host addresses for the backend. {error}")


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    mode = announceMode()
    release = kernelRelease()
    if mode == "off":
        logger.info("LAN_ANNOUNCE is off, so the server is not announced on the local network")
    elif not isSupported(mode, release):
        logger.info(
            "This host runs containers in a virtual machine whose network other devices cannot reach, "
            "so the server is not announced on the local network. Apps connect by address instead"
        )
    stopping = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signalNumber in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(signalNumber, stopping.set)
        except NotImplementedError, RuntimeError:
            pass
    announcer = Announcer()
    mapper = PortMapper()
    try:
        while not stopping.is_set():
            try:
                await runPass(announcer, mode, release, mapper)
            except Exception as error:
                logger.warning(f"An announcement pass failed and runs again shortly. {error}")
                await announcer.stop()
            try:
                await asyncio.wait_for(stopping.wait(), timeout=PASS_SECONDS)
            except asyncio.TimeoutError:
                pass
    finally:
        await mapper.remove()
        await announcer.stop()


if __name__ == "__main__":
    asyncio.run(main())
