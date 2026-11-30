"""
Release convergence and download speed facts shared between the members of an invite mesh.

Release convergence. When this instance finishes a download it publishes one release.confirm
record per mesh with the info hash, the item as the mesh names it (type, id source and id,
such as movie:tmdb:603), the season and episode for part of a series, and the outcome:
- imported, the files were brought into the library
- failed, validation refused the torrent, with only a reason category
- wrong, the files name a different title than the item, see release_matching.namesOtherTitle

Only releases privacy.outgoingRelease allows go out, the node checks each record again at the
send boundary, and nothing is written while the share switch is off in that mesh.

Receivers keep one row per mesh, member, torrent and item, from that member's newest record,
and count distinct other members per torrent and item. In automatic selection the counts are
a tiebreaker only. Among releases the profile gave the same score, more confirming members
win and wrong or failed reports lose, see tiebreak. They never change a score, never make a
release pass a profile or a safety template it failed, and confirmations count only once
several members agree, so one member cannot lift its own pick. Manual search shows the counts
and a warning for wrong content.

Download speed facts. When a download finishes, this instance publishes a release.speed
record with the average speed it saw while the torrent was downloading and the active time
it took, from samples the peers task takes each pass, see peers. Receivers average the facts
of other members per torrent, and among releases with the same score and the same
confirmations, the one that downloaded faster for members wins the tie.

Everything here does nothing while the mesh is off or the feature's switch is off, and a
member that is removed, ends its key or asks to be forgotten takes its rows along.
"""

import datetime
import logging
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import asyncpg

from app.services import media_types
from app.services.mesh import privacy, records, reports
from app.services.mesh.records import Record, RecordError

logger = logging.getLogger("kinora.mesh")

# Confirmations count in ranking once this many distinct members confirmed the same torrent
# for the same item, and count no higher than the cap.
CONFIRM_MIN_MEMBERS = 2
CONFIRM_RANK_CAP = 5


# Validation results by the reason category a failed confirmation carries.
VALIDATION_REASONS = {"failed_forbidden": "forbidden", "failed_no_valid": "no_media", "failed_archive": "archive"}

OUTCOME_LABELS = {"imported": "imported", "failed": "failed validation for", "wrong": "found wrong content in"}
REASON_LABELS = {"forbidden": "forbidden files", "no_media": "no media files", "archive": "packed archives"}

# Joins a received row aliased r to the meshes and members that still let it count.
_ACTIVE_JOIN = """
    JOIN meshes m ON m.id = r.mesh_id AND m.is_enabled
    JOIN mesh_members mm ON mm.mesh_id = r.mesh_id AND mm.public_key = r.author_key AND mm.revoked_at IS NULL
"""
_ACTIVE_WHERE = """
    r.expires_at > (NOW() AT TIME ZONE 'UTC') AND r.author_key IS DISTINCT FROM $2
    AND NOT EXISTS (SELECT 1 FROM mesh_join_requests j WHERE j.mesh_id = r.mesh_id)
"""


def _utc(seconds: int) -> datetime.datetime:
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).replace(tzinfo=None)


def mediaKeyFor(mediaType: Optional[str], externalId: Any) -> Optional[str]:
    """The mesh name of an item from its type and external id, or None when it has none."""
    kind = media_types.downloadItemType(mediaType)
    if kind is None or externalId is None:
        return None
    try:
        number = int(externalId)
    except TypeError, ValueError:
        return None
    key = f"{kind.key}:{kind.externalSource}:{number}"
    return key if records.isMediaKey(key) else None


async def mediaKey(conn: asyncpg.Connection, mediaType: Optional[str], mediaId: Optional[int]) -> Optional[str]:
    """The mesh name of a library item, read from its row."""
    kind = media_types.downloadItemType(mediaType)
    if kind is None or not mediaId:
        return None
    externalId = await conn.fetchval(f"SELECT {kind.externalIdColumn} FROM {kind.table} WHERE id = $1", mediaId)
    return mediaKeyFor(kind.key, externalId)


def validationReason(result: Any) -> Optional[str]:
    """The reason category for a failed validation result, or None when it is not a failure."""
    return VALIDATION_REASONS.get(getattr(result, "value", result))


