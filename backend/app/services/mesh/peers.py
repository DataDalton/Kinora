"""
Peer intros and member download speed, for the invite meshes.

The profile picks the release first, and the mesh only adds sources for it. A member that
shares its have list publishes two kinds of record:
- peer.address, where its qBittorrent accepts peer connections, the VPN IP the mesh node
  published beside qBittorrent's listen port
- have, a short lived snapshot of the hashes it seeds and downloads now, in a few parts.
  Only hashes privacy allows in that mesh go in, and the node checks them again at the send
  boundary. A snapshot is republished while it holds and soon after it changes

When this instance downloads a torrent that members have or are downloading, and mesh peers
are on in their mesh, it asks qBittorrent to connect to them with addPeers:
- only for a torrent without the private flag whose release privacy allows in that mesh, so
  a private tracker's torrent never gets a peer from outside its swarm
- only members connected to the mesh lately, and not one whose last probe failed
- only members whose peer address is a globally routable IP address, so a record can never
  point qBittorrent at loopback, gluetun's control port or a host on the LAN
- every member while the torrent's connection cap leaves room, fastest first when it does
  not, by the rolling speed measured below, then the probe, then the ping time
- a member added to a torrent that sent nothing for SILENT_SECONDS since it was first added,
  or since it last sent data, is not added again to it
- members are only ever added. Nothing here bans a peer, and no friend is dropped to make room

Measurement. Each pass reads qBittorrent's peer list of the torrents downloading and matches
each peer by IP and port against the members' peer addresses. IP alone is never enough, since
many users share one VPN exit IP. A matched peer sending data updates that member's rolling
download speed. The mesh node adds the ping time over the mesh link and a small throughput
probe after a member's address changes, rate limited, see node. The measurements only order
which members are added first.

Each pass also samples the speed of every download in progress, and when one finishes, its
average speed and active time go out as a release.speed record, see convergence.

A download no have list names is asked about directly. The pass queues a who has question
for it and the node asks the members that serve, see serve, and their answers count as
candidates beside the have lists. The pass also reads the peer lists of the torrents members
download from this instance, for the fairness balance and the upload slots, see serve, and
runs seed help, see seedhelp.

With either toggle on invite_global, the pass also runs the global side after the invite one,
see globalpeers. Members always come first there, so global providers only fill the room the
members left.

Everything here does nothing while the mesh is off, and each choice is off until turned on.
"""

import datetime
import json
import logging
import time
from typing import Any, Dict, List, Optional, Set, Tuple

import asyncpg

from app.services.mesh import privacy, records, reports
from app.services.mesh.addresses import isPublicHost
from app.services.mesh.records import Record, RecordError
from app.core.clock import utcNowNaive

logger = logging.getLogger("kinora.mesh")

# A have snapshot is republished when it is this old even if nothing changed, and a changed
# one waits at least the gap after the previous snapshot.
HAVE_REFRESH_SECONDS = 1800
HAVE_MIN_GAP_SECONDS = 300

# Room left in a have part for the record envelope around the lists, in bytes.
HAVE_ENVELOPE_ROOM = 1024

# A peer address record is republished once it is this close to expiring.
PEER_ADDRESS_RENEW_DAYS = 7

# A member counts as reachable when the mesh node saw it within this many seconds.
ONLINE_SECONDS = 300

# A member added to a torrent that sends nothing for this long is not added to it again.
SILENT_SECONDS = 300

# Downloading torrents whose peer list is read per pass, and peers added to one torrent per pass.
MAX_TORRENTS_PER_PASS = 40
MAX_ADD_PER_TORRENT = 20

# Weight of a new sample in a member's rolling download speed.
SPEED_ALPHA = 0.3

# The longest gap between two speed samples of one download that still counts as active time.
SAMPLE_GAP_CAP_SECONDS = 180

# Intro rows of torrents no longer downloading, and finished download samples, are kept this long.
INTRO_KEEP_DAYS = 2
SAMPLES_KEEP_DAYS = 30

# The qBittorrent tag on metadata-only torrents the malware check adds. They are never listed.
METADATA_CHECK_TAG = "kinora-mesh-check"


def _utc(seconds: int) -> datetime.datetime:
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).replace(tzinfo=None)


def peerString(host: str, port: int) -> str:
    """An address as qBittorrent's addPeers takes it, with an IPv6 host in brackets."""
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def isInternal(torrent: Any) -> bool:
    """A torrent Kinora added for a mesh check, or one seed help re-added whose recheck has not passed."""
    from app.services.download_clients.qbittorrent import SEED_HELP_PENDING_TAG

    tags = torrent.tags or []
    return METADATA_CHECK_TAG in tags or SEED_HELP_PENDING_TAG in tags


def _state(torrent: Any) -> Optional[str]:
    from app.services.download_clients.base import TorrentState

    if isInternal(torrent):
        return None
    if torrent.state == TorrentState.SEEDING:
        return "seeding"
    if torrent.state == TorrentState.DOWNLOADING and (torrent.progress or 0) < 1:
        return "downloading"
    return None


def snapshot(torrents: List[Any]) -> Dict[str, str]:
    """The hashes this instance seeds or downloads now, each with its state."""
    found: Dict[str, str] = {}
    for torrent in torrents:
        infoHash = (torrent.hash or "").lower()
        state = _state(torrent)
        if state and records.isInfoHash(infoHash):
            found[infoHash] = state
    return found


async def _activeMeshes(conn: asyncpg.Connection, selfKey: Optional[str]) -> List[int]:
    from app.services.mesh.publish import _activeMeshes as active

    return await active(conn, selfKey)


# Publishing


def addressSharedIn(settings, overrides, meshId: int) -> bool:
    """Whether the qBittorrent address goes to a mesh, while the have list is shared there or members may download."""
    return reports.modeIn(settings, overrides, "have", meshId) or reports.modeIn(settings, overrides, "serve", meshId)


