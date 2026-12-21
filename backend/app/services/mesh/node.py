"""
The mesh node, the process that connects this instance to the other members of its meshes.

It runs in gluetun's network namespace, so every mesh connection uses the VPN tunnel and
the forwarded mesh port. The admin API only writes settings, meshes and invites to the
database. This process reads them and does the networking:
- listens for members on the mesh port and checks each one's key and membership
- dials every member that published an address, one connection per member and mesh, up to
  the private link budget, see PRIVATE_LINKS_MAX
- finds members again through rendezvous on public trackers when no stored address works
- finishes joins by presenting the invite secret to the inviting members
- reconciles records with each connected member and pushes new records as they appear
- publishes this instance's address in each mesh when the VPN public IP or port changes
- scrapes the trackers of stalled torrents the seeding rules ask about, so tracker traffic
  stays inside the VPN tunnel like qBittorrent's own
- publishes this instance's release facts, see facts, with a bootstrap pass over the index
  and a push of newly indexed releases, and takes part in the tracker seeder refresh
- publishes the shared work this instance takes part in, its RSS runs and its finished
  searches, see work and searchcache
- keeps each member's ping time from the keepalive pings, and probes the throughput of a
  member that shares its have list once after its address changes, rate limited, see peers
- asks the members that serve who has the downloads no have list names, answers their
  questions while this instance serves them, and passes on which torrents each member is
  downloading from the other, see serve
- places this instance's encrypted settings backup with members of invite meshes that hold
  backups, holds theirs when that is on, and fetches its own back for a restore, see backup
- keeps the members it is connected to now with each link's ping time, for the health view
- keeps this instance's network coordinate from the measured ping times, and publishes it in
  invite meshes so members can estimate latency, see coords and vivaldi
- runs the global mesh when its switch is on, see globalnet
- keeps the activity log within its age and size limits, see membership.ACTIVITY_CLASSES
- writes a heartbeat to mesh_settings so the settings page can show its state

Inbound connections have three budgets:
- before the hello names a mesh this node serves, PRE_AUTH_MAX_CONNECTIONS in all and
  PRE_AUTH_PER_IP from one IP address, each held at most PRE_AUTH_SECONDS. A client that stays
  silent or sends any other hello is held until then and closed, so all of them look the same
- members of private meshes, up to the private link budget, which counts inbound and outbound
  links together and is the number of other members, at most PRIVATE_LINKS_MAX. Past that a
  member links to part of the mesh only, and records reach the rest through relay, since every
  member pushes each new record to all its links and the periodic sync covers every author
- nodes of the global mesh, up to protocol.MAX_INBOUND_CONNECTIONS

Every address a member hands out passes addresses.isPublicHost before it is dialled, unless the
node runs with --allow-private-addresses for local tests.

New records are pushed the moment they commit. A trigger on mesh_records sends a NOTIFY
with the row id, and the node LISTENs on a direct PostgreSQL connection, since PgBouncer in
transaction mode cannot hold one. A slower poll by received_at catches anything a lost
LISTEN connection missed, and the periodic sync with each member catches the rest, see
privateSync.

The node uses its own small pool straight to PostgreSQL with a statement timeout, and at
most a few sync handlers use it at once, so a heavy sync cannot take connections or
PgBouncer slots from the API and the workers. Release bundles are written one at a time
with a pause between, and records are read for sending in small groups, so a bootstrap of
a large index runs as a steady trickle rather than one long burst.

When gluetun restarts, the namespace this container joined goes away and only the loopback
interface is left. The node then exits so Docker's restart policy starts the container
again inside gluetun's new namespace. When gluetun is recreated rather than restarted,
Docker cannot restart the container, because it refers to the old gluetun container by id.
Only docker compose up -d recreates it, and the settings page says so once the heartbeat
stops.

Run it with python -m app.services.mesh.node.
"""

import argparse
import asyncio
import datetime
import errno
import hmac
import json
import logging
import math
import os
import secrets
import shutil
import signal
import socket
import sys
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

import asyncpg

from app.core.client_addresses import normalizeAddress, throttleKey
from app.db import close_pool, get_pool
from app.db.connection import getDirectDsn, initDirectPool, terminatePool
from app.services.mesh import (
    addresses,
    backup,
    convergence,
    coords,
    facts,
    globalnet,
    insight,
    keys,
    localports,
    membership,
    notify,
    peers,
    privacy,
    privateSync,
    protocol,
    publish,
    rangesync,
    records,
    rendezvous,
    reports,
    scrape,
    searchcache,
    serve,
    versions,
    work,
)
from app.services.mesh.identity import Identity, loadIdentity, tlsFiles
from app.services.mesh.protocol import ProtocolError
from app.services.mesh.records import RecordError
from app.services.mesh.vivaldi import Vivaldi
from app.core.clock import utcNowNaive

logger = logging.getLogger("kinora.mesh")

# Seconds between runs of each periodic task.
LIFECYCLE_INTERVAL = 5
HEARTBEAT_INTERVAL = 20
CONNECT_INTERVAL = 60
JOIN_INTERVAL = 10
ADDRESS_INTERVAL = 60
LAST_SEEN_INTERVAL = 30
RESYNC_INTERVAL = 600
CLEANUP_INTERVAL = 3600
SCRAPE_INTERVAL = 30
NETWORK_CHECK_INTERVAL = 5

# Release facts. Seconds between bootstrap steps, the bundles each step writes per mesh, and
# the releases read per step.
BOOTSTRAP_INTERVAL = 5
BOOTSTRAP_BUNDLES_PER_STEP = 1
BOOTSTRAP_ROWS = 600
# Seconds a finished bootstrap pass waits before it looks again for releases to publish or renew.
BOOTSTRAP_IDLE_SECONDS = 1800
# Seconds new releases collect before they go out together, and the releases read per push query.
RELEASE_PUSH_SECONDS = 15
RELEASE_PUSH_ROWS = 2000
# Each push rereads releases first seen this long before the previous push, for rows from
# a transaction that committed late. Releases already published are skipped.
RELEASE_PUSH_OVERLAP_SECONDS = 120

# Seeder refresh. Seconds between steps, hashes scraped per step and mesh, hours before a
# hash is scraped again, and seconds the members taking part must stay the same before a
# step runs, so the split has settled after a connection change.
SEEDER_INTERVAL = 60
SEEDER_BATCH = 280
SEEDER_PERIOD_HOURS = 24
SEEDER_SETTLE_SECONDS = 120

# Seconds between shared work steps, which publish this instance's mesh.work choices, its RSS
# runs and its finished searches, see work and searchcache.
WORK_INTERVAL = 30

# Throughput probes over the mesh link. Seconds between checks for a member due a probe, the
# probe size in bytes, the shortest gap between two probes of one member, the most probes per
# hour across all members, and seconds to wait for the answer.
PROBE_INTERVAL = 60
PROBE_BYTES = 64 * 1024
PROBE_MIN_SECONDS = 1800
PROBE_MAX_PER_HOUR = 6
PROBE_TIMEOUT = 30

# Seconds between steps that send due who has questions and fetch messages, see serve.
SERVE_INTERVAL = 10

# Seconds between settings backup steps, which publish the holding choice, place this
# instance's backup with members and fetch it back when asked, see backup.
BACKUP_INTERVAL = 30

# Seconds between steps that keep the network coordinate and publish it in invite meshes.
COORD_INTERVAL = 60

# Ping samples the coordinate needs before it is published.
COORD_MIN_SAMPLES = 3

# Record ids read per query when answering a want, since bundles are large.
WANT_READ_GROUP = 100

# Bundle hashes kept in memory by record id, so building a sync index does not parse every bundle again.
BUNDLE_HASH_CACHE = 20000

# Seconds the site names that may be shared in a mesh are reused before they are read again.
SOURCES_CACHE_SECONDS = 60

# Seconds between fallback polls for new records while LISTEN works, and while it does not.
POLL_INTERVAL_LISTENING = 60
POLL_INTERVAL_UNLISTENED = 5

# Each fallback poll rereads rows received this many seconds before the previous poll, so a
# row from a transaction that committed after a later one is still found. Rows already
# pushed are skipped, and their ids are kept for a few overlaps.
POLL_OVERLAP_SECONDS = 120
PUSHED_KEEP_SECONDS = POLL_OVERLAP_SECONDS * 3

# Seconds a notified id waits for the rest of its transaction's ids before the push.
PUSH_COALESCE_SECONDS = 0.05

# Seconds between attempts to open the LISTEN connection, and between checks that it still works.
LISTEN_RETRY_SECONDS = 10
LISTEN_CHECK_SECONDS = 30
NOTIFY_CHANNEL = "kinora_mesh_records"

# The node's own database pool, its statement timeout, and how many sync handlers may use it
# at once across all connections. The rest of the pool stays free for the periodic tasks.
POOL_SIZE = 4
STATEMENT_TIMEOUT_SECONDS = 30
SYNC_CONCURRENCY = 2

# Received records stored per transaction, each in its own savepoint.
STORE_BATCH = 100

# Expired records deleted per statement through the expiry index, and the pause between
# statements so cleanup never holds the table for long.
CLEANUP_BATCH = 5000
CLEANUP_PAUSE_SECONDS = 0.2

# Stalled torrents scraped per scrape run.
SCRAPE_BATCH = 8

# Dead checks kept after their last scrape request, so a torrent is not scraped again right away.
DEAD_CHECK_KEEP_DAYS = 7

# Delay before redialing a member or retrying a join after a failure, doubled per failure.
RETRY_MIN_SECONDS = 15
RETRY_MAX_SECONDS = 900
# Addresses and members with a retry time before the ones long past due are dropped.
BACKOFF_TRACKED = 2000

# An address record is republished once it is this close to expiring.
ADDRESS_RENEW_DAYS = 7

# Rows read per push query, and per fallback poll query, which reads whole records. A bundle
# is far larger than other records, so the poll reads fewer at a time.
PUSH_BATCH = 2000
POLL_READ_ROWS = 300

# Addresses from trackers dialed per mesh per rendezvous round.
RENDEZVOUS_MAX_DIALS = 16

# Activity log lines for refused records and connections, as a token bucket per minute.
REFUSAL_LOG_BURST = 20
REFUSAL_LOG_PER_MINUTE = 20

# Refusals that can pass once the membership records in the same batch are applied.
MEMBERSHIP_ERRORS = membership.MEMBERSHIP_ERRORS

# A mesh left with a forget request is deleted this long after the request reached a member,
# or after the longer wait when no member was connected to receive it.
LEAVE_SETTLE_SECONDS = 5
LEAVE_GRACE_SECONDS = 600
LEAVE_INTERVAL = 5

# A connection made with the retired key, to pass a rotation or revocation on, is closed
# after this long if the member has not closed it already.
RETIRED_PEER_SECONDS = 120

# Failed join attempts without an explicit refusal before the join failure is notified.
JOIN_FAILURES_BEFORE_NOTICE = 3

# Inbound connections that have not yet named a mesh this node serves, in all and from one IP
# address, and the seconds each has from its first byte to send that hello.
PRE_AUTH_MAX_CONNECTIONS = 32
PRE_AUTH_PER_IP = 4
PRE_AUTH_SECONDS = 5

# Most links to members of private meshes, inbound and outbound together. Below it every member
# gets a direct link, see the module docstring.
PRIVATE_LINKS_MAX = 256

# A mesh's record index is built again after this long even without a write, so changed share
# settings and expired records drop out of it, see privateSync.
PRIVATE_INDEX_SECONDS = 300

# Rounds one range sync may take, counted by each side, and the sessions remembered per link.
PRIVATE_SYNC_MAX_ROUNDS = 32
PRIVATE_SYNC_SESSIONS = 16

# Records a revoked key signed that still travel, so members that missed the change learn it.
# A key replaced by a rotation keeps the records it signed before the rotation.
_KEY_KINDS_SQL = ", ".join(f"'{kind}'" for kind in sorted(records.KEY_KINDS))
RELAYABLE_SQL = f"""
    NOT EXISTS (
        SELECT 1 FROM mesh_members mm
        WHERE mm.mesh_id = r.mesh_id AND mm.public_key = r.author_key AND mm.revoked_at IS NOT NULL
          AND r.kind NOT IN ({_KEY_KINDS_SQL})
          AND NOT (mm.rotated_to IS NOT NULL AND (r.created_at, r.seq) < (mm.revoked_at, mm.rotated_seq))
    )
"""

# A refused record is not asked for again for this long, so a peer offering it at every
# sync does not cause a transfer and a refusal each time. Membership refusals are not kept,
# since a later member.add can make them pass.
REFUSED_KEEP_SECONDS = 3600
REFUSED_MAX_IDS = 20000

# Records deferred per connection until the membership records they depend on arrive.
DEFERRED_MAX_IDS = 5000

# Exit status when the network namespace is gone, so the restart is visible in docker ps.
NETWORK_LOST_EXIT_CODE = 3

# Consecutive network checks that must find no interface before the node exits.
NETWORK_LOST_CHECKS = 2

PeerId = Tuple[int, str]


def _short(key: str) -> str:
    return key[:12]


def networkAlive() -> bool:
    """False when the network namespace has only the loopback interface left."""
    try:
        names = [name for _index, name in socket.if_nameindex()]
    except OSError, AttributeError:
        return True
    return any(name != "lo" for name in names)


def probeDue(
    state: Optional[Dict[str, Any]],
    probedAt: Optional[float],
    recentProbes: List[float],
    now: float,
    minSeconds: float,
    maxPerHour: int = PROBE_MAX_PER_HOUR,
) -> bool:
    """
    Whether a member is due a throughput probe. It must have published a peer address, which
    shows it understands probes, its mesh address must differ from the one its last probe ran
    against or that probe must have failed, it must not have been probed within minSeconds by
    this process or by the stored time, and the hourly budget across members must have room.
    """
    if not state or not state.get("capable") or not state.get("host"):
        return False
    sameAddress = (state.get("probe_host"), state.get("probe_port")) == (state.get("host"), state.get("port"))
    if sameAddress and not state.get("probe_error"):
        return False
    if probedAt is not None and now - probedAt < minSeconds:
        return False
    probeAt = state.get("probe_at")
    if probeAt is not None and (utcNowNaive() - probeAt).total_seconds() < minSeconds:
        return False
    return len([t for t in recentProbes if now - t < 3600]) < maxPerHour


class Refused(Exception):
    """The other side declined the connection, or this side declined it, with a reason."""


async def _sendRaw(writer: asyncio.StreamWriter, message: Dict[str, Any]) -> None:
    writer.write(protocol.encodeFrame(message))
    await asyncio.wait_for(writer.drain(), protocol.SEND_TIMEOUT)


def _abort(writer: asyncio.StreamWriter) -> None:
    transport = writer.transport
    if transport and not transport.is_closing():
        transport.abort()


def _itemsById(items: List[Dict[str, str]]) -> Dict[str, Dict[str, str]]:
    """Received record items by record id, each once."""
    return {records.recordId(item["payload"], item["signature"]): item for item in items}


def _parseItems(byId: Dict[str, Dict[str, str]]) -> Tuple[List[records.Record], List[Tuple[str, str]]]:
    """Check received items. Returns the records that passed, and the id and reason of each refused one."""
    parsed: List[records.Record] = []
    refused: List[Tuple[str, str]] = []
    for recordId, item in byId.items():
        try:
            parsed.append(records.parse(item["payload"], item["signature"]))
        except RecordError as e:
            refused.append((recordId, str(e)))
    return parsed, refused


class Backoff:
    """Next attempt times per key, doubling the delay after each failure."""

    def __init__(self) -> None:
        self.state: Dict[Any, Tuple[float, float]] = {}

    def due(self, key: Any) -> bool:
        entry = self.state.get(key)
        return entry is None or time.monotonic() >= entry[0]

    def failed(self, key: Any) -> float:
        delay = self.state.get(key, (0.0, RETRY_MIN_SECONDS / 2))[1] * 2
        delay = min(max(delay, RETRY_MIN_SECONDS), RETRY_MAX_SECONDS)
        now = time.monotonic()
        self.state[key] = (now + delay, delay)
        if len(self.state) > BACKOFF_TRACKED:
            # A key not tried again long after it was due is gone, such as an address no tracker lists any more.
            self.state = {k: entry for k, entry in self.state.items() if entry[0] > now - RETRY_MAX_SECONDS}
        return delay

    def succeeded(self, key: Any) -> None:
        self.state.pop(key, None)


class ExpiringIds:
    """Ids remembered for a fixed time, with a size bound that drops the oldest first."""

    def __init__(self, keepSeconds: float, maxIds: int) -> None:
        self.keepSeconds = keepSeconds
        self.maxIds = maxIds
        self.entries: Dict[Any, float] = {}

    def add(self, value: Any) -> None:
        self.entries.pop(value, None)
        self.entries[value] = time.monotonic()
        while len(self.entries) > self.maxIds:
            self.entries.pop(next(iter(self.entries)))

    def __contains__(self, value: Any) -> bool:
        added = self.entries.get(value)
        return added is not None and time.monotonic() - added < self.keepSeconds

    def prune(self) -> None:
        cutoff = time.monotonic() - self.keepSeconds
        # Insertion order is age order, since add moves a value to the end.
        while self.entries:
            oldest = next(iter(self.entries))
            if self.entries[oldest] >= cutoff:
                break
            del self.entries[oldest]


