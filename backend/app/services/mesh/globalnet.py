"""
The global mesh network layer, run inside the mesh node.

Anyone may join the global mesh, so every node in it is treated as possibly malicious. It is
off until the global switch is turned on, and it does nothing while the mesh is off.

Discovery. The node announces the fixed rendezvous hash, see globalrecords.RENDEZVOUS_HASH,
with its mesh port to public UDP trackers from inside the VPN tunnel, and dials the addresses
they return. To a tracker it is one more torrent with peers, and to a peer it shows what any
BitTorrent peer shows, the VPN exit IP and the forwarded port. After the first contact the node
finds the rest by asking known nodes for the nodes nearest its own position and random ones,
see keyspace. There are no hosted servers, relays or bootstrap nodes. The public BitTorrent DHT
is not used, since it did not work from inside the VPN. Anyone can announce to a tracker, so the
addresses dialled at bootstrap are spread over addresses and networks, at most
BOOTSTRAP_PER_ADDRESS per address and BOOTSTRAP_PER_SUBNET per /24, those more trackers listed
first, see _bootstrapAddresses.

Connections. Each node keeps at most MAX_CONNECTIONS global connections whatever the size of
the mesh. It keeps open the NEAR_CONNECTIONS nodes nearest its position and one node from each
of the farthest SPREAD_CONNECTIONS buckets, and opens a few short lived ones for queries, which
close once idle.
The handshake is the invite mesh's with GLOBAL_MESH_UID, except that any key may connect and no
name is sent. An address another node passes on is only a hint. A referral a lookup receives
enters the routing table only once this node dialled it and the handshake finished. A contact
counts as verified once this node reached it itself, and only verified contacts are passed on.
Every address from another node passes addresses.isPublicHost before it is dialled. Global
dials take at most protocol.GLOBAL_HANDSHAKE_TIMEOUT, and one lookup query, its dial included,
at most protocol.GLOBAL_QUERY_TIMEOUT, after which the contact backs off like a failed dial.

Dial-back. A key that connects and names a listening port in its ghi counts as a throwaway key
until this node opened a connection to that port on the address the connection came from and
the node there proved the same key in the challenge, signed over that connection's channel
binding, see protocol, or until its age weight is above the floor, see
quota. Until then it draws on the shared throwaway bucket, never enters the routing table,
gains no key age and stores no provider entries. A dial-back goes only to a host that passes
addresses.isPublicHost, or any address in a test run with private addresses allowed, and one
that failed waits before the next.

Keyspace. The k nodes nearest a hash hold its providers, and the k nodes nearest a record's own
key position hold the record, see keyspace. k comes from the churn this node measures, see
churn. The key intervals this node holds are recomputed each maintenance round, see
_recomputePlacement. Popular hashes get extra copies cached on the
lookup path, on the nearest node that answered without them, for a shorter time.

Announcing. A worker announces this node's own hashes continuously, see provideTick. It takes
the due hashes in batches, groups them by aligned blocks of key positions that hold about k
nodes by the mesh size this node estimates, runs one lookup per block for the twice k nodes
nearest the block's middle, or for the k nearest of the hash when the block holds one, and
gives each node found the hashes it is among the k nearest of in gprov batches of up to
protocol.GLOBAL_MAX_PROVIDE, sent in parallel. Nodes that answered busy are online and get their
batches once their wait is over. A hash that fewer than half of its holders took is tried again
after PROVIDE_RETRY_SECONDS. Every pass checks the provide list against privacy first. A lookup
for providers also counts the entries this node holds itself, since it may be among the nodes
nearest the hash.

Abuse limits, see quota. Queries are counted against a token bucket per key that grows with
the key's age and fairness, and a key out of tokens or a node that is full gets a busy answer.
Storage for others is bounded per author, per relaying key, per key range and in all, and a
batch of records is checked and written in one transaction, see globalrecords.storeIncomingBatch.

Records go out only through GlobalPeer.send, which checks every record against
globalrecords.checkGlobal, and the database paths run globalrecords.outgoingRows first, which
adds the privacy checks for this instance's own records. Two nodes reconcile the key intervals
both hold, as this node sees the keyspace, by range-based set reconciliation, see rangesync.

Other parts of Kinora reach the global mesh through two tables. mesh_global_provide lists the
hashes this node announces, and mesh_global_lookups holds lookups for the node to run.

Throwaway keys. A lookup marked anonymous runs under a key made for that one lookup, see
AnonymousSession, over connections that close once it is done. Such a connection sends no
listening port and no coordinate, never joins the routing table on the far side and is never
kept. The providers of a download, the asks to those providers and the reports held at the
torrent's key position all go through it, so no node can tie this instance's own key to what it
downloads. This instance's own records, signed by its weekly report key, see globalrecords, are
pushed the same way, one session per block of key positions, see pushTick. On the answering side, every throwaway key draws on one shared bucket, see quota. A node that
lists pow lets a throwaway key pay with a proof of work instead, see quota and answerWork. The
session proves work for each hash on each node that lists pow before asking it, and a node
without the capability is asked as before. Throwaway connections over MAX_ANONYMOUS_INBOUND make
room by closing one that used up its proofs, never one opened within POW_GRACE_SECONDS.

Serving strangers. A provider asked with gask answers from globalserve.ServeGate, which admits
strangers within the global caps after the invite members downloading the same torrent. Every
gprov this node sends names only hashes the latest check of mesh_global_provide allowed, and
send refuses any other.

Message types and record kinds added after the first global version go only to nodes that listed
their capability in ghi, see protocol.CAPABILITY_MESSAGES and globalrecords.CAPABILITY_KINDS.

Indexer status. Every STATUS_GOSSIP_INTERVAL the node tells its connected nodes that listed
istat what it sees of the built-in sites, see globaluse.ownIndexerStatus. What a node hears is
kept per key, at most STATUS_KEYS keys and one message per key per STATUS_MIN_GAP, and never
relayed, so the gossip stays bounded whatever the mesh size.

Reconciliation that a holder refuses because the two sides disagree on who holds part of the
interval is split in halves and tried again, see syncInterval.

Provider entries this node holds for others are kept in mesh_global_provider_store and loaded
on start, and this node's own hashes are announced again on start.

Memory. The maps kept per key, key age and the fairness counters, hold at most KEYS_TRACKED
keys. Keys in the routing table or connected stay, and of the rest the newest first seen go
first, since a new key loses little by being forgotten. Sync times hold SYNC_TRACKED intervals,
the least recently synced dropped first, and trust factors the TRUST_TRACKED lowest.
"""

import asyncio
import datetime
import heapq
import hmac
import ipaddress
import json
import logging
import math
import random
import secrets
import time
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from collections import OrderedDict
from app.core.client_addresses import normalizeAddress
from app.core.clock import utcNowNaive

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.services.mesh import (
    addresses,
    churn,
    coords,
    globalrecords,
    globalserve,
    globaluse,
    keyspace,
    protocol,
    quota,
    rangesync,
    records,
    rendezvous,
)
from app.services.mesh.globalrecords import GLOBAL_MESH_UID
from app.services.mesh.identity import Identity, publicKeyHex
from app.services.mesh.keyspace import Answer, Contact
from app.services.mesh.protocol import ProtocolError
from app.services.mesh.records import RecordError
from app.services.mesh.vivaldi import Coordinate

logger = logging.getLogger("kinora.mesh.global")

# Capabilities this version lists in ghi. A message type added later goes only to a node that listed it.
CAPABILITIES = ("find", "provide", "records", "sync", "serve", "istat", "search", "pow")
# Capabilities a throwaway key lists. It only asks, takes the search facts a record lookup
# returns, and proves work where the node asked lists pow.
ANONYMOUS_CAPABILITIES = ("find", "serve", "search", "pow")

# Connections. The most at once, the nearest nodes kept, the far buckets kept one each, and
# seconds an extra connection may stay idle before it closes. The room above the kept ones is
# for the short lived connections of lookups and of the provide worker.
MAX_CONNECTIONS = 48
NEAR_CONNECTIONS = 8
SPREAD_CONNECTIONS = 8
IDLE_EXTRA_SECONDS = 20
# Dials in flight at once.
MAX_DIALS = 12

# Seconds allowed for one request to be answered.
REQUEST_TIMEOUT = 15
# Queries one lookup keeps in flight. Most contacts need a dial first, so a few more than
# keyspace.ALPHA keep a lookup moving past contacts that are gone.
LOOKUP_ALPHA = 5
# Seconds allowed for one gask to a provider, its dial and proof of work included.
ASK_TIMEOUT = 10

# Seconds between rounds of each task, before the test scale is applied.
ANNOUNCE_INTERVAL = rendezvous.ANNOUNCE_INTERVAL
MAINTAIN_INTERVAL = 30
PROVIDE_INTERVAL = 60
PUSH_INTERVAL = 30
SYNC_INTERVAL = 120
LOOKUP_INTERVAL = 2
STATUS_INTERVAL = 20
SAVE_INTERVAL = 120

# Providers are announced again this often and kept this long, and cached copies of a popular
# hash are kept for a shorter time.
PROVIDER_REFRESH_SECONDS = 3600
PROVIDER_TTL_SECONDS = 3 * 3600
CACHE_TTL_SECONDS = 900

# Contacts checked for liveness per maintenance round, own records pushed per round, lookups
# run per round, and rounds one reconciliation may take.
CHECKS_PER_ROUND = 4
PUSH_PER_ROUND = 50
LOOKUPS_PER_ROUND = 5
SYNC_MAX_ROUNDS = 40
# Lookups one push round runs at most, and the interval starts per node kept for sync timing.
PUSH_LOOKUPS_PER_ROUND = 10
SYNC_TRACKED = 4096
# The item sets kept between the rounds of sessions other nodes run, their items in all, the
# seconds one stays unused, and the records read at once to send what the other side lacks.
SYNC_SETS_KEPT = 8
SYNC_SET_ITEMS = 200_000
SYNC_SET_SECONDS = 60
SEND_READ_GROUP = 100

# The provide worker. Due hashes taken per pass, block lookups run at once, gprov requests in
# flight at once, seconds between passes while hashes are due, and seconds before a hash no
# holder took is tried again. The worker waits PROVIDE_INTERVAL once nothing is due. Block
# lookups times LOOKUP_ALPHA plus PROVIDE_PARALLEL stay within the room MAX_CONNECTIONS leaves
# above the kept connections.
PROVIDE_BATCH = 500
PROVIDE_LOOKUPS = 4
PROVIDE_PARALLEL = 8
PROVIDE_PAUSE = 1
PROVIDE_RETRY_SECONDS = 300
# Tries of one gprov batch to a holder that answers busy, and the most seconds waited between them.
PROVIDE_BUSY_TRIES = 3
PROVIDE_BUSY_WAIT = 60

# Keys whose age and fairness counters are kept, and keys whose trust factor is kept.
KEYS_TRACKED = 20000
TRUST_TRACKED = 20000

# Tracker addresses dialled at bootstrap per public address and per /24 network.
BOOTSTRAP_PER_ADDRESS = 2
BOOTSTRAP_PER_SUBNET = 3

# The status names the held key space in parts of the keyspace, the top STATUS_PART_BITS bits of
# a position, for the settings page.
STATUS_PART_BITS = 12
STATUS_PARTS = 1 << STATUS_PART_BITS

# Records returned for one gfind, and contacts kept in the database.
RECORDS_PER_FIND = 20
SAVED_NODES = 2000
SESSIONS_KEPT = 2000

# Maintenance rounds between lookups of this node's own position while the table keeps its size.
SELF_LOOKUP_ROUNDS = 10

# A key whose bucket is this far below empty after busy answers is cut off.
ABUSE_CLOSE_DEBT = 200

# Query costs in tokens.
COST_FIND = 1.0
COST_SYNC = 1.0
COST_ASK = 1.0

# Serving strangers. Seconds between refreshes of the gate from the database, the seconds an
# invite member's download counts for, and asks made per peer lookup at most.
SERVE_INTERVAL = 10
INVITE_FRESH_SECONDS = 300
ASKS_PER_LOOKUP = 24

# Throwaway key dials at once per session on the asking side, enough for the provider and the
# record lookup of one peer lookup at LOOKUP_ALPHA each, and throwaway connections in all on the
# answering side.
ANONYMOUS_DIALS = 12
MAX_ANONYMOUS_INBOUND = 8
# Seconds a new throwaway connection is kept before it may be closed to make room, so it can prove work first.
POW_GRACE_SECONDS = 10

# Indexer status gossip. Seconds between this node's messages, the least seconds between two
# messages from one key, the keys kept, and how far a reported time may be ahead or behind.
STATUS_GOSSIP_INTERVAL = 300
STATUS_MIN_GAP = 120
STATUS_KEYS = 256
STATUS_MAX_AGE_SECONDS = 2 * 86400
STATUS_SKEW_SECONDS = 300

# Halving steps a refused reconciliation interval may take, and sessions one sync round may run.
SYNC_SPLIT_DEPTH = 12
SYNC_SPLIT_SESSIONS = 16


def _short(key: str) -> str:
    return key[:12]


def _queryId() -> str:
    return secrets.token_hex(32)