async def publishPeerAddress(
    conn: asyncpg.Connection, identity: Any, host: Optional[str], port: Optional[int], settings, overrides
) -> int:
    """
    Publish where qBittorrent accepts peers in each mesh that shares the have list or that may
    download from this instance, when missing, changed or expiring.
    """
    from app.services.mesh import membership

    if not host or not records._isHost(host) or not records._isPort(port) or identity is None:
        return 0
    renewBefore = utcNowNaive() + datetime.timedelta(days=PEER_ADDRESS_RENEW_DAYS)
    written = 0
    for meshId in await _activeMeshes(conn, identity.publicKey):
        if not addressSharedIn(settings, overrides, meshId):
            continue
        row = await conn.fetchrow(
            "SELECT host, port, expires_at FROM mesh_peer_addresses WHERE mesh_id = $1 AND author_key = $2",
            meshId,
            identity.publicKey,
        )
        if row and (row["host"], row["port"]) == (host, port) and row["expires_at"] > renewBefore:
            continue
        try:
            async with conn.transaction():
                await membership.writeRecord(conn, identity, meshId, "peer.address", {"host": host, "port": port})
                await membership.logActivity(
                    conn, meshId, "sent", f"Shared the qBittorrent address {peerString(host, port)}", "peer.address"
                )
            written += 1
        except RecordError as e:
            logger.warning(f"Could not share the qBittorrent address in mesh {meshId}. {e}")
    return written


def packHave(entries: List[Tuple[str, str]]) -> List[Tuple[List[str], List[str]]]:
    """Split (hash, state) entries into have parts that each fit the size and entry limits."""
    budget = records.HAVE_MAX_BYTES - HAVE_ENVELOPE_ROOM
    parts: List[Tuple[List[str], List[str]]] = []
    seeding: List[str] = []
    downloading: List[str] = []
    used = 0
    for infoHash, state in entries:
        cost = len(infoHash) + 3
        if (seeding or downloading) and (
            used + cost > budget or len(seeding) + len(downloading) >= records.HAVE_MAX_ENTRIES
        ):
            parts.append((seeding, downloading))
            seeding, downloading, used = [], [], 0
            if len(parts) >= records.HAVE_MAX_PARTS:
                return parts
        (downloading if state == "downloading" else seeding).append(infoHash)
        used += cost
    if seeding or downloading or not parts:
        parts.append((seeding, downloading))
    return parts[: records.HAVE_MAX_PARTS]


async def publishHave(
    conn: asyncpg.Connection,
    identity: Any,
    have: Dict[str, str],
    settings,
    overrides,
    policy,
    minGapSeconds: float = HAVE_MIN_GAP_SECONDS,
    refreshSeconds: float = HAVE_REFRESH_SECONDS,
) -> int:
    """
    Publish a new have snapshot in each mesh that shares the have list, with only the hashes
    privacy allows there. Downloads go first, so they stay listed when the parts run out.
    Returns the meshes written.
    """
    from app.services.mesh import membership

    if identity is None:
        return 0
    written = 0
    for meshId in await _activeMeshes(conn, identity.publicKey):
        if not reports.modeIn(settings, overrides, "have", meshId):
            continue
        allowed = await privacy.shareableHashes(conn, list(have), policy, meshId)
        entries = sorted(
            ((h, s) for h, s in have.items() if h in allowed), key=lambda e: (e[1] != "downloading", e[0])
        )
        parts = packHave(entries)
        listed = {(h, "seeding") for seeding, _downloading in parts for h in seeding}
        listed |= {(h, "downloading") for _seeding, downloading in parts for h in downloading}
        own = await conn.fetch(
            "SELECT info_hash, state, record_created_at FROM mesh_have WHERE mesh_id = $1 AND author_key = $2",
            meshId,
            identity.publicKey,
        )
        current = {(r["info_hash"], r["state"]) for r in own}
        newest = max((r["record_created_at"] for r in own), default=None)
        lastSnapshot = await conn.fetchval(
            "SELECT MAX(created_at) FROM mesh_records WHERE mesh_id = $1 AND author_key = $2 AND kind = 'have'",
            meshId,
            identity.publicKey,
        )
        age = (utcNowNaive() - lastSnapshot).total_seconds() if lastSnapshot else None
        if not listed and not current:
            continue
        if listed == current and newest is not None and age is not None and age < refreshSeconds:
            continue
        if age is not None and age < minGapSeconds:
            continue
        snap = int(time.time() * 1000)
        try:
            async with conn.transaction():
                for index, (seeding, downloading) in enumerate(parts):
                    body = {
                        "snap": snap,
                        "part": index,
                        "parts": len(parts),
                        "seeding": seeding,
                        "downloading": downloading,
                    }
                    await membership.writeRecord(conn, identity, meshId, "have", body)
                await membership.logActivity(
                    conn,
                    meshId,
                    "sent",
                    f"Shared the have list with {len(listed)} torrent(s) in {len(parts)} part(s)",
                    "have",
                )
            written += 1
        except RecordError as e:
            logger.warning(f"Could not share the have list in mesh {meshId}. {e}")
    return written


# Receiving


async def applyRecord(conn: asyncpg.Connection, meshId: int, record: Record) -> None:
    """Store a peer.address or have record that membership.storeRecord accepted, inside its transaction."""
    body = record.body
    created = _utc(record.created)
    expires = _utc(record.expires)
    if record.kind == "peer.address":
        await conn.execute(
            """
            INSERT INTO mesh_peer_addresses (mesh_id, author_key, host, port, record_created_at, record_seq, expires_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            ON CONFLICT (mesh_id, author_key) DO UPDATE SET
                host = EXCLUDED.host, port = EXCLUDED.port, record_created_at = EXCLUDED.record_created_at,
                record_seq = EXCLUDED.record_seq, expires_at = EXCLUDED.expires_at
            WHERE (mesh_peer_addresses.record_created_at, mesh_peer_addresses.record_seq)
                  < (EXCLUDED.record_created_at, EXCLUDED.record_seq)
            """,
            meshId,
            record.author,
            body["host"],
            body["port"],
            created,
            record.seq,
            expires,
        )
    elif record.kind == "have":
        newer = await conn.fetchval(
            "SELECT 1 FROM mesh_have WHERE mesh_id = $1 AND author_key = $2 AND snap > $3 LIMIT 1",
            meshId,
            record.author,
            body["snap"],
        )
        if newer:
            return
        # A newer snapshot replaces every row of the older ones, whichever part arrives first.
        await conn.execute(
            "DELETE FROM mesh_have WHERE mesh_id = $1 AND author_key = $2 AND snap < $3",
            meshId,
            record.author,
            body["snap"],
        )
        hashes = body["seeding"] + body["downloading"]
        if not hashes:
            return
        await conn.execute(
            """
            INSERT INTO mesh_have
                (mesh_id, author_key, info_hash, state, snap, part, record_created_at, record_seq, expires_at)
            SELECT $1, $2, e.h, e.s, $5, $6, $7, $8, $9 FROM unnest($3::text[], $4::text[]) AS e(h, s)
            ON CONFLICT (mesh_id, author_key, info_hash) DO UPDATE SET
                state = EXCLUDED.state, snap = EXCLUDED.snap, part = EXCLUDED.part,
                record_created_at = EXCLUDED.record_created_at, record_seq = EXCLUDED.record_seq,
                expires_at = EXCLUDED.expires_at
            WHERE mesh_have.snap <= EXCLUDED.snap
            """,
            meshId,
            record.author,
            hashes,
            ["seeding"] * len(body["seeding"]) + ["downloading"] * len(body["downloading"]),
            body["snap"],
            body["part"],
            created,
            record.seq,
            expires,
        )