class Peer:
    """One authenticated connection to a member, scoped to one mesh."""

    def __init__(
        self,
        node: "MeshNode",
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        meshId: int,
        meshUid: str,
        peerKey: str,
        dialerKey: str,
    ):
        self.node = node
        self.reader = reader
        self.writer = writer
        self.meshId = meshId
        self.meshUid = meshUid
        self.peerKey = peerKey
        # The key of the side that opened the connection, used to settle duplicate connections.
        self.dialerKey = dialerKey
        self.closed = asyncio.Event()
        self.sendLock = asyncio.Lock()
        self.limiter = protocol.RateLimiter()
        # Set on a connection made with the retired key, which only passes a rotation or a
        # revocation on, and the time it opened.
        self.viaRetired = False
        self.opened = time.monotonic()
        # Whether the member takes part in the seeder refresh in this mesh, from its status message.
        self.refreshes = False
        # Records this member sent that were refused only because the membership records
        # they depend on had not arrived yet. They are asked for again once a later batch
        # stores membership records, so catching up does not wait for the periodic sync.
        self.deferredIds: Set[str] = set()
        # Ping time measurement. When the last ping went out, and the last round trip in seconds.
        self.pingSentAt: Optional[float] = None
        self.lastRoundTrip: Optional[float] = None
        # Throughput probe state. The nonce of the probe in flight and the event its answer
        # sets, and when this side last answered a probe from the member.
        self.probeNonce: Optional[str] = None
        self.probeAnswered = asyncio.Event()
        self.lastProbeAnswer = -math.inf
        # Who has questions sent to the member and not answered yet, by query id, with when
        # each went out and the hashes it asked about.
        self.pendingQueries: Dict[str, Tuple[float, List[str]]] = {}
        # The hashes the last fetch message to the member listed, and when it went out.
        self.fetchSent: List[str] = []
        self.fetchSentAt = -math.inf
        # When the last bget went to the member, and whether its bblob is still awaited.
        self.backupGetAt = -math.inf
        self.backupGetPending = False
        # When the connection opened, for the health view.
        self.connectedAt = utcNowNaive()
        # The rounds each range sync session on this link took so far.
        self.syncRounds: Dict[str, int] = {}

    @property
    def peerId(self) -> PeerId:
        return (self.meshId, self.peerKey)

    @property
    def outbound(self) -> bool:
        return self.dialerKey != self.peerKey

    @property
    def remoteAddress(self) -> Optional[Tuple[str, int]]:
        peername = self.writer.get_extra_info("peername")
        return (str(peername[0]), int(peername[1])) if peername else None

    async def send(self, message: Dict[str, Any]) -> None:
        if self.closed.is_set():
            return
        await self.sendFrame(await protocol.packFrame(message))

    async def sendFrame(self, frame: bytes) -> None:
        """Send a frame that is already encoded, which many members may share."""
        async with self.sendLock:
            if self.closed.is_set():
                return
            self.writer.write(frame)
            await asyncio.wait_for(self.writer.drain(), protocol.SEND_TIMEOUT)

    async def sendFramesSafely(self, frames: List[bytes]) -> None:
        """Send encoded frames in order, closing the connection instead of raising when a send fails."""
        try:
            for frame in frames:
                await self.sendFrame(frame)
        except (OSError, TimeoutError) as e:
            self.close(f"send failed. {e}")

    async def sendUncompressed(self, message: Dict[str, Any]) -> None:
        """Send without compression, for a probe whose size must reach the wire as it is."""
        if self.closed.is_set():
            return
        frame = protocol.encodeFrame(message)
        async with self.sendLock:
            self.writer.write(frame)
            await asyncio.wait_for(self.writer.drain(), protocol.SEND_TIMEOUT)

    async def sendSafely(self, message: Dict[str, Any]) -> None:
        """Send, closing the connection instead of raising when the send fails."""
        try:
            await self.send(message)
        except (OSError, TimeoutError, ProtocolError) as e:
            self.close(f"send failed. {e}")

    def close(self, reason: str) -> None:
        if self.closed.is_set():
            return
        self.closed.set()
        logger.info(f"Closed the connection with {_short(self.peerKey)} in mesh {self.meshId}. {reason}")
        _abort(self.writer)

    async def run(self) -> None:
        keepalive = asyncio.create_task(self._keepalive())
        reason = "connection ended"
        try:
            await self.node.startSync(self)
            await self.node.sendStatus(self)
            while not self.closed.is_set():
                message = await asyncio.wait_for(
                    protocol.readFrame(self.reader, allowCompressed=True), protocol.IDLE_TIMEOUT
                )
                if not self.limiter.allow():
                    raise ProtocolError("message rate limit passed")
                await self._handle(message)
        except ProtocolError as e:
            reason = f"protocol error. {e}"
            try:
                await asyncio.wait_for(self._sendError(str(e)), 2)
            except Exception:
                pass
        except Refused as e:
            reason = f"the member closed it. {e}"
        except TimeoutError:
            reason = "no messages before the idle timeout"
        except (EOFError, OSError) as e:
            reason = f"connection lost. {type(e).__name__}"
        except Exception as e:
            logger.exception(f"Mesh connection with {_short(self.peerKey)} failed")
            reason = f"internal error. {type(e).__name__}"
        finally:
            keepalive.cancel()
            self.close(reason)
            self.node.unregister(self)

    async def _sendError(self, reason: str) -> None:
        text = "".join(c for c in reason if c.isprintable())[:200] or "error"
        frame = protocol.encodeFrame({"t": "error", "reason": text})
        self.writer.write(frame)
        await self.writer.drain()

    async def _keepalive(self) -> None:
        lastSync = time.monotonic()
        while not self.closed.is_set():
            await asyncio.sleep(self.node.pingInterval)
            self.pingSentAt = time.monotonic()
            await self.sendSafely({"t": "ping"})
            if time.monotonic() - lastSync >= RESYNC_INTERVAL:
                lastSync = time.monotonic()
                try:
                    await self.node.startSync(self)
                except Exception as e:
                    logger.warning(f"Periodic sync with {_short(self.peerKey)} failed. {e}")

    async def _handle(self, message: Dict[str, Any]) -> None:
        kind = message["t"]
        if kind == "ping":
            await self.send({"t": "pong"})
        elif kind == "pong":
            if self.pingSentAt is not None:
                self.lastRoundTrip = time.monotonic() - self.pingSentAt
                self.pingSentAt = None
                self.node.spawn(self.node._guarded("ping", lambda: self.node.notePing(self)))
        elif kind == "probe":
            # A member probing more often than allowed gets no answer, and its probe times out.
            if time.monotonic() - self.lastProbeAnswer >= protocol.PROBE_ANSWER_MIN_SECONDS:
                self.lastProbeAnswer = time.monotonic()
                await self.send({"t": "probed", "n": message["n"]})
        elif kind == "probed":
            if self.probeNonce is not None and hmac.compare_digest(message["n"], self.probeNonce):
                self.probeAnswered.set()
        elif kind == "want":
            await self.node.onWant(self, message["ids"])
        elif kind == "records":
            await self.node.onRecords(self, message["items"])
        elif kind == "gsync":
            await self.node.onPrivateSync(self, message)
        elif kind == "status":
            if self.refreshes != message["refresh"]:
                self.refreshes = message["refresh"]
                self.node.participantsChanged[self.meshId] = time.monotonic()
        elif kind == "whohas":
            await self.node.onWhoHas(self, message)
        elif kind == "has":
            await self.node.onHas(self, message)
        elif kind == "fetch":
            await self.node.onFetch(self, message)
        elif kind == "bput":
            await self.node.onBackupPut(self, message)
        elif kind == "bheld":
            await self.node.onBackupHeld(self, message)
        elif kind == "bget":
            await self.node.onBackupGet(self)
        elif kind == "bblob":
            await self.node.onBackupBlob(self, message)
        elif kind == "bdrop":
            await self.node.onBackupDrop(self)
        elif kind == "error":
            raise Refused(message["reason"])
        else:
            raise ProtocolError(f"{kind} is not allowed after the handshake")


class InboundSlot:
    """
    One inbound connection's place in the budgets. It counts as pre-auth from its first byte
    until its hello names a mesh this node serves, and a global one counts against the global
    budget for its life. A private member's link counts in the node's peers.
    """

    def __init__(self, node: "MeshNode", ip: str) -> None:
        self.node = node
        self.ip = ip
        # The per-address budget counts an IPv6 peer as its /64, since one host can use any address in it.
        self.budgetKey = throttleKey(ip) or ""
        self.preAuth = True
        self.isGlobal = False
        node.preAuth += 1
        node.preAuthByIp[self.budgetKey] = node.preAuthByIp.get(self.budgetKey, 0) + 1

    def _leavePreAuth(self) -> None:
        if not self.preAuth:
            return
        self.preAuth = False
        self.node.preAuth -= 1
        left = self.node.preAuthByIp.get(self.budgetKey, 1) - 1
        if left > 0:
            self.node.preAuthByIp[self.budgetKey] = left
        else:
            self.node.preAuthByIp.pop(self.budgetKey, None)

    def admitPrivate(self) -> None:
        self._leavePreAuth()

    def admitGlobal(self) -> bool:
        """Move the connection to the global budget. False when that budget is full."""
        self._leavePreAuth()
        if self.node.globalInbound >= protocol.MAX_INBOUND_CONNECTIONS:
            return False
        self.isGlobal = True
        self.node.globalInbound += 1
        return True

    def release(self) -> None:
        self._leavePreAuth()
        if self.isGlobal:
            self.isGlobal = False
            self.node.globalInbound -= 1


