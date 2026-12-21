"""
What members learned about the releases they imported, shared through invite meshes.

Five record kinds carry it, each in a module of its own:
- release.truth, what an imported release really holds, see truth
- title.match, the library title an unusual release name was matched to by hand, see titles
- subtitle.fact, which subtitle went with a release, see subtitles
- media.markers, the intro, recap and credits of a file of a release, see markers
- subtitle.offset, the delay a subtitle track of a file of a release needed, see offsets

Two features use what members published without a record kind of their own:
- uploader and release group reputation, see reputation
- better-release hints, see hints

This module holds what the kinds share. It publishes a record in every mesh whose share switch
is on and whose sharing rules allow the release, renews a record that is close to expiry while
its fact still holds, stores and removes received rows, and gives the activity log text and the
preview counts. Each kind names a torrent, so privacy.outgoingRelease
decides before writing, and the node checks every record again at the send boundary. A
release from a private source or with the private flag is never described.
"""

import datetime
import json
import logging
import time
from typing import Any, Callable, Dict, List, Optional

import asyncpg

from app.services.mesh import privacy, records, reports
from app.services.mesh.records import Record, RecordError

logger = logging.getLogger("kinora.mesh")

# Facts from members count once this many distinct members agree.
MIN_MEMBERS = 2

# The table each kind is stored in.
TABLES = {
    "release.truth": "mesh_release_truth",
    "title.match": "mesh_title_matches",
    "subtitle.fact": "mesh_subtitle_facts",
    "media.markers": "mesh_marker_facts",
    "subtitle.offset": "mesh_subtitle_offsets",
}

# Joins a received row aliased r to the meshes and members that still let it count.
ACTIVE_JOIN = """
    JOIN meshes m ON m.id = r.mesh_id AND m.is_enabled
    JOIN mesh_members mm ON mm.mesh_id = r.mesh_id AND mm.public_key = r.author_key AND mm.revoked_at IS NULL
"""
# Leaves out expired rows, this instance's own rows ($2), and meshes still being joined.
ACTIVE_WHERE = """
    r.expires_at > (NOW() AT TIME ZONE 'UTC') AND r.author_key IS DISTINCT FROM $2
    AND NOT EXISTS (SELECT 1 FROM mesh_join_requests j WHERE j.mesh_id = r.mesh_id)
"""

# A record whose newest copy from this instance expires within this many days is published again.
RENEW_BEFORE_DAYS = 5

# Share of a kind's daily limit that renewals may use, so records about new imports keep room.
RENEW_LIMIT_SHARE = 0.5

# What a receiver keeps one row for, per mesh and member, as a text expression over the body b.
# A newer record with the same subject replaces an older one there, so only the newest is renewed.
RENEW_SUBJECTS = {
    "release.truth": "b->>'info_hash'",
    "title.match": "b->>'info_hash'",
    "subtitle.fact": "concat_ws('|', b->>'info_hash', b->>'provider', COALESCE(b->>'sub', b->>'digest'))",
    "media.markers": "concat_ws('|', b->>'info_hash', b->>'size')",
    "subtitle.offset": "concat_ws('|', b->>'info_hash', b->>'size', b->>'track')",
}

# Rows of due records read per page, and pages read per kind and renewal run at most.
RENEW_PAGE_ROWS = 200
RENEW_MAX_PAGES = 10

# A kind with nothing to renew is looked at again only once its own records changed or this
# many seconds passed, so the records are not parsed on every node tick.
RENEW_QUIET_SECONDS = 600

# This instance's newest unexpired record per mesh and subject of one kind, when it expires
# within the renewal window, soonest first, one page after the ($6, $7, $8) position.
_DUE_SQL = """
    SELECT mesh_id, subject, payload, expires_at FROM (
        SELECT DISTINCT ON (mesh_id, subject) mesh_id, subject, payload, expires_at
        FROM (
            SELECT mesh_id, payload, expires_at, created_at, seq, {subject} AS subject
            FROM mesh_records, LATERAL (SELECT payload::jsonb -> 'body' AS b) body
            WHERE author_key = $1 AND kind = $2 AND mesh_id = ANY($3::int[]) AND expires_at > (NOW() AT TIME ZONE 'UTC')
        ) own
        ORDER BY mesh_id, subject, created_at DESC, seq DESC
    ) newest
    WHERE expires_at <= (NOW() AT TIME ZONE 'UTC') + make_interval(days => $4)
      AND ($6::timestamp IS NULL OR (expires_at, mesh_id, subject) > ($6::timestamp, $7::int, $8::text))
    ORDER BY expires_at, mesh_id, subject
    LIMIT $5
"""