async def _keyActiveElsewhere(conn: asyncpg.Connection, key: str) -> bool:
    return bool(
        await conn.fetchval("SELECT 1 FROM mesh_members WHERE public_key = $1 AND revoked_at IS NULL LIMIT 1", key)
    )


async def removeAuthor(conn: asyncpg.Connection, meshId: int, authorKey: str) -> None:
    """
    Delete what a member published about its torrents in a mesh, after a removal, a self-revoke
    or a forget request, and what this instance measured about it once no mesh holds it.
    """
    for table in ("mesh_have", "mesh_peer_addresses"):
        await conn.execute(f"DELETE FROM {table} WHERE mesh_id = $1 AND author_key = $2", meshId, authorKey)
    if not await _keyActiveElsewhere(conn, authorKey):
        await removeMeasurements(conn, authorKey)


async def removeMeasurements(conn: asyncpg.Connection, key: str) -> None:
    """Delete what this instance measured about a member key, its fairness record included."""
    from app.services.mesh import serve

    await conn.execute("DELETE FROM mesh_member_speed WHERE public_key = $1", key)
    await conn.execute("DELETE FROM mesh_peer_intros WHERE public_key = $1", key)
    await conn.execute("DELETE FROM mesh_link_state WHERE public_key = $1", key)
    await serve.removeMeasurements(conn, key)


async def removeExpired(conn: asyncpg.Connection) -> None:
    """Delete expired have rows and addresses, and measurements of keys no mesh holds any more."""
    from app.services.mesh import serve

    await serve.removeExpired(conn)
    for table in ("mesh_have", "mesh_peer_addresses"):
        await conn.execute(f"DELETE FROM {table} WHERE expires_at <= (NOW() AT TIME ZONE 'UTC')")
    for table in ("mesh_member_speed", "mesh_peer_intros"):
        await conn.execute(
            f"DELETE FROM {table} t WHERE NOT EXISTS "
            "(SELECT 1 FROM mesh_members mm WHERE mm.public_key = t.public_key AND mm.revoked_at IS NULL)"
        )
    await conn.execute(
        "DELETE FROM mesh_peer_intros WHERE added_at < (NOW() AT TIME ZONE 'UTC') - make_interval(days => $1)",
        INTRO_KEEP_DAYS,
    )
    await conn.execute(
        "DELETE FROM mesh_download_samples WHERE last_at < (NOW() AT TIME ZONE 'UTC') - make_interval(days => $1)",
        SAMPLES_KEEP_DAYS,
    )


def describe(record: Record, received: bool) -> Optional[str]:
    body = record.body
    if record.kind == "peer.address":
        where = peerString(body["host"], body["port"])
        return f"A member shared its qBittorrent address {where}" if received else None
    if record.kind == "have":
        count = len(body["seeding"]) + len(body["downloading"])
        return f"A member shared part {body['part'] + 1} of {body['parts']} of its have list, {count} torrent(s)"
    return None


# Measurement


async def memberAddresses(conn: asyncpg.Connection, selfKey: Optional[str]) -> Dict[Tuple[str, int], Set[str]]:
    """The peer address of every current member of a mesh this instance serves, as (host, port) to keys."""
    rows = await conn.fetch(
        """
        SELECT DISTINCT a.host, a.port, a.author_key FROM mesh_peer_addresses a
        JOIN meshes m ON m.id = a.mesh_id AND m.is_enabled
        JOIN mesh_members mm ON mm.mesh_id = a.mesh_id AND mm.public_key = a.author_key AND mm.revoked_at IS NULL
        WHERE a.expires_at > (NOW() AT TIME ZONE 'UTC') AND a.author_key IS DISTINCT FROM $1
          AND NOT EXISTS (SELECT 1 FROM mesh_join_requests j WHERE j.mesh_id = a.mesh_id)
        """,
        selfKey,
    )
    found: Dict[Tuple[str, int], Set[str]] = {}
    for row in rows:
        found.setdefault((row["host"].lower(), row["port"]), set()).add(row["author_key"])
    return found


def matchPeers(
    peers: Dict[str, Dict[str, Any]], addresses: Dict[Tuple[str, int], Set[str]]
) -> Dict[str, Dict[str, Any]]:
    """The members among a torrent's peers, matched by IP and port together, with what each sends."""
    matched: Dict[str, Dict[str, Any]] = {}
    for entry in peers.values():
        if not isinstance(entry, dict):
            continue
        host = str(entry.get("ip") or "").lower().strip("[]")
        try:
            port = int(entry.get("port") or 0)
        except TypeError, ValueError:
            continue
        for key in addresses.get((host, port), ()):
            matched[key] = {
                "dl_speed": int(entry.get("dl_speed") or 0),
                "downloaded": int(entry.get("downloaded") or 0),
            }
    return matched


async def _recordSpeeds(conn: asyncpg.Connection, speeds: Dict[str, List[int]]) -> None:
    """Fold each member's sending peers into its rolling download speed."""
    for key, samples in speeds.items():
        sample = float(sum(samples))
        await conn.execute(
            """
            INSERT INTO mesh_member_speed (public_key, down_bps, down_samples, down_at) VALUES ($1, $2, 1, (NOW() AT TIME ZONE 'UTC'))
            ON CONFLICT (public_key) DO UPDATE SET
                down_bps = CASE WHEN mesh_member_speed.down_bps IS NULL THEN EXCLUDED.down_bps
                                ELSE mesh_member_speed.down_bps * (1 - $3::float8) + EXCLUDED.down_bps * $3::float8 END,
                down_samples = mesh_member_speed.down_samples + 1, down_at = (NOW() AT TIME ZONE 'UTC')
            """,
            key,
            sample,
            SPEED_ALPHA,
        )