class MeshNode:
    def __init__(
        self,
        listenPort: Optional[int] = None,
        publicHost: Optional[str] = None,
        trackers: Optional[List[str]] = None,
        rendezvousInterval: Optional[float] = None,
        allowPrivateRendezvous: bool = False,
        listenEnabled: bool = True,
        seederTrackers: Optional[List[str]] = None,
        allowPrivateScrape: bool = False,
        seederPeriodHours: Optional[float] = None,
        seederInterval: Optional[float] = None,
        seederSettleSeconds: Optional[float] = None,
        releasePushSeconds: Optional[float] = None,
        bootstrapInterval: Optional[float] = None,
        workInterval: Optional[float] = None,
        rssReportGap: Optional[float] = None,
        pingInterval: Optional[float] = None,
        probeInterval: Optional[float] = None,
        probeMinSeconds: Optional[float] = None,
        serveInterval: Optional[float] = None,
        backupInterval: Optional[float] = None,
        globalTrackers: Optional[List[str]] = None,
        globalAllowPrivate: bool = False,
        globalScale: Optional[float] = None,
        coordInterval: Optional[float] = None,
        privateLinksMax: Optional[int] = None,
        preAuthSeconds: Optional[float] = None,
    ):
        self.privateLinksMax = PRIVATE_LINKS_MAX if privateLinksMax is None else privateLinksMax
        self.preAuthSeconds = preAuthSeconds or PRE_AUTH_SECONDS
        # Other members across the meshes this node serves, which sizes the private link budget.
        self.memberCount = 0
        # Each private mesh's record index, see privateSync, and what building them cost.
        self.meshIndexes: Dict[int, privateSync.MeshIndex] = {}
        self.syncStats: Dict[str, int] = {"index_builds": 0, "index_rows": 0, "range_syncs": 0}
        # The lock each mesh's index is built under, and the records stored while a build runs,
        # None once a write made that build out of date.
        self.indexLocks: Dict[int, asyncio.Lock] = {}
        self.indexArrivals: Dict[int, Optional[List[Tuple[str, str]]]] = {}
        # Facts held per mesh and member at most, see facts.applyBundle. Counted again after each cleanup.
        self.factsHeld: Dict[Tuple[int, str], int] = {}
        self.serveInterval = serveInterval or SERVE_INTERVAL
        self.backupInterval = backupInterval or BACKUP_INTERVAL
        # Who has hashes and fetch messages sent to each member key per day, kept under the
        # limits the member enforces, so it never refuses what this node sends.
        self.sentToday: Dict[Tuple[str, str, int], int] = {}
        self.pingInterval = pingInterval or protocol.PING_INTERVAL
        self.probeInterval = probeInterval or PROBE_INTERVAL
        self.probeMinSeconds = PROBE_MIN_SECONDS if probeMinSeconds is None else probeMinSeconds
        # When each member was last probed by this process, and the probe times in the last hour.
        self.probedAt: Dict[str, float] = {}
        self.probeTimes: List[float] = []
        # Overrides for development and tests, in place of the configured port and gluetun's IP.
        self.listenPortOverride = listenPort
        self.publicHostOverride = publicHost
        # A development or test node with a fixed public host never announces to the public
        # trackers unless trackers are named, so tests cannot reach real trackers.
        if trackers is None:
            trackers = [] if publicHost else list(rendezvous.DEFAULT_TRACKERS)
        self.trackers = trackers
        self.allowPrivateRendezvous = allowPrivateRendezvous
        self.rendezvousInterval = rendezvousInterval or rendezvous.ANNOUNCE_INTERVAL
        self.rendezvousMinGap = min(rendezvous.MIN_ROUND_GAP, self.rendezvousInterval)
        self.trackerSpacing = min(rendezvous.TRACKER_SPACING, self.rendezvousInterval)
        self.rendezvousAddress: Optional[Tuple[str, int]] = None
        self.rendezvousNow = asyncio.Event()
        self.listenEnabled = listenEnabled
        # The trackers the seeder refresh scrapes. Like rendezvous, a node with a fixed public
        # host scrapes none unless they are named, so tests cannot reach real trackers.
        if seederTrackers is None:
            seederTrackers = [] if publicHost else list(facts.PUBLIC_TRACKERS)
        self.seederTrackers = seederTrackers
        self.allowPrivateScrape = allowPrivateScrape
        self.seederPeriodSeconds = (seederPeriodHours or SEEDER_PERIOD_HOURS) * 3600
        self.seederInterval = seederInterval or SEEDER_INTERVAL
        self.seederSettleSeconds = SEEDER_SETTLE_SECONDS if seederSettleSeconds is None else seederSettleSeconds
        self.releasePushSeconds = releasePushSeconds or RELEASE_PUSH_SECONDS
        self.bootstrapInterval = bootstrapInterval or BOOTSTRAP_INTERVAL
        self.workInterval = workInterval or WORK_INTERVAL
        self.rssReportGap = work.RSS_REPORT_MIN_SECONDS if rssReportGap is None else rssReportGap
        # Release fact state per mesh. The bootstrap pass's last hash, when a finished pass may
        # look again, and the share switch as last seen, so turning it on starts a new pass.
        self.bootstrapCursor: Dict[int, str] = {}
        self.bootstrapIdleUntil: Dict[int, float] = {}
        self.bootstrapShareOn: Dict[int, bool] = {}
        self.pushCursor: Optional[datetime.datetime] = None
        # One publisher at a time, so the bootstrap and the push never write the same release twice.
        self.releaseLock = asyncio.Lock()
        # The seeder refresh choice last sent to members per mesh, and when the members
        # taking part last changed.
        self.refreshSent: Dict[int, bool] = {}
        self.participantsChanged: Dict[int, float] = {}
        self.activeSince = time.monotonic()
        self.bundleHashCache: Dict[str, Tuple[str, List[str]]] = {}
        self.sourcesCache: Dict[int, Tuple[float, List[str]]] = {}
        self.pool: Optional[asyncpg.Pool] = None
        self.identity: Optional[Identity] = None
        # The key replaced by a rotation or ended by a self-revoke, while it is kept, and why.
        self.retired: Optional[Identity] = None
        self.retiredReason: Optional[str] = None
        # Members the retired key already passed a revocation to, or that knew it already.
        self.announced: Set[PeerId] = set()
        # When this instance's forget request last reached a member, per mesh being left.
        self.forgetSent: Dict[int, float] = {}
        self.joinFailures: Dict[int, int] = {}
        self.port: Optional[int] = None
        self.server: Optional[asyncio.Server] = None
        # While the mesh is idle with a port set, a listener that answers nothing keeps the
        # port reachable, so Kinora can test from outside that the VPN forwards it.
        self.probeServer: Optional[asyncio.Server] = None
        self.probePort: Optional[int] = None
        # The TLS context inbound connections use, the channel binding of its certificate, and
        # when and for which public address it was made, see _renewTls.
        self.serverContext = None
        self.serverBinding: Optional[str] = None
        self.tlsMadeAt = -math.inf
        self.tlsHost: Optional[str] = None
        self.clientContext = protocol.clientContext()
        self.active = False
        self.stateError: Optional[str] = None
        self.addressError: Optional[str] = None
        self.publicHost: Optional[str] = None
        self.peers: Dict[PeerId, Peer] = {}
        self.dialing: Set[PeerId] = set()
        self.joining: Set[int] = set()
        self.joinDialing: Set[int] = set()
        # Meshes whose hello this node answers, as (id, mesh uid), refreshed by the lifecycle task.
        self.servedMeshes: List[Tuple[int, str]] = []
        self.preAuth = 0
        self.preAuthByIp: Dict[str, int] = {}
        self.globalInbound = 0
        self.memberBackoff = Backoff()
        self.joinBackoff = Backoff()
        self.refusalLog = protocol.RateLimiter(REFUSAL_LOG_BURST, REFUSAL_LOG_PER_MINUTE / 60)
        self.refusedIds = ExpiringIds(REFUSED_KEEP_SECONDS, REFUSED_MAX_IDS)
        self.syncSlots = asyncio.Semaphore(SYNC_CONCURRENCY)
        # Push state. Row ids already pushed, ids notified and not yet pushed, and the
        # received_at the next fallback poll starts from.
        self.pushedIds = ExpiringIds(PUSHED_KEEP_SECONDS, PUSH_BATCH * 50)
        self.notifiedIds: Set[int] = set()
        self.pushWake = asyncio.Event()
        self.pushLock = asyncio.Lock()
        self.pollNow = asyncio.Event()
        self.pollCursor: Optional[datetime.datetime] = None
        self.listening = False
        self.networkMisses = 0
        self.networkLost = False
        self.connectNow = asyncio.Event()
        self.stopping = asyncio.Event()
        self.tasks: Set[asyncio.Task] = set()
        # This instance's network coordinate, the members' newest ones, and the coordinate and
        # time of the last node.coord record, see coords.
        self.vivaldi = Vivaldi()
        self.coordLoaded = False
        self.coordInterval = coordInterval or COORD_INTERVAL
        self.memberCoords: Dict[str, Any] = {}
        self.coordPublished: Optional[Tuple[Any, float]] = None
        # The global mesh. Like rendezvous, a node with a fixed public host announces to no
        # public tracker unless trackers are named, so tests cannot reach real trackers.
        if globalTrackers is None:
            globalTrackers = [] if publicHost else list(rendezvous.DEFAULT_TRACKERS)
        self.globalNet = globalnet.GlobalNetwork(
            self, globalTrackers, globalAllowPrivate, globalScale or 1.0, pingInterval=self.pingInterval
        )

    # Lifecycle

    async def run(self) -> None:
        self.pool = await get_pool()
        loops = [
            ("lifecycle", LIFECYCLE_INTERVAL, self.lifecycleTick),
            ("heartbeat", HEARTBEAT_INTERVAL, self.heartbeatTick),
            ("join", JOIN_INTERVAL, self.joinTick),
            ("address", ADDRESS_INTERVAL, self.addressTick),
            ("last seen", LAST_SEEN_INTERVAL, self.lastSeenTick),
            ("cleanup", CLEANUP_INTERVAL, self.cleanupTick),
            ("scrape", SCRAPE_INTERVAL, self.scrapeTick),
            ("network", NETWORK_CHECK_INTERVAL, self.networkTick),
            ("leave", LEAVE_INTERVAL, self.leaveTick),
            ("release bootstrap", self.bootstrapInterval, self.bootstrapTick),
            ("release push", self.releasePushSeconds, self.releasePushTick),
            ("seeder refresh", self.seederInterval, self.seederTick),
            ("shared work", self.workInterval, self.workTick),
            ("probe", self.probeInterval, self.probeTick),
            ("serve", self.serveInterval, self.serveTick),
            ("backup", self.backupInterval, self.backupTick),
            ("coordinates", self.coordInterval, self.coordTick),
        ]
        await self._guarded("lifecycle", self.lifecycleTick)
        runners = [asyncio.create_task(self._loop(*entry)) for entry in loops]
        runners.append(asyncio.create_task(self._connectLoop()))
        runners.append(asyncio.create_task(self._pushLoop()))
        runners.append(asyncio.create_task(self._pollLoop()))
        runners.append(asyncio.create_task(self._rendezvousLoop()))
        runners.append(asyncio.create_task(self.globalNet.run()))
        if self.listenEnabled:
            runners.append(asyncio.create_task(self._listenLoop()))
        logger.info("Mesh node started")
        await self.stopping.wait()
        for runner in runners:
            runner.cancel()
        await self.deactivate("The mesh node stopped")
        if not self.networkLost:
            await self._guarded("heartbeat", self.heartbeatTick)

    async def _guarded(self, name: str, tick: Callable) -> None:
        try:
            await tick()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception(f"Mesh node {name} task failed")

    async def _loop(self, name: str, interval: float, tick: Callable) -> None:
        while True:
            await asyncio.sleep(interval)
            await self._guarded(name, tick)

    async def _connectLoop(self) -> None:
        while True:
            try:
                await asyncio.wait_for(self.connectNow.wait(), CONNECT_INTERVAL)
            except TimeoutError:
                pass
            self.connectNow.clear()
            await self._guarded("connect", self.connectTick)

    def spawn(self, coroutine) -> None:
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def networkTick(self) -> None:
        """Stop the process once the network namespace lost every interface but loopback."""
        if networkAlive():
            self.networkMisses = 0
            return
        self.networkMisses += 1
        if self.networkMisses < NETWORK_LOST_CHECKS or self.networkLost:
            return
        self.networkLost = True
        logger.error(
            "The network namespace has no interface left but loopback, so the VPN container was restarted "
            "or recreated. Exiting so Docker starts the mesh node again in the new namespace. "
            "If it does not come back, run docker compose up -d"
        )
        self.stopping.set()

    async def _meshPort(self, conn: asyncpg.Connection) -> Optional[int]:
        if self.listenPortOverride:
            return self.listenPortOverride
        from app.services.automation_settings import loadAutomation

        return (await loadAutomation(conn))["mesh_forwarded_port"]

    async def _loadServedMeshes(self, conn: asyncpg.Connection, selfKey: str) -> List[Tuple[int, str]]:
        """Meshes this instance is a confirmed member of, and so answers hellos for."""
        rows = await conn.fetch(
            """
            SELECT m.id, m.mesh_uid FROM meshes m
            JOIN mesh_members me ON me.mesh_id = m.id AND me.public_key = $1 AND me.revoked_at IS NULL
            WHERE m.is_enabled AND NOT EXISTS (SELECT 1 FROM mesh_join_requests j WHERE j.mesh_id = m.id)
            ORDER BY m.id
            """,
            selfKey,
        )
        return [(r["id"], r["mesh_uid"]) for r in rows]

    async def _countMembers(self, conn: asyncpg.Connection, selfKey: str) -> int:
        """Other current members across the meshes this node serves, one per mesh and key."""
        return await conn.fetchval(
            """
            SELECT COUNT(*) FROM mesh_members mm JOIN meshes m ON m.id = mm.mesh_id
            WHERE m.is_enabled AND mm.revoked_at IS NULL AND mm.public_key <> $1
              AND EXISTS (
                  SELECT 1 FROM mesh_members me WHERE me.mesh_id = m.id AND me.public_key = $1 AND me.revoked_at IS NULL
              )
            """,
            selfKey,
        )

    @property
    def privateBudget(self) -> int:
        """Links to private mesh members this node keeps at most, one per other member up to privateLinksMax."""
        return min(self.privateLinksMax, max(1, self.memberCount))

    def _privateRoom(self, peerId: Optional[PeerId] = None) -> bool:
        """Whether another private link fits the budget. A second link to a member already linked always does."""
        if peerId is not None and peerId in self.peers:
            return True
        return len(self.peers) < self.privateBudget

    async def lifecycleTick(self) -> None:
        """Start, stop or restart listening to match the settings, identity and port."""
        async with self.pool.acquire() as conn:
            settings = await conn.fetchrow("SELECT enabled, public_key FROM mesh_settings WHERE id = 1")
            port = await self._meshPort(conn)
        if not settings or not settings["enabled"]:
            await self.deactivate("The mesh is paused or this instance is in no mesh")
            await self._keepProbe(port)
            return
        if not settings["public_key"]:
            await self.deactivate("The mesh identity has not been created yet")
            await self._keepProbe(port)
            return
        if not port:
            await self.deactivate("No mesh port is set. Enter the mesh forwarded port in the mesh settings")
            await self._stopProbe()
            return

        identity = await loadIdentity(create=False)
        if identity is None:
            await self.deactivate("The mesh identity could not be loaded")
            await self._keepProbe(port)
            return
        if self.identity and self.identity.publicKey != identity.publicKey:
            await self.deactivate("The mesh identity changed")
        self.identity = identity

        if self.server is None or self.port != port:
            await self._stopListening()
            await self._stopProbe()
            try:
                self._renewTls()
                self.server = await asyncio.start_server(
                    self.handleInbound, host="0.0.0.0", port=port, reuse_address=True
                )
            except OSError as e:
                self.server = None
                self.active = False
                self.stateError = f"Could not listen on mesh port {port}. {e.strerror or e}"
                if e.errno == errno.EADDRINUSE:
                    self.stateError = await self._releasePort(port) or self.stateError
                logger.warning(self.stateError)
                return
            self.port = port
            logger.info(f"Listening for mesh connections on port {port}")
        elif (
            time.monotonic() - self.tlsMadeAt >= protocol.CERTIFICATE_ROTATE_SECONDS or self.publicHost != self.tlsHost
        ):
            # A new certificate after an address change, so the old and new address show nothing in common.
            self._renewTls()

        async with self.pool.acquire() as conn:
            self.servedMeshes = await self._loadServedMeshes(conn, identity.publicKey)
            self.memberCount = await self._countMembers(conn, identity.publicKey)
            retired = await keys.loadRetiredIdentity(conn)
            self.retired, self.retiredReason = retired if retired else (None, None)
            if not self.active:
                # Records already stored reach connected members through the range sync,
                # so pushing starts from now. Releases indexed while the node was idle go
                # out through the bootstrap pass.
                self.pollCursor = await conn.fetchval("SELECT (NOW() AT TIME ZONE 'UTC')")
                self.pushCursor = self.pollCursor
        if not self.active:
            self.active = True
            self.activeSince = time.monotonic()
            self.connectNow.set()
            self.spawn(self._guarded("address", self.addressTick))
        self.stateError = None

    async def _releasePort(self, port: int) -> Optional[str]:
        """
        Free a mesh port held by outgoing connections, see localports. Connections of this
        process are shut down so the next lifecycle pass can listen. Returns the state error to
        show, or None when no connection holds the port.
        """
        holders = await asyncio.to_thread(localports.releaseOwnConnections, port)
        if holders.own:
            logger.info(
                f"Closed {holders.own} outgoing connections of the mesh node that held mesh port {port}. "
                "They reconnect from other ports"
            )
            return f"Mesh port {port} was held by an outgoing connection of this instance, which was closed. Listening on the next try"
        if holders.other:
            return (
                f"Mesh port {port} is held by an outgoing connection of another program sharing the network, "
                "usually qBittorrent behind the VPN. Listening once that connection ends"
            )
        return None

    def _renewTls(self) -> None:
        """
        Make a new TLS key and certificate for inbound connections, see identity.tlsFiles.
        Connections already open keep theirs. The context keeps the loaded key, so the files are
        removed right away.
        """
        certPath, keyPath, der = tlsFiles()
        try:
            context = protocol.serverContext(certPath, keyPath)
        finally:
            shutil.rmtree(os.path.dirname(certPath), ignore_errors=True)
        self.serverContext, self.serverBinding = context, protocol.channelBinding(der)
        self.tlsMadeAt = time.monotonic()
        self.tlsHost = self.publicHost

    async def _keepProbe(self, port: Optional[int]) -> None:
        """Listen on the mesh port while the mesh is idle, closing every connection at once."""
        if self.probeServer is not None and self.probePort == port:
            return
        await self._stopProbe()
        if not port:
            return

        async def closeAtOnce(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            writer.close()

        try:
            self.probeServer = await asyncio.start_server(closeAtOnce, host="0.0.0.0", port=port, reuse_address=True)
            self.probePort = port
        except OSError as e:
            logger.debug(f"Could not hold mesh port {port} for the reachability test. {e.strerror or e}")

    async def _stopProbe(self) -> None:
        if self.probeServer is not None:
            self.probeServer.close()
        self.probeServer = None
        self.probePort = None

    async def _stopListening(self) -> None:
        if self.server is not None:
            self.server.close()
            self.server = None
            logger.info(f"Stopped listening on port {self.port}")
        self.port = None

    async def deactivate(self, reason: str) -> None:
        if self.active or self.server is not None or self.peers:
            logger.info(f"Mesh node idle. {reason}")
        self.active = False
        self.stateError = reason
        self.servedMeshes = []
        self.rendezvousAddress = None
        await self._stopListening()
        await self.globalNet.stop(reason)
        for peer in list(self.peers.values()):
            peer.close(reason)
        self.peers.clear()
        if self.pool is not None and not self.networkLost:
            try:
                async with self.pool.acquire() as conn:
                    await conn.execute("DELETE FROM mesh_link_state")
            except Exception as e:
                logger.debug(f"Could not clear the link state. {type(e).__name__} {e}")

    async def leaveTick(self) -> None:
        """Delete each mesh left with a forget request once the request reached a member, or after the wait."""
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT id, EXTRACT(EPOCH FROM ((NOW() AT TIME ZONE 'UTC') - leave_requested_at)) AS age FROM meshes "
                "WHERE leave_requested_at IS NOT NULL"
            )
            left: Set[int] = set()
            for row in rows:
                sent = self.forgetSent.get(row["id"])
                settled = sent is not None and time.monotonic() - sent >= LEAVE_SETTLE_SECONDS
                if not settled and row["age"] < LEAVE_GRACE_SECONDS:
                    continue
                await membership.leaveMesh(conn, row["id"])
                left.add(row["id"])
                self.forgetSent.pop(row["id"], None)
                for peer in self.meshPeers(row["id"]):
                    self.dropMember(row["id"], peer.peerKey, "this instance left the mesh")
                logger.info(
                    f"Left mesh {row['id']}"
                    + (" after the forget request reached a member" if settled else " after the wait for members")
                )
        if left:
            self.servedMeshes = [m for m in self.servedMeshes if m[0] not in left]

    async def heartbeatTick(self) -> None:
        error = self.stateError or (self.addressError if self.active else None)
        host = self.publicHost if self.active else None
        port = self.port if self.active else None
        async with self.pool.acquire() as conn:
            await conn.execute(
                "UPDATE mesh_settings SET node_seen_at = (NOW() AT TIME ZONE 'UTC'), node_host = $1, node_port = $2, node_error = $3 "
                "WHERE id = 1",
                host,
                port,
                error,
            )

    async def cleanupTick(self) -> None:
        """
        Keep the expiry partitions of the mesh record tables, which takes expired records off
        the storage counters and drops the weeks that passed, see partitions. Then remove
        expired reports and old dead checks.
        """
        from app.services.mesh import partitions

        async with self.pool.acquire() as conn:
            kept = await partitions.keepAll(conn)
        removed = sum(k.get("counted", 0) for k in kept)
        async with self.pool.acquire() as conn:
            expiredFacts = await facts.removeExpired(conn)
            await facts.removeOrphanRows(conn)
        if expiredFacts:
            logger.info(f"Removed {expiredFacts} expired release facts")
        async with self.pool.acquire() as conn:
            await work.removeExpired(conn)
        async with self.pool.acquire() as conn:
            await convergence.removeExpired(conn)
            await peers.removeExpired(conn)
            await insight.removeExpired(conn)
            await backup.removeExpired(conn)
        # Records expired since the last pass leave every mesh, so each record index is built again when next used.
        self.meshIndexes.clear()
        self.factsHeld.clear()
        trimmed = await self.trimActivity()
        if trimmed:
            logger.info(f"Trimmed {trimmed} old activity log line(s)")
        async with self.pool.acquire() as conn:
            await reports.removeExpired(conn)
            await conn.execute(
                "DELETE FROM mesh_dead_checks WHERE COALESCE(requested_at, stalled_since) "
                "< (NOW() AT TIME ZONE 'UTC') - make_interval(days => $1)",
                DEAD_CHECK_KEEP_DAYS,
            )
        logger.info(f"Counted out {removed} expired mesh records")

    async def trimActivity(self) -> int:
        """Keep the activity log within its age and size limits, in batches with a pause between."""
        removed = 0
        for events, days, maxRows in membership.ACTIVITY_CLASSES:
            while True:
                async with self.pool.acquire() as conn:
                    deleted = await membership.trimActivityBatch(conn, events, days, maxRows, CLEANUP_BATCH)
                removed += deleted
                if deleted < CLEANUP_BATCH:
                    break
                await asyncio.sleep(CLEANUP_PAUSE_SECONDS)
        return removed

    async def scrapeTick(self) -> None:
        """Scrape the trackers of the stalled torrents the seeding rules asked about, and report dead ones."""
        if not self.active:
            return
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT info_hash, trackers FROM mesh_dead_checks
                WHERE requested_at IS NOT NULL AND scraped_at IS NULL
                ORDER BY requested_at LIMIT $1
                """,
                SCRAPE_BATCH,
            )
        for row in rows:
            trackers = row["trackers"]
            if isinstance(trackers, str):
                trackers = json.loads(trackers)
            answers, errors = await scrape.scrapeAll(trackers if isinstance(trackers, list) else [], row["info_hash"])
            async with self.pool.acquire() as conn:
                reported = await publish.finishDeadCheck(conn, self.identity, row["info_hash"], answers, errors)
            logger.info(
                f"Scraped {len(answers)} of {len(answers) + len(errors)} trackers for {row['info_hash'][:8]}"
                + (". Reported it dead" if reported else "")
            )

    async def logRefusal(
        self,
        conn: asyncpg.Connection,
        meshId: Optional[int],
        event: str,
        detail: str,
        kind: Optional[str] = None,
        peerKey: Optional[str] = None,
    ) -> None:
        """Write a rejected or kept_private line to the activity log, within the log rate limit."""
        if self.refusalLog.allow():
            await membership.logActivity(conn, meshId, event, detail, kind, peerKey)
        else:
            logger.debug(f"Activity log line dropped by the rate limit. {detail}")

    # Membership queries

    async def _isMember(self, conn: asyncpg.Connection, meshId: int, key: str) -> bool:
        return bool(
            await conn.fetchval(
                "SELECT 1 FROM mesh_members WHERE mesh_id = $1 AND public_key = $2 AND revoked_at IS NULL",
                meshId,
                key,
            )
        )

    # Connections

    def register(self, peer: Peer) -> bool:
        """
        Keep one connection per mesh and member. When both sides dialed each other, both keep
        the connection opened by the smaller key, so they settle on the same one.
        """
        existing = self.peers.get(peer.peerId)
        if existing and not existing.closed.is_set():
            if existing.dialerKey != peer.dialerKey:
                preferred = min(self.identity.publicKey, peer.peerKey)
                if existing.dialerKey == preferred:
                    peer.close("a connection with this member already exists")
                    return False
            existing.close("replaced by a newer connection with the same member")
        self.peers[peer.peerId] = peer
        self.participantsChanged[peer.meshId] = time.monotonic()
        self.memberBackoff.succeeded(peer.peerId)
        logger.info(
            f"Connected to {_short(peer.peerKey)} in mesh {peer.meshId} "
            f"({'outbound' if peer.outbound else 'inbound'})"
        )
        self.spawn(self._markConnected(peer.peerId))
        return True

    async def _markConnected(self, peerId: PeerId) -> None:
        """Mark a member seen, and clear any other major it was refused for, since it runs this one now."""
        await self._markSeen([peerId])
        async with self.pool.acquire() as conn:
            await versions.clearPeerMajor(conn, peerId[0], peerId[1])

    def unregister(self, peer: Peer) -> None:
        if self.peers.get(peer.peerId) is peer:
            del self.peers[peer.peerId]
            if peer.refreshes:
                self.participantsChanged[peer.meshId] = time.monotonic()

    def dropMember(self, meshId: int, key: str, reason: str) -> None:
        peer = self.peers.get((meshId, key))
        if peer:
            peer.close(reason)
            self.unregister(peer)

    def meshPeers(self, meshId: int) -> List[Peer]:
        return [p for (m, _), p in self.peers.items() if m == meshId and not p.closed.is_set()]

    async def handleInbound(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peername = writer.get_extra_info("peername")
        ip = normalizeAddress(str(peername[0])) if peername else ""
        if (
            not self.active
            or self.preAuth >= PRE_AUTH_MAX_CONNECTIONS
            or self.preAuthByIp.get(throttleKey(ip) or "", 0) >= PRE_AUTH_PER_IP
        ):
            _abort(writer)
            return
        # The pre-auth budget counts connections from the first byte, so TLS handshakes count too.
        slot = InboundSlot(self, ip)
        peer = None
        # The context and its binding stay together for this connection when the certificate is renewed.
        context, binding = self.serverContext, self.serverBinding
        try:
            deadline = time.monotonic() + self.preAuthSeconds
            async with asyncio.timeout(protocol.HANDSHAKE_TIMEOUT):
                await asyncio.wait_for(writer.start_tls(context), self.preAuthSeconds)
                peer = await self._acceptHandshake(reader, writer, deadline, slot, binding)
            if peer:
                await peer.run()
        except (Refused, ProtocolError, TimeoutError, EOFError, OSError) as e:
            logger.debug(f"Inbound mesh connection ended during the handshake. {type(e).__name__} {e}")
        except Exception:
            logger.exception("Inbound mesh connection failed")
        finally:
            slot.release()
            if peer is None:
                _abort(writer)

    async def _refuse(self, writer: asyncio.StreamWriter, reason: str) -> None:
        try:
            await asyncio.wait_for(_sendRaw(writer, {"t": "error", "reason": reason}), 2)
        except Exception:
            pass
        raise Refused(reason)

    async def _holdSilently(self, deadline: float) -> None:
        """
        Answer nothing until the pre-auth time is up, and then close. A silent client, one that
        sent anything but a well formed hello, and one naming a mesh this node does not serve
        all see the same thing.
        """
        await asyncio.sleep(max(0.0, deadline - time.monotonic()))

    def _helloMesh(self, hello: Dict[str, Any]) -> Optional[Tuple[int, str]]:
        for meshId, meshUid in self.servedMeshes:
            if hmac.compare_digest(protocol.helloTag(meshUid, hello["nonce"]), hello["tag"]):
                return meshId, meshUid
        return None

    async def _acceptHandshake(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        deadline: float,
        slot: InboundSlot,
        binding: str,
    ) -> Optional[Peer]:
        identity = self.identity
        try:
            hello = await asyncio.wait_for(
                protocol.readFrame(reader, protocol.MAX_HANDSHAKE_FRAME_BYTES), max(0.0, deadline - time.monotonic())
            )
        except ProtocolError, TimeoutError:
            hello = None
        if hello and hello["t"] == "hello" and self.globalNet.servesHello(hello):
            if not slot.admitGlobal():
                return None
            return await self.globalNet.acceptHandshake(reader, writer, hello, binding)
        served = self._helloMesh(hello) if hello and hello["t"] == "hello" else None
        if served is None:
            await self._holdSilently(deadline)
            return None
        slot.admitPrivate()
        meshId, meshUid = served
        if hello["v"] != protocol.PROTOCOL_VERSION:
            # The hello names no key, so the member is the one whose published address the connection came from.
            async with self.pool.acquire() as conn:
                await versions.recordPeerMajorAt(conn, meshId, slot.ip, identity.publicKey, hello["v"])
            await self._refuse(writer, protocol.refusalReason(hello["v"]))

        nonce = secrets.token_hex(32)
        proof = identity.sign(protocol.serverProof(meshUid, hello["nonce"], nonce, binding)).hex()
        await _sendRaw(writer, {"t": "challenge", "nonce": nonce, "key": identity.publicKey, "sig": proof})
        message = await protocol.readFrame(reader, protocol.MAX_HANDSHAKE_FRAME_BYTES)
        if message["t"] != "auth":
            raise ProtocolError("expected auth")
        if message["mesh"] != meshUid:
            raise ProtocolError("auth names a different mesh than the hello")
        key = message["key"]
        if key == identity.publicKey:
            await self._refuse(writer, "a node cannot connect to itself")
        signed = protocol.authMessage(meshUid, hello["nonce"], nonce, identity.publicKey, binding)
        if not protocol.verifySignature(key, message["sig"], signed):
            await self._refuse(writer, "the auth signature does not verify")

        async with self.pool.acquire() as conn:
            if not await self._isMember(conn, meshId, identity.publicKey):
                await self._refuse(writer, "this instance is not serving that mesh")
            member = await conn.fetchrow(
                "SELECT revoked_at FROM mesh_members WHERE mesh_id = $1 AND public_key = $2", meshId, key
            )
            if member and member["revoked_at"] is not None:
                await self.logRefusal(
                    conn, meshId, "rejected", "Refused a connection from a removed member", None, key
                )
                await self._refuse(writer, "this key was removed from the mesh")
            if not member:
                token = message["token"]
                if not token:
                    await self.logRefusal(
                        conn, meshId, "rejected", "Refused a connection from a key that is not a member", None, key
                    )
                    await self._refuse(writer, "this key is not a member of the mesh")
                try:
                    added = await membership.redeemInvite(
                        conn, identity, meshId, token, key, message["name"] or "Kinora"
                    )
                except (membership.MeshError, RecordError) as e:
                    await self.logRefusal(conn, meshId, "rejected", f"Refused a join. The {e}", None, key)
                    await self._refuse(writer, str(e))
                self.spawn(self._guarded("join notice", lambda: self._noticeJoin(meshId, token, added)))

        # A joining instance is always let in, since the invite names only this admin.
        if member and not self._privateRoom((meshId, key)):
            await self._refuse(writer, "this member has no room for more mesh connections")
        peer = Peer(self, reader, writer, meshId, meshUid, key, dialerKey=key)
        if not self.register(peer):
            await self._refuse(writer, "a connection with this member already exists")
        await _sendRaw(writer, {"t": "ok"})
        return peer

    async def _noticeJoin(self, meshId: int, token: str, added: records.Record) -> None:
        """Notify that an instance joined through this node, and that its invite is used up when it is."""
        async with self.pool.acquire() as conn:
            event = {"event": "joined", "key": added.body["key"], "name": added.body["name"], "created": added.created}
            await notify.memberEvents(conn, meshId, self.identity.publicKey, [event])
            invite = await conn.fetchrow(
                "SELECT id, uses, max_uses FROM mesh_invites WHERE mesh_id = $1 AND token_hash = $2",
                meshId,
                membership.tokenHash(token),
            )
            if invite and invite["uses"] >= invite["max_uses"]:
                await notify.inviteUsedUp(conn, meshId, invite["id"])

    async def dial(
        self,
        meshId: int,
        meshUid: str,
        host: str,
        port: int,
        expectedKey: Optional[str],
        token: Optional[str] = None,
        allowedKeys: Optional[Set[str]] = None,
        identity: Optional[Identity] = None,
    ) -> Peer:
        """
        Connect to a member and authenticate both sides. Raises on any failure. The server must
        prove expectedKey, or when that is None, one of allowedKeys, the member keys an address
        found through rendezvous may belong to, by signing the channel binding. identity signs
        in place of this instance's current key, for the retired key. A refusal of the hello
        that names another major is kept for the member, see versions.
        """
        identity = identity or self.identity
        if not addresses.isPublicHost(host):
            raise Refused(f"{host} is not a public IP address, so it is not dialled")
        async with asyncio.timeout(protocol.HANDSHAKE_TIMEOUT):
            reader, writer = await asyncio.open_connection(host, port, ssl=self.clientContext, server_hostname="")
            try:
                binding = protocol.peerBinding(writer)
                clientNonce = secrets.token_hex(32)
                await _sendRaw(
                    writer,
                    {
                        "t": "hello",
                        "v": protocol.PROTOCOL_VERSION,
                        "nonce": clientNonce,
                        "tag": protocol.helloTag(meshUid, clientNonce),
                    },
                )
                challenge = await protocol.readFrame(reader, protocol.MAX_HANDSHAKE_FRAME_BYTES)
                if challenge["t"] == "error":
                    major = protocol.refusedMajor(challenge["reason"])
                    if major is not None and expectedKey is not None:
                        async with self.pool.acquire() as conn:
                            await versions.recordPeerMajor(conn, meshId, expectedKey, major)
                    raise Refused(challenge["reason"])
                if challenge["t"] != "challenge":
                    raise ProtocolError("expected a challenge")
                serverKey = challenge["key"]
                if expectedKey is not None:
                    if serverKey != expectedKey:
                        raise Refused(f"the node at {host}:{port} is not the expected member")
                elif serverKey == identity.publicKey or serverKey not in (allowedKeys or ()):
                    raise Refused(f"the node at {host}:{port} is not a member of the mesh")
                elif (meshId, serverKey) in self.peers:
                    raise Refused(f"already connected to the member at {host}:{port}")
                proof = protocol.serverProof(meshUid, clientNonce, challenge["nonce"], binding)
                if not protocol.verifySignature(serverKey, challenge["sig"], proof):
                    raise Refused(f"the node at {host}:{port} did not prove its key over this connection")
                signature = identity.sign(
                    protocol.authMessage(meshUid, clientNonce, challenge["nonce"], serverKey, binding)
                )
                await _sendRaw(
                    writer,
                    {
                        "t": "auth",
                        "v": protocol.PROTOCOL_VERSION,
                        "mesh": meshUid,
                        "key": identity.publicKey,
                        "name": identity.displayName if records._isName(identity.displayName) else None,
                        "sig": signature.hex(),
                        "token": token,
                    },
                )
                reply = await protocol.readFrame(reader, protocol.MAX_HANDSHAKE_FRAME_BYTES)
                if reply["t"] == "error":
                    raise Refused(reply["reason"])
                if reply["t"] != "ok":
                    raise ProtocolError("expected ok")
            except BaseException:
                _abort(writer)
                raise
        return Peer(self, reader, writer, meshId, meshUid, serverKey, dialerKey=identity.publicKey)

    async def _retiredIn(self, meshId: int) -> bool:
        """Whether the retired key was replaced or ended in this mesh, so it may pass that change on."""
        if self.retired is None:
            return False
        async with self.pool.acquire() as conn:
            return bool(
                await conn.fetchval(
                    "SELECT 1 FROM mesh_members WHERE mesh_id = $1 AND public_key = $2 AND revoked_at IS NOT NULL",
                    meshId,
                    self.retired.publicKey,
                )
            )

    async def _dialMember(self, meshId: int, meshUid: str, key: str, host: str, port: int) -> None:
        peerId = (meshId, key)
        self.dialing.add(peerId)
        try:
            try:
                peer = await self.dial(meshId, meshUid, host, port, key)
            except Refused as e:
                # A member that missed this instance's rotation still knows only the old key.
                # The old key connects once to pass the rotation on, and the member then
                # closes that connection and accepts the new key.
                if "not a member" not in str(e) or not await self._retiredIn(meshId):
                    raise
                peer = await self.dial(meshId, meshUid, host, port, key, identity=self.retired)
                peer.viaRetired = True
                logger.info(f"Connected to {_short(key)} with the retired key to pass the key change on")
        except Exception as e:
            delay = self.memberBackoff.failed(peerId)
            logger.info(
                f"Could not connect to {_short(key)} at {host}:{port}. {str(e) or type(e).__name__}. Retry in {delay:.0f}s"
            )
            if isinstance(e, Refused) and "certificate" in str(e):
                async with self.pool.acquire() as conn:
                    await self.logRefusal(conn, meshId, "rejected", str(e).capitalize(), None, key)
            return
        finally:
            self.dialing.discard(peerId)
        if self.register(peer):
            await peer.run()
            if peer.viaRetired:
                # The member closes the retired connection once it applied the change, so
                # the current key can connect right away.
                self.memberBackoff.succeeded(peerId)
                self.connectNow.set()

    async def _announceRevocation(self, meshId: int, meshUid: str, key: str, host: str, port: int) -> None:
        """Connect with the ended key so a member that missed this instance's key.revoke receives it."""
        peerId = (meshId, key)
        self.dialing.add(peerId)
        try:
            peer = await self.dial(meshId, meshUid, host, port, key, identity=self.retired)
        except Refused as e:
            if "removed" in str(e) or "not a member" in str(e):
                # The member already applied the revocation.
                self.announced.add(peerId)
            else:
                self.memberBackoff.failed(peerId)
            return
        except Exception:
            self.memberBackoff.failed(peerId)
            return
        finally:
            self.dialing.discard(peerId)
        peer.viaRetired = True
        if self.register(peer):
            await peer.run()
        self.announced.add(peerId)
        logger.info(f"Passed this instance's key revocation to {_short(key)} in mesh {meshId}")

    async def connectTick(self) -> None:
        if not self.active:
            return
        retiredKey = self.retired.publicKey if self.retired else None
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT m.id, m.mesh_uid, mm.public_key, mm.host, mm.port
                FROM meshes m JOIN mesh_members mm ON mm.mesh_id = m.id
                WHERE m.is_enabled AND mm.revoked_at IS NULL AND mm.host IS NOT NULL AND mm.port IS NOT NULL
                  AND mm.public_key <> $1
                  AND NOT EXISTS (SELECT 1 FROM mesh_join_requests j WHERE j.mesh_id = m.id)
                  AND EXISTS (
                      SELECT 1 FROM mesh_members me
                      WHERE me.mesh_id = m.id AND me.public_key = $1 AND me.revoked_at IS NULL
                  )
                """,
                self.identity.publicKey,
            )
            # Meshes this instance ended its key in and has no current membership, while the
            # ended key is kept. Members there may still need the revocation.
            ended = (
                await conn.fetch(
                    """
                    SELECT m.id, m.mesh_uid, mm.public_key, mm.host, mm.port
                    FROM meshes m JOIN mesh_members mm ON mm.mesh_id = m.id
                    WHERE m.is_enabled AND mm.revoked_at IS NULL AND mm.host IS NOT NULL AND mm.port IS NOT NULL
                      AND mm.public_key <> $1 AND mm.public_key <> $2
                      AND EXISTS (
                          SELECT 1 FROM mesh_members old
                          WHERE old.mesh_id = m.id AND old.public_key = $2 AND old.revoked_at IS NOT NULL
                            AND old.rotated_to IS NULL
                      )
                      AND NOT EXISTS (
                          SELECT 1 FROM mesh_members me
                          WHERE me.mesh_id = m.id AND me.public_key = $1 AND me.revoked_at IS NULL
                      )
                    """,
                    self.identity.publicKey,
                    retiredKey,
                )
                if retiredKey and self.retiredReason == "revoked"
                else []
            )
        candidates = [
            row
            for row in rows
            if (row["id"], row["public_key"]) not in self.peers
            and (row["id"], row["public_key"]) not in self.dialing
            and self.memberBackoff.due((row["id"], row["public_key"]))
            and addresses.isPublicHost(row["host"])
        ]
        # Past the private link budget a member links to part of each mesh, the meshes with the
        # fewest links first, and in random order inside a mesh so members spread their links.
        room = self.privateBudget - len(self.peers) - len(self.dialing)
        if len(candidates) > room:
            linked: Dict[int, int] = {}
            for meshId, _key in self.peers:
                linked[meshId] = linked.get(meshId, 0) + 1
            secrets.SystemRandom().shuffle(candidates)
            candidates.sort(key=lambda row: linked.get(row["id"], 0))
            candidates = candidates[: max(0, room)]
        for row in candidates:
            self.spawn(self._dialMember(row["id"], row["mesh_uid"], row["public_key"], row["host"], row["port"]))
        for row in ended:
            peerId = (row["id"], row["public_key"])
            if peerId in self.announced or peerId in self.peers or peerId in self.dialing:
                continue
            if not self.memberBackoff.due(peerId):
                continue
            self.spawn(
                self._announceRevocation(row["id"], row["mesh_uid"], row["public_key"], row["host"], row["port"])
            )

    async def _markSeen(self, peerIds: List[PeerId]) -> None:
        if not peerIds:
            return
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE mesh_members mm SET last_seen_at = (NOW() AT TIME ZONE 'UTC')
                FROM unnest($1::int[], $2::text[]) AS c(mesh_id, public_key)
                WHERE mm.mesh_id = c.mesh_id AND mm.public_key = c.public_key
                """,
                [m for m, _ in peerIds],
                [k for _, k in peerIds],
            )

    async def lastSeenTick(self) -> None:
        """Mark connected members as seen, close connections that membership no longer allows, and keep the link state."""
        if not self.peers:
            if self.active:
                await self._writeLinks()
            return
        async with self.pool.acquire() as conn:
            allowed = await conn.fetch(
                """
                SELECT mm.mesh_id, mm.public_key FROM mesh_members mm
                JOIN meshes m ON m.id = mm.mesh_id
                WHERE m.is_enabled AND mm.revoked_at IS NULL
                  AND EXISTS (
                      SELECT 1 FROM mesh_members me
                      WHERE me.mesh_id = m.id AND me.public_key = $1 AND me.revoked_at IS NULL
                  )
                """,
                self.identity.publicKey,
            )
        allowedIds = {(r["mesh_id"], r["public_key"]) for r in allowed}
        joiningMeshes = self.joining
        for peerId, peer in list(self.peers.items()):
            if peer.viaRetired:
                # It only passes a key change on, and the member closes it once applied.
                if time.monotonic() - peer.opened >= RETIRED_PEER_SECONDS:
                    self.dropMember(*peerId, "the retired key had time to pass the key change on")
                continue
            # A join connection stays open until this instance's own member.add arrives.
            if peerId not in allowedIds and peerId[0] not in joiningMeshes:
                self.dropMember(*peerId, "the mesh or the member is no longer active")
        await self._markSeen([p for p in self.peers if p in allowedIds])
        await self._writeLinks()

    async def _writeLinks(self) -> None:
        """Keep the members connected now, with each link's last ping time, in place of the previous list."""
        links = [
            (
                p.meshId,
                p.peerKey,
                p.lastRoundTrip * 1000 if p.lastRoundTrip is not None else None,
                p.outbound,
                p.connectedAt,
            )
            for p in self.peers.values()
            if not p.closed.is_set() and not p.viaRetired
        ]
        # A mesh being left or deleted at the same moment can make this write lose a lock
        # race with the delete. The list is written again on the next pass, so it is skipped.
        try:
            async with self.pool.acquire() as conn:
                async with conn.transaction():
                    await conn.execute("DELETE FROM mesh_link_state")
                    if links:
                        await conn.execute(
                            """
                            INSERT INTO mesh_link_state (mesh_id, public_key, rtt_ms, outbound, connected_at, updated_at)
                            SELECT m, k, r, o, c, (NOW() AT TIME ZONE 'UTC')
                            FROM unnest($1::int[], $2::text[], $3::float8[], $4::bool[], $5::timestamp[]) AS e(m, k, r, o, c)
                            WHERE EXISTS (SELECT 1 FROM meshes WHERE id = m AND leave_requested_at IS NULL)
                            ON CONFLICT DO NOTHING
                            """,
                            [link[0] for link in links],
                            [link[1] for link in links],
                            [link[2] for link in links],
                            [link[3] for link in links],
                            [link[4] for link in links],
                        )
        except (asyncpg.DeadlockDetectedError, asyncpg.ForeignKeyViolationError) as e:
            logger.debug(f"Skipped writing the link state this pass. {type(e).__name__}")

    # Rendezvous

    async def _rendezvousLoop(self) -> None:
        lastRound = -math.inf
        while True:
            wait = min(self.rendezvousInterval, rendezvous.secondsUntilNextDay() + 5)
            try:
                await asyncio.wait_for(self.rendezvousNow.wait(), wait)
            except TimeoutError:
                pass
            gap = time.monotonic() - lastRound
            if gap < self.rendezvousMinGap:
                await asyncio.sleep(self.rendezvousMinGap - gap)
            self.rendezvousNow.clear()
            if not self.active or not self.trackers:
                continue
            lastRound = time.monotonic()
            await self._guarded("rendezvous", self.rendezvousTick)

    async def _announceAll(self, trackerUrl: str, meshes: List[Tuple[int, str]], day: int, port: int):
        """Announce every mesh to one tracker, spaced apart. Returns the addresses per mesh id."""
        found: Dict[int, List[rendezvous.Address]] = {}
        for index, (meshId, meshUid) in enumerate(meshes):
            if index:
                await asyncio.sleep(self.trackerSpacing)
            try:
                found[meshId] = await rendezvous.announce(
                    trackerUrl, rendezvous.infoHash(meshUid, day), port, self.allowPrivateRendezvous
                )
            except rendezvous.RendezvousError as e:
                logger.info(f"Rendezvous announce to {trackerUrl} for mesh {meshId} failed. {e}")
        return found

    async def rendezvousTick(self) -> None:
        """Announce this node under each mesh's rendezvous hash, and dial the addresses the trackers return."""
        host, port, meshes = self.publicHost, self.port, list(self.servedMeshes)
        if not host or not port or not meshes:
            return
        day = rendezvous.currentDay()
        results = await asyncio.gather(*(self._announceAll(url, meshes, day, port) for url in self.trackers))
        answered = sum(1 for result in results if result)
        for meshId, meshUid in meshes:
            addresses: List[rendezvous.Address] = []
            for result in results:
                for address in result.get(meshId, []):
                    if address not in addresses:
                        addresses.append(address)
            logger.info(
                f"Rendezvous for mesh {meshId}. {answered} of {len(self.trackers)} trackers answered "
                f"with {len(addresses)} address(es)"
            )
            if self.active and addresses:
                await self._dialFound(meshId, meshUid, addresses)

    async def _dialFound(self, meshId: int, meshUid: str, addresses: Iterable[rendezvous.Address]) -> None:
        """Dial addresses from trackers when some member of the mesh is not connected."""
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT public_key FROM mesh_members WHERE mesh_id = $1 AND revoked_at IS NULL AND public_key <> $2",
                meshId,
                self.identity.publicKey,
            )
        missing = {r["public_key"] for r in rows if (meshId, r["public_key"]) not in self.peers}
        if not missing or not self._privateRoom():
            return
        skip = {(self.publicHost, self.port)}
        skip.update(p.remoteAddress for p in self.meshPeers(meshId) if p.outbound and p.remoteAddress)
        dialed = 0
        for host, port in addresses:
            backoffKey = ("rendezvous", meshId, host, port)
            if (host, port) in skip or not self.memberBackoff.due(backoffKey):
                continue
            self.spawn(self._dialRendezvousAddress(meshId, meshUid, host, port, missing, backoffKey))
            dialed += 1
            if dialed >= RENDEZVOUS_MAX_DIALS:
                break

    async def _dialRendezvousAddress(
        self, meshId: int, meshUid: str, host: str, port: int, allowedKeys: Set[str], backoffKey: Any
    ) -> None:
        try:
            peer = await self.dial(meshId, meshUid, host, port, None, allowedKeys=allowedKeys)
        except Exception as e:
            delay = self.memberBackoff.failed(backoffKey)
            logger.info(
                f"Rendezvous address {host}:{port} in mesh {meshId} did not connect. "
                f"{str(e) or type(e).__name__}. Retry in {delay:.0f}s"
            )
            return
        self.memberBackoff.succeeded(backoffKey)
        logger.info(f"Found {_short(peer.peerKey)} in mesh {meshId} through rendezvous at {host}:{port}")
        if self.register(peer):
            await peer.run()

    # Joining

    async def joinTick(self) -> None:
        if not self.active:
            return
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT j.mesh_id, j.token, j.peers, m.mesh_uid, m.name
                FROM mesh_join_requests j JOIN meshes m ON m.id = j.mesh_id
                """)
            self.joining = {r["mesh_id"] for r in rows}
            for row in rows:
                meshId = row["mesh_id"]
                if await self._isMember(conn, meshId, self.identity.publicKey):
                    async with conn.transaction():
                        await conn.execute("DELETE FROM mesh_join_requests WHERE mesh_id = $1", meshId)
                        await membership.logActivity(conn, meshId, "system", f"Joined the mesh {row['name']}")
                    self.joining.discard(meshId)
                    self.joinBackoff.succeeded(meshId)
                    self.servedMeshes = await self._loadServedMeshes(conn, self.identity.publicKey)
                    self.connectNow.set()
                    self.rendezvousNow.set()
                    self.spawn(self._guarded("address", self.addressTick))
                    logger.info(f"Joined mesh {meshId}")
                    continue
                if self.meshPeers(meshId) or meshId in self.joinDialing or not self.joinBackoff.due(meshId):
                    continue
                self.spawn(self._joinAttempt(meshId, row["mesh_uid"], row["token"], row["peers"]))

    async def _joinAttempt(self, meshId: int, meshUid: str, token: str, peers: Any) -> None:
        self.joinDialing.add(meshId)
        errors = []
        refused = False
        peer = None
        try:
            for entry in peers if isinstance(peers, list) else []:
                try:
                    host, port, key = str(entry["host"]), int(entry["port"]), str(entry["key"])
                    # An empty secret comes from a restored key backup, which reconnects as a member.
                    peer = await self.dial(meshId, meshUid, host, port, key, token or None)
                    break
                except Exception as e:
                    refused = refused or isinstance(e, Refused)
                    errors.append(f"{entry.get('host')}:{entry.get('port')} {str(e) or type(e).__name__}")
            async with self.pool.acquire() as conn:
                await conn.execute(
                    "UPDATE mesh_join_requests SET last_attempt_at = (NOW() AT TIME ZONE 'UTC'), last_error = $2 WHERE mesh_id = $1",
                    meshId,
                    None if peer else ". ".join(errors)[:1000] or "The invite lists no members to contact",
                )
                if peer is None:
                    failures = self.joinFailures.get(meshId, 0) + 1
                    self.joinFailures[meshId] = failures
                    # A member's refusal is final, while an unreachable one may come online soon.
                    if refused or failures >= JOIN_FAILURES_BEFORE_NOTICE:
                        await notify.joinFailed(conn, meshId, ". ".join(errors) or "No member could be reached")
                else:
                    self.joinFailures.pop(meshId, None)
        finally:
            self.joinDialing.discard(meshId)
        if peer is None:
            delay = self.joinBackoff.failed(meshId)
            logger.info(f"Join attempt for mesh {meshId} failed. Retry in {delay:.0f}s. {'. '.join(errors)}")
            return
        if self.register(peer):
            await peer.run()

    # Addresses

    async def _readPublicHost(self) -> Optional[str]:
        if self.publicHostOverride:
            return self.publicHostOverride
        from app.services.gluetun import get_gluetun_client

        gluetun = await get_gluetun_client()
        if gluetun is None:
            self.addressError = "Gluetun is not set up, so the mesh has no public address"
            return None
        data = await gluetun.get_public_ip()
        host = (data or {}).get("public_ip") if isinstance(data, dict) else None
        if not host:
            self.addressError = "Could not read the VPN public IP from gluetun"
            return None
        host = str(host).lower()
        if not records._isHost(host):
            self.addressError = "Gluetun reported a public IP that is not a globally routable IP address"
            return None
        return host

    async def addressTick(self) -> None:
        """Publish this instance's address in every mesh where it is missing, changed or about to expire."""
        if not self.active:
            return
        host = await self._readPublicHost()
        if host is None:
            return
        self.addressError = None
        self.publicHost = host
        port = self.port
        if (host, port) != self.rendezvousAddress:
            # A new address is announced at once, so members whose stored address for this
            # instance is now wrong can find it through the trackers.
            self.rendezvousAddress = (host, port)
            self.rendezvousNow.set()
        renewBefore = utcNowNaive() + datetime.timedelta(days=ADDRESS_RENEW_DAYS)
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT m.id, me.host, me.port,
                       (SELECT MAX(r.expires_at) FROM mesh_records r
                        WHERE r.mesh_id = m.id AND r.author_key = $1 AND r.kind = 'address') AS expires_at
                FROM meshes m JOIN mesh_members me ON me.mesh_id = m.id AND me.public_key = $1
                WHERE m.is_enabled AND me.revoked_at IS NULL AND m.leave_requested_at IS NULL
                  AND NOT EXISTS (SELECT 1 FROM mesh_join_requests j WHERE j.mesh_id = m.id)
                """,
                self.identity.publicKey,
            )
            for row in rows:
                current = (row["host"], row["port"]) == (host, port)
                if current and row["expires_at"] and row["expires_at"] > renewBefore:
                    continue
                try:
                    async with conn.transaction():
                        await membership.writeRecord(
                            conn, self.identity, row["id"], "address", {"host": host, "port": port}
                        )
                    logger.info(f"Published address {host}:{port} in mesh {row['id']}")
                except RecordError as e:
                    logger.warning(f"Could not publish the address in mesh {row['id']}. {e}")

    # Sync

    async def _authorIds(self, conn: asyncpg.Connection, meshId: int) -> Dict[str, List[str]]:
        """
        Unexpired record ids per author that may be relayed, see RELAYABLE_SQL, leaving out
        what this instance wrote that this mesh may not receive, so peers do not ask for
        records outgoingItems would keep back.
        """
        selfKey = self.identity.publicKey if self.identity else None
        # Bundles are not parsed by this query, see _keptBundles.
        rows = await conn.fetch(
            f"""
            SELECT r.author_key, r.record_id, r.kind,
                   CASE WHEN r.author_key = $2 AND r.kind <> ALL($3::text[])
                        THEN r.payload::jsonb -> 'body' ->> 'info_hash' END AS own_hash,
                   CASE WHEN r.author_key = $2 AND r.kind = 'indexer.status'
                        THEN r.payload::jsonb -> 'body' ->> 'site' END AS own_site,
                   CASE WHEN r.author_key = $2 AND r.kind = ANY($4::text[]) THEN r.payload END AS own_payload
            FROM mesh_records r
            WHERE r.mesh_id = $1 AND r.expires_at > (NOW() AT TIME ZONE 'UTC') AND {RELAYABLE_SQL}
            """,
            meshId,
            selfKey,
            sorted(records.BUNDLE_KINDS),
            sorted(records.WORK_KINDS | records.SERVE_KINDS | records.BACKUP_KINDS),
        )
        context = await self._shareContext(conn) if any(r["author_key"] == selfKey for r in rows) else None
        ownHashes = [r["own_hash"] for r in rows if r["own_hash"]]
        shareable = await privacy.shareableHashes(conn, ownHashes, context[2], meshId) if ownHashes else set()
        ownBundles = [r["record_id"] for r in rows if r["author_key"] == selfKey and r["kind"] in records.BUNDLE_KINDS]
        kept = await self._keptBundles(conn, meshId, ownBundles, context[2]) if ownBundles else set()
        result: Dict[str, List[str]] = {}
        for row in rows:
            if row["author_key"] == selfKey:
                if row["own_hash"] and row["own_hash"] not in shareable:
                    continue
                if row["record_id"] in kept:
                    continue
                if not self._ownKindAllowed(context, meshId, row["kind"], row["own_site"]):
                    continue
                if row["own_payload"]:
                    body = json.loads(row["own_payload"]).get("body") or {}
                    if not work.ownRecordAllowed(context[2], meshId, row["kind"], body):
                        continue
                    if not serve.ownRecordAllowed(context[0], context[1], meshId, row["kind"], body):
                        continue
                    if not backup.ownRecordAllowed(context[0], context[1], meshId, row["kind"], body):
                        continue
            result.setdefault(row["author_key"], []).append(row["record_id"])
        return result

    def _cacheBundle(self, recordId: str, kind: str, hashes: List[str]) -> None:
        self.bundleHashCache[recordId] = (kind, hashes)
        while len(self.bundleHashCache) > BUNDLE_HASH_CACHE:
            self.bundleHashCache.pop(next(iter(self.bundleHashCache)))

    async def _keptBundles(
        self, conn: asyncpg.Connection, meshId: int, recordIds: List[str], policy: Dict[str, Any]
    ) -> Set[str]:
        """
        The bundles this instance wrote that the sharing rules keep back from a mesh now. The
        hashes of each bundle are read once and kept in memory, since a record never changes.
        """
        missing = [i for i in recordIds if i not in self.bundleHashCache]
        for group in protocol.chunks(missing, WANT_READ_GROUP):
            for row in await conn.fetch(
                "SELECT record_id, kind, payload FROM mesh_records WHERE mesh_id = $1 AND record_id = ANY($2::text[])",
                meshId,
                group,
            ):
                self._cacheBundle(row["record_id"], row["kind"], facts.bundleHashes(row["payload"]))
        bundles = [(i, *self.bundleHashCache[i]) for i in recordIds if i in self.bundleHashCache]
        return await facts.keptBackBundles(conn, meshId, bundles, policy, self.identity.publicKey)

    async def _shareContext(self, conn: asyncpg.Connection) -> Tuple[Dict[str, Any], Dict[int, Dict[str, bool]], Any]:
        """The share switches, the per-mesh kind choices and the sharing policy, read once per send."""
        return (
            await reports.featureSettings(conn),
            await reports.kindOverrides(conn),
            await privacy.sharingPolicy(conn),
        )

    @staticmethod
    def _ownKindAllowed(context: Any, meshId: int, kind: str, site: Optional[str]) -> bool:
        """Whether a record kind this instance wrote may go to a mesh, by its switches and, for a site, its sharing."""
        if kind in records.PEER_KINDS:
            settings, overrides, _policy = context
            if kind == "peer.address":
                return peers.addressSharedIn(settings, overrides, meshId)
            return reports.modeIn(settings, overrides, "have", meshId)
        if kind in records.SERVE_KINDS or kind in records.BACKUP_KINDS:
            # Whether one says serving or holding is checked with its body, see serve and backup.
            return True
        if kind not in reports.SWITCHES:
            return True
        settings, overrides, policy = context
        if not reports.shareSwitchIn(settings, overrides, kind, meshId):
            return False
        return kind != "indexer.status" or privacy.indexerStatusShares(policy, site, meshId)

    async def _meshIndex(self, meshId: int) -> privateSync.MeshIndex:
        """The mesh's record index, built from _authorIds when missing or older than PRIVATE_INDEX_SECONDS."""
        index = self.meshIndexes.get(meshId)
        if index is not None and time.monotonic() - index.builtAt < PRIVATE_INDEX_SECONDS:
            return index
        # One build runs per mesh, and the members that asked meanwhile take its result.
        async with self.indexLocks.setdefault(meshId, asyncio.Lock()):
            index = self.meshIndexes.get(meshId)
            if index is not None and time.monotonic() - index.builtAt < PRIVATE_INDEX_SECONDS:
                return index
            self.indexArrivals[meshId] = []
            try:
                async with self.syncSlots:
                    async with self.pool.acquire() as conn:
                        byAuthor = await self._authorIds(conn, meshId)
                index = await asyncio.to_thread(privateSync.MeshIndex, byAuthor)
            finally:
                arrived = self.indexArrivals.pop(meshId, None)
            self.syncStats["index_builds"] += 1
            self.syncStats["index_rows"] += len(index)
            if arrived is not None:
                for author, recordId in arrived:
                    index.note(author, recordId)
                self.meshIndexes[meshId] = index
            return index

    def _dropIndex(self, meshId: int) -> None:
        """Forget a mesh's record index, and the one being built now, so the next round builds it again."""
        self.meshIndexes.pop(meshId, None)
        if meshId in self.indexArrivals:
            self.indexArrivals[meshId] = None

    def _noteStored(self, meshId: int, author: str, recordId: str) -> None:
        """Keep a mesh's record index current after a write. A record this instance wrote builds it again."""
        if self.identity is not None and author == self.identity.publicKey:
            self._dropIndex(meshId)
            return
        index = self.meshIndexes.get(meshId)
        if index is not None:
            index.note(author, recordId)
        arrivals = self.indexArrivals.get(meshId)
        if arrivals is not None:
            arrivals.append((author, recordId))

    def _rangeSyncStarter(self, peer: Peer) -> bool:
        """
        The member with the smaller key on a link starts each range sync session. An outbound
        link may use the retired key, so the key is the one this side dialled with.
        """
        if self.identity is None:
            return False
        ownKey = peer.dialerKey if peer.outbound else self.identity.publicKey
        return ownKey < peer.peerKey

    async def startSync(self, peer: Peer) -> None:
        """Start a range sync session with a member when this side starts them on the link."""
        if self._rangeSyncStarter(peer):
            await self.startPrivateSync(peer)

    async def startPrivateSync(self, peer: Peer) -> None:
        """Open a range sync session over every record of the mesh with a member that understands it."""
        index = await self._meshIndex(peer.meshId)
        session = secrets.token_hex(32)
        self._noteSyncRound(peer, session)
        self.syncStats["range_syncs"] += 1
        await peer.send(
            {
                "t": "gsync",
                "q": session,
                "lo": privateSync.LOWEST,
                "hi": privateSync.HIGHEST,
                "ok": True,
                "ranges": [r.toMessage() for r in index.opening()],
            }
        )

    def _noteSyncRound(self, peer: Peer, session: str) -> bool:
        """Count a round of a session on a link. False once the session used up its rounds."""
        rounds = peer.syncRounds.pop(session, 0) + 1
        peer.syncRounds[session] = rounds
        while len(peer.syncRounds) > PRIVATE_SYNC_SESSIONS:
            peer.syncRounds.pop(next(iter(peer.syncRounds)))
        return rounds <= PRIVATE_SYNC_MAX_ROUNDS

    async def onPrivateSync(self, peer: Peer, message: Dict[str, Any]) -> None:
        """
        Answer one range sync round. Records the member lacks are sent, the ones this side lacks
        are asked for with want, and the ranges that still differ go back for the next round.
        """
        if not message["ok"] or not message["ranges"] or not self._noteSyncRound(peer, message["q"]):
            return
        index = await self._meshIndex(peer.meshId)
        incoming = [rangesync.Range.fromMessage(r) for r in message["ranges"]]
        out, send, want = privateSync.respond(index, incoming, protocol.GLOBAL_MAX_RANGES)
        if send:
            await self.onWant(peer, sorted(privateSync.splitItem(i)[1] for i in send))
        if want:
            await self._wantItems(peer, want)
        if out:
            await peer.send(
                {
                    "t": "gsync",
                    "q": message["q"],
                    "lo": message["lo"],
                    "hi": message["hi"],
                    "ok": True,
                    "ranges": [r.toMessage() for r in out],
                }
            )

    async def _wantItems(self, peer: Peer, items: Set[str]) -> None:
        """Ask a member for the records range sync found missing here, leaving out refused ones and removed authors."""
        byAuthor: Dict[str, List[str]] = {}
        for value in items:
            author, recordId = privateSync.splitItem(value)
            if recordId not in self.refusedIds:
                byAuthor.setdefault(author, []).append(recordId)
        if not byAuthor:
            return
        async with self.syncSlots:
            async with self.pool.acquire() as conn:
                removed = {
                    r["public_key"]
                    for r in await conn.fetch(
                        "SELECT public_key FROM mesh_members WHERE mesh_id = $1 AND public_key = ANY($2::text[]) "
                        "AND revoked_at IS NOT NULL AND rotated_to IS NULL",
                        peer.meshId,
                        sorted(byAuthor),
                    )
                }
        ids = sorted(i for author, recordIds in byAuthor.items() if author not in removed for i in recordIds)
        for chunk in protocol.chunks(ids, protocol.MAX_IDS):
            await peer.send({"t": "want", "ids": chunk})

    async def onWant(self, peer: Peer, ids: List[str]) -> None:
        # Read in small groups, since a bundle is large, and send each group before reading
        # the next, so a large catch-up never holds much in memory or a sync slot for long.
        for group in protocol.chunks(ids, WANT_READ_GROUP):
            async with self.syncSlots:
                async with self.pool.acquire() as conn:
                    rows = await conn.fetch(
                        f"""
                        SELECT r.mesh_id, r.record_id, r.kind, r.author_key, r.payload, r.signature
                        FROM mesh_records r
                        WHERE r.mesh_id = $1 AND r.record_id = ANY($2::text[]) AND r.expires_at > (NOW() AT TIME ZONE 'UTC')
                          AND {RELAYABLE_SQL}
                        ORDER BY r.id
                        """,
                        peer.meshId,
                        group,
                    )
                    items = await self.outgoingItems(conn, peer.meshId, rows)
            for batch in protocol.recordBatches(items):
                await peer.send({"t": "records", "items": batch})
            self._noteForgetSent(peer.meshId, rows)

    def _noteForgetSent(self, meshId: int, rows: List[Any]) -> None:
        """Remember when this instance's forget request went to a member, so leaving can finish."""
        if any(r["kind"] == "forget" and r["author_key"] == self.identity.publicKey for r in rows):
            self.forgetSent[meshId] = time.monotonic()

    async def outgoingItems(self, conn: asyncpg.Connection, meshId: int, rows: List[Any]) -> List[Dict[str, str]]:
        """
        The records that may leave this instance for one mesh. A row of another mesh never
        goes. A record this instance wrote is checked against the current settings right
        before sending: the kind must share in this mesh, by the mesh's own choice or the
        global switch, and its release or site must be shareable in this mesh.
        """
        items = []
        context = None
        selfKey = self.identity.publicKey
        ownBundles = [
            (records.recordId(row["payload"], row["signature"]), row["kind"], facts.bundleHashes(row["payload"]))
            for row in rows
            if row["author_key"] == selfKey and row["kind"] in records.BUNDLE_KINDS
        ]
        kept: Set[str] = set()
        if ownBundles:
            context = await self._shareContext(conn)
            kept = await facts.keptBackBundles(conn, meshId, ownBundles, context[2], selfKey)
        rows = [row for row in rows if "mesh_id" not in row.keys() or row["mesh_id"] == meshId]
        bodies = {
            index: json.loads(row["payload"]).get("body") or {}
            for index, row in enumerate(rows)
            if row["author_key"] == selfKey
        }
        # The releases the own records name are read together.
        named = [body["info_hash"] for body in bodies.values() if "info_hash" in body]
        releases = await privacy.outgoingReleases(conn, named) if named else {}
        for index, row in enumerate(rows):
            if index in bodies:
                context = context or await self._shareContext(conn)
                body = bodies[index]
                reason = None
                if not self._ownKindAllowed(context, meshId, row["kind"], body.get("site")):
                    reason = "its kind or site is not shared with this mesh"
                elif row["kind"] in records.WORK_KINDS and not work.ownRecordAllowed(
                    context[2], meshId, row["kind"], body
                ):
                    reason = "a site it names is not shared with this mesh"
                elif not serve.ownRecordAllowed(context[0], context[1], meshId, row["kind"], body):
                    reason = "members may not download from this instance in this mesh"
                elif not backup.ownRecordAllowed(context[0], context[1], meshId, row["kind"], body):
                    reason = "backups are held only in invite meshes where holding is on"
                elif kept and records.recordId(row["payload"], row["signature"]) in kept:
                    reason = "a release it names may not be shared"
                elif "info_hash" in body and not privacy.releaseSharesIn(
                    releases, body["info_hash"], context[2], meshId
                ):
                    reason = "its release may not be shared"
                if reason:
                    await self.logRefusal(
                        conn,
                        meshId,
                        "kept_private",
                        f"Kept a {row['kind']} record private because {reason}",
                        row["kind"],
                    )
                    continue
            items.append({"payload": row["payload"], "signature": row["signature"]})
        return items

    async def _storeOne(
        self,
        conn: asyncpg.Connection,
        meshId: int,
        record: records.Record,
        peerKey: str,
        events: Optional[List[Dict[str, Any]]] = None,
        counts: Optional[membership.StoreCounts] = None,
    ) -> Tuple[bool, Optional[str]]:
        """
        Store one record in its own savepoint of the caller's transaction. Returns whether it
        was new, and the refusal reason if refused. The membership changes it caused are
        added to events only once it is stored.
        """
        changes: List[Dict[str, Any]] = []
        try:
            async with conn.transaction():
                isNew = await membership.storeRecord(conn, meshId, record, peerKey, changes, counts)
        except RecordError as e:
            return False, str(e)
        except asyncpg.UniqueViolationError:
            # Another connection stored the same record at the same moment.
            return False, None
        if events is not None:
            events.extend(changes)
        return isNew, None

    def _rememberRefused(self, recordId: str, error: str) -> None:
        if error not in MEMBERSHIP_ERRORS:
            self.refusedIds.add(recordId)

    async def _afterMembershipChanges(self, meshId: int, events: List[Dict[str, Any]]) -> None:
        """
        Act on membership changes from received records: drop connections that no longer
        count, sign again the memberships a revoked admin or owner vouched for when this
        instance is the owner or a co-owner, and raise the notifications.
        """
        for event in events:
            if event["event"] in ("removed", "revoked_self"):
                self.dropMember(meshId, event["key"], "the member was removed from the mesh")
            elif event["event"] == "rotated":
                self.dropMember(meshId, event["key"], "the member moved to a new key")
                self.connectNow.set()
        ownerChanged = any(e["event"] == "succession" for e in events)
        revokedAdmins = [e["key"] for e in events if e["event"] == "revoked_self" and e.get("admin")]
        async with self.pool.acquire() as conn:
            for key in revokedAdmins:
                try:
                    async with conn.transaction():
                        written = await membership.resignAfterRevocation(
                            conn, self.identity, meshId, key, ownerChanged
                        )
                    if written:
                        logger.info(f"Signed {written} membership record(s) again after {_short(key)} ended its key")
                except RecordError as e:
                    logger.warning(f"Could not sign memberships again after {_short(key)} ended its key. {e}")
            if any(e["event"] == "succession" and e["key"] == self.identity.publicKey for e in events):
                await membership.logActivity(
                    conn, meshId, "system", "The owner ended its key, so this instance took over as owner"
                )
            await notify.memberEvents(conn, meshId, self.identity.publicKey, events)

    async def onRecords(self, peer: Peer, items: List[Dict[str, str]]) -> None:
        stored: List[records.Record] = []
        events: List[Dict[str, Any]] = []
        deferred: List[str] = []
        # Every linked member passes on the same new records, so the ones already stored are left
        # out before their signatures are checked.
        byId = await asyncio.to_thread(_itemsById, items)
        async with self.syncSlots:
            async with self.pool.acquire() as conn:
                known = await conn.fetch(
                    "SELECT record_id FROM mesh_records WHERE mesh_id = $1 AND record_id = ANY($2::text[])",
                    peer.meshId,
                    list(byId),
                )
        for row in known:
            del byId[row["record_id"]]
        if not byId:
            return
        fresh, refused = await asyncio.to_thread(_parseItems, byId)
        async with self.syncSlots:
            async with self.pool.acquire() as conn:
                for recordId, error in refused:
                    self._rememberRefused(recordId, error)
                    await self.logRefusal(
                        conn, peer.meshId, "rejected", f"Refused a record. The {error}", None, peer.peerKey
                    )

                membershipKinds = records.MEMBERSHIP_KINDS
                ordered = sorted((r for r in fresh if r.kind in membershipKinds), key=lambda r: (r.created, r.seq))
                ordered += [r for r in fresh if r.kind not in membershipKinds]

                retry: List[records.Record] = []
                for chunk in protocol.chunks(ordered, STORE_BATCH):
                    # Two links storing records of the same authors in another order can deadlock
                    # on the authors' byte totals. The losing chunk is rolled back and stored again.
                    for attempt in range(2):
                        chunkStored: List[records.Record] = []
                        chunkEvents: List[Dict[str, Any]] = []
                        chunkRetry: List[records.Record] = []
                        counts = membership.StoreCounts(self.factsHeld)
                        try:
                            async with conn.transaction():
                                for record in chunk:
                                    isNew, error = await self._storeOne(
                                        conn, peer.meshId, record, peer.peerKey, chunkEvents, counts
                                    )
                                    if error in MEMBERSHIP_ERRORS:
                                        chunkRetry.append(record)
                                    elif error:
                                        self._rememberRefused(record.recordId, error)
                                        if error != membership.FORGOTTEN_ERROR:
                                            await self._logRecordRefusal(conn, peer, record, error)
                                    elif isNew:
                                        chunkStored.append(record)
                            break
                        except asyncpg.DeadlockDetectedError:
                            if attempt:
                                raise
                            logger.info(f"Storing records from {_short(peer.peerKey)} met a deadlock. Trying again")
                    stored += chunkStored
                    events += chunkEvents
                    retry += chunkRetry
                if retry:
                    async with conn.transaction():
                        for record in retry:
                            isNew, error = await self._storeOne(conn, peer.meshId, record, peer.peerKey, events)
                            if error:
                                if error in MEMBERSHIP_ERRORS:
                                    deferred.append(record.recordId)
                                await self._logRecordRefusal(conn, peer, record, error)
                            elif isNew:
                                stored.append(record)

        # The member sends each author's records in its own batch, in no fixed order, so a
        # record can arrive before the batch holding the membership record that admits its
        # author. Records deferred by earlier batches are asked for again once this batch
        # stored membership records. This batch's own deferred records were already retried
        # after its membership records, so they wait for the next batch that brings some.
        earlier = peer.deferredIds - {record.recordId for record in stored}
        peer.deferredIds = set(deferred)
        if earlier and any(record.kind in records.MEMBERSHIP_KINDS for record in stored):
            await self._askAgain(peer, earlier)
        else:
            peer.deferredIds |= earlier
        if len(peer.deferredIds) > DEFERRED_MAX_IDS:
            peer.deferredIds = set(sorted(peer.deferredIds)[:DEFERRED_MAX_IDS])

        for record in stored:
            self._noteStored(peer.meshId, record.author, record.recordId)
        if any(record.kind == "address" for record in stored):
            self.connectNow.set()
        if events:
            # Membership changes decide which records may be relayed, so the index is built again.
            self._dropIndex(peer.meshId)
            await self._afterMembershipChanges(peer.meshId, events)

    async def _askAgain(self, peer: Peer, ids: Set[str]) -> None:
        """Ask a member again for deferred records this instance still does not hold."""
        async with self.syncSlots:
            async with self.pool.acquire() as conn:
                known = await conn.fetch(
                    "SELECT record_id FROM mesh_records WHERE mesh_id = $1 AND record_id = ANY($2::text[])",
                    peer.meshId,
                    sorted(ids),
                )
        missing = sorted(ids - {r["record_id"] for r in known})
        for chunk in protocol.chunks(missing, protocol.MAX_IDS):
            await peer.send({"t": "want", "ids": chunk})

    async def _logRecordRefusal(
        self, conn: asyncpg.Connection, peer: Peer, record: records.Record, error: str
    ) -> None:
        await self.logRefusal(
            conn, peer.meshId, "rejected", f"Refused a {record.kind} record. The {error}", record.kind, peer.peerKey
        )

    # Release facts

    async def _sharedSources(self, conn: asyncpg.Connection, policy: Dict[str, Any], meshId: int) -> List[str]:
        cached = self.sourcesCache.get(meshId)
        if cached and time.monotonic() - cached[0] < SOURCES_CACHE_SECONDS:
            return cached[1]
        sources = await privacy.shareableSources(conn, policy, meshId)
        self.sourcesCache[meshId] = (time.monotonic(), sources)
        return sources

    async def bootstrapTick(self) -> None:
        """
        Publish the next bundle of this instance's shareable index in each mesh that shares
        release facts, in hash order. Releases with a current bundle are skipped, so a pass
        that a restart cut short continues where it stopped, and a pass after an idle wait
        only renews releases whose bundle is about to expire.
        """
        if not self.active or self.identity is None:
            return
        selfKey = self.identity.publicKey
        async with self.releaseLock:
            async with self.pool.acquire() as conn:
                settings = await reports.featureSettings(conn)
                overrides = await reports.kindOverrides(conn)
                policy = await privacy.sharingPolicy(conn)
                for meshId in await publish._activeMeshes(conn, selfKey):
                    on = reports.shareSwitchIn(settings, overrides, "release.bundle", meshId)
                    was = self.bootstrapShareOn.get(meshId)
                    self.bootstrapShareOn[meshId] = on
                    if not on:
                        continue
                    if was is False:
                        self.bootstrapCursor[meshId] = ""
                        self.bootstrapIdleUntil.pop(meshId, None)
                        logger.info(f"Release sharing turned on in mesh {meshId}. Starting a bootstrap pass")
                    if time.monotonic() < self.bootstrapIdleUntil.get(meshId, 0.0):
                        continue
                    sources = await self._sharedSources(conn, policy, meshId)
                    cursor = self.bootstrapCursor.get(meshId, "")
                    rows = (
                        await facts.unpublishedByHash(conn, meshId, selfKey, sources, cursor, BOOTSTRAP_ROWS)
                        if sources
                        else []
                    )
                    if not rows:
                        if cursor:
                            logger.info(f"Finished a release bootstrap pass in mesh {meshId}")
                        self.bootstrapCursor[meshId] = ""
                        self.bootstrapIdleUntil[meshId] = time.monotonic() + BOOTSTRAP_IDLE_SECONDS
                        continue
                    written, sent, lastHash = await facts.publishReleases(
                        conn, self.identity, meshId, rows, BOOTSTRAP_BUNDLES_PER_STEP
                    )
                    self.bootstrapCursor[meshId] = lastHash or rows[-1]["info_hash"]
                    if written:
                        logger.info(
                            f"Release bootstrap in mesh {meshId} published {sent} release facts in {written} bundle(s), "
                            f"up to hash {self.bootstrapCursor[meshId][:8]}"
                        )

    async def releasePushTick(self) -> None:
        """Publish the releases first indexed since the last push, in small bundles, in each mesh that shares them."""
        if not self.active or self.identity is None or self.pushCursor is None:
            return
        selfKey = self.identity.publicKey
        async with self.releaseLock:
            async with self.pool.acquire() as conn:
                started = await conn.fetchval("SELECT (NOW() AT TIME ZONE 'UTC')")
                since = self.pushCursor - datetime.timedelta(seconds=RELEASE_PUSH_OVERLAP_SECONDS)
                settings = await reports.featureSettings(conn)
                overrides = await reports.kindOverrides(conn)
                policy = await privacy.sharingPolicy(conn)
                for meshId in await publish._activeMeshes(conn, selfKey):
                    if not reports.shareSwitchIn(settings, overrides, "release.bundle", meshId):
                        continue
                    sources = await self._sharedSources(conn, policy, meshId)
                    while sources:
                        rows = await facts.unpublishedSince(conn, meshId, selfKey, sources, since, RELEASE_PUSH_ROWS)
                        if not rows:
                            break
                        written, sent, _last = await facts.publishReleases(conn, self.identity, meshId, rows)
                        if written:
                            logger.info(f"Pushed {sent} newly indexed release(s) to mesh {meshId}")
                        if not written or len(rows) < RELEASE_PUSH_ROWS:
                            break
            self.pushCursor = started

    async def _refreshOn(self, conn: asyncpg.Connection, meshId: int) -> bool:
        settings = await reports.featureSettings(conn)
        overrides = await reports.kindOverrides(conn)
        return bool(self.seederTrackers) and reports.shareSwitchIn(settings, overrides, "release.seeders", meshId)

    async def sendStatus(self, peer: Peer) -> None:
        """Tell a member whether this instance takes part in the seeder refresh in its mesh."""
        async with self.pool.acquire() as conn:
            on = await self._refreshOn(conn, peer.meshId)
        self.refreshSent.setdefault(peer.meshId, on)
        await peer.send({"t": "status", "refresh": on})

    async def seederTick(self) -> None:
        """
        Scrape the public trackers for this instance's share of the torrents each mesh shared,
        and publish the counts. The members taking part split the hash space between them,
        so each torrent is scraped by about one member per period. A torrent any member
        refreshed within the period is skipped.
        """
        if not self.active or self.identity is None:
            return
        selfKey = self.identity.publicKey
        async with self.pool.acquire() as conn:
            meshIds = await publish._activeMeshes(conn, selfKey)
            choices = {meshId: await self._refreshOn(conn, meshId) for meshId in meshIds}
        for meshId, on in choices.items():
            if self.refreshSent.get(meshId) != on:
                self.refreshSent[meshId] = on
                # Members turning it on together learn of each other first, then split the work.
                self.participantsChanged[meshId] = time.monotonic()
                for peer in self.meshPeers(meshId):
                    await peer.sendSafely({"t": "status", "refresh": on})
            if not on:
                continue
            settledAt = max(self.activeSince, self.participantsChanged.get(meshId, 0.0))
            if time.monotonic() - settledAt < self.seederSettleSeconds:
                continue
            participants = [p.peerKey for p in self.meshPeers(meshId) if p.refreshes and not p.viaRetired]
            low, high = facts.hashRange(selfKey, participants)
            async with self.pool.acquire() as conn:
                hashes = await facts.dueForRefresh(conn, meshId, low, high, self.seederPeriodSeconds, SEEDER_BATCH)
            if not hashes:
                continue
            results, errors = await scrape.scrapeMany(self.seederTrackers, hashes, self.allowPrivateScrape)
            async with self.pool.acquire() as conn:
                await facts.markChecked(conn, hashes, [h for h, (seeders, _l) in results.items() if seeders > 0])
                written, sent = await facts.publishSeeders(conn, self.identity, meshId, results, int(time.time()))
            logger.info(
                f"Seeder refresh in mesh {meshId} scraped {len(hashes)} torrent(s) in range {low}"
                f"{'-' + high if high else '+'} with {len(participants) + 1} member(s) taking part. "
                f"{len(results)} answered, {sent} shared"
                + (f". {len(errors)} tracker request(s) failed" if errors else "")
            )

    # Shared work

    async def workTick(self) -> None:
        """Publish this instance's shared work choices, its newest RSS run and its finished searches."""
        if not self.active or self.identity is None:
            return
        async with self.pool.acquire() as conn:
            roles = await work.publishRoles(conn, self.identity)
            polls = await work.publishRssPolls(conn, self.identity, self.rssReportGap)
            # The results of a search go out in the release push first, so a member that
            # finds the search in its cache already holds them.
            written, sent = await searchcache.publishSearches(conn, self.identity, self.releasePushSeconds * 2)
            renewed = await insight.renewRecords(conn, self.identity)
        if renewed:
            logger.info(f"Renewed {renewed} release truth, title match or subtitle record(s)")
        if roles:
            logger.info(f"Published the shared work choices in {roles} mesh(es)")
        if polls:
            logger.info(f"Reported an RSS run in {polls} mesh(es)")
        if written:
            logger.info(f"Shared {sent} finished search(es) in {written} record(s)")

    # Ping time and throughput probes

    async def notePing(self, peer: Peer) -> None:
        """Keep the member's latest ping time over the mesh link, and move the coordinate with it."""
        if peer.lastRoundTrip is None or peer.viaRetired:
            return
        remote = self.memberCoords.get(peer.peerKey)
        if remote is not None:
            self.vivaldi.update(peer.lastRoundTrip * 1000, remote)
        async with self.pool.acquire() as conn:
            await peers.notePing(conn, peer.peerKey, peer.lastRoundTrip * 1000)

    async def probeTick(self) -> None:
        """Probe the throughput of members whose address changed since their last probe, within the rate limits."""
        if not self.active:
            return
        now = time.monotonic()
        self.probeTimes = [t for t in self.probeTimes if now - t < 3600]
        candidates = [
            p for p in self.peers.values() if not p.closed.is_set() and not p.viaRetired and p.probeNonce is None
        ]
        if not candidates:
            return
        async with self.pool.acquire() as conn:
            states = await peers.probeStates(conn, [p.peerId for p in candidates])
        for peer in candidates:
            state = states.get(peer.peerId)
            if not probeDue(state, self.probedAt.get(peer.peerKey), self.probeTimes, now, self.probeMinSeconds):
                continue
            self.probedAt[peer.peerKey] = now
            self.probeTimes.append(now)
            self.spawn(self._guarded("probe", lambda p=peer, s=state: self._probe(p, s)))

    async def _probe(self, peer: Peer, state: Dict[str, Any]) -> None:
        nonce = secrets.token_hex(32)
        peer.probeNonce = nonce
        peer.probeAnswered.clear()
        started = time.monotonic()
        error = None
        speed = None
        try:
            await peer.sendUncompressed({"t": "probe", "n": nonce, "pad": secrets.token_hex(PROBE_BYTES // 2)})
            await asyncio.wait_for(peer.probeAnswered.wait(), PROBE_TIMEOUT)
            elapsed = time.monotonic() - started
            # The round trip of a ping is spent whatever the size, so it is taken off.
            transfer = elapsed - (peer.lastRoundTrip or 0)
            speed = PROBE_BYTES / max(transfer if transfer > 0 else elapsed, 0.001)
        except (TimeoutError, OSError, ProtocolError) as e:
            error = f"no answer to the probe. {type(e).__name__}"
        finally:
            peer.probeNonce = None
        async with self.pool.acquire() as conn:
            await peers.noteProbe(conn, peer.peerKey, speed, state.get("host"), state.get("port"), error)
        logger.info(
            f"Probed {_short(peer.peerKey)} in mesh {peer.meshId}. "
            + (f"{speed / 1024:.0f} KiB/s" if speed else error or "no result")
        )

    async def coordTick(self) -> None:
        """Keep this instance's coordinate, read the connected members' ones, and publish it in invite meshes when due."""
        if not self.active or self.identity is None:
            return
        selfKey = self.identity.publicKey
        written = 0
        async with self.pool.acquire() as conn:
            if not self.coordLoaded:
                own = await coords.loadOwn(conn, selfKey)
                if own is not None:
                    self.vivaldi.coordinate = own
                self.coordLoaded = True
            self.memberCoords = await coords.memberCoordinates(
                conn, [p.peerKey for p in self.peers.values() if not p.closed.is_set()]
            )
            coordinate = self.vivaldi.coordinate
            await coords.saveOwn(conn, selfKey, coordinate)
            if self.vivaldi.samples < COORD_MIN_SAMPLES:
                return
            last, lastAt = self.coordPublished or (None, None)
            if not coords.shouldPublish(coordinate, last, lastAt):
                return
            meshIds = await backup._inviteMeshes(conn, selfKey)
            written = await coords.publishOwn(conn, self.identity, coordinate, meshIds)
        if written:
            self.coordPublished = (
                type(coordinate)(list(coordinate.vec), coordinate.height, coordinate.error),
                time.time(),
            )
            logger.info(f"Published this instance's network coordinate in {written} mesh(es)")

    # Mesh peers for downloads, see serve

    def _sentCount(self, key: str, kind: str) -> int:
        day = int(time.time() // 86400)
        for entry in [k for k in self.sentToday if k[2] != day]:
            del self.sentToday[entry]
        return self.sentToday.get((key, kind, day), 0)

    def _countSent(self, key: str, kind: str, amount: int) -> None:
        day = int(time.time() // 86400)
        self.sentToday[(key, kind, day)] = self.sentToday.get((key, kind, day), 0) + amount

    async def onWhoHas(self, peer: Peer, message: Dict[str, Any]) -> None:
        """Answer a member's who has question, when this instance serves the mesh and the member is within its limit."""
        if peer.viaRetired:
            return
        async with self.syncSlots:
            async with self.pool.acquire() as conn:
                answer = await serve.answerWhoHas(conn, peer.meshId, peer.peerKey, message["hashes"])
        if answer is None:
            logger.debug(f"Did not answer a who has question from {_short(peer.peerKey)} in mesh {peer.meshId}")
            return
        await peer.send({"t": "has", "q": message["q"], **answer})

    async def onHas(self, peer: Peer, message: Dict[str, Any]) -> None:
        """Keep a member's answer to a question this node sent it. Hashes it was not asked about are dropped."""
        pending = peer.pendingQueries.pop(message["q"], None)
        if pending is None or time.monotonic() - pending[0] > serve.QUERY_TIMEOUT_SECONDS:
            return
        asked = set(pending[1])
        lists = {name: [h for h in message[name] if h in asked] for name in ("seeding", "downloading", "reseed")}
        async with self.syncSlots:
            async with self.pool.acquire() as conn:
                found = await serve.storeAnswers(conn, peer.meshId, peer.peerKey, asked, **lists)
        if found:
            logger.info(
                f"{_short(peer.peerKey)} in mesh {peer.meshId} has {found} of {len(asked)} torrent(s) asked about"
            )

    async def onFetch(self, peer: Peer, message: Dict[str, Any]) -> None:
        """Keep the torrents a member downloads from this instance now, when this instance serves the mesh."""
        if peer.viaRetired:
            return
        async with self.syncSlots:
            async with self.pool.acquire() as conn:
                kept = await serve.storeFetchIn(conn, peer.meshId, peer.peerKey, message["hashes"])
        if kept is None:
            logger.debug(f"Ignored a fetch message from {_short(peer.peerKey)} in mesh {peer.meshId}")

    async def serveTick(self) -> None:
        """
        Send the due who has questions to the connected members that serve, and tell each member
        which torrents this instance downloads from it now. Both go only to a mesh where mesh
        peers are on, and only name torrents privacy allows there.
        """
        if not self.active or self.identity is None:
            return
        now = time.monotonic()
        outgoing: List[Tuple[Peer, Dict[str, Any]]] = []
        async with self.pool.acquire() as conn:
            settings = await reports.featureSettings(conn)
            if not settings.get("enabled"):
                return
            overrides = await reports.kindOverrides(conn)
            policy = await privacy.sharingPolicy(conn)
            meshIds = {p.meshId for p in self.peers.values() if not p.closed.is_set()}
            servers = {m: await serve.servingKeys(conn, m, self.identity.publicKey) for m in meshIds}
            for meshId, hashes in (await serve.dueQueries(conn)).items():
                targets = [
                    p for p in self.meshPeers(meshId) if p.peerKey in servers.get(meshId, ()) and not p.viaRetired
                ]
                if not targets or not reports.modeIn(settings, overrides, "peers", meshId):
                    continue
                allowed = await privacy.shareableHashes(conn, hashes, policy, meshId)
                hashes = [h for h in hashes if h in allowed]
                for chunk in protocol.chunks(hashes, protocol.WHOHAS_MAX_HASHES):
                    for peer in targets:
                        if self._sentCount(peer.peerKey, "whohas") + len(chunk) > protocol.WHOHAS_DAILY_HASHES:
                            continue
                        self._countSent(peer.peerKey, "whohas", len(chunk))
                        queryId = serve.newQueryId()
                        peer.pendingQueries = {
                            q: entry
                            for q, entry in peer.pendingQueries.items()
                            if now - entry[0] <= serve.QUERY_TIMEOUT_SECONDS
                        }
                        peer.pendingQueries[queryId] = (now, chunk)
                        outgoing.append((peer, {"t": "whohas", "q": queryId, "hashes": chunk}))
                await serve.markAsked(conn, meshId, hashes)
            fetchOut = await serve.fetchOut(conn, meshIds) if any(servers.values()) else {}
            for peer in list(self.peers.values()):
                if peer.closed.is_set() or peer.viaRetired or peer.peerKey not in servers.get(peer.meshId, ()):
                    continue
                fetching: List[str] = []
                if reports.modeIn(settings, overrides, "peers", peer.meshId):
                    wanted = fetchOut.get(peer.peerId, [])
                    allowed = await privacy.shareableHashes(conn, wanted, policy, peer.meshId)
                    fetching = [h for h in wanted if h in allowed]
                unchanged = fetching == peer.fetchSent
                if unchanged and (not fetching or now - peer.fetchSentAt < serve.FETCH_REFRESH_SECONDS):
                    continue
                if self._sentCount(peer.peerKey, "fetch") >= protocol.FETCH_DAILY_MESSAGES:
                    continue
                self._countSent(peer.peerKey, "fetch", 1)
                peer.fetchSent, peer.fetchSentAt = fetching, now
                outgoing.append((peer, {"t": "fetch", "hashes": fetching}))
        for peer, message in outgoing:
            await peer.sendSafely(message)
        asked = sum(1 for _p, m in outgoing if m["t"] == "whohas")
        if asked:
            logger.info(f"Asked members who has {asked} batch(es) of downloads")

    # Encrypted settings backup, see backup

    async def onBackupPut(self, peer: Peer, message: Dict[str, Any]) -> None:
        """Hold a member's encrypted backup when this instance holds backups in that mesh and has room."""
        if peer.viaRetired:
            return
        async with self.syncSlots:
            async with self.pool.acquire() as conn:
                held, reason = await backup.storeHeld(conn, peer.meshId, peer.peerKey, message["v"], message["blob"])
                if held:
                    await membership.logActivity(
                        conn,
                        peer.meshId,
                        "received",
                        "Holding an encrypted settings backup for a member. Only that member can read it",
                        "backup",
                        peer.peerKey,
                    )
        logger.info(
            f"{'Holding' if held else 'Did not hold'} the settings backup of {_short(peer.peerKey)} "
            f"in mesh {peer.meshId}" + (f". {reason}" if reason else "")
        )
        await peer.send({"t": "bheld", "v": message["v"], "held": held, "reason": reason or None})

    async def onBackupHeld(self, peer: Peer, message: Dict[str, Any]) -> None:
        async with self.pool.acquire() as conn:
            kept = await backup.noteHeld(conn, peer.peerKey, message["v"], message["held"], message["reason"])
        if kept:
            logger.info(
                f"{_short(peer.peerKey)} {'holds' if message['held'] else 'refused'} this instance's settings backup"
                + (f". {message['reason']}" if message["reason"] else "")
            )

    async def onBackupGet(self, peer: Peer) -> None:
        """Send a member the backup held for its own key, or nulls when none is held."""
        if peer.viaRetired:
            return
        async with self.pool.acquire() as conn:
            found = await backup.heldFor(conn, peer.meshId, peer.peerKey)
        await peer.send({"t": "bblob", "v": found[0] if found else None, "blob": found[1] if found else None})

    async def onBackupBlob(self, peer: Peer, message: Dict[str, Any]) -> None:
        """Keep this instance's own backup a holder sent back, only as the answer to a bget."""
        if not peer.backupGetPending:
            return
        peer.backupGetPending = False
        if message["blob"] is None:
            return
        async with self.pool.acquire() as conn:
            stored = await backup.storeFetched(
                conn, self.identity.publicKey, peer.peerKey, message["v"], message["blob"]
            )
            if stored:
                await membership.logActivity(
                    conn, peer.meshId, "system", "Fetched this instance's settings backup from a member", "backup"
                )
        if stored:
            logger.info(f"Fetched this instance's settings backup from {_short(peer.peerKey)}")

    async def onBackupDrop(self, peer: Peer) -> None:
        if peer.viaRetired:
            return
        async with self.pool.acquire() as conn:
            dropped = await backup.dropHeld(conn, peer.peerKey)
            if dropped:
                await membership.logActivity(
                    conn,
                    peer.meshId,
                    "received",
                    "Deleted a member's settings backup as it asked",
                    "backup",
                    peer.peerKey,
                )

    async def backupTick(self) -> None:
        """
        Publish whether this instance holds backups, delete held backups no longer allowed, place
        this instance's backup with holders in the invite meshes where backup is on, ask holders
        of a backup no longer wanted to delete it, and ask holders for this instance's backup
        while a fetch is requested.
        """
        if not self.active or self.identity is None:
            return
        selfKey = self.identity.publicKey
        outgoing: List[Tuple[Peer, Dict[str, Any]]] = []
        async with self.pool.acquire() as conn:
            settings = await reports.featureSettings(conn)
            if not settings.get("enabled"):
                return
            overrides = await reports.kindOverrides(conn)
            await backup.publishHold(conn, self.identity, settings, overrides)
            pruned = await backup.pruneHeld(conn, settings, overrides)
            if pruned:
                logger.info(f"Deleted {pruned} settings backup(s) held for members this instance no longer holds for")
            meshIds = await backup._inviteMeshes(conn, selfKey)
            storeMeshes = [m for m in meshIds if reports.backupSwitchIn(settings, overrides, "backup", m)]
            # Connected members by key, the ones that hold backups in any invite mesh, and the
            # ones that hold them where backup is on, with every key that holds there.
            connected: Dict[str, Peer] = {}
            holders: Dict[str, Peer] = {}
            storeHolders: Dict[str, Peer] = {}
            eligible: Set[str] = set()
            for meshId in meshIds:
                holding = await backup.holdingKeys(conn, meshId, selfKey)
                if meshId in storeMeshes:
                    eligible |= holding
                for peer in self.meshPeers(meshId):
                    if peer.viaRetired:
                        continue
                    connected.setdefault(peer.peerKey, peer)
                    if peer.peerKey in holding:
                        holders.setdefault(peer.peerKey, peer)
                        if meshId in storeMeshes:
                            storeHolders.setdefault(peer.peerKey, peer)
            own = await backup.ownBackup(conn)
            placed = await backup.placements(conn)
            now = await conn.fetchval("SELECT (NOW() AT TIME ZONE 'UTC')")
            drops: Set[str] = set()
            if own is not None and storeMeshes:
                for key in list(placed):
                    if key not in eligible:
                        drops.add(key)
                        del placed[key]
                copies = backup.copiesFor(len(eligible))
                for key in backup.choosePuts(own["serial"], copies, storeHolders, placed, now):
                    await backup.notePut(conn, key, own["serial"])
                    outgoing.append((storeHolders[key], {"t": "bput", "v": own["serial"], "blob": own["blob"]}))
                drops |= set(backup.staleHolders(own["serial"], copies, placed))
            else:
                drops |= set(placed)
            for key in sorted(drops):
                peer = connected.get(key)
                if peer is not None:
                    outgoing.append((peer, {"t": "bdrop"}))
                # A holder not reached keeps its row, so it is asked once it connects, unless it
                # no longer holds backups at all, since it then deletes them itself.
                if peer is not None or key not in eligible:
                    await backup.forgetPlacement(conn, key)
            if await backup.fetchRequested(conn):
                for peer in holders.values():
                    if time.monotonic() - peer.backupGetAt < backup.FETCH_RETRY_SECONDS:
                        continue
                    peer.backupGetAt = time.monotonic()
                    peer.backupGetPending = True
                    outgoing.append((peer, {"t": "bget"}))
        for peer, message in outgoing:
            await peer.sendSafely(message)
        counts: Dict[str, int] = {}
        for _peer, message in outgoing:
            counts[message["t"]] = counts.get(message["t"], 0) + 1
        if counts:
            logger.info(
                "Settings backup step sent " + ", ".join(f"{count} {kind}" for kind, count in sorted(counts.items()))
            )

    # Push

    def _onNotify(self, connection: Any, pid: int, channel: str, payload: str) -> None:
        try:
            self.notifiedIds.add(int(payload))
        except ValueError:
            return
        self.pushWake.set()

    async def _listenLoop(self) -> None:
        """Hold a direct connection that LISTENs for new mesh_records rows, reopening it when it drops."""
        while True:
            conn = None
            try:
                conn = await asyncpg.connect(
                    getDirectDsn(), ssl=False, timeout=10, server_settings={"application_name": "kinora-mesh-listen"}
                )
                lost = asyncio.Event()
                conn.add_termination_listener(lambda _conn: lost.set())
                await conn.add_listener(NOTIFY_CHANNEL, self._onNotify)
                self.listening = True
                logger.info("Listening for new mesh records")
                # Rows committed while no LISTEN was open are found by one catch-up poll.
                self.pollNow.set()
                while not lost.is_set():
                    try:
                        await asyncio.wait_for(lost.wait(), LISTEN_CHECK_SECONDS)
                    except TimeoutError:
                        # A query finds a dead link that the socket did not report.
                        await asyncio.wait_for(conn.fetchval("SELECT 1"), 10)
                logger.warning("The LISTEN connection for new mesh records closed. Polling until it is back")
            except asyncio.CancelledError:
                raise
            except Exception as e:
                if self.listening:
                    logger.warning(f"The LISTEN connection for new mesh records failed. {type(e).__name__} {e}")
                else:
                    logger.info(f"Could not LISTEN for new mesh records. Polling instead. {type(e).__name__} {e}")
            finally:
                self.listening = False
                if conn is not None:
                    conn.terminate()
            await asyncio.sleep(LISTEN_RETRY_SECONDS)

    async def _pushLoop(self) -> None:
        while True:
            await self.pushWake.wait()
            # One committed batch notifies once per row, so a short wait pushes them together.
            await asyncio.sleep(PUSH_COALESCE_SECONDS)
            self.pushWake.clear()
            ids, self.notifiedIds = self.notifiedIds, set()
            if self.active and ids:
                await self._guarded("push", lambda: self._pushIds(ids))

    async def _pushIds(self, ids: Set[int]) -> None:
        pending = sorted(i for i in ids if i not in self.pushedIds)
        for chunk in protocol.chunks(pending, POLL_READ_ROWS):
            async with self.pool.acquire() as conn:
                rows = await conn.fetch(
                    """
                    SELECT id, mesh_id, record_id, kind, author_key, payload, signature FROM mesh_records
                    WHERE id = ANY($1::bigint[]) AND expires_at > (NOW() AT TIME ZONE 'UTC') ORDER BY id
                    """,
                    chunk,
                )
            await self.deliver(rows)

    async def _pollLoop(self) -> None:
        while True:
            interval = POLL_INTERVAL_LISTENING if self.listening else POLL_INTERVAL_UNLISTENED
            try:
                await asyncio.wait_for(self.pollNow.wait(), interval)
            except TimeoutError:
                pass
            self.pollNow.clear()
            await self._guarded("push poll", self.pollTick)

    async def pollTick(self) -> None:
        """Push rows received since shortly before the last poll that were not pushed yet."""
        if not self.active or self.pollCursor is None:
            return
        after: Tuple[datetime.datetime, int] = (self.pollCursor, 0)
        async with self.pool.acquire() as conn:
            pollStarted = await conn.fetchval("SELECT (NOW() AT TIME ZONE 'UTC')")
        while True:
            async with self.pool.acquire() as conn:
                rows = await conn.fetch(
                    """
                    SELECT id, mesh_id, record_id, kind, author_key, payload, signature, received_at
                    FROM mesh_records
                    WHERE (received_at, id) > ($1::timestamp, $2::bigint) AND expires_at > (NOW() AT TIME ZONE 'UTC')
                    ORDER BY received_at, id LIMIT $3
                    """,
                    after[0],
                    after[1],
                    POLL_READ_ROWS,
                )
            fresh = [r for r in rows if r["id"] not in self.pushedIds]
            if fresh:
                logger.info(f"Fallback poll found {len(fresh)} mesh record(s) not pushed yet")
                await self.deliver(fresh)
            if len(rows) < POLL_READ_ROWS:
                break
            after = (rows[-1]["received_at"], rows[-1]["id"])
        self.pollCursor = pollStarted - datetime.timedelta(seconds=POLL_OVERLAP_SECONDS)
        self.pushedIds.prune()

    async def deliver(self, rows: List[Any]) -> None:
        """Send new rows to the connected members of their mesh, once per row."""
        async with self.pushLock:
            rows = [r for r in rows if r["id"] not in self.pushedIds]
            if not rows:
                return
            for row in rows:
                self.pushedIds.add(row["id"])
                if row["kind"] in records.MEMBERSHIP_KINDS:
                    self._dropIndex(row["mesh_id"])
                else:
                    self._noteStored(row["mesh_id"], row["author_key"], row["record_id"])
            byMesh: Dict[int, List[Any]] = {}
            for row in rows:
                byMesh.setdefault(row["mesh_id"], []).append(row)
            outgoing: Dict[int, List[Dict[str, str]]] = {}
            async with self.pool.acquire() as conn:
                for meshId, meshRows in byMesh.items():
                    if self.meshPeers(meshId):
                        outgoing[meshId] = await self.outgoingItems(conn, meshId, meshRows)

        sends = []
        for meshId, items in outgoing.items():
            # Every member gets the same bytes, so each batch is encoded and compressed once.
            batches = await asyncio.to_thread(protocol.recordBatches, items)
            frames = [await protocol.packFrame({"t": "records", "items": batch}) for batch in batches]
            if frames:
                sends += [peer.sendFramesSafely(frames) for peer in self.meshPeers(meshId)]
        if sends:
            await asyncio.gather(*sends)
        for meshId in outgoing:
            if self.meshPeers(meshId):
                self._noteForgetSent(meshId, byMesh[meshId])

        for meshId, meshRows in byMesh.items():
            for row in meshRows:
                if row["kind"] == "member.revoke":
                    key = json.loads(row["payload"])["body"]["key"]
                    self.dropMember(meshId, key, "the member was removed from the mesh")
                elif row["kind"] == "address":
                    self.connectNow.set()


async def _closePool() -> None:
    """Close the pool, and end its connections at once when the database cannot be reached."""
    try:
        await asyncio.wait_for(close_pool(), 5)
    except Exception:
        terminatePool()


async def main() -> int:
    parser = argparse.ArgumentParser(description="Kinora mesh node")
    parser.add_argument("--listen-port", type=int, help="Port to listen on, in place of the configured mesh port")
    parser.add_argument("--public-host", help="Address to publish, in place of the VPN public IP from gluetun")
    parser.add_argument(
        "--rendezvous-tracker",
        action="append",
        help="UDP tracker to announce to for rendezvous, in place of the public ones. Repeat for more",
    )
    parser.add_argument("--rendezvous-interval", type=float, help="Seconds between rendezvous rounds")
    parser.add_argument(
        "--rendezvous-allow-private",
        action="store_true",
        help="Accept trackers and peers on private addresses, for development and tests",
    )
    parser.add_argument("--no-rendezvous", action="store_true", help="Never announce to trackers")
    parser.add_argument("--no-listen", action="store_true", help="Find new records by polling only")
    parser.add_argument(
        "--seeder-tracker",
        action="append",
        help="UDP tracker the seeder refresh scrapes, in place of the public ones. Repeat for more",
    )
    parser.add_argument(
        "--scrape-allow-private",
        action="store_true",
        help="Let the seeder refresh reach trackers on private addresses, for development and tests",
    )
    parser.add_argument(
        "--seeder-period-hours", type=float, help="Hours before a torrent's seeders are refreshed again"
    )
    parser.add_argument("--seeder-interval", type=float, help="Seconds between seeder refresh steps")
    parser.add_argument("--seeder-settle", type=float, help="Seconds the members taking part must stay the same")
    parser.add_argument("--release-push-seconds", type=float, help="Seconds new releases collect before they go out")
    parser.add_argument("--bootstrap-interval", type=float, help="Seconds between release bootstrap steps")
    parser.add_argument("--work-interval", type=float, help="Seconds between shared work steps")
    parser.add_argument("--rss-report-gap", type=float, help="Shortest gap in seconds between two RSS run reports")
    parser.add_argument("--ping-interval", type=float, help="Seconds between keepalive pings on a connection")
    parser.add_argument("--probe-interval", type=float, help="Seconds between checks for members due a probe")
    parser.add_argument(
        "--probe-min-seconds", type=float, help="Shortest gap in seconds between two probes of a member"
    )
    parser.add_argument(
        "--serve-interval", type=float, help="Seconds between steps that send who has questions and fetch messages"
    )
    parser.add_argument("--backup-interval", type=float, help="Seconds between settings backup steps")
    parser.add_argument(
        "--global-tracker",
        action="append",
        help="UDP tracker the global mesh announces to, in place of the public ones. Repeat for more",
    )
    parser.add_argument(
        "--global-allow-private",
        action="store_true",
        help="Accept global nodes and trackers on private addresses, for development and tests",
    )
    parser.add_argument(
        "--global-scale", type=float, help="Factor on every global mesh interval, below 1 for development and tests"
    )
    parser.add_argument("--coord-interval", type=float, help="Seconds between network coordinate steps")
    parser.add_argument(
        "--allow-private-addresses",
        action="store_true",
        help="Dial members and hand qBittorrent peers on loopback and LAN addresses, for local tests only",
    )
    parser.add_argument(
        "--private-links-max", type=int, help="Most links to private mesh members, in place of PRIVATE_LINKS_MAX"
    )
    parser.add_argument(
        "--pre-auth-seconds", type=float, help="Seconds an inbound connection has to name a mesh this node serves"
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if args.allow_private_addresses:
        addresses.allowPrivate = True
        logger.warning("Members on loopback and LAN addresses are dialled, since --allow-private-addresses is set")

    node = MeshNode(
        args.listen_port,
        args.public_host,
        trackers=[] if args.no_rendezvous else args.rendezvous_tracker,
        rendezvousInterval=args.rendezvous_interval,
        allowPrivateRendezvous=args.rendezvous_allow_private,
        listenEnabled=not args.no_listen,
        seederTrackers=args.seeder_tracker,
        allowPrivateScrape=args.scrape_allow_private,
        seederPeriodHours=args.seeder_period_hours,
        seederInterval=args.seeder_interval,
        seederSettleSeconds=args.seeder_settle,
        releasePushSeconds=args.release_push_seconds,
        bootstrapInterval=args.bootstrap_interval,
        workInterval=args.work_interval,
        rssReportGap=args.rss_report_gap,
        pingInterval=args.ping_interval,
        probeInterval=args.probe_interval,
        probeMinSeconds=args.probe_min_seconds,
        serveInterval=args.serve_interval,
        backupInterval=args.backup_interval,
        globalTrackers=args.global_tracker,
        globalAllowPrivate=args.global_allow_private,
        globalScale=args.global_scale,
        coordInterval=args.coord_interval,
        privateLinksMax=args.private_links_max,
        preAuthSeconds=args.pre_auth_seconds,
    )
    loop = asyncio.get_running_loop()
    for signalNumber in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(signalNumber, node.stopping.set)
        except NotImplementedError, RuntimeError:
            pass
    # The database may still be starting, so the first connection is retried. The network
    # check runs here too, so a dead namespace exits instead of waiting forever.
    while not node.stopping.is_set():
        try:
            await initDirectPool(POOL_SIZE, STATEMENT_TIMEOUT_SECONDS, "kinora-mesh")
            break
        except Exception as e:
            logger.warning(f"Waiting for the database. {type(e).__name__} {e}")
            await node.networkTick()
            await asyncio.sleep(5)
    try:
        if not node.stopping.is_set():
            await node.run()
    finally:
        await _closePool()
        logger.info("Mesh node stopped")
    return NETWORK_LOST_EXIT_CODE if node.networkLost else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
