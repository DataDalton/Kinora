"""
Tracker scrapes for dead torrent reports and the seeder refresh of shared releases.

A scrape asks a tracker how many seeders and leechers a torrent has, without joining the
swarm. UDP trackers use BEP 15 and HTTP trackers use the scrape convention in BEP 48.

Scrapes run only in the mesh node, which shares gluetun's network namespace, so they leave
through the same VPN tunnel as qBittorrent's own tracker traffic. The backend and the
Celery workers are outside the tunnel and never contact a tracker.

A tracker list comes from a torrent, so every tracker host is resolved first and refused
unless every address is a public one. The connection then goes to that resolved address,
so a tracker URL cannot reach gluetun's control server, the database, or anything else on
a private network. Redirects are not followed and responses are read up to a size limit.
"""

import asyncio
import ipaddress
import os
import socket
import ssl
import struct
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

# Seconds allowed for one tracker, from name lookup to the last byte.
TRACKER_TIMEOUT = 10

# Seconds to wait for each UDP reply, and how many times a UDP request is sent.
UDP_REPLY_TIMEOUT = 4
UDP_ATTEMPTS = 2

# Largest HTTP scrape response read, in bytes.
MAX_HTTP_RESPONSE = 64 * 1024

# Trackers scraped per torrent.
MAX_TRACKERS = 5

UDP_PROTOCOL_ID = 0x41727101980
UDP_ACTION_CONNECT = 0
UDP_ACTION_SCRAPE = 2
UDP_ACTION_ERROR = 3

SCHEMES = ("udp", "http", "https")

# Every datagram goes through the VPN tunnel, whose WireGuard interface carries packets of at
# most TUNNEL_MTU bytes. An IPv6 header and a UDP header come off that, then the 16 byte scrape
# header, and each hash takes 20 bytes, so one request stays in one packet and is never split.
TUNNEL_MTU = 1320
IPV6_UDP_HEADERS = 40 + 8
UDP_SCRAPE_HEADER = 16
UDP_SCRAPE_MAX_HASHES = (TUNNEL_MTU - IPV6_UDP_HEADERS - UDP_SCRAPE_HEADER) // 20


class ScrapeError(Exception):
    """A tracker could not be scraped, with the reason."""


def scrapeableTrackers(entries: List[Dict[str, Any]]) -> List[str]:
    """The UDP and HTTP tracker URLs from qBittorrent's tracker list, without the DHT, PeX and LSD entries."""
    urls: List[str] = []
    for entry in entries or []:
        url = str((entry or {}).get("url") or "").strip()
        if urllib.parse.urlsplit(url).scheme.lower() in SCHEMES and url not in urls:
            urls.append(url)
    return urls[:MAX_TRACKERS]


def _hashBytes(infoHash: str) -> bytes:
    raw = bytes.fromhex(infoHash)
    if len(raw) != 20:
        raise ScrapeError("only version 1 info hashes can be scraped")
    return raw


async def _publicAddress(host: str, port: int, allowPrivate: bool = False) -> Tuple[int, str]:
    """
    Resolve a tracker host and return one address, refusing hosts with any non-public
    address. allowPrivate is for development and tests with a tracker on the local network.
    """
    if not host:
        raise ScrapeError("the tracker URL has no host")
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as e:
        raise ScrapeError(f"could not resolve {host}") from e
    addresses = []
    for family, _type, _proto, _name, sockaddr in infos:
        address = ipaddress.ip_address(sockaddr[0])
        if not address.is_global and not allowPrivate:
            raise ScrapeError(f"{host} resolves to a non-public address")
        addresses.append((family, sockaddr[0]))
    if not addresses:
        raise ScrapeError(f"could not resolve {host}")
    return addresses[0]


# BEP 15


class _UdpReplies(asyncio.DatagramProtocol):
    def __init__(self) -> None:
        self.replies: asyncio.Queue = asyncio.Queue()

    def datagram_received(self, data: bytes, addr: Any) -> None:
        self.replies.put_nowait(data)

    def error_received(self, exc: Exception) -> None:
        self.replies.put_nowait(exc)


