"""
Rendezvous through public BitTorrent trackers, so members find each other again after
every address they hold for each other went stale, for example when every member's VPN
reconnected with a new public IP.

Each member announces its mesh port to a few public UDP trackers under a rendezvous info
hash and connects to the addresses the trackers return. The hash is an HMAC of the current
UTC day keyed with the mesh id, which only members know. So outsiders cannot compute it,
it changes every day, and the hashes of two days cannot be linked to each other or to
the mesh. To a tracker it is one more torrent with a few peers.

An address from a tracker is only a hint. The node accepts it only when the certificate it
presents carries the key of a current member, and then runs the usual authentication.

Announces run only in the mesh node, inside the VPN tunnel, rarely, and spaced apart on
each tracker, since trackers throttle repeated announces from one IP. Tracker hosts are
resolved first and refused unless every address is public, like scrape.py does, and peer
addresses that are not public are dropped.
"""

import asyncio
import hashlib
import hmac
import ipaddress
import os
import socket
import struct
import time
import urllib.parse
from typing import List, Optional, Tuple

from app.services.mesh import scrape
from app.services.trackers import PUBLIC_TRACKERS

DEFAULT_TRACKERS = PUBLIC_TRACKERS

RENDEZVOUS_CONTEXT = b"kinora-mesh-rendezvous|v1|"

# Seconds between rendezvous rounds, and the fewest seconds between two rounds when an
# address change asks for one sooner.
ANNOUNCE_INTERVAL = 1800
MIN_ROUND_GAP = 120

# Seconds between two announces to the same tracker, one per mesh, in one round.
TRACKER_SPACING = 30

# Seconds allowed for one announce, from name lookup to the reply.
ANNOUNCE_TIMEOUT = 15

# Peers asked for, and the most kept from one reply.
NUMWANT = 50
MAX_PEERS = 50

UDP_ACTION_ANNOUNCE = 1
EVENT_STARTED = 2

Address = Tuple[str, int]


class RendezvousError(Exception):
    """A tracker announce failed, with the reason."""


def currentDay(now: Optional[float] = None) -> int:
    return int((time.time() if now is None else now) // 86400)


def infoHash(meshUid: str, day: int) -> bytes:
    """The 20-byte rendezvous info hash of a mesh for one UTC day number."""
    digest = hmac.new(bytes.fromhex(meshUid), RENDEZVOUS_CONTEXT + str(day).encode("ascii"), hashlib.sha256)
    return digest.digest()[:20]


def secondsUntilNextDay(now: Optional[float] = None) -> float:
    current = time.time() if now is None else now
    return (currentDay(current) + 1) * 86400 - current


def _allowed(address: str, allowPrivate: bool) -> bool:
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return False
    return parsed.version == 4 and (allowPrivate or parsed.is_global)


async def _resolve(host: str, port: int, allowPrivate: bool) -> str:
    """Resolve a tracker host to one IPv4 address, refusing hosts with any non-public address."""
    if not host:
        raise RendezvousError("the tracker URL has no host")
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, family=socket.AF_INET, type=socket.SOCK_DGRAM)
    except OSError as e:
        raise RendezvousError(f"could not resolve {host}") from e
    addresses = [sockaddr[0] for *_, sockaddr in infos]
    if not addresses:
        raise RendezvousError(f"could not resolve {host}")
    if not all(_allowed(a, allowPrivate) for a in addresses):
        raise RendezvousError(f"{host} resolves to a non-public address")
    return addresses[0]


def parsePeers(reply: bytes, allowPrivate: bool = False) -> List[Address]:
    """The IPv4 peers from a BEP 15 announce reply, keeping only public addresses with a port."""
    peers: List[Address] = []
    for offset in range(20, len(reply) - 5, 6):
        host = socket.inet_ntoa(reply[offset : offset + 4])
        port = struct.unpack(">H", reply[offset + 4 : offset + 6])[0]
        if port and _allowed(host, allowPrivate) and (host, port) not in peers:
            peers.append((host, port))
        if len(peers) >= MAX_PEERS:
            break
    return peers


async def announce(trackerUrl: str, hashBytes: bytes, port: int, allowPrivate: bool = False) -> List[Address]:
    """Announce the mesh port under the hash to one UDP tracker and return the peers it lists."""
    parts = urllib.parse.urlsplit(trackerUrl)
    try:
        trackerPort = parts.port
    except ValueError as e:
        raise RendezvousError("the tracker URL is invalid") from e
    if parts.scheme.lower() != "udp" or not trackerPort:
        raise RendezvousError("only UDP trackers with a port are used for rendezvous")
    try:
        async with asyncio.timeout(ANNOUNCE_TIMEOUT):
            address = await _resolve(parts.hostname or "", trackerPort, allowPrivate)
            loop = asyncio.get_running_loop()
            transport, replies = await loop.create_datagram_endpoint(
                scrape._UdpReplies, remote_addr=(address, trackerPort), family=socket.AF_INET
            )
            try:
                transactionId = struct.unpack(">I", os.urandom(4))[0]
                reply = await scrape._udpExchange(
                    transport,
                    replies,
                    struct.pack(">QII", scrape.UDP_PROTOCOL_ID, scrape.UDP_ACTION_CONNECT, transactionId),
                    transactionId,
                    16,
                )
                if struct.unpack(">I", reply[:4])[0] != scrape.UDP_ACTION_CONNECT:
                    raise RendezvousError("the tracker answered the connect request with another action")
                connectionId = struct.unpack(">Q", reply[8:16])[0]

                transactionId = struct.unpack(">I", os.urandom(4))[0]
                request = struct.pack(
                    ">QII20s20sQQQIIIiH",
                    connectionId,
                    UDP_ACTION_ANNOUNCE,
                    transactionId,
                    hashBytes,
                    os.urandom(20),
                    0,
                    0,
                    0,
                    EVENT_STARTED,
                    0,
                    struct.unpack(">I", os.urandom(4))[0],
                    NUMWANT,
                    port,
                )
                reply = await scrape._udpExchange(transport, replies, request, transactionId, 20)
                if struct.unpack(">I", reply[:4])[0] != UDP_ACTION_ANNOUNCE:
                    raise RendezvousError("the tracker answered the announce with another action")
                return parsePeers(reply, allowPrivate)
            finally:
                transport.close()
    except scrape.ScrapeError as e:
        raise RendezvousError(str(e)) from e
    except TimeoutError as e:
        raise RendezvousError("the tracker did not answer in time") from e
    except OSError as e:
        raise RendezvousError(f"could not reach the tracker. {type(e).__name__}") from e
