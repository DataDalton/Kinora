"""
Writing this instance's safety reports to its meshes.

Every report goes through publishRecord, which writes nothing unless the mesh is on, and
writes in a mesh only when the feature shares there, by that mesh's own choice or else the
global share switch. It checks the sharing rules first, for each mesh:
- a malware or dead report needs a release that privacy.outgoingRelease allows, so a torrent
  known only from a private source is never reported
- an indexer status report needs a built-in indexer that shares, never a custom one
The mesh node checks the torrent reports again right before sending them.

The reports come from three places:
- reportMalware, called when the validator fails a torrent for executable files
- noteStalledTorrents, called by the seeding rules each cycle, which asks the mesh node to
  scrape a torrent that has stalled with no peers, and finishDeadCheck, which the node calls
  with the scrape result
- noteIndexerHealth, called by indexer_health when a built-in indexer goes down, is
  blocked, or comes back
"""

import json
import logging
from typing import Any, Dict, Iterable, List, Optional, Tuple

import asyncpg

from app.services.mesh import globalrecords, membership, privacy, records, reports
from app.services.mesh.identity import Identity, loadIdentity
from app.services.mesh.records import RecordError

logger = logging.getLogger("kinora.mesh")

# A torrent must stall with no peers this long before its trackers are scraped. A torrent
# auto-recovery is about to remove is scraped sooner, see noteStalledTorrents.
DEAD_AFTER_MINUTES = 30

# A stalled torrent is scraped again this often while it stays stalled.
RESCRAPE_HOURS = 24

# Scrapes asked for per seeding rules cycle.
SCRAPE_REQUESTS_PER_CYCLE = 10

# Status reports this instance shares per site per day, on top of the kind's daily limit.
INDEXER_STATUS_PER_SITE_DAY = 4

# Last state each built-in indexer was seen in by this process, so repeated successes and
# failures do not reach the database.
_indexerStates: Dict[str, str] = {}


async def _activeMeshes(conn: asyncpg.Connection, selfKey: Optional[str]) -> List[int]:
    if not selfKey:
        return []
    rows = await conn.fetch(
        """
        SELECT m.id FROM meshes m
        JOIN mesh_members me ON me.mesh_id = m.id AND me.public_key = $1 AND me.revoked_at IS NULL
        WHERE m.is_enabled AND m.leave_requested_at IS NULL
          AND NOT EXISTS (SELECT 1 FROM mesh_join_requests j WHERE j.mesh_id = m.id)
        ORDER BY m.id
        """,
        selfKey,
    )
    return [r["id"] for r in rows]


def _subject(kind: str, body: Dict[str, Any]) -> Tuple[str, str]:
    field = "site" if kind == "indexer.status" else "info_hash"
    return field, body[field]


async def _alreadyShared(conn: asyncpg.Connection, meshId: int, selfKey: str, kind: str, body: Dict[str, Any]) -> bool:
    """True when this instance's newest unexpired record of the kind about the same torrent or site has the same body."""
    field, value = _subject(kind, body)
    query = """
        SELECT payload FROM mesh_records
        WHERE mesh_id = $1 AND author_key = $2 AND kind = $3 AND expires_at > (NOW() AT TIME ZONE 'UTC')
          AND payload::jsonb -> 'body' ->> $4 = $5
    """
    if kind == "malware":
        # Two reasons for one torrent are separate reports.
        rows = await conn.fetch(query, meshId, selfKey, kind, field, value)
        return any(json.loads(r["payload"])["body"] == body for r in rows)
    payload = await conn.fetchval(
        query + " ORDER BY created_at DESC, seq DESC LIMIT 1", meshId, selfKey, kind, field, value
    )
    return bool(payload) and json.loads(payload)["body"] == body


async def _siteSharesToday(conn: asyncpg.Connection, selfKey: str, site: str) -> int:
    # Each share writes one record per mesh, so the busiest mesh holds the count.
    return await conn.fetchval(
        """
        SELECT COALESCE(MAX(shares), 0) FROM (
            SELECT COUNT(*) AS shares FROM mesh_records
            WHERE author_key = $1 AND kind = 'indexer.status'
              AND created_at > (NOW() AT TIME ZONE 'UTC') - INTERVAL '1 day'
              AND payload::jsonb -> 'body' ->> 'site' = $2
            GROUP BY mesh_id
        ) counts
        """,
        selfKey,
        site,
    )