class GlobalPeer:
    """One authenticated connection to a global node."""

    def __init__(
        self,
        net: "GlobalNetwork",
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        key: str,
        outbound: bool,
        host: str,
        port: Optional[int],
        identity: Optional[Identity] = None,
    ) -> None:
        self.net = net
        self.reader = reader
        self.writer = writer
        self.key = key
        self.outbound = outbound
        self.host = host
        # The node's listening port, dialed or from its ghi.
        self.port = port
        # A throwaway key this side dialed with, see AnonymousSession. None for this node's own key.
        self.identity = identity
        # True on the answering side once the other side's ghi named no port, which throwaway keys do.
        self.anonymousClient = False
        # True once this side reached the node's port itself, by dialing it or by a dial-back, or
        # found its key old enough. Until then an inbound key counts as a throwaway key.
        self.confirmed = outbound
        # Set once a dial-back started for this connection has finished.
        self.dialBackDone: Optional[asyncio.Event] = None
        # Proof of work on the answering side, see answerWork. The seed made for this
        # connection, when it was made, the bits asked with it, and queries left per info hash.
        self.workSeed: Optional[str] = None
        self.workIssued = 0.0
        self.workBits = 0
        self.workCredit: Dict[str, int] = {}
        self.caps: Set[str] = set()
        self.coord: Optional[Coordinate] = None
        self.hello = asyncio.Event()
        self.closed = asyncio.Event()
        self.sendLock = asyncio.Lock()
        self.limiter = protocol.RateLimiter()
        self.pending: Dict[str, asyncio.Future] = {}
        self.pingSentAt: Optional[float] = None
        self.rtt: Optional[float] = None
        self.opened = time.monotonic()
        self.lastUsed = time.monotonic()
        self.closedByUs = False

    @property
    def anonymous(self) -> bool:
        return self.identity is not None

    @property
    def dialer(self) -> str:
        if self.outbound:
            return self.identity.publicKey if self.identity else self.net.selfKey
        return self.key

    async def send(self, message: Dict[str, Any]) -> None:
        """
        Send one message. It stops, so nothing leaves, when a record fails the global checks or
        is of a kind the other side does not hold, when a gprov names a hash this node may not
        announce, when a gstat names a site that is not built in, or when the type is one the
        other side did not list the capability for.
        """
        if self.closed.is_set():
            raise ConnectionError("the connection is closed")
        kind = message["t"]
        needed = protocol.MESSAGE_CAPABILITY.get(kind)
        if needed and needed not in self.caps:
            raise RecordError(f"{kind} goes only to nodes that list {needed}")
        if kind == "gprov" and not message["cache"]:
            if any(h not in self.net.provideAllowed for h in message["hashes"]):
                raise RecordError("gprov names a hash this node may not announce")
        if kind == "gstat" and any(e["site"] not in globalrecords.BUILTIN_SITES for e in message["items"]):
            raise RecordError("gstat names a site that is not built in")
        items = message.get("items") if kind == "grec" else message.get("recs")
        if items:
            # Checking signatures and compressing records is long work, so it runs in a worker thread.
            frame = await asyncio.to_thread(_recordFrame, message, items, set(globalrecords.excludedKinds(self.caps)))
        else:
            frame = protocol.encodeFrame(message, compress=True)
        async with self.sendLock:
            if self.closed.is_set():
                raise ConnectionError("the connection is closed")
            self.writer.write(frame)
            await asyncio.wait_for(self.writer.drain(), protocol.SEND_TIMEOUT)
        self.lastUsed = time.monotonic()

    async def sendSafely(self, message: Dict[str, Any]) -> bool:
        try:
            await self.send(message)
            return True
        except (OSError, TimeoutError, ProtocolError, ConnectionError) as e:
            self.close(f"send failed. {type(e).__name__}", byUs=False)
        except RecordError as e:
            logger.warning(
                f"Kept a message from global node {_short(self.key)} because a record failed the checks. {e}"
            )
        return False

    async def request(self, message: Dict[str, Any], timeout: float = REQUEST_TIMEOUT) -> Optional[Dict[str, Any]]:
        """Send a message with a query id and wait for its answer, or None when none came."""
        future = asyncio.get_running_loop().create_future()
        self.pending[message["q"]] = future
        try:
            if not await self.sendSafely(message):
                return None
            return await asyncio.wait_for(future, timeout)
        except TimeoutError:
            return None
        finally:
            self.pending.pop(message["q"], None)
            self.lastUsed = time.monotonic()

    def close(self, reason: str, byUs: bool = True) -> None:
        if self.closed.is_set():
            return
        self.closedByUs = byUs
        self.closed.set()
        logger.debug(f"Closed the global connection with {_short(self.key)}. {reason}")
        for future in self.pending.values():
            if not future.done():
                future.cancel()
        transport = self.writer.transport
        if transport and not transport.is_closing():
            transport.abort()

    async def run(self) -> None:
        keepalive = asyncio.create_task(self._keepalive())
        reason = "connection ended"
        try:
            if self.anonymous:
                hello = {"t": "ghi", "caps": list(ANONYMOUS_CAPABILITIES), "port": None, "coord": None}
            else:
                hello = {
                    "t": "ghi",
                    "caps": list(CAPABILITIES),
                    "port": self.net.listenPort(),
                    "coord": self.net.ownCoord(),
                }
            await self.send(hello)
            while not self.closed.is_set():
                message = await asyncio.wait_for(
                    protocol.readFrame(self.reader, allowCompressed=True), protocol.IDLE_TIMEOUT
                )
                if not self.limiter.allow():
                    raise ProtocolError("message rate limit passed")
                await self._handle(message)
        except ProtocolError as e:
            reason = f"protocol error. {e}"
        except TimeoutError:
            reason = "no messages before the idle timeout"
        except (EOFError, OSError, ConnectionError) as e:
            reason = f"connection lost. {type(e).__name__}"
        except asyncio.CancelledError:
            reason = "stopped"
            raise
        except Exception as e:
            logger.exception(f"Global connection with {_short(self.key)} failed")
            reason = f"internal error. {type(e).__name__}"
        finally:
            keepalive.cancel()
            byUs = self.closedByUs
            self.close(reason, byUs=byUs)
            self.net.unregister(self, lost=not byUs)

    async def _keepalive(self) -> None:
        while not self.closed.is_set():
            await asyncio.sleep(self.net.pingInterval)
            self.pingSentAt = time.monotonic()
            await self.sendSafely({"t": "gping"})

    async def _handle(self, message: Dict[str, Any]) -> None:
        kind = message["t"]
        if kind not in protocol.GLOBAL_ALL_MESSAGES:
            if kind == "error":
                raise ConnectionError(message["reason"])
            raise ProtocolError(f"{kind} is not allowed in the global mesh")
        if kind != "ghi" and not self.hello.is_set():
            raise ProtocolError("expected ghi first")
        if kind == "ghi":
            if self.hello.is_set():
                raise ProtocolError("ghi was already sent")
            self.caps = set(message["caps"])
            if not self.outbound:
                self.port = message["port"]
                self.anonymousClient = message["port"] is None
            self.coord = Coordinate.fromList(message["coord"])
            self.hello.set()
            self.net.onHello(self)
        elif kind == "gping":
            # A coordinate could tie a throwaway key to this node's own, so none goes with one.
            await self.send({"t": "gpong", "coord": None if self.anonymous else self.net.ownCoord()})
        elif kind == "gpong":
            if self.pingSentAt is not None:
                self.rtt = time.monotonic() - self.pingSentAt
                self.pingSentAt = None
                self.coord = Coordinate.fromList(message["coord"]) or self.coord
                self.net.onRtt(self)
        elif kind in ("gfound", "gack", "gbusy", "gserve", "gpow") or (
            kind == "gsync" and message["q"] in self.pending
        ):
            future = self.pending.get(message["q"]) if message.get("q") else None
            if future is not None and not future.done():
                future.set_result(message)
        elif self.anonymous:
            # A throwaway key only asks, so it answers nothing.
            return
        elif kind == "gask":
            await self.net.answerAsk(self, message)
        elif kind == "gstat":
            self.net.answerStatus(self, message)
        elif kind == "gfind":
            await self.net.answerFind(self, message)
        elif kind == "gprov":
            await self.net.answerProvide(self, message)
        elif kind == "grec":
            await self.net.answerRecords(self, message)
        elif kind == "gsync":
            await self.net.answerSync(self, message)
        elif kind == "gwant":
            await self.net.answerWant(self, message)
        elif kind == "gwork":
            await self.net.answerWork(self, message)