# What changes whenever this instance's unexpired records of a kind change, read without
# parsing a payload. The soonest expiry also tells whether any record is in the window at all.
_OWN_SHAPE_SQL = """
    SELECT COUNT(*) AS n, MIN(expires_at) AS soonest, MAX(expires_at) AS latest,
           MIN(created_at) AS first, MAX(created_at) AS last,
           MIN(expires_at) <= (NOW() AT TIME ZONE 'UTC') + make_interval(days => $4) AS windowed
    FROM mesh_records
    WHERE author_key = $1 AND kind = $2 AND mesh_id = ANY($3::int[]) AND expires_at > (NOW() AT TIME ZONE 'UTC')
"""

# Per (key, kind, meshes), the shape of the own records when a run last found nothing to renew.
_quietKinds: Dict[tuple, tuple] = {}


def utc(seconds: int) -> datetime.datetime:
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).replace(tzinfo=None)


def recordTimes(record: Record) -> tuple:
    return utc(record.created), record.seq, utc(record.expires)


async def _alreadyPublished(conn: asyncpg.Connection, meshId: int, selfKey: str, kind: str, body: Dict[str, Any]):
    """
    Whether this instance already has a record of the kind with the same body there that
    expires after the renewal window, so a record close to expiry is written again.
    """
    return await conn.fetchval(
        "SELECT 1 FROM mesh_records WHERE mesh_id = $1 AND author_key = $2 AND kind = $3 "
        "AND expires_at > (NOW() AT TIME ZONE 'UTC') + make_interval(days => $5) AND payload::jsonb -> 'body' = $4::text::jsonb LIMIT 1",
        meshId,
        selfKey,
        kind,
        records.canonical(body),
        RENEW_BEFORE_DAYS,
    )


async def publish(conn: asyncpg.Connection, identity: Any, kind: str, body: Dict[str, Any]) -> int:
    """
    Write a record in every mesh where its share switch is on and its release may be shared.
    A mesh that already holds the same record from this instance, not yet due for renewal, is
    skipped. Returns the meshes written.
    """
    settings = await reports.featureSettings(conn)
    overrides = await reports.kindOverrides(conn)
    selfKey = settings.get("public_key")
    if identity is None or identity.publicKey != selfKey:
        return 0
    if not reports.shareSwitchAnywhere(settings, overrides, kind):
        return 0
    from app.services.mesh import membership
    from app.services.mesh.publish import _activeMeshes

    meshIds = [m for m in await _activeMeshes(conn, selfKey) if reports.shareSwitchIn(settings, overrides, kind, m)]
    if not meshIds:
        return 0
    policy = await privacy.sharingPolicy(conn)
    allowed = [m for m in meshIds if await privacy.outgoingRelease(conn, body["info_hash"], policy, m)]
    if not allowed:
        await membership.logActivity(
            conn,
            None,
            "kept_private",
            f"Did not share a {kind} record for torrent {body['info_hash'][:8]} because its release may not be shared",
            kind,
        )
        return 0
    written = 0
    for meshId in allowed:
        try:
            async with conn.transaction():
                if await _alreadyPublished(conn, meshId, selfKey, kind, body):
                    continue
                record = await membership.writeRecord(conn, identity, meshId, kind, body)
                await membership.logActivity(conn, meshId, "sent", describe(record, received=False), kind)
            written += 1
        except RecordError as e:
            logger.warning(f"Could not share a {kind} record in mesh {meshId}. {e}")
    return written


async def stillHolds(conn: asyncpg.Connection, body: Dict[str, Any]) -> bool:
    """
    Whether the fact a record of this instance states still holds here. The download it
    describes is still in the download history as completed, and the library item it names,
    if any, is still in the library.
    """
    return bool((await stillHoldMany(conn, [body]))[0])