async def _sampleDownloads(conn: asyncpg.Connection, torrents: List[Any]) -> List[Tuple[str, float, float]]:
    """
    Add this pass's speed of every download in progress to its samples, and return the
    downloads that finished since, each with its average speed and active seconds.
    """
    from app.services.download_clients.base import TorrentState

    active = [
        t
        for t in torrents
        if t.state == TorrentState.DOWNLOADING
        and (t.progress or 0) < 1
        and (t.download_speed or 0) > 0
        and not isInternal(t)
        and records.isInfoHash((t.hash or "").lower())
    ]
    speeds = {t.hash.lower(): float(t.download_speed) for t in active}
    if speeds:
        await conn.execute(
            """
            INSERT INTO mesh_download_samples (info_hash, active_seconds, speed_sum, samples)
            SELECT e.h, 0, e.s, 1 FROM unnest($1::text[], $2::float8[]) AS e(h, s)
            ON CONFLICT (info_hash) DO UPDATE SET
                active_seconds = mesh_download_samples.active_seconds
                    + LEAST(EXTRACT(EPOCH FROM ((NOW() AT TIME ZONE 'UTC') - mesh_download_samples.last_at)), $3),
                speed_sum = mesh_download_samples.speed_sum + EXCLUDED.speed_sum,
                samples = mesh_download_samples.samples + 1, last_at = (NOW() AT TIME ZONE 'UTC')
            WHERE mesh_download_samples.finished_at IS NULL
            """,
            list(speeds),
            list(speeds.values()),
            float(SAMPLE_GAP_CAP_SECONDS),
        )
    # Only downloads with an open sample can finish, so only those of the complete torrents
    # are sent, however many torrents seed.
    open_ = {
        r["info_hash"]
        for r in await conn.fetch(
            "SELECT info_hash FROM mesh_download_samples WHERE finished_at IS NULL AND samples > 0"
        )
    }
    done = [
        t.hash.lower()
        for t in torrents
        if (t.progress or 0) >= 1 and records.isInfoHash((t.hash or "").lower()) and t.hash.lower() in open_
    ]
    if not done:
        return []
    rows = await conn.fetch(
        """
        UPDATE mesh_download_samples SET finished_at = (NOW() AT TIME ZONE 'UTC')
        WHERE info_hash = ANY($1::text[]) AND finished_at IS NULL AND samples > 0
        RETURNING info_hash, speed_sum / samples AS speed, active_seconds
        """,
        done,
    )
    sizes = {t.hash.lower(): t.size or 0 for t in torrents}
    finished = []
    for row in rows:
        speed = float(row["speed"])
        seconds = float(row["active_seconds"])
        # A download that finished within one pass has no measured time, so the size gives it.
        if seconds < 1 and speed > 0 and sizes.get(row["info_hash"]):
            seconds = sizes[row["info_hash"]] / speed
        finished.append((row["info_hash"], speed, seconds))
    return finished


async def _trackIntros(conn: asyncpg.Connection, matchedByHash: Dict[str, Dict[str, Dict[str, Any]]]) -> None:
    """
    Note which added members sent data to each torrent, and mark the ones silent too long, for
    every torrent of the pass in two statements.
    """
    if not matchedByHash:
        return
    pairs = [
        (infoHash, key)
        for infoHash, matched in matchedByHash.items()
        for key, peer in matched.items()
        if peer["dl_speed"] > 0
    ]
    sendingHashes = [h for h, _k in pairs]
    sendingKeys = [k for _h, k in pairs]
    if pairs:
        await conn.execute(
            """
            UPDATE mesh_peer_intros i SET last_sent_at = (NOW() AT TIME ZONE 'UTC'), silent = FALSE
            FROM unnest($1::text[], $2::text[]) AS e(h, k)
            WHERE i.info_hash = e.h AND i.public_key = e.k
            """,
            sendingHashes,
            sendingKeys,
        )
    await conn.execute(
        """
        UPDATE mesh_peer_intros i SET silent = TRUE
        WHERE i.info_hash = ANY($1::text[]) AND NOT i.silent
          AND NOT EXISTS (
              SELECT 1 FROM unnest($2::text[], $3::text[]) AS e(h, k) WHERE e.h = i.info_hash AND e.k = i.public_key
          )
          AND COALESCE(i.last_sent_at, i.added_at) < (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $4)
        """,
        sorted(matchedByHash),
        sendingHashes,
        sendingKeys,
        float(SILENT_SECONDS),
    )


# Peer intros


def speedOrder(speed: Optional[Dict[str, Any]], key: str) -> Tuple[float, float, float, str]:
    """Sort key putting the fastest member first, by rolling speed, then probe, then the lowest ping."""
    speed = speed or {}
    ping = speed.get("ping_ms")
    return (
        -(speed.get("down_bps") or 0.0),
        -(speed.get("probe_bps") or 0.0),
        ping if ping is not None else float("inf"),
        key,
    )


async def _candidates(
    conn: asyncpg.Connection, hashes: List[str], meshIds: List[int], selfKey: str
) -> Dict[str, List[Dict[str, Any]]]:
    """
    Per downloading hash, the members in meshes using mesh peers that have it by their have
    list or by a recent answer to a who has question, with their peer address.
    """
    from app.services.mesh import serve

    if not hashes or not meshIds:
        return {}
    rows = await conn.fetch(
        """
        WITH sources AS (
            SELECT h.mesh_id, h.author_key, h.info_hash FROM mesh_have h
            WHERE h.info_hash = ANY($1::text[]) AND h.mesh_id = ANY($2::int[]) AND h.author_key <> $3
              AND h.expires_at > (NOW() AT TIME ZONE 'UTC')
            UNION
            SELECT w.mesh_id, w.public_key, w.info_hash FROM mesh_who_has_answers w
            WHERE w.info_hash = ANY($1::text[]) AND w.mesh_id = ANY($2::int[]) AND w.public_key <> $3
              AND w.state IN ('seeding', 'downloading') AND w.answered_at > (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $5)
        )
        SELECT DISTINCT ON (h.info_hash, h.author_key)
               h.info_hash, h.author_key, h.mesh_id, a.host, a.port,
               (mm.last_seen_at > (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $4)) AS online,
               s.down_bps, s.probe_bps, s.ping_ms,
               (s.probe_error IS NOT NULL AND s.probe_host IS NOT DISTINCT FROM mm.host
                AND s.probe_port IS NOT DISTINCT FROM mm.port) AS probe_failed
        FROM sources h
        JOIN mesh_peer_addresses a ON a.mesh_id = h.mesh_id AND a.author_key = h.author_key AND a.expires_at > (NOW() AT TIME ZONE 'UTC')
        JOIN mesh_members mm ON mm.mesh_id = h.mesh_id AND mm.public_key = h.author_key AND mm.revoked_at IS NULL
        JOIN meshes m ON m.id = h.mesh_id AND m.is_enabled
        LEFT JOIN mesh_member_speed s ON s.public_key = h.author_key
        ORDER BY h.info_hash, h.author_key, (mm.last_seen_at > (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $4)) DESC, h.mesh_id
        """,
        hashes,
        meshIds,
        selfKey,
        float(ONLINE_SECONDS),
        float(serve.ANSWER_FRESH_SECONDS),
    )
    found: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        found.setdefault(row["info_hash"], []).append(dict(row))
    return found


