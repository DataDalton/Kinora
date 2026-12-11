"""
The host's own network addresses, as written by the LAN announcer.

Inside Docker the backend sees only its bridge interfaces, so it cannot list the addresses the
host has on the local network. The announcer service runs with network_mode host, reads the
host's interfaces there and writes them to HOST_FILE in the folder both containers mount,
LAN_DISCOVERY_DIR in the environment and /lan-discovery by default. The backend reads that file
for the local addresses in the server identity and for the on-link prefixes that make a client
local. The backend writes IDENTITY_FILE into the same folder, which the announcer reads to fill
its DNS-SD records, and PORT_MAPPING_FILE, which tells the announcer whether to keep a router port
mapping for the public address. The announcer reports the .local host name it answers for and the
port mapping's state back in HOST_FILE.

Docker Desktop on Windows and macOS runs containers in a virtual machine whose host network is
not the real LAN. The announcer then marks the file unsupported and the backend reports no
local addresses.
"""

import ipaddress
import json
import logging
import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

DEFAULT_DISCOVERY_DIR = "/lan-discovery"
HOST_FILE = "host.json"
IDENTITY_FILE = "identity.json"
PORT_MAPPING_FILE = "port-mapping.json"
# The announcer rewrites the host file on every pass. A file older than this means it stopped,
# and its addresses may no longer be the host's.
HOST_FILE_MAX_AGE_SECONDS = 15 * 60


@dataclass(frozen=True)
class HostAddress:
    """One address on a host interface, with the length of its on-link prefix."""

    address: str
    prefixLength: int
    interface: str = ""

    @property
    def network(self) -> ipaddress.IPv4Network | ipaddress.IPv6Network:
        return ipaddress.ip_network(f"{self.address}/{self.prefixLength}", strict=False)


@dataclass(frozen=True)
class HostInfo:
    """What the announcer last saw on the host network."""

    hostname: str
    httpsPort: int
    supported: bool
    addresses: Tuple[HostAddress, ...] = field(default_factory=tuple)
    updatedAt: float = 0.0
    # The .local host name the announcer answers for, empty while it announces none.
    localHost: str = ""
    # The router port mapping the announcer keeps, see app.services.lan.port_mapping.
    portMapping: Dict[str, Any] = field(default_factory=dict)


def discoveryDir() -> Path:
    """The shared folder, read from the environment so the announcer needs no application settings."""
    return Path(os.environ.get("LAN_DISCOVERY_DIR") or DEFAULT_DISCOVERY_DIR)


_cache: Dict[str, Any] = {"key": None, "info": None}


def parseHostInfo(data: Dict[str, Any]) -> Optional[HostInfo]:
    """The host info in a decoded host file, or None when it is malformed."""
    try:
        addresses = []
        for entry in data.get("addresses") or []:
            address = str(entry["address"])
            ipaddress.ip_address(address)
            addresses.append(HostAddress(address, int(entry["prefixLength"]), str(entry.get("interface") or "")))
        return HostInfo(
            hostname=str(data.get("hostname") or ""),
            httpsPort=int(data.get("httpsPort") or 443),
            supported=bool(data.get("supported")),
            addresses=tuple(addresses),
            updatedAt=float(data.get("updatedAt") or 0),
            localHost=str(data.get("localHost") or ""),
            portMapping=dict(data.get("portMapping") or {}),
        )
    except (KeyError, TypeError, ValueError) as error:
        logger.warning(f"The LAN announcer's host file could not be read. {error}")
        return None


def readHostInfo(now: Optional[float] = None) -> Optional[HostInfo]:
    """
    The announcer's latest host info, or None when there is no current file. Reads the file again
    only when it changed on disk.
    """
    path = discoveryDir() / HOST_FILE
    try:
        stat = path.stat()
    except OSError:
        return None
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    if _cache["key"] != key:
        try:
            info = parseHostInfo(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as error:
            logger.warning(f"The LAN announcer's host file could not be read. {error}")
            info = None
        _cache["key"], _cache["info"] = key, info
    info = _cache["info"]
    if info is None:
        return None
    if (now if now is not None else time.time()) - info.updatedAt > HOST_FILE_MAX_AGE_SECONDS:
        return None
    return info


def usableHostInfo() -> Optional[HostInfo]:
    """The host info when the announcer runs on a host network that is the real LAN."""
    info = readHostInfo()
    return info if info is not None and info.supported else None


def onLinkNetworks() -> Tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    """The on-link prefixes of the host's LAN interfaces, empty when they are unknown."""
    info = usableHostInfo()
    if info is None:
        return ()
    return tuple(entry.network for entry in info.addresses)


def isReachableLanAddress(address: str) -> bool:
    """True for an address another device on the LAN can connect to without an interface scope."""
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return False
    return not (parsed.is_loopback or parsed.is_link_local or parsed.is_multicast or parsed.is_unspecified)


def addressUrl(address: str, port: int, scheme: str = "http") -> str:
    """The server root URL for an address, with IPv6 in brackets and the default port left out."""
    host = f"[{address}]" if ":" in address else address
    defaultPort = 443 if scheme == "https" else 80
    return f"{scheme}://{host}" if port == defaultPort else f"{scheme}://{host}:{port}"


def localAddressUrls(info: Optional[HostInfo] = None) -> List[str]:
    """The LAN URLs the server answers at over HTTPS, IPv4 first, from the host's interfaces."""
    info = info if info is not None else usableHostInfo()
    if info is None or not info.supported:
        return []
    seen = []
    for entry in sorted(info.addresses, key=lambda item: (":" in item.address, item.interface, item.address)):
        if isReachableLanAddress(entry.address):
            url = addressUrl(entry.address, info.httpsPort, "https")
            if url not in seen:
                seen.append(url)
    return seen


def writeJsonAtomically(path: Path, data: Dict[str, Any]) -> None:
    """Write JSON to a temporary file beside the target and rename it over the target."""
    descriptor, temporary = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def writeIdentityFile(identity: Dict[str, Any]) -> bool:
    """
    Hand the announced identity to the announcer. False when the shared folder is missing or not
    writable, which is the case on a stack without the announcer.
    """
    folder = discoveryDir()
    if not folder.is_dir():
        return False
    try:
        writeJsonAtomically(folder / IDENTITY_FILE, identity)
        return True
    except OSError as error:
        logger.warning(f"Could not write the server identity for the LAN announcer. {error}")
        return False


def readIdentityFile() -> Optional[Dict[str, Any]]:
    """The identity the backend last wrote, or None when there is none."""
    try:
        data = json.loads((discoveryDir() / IDENTITY_FILE).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    return data if isinstance(data, dict) and data.get("serverId") else None


def writePortMappingFile(wanted: Dict[str, Any]) -> bool:
    """
    Tell the announcer which router port mapping to keep, {"enabled": bool, "port": int}. False
    when the shared folder is missing or not writable.
    """
    folder = discoveryDir()
    if not folder.is_dir():
        return False
    try:
        path = folder / PORT_MAPPING_FILE
        try:
            if json.loads(path.read_text(encoding="utf-8")) == wanted:
                return True
        except OSError, ValueError:
            pass
        writeJsonAtomically(path, wanted)
        return True
    except OSError as error:
        logger.warning(f"Could not write the port mapping request for the LAN announcer. {error}")
        return False


def readPortMappingFile() -> Dict[str, Any]:
    """The port mapping the backend asked for, disabled when there is no request."""
    try:
        data = json.loads((discoveryDir() / PORT_MAPPING_FILE).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {"enabled": False}
    return data if isinstance(data, dict) else {"enabled": False}