async def stillHoldMany(conn: asyncpg.Connection, bodies: List[Dict[str, Any]]) -> List[bool]:
    """stillHolds for many bodies, with one download history query and one query per library table."""
    from app.services import media_types

    hashes = sorted(
        {b["info_hash"] for b in bodies if isinstance(b.get("info_hash"), str) and records.isInfoHash(b["info_hash"])}
    )
    downloaded = set()
    if hashes:
        downloaded = {
            r["h"]
            for r in await conn.fetch(
                "SELECT DISTINCT LOWER(COALESCE(info_hash, torrent_hash)) AS h FROM download_history "
                "WHERE LOWER(COALESCE(info_hash, torrent_hash)) = ANY($1::text[]) AND status IN ('completed', 'imported')",
                hashes,
            )
        }
    wanted: Dict[str, set] = {}
    for body in bodies:
        media = body.get("media")
        if isinstance(media, str) and media.count(":") == 2:
            kind, _source, number = media.split(":")
            if kind in media_types.DOWNLOAD_KEYS and number.isdigit():
                wanted.setdefault(kind, set()).add(int(number))
    present: Dict[str, set] = {}
    for kind, numbers in wanted.items():
        table, column = media_types.BY_KEY[kind].table, media_types.BY_KEY[kind].externalIdColumn
        rows = await conn.fetch(
            f"SELECT DISTINCT {column} AS n FROM {table} WHERE {column} = ANY($1::int[])", sorted(numbers)
        )
        present[kind] = {r["n"] for r in rows}
    held = []
    for body in bodies:
        if body.get("info_hash") not in downloaded:
            held.append(False)
            continue
        media = body.get("media")
        if media is None:
            held.append(True)
            continue
        parts = media.split(":") if isinstance(media, str) else []
        held.append(len(parts) == 3 and parts[2].isdigit() and int(parts[2]) in present.get(parts[0], set()))
    return held


async def renewRecords(conn: asyncpg.Connection, identity: Any) -> int:
    """
    Write again each record of the insight kinds whose newest copy from this instance expires
    within RENEW_BEFORE_DAYS, in the same mesh with the same body. A record is renewed only
    while its share switch is on in that mesh, its release may still be shared there and its
    fact still holds, see stillHolds. Renewals of a kind stop at RENEW_LIMIT_SHARE of the
    kind's daily limit, counting what this instance wrote of the kind in the last day.
    Returns the records written.
    """
    settings = await reports.featureSettings(conn)
    overrides = await reports.kindOverrides(conn)
    selfKey = settings.get("public_key")
    if identity is None or identity.publicKey != selfKey:
        return 0
    from app.services.mesh import membership
    from app.services.mesh.publish import _activeMeshes

    active = await _activeMeshes(conn, selfKey)
    policy = None
    written = 0
    for kind in sorted(TABLES):
        meshIds = [m for m in active if reports.shareSwitchIn(settings, overrides, kind, m)]
        if not meshIds:
            continue
        recent = await conn.fetchval(
            "SELECT COUNT(*) FROM mesh_records WHERE author_key = $1 AND kind = $2 "
            "AND created_at > (NOW() AT TIME ZONE 'UTC') - INTERVAL '1 day'",
            selfKey,
            kind,
        )
        budget = int(records.KINDS[kind].dailyLimit * RENEW_LIMIT_SHARE) - recent
        if budget <= 0:
            continue
        quietKey = (selfKey, kind, tuple(meshIds))
        shape = await conn.fetchrow(_OWN_SHAPE_SQL, selfKey, kind, meshIds, RENEW_BEFORE_DAYS)
        if not shape["windowed"]:
            continue
        fingerprint = tuple(shape[c] for c in ("n", "soonest", "latest", "first", "last"))
        quiet = _quietKinds.get(quietKey)
        if quiet and quiet[0] == fingerprint and time.monotonic() - quiet[1] < RENEW_QUIET_SECONDS:
            continue
        renewedKind = 0
        position: tuple = (None, None, None)
        for _page in range(RENEW_MAX_PAGES):
            # Records that cannot be renewed are filtered here, before the next page, so they
            # never use up a page that records which can be renewed would need.
            due = await conn.fetch(
                _DUE_SQL.format(subject=RENEW_SUBJECTS[kind]),
                selfKey,
                kind,
                meshIds,
                RENEW_BEFORE_DAYS,
                RENEW_PAGE_ROWS,
                *position,
            )
            if not due:
                break
            last = due[-1]
            position = (last["expires_at"], last["mesh_id"], last["subject"])
            if policy is None:
                policy = await privacy.sharingPolicy(conn)
            bodies = [json.loads(row["payload"]).get("body") or {} for row in due]
            holding = await stillHoldMany(conn, bodies)
            allowedByMesh: Dict[int, set] = {}
            for meshId in sorted({row["mesh_id"] for row in due}):
                allowedByMesh[meshId] = await privacy.shareableHashes(
                    conn, [b.get("info_hash") or "" for b in bodies], policy, meshId
                )
            for row, body, holds in zip(due, bodies, holding):
                if renewedKind >= budget:
                    break
                if not holds or body.get("info_hash") not in allowedByMesh[row["mesh_id"]]:
                    continue
                try:
                    async with conn.transaction():
                        record = await membership.writeRecord(conn, identity, row["mesh_id"], kind, body)
                        await membership.logActivity(
                            conn, row["mesh_id"], "sent", describe(record, received=False), kind
                        )
                    renewedKind += 1
                except RecordError as e:
                    logger.warning(f"Could not renew a {kind} record in mesh {row['mesh_id']}. {e}")
            if renewedKind >= budget or len(due) < RENEW_PAGE_ROWS:
                break
        written += renewedKind
        if renewedKind == 0:
            _quietKinds[quietKey] = (fingerprint, time.monotonic())
        else:
            _quietKinds.pop(quietKey, None)
    return written