class GlobalNetwork:
    """The global mesh side of the mesh node."""

    def __init__(
        self,
        node: Any,
        trackers: List[str],
        allowPrivate: bool = False,
        scale: float = 1.0,
        pingInterval: Optional[float] = None,
    ) -> None:
        self.node = node
        self.trackers = trackers
        self.allowPrivate = allowPrivate
        self.scale = scale
        self.pingInterval = pingInterval or protocol.PING_INTERVAL
        self.active = False
        self.selfKey: Optional[str] = None
        self.table: Optional[keyspace.RoutingTable] = None
        self.providers = keyspace.ProviderStore()
        self.churn = churn.ChurnEstimator(PROVIDER_REFRESH_SECONDS * scale)
        self.estimate: Optional[churn.ChurnEstimate] = None
        self.k = churn.K_DEFAULT
        # Quotas run on the same time scale as the intervals, so a scaled test node is not starved.
        self.quotas = quota.KeyQuotas(
            perMinute=quota.QUERIES_PER_MINUTE / scale,
            burstSeconds=quota.BURST_SECONDS * scale,
            floorPerMinute=quota.QUERIES_FLOOR_PER_MINUTE / scale,
        )
        # The own buckets of throwaway keys, at the floor rate. They only limit how fast one
        # connection draws on the shared bucket, so they start full.
        self.throwawayQuotas = quota.KeyQuotas(
            perMinute=quota.QUERIES_FLOOR_PER_MINUTE / scale,
            burstSeconds=quota.BURST_SECONDS * scale,
            floorPerMinute=quota.QUERIES_FLOOR_PER_MINUTE / scale,
            startFull=True,
        )
        self.selfLookupSize = -1
        self.selfLookupRound = 0
        self.admission = quota.Admission()
        self.limits = quota.StorageLimits(64 * 1024 * 1024)
        self.peers: Dict[str, GlobalPeer] = {}
        self.dialing: Set[str] = set()
        self.dialSlots = asyncio.Semaphore(MAX_DIALS)
        self.retryAt: Dict[Any, float] = {}
        self.failuresInRow: Dict[Any, int] = {}
        # Key age and fairness, by key. firstSeen is wall time.
        self.firstSeen: Dict[str, float] = {}
        # When this node first saw a record by a key that never connected, such as another
        # node's report key, in wall time. It only ages that key's records, see recordWeight.
        self.authorSeen: Dict[str, float] = {}
        # This instance's report keys, see globalrecords.ownKeys, read again each push round.
        self.ownAuthors: Set[str] = set()
        self.answered: Dict[str, int] = {}
        self.asked: Dict[str, int] = {}
        # The key intervals this node holds, and the sorted positions of the nodes it knows with
        # its own, as of the last _recomputePlacement.
        self.heldIntervals: keyspace.Intervals = []
        self.placementIds: List[int] = []
        self.lastSynced: "OrderedDict[Tuple[str, int], float]" = OrderedDict()
        # The items of the reconciliation sessions other nodes run with this one, with when each was last used.
        self.syncSets: "OrderedDict[Tuple[str, ...], Tuple[float, rangesync.ItemSet]]" = OrderedDict()
        # The sessions saveTick last wrote.
        self.savedSessions: Optional[List[Any]] = None
        self.checkSoon: Set[str] = set()
        self.stats: Dict[str, Any] = {
            "lookups": 0,
            "lookups_found": 0,
            "rounds": 0,
            "busy_sent": 0,
            "busy_received": 0,
            "records_received": 0,
            "records_refused": 0,
            "records_pushed": 0,
            "providers_announced": 0,
            "syncs": 0,
            "sync_records_sent": 0,
            "sync_records_wanted": 0,
            "sync_refused": 0,
            "sync_splits": 0,
            "anonymous_lookups": 0,
            "anonymous_served": 0,
            "asks_sent": 0,
            "asks_admitted": 0,
            "asks_busy": 0,
            "status_sent": 0,
            "status_received": 0,
            "status_dropped": 0,
            "providers_restored": 0,
            "provides_refused": 0,
            "reports_fetched": 0,
            "searches_fetched": 0,
            "release_facts_fetched": 0,
            "work_challenges": 0,
            "work_accepted": 0,
            "work_refused": 0,
            "work_served": 0,
            "work_solved": 0,
            "work_unsolved": 0,
            "anonymous_evicted": 0,
            "dial_backs": 0,
            "dial_backs_confirmed": 0,
            "dial_backs_failed": 0,
            "major_refused": 0,
        }
        self.tracker: Dict[str, Any] = {"at": None, "answered": 0, "addresses": 0}
        self.error: Optional[str] = None
        self.rng = random.Random()
        # Throwaway keys share one bucket here, on the same time scale as the other quotas.
        self.anonymousQuota = quota.KeyQuotas(
            perMinute=quota.ANONYMOUS_PER_MINUTE / scale,
            burstSeconds=quota.BURST_SECONDS * scale,
            floorPerMinute=quota.ANONYMOUS_PER_MINUTE / scale,
        )
        # Records pushed under throwaway keys share a bucket of their own of the same size.
        self.anonymousPushQuota = quota.KeyQuotas(
            perMinute=quota.ANONYMOUS_PER_MINUTE / scale,
            burstSeconds=quota.BURST_SECONDS * scale,
            floorPerMinute=quota.ANONYMOUS_PER_MINUTE / scale,
        )
        self.reputation = quota.ReputationCache(ttl=max(1.0, quota.REPUTATION_TTL_SECONDS * scale))
        # The proof of work difficulty this node asks throwaway keys for, on the same time scale.
        self.work = quota.WorkGate(
            freePerMinute=quota.POW_FREE_PER_MINUTE / scale,
            windowSeconds=max(1.0, quota.POW_WINDOW_SECONDS * scale),
        )
        # Trust factors below one from spot checks, by key, see globaluse.
        self.trust: Dict[str, float] = {}
        # The hashes this node may announce as a provider, from the latest check of mesh_global_provide.
        self.provideAllowed: Set[str] = set()
        self.gate = globalserve.ServeGate(admitSeconds=self.interval(globalserve.ADMIT_SECONDS))
        # What connected nodes said about the built-in sites, by key, as site -> (state, changed time).
        self.indexerViews: "OrderedDict[str, Dict[str, Tuple[str, int]]]" = OrderedDict()
        self.statusHeardAt: Dict[str, float] = {}
        self.statusSentAt = -math.inf

    # Settings and lifecycle

    def interval(self, seconds: float) -> float:
        return max(0.5, seconds * self.scale)

    def listenPort(self) -> Optional[int]:
        return self.node.port

    def ownCoord(self) -> Optional[List[float]]:
        return self.node.vivaldi.coordinate.asList()

    def _reputationOf(self, key: str) -> Tuple[float, float]:
        """Weight and fairness of a key, kept in the reputation cache for a short time."""

        def compute() -> Tuple[float, float]:
            weight = quota.keyWeight(self.firstSeen.get(key)) * self.trust.get(key, 1.0)
            return (
                max(quota.KEY_MIN_WEIGHT * quota.TRUST_FLOOR, weight),
                quota.fairness(self.answered.get(key, 0), self.asked.get(key, 0)),
            )

        return self.reputation.get(key, compute)

    def weight(self, key: str) -> float:
        return self._reputationOf(key)[0]

    def recordWeight(self, key: str) -> float:
        """
        The weight of a record's author. A key that connected weighs by its age as a connection,
        any other by the age of its records as this node saw them over AUTHOR_MATURE_DAYS, both
        with its trust.
        """
        if key in self.firstSeen or key not in self.authorSeen:
            return self.weight(key)
        weight = quota.keyWeight(self.authorSeen[key], matureDays=quota.AUTHOR_MATURE_DAYS) * self.trust.get(key, 1.0)
        return max(quota.KEY_MIN_WEIGHT * quota.TRUST_FLOOR, weight)

    def ownKeys(self) -> Set[str]:
        """Every key this instance's own records may carry, its mesh key and its report keys."""
        return self.ownAuthors | ({self.selfKey} if self.selfKey else set())

    def _noteAuthors(self, found: Iterable[Any]) -> None:
        """Note when this node first saw a record by each key that never connected, for recordWeight."""
        now = time.time()
        for record in found:
            if record.author not in self.firstSeen and record.author not in self.authorSeen:
                self.authorSeen[record.author] = now

    def fairnessOf(self, key: str) -> float:
        return self._reputationOf(key)[1]

    def throwaway(self, peer: GlobalPeer) -> bool:
        """Whether a connected key counts as a throwaway key here, see the dial-back in the module docstring."""
        if peer.anonymousClient:
            return True
        return not peer.confirmed and quota.keyWeight(self.firstSeen.get(peer.key)) <= quota.KEY_MIN_WEIGHT

    def _addressAllowed(self, host: str) -> bool:
        """Whether an address from another node may be dialled, see addresses.isPublicHost."""
        try:
            parsed = ipaddress.ip_address(host)
        except ValueError:
            return False
        return parsed.version == 4 and (self.allowPrivate or addresses.isPublicHost(host))

    def servesHello(self, hello: Dict[str, Any]) -> bool:
        return self.active and hmac.compare_digest(protocol.helloTag(GLOBAL_MESH_UID, hello["nonce"]), hello["tag"])

    async def refresh(self) -> None:
        """Turn the global side on or off to match the settings and the node."""
        if not self.node.active and not self.active:
            return
        async with self.node.pool.acquire() as conn:
            settings = await globalrecords.globalSettings(conn)
        on = bool(self.node.active and self.node.identity and globalrecords.globalOn(settings) and self.node.port)
        self.limits = globalrecords.storageLimits(settings)
        if on and not self.active:
            await self._start()
        elif not on and self.active:
            await self.stop("The global mesh is turned off")
        elif on and self.selfKey != self.node.identity.publicKey:
            await self.stop("The mesh identity changed")
            await self._start()

    async def _start(self) -> None:
        self.selfKey = self.node.identity.publicKey
        self.table = keyspace.RoutingTable(self.selfKey)
        self.providers = keyspace.ProviderStore()
        self.churn = churn.ChurnEstimator(self.interval(PROVIDER_REFRESH_SECONDS))
        self.savedSessions = None
        async with self.node.pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT public_key, host, port, verified, first_seen_at, answered, asked, coord FROM mesh_global_nodes "
                "ORDER BY last_seen_at DESC NULLS LAST LIMIT $1",
                SAVED_NODES,
            )
            sessions = await conn.fetch(
                "SELECT public_key, started_at, ended_at, departed FROM mesh_global_sessions "
                "WHERE started_at > (NOW() AT TIME ZONE 'UTC') - INTERVAL '14 days' ORDER BY started_at"
            )
            stored = await conn.fetch(
                "SELECT info_hash, public_key, host, port, expires_at, weight, cached FROM mesh_global_provider_store "
                "WHERE expires_at > (NOW() AT TIME ZONE 'UTC')"
            )
            # This node's own hashes are announced again, since holders may have lost them meanwhile.
            await conn.execute("UPDATE mesh_global_provide SET announced_at = NULL")
            self.trust = _lowestTrust(await globaluse.trustFactors(conn))
            # Record authors age from the first of their records this node still holds, so a restart keeps their weight.
            authors = await conn.fetch(
                """
                SELECT author_key, MIN(seen) AS seen FROM (
                    SELECT author_key, received_at AS seen FROM mesh_global_records WHERE NOT own
                    UNION ALL SELECT author_key, fetched_at FROM mesh_global_reports
                ) seenRows GROUP BY author_key ORDER BY seen LIMIT $1
                """,
                KEYS_TRACKED,
            )
            # The usage counters are rebuilt once per start, in case rows were removed while the node was off.
            await globalrecords.recountUsage(conn)
        self.reputation.invalidate()
        self.stats["providers_restored"] = self.providers.load(
            (
                r["info_hash"],
                r["public_key"],
                r["host"],
                r["port"],
                r["expires_at"].replace(tzinfo=datetime.timezone.utc).timestamp(),
                float(r["weight"]),
                bool(r["cached"]),
            )
            for r in stored
            if r["public_key"] != self.selfKey and self._addressAllowed(r["host"])
        )
        for row in rows:
            first = row["first_seen_at"].replace(tzinfo=datetime.timezone.utc).timestamp()
            self.firstSeen[row["public_key"]] = first
            self.answered[row["public_key"]] = int(row["answered"])
            self.asked[row["public_key"]] = int(row["asked"])
            if self._addressAllowed(row["host"]):
                coord = row["coord"] if isinstance(row["coord"], list) else None
                self.table.add(row["public_key"], row["host"], row["port"], False, coord, first)
        for row in authors:
            if row["author_key"] not in self.firstSeen and row["author_key"] not in self.ownKeys():
                self.authorSeen[row["author_key"]] = row["seen"].replace(tzinfo=datetime.timezone.utc).timestamp()
        self.churn.load(
            [
                (
                    r["public_key"],
                    r["started_at"].replace(tzinfo=datetime.timezone.utc).timestamp(),
                    r["ended_at"].replace(tzinfo=datetime.timezone.utc).timestamp() if r["ended_at"] else None,
                    r["departed"],
                )
                for r in sessions
                if r["ended_at"] is not None
            ]
        )
        self.active = True
        self.error = None
        self._recomputePlacement()
        logger.info(
            f"Global mesh on. {len(self.table)} known node(s) and {self.stats['providers_restored']} "
            "provider entries loaded"
        )

    async def stop(self, reason: str) -> None:
        if self.active:
            logger.info(f"Global mesh off. {reason}")
        self.active = False
        self.syncSets.clear()
        for peer in list(self.peers.values()):
            peer.close(reason)
        self.peers.clear()
        self.gate.update(False, globalserve.Caps(), {}, {}, {})
        self.provideAllowed = set()
        if self.node.pool is not None and not self.node.networkLost:
            try:
                async with self.node.pool.acquire() as conn:
                    await coords.clearGlobal(conn)
                    await globalserve.clear(conn)
                    await conn.execute(
                        "UPDATE mesh_settings SET global_status = NULL, global_status_at = (NOW() AT TIME ZONE 'UTC') WHERE id = 1"
                    )
            except Exception as e:
                logger.debug(f"Could not clear the global status. {type(e).__name__} {e}")

    async def run(self) -> None:
        loops = [
            ("global maintain", MAINTAIN_INTERVAL, self.maintainTick),
            ("global push", PUSH_INTERVAL, self.pushTick),
            ("global sync", SYNC_INTERVAL, self.syncTick),
            ("global lookups", LOOKUP_INTERVAL, self.lookupTick),
            ("global status", STATUS_INTERVAL, self.statusTick),
            ("global save", SAVE_INTERVAL, self.saveTick),
            ("global serve", SERVE_INTERVAL, self.serveTick),
        ]
        runners = [asyncio.create_task(self._loop(name, self.interval(every), tick)) for name, every, tick in loops]
        runners.append(asyncio.create_task(self._announceLoop()))
        runners.append(asyncio.create_task(self._provideLoop()))
        try:
            while True:
                await self.node._guarded("global lifecycle", self.refresh)
                await asyncio.sleep(2)
        finally:
            for runner in runners:
                runner.cancel()

    async def _loop(self, name: str, interval: float, tick: Any) -> None:
        while True:
            await asyncio.sleep(interval)
            if self.active:
                await self.node._guarded(name, tick)

    # Discovery

    async def _announceLoop(self) -> None:
        while True:
            if self.active and self.trackers and self.node.port:
                await self.node._guarded("global announce", self.announceTick)
                await asyncio.sleep(self.interval(ANNOUNCE_INTERVAL))
            else:
                await asyncio.sleep(2)

    async def announceTick(self) -> None:
        """Announce the rendezvous hash with the mesh port to each tracker, and dial the addresses they list."""
        port = self.node.port
        lists: List[List[Tuple[str, int]]] = []
        answered = 0
        for index, url in enumerate(self.trackers):
            if index:
                await asyncio.sleep(min(rendezvous.TRACKER_SPACING, self.interval(rendezvous.TRACKER_SPACING)))
            try:
                listed = await rendezvous.announce(url, globalrecords.RENDEZVOUS_HASH, port, self.allowPrivate)
                answered += 1
            except rendezvous.RendezvousError as e:
                logger.info(f"Global announce to {url} failed. {e}")
                continue
            lists.append(listed)
        own = (self.node.publicHost, port)
        found = [a for a in self._bootstrapAddresses(lists) if a != own]
        self.tracker = {
            "at": utcNowNaive().isoformat(),
            "answered": answered,
            "trackers": len(self.trackers),
            "addresses": len(found),
        }
        logger.info(
            f"Global announce. {answered} of {len(self.trackers)} trackers answered with {len(found)} address(es)"
        )
        connected = {(p.host, p.port) for p in self.peers.values()}
        for host, addressPort in found[: MAX_CONNECTIONS // 2]:
            if (host, addressPort) in connected or not self._due(("addr", host, addressPort)):
                continue
            self.node.spawn(self._dialAddress(host, addressPort))

    def _bootstrapAddresses(self, lists: List[List[Tuple[str, int]]]) -> List[Tuple[str, int]]:
        """
        The tracker addresses to dial, in order. Addresses more trackers listed come first and
        the rest in random order, each public address at most BOOTSTRAP_PER_ADDRESS times and
        each /24 network at most BOOTSTRAP_PER_SUBNET times, and only addresses that pass
        addresses.isPublicHost.
        """
        listedBy: Dict[Tuple[str, int], int] = {}
        for listed in lists:
            for address in set(listed):
                if self._addressAllowed(address[0]):
                    listedBy[address] = listedBy.get(address, 0) + 1
        order = list(listedBy)
        self.rng.shuffle(order)
        order.sort(key=lambda address: -listedBy[address])
        spread = keyspace.Diversity(BOOTSTRAP_PER_ADDRESS, BOOTSTRAP_PER_SUBNET)
        chosen = []
        for host, port in order:
            if spread.allows(host):
                spread.add(host)
                chosen.append((host, port))
        return chosen

    async def _dialAddress(self, host: str, port: int) -> None:
        peer = await self.connect(host, port, None)
        if peer is not None:
            logger.info(f"Found global node {_short(peer.key)} through the trackers")

    # Connections

    def _due(self, key: Any) -> bool:
        return time.monotonic() >= self.retryAt.get(key, 0.0)

    def _failed(self, key: Any, seconds: Optional[float] = None) -> None:
        count = self.failuresInRow.get(key, 0) + 1
        self.failuresInRow[key] = count
        delay = seconds if seconds is not None else min(900.0, 15.0 * 2 ** (count - 1)) * self.scale
        self.retryAt[key] = time.monotonic() + delay
        if len(self.retryAt) > 10000:
            cutoff = time.monotonic()
            for stale in [k for k, t in self.retryAt.items() if t < cutoff]:
                self.retryAt.pop(stale, None)
                self.failuresInRow.pop(stale, None)

    def _succeeded(self, key: Any) -> None:
        self.retryAt.pop(key, None)
        self.failuresInRow.pop(key, None)

    def _closeIdleExtra(self) -> bool:
        """Close the extra connection idle the longest, to make room. False when none could be closed."""
        desired = self._desiredKeys()
        idle = [p for p in self.peers.values() if p.key not in desired and not p.pending]
        if not idle:
            return False
        min(idle, key=lambda p: p.lastUsed).close("making room for another connection")
        return True

    def register(self, peer: GlobalPeer) -> bool:
        """Keep one connection per key, settled the same way on both sides, within MAX_CONNECTIONS."""
        existing = self.peers.get(peer.key)
        if existing and not existing.closed.is_set():
            if existing.dialer != peer.dialer:
                preferred = min(self.selfKey, peer.key)
                if existing.dialer == preferred:
                    return False
            existing.close("replaced by a newer connection with the same node")
        elif len([p for p in self.peers.values() if not p.closed.is_set()]) >= MAX_CONNECTIONS:
            if not self._closeIdleExtra():
                return False
        self.peers[peer.key] = peer
        return True

    def unregister(self, peer: GlobalPeer, lost: bool) -> None:
        if self.peers.get(peer.key) is peer:
            del self.peers[peer.key]
            if lost and self.active and not self.throwaway(peer):
                # A lost connection may be the node going away, which a liveness check tells apart.
                self.checkSoon.add(peer.key)

    def onHello(self, peer: GlobalPeer) -> None:
        if peer.anonymousClient:
            # A throwaway key is never kept, gains no age and takes few places.
            anonymous = [p for p in self.peers.values() if p.anonymousClient and not p.closed.is_set()]
            if len(anonymous) > MAX_ANONYMOUS_INBOUND:
                spent = self._spentAnonymous(anonymous, peer)
                if spent is not None:
                    spent.close("making room for another throwaway key")
                    self.stats["anonymous_evicted"] += 1
                else:
                    peer.close("too many throwaway key connections")
            return
        if peer.anonymous:
            # This side dialed with a throwaway key. The node reached is real, but the session says nothing about churn.
            if peer.port and self.table is not None and self._addressAllowed(peer.host):
                self.table.add(peer.key, peer.host, peer.port, verified=True)
            return
        if peer.outbound:
            self._confirm(peer, verified=True)
        elif quota.keyWeight(self.firstSeen.get(peer.key)) > quota.KEY_MIN_WEIGHT:
            # A key old enough here is known already, so the address it names is only a hint until reached.
            self._confirm(peer, verified=False)
        elif peer.port and self._dialBackAllowed(peer.host) and self._due(("dialback", peer.key)):
            peer.dialBackDone = asyncio.Event()
            self.node.spawn(self._dialBack(peer))

    def _confirm(self, peer: GlobalPeer, verified: bool) -> None:
        """Count a connected key as a node from now on, with key age, a place in the routing table and churn."""
        peer.confirmed = True
        if peer.key not in self.firstSeen:
            self.firstSeen[peer.key] = time.time()
        self.reputation.invalidate(peer.key)
        if peer.port and self.table is not None and self._addressAllowed(peer.host):
            self.table.add(
                peer.key,
                peer.host,
                peer.port,
                verified=verified,
                coord=peer.coord.asList() if peer.coord else None,
                firstSeen=self.firstSeen[peer.key],
            )
        self.churn.started(peer.key)

    def _dialBackAllowed(self, host: str) -> bool:
        return self._addressAllowed(host)

    async def _dialBack(self, peer: GlobalPeer) -> None:
        """Reach the port an inbound key named, and confirm the key once the same key answers there."""
        self.stats["dial_backs"] += 1
        try:
            async with self.dialSlots:
                found = await self._probeKey(peer.host, peer.port)
            if found == peer.key and not peer.closed.is_set():
                self.stats["dial_backs_confirmed"] += 1
                self._succeeded(("dialback", peer.key))
                self._confirm(peer, verified=True)
            else:
                self.stats["dial_backs_failed"] += 1
                self._failed(("dialback", peer.key))
        finally:
            if peer.dialBackDone is not None:
                peer.dialBackDone.set()

    async def _awaitDialBack(self, peer: GlobalPeer) -> None:
        """Wait for a dial-back still running for this connection, so a new node's first announce is not lost."""
        if peer.dialBackDone is not None and not peer.dialBackDone.is_set():
            try:
                await asyncio.wait_for(peer.dialBackDone.wait(), protocol.GLOBAL_HANDSHAKE_TIMEOUT)
            except TimeoutError:
                pass

    async def _probeKey(self, host: str, port: int) -> Optional[str]:
        """
        The key the global node at host and port proves in its challenge, signed over the channel
        binding of this connection, or None when it proved none. The connection closes after the
        challenge, before this side authenticates.
        """
        writer = None
        try:
            async with asyncio.timeout(protocol.GLOBAL_HANDSHAKE_TIMEOUT):
                reader, writer = await asyncio.open_connection(
                    host, port, ssl=self.node.clientContext, server_hostname=""
                )
                challenge, _binding, _nonce = await _globalChallenge(reader, writer)
                return challenge["key"]
        except Exception as e:
            logger.debug(f"Dial-back to {host}:{port} failed. {str(e) or type(e).__name__}")
            return None
        finally:
            if writer is not None and writer.transport and not writer.transport.is_closing():
                writer.transport.abort()

    def _spentAnonymous(self, anonymous: List[GlobalPeer], newcomer: GlobalPeer) -> Optional[GlobalPeer]:
        """
        The throwaway connection to close for a newcomer that may prove work, the one idle
        longest among those past POW_GRACE_SECONDS that hold no unused proof. None when there is
        none, or the newcomer cannot prove work, and then the newcomer is refused.
        """
        if "pow" not in newcomer.caps:
            return None
        now = time.monotonic()
        spent = [
            p
            for p in anonymous
            if p is not newcomer
            and now - p.opened >= self.interval(POW_GRACE_SECONDS)
            and not any(p.workCredit.values())
        ]
        return min(spent, key=lambda p: p.lastUsed) if spent else None

    def onRtt(self, peer: GlobalPeer) -> None:
        if peer.rtt is not None and peer.coord is not None:
            self.node.vivaldi.update(peer.rtt * 1000, peer.coord)
        if self.table is not None and peer.coord is not None:
            contact = self.table.get(peer.key)
            if contact is not None:
                contact.coord = peer.coord.asList()

    async def acceptHandshake(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, hello: Dict[str, Any], binding: str
    ) -> Optional[GlobalPeer]:
        """
        Finish the handshake for a hello that named the global mesh, proving this node's key over
        the channel binding of its certificate. Any key but this node's own may join.
        """
        if hello["v"] != protocol.PROTOCOL_VERSION:
            self.stats["major_refused"] += 1
            await self.node._refuse(writer, protocol.refusalReason(hello["v"]))
        nonce = secrets.token_hex(32)
        proof = self.node.identity.sign(protocol.serverProof(GLOBAL_MESH_UID, hello["nonce"], nonce, binding))
        await _sendRaw(writer, {"t": "challenge", "nonce": nonce, "key": self.selfKey, "sig": proof.hex()})
        message = await protocol.readFrame(reader, protocol.MAX_HANDSHAKE_FRAME_BYTES)
        if message["t"] != "auth" or message["mesh"] != GLOBAL_MESH_UID:
            raise ProtocolError("expected auth for the global mesh")
        key = message["key"]
        if key == self.selfKey:
            await self.node._refuse(writer, "a node cannot connect to itself")
        signed = protocol.authMessage(GLOBAL_MESH_UID, hello["nonce"], nonce, self.selfKey, binding)
        if not protocol.verifySignature(key, message["sig"], signed):
            await self.node._refuse(writer, "the auth signature does not verify")
        peername = writer.get_extra_info("peername")
        host = normalizeAddress(str(peername[0])) if peername else ""
        peer = GlobalPeer(self, reader, writer, key, outbound=False, host=host, port=None)
        if not self.active or not self.register(peer):
            self.stats["busy_sent"] += 1
            await self.node._refuse(writer, "busy")
        await _sendRaw(writer, {"t": "ok"})
        return peer

    async def connect(self, host: str, port: int, expectedKey: Optional[str]) -> Optional[GlobalPeer]:
        """Dial a global node, run the handshake and start the connection. None when it failed."""
        backoffKey = expectedKey or ("addr", host, port)
        existing = self.peers.get(expectedKey) if expectedKey else None
        if existing is not None and not existing.closed.is_set():
            return existing
        if not self._addressAllowed(host) or not self._due(backoffKey):
            return None
        if expectedKey:
            if expectedKey in self.dialing:
                return None
            self.dialing.add(expectedKey)
        try:
            async with self.dialSlots:
                peer = await self._dial(host, port, expectedKey)
        except Exception as e:
            self._failed(backoffKey)
            if expectedKey and self.table is not None:
                self.table.markFailed(expectedKey)
            logger.debug(f"Could not reach global node at {host}:{port}. {str(e) or type(e).__name__}")
            return None
        finally:
            if expectedKey:
                self.dialing.discard(expectedKey)
        if not self.active or not self.register(peer):
            peer.close("no room for the connection")
            return None
        self._succeeded(backoffKey)
        self._succeeded(peer.key)
        self.node.spawn(peer.run())
        try:
            await asyncio.wait_for(peer.hello.wait(), REQUEST_TIMEOUT)
        except TimeoutError:
            peer.close("no ghi before the timeout")
            return None
        if self.table is not None:
            self.table.markSeen(peer.key)
        return peer

    async def _dial(
        self, host: str, port: int, expectedKey: Optional[str], throwaway: Optional[Identity] = None
    ) -> GlobalPeer:
        identity = throwaway or self.node.identity
        async with asyncio.timeout(protocol.GLOBAL_HANDSHAKE_TIMEOUT):
            reader, writer = await asyncio.open_connection(host, port, ssl=self.node.clientContext, server_hostname="")
            try:
                challenge, binding, helloNonce = await _globalChallenge(reader, writer)
                serverKey = challenge["key"]
                if serverKey in (identity.publicKey, self.selfKey):
                    raise ConnectionError("the node proved this node's own key")
                if expectedKey is not None and serverKey != expectedKey:
                    raise ConnectionError("the node did not prove the expected key")
                if throwaway is None and serverKey in self.peers and not self.peers[serverKey].closed.is_set():
                    raise ConnectionError("already connected to that node")
                signature = identity.sign(
                    protocol.authMessage(GLOBAL_MESH_UID, helloNonce, challenge["nonce"], serverKey, binding)
                )
                await _sendRaw(
                    writer,
                    {
                        "t": "auth",
                        "v": protocol.PROTOCOL_VERSION,
                        "mesh": GLOBAL_MESH_UID,
                        "key": identity.publicKey,
                        "name": None,
                        "sig": signature.hex(),
                        "token": None,
                    },
                )
                reply = await protocol.readFrame(reader, protocol.MAX_HANDSHAKE_FRAME_BYTES)
                if reply["t"] != "ok":
                    raise ConnectionError(reply.get("reason") or "expected ok")
            except BaseException:
                transport = writer.transport
                if transport and not transport.is_closing():
                    transport.abort()
                raise
        return GlobalPeer(self, reader, writer, serverKey, outbound=True, host=host, port=port, identity=throwaway)

    def _desiredKeys(self) -> Set[str]:
        """The nearest contacts and one from each of the farthest buckets, the connections kept open."""
        if self.table is None:
            return set()
        near = self.table.closest(self.table.selfId, NEAR_CONNECTIONS)
        desired = {c.key for c in near}
        spread = 0
        for index in reversed(self.table.bucketsInUse()):
            if spread >= SPREAD_CONNECTIONS:
                break
            bucket = [c for c in self.table.buckets.get(index, []) if c.key not in desired]
            if not bucket:
                continue
            # The oldest key with the fewest failures, since key age is what resists new keys.
            choice = min(bucket, key=lambda c: (c.failures, self.firstSeen.get(c.key, c.firstSeen)))
            desired.add(choice.key)
            spread += 1
        return desired

    async def _request(
        self, contact: Contact, message: Dict[str, Any], session: Optional["AnonymousSession"] = None
    ) -> Optional[Dict[str, Any]]:
        """Send a request to a contact over an open connection, or one opened for it, under a throwaway key with a session."""
        if not self._due(("busy", contact.key)):
            return {"t": "gbusy", "q": message["q"], "retry": 1}
        if session is not None:
            peer = await session.peer(contact)
        else:
            peer = self.peers.get(contact.key)
            if peer is None or peer.closed.is_set():
                peer = await self.connect(contact.host, contact.port, contact.key)
        if peer is None:
            return None
        needed = protocol.MESSAGE_CAPABILITY.get(message["t"])
        if needed and needed not in peer.caps:
            return None
        if session is not None and message.get("hash") and "pow" in peer.caps and "pow" in ANONYMOUS_CAPABILITIES:
            # Without a proof the query still goes, and the node answers it from its shared bucket.
            await session.prove(peer, message["hash"])
        reply = await peer.request(message)
        if reply is None:
            self.table.markFailed(contact.key)
            return None
        if reply["t"] == "gbusy":
            self.stats["busy_received"] += 1
            self.retryAt[("busy", contact.key)] = time.monotonic() + reply["retry"]
        else:
            self.answered[contact.key] = self.answered.get(contact.key, 0) + 1
            self.table.markSeen(contact.key)
        return reply

    # Lookups

    def _contactFrom(self, entry: Dict[str, Any]) -> Optional[Contact]:
        if entry["key"] == self.selfKey or not self._addressAllowed(entry["host"]):
            return None
        contact = Contact(entry["key"], entry["host"], entry["port"])
        contact.coord = entry["coord"]
        return contact

    async def _find(
        self,
        contact: Contact,
        target: int,
        mode: str,
        infoHash: Optional[str],
        want: int,
        session: Optional["AnonymousSession"] = None,
    ) -> Optional[Answer]:
        reply = await self._request(
            contact,
            {
                "t": "gfind",
                "q": _queryId(),
                "target": keyspace.positionHex(target),
                "hash": infoHash,
                "mode": mode,
                "want": want,
            },
            session,
        )
        if reply is None:
            return None
        if reply["t"] == "gbusy":
            return Answer(busy=True)
        if reply["t"] != "gfound":
            return None
        # Referrals stay out of the routing table. One that answers a query of this lookup joins it once dialled.
        nodes = [c for c in (self._contactFrom(e) for e in reply["nodes"]) if c is not None]
        providers = [p for p in reply["provs"] if p["key"] != self.selfKey and self._addressAllowed(p["host"])]
        found = await asyncio.to_thread(_recordsAbout, infoHash, reply["recs"]) if infoHash and reply["recs"] else []
        return Answer(nodes=nodes, providers=providers, records=found, popular=reply["popular"])

    def _queryTimedOut(self, contact: Contact, session: Optional["AnonymousSession"] = None) -> None:
        """A lookup query that ran past protocol.GLOBAL_QUERY_TIMEOUT backs its contact off like a failed dial."""
        if session is not None:
            session.failed.add(contact.key)
        self._failed(contact.key)
        if self.table is not None:
            self.table.markFailed(contact.key)

    async def lookup(
        self,
        target: int,
        mode: str = "node",
        infoHash: Optional[str] = None,
        want: int = 0,
        session: Optional["AnonymousSession"] = None,
        count: Optional[int] = None,
        onProviders: Optional[Any] = None,
    ):
        """
        The iterative search, see keyspace.lookup, for the k nearest nodes or count of them when
        given. onProviders gets the provider entries of each answer as it arrives.
        """
        size = count or self.k
        seeds = self.table.closest(target, size)
        result = await keyspace.lookup(
            seeds,
            target,
            lambda contact: self._find(contact, target, mode, infoHash, want, session),
            size,
            want=want,
            alpha=LOOKUP_ALPHA,
            selfKey=self.selfKey,
            queryTimeout=protocol.GLOBAL_QUERY_TIMEOUT,
            onTimeout=lambda contact: self._queryTimedOut(contact, session),
            onAnswer=(lambda contact, answer: answer and onProviders(answer.providers)) if onProviders else None,
        )
        self.stats["lookups"] += 1
        self.stats["rounds"] += result.rounds
        if result.closest or result.providers or result.records:
            self.stats["lookups_found"] += 1
        return result

    async def findProviders(
        self,
        infoHash: str,
        want: int,
        session: Optional["AnonymousSession"] = None,
        onProviders: Optional[Any] = None,
    ):
        """
        Providers of a hash, stopping once want are found, with a cached copy placed on the path
        when popular. A lookup under a throwaway key places no copy, since nodes give cached copies
        only to keys of some age.
        """
        result = await self.lookup(
            keyspace.keyPosition(infoHash), "prov", infoHash, max(1, want), session, onProviders=onProviders
        )
        # This node may be among the nodes nearest the hash itself, and its own entries count too.
        known = {p["key"] for p in result.providers}
        for entry in self.providers.get(infoHash, max(1, want), self.rng):
            if len(result.providers) >= max(1, want):
                break
            if entry["key"] not in known and entry["key"] != self.selfKey and self._addressAllowed(entry["host"]):
                result.providers.append(entry)
                known.add(entry["key"])
        if session is None and result.popular and result.cacheAt is not None and result.providers:
            entries = [{"key": p["key"], "host": p["host"], "port": p["port"]} for p in result.providers]
            await self._request(
                result.cacheAt,
                {
                    "t": "gprov",
                    "q": _queryId(),
                    "hashes": [infoHash],
                    "cache": True,
                    "provs": entries[: protocol.GLOBAL_MAX_PROVIDERS],
                },
            )
        return result

    async def findRecords(self, infoHash: str, session: Optional["AnonymousSession"] = None):
        """The records about a hash, from the k nodes nearest the hash's own key position."""
        return await self.lookup(keyspace.keyPosition(infoHash), "rec", infoHash, 0, session)

    # Answers

    def _admit(self, peer: GlobalPeer, cost: float, infoHash: Optional[str] = None) -> bool:
        throwaway = self.throwaway(peer)
        if throwaway and infoHash is not None and peer.workCredit.get(infoHash, 0) > 0:
            # Paid with a proof of work for this hash, so only the key's own bucket at the floor rate counts.
            if not self.throwawayQuotas.allow(peer.key, cost, quota.KEY_MIN_WEIGHT, quota.FAIRNESS_MIN):
                return False
            if not self.admission.enter(peer.key, quota.KEY_MIN_WEIGHT * quota.FAIRNESS_MIN):
                return False
            peer.workCredit[infoHash] -= 1
            self.stats["anonymous_served"] += 1
            self.stats["work_served"] += 1
            return True
        if throwaway:
            # A throwaway key pays from its own bucket at the floor rate and from the one all of them share.
            if not self.throwawayQuotas.allow(peer.key, cost, quota.KEY_MIN_WEIGHT, quota.FAIRNESS_MIN):
                return False
            if not self.anonymousQuota.allow(quota.ANONYMOUS_BUCKET, cost, 1.0, 1.0):
                return False
            self.stats["anonymous_served"] += 1
            return self.admission.enter(peer.key, quota.KEY_MIN_WEIGHT * quota.FAIRNESS_MIN)
        self.asked[peer.key] = self.asked.get(peer.key, 0) + 1
        weight = self.weight(peer.key)
        fair = self.fairnessOf(peer.key)
        if not self.quotas.allow(peer.key, cost, weight, fair):
            return False
        return self.admission.enter(peer.key, fair * weight)

    async def _busy(self, peer: GlobalPeer, q: Optional[str], cost: float) -> None:
        self.stats["busy_sent"] += 1
        throwaway = self.throwaway(peer)
        bucket = (self.throwawayQuotas if throwaway else self.quotas).buckets.get(peer.key)
        if bucket is not None:
            bucket[0] -= cost
            if bucket[0] < -ABUSE_CLOSE_DEBT:
                peer.close("kept asking after busy answers")
                return
        if throwaway:
            retry = max(
                self.throwawayQuotas.retryAfter(peer.key, cost, quota.KEY_MIN_WEIGHT, quota.FAIRNESS_MIN),
                self.anonymousQuota.retryAfter(quota.ANONYMOUS_BUCKET, cost, 1.0, 1.0),
            )
        else:
            retry = self.quotas.retryAfter(peer.key, cost, self.weight(peer.key), self.fairnessOf(peer.key))
        await peer.sendSafely({"t": "gbusy", "q": q, "retry": retry})

    def _nodeEntries(self, target: int, exclude: Set[str]) -> List[Dict[str, Any]]:
        entries = []
        for contact in self.table.closest(target, min(self.k, protocol.GLOBAL_MAX_NODES), exclude, verifiedOnly=True):
            if not self._addressAllowed(contact.host):
                continue
            coord = contact.coord if contact.coord and Coordinate.fromList(contact.coord) else None
            entries.append({"key": contact.key, "host": contact.host, "port": contact.port, "coord": coord})
        return entries

    def holdsKey(self, position: int) -> bool:
        """Whether this node is among the k nearest a key position, by the last placement or by its table now."""
        return keyspace.intervalsContain(self.heldIntervals, position) or self.table.isAmongClosest(position, self.k)

    async def answerFind(self, peer: GlobalPeer, message: Dict[str, Any]) -> None:
        if not self._admit(peer, COST_FIND, message["hash"]):
            await self._busy(peer, message["q"], COST_FIND)
            return
        try:
            target = int(message["target"], 16)
            nodes = self._nodeEntries(target, {peer.key})
            providers: List[Dict[str, Any]] = []
            items: List[Dict[str, str]] = []
            popular = False
            infoHash = message["hash"]
            if message["mode"] == "prov" and infoHash:
                popular = self.providers.noteLookup(infoHash)
                providers = [
                    p for p in self.providers.get(infoHash, message["want"] or 1, self.rng) if p["key"] != peer.key
                ]
            elif message["mode"] == "rec" and infoHash:
                if self.holdsKey(keyspace.keyPosition(infoHash)):
                    async with self.node.pool.acquire() as conn:
                        rows = await globalrecords.rowsForHash(conn, infoHash, RECORDS_PER_FIND)
                        items = await globalrecords.outgoingRows(conn, rows, self.selfKey)
                    items = globalrecords.itemsForCaps(items, peer.caps)
            batch = (_recordGroups(items) or [[]])[0]
            await peer.sendSafely(
                {
                    "t": "gfound",
                    "q": message["q"],
                    "nodes": nodes,
                    "provs": providers,
                    "recs": batch,
                    "popular": popular,
                }
            )
        finally:
            self.admission.leave()

    async def answerProvide(self, peer: GlobalPeer, message: Dict[str, Any]) -> None:
        cost = 1.0 + len(message["hashes"]) / 10
        await self._awaitDialBack(peer)
        if not self._admit(peer, cost):
            await self._busy(peer, message["q"], cost)
            return
        try:
            stored = 0
            weight = self.weight(peer.key)
            if message["cache"]:
                infoHash = message["hashes"][0]
                # Cached copies come only from keys that are not new, for hashes asked about here.
                if weight >= 0.5 and infoHash in self.providers.lookups:
                    for entry in message["provs"]:
                        if entry["key"] != self.selfKey and self._addressAllowed(entry["host"]):
                            stored += self.providers.add(
                                infoHash,
                                entry["key"],
                                entry["host"],
                                entry["port"],
                                self.interval(CACHE_TTL_SECONDS),
                                weight * 0.5,
                                cached=True,
                            )
            elif peer.port and not self.throwaway(peer) and self._addressAllowed(peer.host):
                limit = max(100, int(keyspace.PROVIDER_HASHES_PER_KEY * weight))
                for infoHash in message["hashes"]:
                    if not self.table.isAmongClosest(keyspace.keyPosition(infoHash), self.k):
                        continue
                    # The address is the one the connection came from, never one the message names.
                    stored += self.providers.add(
                        infoHash,
                        peer.key,
                        peer.host,
                        peer.port,
                        self.interval(PROVIDER_TTL_SECONDS),
                        weight,
                        keyLimit=limit,
                    )
            await peer.sendSafely({"t": "gack", "q": message["q"], "stored": stored})
        finally:
            self.admission.leave()

    def _admitPush(self, peer: GlobalPeer, cost: float) -> bool:
        """
        Admit records a throwaway key pushes, which other nodes' own records come under, from the
        key's own bucket and the bucket all throwaway pushes share. Any other key pays as for a query.
        """
        if not self.throwaway(peer):
            return self._admit(peer, cost)
        if not self.throwawayQuotas.allow(peer.key, cost, quota.KEY_MIN_WEIGHT, quota.FAIRNESS_MIN):
            return False
        if not self.anonymousPushQuota.allow(quota.ANONYMOUS_BUCKET, cost, 1.0, 1.0):
            return False
        return self.admission.enter(peer.key, quota.KEY_MIN_WEIGHT * quota.FAIRNESS_MIN)

    async def answerRecords(self, peer: GlobalPeer, message: Dict[str, Any]) -> None:
        cost = 1.0 + len(message["items"]) / 5
        if not self._admitPush(peer, cost):
            if message["q"]:
                await self._busy(peer, message["q"], cost)
            return
        try:
            stored = 0
            parsed, refusals = await asyncio.to_thread(_parseItems, message["items"])
            for refusal in refusals:
                self.stats["records_refused"] += 1
                logger.debug(f"Refused a global record from {_short(peer.key)}. {refusal}")
            # Records the pusher did not write count against it, at the floor weight while it is a throwaway key.
            pusherWeight = quota.KEY_MIN_WEIGHT if self.throwaway(peer) else self.weight(peer.key)
            if parsed:
                self._noteAuthors(parsed)
                async with self.node.pool.acquire() as conn:
                    outcomes = await globalrecords.storeIncomingBatch(
                        conn,
                        parsed,
                        self.limits,
                        self.recordWeight,
                        self.holdsKey,
                        self.ownKeys(),
                        peer.key,
                        pusherWeight,
                    )
                for new, reason in outcomes:
                    if new:
                        stored += 1
                        self.stats["records_received"] += 1
                    elif reason:
                        self.stats["records_refused"] += 1
                        logger.debug(f"Refused a global record from {_short(peer.key)}. {reason}")
            if message["q"]:
                await peer.sendSafely(
                    {"t": "gack", "q": message["q"], "stored": min(stored, protocol.GLOBAL_MAX_WANT)}
                )
        finally:
            self.admission.leave()

    async def answerWant(self, peer: GlobalPeer, message: Dict[str, Any]) -> None:
        cost = 1.0 + len(message["ids"]) / 50
        if not self._admit(peer, cost):
            await self._busy(peer, message["q"], cost)
            return
        try:
            async with self.node.pool.acquire() as conn:
                rows = await globalrecords.rowsByIds(conn, message["ids"])
                items = await globalrecords.outgoingRows(conn, rows, self.selfKey)
            for batch in _recordGroups(globalrecords.itemsForCaps(items, peer.caps)):
                await peer.sendSafely({"t": "grec", "q": None, "items": batch})
        finally:
            self.admission.leave()

    async def answerAsk(self, peer: GlobalPeer, message: Dict[str, Any]) -> None:
        """Whether the asker may download a torrent from this instance, see globalserve.ServeGate."""
        if not self._admit(peer, COST_ASK, message["hash"]):
            await self._busy(peer, message["q"], COST_ASK)
            return
        try:
            infoHash = message["hash"]
            weight = quota.KEY_MIN_WEIGHT if self.throwaway(peer) else self.weight(peer.key)
            outcome, retry = self.gate.decide(peer.key, infoHash, peer.host, message["port"], weight)
            port = self.gate.hashes.get(infoHash) if outcome == "admitted" else None
            if outcome == "admitted" and port is None:
                outcome, retry = "refused", 0
            await peer.sendSafely(
                {
                    "t": "gserve",
                    "q": message["q"],
                    "hash": infoHash,
                    "port": port,
                    "retry": retry if port is None else 0,
                }
            )
        finally:
            self.admission.leave()

    async def answerWork(self, peer: GlobalPeer, message: Dict[str, Any]) -> None:
        """
        A proof of work challenge, or the check of a nonce that solves one, see quota. The seed
        is made for this connection and replaced once POW_SEED_SECONDS passed. A nonce counts at
        the bits last sent on this connection, so a difficulty that rose since does not undo
        work already done. An accepted proof pays for POW_QUERIES_PER_PROOF queries about that
        hash on this connection. Keys that count as nodes never need one, and get no credit.
        """
        now = time.monotonic()
        infoHash = message["hash"]
        expired = peer.workSeed is None or now - peer.workIssued > self.interval(quota.POW_SEED_SECONDS)
        ok = False
        if message["nonce"] is not None and not expired and self.throwaway(peer):
            if infoHash in peer.workCredit or len(peer.workCredit) >= quota.POW_PROOFS_PER_CONNECTION:
                self.stats["work_refused"] += 1
            elif quota.workValid(peer.workSeed, peer.key, infoHash, message["nonce"], peer.workBits):
                peer.workCredit[infoHash] = quota.POW_QUERIES_PER_PROOF
                self.work.note()
                self.stats["work_accepted"] += 1
                ok = True
            else:
                self.stats["work_refused"] += 1
        if expired:
            peer.workSeed = secrets.token_hex(32)
            peer.workIssued = now
        if not ok:
            peer.workBits = self.work.bits(self.admission.active >= self.admission.strict)
            self.stats["work_challenges"] += 1
        await peer.sendSafely({"t": "gpow", "q": message["q"], "seed": peer.workSeed, "bits": peer.workBits, "ok": ok})

    def answerStatus(self, peer: GlobalPeer, message: Dict[str, Any]) -> None:
        """
        Keep what a connected node says it sees of the built-in sites. A throwaway key, a second
        message within STATUS_MIN_GAP, sites that are not built in and times out of range are
        dropped. At most STATUS_KEYS keys are kept, the least recently heard dropped first.
        """
        now = time.monotonic()
        if self.throwaway(peer) or now - self.statusHeardAt.get(peer.key, -math.inf) < self.interval(STATUS_MIN_GAP):
            self.stats["status_dropped"] += 1
            return
        self.statusHeardAt[peer.key] = now
        wall = time.time()
        view: Dict[str, Tuple[str, int]] = {}
        for entry in message["items"]:
            if entry["site"] not in globalrecords.BUILTIN_SITES:
                continue
            if not wall - STATUS_MAX_AGE_SECONDS <= entry["at"] <= wall + STATUS_SKEW_SECONDS:
                continue
            view[entry["site"]] = (entry["state"], entry["at"])
        self.indexerViews[peer.key] = view
        self.indexerViews.move_to_end(peer.key)
        while len(self.indexerViews) > STATUS_KEYS:
            dropped, _view = self.indexerViews.popitem(last=False)
            self.statusHeardAt.pop(dropped, None)
        self.stats["status_received"] += 1

    def _holdsInterval(self, lo: str, hi: str) -> bool:
        start, end = globalrecords.intervalOf(lo, hi)
        return keyspace.intervalsCover(self.heldIntervals, start, end)

    async def answerSync(self, peer: GlobalPeer, message: Dict[str, Any]) -> None:
        if not self._admit(peer, COST_SYNC):
            await self._busy(peer, message["q"], COST_SYNC)
            return
        try:
            lo, hi = message["lo"], message["hi"]
            if not message["ok"] or not self._holdsInterval(lo, hi):
                await peer.sendSafely({"t": "gsync", "q": message["q"], "lo": lo, "hi": hi, "ok": False, "ranges": []})
                return
            mine = await self._sessionSet(peer, message["q"], lo, hi)
            incoming = [rangesync.Range.fromMessage(r) for r in message["ranges"]]
            out, send, want = rangesync.respond(mine, incoming, protocol.GLOBAL_MAX_RANGES)
            await self._exchange(peer, send, want)
            await peer.sendSafely(
                {
                    "t": "gsync",
                    "q": message["q"],
                    "lo": lo,
                    "hi": hi,
                    "ok": True,
                    "ranges": [r.toMessage() for r in out],
                }
            )
        finally:
            self.admission.leave()

    async def _itemSet(self, peer: GlobalPeer, lo: str, hi: str) -> rangesync.ItemSet:
        """The record items held in one interval of the kinds a node holds too."""
        async with self.node.pool.acquire() as conn:
            items = await globalrecords.itemsInRange(conn, lo, hi, excludeKinds=globalrecords.excludedKinds(peer.caps))
        return await asyncio.to_thread(rangesync.ItemSet, items)

    async def _sessionSet(self, peer: GlobalPeer, q: str, lo: str, hi: str) -> rangesync.ItemSet:
        """The items one reconciliation session of a node compares against, read once for all its rounds."""
        self._dropOldSets()
        key = (peer.key, q, lo, hi, *globalrecords.excludedKinds(peer.caps))
        kept = self.syncSets.pop(key, None)
        mine = kept[1] if kept is not None else await self._itemSet(peer, lo, hi)
        self.syncSets[key] = (time.monotonic(), mine)
        while self.syncSets and (
            len(self.syncSets) > SYNC_SETS_KEPT or sum(len(s) for _at, s in self.syncSets.values()) > SYNC_SET_ITEMS
        ):
            self.syncSets.popitem(last=False)
        return mine

    def _dropOldSets(self) -> None:
        cutoff = time.monotonic() - SYNC_SET_SECONDS
        while self.syncSets and next(iter(self.syncSets.values()))[0] < cutoff:
            self.syncSets.popitem(last=False)

    async def _exchange(self, peer: GlobalPeer, send: Set[str], want: Set[str]) -> None:
        """
        Send the records the other side lacks and ask for the ones this side lacks. A node that
        holds nothing yet lacks the whole interval, so the records are read in small groups.
        """
        for group in protocol.chunks(sorted(rangesync.recordIdOf(i) for i in send), SEND_READ_GROUP):
            if peer.closed.is_set():
                return
            async with self.node.pool.acquire() as conn:
                rows = await globalrecords.rowsByIds(conn, group)
                items = globalrecords.itemsForCaps(
                    await globalrecords.outgoingRows(conn, rows, self.selfKey), peer.caps
                )
            for batch in _recordGroups(items):
                await peer.sendSafely({"t": "grec", "q": None, "items": batch})
            self.stats["sync_records_sent"] += len(items)
        if want:
            ids = sorted(rangesync.recordIdOf(i) for i in want)
            for chunk in protocol.chunks(ids, protocol.GLOBAL_MAX_WANT):
                await peer.sendSafely({"t": "gwant", "q": _queryId(), "ids": chunk})
            self.stats["sync_records_wanted"] += len(ids)

    async def syncWith(self, peer: GlobalPeer, lo: str, hi: str) -> Dict[str, Any]:
        """Reconcile one item key interval with a node that holds it too. ok is False when the node refused it."""
        mine = await self._itemSet(peer, lo, hi)
        q = _queryId()
        ranges = rangesync.opening(mine, lo, hi)
        rounds = 0
        while rounds < SYNC_MAX_ROUNDS:
            rounds += 1
            reply = await peer.request(
                {"t": "gsync", "q": q, "lo": lo, "hi": hi, "ok": True, "ranges": [r.toMessage() for r in ranges]}
            )
            if reply is None or reply["t"] != "gsync":
                return {"rounds": rounds, "ok": False, "refused": False}
            if not reply["ok"]:
                return {"rounds": rounds, "ok": False, "refused": True}
            if not reply["ranges"]:
                break
            out, send, want = rangesync.respond(
                mine, [rangesync.Range.fromMessage(r) for r in reply["ranges"]], protocol.GLOBAL_MAX_RANGES
            )
            await self._exchange(peer, send, want)
            if not out:
                break
            ranges = out
        self.stats["syncs"] += 1
        return {"rounds": rounds, "ok": True, "refused": False}

    async def syncInterval(self, peer: GlobalPeer, start: int, end: int) -> Dict[str, Any]:
        """
        Reconcile the key positions [start, end) with a node. A node that refuses the interval,
        because it holds only part of it as it sees the keyspace, gets each half on its own,
        within SYNC_SPLIT_DEPTH halvings and SYNC_SPLIT_SESSIONS sessions. synced is the share of
        the keyspace reconciled.
        """
        outcome: Dict[str, Any] = {"sessions": 0, "synced": 0.0, "refused": 0, "splits": 0}
        pending: List[Tuple[int, int, int]] = [(start, end, 0)]
        while pending and outcome["sessions"] < SYNC_SPLIT_SESSIONS:
            low, high, depth = pending.pop(0)
            lo, hi = globalrecords.intervalBounds(low, high)
            result = await self.syncWith(peer, lo, hi)
            outcome["sessions"] += 1
            if result["ok"]:
                outcome["synced"] += (high - low) / keyspace.SPACE_END
                continue
            if not result["refused"]:
                break
            outcome["refused"] += 1
            self.stats["sync_refused"] += 1
            if high - low > 1 and depth < SYNC_SPLIT_DEPTH:
                middle = (low + high) // 2
                pending.extend([(low, middle, depth + 1), (middle, high, depth + 1)])
                outcome["splits"] += 1
                self.stats["sync_splits"] += 1
        return outcome

    # Periodic work

    def _recomputeK(self) -> None:
        self.estimate = self.churn.estimate()
        self.k = self.estimate.k

    def _recomputePlacement(self) -> None:
        """The key intervals this node holds, from the positions of the nodes in its table and its own."""
        self.placementIds = sorted({c.id for c in self.table.contacts()} | {self.table.selfId})
        self.heldIntervals = keyspace.heldIntervals(self.table.selfId, self.placementIds, self.k)

    def heldBy(self, key: str) -> keyspace.Intervals:
        """The key intervals another node holds, as this node sees the keyspace."""
        position = keyspace.nodeId(key)
        return keyspace.heldIntervals(position, self.placementIds, self.k)

    async def maintainTick(self) -> None:
        """Keep the connection set, refresh the routing table, check liveness, recompute k and the intervals held."""
        desired = self._desiredKeys()
        for key in desired:
            contact = self.table.get(key)
            if contact is not None and key not in self.peers and key not in self.dialing:
                self.node.spawn(self.connect(contact.host, contact.port, key))
        now = time.monotonic()
        for peer in list(self.peers.values()):
            if (
                peer.key not in desired
                and not peer.pending
                and now - peer.lastUsed > self.interval(IDLE_EXTRA_SECONDS)
            ):
                peer.close("an extra connection stayed idle")
        # Peer list sharing. A lookup of this node's own position when the table changed size or
        # every SELF_LOOKUP_ROUNDS rounds, and one of a random position in a random bucket each round.
        self.selfLookupRound += 1
        if len(self.table) != self.selfLookupSize or self.selfLookupRound >= SELF_LOOKUP_ROUNDS:
            self.selfLookupSize = len(self.table)
            self.selfLookupRound = 0
            await self.lookup(self.table.selfId)
        buckets = self.table.bucketsInUse()
        if buckets:
            await self.lookup(self.table.randomIdInBucket(self.rng.choice(buckets), self.rng))
        await self._checkLiveness()
        self.churn.forget(set(self.table.byKey) | set(self.peers))
        self._recomputeK()
        self._recomputePlacement()
        self.providers.expire()
        self._dropOldSets()
        self._trimKeyMaps()

    def _trimKeyMaps(self) -> None:
        """
        Hold the per key maps to KEYS_TRACKED keys. Keys in the routing table or connected stay,
        and of the rest the newest first seen go first, then the keys only the counters name.
        """
        protected = set(self.table.byKey) | set(self.peers)
        if len(self.firstSeen) > KEYS_TRACKED:
            others = [k for k in self.firstSeen if k not in protected]
            others.sort(key=lambda k: -self.firstSeen[k])
            for key in others[: len(self.firstSeen) - KEYS_TRACKED]:
                del self.firstSeen[key]
                self.answered.pop(key, None)
                self.asked.pop(key, None)
                self.reputation.invalidate(key)
        for counters in (self.answered, self.asked):
            if len(counters) > KEYS_TRACKED:
                spare = [k for k in counters if k not in protected and k not in self.firstSeen]
                spare.sort(key=lambda k: counters[k])
                for key in spare[: len(counters) - KEYS_TRACKED]:
                    del counters[key]
        if len(self.authorSeen) > KEYS_TRACKED:
            # The newest go first, like the keys first seen above.
            for key in sorted(self.authorSeen, key=lambda k: -self.authorSeen[k])[
                : len(self.authorSeen) - KEYS_TRACKED
            ]:
                del self.authorSeen[key]

    async def _checkLiveness(self) -> None:
        """Reach a few contacts that are not connected, to tell nodes that left from nodes still online."""
        if len(self.peers) >= MAX_CONNECTIONS - 2:
            # A dial refused for lack of room would look like a node that left.
            return
        candidates = [k for k in self.checkSoon if k not in self.peers]
        self.checkSoon.clear()
        others = [c.key for c in self.table.contacts() if c.key not in self.peers and c.key not in candidates]
        self.rng.shuffle(others)
        for key in (candidates + others)[:CHECKS_PER_ROUND]:
            contact = self.table.get(key)
            if contact is None:
                continue
            self.retryAt.pop(key, None)
            peer = await self.connect(contact.host, contact.port, key)
            if peer is None:
                self.churn.ended(key, departed=True)
            else:
                self.churn.started(key)

    async def refreshProvideAllowed(self, conn: Any) -> Set[str]:
        """
        Check every hash in mesh_global_provide again, as the boundary before announcing. Only
        hashes privacy allows in the global mesh stay, and none while serving strangers is off.
        The rest are removed from the table. Returns the allowed hashes, which send also holds
        every gprov to.
        """
        from app.services.mesh import membership, privacy, reports

        hashes = [r["info_hash"] for r in await conn.fetch("SELECT info_hash FROM mesh_global_provide")]
        settings = await reports.featureSettings(conn)
        allowed: Set[str] = set()
        if hashes and reports.globalMode(settings, "serve"):
            policy = await privacy.sharingPolicy(conn)
            allowed = await privacy.globalShareableHashes(conn, hashes, policy, globalrecords.BUILTIN_SITES)
        refused = [h for h in hashes if h not in allowed]
        if refused:
            await conn.execute("DELETE FROM mesh_global_provide WHERE info_hash = ANY($1::text[])", refused)
            self.stats["provides_refused"] += len(refused)
            if reports.globalMode(settings, "serve"):
                await membership.logActivity(
                    conn,
                    None,
                    "kept_private",
                    f"Did not tell the global mesh this instance has {len(refused)} torrent(s), "
                    "because their releases may not be shared there",
                    "provide",
                )
        self.provideAllowed = allowed
        return allowed

    def meshSize(self) -> float:
        """
        The number of nodes in the mesh as this node estimates it, from how far the k-th nearest
        known node sits from this node's own position. Kademlia tables know every node near
        their own position, so that distance shrinks in proportion to the mesh size.
        """
        ids = [c.id for c in self.table.contacts()]
        if len(ids) < self.k:
            return float(len(ids) + 1)
        selfId = self.table.selfId
        farthest = heapq.nsmallest(self.k, (i ^ selfId for i in ids))[-1]
        return self.k * keyspace.SPACE_END / max(1, farthest)

    def provideBlockBits(self) -> int:
        """The prefix bits of the blocks of key positions that hold about k nodes, which one provide lookup covers."""
        return max(0, min(keyspace.ID_BITS - 1, int(math.log2(max(1.0, self.meshSize() / self.k)))))

    async def provideTick(self) -> int:
        """
        One pass of the provide worker over up to PROVIDE_BATCH due hashes, see the module
        docstring. Up to PROVIDE_LOOKUPS blocks run at once, and each block announces and records
        its hashes as soon as its own lookup is done. Nodes that answered the lookup busy are
        planned for as well, and a batch a holder answers busy goes again after the wait it asked
        for, up to PROVIDE_BUSY_TRIES times. A hash counts as announced once at least half of the
        holders planned for it stored a batch naming it. Returns the hashes tried.
        """
        async with self.node.pool.acquire() as conn:
            await self.refreshProvideAllowed(conn)
            rows = await conn.fetch(
                "SELECT info_hash FROM mesh_global_provide WHERE announced_at IS NULL "
                "OR announced_at < (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $1) ORDER BY announced_at NULLS FIRST LIMIT $2",
                float(self.interval(PROVIDER_REFRESH_SECONDS)),
                PROVIDE_BATCH,
            )
        due = [r["info_hash"] for r in rows if r["info_hash"] in self.provideAllowed]
        if not due:
            return 0
        shift = keyspace.ID_BITS - self.provideBlockBits()
        blocks: Dict[int, List[str]] = {}
        for infoHash in due:
            blocks.setdefault(keyspace.keyPosition(infoHash) >> shift, []).append(infoHash)
        lookupSlots = asyncio.Semaphore(PROVIDE_LOOKUPS)
        sendSlots = asyncio.Semaphore(PROVIDE_PARALLEL)

        async def announce(contact: Contact, hashes: List[str], acks: Dict[str, int]) -> None:
            for chunk in protocol.chunks(hashes, protocol.GLOBAL_MAX_PROVIDE):
                for _attempt in range(PROVIDE_BUSY_TRIES):
                    async with sendSlots:
                        reply = await self._request(
                            contact, {"t": "gprov", "q": _queryId(), "hashes": chunk, "cache": False, "provs": []}
                        )
                    if not reply or reply["t"] != "gbusy":
                        break
                    # A busy holder is online and asked to wait, so the batch goes again once it may.
                    wait = self.retryAt.get(("busy", contact.key), 0.0) - time.monotonic()
                    await asyncio.sleep(min(max(wait, 0.1), self.interval(PROVIDE_BUSY_WAIT)))
                if reply and reply["t"] == "gack" and reply["stored"]:
                    for infoHash in chunk:
                        acks[infoHash] = acks.get(infoHash, 0) + 1

        async def placeBlock(block: int, hashes: List[str]) -> List[str]:
            async with lookupSlots:
                if len(hashes) == 1:
                    # A block with one due hash looks up that hash's own k nearest.
                    result = await self.lookup(keyspace.keyPosition(hashes[0]))
                else:
                    result = await self.lookup((block << shift) | (1 << (shift - 1)), count=2 * self.k)
                # Holders that answered busy are online, so they are planned for too.
                reached = {c.key: c for c in result.answered + result.busyContacts}
                hood = keyspace.Neighborhood((c.id, c.key) for c in reached.values())
                plan: Dict[str, List[str]] = {}
                planned: Dict[str, int] = {}
                for infoHash in hashes:
                    for key in hood.closest(keyspace.keyPosition(infoHash), self.k):
                        plan.setdefault(key, []).append(infoHash)
                        planned[infoHash] = planned.get(infoHash, 0) + 1
                acks: Dict[str, int] = {}
                outcomes = await asyncio.gather(
                    *(announce(reached[key], held, acks) for key, held in plan.items()), return_exceptions=True
                )
            for outcome in outcomes:
                if isinstance(outcome, Exception):
                    logger.debug(f"A provide announce failed. {type(outcome).__name__} {outcome}")
            # A hash counts as announced once at least half of the holders planned for it took it.
            return [h for h in hashes if acks.get(h, 0) and acks[h] * 2 >= planned.get(h, 0)]

        async def provideBlock(block: int, hashes: List[str]) -> None:
            # A block that failed still records its hashes as missed, so the next pass moves on to others.
            try:
                done = set(await placeBlock(block, hashes))
            except Exception:
                await self._recordProvided([], hashes)
                raise
            await self._recordProvided([h for h in hashes if h in done], [h for h in hashes if h not in done])

        for outcome in await asyncio.gather(*(provideBlock(b, h) for b, h in blocks.items()), return_exceptions=True):
            if isinstance(outcome, Exception):
                logger.debug(f"A provide lookup failed. {type(outcome).__name__} {outcome}")
        return len(due)

    async def _recordProvided(self, announced: List[str], missed: List[str]) -> None:
        """Note the hashes a holder took as announced now, and make the others due again after PROVIDE_RETRY_SECONDS."""
        self.stats["providers_announced"] += len(announced)
        refresh = float(self.interval(PROVIDER_REFRESH_SECONDS))
        async with self.node.pool.acquire() as conn:
            if announced:
                await conn.execute(
                    "UPDATE mesh_global_provide SET announced_at = (NOW() AT TIME ZONE 'UTC') WHERE info_hash = ANY($1::text[])",
                    announced,
                )
            if missed:
                await conn.execute(
                    "UPDATE mesh_global_provide SET announced_at = (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $2) "
                    "WHERE info_hash = ANY($1::text[])",
                    missed,
                    max(0.0, refresh - self.interval(PROVIDE_RETRY_SECONDS)),
                )

    async def _provideLoop(self) -> None:
        """Run provideTick while the global side is on, PROVIDE_PAUSE apart while hashes are due and PROVIDE_INTERVAL apart otherwise."""
        while True:
            tried = 0
            if self.active:
                try:
                    tried = await self.provideTick()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("Mesh node global provide task failed")
            await asyncio.sleep(self.interval(PROVIDE_PAUSE if tried else PROVIDE_INTERVAL))

    async def pushTick(self) -> None:
        """
        Push this instance's due records to the k nodes nearest each record's key position. Records
        of one bundle block share one lookup, and at most PUSH_LOOKUPS_PER_ROUND lookups run per
        round. The records left wait for the next round. Each block's pushes go under a throwaway
        key of their own, see AnonymousSession, so no holder sees this node's key send records
        signed by its report key. Holders take pushes from throwaway keys from their own shared
        bucket, see answerRecords, so pushes never use up what anonymous lookups may ask.
        """
        async with self.node.pool.acquire() as conn:
            self.ownAuthors = await globalrecords.ownKeys(conn)
            rows = await globalrecords.ownDue(conn, PUSH_PER_ROUND, self.interval(globalrecords.REPUSH_SECONDS))
            allowed = {r["record_id"] for r in await globalrecords.ownRowsAllowed(conn, rows)}
        byBlock: Dict[int, List[Any]] = {}
        for row in rows:
            if row["record_id"] in allowed:
                position = globalrecords.positionOfItem(row["item_key"])
                byBlock.setdefault(keyspace.bundleGroup(position), []).append(row)
        pushed: List[int] = []
        for _block, group in list(byBlock.items())[:PUSH_LOOKUPS_PER_ROUND]:
            session = AnonymousSession(self)
            try:
                result = await self.lookup(globalrecords.positionOfItem(group[0]["item_key"]))
                items = [{"payload": r["payload"], "signature": r["signature"]} for r in group]
                acks = 0
                reached = capable = 0
                for contact in result.closest[: self.k]:
                    peer = await session.peer(contact)
                    if peer is None:
                        continue
                    reached += 1
                    # A holder gets only the kinds it holds.
                    sendable = globalrecords.itemsForCaps(items, peer.caps)
                    if not sendable:
                        continue
                    capable += 1
                    for batch in _recordGroups(sendable):
                        reply = await self._request(contact, {"t": "grec", "q": _queryId(), "items": batch}, session)
                        if reply and reply["t"] == "gack":
                            acks += 1
            finally:
                session.close()
            # Records of a kind no reachable holder takes count as pushed, so they are not tried every round.
            if acks or (reached and not capable):
                pushed.extend(r["id"] for r in group)
                self.stats["records_pushed"] += len(group)
        if pushed:
            async with self.node.pool.acquire() as conn:
                await globalrecords.markPushed(conn, pushed)

    def _sharedIntervals(self, peer: GlobalPeer) -> keyspace.Intervals:
        """The key intervals this node and the peer both hold, as seen from here."""
        return keyspace.intersectIntervals(self.heldIntervals, self.heldBy(peer.key))

    async def syncTick(self) -> None:
        """Reconcile one key interval with a connected node that holds it too, one not synced within SYNC_INTERVAL."""
        candidates = [
            p for p in self.peers.values() if p.hello.is_set() and "sync" in p.caps and not p.closed.is_set()
        ]
        if not candidates:
            return
        self.rng.shuffle(candidates)
        for peer in candidates:
            for start, end in self._sharedIntervals(peer):
                if time.monotonic() - self.lastSynced.get((peer.key, start), -math.inf) < self.interval(SYNC_INTERVAL):
                    continue
                self.lastSynced[(peer.key, start)] = time.monotonic()
                self.lastSynced.move_to_end((peer.key, start))
                while len(self.lastSynced) > SYNC_TRACKED:
                    self.lastSynced.popitem(last=False)
                result = await self.syncInterval(peer, start, end)
                logger.debug(
                    f"Reconciled {(end - start) / keyspace.SPACE_END:.4%} of the keyspace with {_short(peer.key)} "
                    f"in {result['sessions']} session(s), {result['refused']} refused and split {result['splits']} time(s)"
                )
                return

    async def _heldRecords(self, infoHash: str) -> List[Tuple[str, Any]]:
        """The records this node itself holds about a hash or digest, checked like those from a lookup."""
        async with self.node.pool.acquire() as conn:
            rows = await globalrecords.rowsForHash(conn, infoHash, RECORDS_PER_FIND)
        held = []
        for row in rows:
            if row["own"]:
                continue
            try:
                record = records.parse(row["payload"], row["signature"])
                globalrecords.checkGlobal(record)
            except RecordError:
                continue
            if infoHash in globalrecords.recordHashes(record):
                held.append((record.recordId, record))
        return held

    async def _keepFetched(self, found: List[Any]) -> Dict[str, int]:
        self._noteAuthors(found)
        async with self.node.pool.acquire() as conn:
            counts = await globaluse.storeFetched(conn, found, self.ownKeys(), self.recordWeight)
            facts = await globaluse.storeReleaseFacts(conn, found, self.ownKeys(), self.recordWeight)
        self.stats["release_facts_fetched"] += facts
        self.stats["reports_fetched"] += counts["malware"] + counts["dead"]
        self.stats["searches_fetched"] += counts["search.hashed"]
        return counts

    async def peerLookup(self, infoHash: str, want: int, btPort: Optional[int]) -> Dict[str, Any]:
        """
        For a download. Under one throwaway key, find the providers of the torrent, ask each with
        gask whether this instance may download from it until want of them said yes, and fetch the
        reports held at the torrent's key position. The record lookup runs beside the provider
        lookup, and each provider is asked as soon as an answer names it, so the asks overlap the
        lookups. The provider lookup stops once want providers agreed. Returns the admitted
        providers with their qBittorrent ports.
        """
        session = AnonymousSession(self)
        held = asyncio.ensure_future(self.findRecords(infoHash, session))
        admitted: List[Dict[str, Any]] = []
        counts = {"asked": 0, "busy": 0, "refused": 0}
        seen: Set[str] = set()
        waiting: List[Contact] = []
        asking: Set["asyncio.Future[None]"] = set()

        async def ask(contact: Contact) -> None:
            try:
                reply = await asyncio.wait_for(
                    self._request(contact, {"t": "gask", "q": _queryId(), "hash": infoHash, "port": btPort}, session),
                    ASK_TIMEOUT,
                )
            except TimeoutError:
                reply = None
            if not reply or reply["t"] != "gserve" or reply["hash"] != infoHash:
                counts["refused"] += 1
            elif reply["port"] is not None:
                admitted.append({"key": contact.key, "host": contact.host, "port": reply["port"]})
                self.stats["asks_admitted"] += 1
            elif reply["retry"]:
                counts["busy"] += 1
                self.stats["asks_busy"] += 1
            else:
                counts["refused"] += 1

        def launch() -> None:
            # As many asks run at once as providers are still wanted.
            while waiting and counts["asked"] < ASKS_PER_LOOKUP and len(admitted) + len(asking) < want:
                contact = waiting.pop(0)
                counts["asked"] += 1
                self.stats["asks_sent"] += 1
                task = asyncio.ensure_future(ask(contact))
                asking.add(task)
                task.add_done_callback(lambda done: (asking.discard(done), launch()))

        def offer(entries: List[Dict[str, Any]]) -> None:
            for entry in entries:
                contact = self._contactFrom({**entry, "coord": None})
                if contact is not None and contact.key not in seen:
                    seen.add(contact.key)
                    waiting.append(contact)
            launch()

        lookup = asyncio.ensure_future(self.findProviders(infoHash, max(want * 2, want + 4), session, offer))
        try:
            while len(admitted) < want:
                if lookup.done() and not asking:
                    break
                await asyncio.wait({lookup, *asking}, return_when=asyncio.FIRST_COMPLETED)
                if lookup.done() and not lookup.cancelled() and lookup.exception() is None:
                    # Entries this node holds itself join after the lookup.
                    offer(lookup.result().providers)
            rounds = 0
            if lookup.done() and not lookup.cancelled():
                if lookup.exception() is not None:
                    raise lookup.exception()
                rounds = lookup.result().rounds
            records = await held
            fetched = await self._keepFetched([r for _id, r in await self._heldRecords(infoHash)] + records.records)
            return {
                "providers": admitted[:want],
                "found": len(seen),
                "asked": counts["asked"],
                "busy": counts["busy"],
                "refused": counts["refused"],
                "reports": fetched,
                "rounds": rounds + records.rounds,
            }
        finally:
            for task in (lookup, held, *asking):
                if not task.done():
                    task.cancel()
            await asyncio.gather(lookup, held, *asking, return_exceptions=True)
            session.close()

    async def lookupTick(self) -> None:
        """
        Run the lookups other parts of Kinora asked for and keep their results. A lookup marked
        anonymous, and every peer lookup, runs under a throwaway key, and the reports and search
        facts a record lookup finds are kept for the rest of Kinora, see globaluse.
        """
        async with self.node.pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT id, info_hash, mode, want, anonymous, port FROM mesh_global_lookups WHERE done_at IS NULL "
                "ORDER BY requested_at LIMIT $1",
                LOOKUPS_PER_ROUND,
            )
        await asyncio.gather(*(self._runLookupRow(row) for row in rows))

    async def _runLookupRow(self, row: Any) -> None:
        """Run one row of mesh_global_lookups and write its result."""
        infoHash = row["info_hash"].lower()
        error = None
        result: Dict[str, Any] = {}
        rounds = 0
        session = AnonymousSession(self) if row["anonymous"] and row["mode"] in ("prov", "rec") else None
        try:
            if not records.isInfoHash(infoHash):
                raise ValueError("not an info hash")
            if row["mode"] == "peer":
                self.stats["anonymous_lookups"] += 1
                result = await self.peerLookup(infoHash, max(1, row["want"] or 8), row["port"])
                rounds = result.pop("rounds")
            else:
                if session is not None:
                    self.stats["anonymous_lookups"] += 1
                if row["mode"] == "prov":
                    found = await self.findProviders(infoHash, row["want"] or 8, session)
                    result = {
                        "providers": found.providers,
                        "closest": len(found.closest),
                        "popular": found.popular,
                    }
                elif row["mode"] == "rec":
                    found = await self.findRecords(infoHash, session)
                    held = await self._heldRecords(infoHash)
                    known = {recordId for recordId, _r in held}
                    allFound = [r for _id, r in held] + [r for r in found.records if r.recordId not in known]
                    result = {
                        "records": [
                            {"kind": r.kind, "author": r.author, "created": r.created, "body": r.body}
                            for r in allFound
                        ],
                        "closest": len(found.closest),
                        "kept": await self._keepFetched(allFound),
                    }
                else:
                    found = await self.lookup(keyspace.keyPosition(infoHash))
                    result = {"closest": [c.key for c in found.closest]}
                rounds = found.rounds
        except Exception as e:
            error = f"{type(e).__name__} {e}"[:500]
        finally:
            if session is not None:
                session.close()
        async with self.node.pool.acquire() as conn:
            await conn.execute(
                "UPDATE mesh_global_lookups SET done_at = (NOW() AT TIME ZONE 'UTC'), result = $2::jsonb, rounds = $3, error = $4 WHERE id = $1",
                row["id"],
                result,
                rounds,
                error,
            )

    async def serveTick(self) -> None:
        """
        Refresh the serving gate from the database and keep its admissions there for the peers
        task, reload the trust factors from the spot checks, and tell connected nodes what this
        instance sees of the built-in sites once per STATUS_GOSSIP_INTERVAL.
        """
        async with self.node.pool.acquire() as conn:
            state = await globalserve.loadState(conn, INVITE_FRESH_SECONDS)
            self.gate.update(state["on"], state["caps"], state["hashes"], state["invite"], state["balances"])
            await globalserve.saveAdmissions(conn, self.gate.rows())
            trust = _lowestTrust(await globaluse.trustFactors(conn))
            gossip = None
            if time.monotonic() - self.statusSentAt >= self.interval(STATUS_GOSSIP_INTERVAL):
                gossip = await globaluse.ownIndexerStatus(conn)
        if trust != self.trust:
            self.trust = trust
            self.reputation.invalidate()
        if gossip is not None:
            self.statusSentAt = time.monotonic()
            if gossip:
                await self.sendStatus(gossip)

    async def sendStatus(self, items: List[Dict[str, Any]]) -> int:
        """Send this instance's view of the built-in sites to every connected node that listed istat. Never relayed."""
        sent = 0
        message = {"t": "gstat", "items": items[: protocol.GLOBAL_MAX_STATUS]}
        for peer in list(self.peers.values()):
            if peer.hello.is_set() and not peer.closed.is_set() and not self.throwaway(peer) and "istat" in peer.caps:
                if await peer.sendSafely(message):
                    sent += 1
        self.stats["status_sent"] += sent
        return sent

    def status(self, storage: Dict[str, int]) -> Dict[str, Any]:
        estimate = self.estimate or self.churn.estimate()
        lookups = self.stats["lookups"]
        connected = [p for p in self.peers.values() if p.hello.is_set() and not p.closed.is_set()]
        desired = self._desiredKeys()
        return {
            "known": len(self.table) if self.table else 0,
            "verified": sum(1 for c in self.table.contacts() if c.verified) if self.table else 0,
            "connected": len(connected),
            "kept": sum(1 for p in connected if p.key in desired),
            "max_connections": MAX_CONNECTIONS,
            "k": self.k,
            "k_floor": churn.K_FLOOR,
            "k_ceiling": churn.K_CEILING,
            "k_measured": estimate.measured,
            "churn_p": round(estimate.p, 6),
            "mean_session_seconds": round(estimate.meanSessionSeconds),
            "return_rate": round(estimate.returnRate, 4),
            "departures": estimate.departures,
            "shards_held": _partsTouched(self.heldIntervals),
            "shard_count": STATUS_PARTS,
            "held_share": round(keyspace.intervalsShare(self.heldIntervals), 6),
            "records_held": storage.get("held", 0),
            "own_records": storage.get("own", 0),
            "storage_bytes": storage.get("held_bytes", 0),
            "storage_cap_bytes": self.limits.totalBytes,
            "providers_held": self.providers.total,
            "lookups": lookups,
            "lookups_found": self.stats["lookups_found"],
            "average_rounds": round(self.stats["rounds"] / lookups, 2) if lookups else None,
            "busy_sent": self.stats["busy_sent"],
            "busy_received": self.stats["busy_received"],
            "records_received": self.stats["records_received"],
            "records_refused": self.stats["records_refused"],
            "records_pushed": self.stats["records_pushed"],
            "syncs": self.stats["syncs"],
            "sync_refused": self.stats["sync_refused"],
            "sync_splits": self.stats["sync_splits"],
            "providers_announced": self.stats["providers_announced"],
            "providers_restored": self.stats["providers_restored"],
            "provides_allowed": len(self.provideAllowed),
            "provides_refused": self.stats["provides_refused"],
            "anonymous_lookups": self.stats["anonymous_lookups"],
            "anonymous_served": self.stats["anonymous_served"],
            "anonymous_evicted": self.stats["anonymous_evicted"],
            "work_bits": self.work.bits(self.admission.active >= self.admission.strict),
            "work_challenges": self.stats["work_challenges"],
            "work_accepted": self.stats["work_accepted"],
            "work_refused": self.stats["work_refused"],
            "work_served": self.stats["work_served"],
            "work_solved": self.stats["work_solved"],
            "work_unsolved": self.stats["work_unsolved"],
            "asks_sent": self.stats["asks_sent"],
            "asks_admitted": self.stats["asks_admitted"],
            "asks_busy": self.stats["asks_busy"],
            "serving": self.gate.summary(),
            "reports_fetched": self.stats["reports_fetched"],
            "searches_fetched": self.stats["searches_fetched"],
            "release_facts_fetched": self.stats["release_facts_fetched"],
            "status_sent": self.stats["status_sent"],
            "status_received": self.stats["status_received"],
            "status_dropped": self.stats["status_dropped"],
            "status_keys": len(self.indexerViews),
            "reputation_hits": self.reputation.hits,
            "reputation_misses": self.reputation.misses,
            "distrusted_keys": sum(1 for f in self.trust.values() if f < quota.TRUST_USE),
            "tracker": self.tracker,
            "coordinate": self.ownCoord(),
        }

    async def statusTick(self) -> None:
        async with self.node.pool.acquire() as conn:
            storage = await globalrecords.usage(conn)
            over = storage["held_bytes"] - self.limits.totalBytes
            if over > 0:
                await globalrecords.releaseNotHeld(conn, self.heldIntervals, over)
            await conn.execute(
                "UPDATE mesh_settings SET global_status = $1::jsonb, global_status_at = (NOW() AT TIME ZONE 'UTC') WHERE id = 1",
                self.status(storage),
            )
            entries = []
            for peer in self.peers.values():
                if peer.coord is not None and not peer.closed.is_set():
                    entries.append((peer.key, peer.coord, peer.rtt * 1000 if peer.rtt is not None else None))
            await coords.saveGlobal(conn, entries)
            views = [
                (key, site, state, float(at), self.weight(key))
                for key, view in self.indexerViews.items()
                for site, (state, at) in view.items()
            ]
            await globaluse.storeIndexerStatus(conn, views)

    async def saveTick(self) -> None:
        """
        Keep the known nodes with their key age and fairness, the sessions and the provider
        entries, for the next start. Only provider entries that changed since the last save are
        written, and the sessions only when one ended.
        """
        contacts = sorted(self.table.contacts(), key=lambda c: -c.lastSeen)[:SAVED_NODES]
        closed = list(self.churn.closed)[-SESSIONS_KEPT:]
        changes = self.providers.takeChanges()
        try:
            await self._save(contacts, closed, *changes)
        except BaseException:
            self.providers.changed = None
            raise
        self.savedSessions = closed

    async def _save(
        self,
        contacts: List[Contact],
        closed: List[Tuple[str, float, float, bool]],
        everything: bool,
        providers: List[Tuple[str, str, str, int, float, float, bool]],
        gone: List[Tuple[str, str]],
    ) -> None:
        async with self.node.pool.acquire() as conn:
            async with conn.transaction():
                if contacts:
                    await conn.execute(
                        """
                        INSERT INTO mesh_global_nodes
                            (public_key, host, port, verified, first_seen_at, last_seen_at, failures, answered, asked, coord)
                        SELECT k, h, p, v, to_timestamp(f) AT TIME ZONE 'UTC',
                               CASE WHEN l > 0 THEN to_timestamp(l) AT TIME ZONE 'UTC' END, fl, a, q, c::jsonb
                        FROM unnest($1::text[], $2::text[], $3::int[], $4::bool[], $5::float8[], $6::float8[],
                                    $7::int[], $8::bigint[], $9::bigint[], $10::text[]) AS t(k, h, p, v, f, l, fl, a, q, c)
                        ON CONFLICT (public_key) DO UPDATE SET
                            host = EXCLUDED.host, port = EXCLUDED.port, verified = EXCLUDED.verified,
                            first_seen_at = LEAST(mesh_global_nodes.first_seen_at, EXCLUDED.first_seen_at),
                            last_seen_at = COALESCE(EXCLUDED.last_seen_at, mesh_global_nodes.last_seen_at),
                            failures = EXCLUDED.failures, answered = EXCLUDED.answered, asked = EXCLUDED.asked,
                            coord = EXCLUDED.coord
                        """,
                        [c.key for c in contacts],
                        [c.host for c in contacts],
                        [c.port for c in contacts],
                        [c.verified for c in contacts],
                        [self.firstSeen.get(c.key, c.firstSeen) for c in contacts],
                        [c.lastSeen for c in contacts],
                        [c.failures for c in contacts],
                        [self.answered.get(c.key, 0) for c in contacts],
                        [self.asked.get(c.key, 0) for c in contacts],
                        [json.dumps(c.coord) if c.coord else None for c in contacts],
                    )
                await conn.execute(
                    "DELETE FROM mesh_global_nodes WHERE public_key IN (SELECT public_key FROM mesh_global_nodes "
                    "ORDER BY last_seen_at DESC NULLS LAST OFFSET $1)",
                    SAVED_NODES,
                )
                sessionsChanged = closed != self.savedSessions
                if sessionsChanged:
                    await conn.execute("DELETE FROM mesh_global_sessions WHERE ended_at IS NOT NULL")
                if closed and sessionsChanged:
                    await conn.execute(
                        """
                        INSERT INTO mesh_global_sessions (public_key, started_at, ended_at, departed)
                        SELECT k, to_timestamp(s) AT TIME ZONE 'UTC', to_timestamp(e) AT TIME ZONE 'UTC', d
                        FROM unnest($1::text[], $2::float8[], $3::float8[], $4::bool[]) AS t(k, s, e, d)
                        """,
                        [c[0] for c in closed],
                        [c[1] for c in closed],
                        [c[2] for c in closed],
                        [c[3] for c in closed],
                    )
                if everything:
                    await conn.execute("DELETE FROM mesh_global_provider_store")
                elif gone:
                    await conn.execute(
                        "DELETE FROM mesh_global_provider_store s USING unnest($1::text[], $2::text[]) AS g(h, k) "
                        "WHERE s.info_hash = g.h AND s.public_key = g.k",
                        [h for h, _k in gone],
                        [k for _h, k in gone],
                    )
                if providers:
                    await conn.execute(
                        """
                        INSERT INTO mesh_global_provider_store (info_hash, public_key, host, port, expires_at, weight, cached)
                        SELECT h, k, a, p, to_timestamp(x) AT TIME ZONE 'UTC', w, c
                        FROM unnest($1::text[], $2::text[], $3::text[], $4::int[], $5::float8[], $6::float8[], $7::bool[])
                            AS t(h, k, a, p, x, w, c)
                        ON CONFLICT (info_hash, public_key) DO UPDATE SET
                            host = EXCLUDED.host, port = EXCLUDED.port, expires_at = EXCLUDED.expires_at,
                            weight = EXCLUDED.weight, cached = EXCLUDED.cached
                        """,
                        [p[0] for p in providers],
                        [p[1] for p in providers],
                        [p[2] for p in providers],
                        [p[3] for p in providers],
                        [p[4] for p in providers],
                        [p[5] for p in providers],
                        [p[6] for p in providers],
                    )
                await globalrecords.removeExpired(conn)
                await globaluse.removeExpired(conn)
                await conn.execute(
                    "DELETE FROM mesh_global_lookups WHERE done_at < (NOW() AT TIME ZONE 'UTC') - INTERVAL '1 day'"
                )