async def _udpExchange(transport, replies: _UdpReplies, request: bytes, transactionId: int, minimum: int) -> bytes:
    for _attempt in range(UDP_ATTEMPTS):
        transport.sendto(request)
        try:
            while True:
                reply = await asyncio.wait_for(replies.replies.get(), UDP_REPLY_TIMEOUT)
                if isinstance(reply, Exception):
                    raise ScrapeError(f"the tracker refused the datagram. {reply}")
                if len(reply) >= 8 and struct.unpack(">I", reply[4:8])[0] == transactionId:
                    break
        except TimeoutError:
            continue
        action = struct.unpack(">I", reply[:4])[0]
        if action == UDP_ACTION_ERROR:
            message = reply[8:200].decode("utf-8", "replace")
            raise ScrapeError(f"the tracker returned an error. {message}")
        if len(reply) < minimum:
            raise ScrapeError("the tracker reply is too short")
        return reply
    raise ScrapeError("the tracker did not answer")


async def _scrapeUdp(host: str, port: Optional[int], infoHash: bytes) -> Tuple[int, int]:
    if not port:
        raise ScrapeError("the UDP tracker URL has no port")
    family, address = await _publicAddress(host, port)
    loop = asyncio.get_running_loop()
    transport, replies = await loop.create_datagram_endpoint(_UdpReplies, remote_addr=(address, port), family=family)
    try:
        transactionId = struct.unpack(">I", os.urandom(4))[0]
        reply = await _udpExchange(
            transport,
            replies,
            struct.pack(">QII", UDP_PROTOCOL_ID, UDP_ACTION_CONNECT, transactionId),
            transactionId,
            16,
        )
        if struct.unpack(">I", reply[:4])[0] != UDP_ACTION_CONNECT:
            raise ScrapeError("the tracker answered the connect request with another action")
        connectionId = struct.unpack(">Q", reply[8:16])[0]

        transactionId = struct.unpack(">I", os.urandom(4))[0]
        reply = await _udpExchange(
            transport,
            replies,
            struct.pack(">QII", connectionId, UDP_ACTION_SCRAPE, transactionId) + infoHash,
            transactionId,
            20,
        )
        if struct.unpack(">I", reply[:4])[0] != UDP_ACTION_SCRAPE:
            raise ScrapeError("the tracker answered the scrape request with another action")
        seeders, _completed, leechers = struct.unpack(">III", reply[8:20])
        return seeders, leechers
    finally:
        transport.close()


# BEP 48


def _decode(data: bytes, index: int = 0, depth: int = 0) -> Tuple[Any, int]:
    """Decode one bencoded value starting at index. Returns the value and the index after it."""
    if depth > 8:
        raise ScrapeError("the scrape response is nested too deeply")
    if index >= len(data):
        raise ScrapeError("the scrape response ended early")
    token = data[index : index + 1]
    if token == b"i":
        end = data.index(b"e", index)
        return int(data[index + 1 : end]), end + 1
    if token in (b"l", b"d"):
        index += 1
        items = []
        while data[index : index + 1] != b"e":
            value, index = _decode(data, index, depth + 1)
            items.append(value)
        if token == b"l":
            return items, index + 1
        if len(items) % 2:
            raise ScrapeError("the scrape response has a malformed dictionary")
        return dict(zip(items[::2], items[1::2])), index + 1
    if token.isdigit():
        colon = data.index(b":", index)
        length = int(data[index:colon])
        start = colon + 1
        if start + length > len(data):
            raise ScrapeError("the scrape response ended early")
        return data[start : start + length], start + length
    raise ScrapeError("the scrape response is not bencoded")


def scrapeUrl(announceUrl: str, infoHash: bytes) -> str:
    """The BEP 48 scrape URL for an announce URL, or ScrapeError when the tracker has none."""
    parts = urllib.parse.urlsplit(announceUrl)
    head, _, last = parts.path.rpartition("/")
    if not last.startswith("announce"):
        raise ScrapeError("the tracker has no scrape address")
    path = f"{head}/{last.replace('announce', 'scrape', 1)}"
    query = "&".join(q for q in (parts.query, "info_hash=" + urllib.parse.quote_from_bytes(infoHash, safe="")) if q)
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, query, ""))