async def publishRecord(
    conn: asyncpg.Connection, kind: str, body: Dict[str, Any], identity: Optional[Identity] = None
) -> int:
    """
    Write a safety record in every mesh this instance serves, when the mesh, the feature
    and the sharing rules allow it. Returns the number of meshes it was written in.
    """
    if kind in globalrecords.GLOBAL_KINDS:
        globalBody = {**body, "info_hash": str(body["info_hash"]).lower()} if "info_hash" in body else body
        await globalrecords.queueOwn(conn, identity, kind, globalBody)
    settings = await reports.featureSettings(conn)
    overrides = await reports.kindOverrides(conn)
    if not reports.shareSwitchAnywhere(settings, overrides, kind):
        return 0
    selfKey = settings.get("public_key")
    meshIds = [m for m in await _activeMeshes(conn, selfKey) if reports.shareSwitchIn(settings, overrides, kind, m)]
    if not meshIds:
        return 0

    policy = await privacy.sharingPolicy(conn)
    if kind in records.TORRENT_KINDS:
        body = {**body, "info_hash": str(body["info_hash"]).lower()}
        meshIds = [m for m in meshIds if await privacy.outgoingRelease(conn, body["info_hash"], policy, m)]
        if not meshIds:
            await membership.logActivity(
                conn,
                None,
                "kept_private",
                f"Did not share {reports.kindLabel(kind).lower()} for torrent {reports.shortHash(body['info_hash'])} "
                "because its release may not be shared",
                kind,
            )
            return 0
    elif kind == "indexer.status":
        meshIds = [m for m in meshIds if privacy.indexerStatusShares(policy, body["site"], m)]
        if not meshIds:
            return 0
        if await _siteSharesToday(conn, selfKey, body["site"]) >= INDEXER_STATUS_PER_SITE_DAY:
            logger.info(f"Not sharing the status of {body['site']}. It changed too often today")
            return 0

    if identity is None:
        identity = await loadIdentity(create=False, conn=conn)
    if identity is None or identity.publicKey != selfKey:
        return 0

    written = 0
    for meshId in meshIds:
        try:
            async with conn.transaction():
                if await _alreadyShared(conn, meshId, selfKey, kind, body):
                    continue
                record = await membership.writeRecord(conn, identity, meshId, kind, body)
                await membership.logActivity(conn, meshId, "sent", reports.describe(record, received=False), kind)
            written += 1
        except RecordError as e:
            logger.warning(f"Could not share {reports.kindLabel(kind).lower()} in mesh {meshId}. {e}")
    return written


# Malware


async def reportMalware(infoHash: str, reason: str) -> int:
    """Share that a torrent is malware. Opens its own connection and never raises."""
    if not records.isInfoHash((infoHash or "").lower()) or reason not in records.MALWARE_REASONS:
        return 0
    try:
        from app.db import get_pool

        pool = await get_pool()
        async with pool.acquire() as conn:
            return await publishRecord(conn, "malware", {"info_hash": infoHash.lower(), "reason": reason})
    except Exception as e:
        logger.warning(f"Could not share a malware report for {infoHash[:8]}. {e}")
        return 0


# Dead torrents


def isStalledWithoutPeers(torrent: Any) -> bool:
    """A download with no connected seeds, none in the swarm, and nothing arriving."""
    from app.services.download_clients.base import TorrentState

    return (
        torrent.state == TorrentState.DOWNLOADING
        and (torrent.progress or 0) < 1
        and not torrent.download_speed
        and not torrent.seeders
        and not torrent.num_complete
    )