def episodeScope(episodes: Iterable[Tuple[Any, Any]]) -> Tuple[Optional[int], Optional[int]]:
    """The season and episode a confirmation names for the episodes a download brought in."""
    pairs = list(dict.fromkeys((s, e) for s, e in episodes))
    if len(pairs) == 1:
        return pairs[0]
    seasons = {s for s, _e in pairs}
    if len(seasons) == 1:
        return next(iter(seasons)), None
    return None, None


# Publishing


def _bounded(value: Any, high: int) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= high else None


async def _ownConfirmation(conn: asyncpg.Connection, meshId: int, selfKey: str, body: Dict[str, Any]) -> bool:
    """Whether this instance already published the same outcome for this torrent and item there."""
    row = await conn.fetchrow(
        "SELECT outcome, reason, season, episode FROM mesh_release_confirmations "
        "WHERE mesh_id = $1 AND author_key = $2 AND info_hash = $3 AND media_key = $4 AND expires_at > (NOW() AT TIME ZONE 'UTC')",
        meshId,
        selfKey,
        body["info_hash"],
        body["media"],
    )
    return bool(row) and (row["outcome"], row["reason"], row["season"], row["episode"]) == (
        body["outcome"],
        body["reason"],
        body["season"],
        body["episode"],
    )


async def _publish(conn: asyncpg.Connection, identity: Any, kind: str, body: Dict[str, Any]) -> int:
    """
    Write a record in every mesh where its switch is on and its release may be shared. Returns
    the invite meshes written. A kind the global mesh carries is also kept for it, see globalrecords.
    """
    from app.services.mesh import globalrecords

    if kind in globalrecords.GLOBAL_KINDS:
        await globalrecords.queueOwn(conn, identity, kind, body)
    settings = await reports.featureSettings(conn)
    overrides = await reports.kindOverrides(conn)
    selfKey = settings.get("public_key")
    if not reports.shareSwitchAnywhere(settings, overrides, kind) or identity is None:
        return 0
    if identity.publicKey != selfKey:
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
                if kind == "release.confirm" and await _ownConfirmation(conn, meshId, selfKey, body):
                    continue
                if kind == "release.speed" and await conn.fetchval(
                    "SELECT 1 FROM mesh_release_speeds WHERE mesh_id = $1 AND author_key = $2 AND info_hash = $3 "
                    "AND expires_at > (NOW() AT TIME ZONE 'UTC')",
                    meshId,
                    selfKey,
                    body["info_hash"],
                ):
                    continue
                record = await membership.writeRecord(conn, identity, meshId, kind, body)
                await membership.logActivity(conn, meshId, "sent", describe(record, received=False), kind)
            written += 1
        except RecordError as e:
            logger.warning(f"Could not share a {kind} record in mesh {meshId}. {e}")
    return written


async def publishConfirmation(
    conn: asyncpg.Connection,
    identity: Any,
    infoHash: str,
    mediaKeyValue: Optional[str],
    outcome: str,
    reason: Optional[str] = None,
    season: Optional[int] = None,
    episode: Optional[int] = None,
) -> int:
    """Share how a download went for one item. Returns the meshes it was written in."""
    infoHash = (infoHash or "").lower()
    if not records.isInfoHash(infoHash) or not records.isMediaKey(mediaKeyValue) or outcome not in OUTCOME_LABELS:
        return 0
    series = mediaKeyValue.split(":")[0] in ("show", "anime")
    body = {
        "info_hash": infoHash,
        "media": mediaKeyValue,
        "season": _bounded(season, records.MAX_SEASON) if series else None,
        "episode": _bounded(episode, records.MAX_EPISODE) if series else None,
        "outcome": outcome,
        "reason": reason if outcome == "failed" and reason in records.CONFIRM_REASONS else None,
    }
    if outcome == "failed" and body["reason"] is None:
        return 0
    return await _publish(conn, identity, "release.confirm", body)


async def publishSpeed(conn: asyncpg.Connection, identity: Any, infoHash: str, speed: float, seconds: float) -> int:
    """Share the average speed and active time of a finished download. Returns the meshes it was written in."""
    infoHash = (infoHash or "").lower()
    speedValue, secondsValue = int(round(speed or 0)), int(round(seconds or 0))
    if not records.isInfoHash(infoHash) or not 1 <= speedValue <= records.MAX_SPEED:
        return 0
    if not 1 <= secondsValue <= records.MAX_DOWNLOAD_SECONDS:
        return 0
    return await _publish(
        conn, identity, "release.speed", {"info_hash": infoHash, "speed": speedValue, "seconds": secondsValue}
    )