def parseHttpScrape(raw: bytes, infoHash: bytes) -> Tuple[int, int]:
    """Seeders and leechers for the hash from a raw HTTP scrape response."""
    head, separator, body = raw.partition(b"\r\n\r\n")
    if not separator:
        raise ScrapeError("the tracker sent an incomplete HTTP response")
    statusLine = head.split(b"\r\n", 1)[0].split()
    if len(statusLine) < 2 or statusLine[1] != b"200":
        raise ScrapeError(
            f"the tracker answered HTTP {statusLine[1].decode('ascii', 'replace') if len(statusLine) > 1 else '?'}"
        )
    try:
        value, _ = _decode(body)
    except (ValueError, IndexError) as e:
        raise ScrapeError("the scrape response is not bencoded") from e
    if not isinstance(value, dict):
        raise ScrapeError("the scrape response is not a dictionary")
    if b"failure reason" in value:
        raise ScrapeError("the tracker refused the scrape")
    files = value.get(b"files")
    stats = files.get(infoHash) if isinstance(files, dict) else None
    if not isinstance(stats, dict):
        # A tracker that does not know the torrent leaves it out of the files dictionary.
        return 0, 0
    seeders, leechers = stats.get(b"complete", 0), stats.get(b"incomplete", 0)
    if not isinstance(seeders, int) or not isinstance(leechers, int) or seeders < 0 or leechers < 0:
        raise ScrapeError("the scrape response has invalid counts")
    return seeders, leechers


async def _scrapeHttp(announceUrl: str, infoHash: bytes) -> Tuple[int, int]:
    url = scrapeUrl(announceUrl, infoHash)
    parts = urllib.parse.urlsplit(url)
    secure = parts.scheme.lower() == "https"
    host = parts.hostname or ""
    port = parts.port or (443 if secure else 80)
    _family, address = await _publicAddress(host, port)
    context = ssl.create_default_context() if secure else None
    reader, writer = await asyncio.open_connection(
        address, port, ssl=context, server_hostname=host if secure else None
    )
    try:
        target = parts.path + ("?" + parts.query if parts.query else "")
        hostHeader = host if parts.port is None else f"{host}:{parts.port}"
        # HTTP/1.0 so the response is never chunked and ends when the tracker closes.
        writer.write(f"GET {target} HTTP/1.0\r\nHost: {hostHeader}\r\nConnection: close\r\n\r\n".encode("ascii"))
        await writer.drain()
        raw = b""
        while len(raw) <= MAX_HTTP_RESPONSE:
            chunk = await reader.read(16384)
            if not chunk:
                break
            raw += chunk
        if len(raw) > MAX_HTTP_RESPONSE:
            raise ScrapeError("the scrape response is too large")
    finally:
        writer.close()
    return parseHttpScrape(raw, infoHash)


async def scrapeTracker(announceUrl: str, infoHash: str) -> Tuple[int, int]:
    """Seeders and leechers one tracker reports for a torrent. Raises ScrapeError."""
    raw = _hashBytes(infoHash)
    parts = urllib.parse.urlsplit(announceUrl)
    scheme = parts.scheme.lower()
    try:
        async with asyncio.timeout(TRACKER_TIMEOUT):
            if scheme == "udp":
                return await _scrapeUdp(parts.hostname or "", parts.port, raw)
            if scheme in ("http", "https"):
                return await _scrapeHttp(announceUrl, raw)
    except TimeoutError as e:
        raise ScrapeError("the tracker did not answer in time") from e
    except (OSError, ssl.SSLError) as e:
        raise ScrapeError(f"could not reach the tracker. {type(e).__name__}") from e
    except ValueError as e:
        raise ScrapeError("the tracker URL is invalid") from e
    raise ScrapeError(f"{scheme} trackers cannot be scraped")


async def scrapeAll(announceUrls: List[str], infoHash: str) -> Tuple[List[Tuple[int, int]], List[str]]:
    """Scrape every tracker at once. Returns the answers and, for trackers that failed, the reasons."""
    urls = [u for u in announceUrls if isinstance(u, str)][:MAX_TRACKERS]
    outcomes = await asyncio.gather(*(scrapeTracker(u, infoHash) for u in urls), return_exceptions=True)
    answers: List[Tuple[int, int]] = []
    errors: List[str] = []
    for url, outcome in zip(urls, outcomes):
        if isinstance(outcome, BaseException):
            host = urllib.parse.urlsplit(url).hostname or "tracker"
            errors.append(f"{host} {outcome if isinstance(outcome, ScrapeError) else type(outcome).__name__}")
        else:
            answers.append(outcome)
    return answers, errors