def _room(properties: Dict[str, Any], prefs: Dict[str, Any], wanted: int) -> int:
    """How many more peers the torrent's connection cap leaves room for."""
    limit = properties.get("nb_connections_limit")
    if not isinstance(limit, int) or limit <= 0:
        limit = prefs.get("max_connec_per_torrent")
    connected = properties.get("nb_connections") or 0
    if not isinstance(limit, int) or limit <= 0:
        return min(wanted, MAX_ADD_PER_TORRENT)
    return max(0, min(limit - int(connected), wanted, MAX_ADD_PER_TORRENT))


async def introducePeers(
    conn: asyncpg.Connection,
    client: Any,
    downloading: List[str],
    peerLists: Dict[str, Dict[str, Dict[str, Any]]],
    addresses: Dict[Tuple[str, int], Set[str]],
    settings,
    overrides,
    policy,
    selfKey: str,
    fetchEntries: Optional[List[Tuple[int, str, str]]] = None,
) -> Dict[str, List[str]]:
    """
    Add the members that have each downloading torrent as its peers. Returns the keys added per
    hash. fetchEntries collects each (mesh, member, hash) the torrent gets data from or was just
    introduced to, for the fetch messages.
    """
    meshIds = [m for m in await _activeMeshes(conn, selfKey) if reports.modeIn(settings, overrides, "peers", m)]
    candidates = await _candidates(conn, downloading, meshIds, selfKey)
    if not candidates:
        return {}
    # The sharing check and the intro rows are read once for every torrent of the pass.
    hashesByMesh: Dict[int, List[str]] = {}
    for infoHash, members in candidates.items():
        for meshId in {c["mesh_id"] for c in members}:
            hashesByMesh.setdefault(meshId, []).append(infoHash)
    shareable = {
        meshId: await privacy.shareableHashes(conn, hashes, policy, meshId) for meshId, hashes in hashesByMesh.items()
    }
    introRows: Dict[str, Dict[str, Any]] = {}
    for r in await conn.fetch(
        "SELECT info_hash, public_key, silent FROM mesh_peer_intros WHERE info_hash = ANY($1::text[])",
        sorted(candidates),
    ):
        introRows.setdefault(r["info_hash"], {})[r["public_key"]] = r
    prefs: Optional[Dict[str, Any]] = None
    added: Dict[str, List[str]] = {}
    for infoHash, members in candidates.items():
        members = [
            c
            for c in members
            if infoHash in shareable.get(c["mesh_id"], ()) and isPublicHost(str(c["host"] or "").lower())
        ]
        if not members:
            continue
        intros = introRows.get(infoHash, {})
        connected = matchPeers(peerLists.get(infoHash, {}), addresses)
        if fetchEntries is not None:
            fetchEntries.extend(
                (c["mesh_id"], c["author_key"], infoHash)
                for c in members
                if (connected.get(c["author_key"]) or {}).get("dl_speed", 0) > 0
            )
        wanted = [
            c
            for c in members
            if c["online"]
            and not c["probe_failed"]
            and c["author_key"] not in connected
            and not (intros.get(c["author_key"]) or {}).get("silent")
        ]
        if not wanted:
            continue
        try:
            properties = await client.get_torrent_properties(infoHash)
        except Exception as e:
            logger.info(f"Could not read the properties of torrent {infoHash[:8]}. {e}")
            continue
        # Tracker rules. A private torrent never gets a peer from outside its swarm, and a
        # torrent whose flag is not known yet waits for its metadata.
        if properties.get("is_private") is not False:
            if properties.get("is_private") is True:
                await privacy.markPrivateTorrent(conn, infoHash)
            continue
        if prefs is None:
            try:
                prefs = await client.get_preferences()
            except Exception:
                prefs = {}
        wanted.sort(key=lambda c: speedOrder(c, c["author_key"]))
        room = _room(properties, prefs, len(wanted))
        chosen = wanted[:room]
        if not chosen:
            continue
        try:
            await client.add_peers(infoHash, [peerString(c["host"], c["port"]) for c in chosen])
        except Exception as e:
            logger.info(f"Could not add mesh peers to torrent {infoHash[:8]}. {e}")
            continue
        added[infoHash] = [c["author_key"] for c in chosen]
        if fetchEntries is not None:
            fetchEntries.extend((c["mesh_id"], c["author_key"], infoHash) for c in chosen)
    if added:
        pairs = [(infoHash, key) for infoHash, keys in added.items() for key in keys]
        await conn.execute(
            """
            INSERT INTO mesh_peer_intros (info_hash, public_key, added_at)
            SELECT e.h, e.k, (NOW() AT TIME ZONE 'UTC') FROM unnest($1::text[], $2::text[]) AS e(h, k)
            ON CONFLICT (info_hash, public_key) DO NOTHING
            """,
            [h for h, _k in pairs],
            [k for _h, k in pairs],
        )
    return added


async def askMembers(
    conn: asyncpg.Connection,
    client: Any,
    downloading: List[str],
    settings,
    overrides,
    policy,
    selfKey: str,
) -> int:
    """
    Queue a who has question for each download no member's have list or recent answer names,
    in each mesh using mesh peers, for torrents without the private flag that privacy allows
    there. Returns the questions added.
    """
    from app.services.mesh import serve

    meshIds = [m for m in await _activeMeshes(conn, selfKey) if reports.modeIn(settings, overrides, "peers", m)]
    wanted: Dict[int, List[str]] = {}
    privateKnown: Dict[str, Optional[bool]] = {}
    asked = 0
    for meshId in meshIds:
        allowed = sorted(await privacy.shareableHashes(conn, downloading, policy, meshId))
        if not allowed:
            continue
        listed = {
            r["info_hash"]
            for r in await conn.fetch(
                "SELECT DISTINCT info_hash FROM mesh_have WHERE mesh_id = $1 AND info_hash = ANY($2::text[]) "
                "AND author_key <> $3 AND expires_at > (NOW() AT TIME ZONE 'UTC')",
                meshId,
                allowed,
                selfKey,
            )
        }
        listed |= await serve.answeredRecently(conn, meshId, allowed)
        for infoHash in allowed:
            if infoHash in listed:
                continue
            if infoHash not in privateKnown:
                if asked >= serve.MAX_QUERIES_PER_PASS:
                    break
                asked += 1
                try:
                    privateKnown[infoHash] = (await client.get_torrent_properties(infoHash)).get("is_private")
                except Exception:
                    privateKnown[infoHash] = None
                if privateKnown[infoHash] is True:
                    await privacy.markPrivateTorrent(conn, infoHash)
            if privateKnown[infoHash] is False:
                wanted.setdefault(meshId, []).append(infoHash)
    return await serve.queueQueries(conn, wanted, downloading)