async def sharingOn(conn: asyncpg.Connection, kind: str) -> bool:
    """Whether some mesh shares the kind now, so callers skip reading files otherwise."""
    settings = await reports.featureSettings(conn)
    return reports.shareSwitchAnywhere(settings, await reports.kindOverrides(conn), kind)


async def withConnection(work: Callable, label: str) -> int:
    """Run work(conn) on a connection of its own, for callers outside a request. Never raises."""
    try:
        from app.db import get_pool

        pool = await get_pool()
        async with pool.acquire() as conn:
            return await work(conn)
    except Exception as e:
        logger.warning(f"Could not share {label} with the mesh. {e}")
        return 0


async def loadIdentity(conn: asyncpg.Connection) -> Any:
    from app.services.mesh.identity import loadIdentity as load

    return await load(create=False, conn=conn)


# Receiving


async def applyRecord(conn: asyncpg.Connection, meshId: int, record: Record) -> None:
    """Store a record of one of the insight kinds that membership.storeRecord accepted, inside its transaction."""
    from app.services.mesh import markers, offsets, subtitles, titles, truth

    if record.kind == "release.truth":
        await truth.applyRecord(conn, meshId, record)
    elif record.kind == "title.match":
        await titles.applyRecord(conn, meshId, record)
    elif record.kind == "subtitle.fact":
        await subtitles.applyRecord(conn, meshId, record)
    elif record.kind == "media.markers":
        await markers.applyRecord(conn, meshId, record)
    elif record.kind == "subtitle.offset":
        await offsets.applyRecord(conn, meshId, record)


async def removeAuthor(conn: asyncpg.Connection, meshId: int, authorKey: str) -> None:
    """
    Delete a member's rows of every insight kind in a mesh, after a removal, a self-revoke or a
    forget request. The skip markers filled from its marker facts are filled again without them.
    """
    files = await conn.fetch(
        "SELECT DISTINCT info_hash, file_size FROM mesh_marker_facts WHERE mesh_id = $1 AND author_key = $2",
        meshId,
        authorKey,
    )
    for table in TABLES.values():
        await conn.execute(f"DELETE FROM {table} WHERE mesh_id = $1 AND author_key = $2", meshId, authorKey)
    await _refillMarkers(conn, files)


async def removeExpired(conn: asyncpg.Connection) -> None:
    files = await conn.fetch(
        "SELECT DISTINCT info_hash, file_size FROM mesh_marker_facts WHERE expires_at <= (NOW() AT TIME ZONE 'UTC')"
    )
    for table in TABLES.values():
        await conn.execute(f"DELETE FROM {table} WHERE expires_at <= (NOW() AT TIME ZONE 'UTC')")
    await _refillMarkers(conn, files)


async def _refillMarkers(conn: asyncpg.Connection, files: List[Any]) -> None:
    """Fill the skip markers of local files again from the marker facts that are left."""
    from app.services.mesh import markers

    for row in files:
        await markers.fillRelease(conn, row["info_hash"], row["file_size"])


