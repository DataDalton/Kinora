"""
Connections that hold a local TCP port the mesh node needs to listen on.

Linux refuses to listen on a port while another socket in the network namespace is bound to it,
and every outgoing connection takes its local port from the ephemeral range. A mesh port inside
that range can therefore be held by an outgoing connection, either one of this process, such as
a pooled database connection, or one of another program sharing the namespace, such as
qBittorrent behind the VPN. A connection of this process holds the port until it closes, so the
node shuts it down and its owner reconnects from another port. A connection of another program
is left alone.
"""

import os
import socket
import struct
from dataclasses import dataclass
from typing import Dict, Iterable, Set

TCP_TABLES = ("/proc/net/tcp", "/proc/net/tcp6")
# The st column value of a listening socket in the kernel TCP tables.
LISTEN_STATE = "0A"
OWN_FD_DIRECTORY = "/proc/self/fd"
# SO_LINGER on with a zero timeout, so closing the socket sends a reset and skips TIME_WAIT.
RESET_ON_CLOSE = struct.pack("ii", 1, 0)


@dataclass
class PortHolders:
    """The connections holding a port, split into those of this process and those of other programs."""

    own: int = 0
    other: int = 0


def connectionInodes(port: int, tables: Iterable[str] = TCP_TABLES) -> Set[int]:
    """
    Socket inodes of the connections bound to the local port in this network namespace. Listening
    sockets are left out, and so are sockets in TIME_WAIT. Those belong to no process any more and
    let go of the port on their own within a minute.
    """
    inodes: Set[int] = set()
    for table in tables:
        try:
            with open(table) as rows:
                next(rows, None)
                for row in rows:
                    fields = row.split()
                    if len(fields) < 10 or fields[3] == LISTEN_STATE:
                        continue
                    localPort = int(fields[1].rsplit(":", 1)[1], 16)
                    inode = int(fields[9])
                    if localPort == port and inode:
                        inodes.add(inode)
        except OSError, ValueError, IndexError:
            continue
    return inodes


def ownSocketDescriptors(inodes: Set[int], directory: str = OWN_FD_DIRECTORY) -> Dict[int, int]:
    """The file descriptors of this process that refer to the given socket inodes, mapped to their inode."""
    found: Dict[int, int] = {}
    if not inodes:
        return found
    try:
        names = os.listdir(directory)
    except OSError:
        return found
    for name in names:
        try:
            target = os.readlink(os.path.join(directory, name))
        except OSError:
            continue
        if target.startswith("socket:[") and target.endswith("]"):
            inode = int(target[len("socket:[") : -1])
            if inode in inodes:
                found[int(name)] = inode
    return found


def shutDownDescriptor(descriptor: int) -> bool:
    """
    End the connection behind a descriptor of this process without closing the descriptor
    itself, which stays with its owner. Shutting down the reading side wakes the owner with an end
    of stream and sends nothing, and the owner then closes the socket and reconnects. The zero
    linger makes that close send a reset, so the port is free at once. A close after a normal
    shutdown would leave the socket in TIME_WAIT, which keeps a listener off the port for a minute
    unless both sockets set SO_REUSEADDR. Returns False when the descriptor is no longer a
    connected socket.
    """
    try:
        duplicate = socket.socket(fileno=os.dup(descriptor))
    except OSError:
        return False
    try:
        duplicate.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, RESET_ON_CLOSE)
        duplicate.shutdown(socket.SHUT_RD)
        return True
    except OSError:
        return False
    finally:
        duplicate.close()


def releaseOwnConnections(port: int) -> PortHolders:
    """
    Shut down every connection of this process bound to the local port, and count the connections
    of other programs that hold it as well.
    """
    inodes = connectionInodes(port)
    owned = ownSocketDescriptors(inodes)
    holders = PortHolders(other=len(inodes - set(owned.values())))
    for descriptor in owned:
        if shutDownDescriptor(descriptor):
            holders.own += 1
    return holders