async def sharingOn(conn: asyncpg.Connection) -> bool:
    """Whether some mesh shares confirmations now, so callers skip the work of finding an outcome otherwise."""
    settings = await reports.featureSettings(conn)
    return reports.shareSwitchAnywhere(settings, await reports.kindOverrides(conn), "release.confirm")


async def noteOutcome(
    infoHash: Optional[str],
    mediaType: Optional[str],
    mediaId: Optional[int],
    outcome: str,
    reason: Optional[str] = None,
    season: Optional[int] = None,
    episode: Optional[int] = None,
) -> int:
    """Share a download's outcome from an import or a validation. Opens its own connection and never raises."""
    if not infoHash or not mediaId:
        return 0
    try:
        from app.db import get_pool
        from app.services.mesh.identity import loadIdentity

        pool = await get_pool()
        async with pool.acquire() as conn:
            settings = await reports.featureSettings(conn)
            overrides = await reports.kindOverrides(conn)
            if not reports.shareSwitchAnywhere(settings, overrides, "release.confirm"):
                return 0
            key = await mediaKey(conn, mediaType, mediaId)
        if key is None:
            return 0
        # Loaded with no connection held, since loading takes a pool connection of its own.
        identity = await loadIdentity(create=False)
        async with pool.acquire() as conn:
            return await publishConfirmation(conn, identity, infoHash, key, outcome, reason, season, episode)
    except Exception as e:
        logger.warning(f"Could not share the outcome of torrent {(infoHash or '')[:8]}. {e}")
        return 0


# Receiving


async def applyRecord(conn: asyncpg.Connection, meshId: int, record: Record) -> None:
    """Store a release.confirm or release.speed record that membership.storeRecord accepted, inside its transaction."""
    body = record.body
    created = _utc(record.created)
    expires = _utc(record.expires)
    if record.kind == "release.confirm":
        await conn.execute(
            """
            INSERT INTO mesh_release_confirmations
                (mesh_id, author_key, info_hash, media_key, season, episode, outcome, reason,
                 record_created_at, record_seq, expires_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
            ON CONFLICT (mesh_id, author_key, info_hash, media_key) DO UPDATE SET
                season = EXCLUDED.season, episode = EXCLUDED.episode, outcome = EXCLUDED.outcome,
                reason = EXCLUDED.reason, record_created_at = EXCLUDED.record_created_at,
                record_seq = EXCLUDED.record_seq, expires_at = EXCLUDED.expires_at
            WHERE (mesh_release_confirmations.record_created_at, mesh_release_confirmations.record_seq)
                  < (EXCLUDED.record_created_at, EXCLUDED.record_seq)
            """,
            meshId,
            record.author,
            body["info_hash"],
            body["media"],
            body["season"],
            body["episode"],
            body["outcome"],
            body["reason"],
            created,
            record.seq,
            expires,
        )
    elif record.kind == "release.speed":
        await conn.execute(
            """
            INSERT INTO mesh_release_speeds
                (mesh_id, author_key, info_hash, speed, seconds, record_created_at, record_seq, expires_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            ON CONFLICT (mesh_id, author_key, info_hash) DO UPDATE SET
                speed = EXCLUDED.speed, seconds = EXCLUDED.seconds, record_created_at = EXCLUDED.record_created_at,
                record_seq = EXCLUDED.record_seq, expires_at = EXCLUDED.expires_at
            WHERE (mesh_release_speeds.record_created_at, mesh_release_speeds.record_seq)
                  < (EXCLUDED.record_created_at, EXCLUDED.record_seq)
            """,
            meshId,
            record.author,
            body["info_hash"],
            body["speed"],
            body["seconds"],
            created,
            record.seq,
            expires,
        )


async def removeAuthor(conn: asyncpg.Connection, meshId: int, authorKey: str) -> None:
    """Delete a member's confirmations and speed facts in a mesh, after a removal, a self-revoke or a forget request."""
    for table in ("mesh_release_confirmations", "mesh_release_speeds"):
        await conn.execute(f"DELETE FROM {table} WHERE mesh_id = $1 AND author_key = $2", meshId, authorKey)


