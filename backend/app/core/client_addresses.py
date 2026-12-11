"""
Client address parsing and classification for IPv4 and IPv6.

A client is local when its address is loopback, link local, in a private IPv4 range, in the IPv6
unique local range, or inside one of the host's own on-link prefixes. The on-link prefixes cover
a home network that hands out global IPv6 addresses, where every device on the LAN has a public
looking address inside the router's delegated prefix.

A gateway address of Kinora's Docker networks is never local. Docker Desktop, rootless Docker and
Docker's userland proxy hand every published port connection to the container from that gateway,
whether it came from the next room or from the internet, so the address says nothing about where
the client is.

Sign-in and join throttling groups IPv6 clients by their /64, because one device can pick any
number of addresses inside the /64 its network hands out.
"""

import ipaddress
from typing import FrozenSet, Iterable, Optional, Union

IpAddress = Union[ipaddress.IPv4Address, ipaddress.IPv6Address]
IpNetwork = Union[ipaddress.IPv4Network, ipaddress.IPv6Network]

LOCAL_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "::1/128",
        "fe80::/10",
        "fc00::/7",
    )
)

# The prefix length one IPv6 subnet hands to its devices.
IPV6_THROTTLE_PREFIX = 64

# The gateways of the fixed IPv6 subnets of kinora-network and kinora-stream in the compose file.
# Docker gives a network's bridge the first address of its subnet. The IPv4 subnets are picked by
# Docker, so their gateway is read from the route table instead.
DOCKER_IPV6_GATEWAYS = frozenset({"fd4b:696e:6f72:1::1", "fd4b:696e:6f72:2::1"})


def parseAddress(address: Optional[str]) -> Optional[IpAddress]:
    """
    The address as an IP address object, or None when it is not one. Brackets around IPv6 and an
    interface scope are dropped, and an IPv4 address mapped into IPv6 becomes the IPv4 address.
    """
    if not address:
        return None
    text = str(address).strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    text = text.split("%", 1)[0]
    try:
        parsed = ipaddress.ip_address(text)
    except ValueError:
        return None
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        return parsed.ipv4_mapped
    return parsed


def normalizeAddress(address: Optional[str]) -> Optional[str]:
    """The canonical text of an address, or the text unchanged when it is not an IP address."""
    parsed = parseAddress(address)
    return str(parsed) if parsed is not None else address


def hostOnLinkNetworks() -> tuple:
    from app.core.host_network import onLinkNetworks

    return onLinkNetworks()


def dockerGateways() -> FrozenSet[str]:
    """The gateway addresses of Kinora's Docker networks, from this container's routes and the compose subnets."""
    from app.core import login_limits

    return frozenset(login_limits.defaultGateways()) | DOCKER_IPV6_GATEWAYS


def isDockerGateway(address: Optional[str]) -> bool:
    """True when the address is a gateway of Kinora's Docker networks, in any spelling."""
    parsed = parseAddress(address)
    return parsed is not None and str(parsed) in dockerGateways()


def isLocalNetworkAddress(address: Optional[str], hostNetworks: Optional[Iterable[IpNetwork]] = None) -> bool:
    """
    True when the address is on the local network. hostNetworks defaults to the host's on-link
    prefixes from the LAN announcer. An address that does not parse is not local, and neither is a
    Docker network gateway.
    """
    parsed = parseAddress(address)
    if parsed is None or str(parsed) in dockerGateways():
        return False
    if any(parsed in network for network in LOCAL_NETWORKS if network.version == parsed.version):
        return True
    networks = hostOnLinkNetworks() if hostNetworks is None else hostNetworks
    return any(parsed in network for network in networks if network.version == parsed.version)


def throttleKey(address: Optional[str]) -> Optional[str]:
    """
    The part of an address that throttling counts against. IPv6 addresses count as their /64 and
    IPv4 addresses as themselves. Text that is not an address is returned unchanged.
    """
    parsed = parseAddress(address)
    if parsed is None:
        return address
    if parsed.version == 6:
        return str(ipaddress.ip_network(f"{parsed}/{IPV6_THROTTLE_PREFIX}", strict=False))
    return str(parsed)


def addressInRanges(address: Optional[str], ranges: Iterable[str]) -> bool:
    """True when the address equals or falls inside any entry, each an address or a CIDR range."""
    parsed = parseAddress(address)
    if parsed is None:
        return False
    for entry in ranges:
        text = str(entry).strip()
        try:
            if "/" in text:
                network = ipaddress.ip_network(text, strict=False)
                if network.version == parsed.version and parsed in network:
                    return True
            elif parseAddress(text) == parsed:
                return True
        except ValueError:
            continue
    return False