async def scrapeUdpMany(
    announceUrl: str, infoHashes: List[str], allowPrivate: bool = False
) -> Dict[str, Tuple[int, int]]:
    """
    Seeders and leechers one UDP tracker reports for up to UDP_SCRAPE_MAX_HASHES torrents in
    one request. A hash the reply leaves out is missing from the result. Raises ScrapeError.
    """
    hashes = [h for h in infoHashes if isinstance(h, str)][:UDP_SCRAPE_MAX_HASHES]
    raw = b"".join(_hashBytes(h) for h in hashes)
    parts = urllib.parse.urlsplit(announceUrl)
    try:
        port = parts.port
        if parts.scheme.lower() != "udp" or not port:
            raise ScrapeError("only UDP trackers with a port are scraped in batches")
        async with asyncio.timeout(TRACKER_TIMEOUT):
            family, address = await _publicAddress(parts.hostname or "", port, allowPrivate)
            loop = asyncio.get_running_loop()
            transport, replies = await loop.create_datagram_endpoint(
                _UdpReplies, remote_addr=(address, port), family=family
            )
            try:
                transactionId = struct.unpack(">I", os.urandom(4))[0]
                reply = await _udpExchange(
                    transport,
                    replies,
                    struct.pack(">QII", UDP_PROTOCOL_ID, UDP_ACTION_CONNECT, transactionId),
                    transactionId,
                    16,
                )
                if struct.unpack(">I", reply[:4])[0] != UDP_ACTION_CONNECT:
                    raise ScrapeError("the tracker answered the connect request with another action")
                connectionId = struct.unpack(">Q", reply[8:16])[0]
                transactionId = struct.unpack(">I", os.urandom(4))[0]
                reply = await _udpExchange(
                    transport,
                    replies,
                    struct.pack(">QII", connectionId, UDP_ACTION_SCRAPE, transactionId) + raw,
                    transactionId,
                    20,
                )
                if struct.unpack(">I", reply[:4])[0] != UDP_ACTION_SCRAPE:
                    raise ScrapeError("the tracker answered the scrape request with another action")
            finally:
                transport.close()
    except TimeoutError as e:
        raise ScrapeError("the tracker did not answer in time") from e
    except OSError as e:
        raise ScrapeError(f"could not reach the tracker. {type(e).__name__}") from e
    except ValueError as e:
        raise ScrapeError("the tracker URL is invalid") from e
    # Each answered hash takes 12 bytes, in the order asked, after the 8 byte header.
    result: Dict[str, Tuple[int, int]] = {}
    for index, infoHash in enumerate(hashes[: (len(reply) - 8) // 12]):
        seeders, _completed, leechers = struct.unpack(">III", reply[8 + index * 12 : 20 + index * 12])
        result[infoHash] = (seeders, leechers)
    return result


async def scrapeMany(
    announceUrls: List[str], infoHashes: List[str], allowPrivate: bool = False
) -> Tuple[Dict[str, Tuple[int, int]], List[str]]:
    """
    Scrape many torrents on every UDP tracker, one request per tracker for each group of
    UDP_SCRAPE_MAX_HASHES. Returns the highest seeder and leecher counts any tracker gave
    per hash, and the reasons for requests that failed. Hashes no tracker answered for are
    left out.
    """
    urls = [u for u in announceUrls if isinstance(u, str) and urllib.parse.urlsplit(u).scheme.lower() == "udp"]
    hashes = [h for h in dict.fromkeys(infoHashes) if isinstance(h, str) and len(h) == 40]
    groups = [hashes[i : i + UDP_SCRAPE_MAX_HASHES] for i in range(0, len(hashes), UDP_SCRAPE_MAX_HASHES)]
    best: Dict[str, Tuple[int, int]] = {}
    errors: List[str] = []
    for group in groups:
        outcomes = await asyncio.gather(
            *(scrapeUdpMany(url, group, allowPrivate) for url in urls), return_exceptions=True
        )
        for url, outcome in zip(urls, outcomes):
            if isinstance(outcome, BaseException):
                host = urllib.parse.urlsplit(url).hostname or "tracker"
                errors.append(f"{host} {outcome if isinstance(outcome, ScrapeError) else type(outcome).__name__}")
                continue
            for infoHash, (seeders, leechers) in outcome.items():
                previous = best.get(infoHash, (0, 0))
                best[infoHash] = (max(previous[0], seeders), max(previous[1], leechers))
    return best, errors