async def removeExpired(conn: asyncpg.Connection) -> None:
    for table in ("mesh_release_confirmations", "mesh_release_speeds"):
        await conn.execute(f"DELETE FROM {table} WHERE expires_at <= (NOW() AT TIME ZONE 'UTC')")


def _speedText(speed: int) -> str:
    for unit, size in (("GB", 1024**3), ("MB", 1024**2), ("KB", 1024)):
        if speed >= size:
            return f"{speed / size:.1f} {unit}/s"
    return f"{speed} B/s"


def describe(record: Record, received: bool) -> Optional[str]:
    """The activity log text for a confirmation or speed fact received from a member or shared by this instance."""
    body = record.body
    short = body.get("info_hash", "")[:8]
    if record.kind == "release.confirm":
        what = OUTCOME_LABELS[body["outcome"]]
        reason = f", for {REASON_LABELS[body['reason']]}" if body["reason"] else ""
        if received:
            return f"A member {what} torrent {short} as {body['media']}{reason}"
        return f"Shared that this instance {what} torrent {short} as {body['media']}{reason}"
    if record.kind == "release.speed":
        speed = _speedText(body["speed"])
        if received:
            return f"A member downloaded torrent {short} at {speed} on average"
        return f"Shared that torrent {short} downloaded at {speed} on average"
    return None


# Lookups


async def signals(
    conn: asyncpg.Connection, infoHashes: Iterable[Optional[str]], mediaKeyValue: Optional[str]
) -> Dict[str, Dict[str, Any]]:
    """
    Per hash, the distinct other members that confirmed it for the item, reported it failed
    or wrong, and the average speed and time other members downloaded it in. Confirmations
    need an item, speed facts do not. Each part is empty while its use switch is off.
    """
    hashes = sorted({h.lower() for h in infoHashes if isinstance(h, str) and records.isInfoHash(h.lower())})
    if not hashes:
        return {}
    settings = await reports.featureSettings(conn)
    selfKey = settings.get("public_key")
    result: Dict[str, Dict[str, Any]] = {}
    if mediaKeyValue and reports.featureOn(settings, "release.confirm", use=True):
        rows = await conn.fetch(
            f"""
            SELECT r.info_hash,
                   COUNT(DISTINCT r.author_key) FILTER (WHERE r.outcome = 'imported') AS confirmed,
                   COUNT(DISTINCT r.author_key) FILTER (WHERE r.outcome = 'failed') AS failed,
                   COUNT(DISTINCT r.author_key) FILTER (WHERE r.outcome = 'wrong') AS wrong
            FROM mesh_release_confirmations r {_ACTIVE_JOIN}
            WHERE r.info_hash = ANY($1::text[]) AND r.media_key = $3 AND {_ACTIVE_WHERE}
            GROUP BY r.info_hash
            """,
            hashes,
            selfKey,
            mediaKeyValue,
        )
        for row in rows:
            result.setdefault(row["info_hash"], {}).update(
                confirmed=row["confirmed"], failed=row["failed"], wrong=row["wrong"]
            )
    if reports.featureOn(settings, "release.speed", use=True):
        rows = await conn.fetch(
            f"""
            SELECT info_hash, AVG(speed) AS speed, AVG(seconds) AS seconds, COUNT(*) AS members FROM (
                SELECT DISTINCT ON (r.info_hash, r.author_key) r.info_hash, r.speed, r.seconds
                FROM mesh_release_speeds r {_ACTIVE_JOIN}
                WHERE r.info_hash = ANY($1::text[]) AND {_ACTIVE_WHERE}
                ORDER BY r.info_hash, r.author_key, r.record_created_at DESC
            ) latest GROUP BY info_hash
            """,
            hashes,
            selfKey,
        )
        for row in rows:
            result.setdefault(row["info_hash"], {}).update(
                speed=int(row["speed"]), seconds=int(row["seconds"]), speed_members=row["members"]
            )
    return result