# One pass


async def _servingRecordLive(conn: asyncpg.Connection, selfKey: Optional[str]) -> bool:
    """Whether this instance's newest peer.serve record in some mesh still says it serves."""
    if not selfKey:
        return False
    return bool(
        await conn.fetchval(
            """
            SELECT 1 FROM (
                SELECT DISTINCT ON (mesh_id) payload FROM mesh_records
                WHERE author_key = $1 AND kind = 'peer.serve' AND expires_at > (NOW() AT TIME ZONE 'UTC')
                ORDER BY mesh_id, created_at DESC, seq DESC
            ) newest WHERE (payload::jsonb -> 'body' ->> 'serving')::boolean LIMIT 1
            """,
            selfKey,
        )
    )


async def _windDown(conn: asyncpg.Connection, client: Any, settings, overrides) -> Dict[str, Any]:
    """
    Undo what serving members changed once it is off or the mesh is off. Raised upload values
    are restored, the own torrent snapshot is cleared, and seed help pauses what it seeds and
    keeps guarding its torrents. Nothing new starts.
    """
    from app.services.download_clients.qbittorrent import SEED_HELP_TAG
    from app.services.mesh import globalpeers, seedhelp, serve

    done: Dict[str, Any] = {}
    if await serve.hasRaises(conn):
        done["restored"] = await serve.restoreRaises(conn, client)
    done["global"] = await globalpeers.windDown(conn, client)
    await serve.clearOwnTorrents(conn)
    await conn.execute("DELETE FROM mesh_live_transfers")
    if await seedhelp.hasRows(conn):
        # Every torrent seed help still guards carries its tag, so only those are listed.
        torrents = await client.get_torrents(tag=SEED_HELP_TAG)
        done["seed_help"] = await seedhelp.runPass(
            conn, client, torrents, {**settings, "enabled": False}, overrides, None
        )
    return done


async def runOnce(conn: asyncpg.Connection, client: Any, identity: Any = None) -> Dict[str, Any]:
    """
    One pass of the peers task. It publishes the qBittorrent address, the have list and the
    serving choice, measures the members' speeds and the fairness balance, asks members who has
    a download, adds members as peers, raises upload slots for members downloading from this
    instance, runs seed help, and shares the speed of finished downloads.
    """
    settings = await reports.featureSettings(conn)
    overrides = await reports.kindOverrides(conn) if settings.get("enabled") else {}
    if not settings.get("enabled"):
        await _windDown(conn, client, settings, overrides)
        return {"status": "off"}
    haveOn = reports.modeAnywhere(settings, overrides, "have")
    peersOn = reports.modeAnywhere(settings, overrides, "peers")
    speedOn = reports.shareSwitchAnywhere(settings, overrides, "release.speed")
    serveOn = reports.modeAnywhere(settings, overrides, "serve")
    selfKey = settings.get("public_key")
    stopToSend = not serveOn and await _servingRecordLive(conn, selfKey)
    if not selfKey or not (haveOn or peersOn or speedOn or serveOn or stopToSend):
        await _windDown(conn, client, settings, overrides)
        return {"status": "idle"}
    if identity is None:
        from app.services.mesh.identity import loadIdentity

        identity = await loadIdentity(create=False, conn=conn)
    if identity is None or identity.publicKey != selfKey:
        return {"status": "no identity"}

    from app.services.download_clients.base import TorrentState
    from app.services.mesh import seedhelp, serve

    result: Dict[str, Any] = {"status": "ok", "address": 0, "have": 0, "added": {}, "speeds": 0}
    result["serve"] = await serve.publishServe(conn, identity, settings, overrides)
    if not (haveOn or peersOn or speedOn or serveOn):
        result.update(await _windDown(conn, client, settings, overrides))
        result["status"] = "idle"
        return result

    torrents = await client.get_torrents()
    policy = await privacy.sharingPolicy(conn)

    if serveOn:
        await serve.writeOwnTorrents(conn, torrents)
    else:
        await serve.clearOwnTorrents(conn)

    if haveOn or serveOn:
        host = await conn.fetchval("SELECT node_host FROM mesh_settings WHERE id = 1")
        try:
            prefs = await client.get_preferences()
        except Exception:
            prefs = {}
        port = prefs.get("listen_port") if isinstance(prefs, dict) else None
        result["address"] = await publishPeerAddress(conn, identity, host, port, settings, overrides)
    if haveOn:
        result["have"] = await publishHave(conn, identity, snapshot(torrents), settings, overrides, policy)

    downloading = [
        t
        for t in torrents
        if t.state == TorrentState.DOWNLOADING
        and (t.progress or 0) < 1
        and not isInternal(t)
        and records.isInfoHash((t.hash or "").lower())
    ]
    downloading.sort(key=lambda t: -(t.download_speed or 0))
    downloading = downloading[:MAX_TORRENTS_PER_PASS]
    downloadingHashes = {t.hash.lower() for t in downloading}
    # Torrents members may be downloading from this instance, read for fairness and slots.
    fetchedFrom = {
        r["info_hash"]
        for r in await conn.fetch(
            "SELECT DISTINCT info_hash FROM mesh_fetch_in WHERE received_at > (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $1)",
            float(serve.FETCH_IN_FRESH_SECONDS),
        )
    }
    uploading = [
        t
        for t in torrents
        if records.isInfoHash((t.hash or "").lower())
        and t.hash.lower() not in downloadingHashes
        and not isInternal(t)
        and ((t.upload_speed or 0) > 0 or t.hash.lower() in fetchedFrom)
    ]
    uploading.sort(key=lambda t: -(t.upload_speed or 0))
    uploading = uploading[:MAX_TORRENTS_PER_PASS]
    addresses = await memberAddresses(conn, selfKey)
    peerLists: Dict[str, Dict[str, Dict[str, Any]]] = {}
    transfers: Dict[str, Dict[str, Dict[str, int]]] = {}
    speeds: Dict[str, List[int]] = {}
    matchedByHash: Dict[str, Dict[str, Dict[str, Any]]] = {}
    if addresses:
        for torrent in downloading + uploading:
            infoHash = torrent.hash.lower()
            try:
                peerLists[infoHash] = await client.get_torrent_peers(torrent.hash)
            except Exception as e:
                logger.info(f"Could not read the peers of torrent {infoHash[:8]}. {e}")
                continue
            transfers[infoHash] = serve.matchTransfers(peerLists[infoHash], addresses)
            if infoHash not in downloadingHashes:
                continue
            matched = matchPeers(peerLists[infoHash], addresses)
            for key, peer in matched.items():
                if peer["dl_speed"] > 0:
                    speeds.setdefault(key, []).append(peer["dl_speed"])
            matchedByHash[infoHash] = matched
        await _trackIntros(conn, matchedByHash)
        await _recordSpeeds(conn, speeds)
    result["measured"] = sorted(speeds)
    result["fairness"] = await serve.recordFairness(conn, {h: m for h, m in transfers.items() if m})

    if peersOn:
        result["asked"] = await askMembers(
            conn, client, [t.hash.lower() for t in downloading], settings, overrides, policy, selfKey
        )
    else:
        await conn.execute("DELETE FROM mesh_who_has_queries")
    if peersOn and addresses:
        fetchEntries: List[Tuple[int, str, str]] = []
        result["added"] = await introducePeers(
            conn,
            client,
            [t.hash.lower() for t in downloading],
            peerLists,
            addresses,
            settings,
            overrides,
            policy,
            selfKey,
            fetchEntries,
        )
        await serve.noteFetchOut(conn, fetchEntries)

    byHash = {t.hash.lower(): t for t in torrents}
    from app.services.mesh import globalpeers

    # The global side runs before the invite raise, so a limit held for strangers is back in
    # place before the raise reads the torrent's limit.
    result["global"] = await globalpeers.runPass(
        conn,
        client,
        torrents,
        [t.hash.lower() for t in downloading],
        peerLists,
        settings,
        policy,
        result["added"],
        await globalpeers.inviteDownloads(conn),
    )
    if serveOn:
        needed = await serve.servingNeeds(conn, transfers, settings, overrides, policy, selfKey)
        if needed or await serve.hasRaises(conn):
            result["raise"] = await serve.applyRaises(conn, client, needed, byHash)
    elif await serve.hasRaises(conn):
        result["raise"] = {"restored": await serve.restoreRaises(conn, client, byHash)}

    if reports.modeAnywhere(settings, overrides, "seedhelp") or await seedhelp.hasRows(conn):
        result["seed_help"] = await seedhelp.runPass(conn, client, torrents, settings, overrides, selfKey)

    from app.services.mesh import convergence

    for infoHash, speed, seconds in await _sampleDownloads(conn, torrents):
        if speedOn:
            result["speeds"] += await convergence.publishSpeed(conn, identity, infoHash, speed, seconds)
    return result