async def noteStalledTorrents(
    conn: asyncpg.Connection, client: Any, torrents: List[Any], removingSoon: Iterable[str] = ()
) -> int:
    """
    Track downloads that stalled with no peers and ask the mesh node to scrape the trackers
    of those stalled long enough. Rows for downloads that recovered are cleared. Returns the
    number of scrapes asked for.

    removingSoon holds the hashes auto-recovery removes in this seeding rules cycle. Those
    are asked for first and without waiting for DEAD_AFTER_MINUTES, so a stall timeout
    shorter than that still gets a scrape. The request stores the hash and the tracker
    list, so the node scrapes it after the torrent is gone.
    """
    from app.services.mesh.scrape import scrapeableTrackers

    settings = await reports.featureSettings(conn)
    inviteShares = reports.shareSwitchAnywhere(
        settings, await reports.kindOverrides(conn), "dead"
    ) and await _activeMeshes(conn, settings.get("public_key"))
    # An instance only in the global mesh writes dead reports there too.
    if not inviteShares and not globalrecords.kindShared(settings, "dead"):
        return 0
    present = [t.hash.lower() for t in torrents if t.hash]
    stalled = [h for t, h in zip(torrents, present) if len(h) == 40 and isStalledWithoutPeers(t)]
    await conn.execute(
        "DELETE FROM mesh_dead_checks WHERE info_hash = ANY($1::text[]) AND info_hash <> ALL($2::text[]) "
        "AND reported_at IS NULL",
        present,
        stalled,
    )
    if not stalled:
        return 0
    await conn.execute(
        "INSERT INTO mesh_dead_checks (info_hash) SELECT unnest($1::text[]) ON CONFLICT (info_hash) DO NOTHING",
        stalled,
    )
    urgent = [h.lower() for h in removingSoon if isinstance(h, str)]
    due = await conn.fetch(
        """
        SELECT info_hash FROM mesh_dead_checks
        WHERE info_hash = ANY($1::text[])
          AND (stalled_since <= (NOW() AT TIME ZONE 'UTC') - make_interval(mins => $2) OR info_hash = ANY($5::text[]))
          AND (requested_at IS NULL OR requested_at <= (NOW() AT TIME ZONE 'UTC') - make_interval(hours => $3))
        ORDER BY info_hash = ANY($5::text[]) DESC, stalled_since LIMIT $4
        """,
        stalled,
        DEAD_AFTER_MINUTES,
        RESCRAPE_HOURS,
        SCRAPE_REQUESTS_PER_CYCLE,
        urgent,
    )
    if not due:
        return 0
    policy = await privacy.sharingPolicy(conn)
    requested = 0
    for row in due:
        infoHash = row["info_hash"]
        error = None
        trackers: List[str] = []
        if await privacy.outgoingRelease(conn, infoHash, policy) is None:
            error = "The release may not be shared, so its trackers are not checked"
        else:
            try:
                trackers = scrapeableTrackers(await client.get_torrent_trackers(infoHash))
            except Exception as e:
                error = f"Could not read the tracker list. {type(e).__name__}"
            if not trackers and not error:
                error = "The torrent has no UDP or HTTP trackers"
        if error:
            await conn.execute(
                "UPDATE mesh_dead_checks SET requested_at = (NOW() AT TIME ZONE 'UTC'), scraped_at = (NOW() AT TIME ZONE 'UTC'), trackers = NULL, error = $2 "
                "WHERE info_hash = $1",
                infoHash,
                error,
            )
            continue
        await conn.execute(
            """
            UPDATE mesh_dead_checks SET trackers = $2::jsonb, requested_at = (NOW() AT TIME ZONE 'UTC'), scraped_at = NULL,
                seeders = NULL, leechers = NULL, error = NULL
            WHERE info_hash = $1
            """,
            infoHash,
            trackers,
        )
        requested += 1
    return requested