def describe(record: Record, received: bool) -> Optional[str]:
    """The activity log text for an insight record received from a member or shared by this instance."""
    from app.services.mesh import markers, offsets, subtitles, titles, truth

    if record.kind == "release.truth":
        return truth.describe(record, received)
    if record.kind == "title.match":
        return titles.describe(record, received)
    if record.kind == "subtitle.fact":
        return subtitles.describe(record, received)
    if record.kind == "media.markers":
        return markers.describe(record, received)
    if record.kind == "subtitle.offset":
        return offsets.describe(record, received)
    return None


# Preview


async def preview(
    conn: asyncpg.Connection,
    settings: Dict[str, Any],
    overrides: Dict[int, Dict[str, bool]],
    policy: Dict[str, Any],
    selfKey: Optional[str],
    meshIds: List[int],
) -> Dict[str, Any]:
    """Counts of this instance's insight records and what members sent, for the preview card."""
    kinds = sorted(TABLES)

    def shareOn(kind: str) -> bool:
        if meshIds:
            return any(reports.shareSwitchIn(settings, overrides, kind, m) for m in meshIds)
        return reports.shareSwitchAnywhere(settings, overrides, kind)

    counts = {kind: {"records": 0, "kept": 0} for kind in kinds}
    samples: Dict[str, List[Dict[str, Any]]] = {kind: [] for kind in kinds}
    rows = (
        await conn.fetch(
            "SELECT mesh_id, kind, payload FROM mesh_records WHERE author_key = $1 AND expires_at > (NOW() AT TIME ZONE 'UTC') "
            "AND kind = ANY($2::text[]) AND mesh_id = ANY($3::int[]) ORDER BY created_at DESC",
            selfKey,
            kinds,
            meshIds,
        )
        if selfKey and meshIds
        else []
    )
    bodies = [json.loads(row["payload"]).get("body") or {} for row in rows]
    releases = await privacy.outgoingReleases(conn, [b.get("info_hash", "") for b in bodies]) if rows else {}
    for row, body in zip(rows, bodies):
        release = releases.get((body.get("info_hash") or "").lower())
        if release is not None and not privacy.indexerSharesIn(policy, release["site"], row["mesh_id"]):
            release = None
        allowed = reports.shareSwitchIn(settings, overrides, row["kind"], row["mesh_id"]) and release is not None
        counts[row["kind"]]["records" if allowed else "kept"] += 1
        if allowed and len(samples[row["kind"]]) < 5:
            samples[row["kind"]].append(
                {"kind": row["kind"], "hash": body.get("info_hash", "")[:8] or None, "site": release["site"]}
            )
    received = {}
    for kind, table in TABLES.items():
        received[kind] = await conn.fetchval(
            f"SELECT COUNT(*) FROM {table} WHERE author_key IS DISTINCT FROM $1 AND expires_at > (NOW() AT TIME ZONE 'UTC')",
            selfKey,
        )
    logged = await conn.fetch(
        "SELECT kind, COUNT(*) AS n FROM mesh_activity WHERE event = 'sent' AND kind = ANY($1::text[]) GROUP BY kind",
        kinds,
    )
    sent = {r["kind"]: r["n"] for r in logged}
    names = {
        "release.truth": "truth",
        "title.match": "title_matches",
        "subtitle.fact": "subtitles",
        "media.markers": "markers",
        "subtitle.offset": "subtitle_offsets",
    }
    result: Dict[str, Any] = {}
    for kind in kinds:
        result[names[kind]] = {
            "share": shareOn(kind),
            "global_share": bool(settings.get(reports.SWITCHES[kind][0])),
            "use": reports.featureOn(settings, kind, use=True),
            "records": counts[kind]["records"],
            "kept": counts[kind]["kept"],
            "received": int(received[kind] or 0),
            "sent": sent.get(kind, 0),
            "sample": samples[kind],
        }
    result["reputation"] = {
        "use": (
            any(reports.useChoiceIn(settings, overrides, "reputation", m) for m in meshIds)
            if meshIds
            else bool(settings.get("enabled") and settings.get("use_reputation"))
        )
    }
    result["hints"] = {
        "use": (
            any(reports.useChoiceIn(settings, overrides, "hints", m) for m in meshIds)
            if meshIds
            else bool(settings.get("enabled") and settings.get("use_hints"))
        )
    }
    return result