class AnonymousSession:
    """
    Connections made under one throwaway key for one lookup. The key is made fresh, never stored
    and never used again, and every connection closes when the session does. At most
    ANONYMOUS_DIALS connections are open at once.
    """

    def __init__(self, net: GlobalNetwork) -> None:
        privateKey = Ed25519PrivateKey.generate()
        self.identity = Identity(publicKeyHex(privateKey.public_key()), privateKey, None)
        self.net = net
        self.peers: Dict[str, GlobalPeer] = {}
        self.slots = asyncio.Semaphore(ANONYMOUS_DIALS)
        self.failed: Set[str] = set()
        self.dialLocks: Dict[str, asyncio.Lock] = {}
        # Proofs of work this session made, by node key and info hash, with the outcome.
        self.proven: Dict[Tuple[str, str], bool] = {}

    @property
    def key(self) -> str:
        return self.identity.publicKey

    async def peer(self, contact: Contact) -> Optional[GlobalPeer]:
        lock = self.dialLocks.setdefault(contact.key, asyncio.Lock())
        async with lock:
            return await self._peer(contact)

    async def _peer(self, contact: Contact) -> Optional[GlobalPeer]:
        existing = self.peers.get(contact.key)
        if existing is not None and not existing.closed.is_set():
            return existing
        if contact.key in self.failed or not self.net._addressAllowed(contact.host):
            return None
        async with self.slots:
            try:
                peer = await self.net._dial(contact.host, contact.port, contact.key, throwaway=self.identity)
            except Exception as e:
                self.failed.add(contact.key)
                logger.debug(
                    f"Could not reach global node {_short(contact.key)} under a throwaway key. {type(e).__name__}"
                )
                return None
        self.peers[contact.key] = peer
        self.net.node.spawn(peer.run())
        try:
            await asyncio.wait_for(peer.hello.wait(), REQUEST_TIMEOUT)
        except TimeoutError:
            peer.close("no ghi before the timeout")
            self.failed.add(contact.key)
            return None
        return peer

    async def prove(self, peer: GlobalPeer, infoHash: str) -> bool:
        """
        Prove work for one hash to a node that lists pow, once per node and hash in this session.
        A difficulty above quota.POW_MAX_BITS is not attempted. False when no proof was accepted.
        """
        known = self.proven.get((peer.key, infoHash))
        if known is not None:
            return known
        self.proven[(peer.key, infoHash)] = False
        challenge = await peer.request({"t": "gwork", "q": _queryId(), "hash": infoHash, "nonce": None})
        if not challenge or challenge["t"] != "gpow" or challenge["bits"] > quota.POW_MAX_BITS:
            self.net.stats["work_unsolved"] += 1
            return False
        nonce = await asyncio.to_thread(quota.solveWork, challenge["seed"], self.key, infoHash, challenge["bits"])
        reply = await peer.request({"t": "gwork", "q": _queryId(), "hash": infoHash, "nonce": nonce})
        ok = bool(reply and reply["t"] == "gpow" and reply["ok"])
        self.net.stats["work_solved" if ok else "work_unsolved"] += 1
        self.proven[(peer.key, infoHash)] = ok
        return ok

    def close(self) -> None:
        for peer in self.peers.values():
            peer.close("the lookup is done")
        self.peers.clear()