def rankHint(signal: Optional[Dict[str, Any]]) -> Tuple[int, int]:
    """
    The tiebreak for one release. It is the confirming members once several agree, capped,
    less the members that reported it failed or wrong, and then the members' average speed.
    """
    if not signal:
        return (0, 0)
    confirmed = signal.get("confirmed", 0)
    net = min(confirmed, CONFIRM_RANK_CAP) if confirmed >= CONFIRM_MIN_MEMBERS else 0
    net -= signal.get("wrong", 0) + signal.get("failed", 0)
    return (net, int(signal.get("speed") or 0))


def annotate(releases: Iterable[Any], found: Dict[str, Dict[str, Any]]) -> None:
    """Attach each release's tiebreak to its raw data, so a later sort can read it without the database."""
    for release in releases:
        hint = rankHint(found.get((getattr(release, "info_hash", None) or "").lower()))
        raw = release.raw_data if isinstance(release.raw_data, dict) else {}
        if hint != (0, 0) or "mesh_rank" in raw:
            release.raw_data = {**raw, "mesh_rank": list(hint)}


def tiebreak(release: Any) -> Tuple[int, int]:
    """The tiebreak annotate attached, or none. Only ever compared after the profile's own score."""
    raw = getattr(release, "raw_data", None)
    hint = raw.get("mesh_rank") if isinstance(raw, dict) else None
    if isinstance(hint, list) and len(hint) == 2 and all(isinstance(v, int) for v in hint):
        return (hint[0], hint[1])
    return (0, 0)


def annotateHave(releases: Iterable[Any], hashes: Set[str]) -> None:
    """Mark each release a member has now, so it wins a tie it is in, see rankKey."""
    for release in releases:
        raw = release.raw_data if isinstance(release.raw_data, dict) else {}
        has = (getattr(release, "info_hash", None) or "").lower() in hashes
        if has:
            release.raw_data = {**raw, "mesh_has": 1}
        elif "mesh_has" in raw:
            release.raw_data = {k: v for k, v in raw.items() if k != "mesh_has"}


def memberHas(release: Any) -> int:
    """1 when a member seeds or downloads the release now, by annotateHave, else 0."""
    raw = getattr(release, "raw_data", None)
    return 1 if isinstance(raw, dict) and raw.get("mesh_has") == 1 else 0


def annotateGlobalFacts(releases: Iterable[Any], backed: Dict[str, int]) -> None:
    """Mark each release that enough aged global keys back with release facts, see globaluse.releaseFactKeys."""
    from app.services.mesh.globaluse import FACT_RANK_CAP

    for release in releases:
        raw = release.raw_data if isinstance(release.raw_data, dict) else {}
        keys = backed.get((getattr(release, "info_hash", None) or "").lower(), 0)
        if keys:
            release.raw_data = {**raw, "mesh_global_facts": FACT_RANK_CAP}
        elif "mesh_global_facts" in raw:
            release.raw_data = {k: v for k, v in raw.items() if k != "mesh_global_facts"}


def globalFacts(release: Any) -> int:
    """What release facts from the global mesh add to the tiebreak, by annotateGlobalFacts, else 0."""
    from app.services.mesh.globaluse import FACT_RANK_CAP

    raw = getattr(release, "raw_data", None)
    value = raw.get("mesh_global_facts") if isinstance(raw, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= FACT_RANK_CAP else 0


def rankKey(release: Any) -> Tuple[int, int, int]:
    """
    The whole mesh tiebreak, only ever compared after the profile's own score. Confirmations
    first, with release facts several aged global keys agree on counting as one more, then
    whether a member has the release, so mesh peers can join its download, then the members'
    download speed.
    """
    net, speed = tiebreak(release)
    return (net + globalFacts(release), memberHas(release), speed)


def searchHints(signal: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The confirmation counts and speed hint a manual search result shows."""
    signal = signal or {}
    confirm = None
    if any(signal.get(k) for k in ("confirmed", "failed", "wrong")):
        confirm = {
            "confirmed": signal.get("confirmed", 0),
            "failed": signal.get("failed", 0),
            "wrong": signal.get("wrong", 0),
        }
    speed = None
    if signal.get("speed"):
        speed = {"speed": signal["speed"], "seconds": signal["seconds"], "members": signal["speed_members"]}
    return {"mesh_confirm": confirm, "mesh_speed": speed}