async def memberHashes(conn: asyncpg.Connection, hashes: List[str]) -> Set[str]:
    """
    The hashes a current member seeds or downloads now, by its have list or a recent answer, in
    meshes using mesh peers. Equal-score releases among these win the tie. Empty while the mesh
    or mesh peers are off.
    """
    from app.services.mesh import serve

    hashes = sorted({h.lower() for h in hashes if records.isInfoHash((h or "").lower())})
    if not hashes:
        return set()
    settings = await reports.featureSettings(conn)
    overrides = await reports.kindOverrides(conn)
    selfKey = settings.get("public_key")
    meshIds = [m for m in await _activeMeshes(conn, selfKey) if reports.modeIn(settings, overrides, "peers", m)]
    if not meshIds:
        return set()
    rows = await conn.fetch(
        """
        SELECT h.info_hash FROM mesh_have h
        JOIN mesh_members mm ON mm.mesh_id = h.mesh_id AND mm.public_key = h.author_key AND mm.revoked_at IS NULL
        WHERE h.info_hash = ANY($1::text[]) AND h.mesh_id = ANY($2::int[]) AND h.author_key IS DISTINCT FROM $3
          AND h.expires_at > (NOW() AT TIME ZONE 'UTC')
        UNION
        SELECT w.info_hash FROM mesh_who_has_answers w
        JOIN mesh_members mm ON mm.mesh_id = w.mesh_id AND mm.public_key = w.public_key AND mm.revoked_at IS NULL
        WHERE w.info_hash = ANY($1::text[]) AND w.mesh_id = ANY($2::int[]) AND w.public_key IS DISTINCT FROM $3
          AND w.state IN ('seeding', 'downloading') AND w.answered_at > (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $4)
        """,
        hashes,
        meshIds,
        selfKey,
        float(serve.ANSWER_FRESH_SECONDS),
    )
    return {r["info_hash"] for r in rows}


# Mesh node measurements


async def notePing(conn: asyncpg.Connection, key: str, milliseconds: float) -> None:
    """
    Keep a member's ping time. Only a member with a current peer address is ever added as a
    peer, so only its ping is kept, and a member that asked to be forgotten has none.
    """
    await conn.execute(
        """
        INSERT INTO mesh_member_speed (public_key, ping_ms, ping_at)
        SELECT $1::text, $2::float8, (NOW() AT TIME ZONE 'UTC') WHERE EXISTS (
            SELECT 1 FROM mesh_peer_addresses WHERE author_key = $1::text AND expires_at > (NOW() AT TIME ZONE 'UTC')
        )
        ON CONFLICT (public_key) DO UPDATE SET ping_ms = EXCLUDED.ping_ms, ping_at = (NOW() AT TIME ZONE 'UTC')
        """,
        key,
        float(milliseconds),
    )


async def noteProbe(
    conn: asyncpg.Connection,
    key: str,
    bytesPerSecond: Optional[float],
    host: Optional[str],
    port: Optional[int],
    error: Optional[str],
) -> None:
    await conn.execute(
        """
        INSERT INTO mesh_member_speed (public_key, probe_bps, probe_at, probe_host, probe_port, probe_error)
        VALUES ($1, $2, (NOW() AT TIME ZONE 'UTC'), $3, $4, $5)
        ON CONFLICT (public_key) DO UPDATE SET
            probe_bps = COALESCE(EXCLUDED.probe_bps, mesh_member_speed.probe_bps), probe_at = (NOW() AT TIME ZONE 'UTC'),
            probe_host = EXCLUDED.probe_host, probe_port = EXCLUDED.probe_port, probe_error = EXCLUDED.probe_error
        """,
        key,
        bytesPerSecond,
        host,
        port,
        (error or None) and error[:200],
    )