def _lowestTrust(factors: Dict[str, float]) -> Dict[str, float]:
    """The TRUST_TRACKED lowest trust factors, so the keys caught lying most are the ones kept."""
    if len(factors) <= TRUST_TRACKED:
        return factors
    return dict(heapq.nsmallest(TRUST_TRACKED, factors.items(), key=lambda item: item[1]))


def _partsTouched(intervals: keyspace.Intervals) -> int:
    """How many of the STATUS_PARTS parts of the keyspace the intervals reach into."""
    shift = keyspace.ID_BITS - STATUS_PART_BITS
    parts: Set[int] = set()
    for start, end in intervals:
        parts.update(range(start >> shift, ((end - 1) >> shift) + 1))
    return len(parts)


def _parseItems(items: List[Dict[str, str]]) -> Tuple[List[records.Record], List[str]]:
    """Check received record items. Returns the records that passed and why each other one was refused."""
    parsed: List[records.Record] = []
    refusals: List[str] = []
    for item in items:
        try:
            parsed.append(records.parse(item["payload"], item["signature"]))
        except RecordError as e:
            refusals.append(str(e))
    return parsed, refusals


def _recordsAbout(infoHash: str, items: List[Dict[str, str]]) -> List[Tuple[str, records.Record]]:
    """The received records that pass the global checks and name a hash, by record id."""
    found = []
    for record in _parseItems(items)[0]:
        try:
            globalrecords.checkGlobal(record)
        except RecordError:
            continue
        if infoHash in globalrecords.recordHashes(record):
            found.append((record.recordId, record))
    return found


