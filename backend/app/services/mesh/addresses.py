"""
Checks on the hosts that members and strangers hand out as addresses.

Every address that came from another instance, a member's peer.address, a mesh address, a
stranger's ghi or a provider entry, passes isPublicHost before Kinora dials it or hands it to
qBittorrent. A host must be a literal IP address that is globally routable, so a record can never
point qBittorrent or the mesh node at loopback, gluetun's control port or a host on the LAN.

allowPrivate is set only by the mesh node's --allow-private-addresses flag and by local tests
that run several instances on one machine.
"""

import ipaddress
from typing import Any

allowPrivate = False


def isPublicHost(host: Any) -> bool:
    """True when host is a literal IP address that is globally routable."""
    if not isinstance(host, str):
        return False
    try:
        parsed = ipaddress.ip_address(host)
    except ValueError:
        return False
    return allowPrivate or parsed.is_global