async def finishDeadCheck(
    conn: asyncpg.Connection,
    identity: Optional[Identity],
    infoHash: str,
    answers: List[Tuple[int, int]],
    errors: List[str],
) -> bool:
    """Store a scrape result, and share a dead report when trackers answered and none lists a seeder."""
    if not answers:
        await conn.execute(
            "UPDATE mesh_dead_checks SET scraped_at = (NOW() AT TIME ZONE 'UTC'), error = $2 WHERE info_hash = $1",
            infoHash,
            ("No tracker answered. " + ". ".join(errors))[:1000],
        )
        return False
    seeders = max(a[0] for a in answers)
    leechers = max(a[1] for a in answers)
    await conn.execute(
        "UPDATE mesh_dead_checks SET scraped_at = (NOW() AT TIME ZONE 'UTC'), seeders = $2, leechers = $3, error = NULL WHERE info_hash = $1",
        infoHash,
        seeders,
        leechers,
    )
    if seeders > 0:
        # Kept on the release rather than the check row, which goes once the torrent
        # recovers, so the scrape keeps clearing an older dead report.
        await conn.execute(
            "UPDATE releases SET scrape_seeded_at = (NOW() AT TIME ZONE 'UTC') WHERE info_hash = $1", infoHash
        )
        return False
    body = {"info_hash": infoHash, "seeders": 0, "leechers": min(leechers, records.MAX_PEER_COUNT)}
    if await publishRecord(conn, "dead", body, identity) or await _ownDeadReportExists(conn, infoHash):
        await conn.execute(
            "UPDATE mesh_dead_checks SET reported_at = (NOW() AT TIME ZONE 'UTC') WHERE info_hash = $1", infoHash
        )
        return True
    return False


async def _ownDeadReportExists(conn: asyncpg.Connection, infoHash: str) -> bool:
    return bool(
        await conn.fetchval(
            """
            SELECT 1 FROM mesh_records r JOIN mesh_settings s ON s.public_key = r.author_key
            WHERE r.kind = 'dead' AND r.expires_at > (NOW() AT TIME ZONE 'UTC') AND r.payload::jsonb -> 'body' ->> 'info_hash' = $1
            UNION ALL
            SELECT 1 FROM mesh_global_records g
            WHERE g.own AND g.kind = 'dead' AND g.info_hash = $1 AND g.expires_at > (NOW() AT TIME ZONE 'UTC')
            LIMIT 1
            """,
            infoHash,
        )
    )


# Indexer status


def indexerStateFromError(error: Optional[str]) -> str:
    """blocked when a search failed on a Cloudflare or similar challenge, down otherwise."""
    text = (error or "").lower()
    markers = ("cloudflare", "just a moment", "cf-chl", "challenge", "captcha", "403", "forbidden")
    return "blocked" if any(m in text for m in markers) else "down"


async def noteIndexerHealth(site: str, state: str) -> int:
    """
    Record a built-in indexer's state and share it when it changed from the last state
    shared. Coming back up is shared only after down or blocked was. Never raises.
    """
    if state not in records.INDEXER_STATES or not site or _indexerStates.get(site) == state:
        return 0
    try:
        from app.db import get_pool

        pool = await get_pool()
        async with pool.acquire() as conn:
            settings = await reports.featureSettings(conn)
            _indexerStates[site] = state
            if not reports.shareSwitchAnywhere(settings, await reports.kindOverrides(conn), "indexer.status"):
                return 0
            previous = await conn.fetchrow(
                "SELECT state, published_state FROM mesh_indexer_state WHERE site = $1", site[:50]
            )
            await conn.execute(
                """
                INSERT INTO mesh_indexer_state (site, state) VALUES ($1, $2)
                ON CONFLICT (site) DO UPDATE SET state = EXCLUDED.state,
                    changed_at = CASE WHEN mesh_indexer_state.state = EXCLUDED.state
                                      THEN mesh_indexer_state.changed_at ELSE (NOW() AT TIME ZONE 'UTC') END
                """,
                site[:50],
                state,
            )
            published = previous["published_state"] if previous else None
            if state == (published or "up"):
                return 0
            written = await publishRecord(conn, "indexer.status", {"site": site[:50], "state": state})
            if written:
                await conn.execute(
                    "UPDATE mesh_indexer_state SET published_state = $2, published_at = (NOW() AT TIME ZONE 'UTC') WHERE site = $1",
                    site[:50],
                    state,
                )
            return written
    except Exception as e:
        logger.warning(f"Could not record the mesh status of {site}. {e}")
        return 0