def _recordFrame(message: Dict[str, Any], items: List[Dict[str, str]], excludedKinds: Set[str]) -> bytes:
    """The frame of a message that carries records. Raises RecordError when one may not go to the node."""
    for record in globalrecords.checkOutgoingItems(items):
        if record.kind in excludedKinds:
            raise RecordError(f"{record.kind} records go only to nodes that hold them")
    return protocol.encodeFrame(message, compress=True)


def _recordGroups(items: List[Dict[str, str]]) -> List[List[Dict[str, str]]]:
    """Record items in groups that fit one message by count and size."""
    groups = []
    for batch in protocol.recordBatches(items):
        groups.extend(protocol.chunks(batch, protocol.GLOBAL_MAX_RECORDS))
    return groups


async def _sendRaw(writer: asyncio.StreamWriter, message: Dict[str, Any]) -> None:
    writer.write(protocol.encodeFrame(message))
    await asyncio.wait_for(writer.drain(), protocol.SEND_TIMEOUT)


async def _globalChallenge(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> Tuple[Dict[str, Any], str, str]:
    """
    Send the global hello on a new connection and read the challenge, checking the key it names
    signed the server proof over this connection's channel binding. Returns the challenge, the
    binding and the hello nonce. Raises ConnectionError on a refusal or a proof that fails.
    """
    binding = protocol.peerBinding(writer)
    nonce = secrets.token_hex(32)
    await _sendRaw(
        writer,
        {
            "t": "hello",
            "v": protocol.PROTOCOL_VERSION,
            "nonce": nonce,
            "tag": protocol.helloTag(GLOBAL_MESH_UID, nonce),
        },
    )
    challenge = await protocol.readFrame(reader, protocol.MAX_HANDSHAKE_FRAME_BYTES)
    if challenge["t"] != "challenge":
        raise ConnectionError(challenge.get("reason") or "expected a challenge")
    proof = protocol.serverProof(GLOBAL_MESH_UID, nonce, challenge["nonce"], binding)
    if not protocol.verifySignature(challenge["key"], challenge["sig"], proof):
        raise ConnectionError("the node did not prove its key over this connection")
    return challenge, binding, nonce