async def probeStates(
    conn: asyncpg.Connection, members: List[Tuple[int, str]]
) -> Dict[Tuple[int, str], Dict[str, Any]]:
    """Each member's mesh address, whether it published a peer address, and its last probe, by mesh and key."""
    rows = await conn.fetch(
        """
        SELECT mm.mesh_id, mm.public_key, mm.host, mm.port, s.probe_at, s.probe_host, s.probe_port, s.probe_error,
               EXISTS (SELECT 1 FROM mesh_peer_addresses a WHERE a.mesh_id = mm.mesh_id AND a.author_key = mm.public_key
                       AND a.expires_at > (NOW() AT TIME ZONE 'UTC')) AS capable
        FROM unnest($1::int[], $2::text[]) AS wanted(mesh_id, public_key)
        JOIN mesh_members mm ON mm.mesh_id = wanted.mesh_id AND mm.public_key = wanted.public_key
        LEFT JOIN mesh_member_speed s ON s.public_key = mm.public_key
        WHERE mm.revoked_at IS NULL
        """,
        [m for m, _key in members],
        [key for _m, key in members],
    )
    return {(r["mesh_id"], r["public_key"]): dict(r) for r in rows}


async def memberSpeeds(conn: asyncpg.Connection, keys: List[str]) -> Dict[str, Dict[str, Any]]:
    """What this instance measured about each member, for the mesh detail panel."""
    if not keys:
        return {}
    rows = await conn.fetch(
        "SELECT public_key, down_bps, down_at, ping_ms, ping_at, probe_bps, probe_at, probe_error "
        "FROM mesh_member_speed WHERE public_key = ANY($1::text[])",
        keys,
    )
    return {r["public_key"]: {k: r[k] for k in r.keys() if k != "public_key"} for r in rows}


async def preview(
    conn: asyncpg.Connection, settings, overrides, policy, selfKey: Optional[str], meshIds: List[int]
) -> Dict[str, Any]:
    """Counts of this instance's peer, confirmation and speed records for the preview card."""
    from app.services.mesh import facts

    def shareOn(kind: str) -> bool:
        if kind in reports.MODES:
            if meshIds:
                return any(reports.modeIn(settings, overrides, kind, m) for m in meshIds)
            return reports.modeAnywhere(settings, overrides, kind)
        if meshIds:
            return any(reports.shareSwitchIn(settings, overrides, kind, m) for m in meshIds)
        return reports.shareSwitchAnywhere(settings, overrides, kind)

    counts: Dict[str, Dict[str, int]] = {
        kind: {"records": 0, "kept": 0} for kind in ("have", "peer.address", "release.confirm", "release.speed")
    }
    haveEntries = 0
    rows = (
        await conn.fetch(
            "SELECT mesh_id, kind, payload FROM mesh_records WHERE author_key = $1 AND expires_at > (NOW() AT TIME ZONE 'UTC') "
            "AND kind = ANY($2::text[]) AND mesh_id = ANY($3::int[])",
            selfKey,
            list(counts),
            meshIds,
        )
        if selfKey and meshIds
        else []
    )
    bodies = [json.loads(row["payload"]).get("body") or {} for row in rows]
    releases = await privacy.outgoingReleases(conn, [body.get("info_hash") for body in bodies])
    # The hashes of every have bundle are checked together, once per mesh.
    named: Dict[int, List[str]] = {}
    for row in rows:
        if row["kind"] == "have":
            named.setdefault(row["mesh_id"], []).extend(facts.bundleHashes(row["payload"]))
    shareable = {m: await privacy.shareableHashes(conn, hashes, policy, m) for m, hashes in named.items()}
    for row, body in zip(rows, bodies):
        kind, meshId = row["kind"], row["mesh_id"]
        if kind in records.PEER_KINDS:
            if kind == "peer.address":
                allowed = addressSharedIn(settings, overrides, meshId)
            else:
                allowed = reports.modeIn(settings, overrides, "have", meshId)
            if allowed and kind == "have":
                hashes = facts.bundleHashes(row["payload"])
                allowed = set(hashes) <= shareable[meshId]
                haveEntries += len(hashes) if allowed else 0
        else:
            allowed = reports.shareSwitchIn(settings, overrides, kind, meshId) and privacy.releaseSharesIn(
                releases, body.get("info_hash"), policy, meshId
            )
        counts[kind]["records" if allowed else "kept"] += 1
    received = await conn.fetchrow(
        """
        SELECT (SELECT COUNT(*) FROM mesh_release_confirmations WHERE author_key IS DISTINCT FROM $1) AS confirmations,
               (SELECT COUNT(*) FROM mesh_release_speeds WHERE author_key IS DISTINCT FROM $1) AS speeds,
               (SELECT COUNT(DISTINCT author_key) FROM mesh_have WHERE author_key IS DISTINCT FROM $1) AS have_members,
               (SELECT COUNT(*) FROM mesh_have WHERE author_key IS DISTINCT FROM $1) AS have_entries
        """,
        selfKey,
    )
    logged = await conn.fetch(
        "SELECT kind, COUNT(*) AS n FROM mesh_activity WHERE event = 'sent' AND kind = ANY($1::text[]) GROUP BY kind",
        list(counts),
    )
    sent = {r["kind"]: r["n"] for r in logged}
    return {
        "have": {
            "share": shareOn("have"),
            "mode": settings.get("have_mode") or "invite",
            "records": counts["have"]["records"],
            "entries": haveEntries,
            "kept": counts["have"]["kept"],
            "address": counts["peer.address"]["records"] > 0,
            "received_members": received["have_members"],
            "received_entries": received["have_entries"],
            "sent": sent.get("have", 0),
        },
        "peers": {"use": shareOn("peers"), "mode": settings.get("peers_mode") or "invite_global"},
        "confirmations": {
            "share": shareOn("release.confirm"),
            "global_share": bool(settings.get("share_confirmations")),
            "records": counts["release.confirm"]["records"],
            "kept": counts["release.confirm"]["kept"],
            "received": received["confirmations"],
            "sent": sent.get("release.confirm", 0),
        },
        "speeds": {
            "share": shareOn("release.speed"),
            "global_share": bool(settings.get("share_speed")),
            "records": counts["release.speed"]["records"],
            "kept": counts["release.speed"]["kept"],
            "received": received["speeds"],
            "sent": sent.get("release.speed", 0),
        },
    }
