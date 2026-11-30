"""
Holding an automatic download while a fresh malware report on it is checked.

A malware report from an invite member or a global node carries only a hash, and only
Kinora's own check of the torrent's file list decides it, see verify. A report that arrives
just before an automatic download would otherwise only warn. So once automatic selection has
picked a release, gate looks at it once more:
- with the global mesh in use for malware reports and its node running, the record lookup of
  the torrent's key position is queued when it was not asked lately, and given LOOKUP_WAIT_SECONDS to
  finish, so a report on its way is seen. The wait listens for the lookup's NOTIFY on a
  connection straight to PostgreSQL, since the pool's PgBouncer in transaction mode drops them
- only global reports whose keys weigh globaluse.REPORT_MIN_WEIGHT together count here
- a report whose local check is still pending makes Kinora take the next release the profile
  scores the same that has no report at all, by the same mesh tiebreak
- with no such release, the download is held in mesh_download_holds and the check moves to
  the front of its queue. resolve releases the hold once the check found no forbidden files or
  the report is gone, blocks the release once the check confirmed the report, and lets the
  download go ahead with the warning as before once HOLD_MINUTES passed. Each outcome makes the
  item due for its next automatic search, see tasks.mesh_verify
- a hold that ran out is never held again for the same item and torrent, also when its time
  ran out before the settling pass saw it

Manual downloads never come here. They keep the warning and the user's choice, see the search
endpoint. Every step is written to the mesh activity log in plain words, and held downloads
show on the activity page.
"""

import asyncio
import logging
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Optional

import asyncpg

from app.services.mesh import reports
from app.services.mesh.records import isInfoHash
from app.services import media_types
from app.services.media_status import ACTIVE_DOWNLOAD_SQL

logger = logging.getLogger("kinora.mesh")

# Minutes a download is held at most before it goes ahead with the warning.
HOLD_MINUTES = 30
# Seconds automatic selection waits for the record lookup of the chosen torrent's key position. It
# listens on LOOKUP_DONE_CHANNEL, which a trigger on mesh_global_lookups notifies with the hash
# once a lookup is done, and checks every LOOKUP_POLL_SECONDS when it cannot listen. While it
# listens it still checks every LOOKUP_RECHECK_SECONDS, so a notification it never receives,
# such as one sent on another database, only delays it by that much.
LOOKUP_WAIT_SECONDS = 20.0
LOOKUP_POLL_SECONDS = 1.0
LOOKUP_RECHECK_SECONDS = 2.0
LOOKUP_DONE_CHANNEL = "mesh_global_lookup_done"
# The mesh node counts as running while its global heartbeat is at most this old.
NODE_FRESH_SECONDS = 90
# Resolved holds the activity page lists, and for how many hours.
RECENT_HOURS = 24
RECENT_LIMIT = 50


def _hashOf(release: Any) -> str:
    return (getattr(release, "info_hash", None) or "").lower()


def _titleOf(release: Any) -> str:
    return (getattr(release, "title", None) or "an unnamed release")[:300]


async def _log(conn: asyncpg.Connection, detail: str) -> None:
    from app.services.mesh.membership import logActivity

    await logActivity(conn, None, "system", detail, "malware")


async def _waitForShardLookup(conn: asyncpg.Connection, infoHash: str, settings: Dict[str, Any]) -> None:
    """Queue the record lookup of a torrent's key position before it is downloaded and wait a short while for it."""
    from app.services.mesh import globaluse

    if not globaluse.useOn(settings, "malware"):
        return
    alive = await conn.fetchval(
        "SELECT global_status_at > (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $1) FROM mesh_settings WHERE id = 1",
        float(NODE_FRESH_SECONDS),
    )
    if not alive:
        return
    await globaluse.requestReports(conn, [infoHash])

    async def lookupOpen() -> bool:
        return bool(
            await conn.fetchval(
                "SELECT COUNT(*) FROM mesh_global_lookups WHERE info_hash = $1 AND mode IN ('rec', 'peer') "
                "AND done_at IS NULL AND requested_at > (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $2)",
                infoHash,
                float(LOOKUP_WAIT_SECONDS * 6),
            )
        )

    loop = asyncio.get_running_loop()
    deadline = loop.time() + LOOKUP_WAIT_SECONDS
    listener = None
    finished = asyncio.Event()
    try:
        listener = await _openListener()
        await listener.add_listener(
            LOOKUP_DONE_CHANNEL, lambda _c, _pid, _channel, payload: finished.set() if payload == infoHash else None
        )
    except Exception as e:
        logger.info(f"Could not listen for finished record lookups, so the wait checks every second. {e}")
        if listener is not None:
            await _closeListener(listener)
        listener = None
    try:
        # The lookup is checked once the listener is in place, so one that finishes in between is never missed.
        while await lookupOpen():
            remaining = deadline - loop.time()
            if remaining <= 0:
                return
            if listener is None:
                await asyncio.sleep(min(LOOKUP_POLL_SECONDS, remaining))
                continue
            finished.clear()
            try:
                await asyncio.wait_for(finished.wait(), min(LOOKUP_RECHECK_SECONDS, remaining))
            except TimeoutError:
                continue
    finally:
        if listener is not None:
            await _closeListener(listener)


async def _openListener() -> asyncpg.Connection:
    """
    A connection straight to PostgreSQL for LISTEN. The pool goes through PgBouncer in
    transaction mode, which hands each statement any server connection and drops notifications.
    """
    from app.db.connection import getDirectDsn

    return await asyncpg.connect(
        getDirectDsn(), ssl=False, timeout=5, server_settings={"application_name": "kinora-mesh-holds"}
    )


async def _closeListener(conn: asyncpg.Connection) -> None:
    try:
        await conn.close(timeout=2)
    except Exception:
        conn.terminate()


async def _expire(conn: asyncpg.Connection, infoHash: str, mediaType: str, mediaId: int, title: str) -> None:
    updated = await conn.fetchval(
        "UPDATE mesh_download_holds SET state = 'expired', resolved_at = (NOW() AT TIME ZONE 'UTC') "
        "WHERE info_hash = $1 AND media_type = $2 AND media_id = $3 AND state = 'held' RETURNING 1",
        infoHash,
        mediaType,
        mediaId,
    )
    if updated:
        await _log(conn, _expiredDetail(title))


def _expiredDetail(title: str) -> str:
    return (
        f"Kinora's check of {title} did not finish within {HOLD_MINUTES} minutes, so its automatic "
        "download goes ahead with the malware warning"
    )


def holdReason(title: str) -> str:
    return (
        f"Held the automatic download of {title} because a malware report on it arrived and Kinora's own "
        "check of its file list has not finished. It goes ahead once the check finds no forbidden files, "
        f"is blocked if the check finds some, and goes ahead with a warning after {HOLD_MINUTES} minutes"
    )


async def gate(
    conn: asyncpg.Connection,
    release: Any,
    candidates: Iterable[Any],
    score: Callable[[Any], Any],
    rank: Callable[[Any], Any],
    mediaType: Optional[str],
    mediaId: Optional[int],
    prepare: Callable[[Any], Awaitable[bool]],
) -> Optional[Any]:
    """
    The release an automatic download should take, or None while it is held. candidates are
    the releases selection let through, score gives the profile's score and rank the mesh
    tiebreak, and prepare readies an alternative for download, false when it may not be taken.
    """
    infoHash = _hashOf(release)
    if not isInfoHash(infoHash) or mediaType not in media_types.DOWNLOAD_KEYS or not mediaId:
        return release
    settings = await reports.featureSettings(conn)
    if not reports.featureOn(settings, "malware", use=True):
        return release
    await _waitForShardLookup(conn, infoHash, settings)
    report = (await reports.malwareReports(conn, [infoHash])).get(infoHash)
    if not reports.malwareCounts(report) or report["verification"] != "pending":
        return release
    previous = await conn.fetchrow(
        "SELECT state, hold_until > (NOW() AT TIME ZONE 'UTC') AS active FROM mesh_download_holds "
        "WHERE info_hash = $1 AND media_type = $2 AND media_id = $3",
        infoHash,
        mediaType,
        mediaId,
    )
    if previous is not None and previous["state"] == "expired":
        return release
    if previous is not None and previous["state"] == "held":
        if previous["active"]:
            return None
        # Its time ran out before the settling pass saw it, so it goes ahead and is never held again.
        await _expire(conn, infoHash, mediaType, mediaId, _titleOf(release))
        return release

    chosenScore = score(release)
    seen = {infoHash}
    equal = []
    for candidate in candidates:
        candidateHash = _hashOf(candidate)
        if not isInfoHash(candidateHash) or candidateHash in seen:
            continue
        seen.add(candidateHash)
        if score(candidate) == chosenScore:
            equal.append(candidate)
    reported = await reports.malwareReports(conn, [_hashOf(c) for c in equal]) if equal else {}
    for alternative in sorted(equal, key=lambda c: (rank(c), getattr(c, "seeders", 0) or 0), reverse=True):
        if _hashOf(alternative) in reported:
            continue
        if not await prepare(alternative):
            continue
        await _log(
            conn,
            f"A malware report on {_titleOf(release)} arrived before its automatic download, so Kinora took "
            f"{_titleOf(alternative)} instead, which the profile scores the same and nobody reported",
        )
        return alternative

    from app.services.mesh import verify

    title = _titleOf(release)
    reason = holdReason(title)
    await conn.execute(
        """
        INSERT INTO mesh_download_holds (info_hash, media_type, media_id, title, reason, state, held_at, hold_until)
        VALUES ($1, $2, $3, $4, $5, 'held', (NOW() AT TIME ZONE 'UTC'), (NOW() AT TIME ZONE 'UTC') + make_interval(mins => $6))
        ON CONFLICT (info_hash, media_type, media_id) DO UPDATE SET
            title = EXCLUDED.title, reason = EXCLUDED.reason, state = 'held', held_at = (NOW() AT TIME ZONE 'UTC'),
            hold_until = EXCLUDED.hold_until, resolved_at = NULL
        """,
        infoHash,
        mediaType,
        mediaId,
        title,
        reason,
        HOLD_MINUTES,
    )
    await verify.enqueue(conn, infoHash)
    await verify.prioritize(conn, [infoHash])
    await _log(conn, reason)
    return None


async def resolve(conn: asyncpg.Connection) -> List[Dict[str, Any]]:
    """
    Settle the holds whose check finished, whose report is gone or whose time ran out, and
    return each settled item as media_type and media_id, so its next automatic search runs.
    """
    rows = await conn.fetch("""
        SELECT h.id, h.info_hash, h.media_type, h.media_id, h.title, h.hold_until <= (NOW() AT TIME ZONE 'UTC') AS due, c.state AS check_state
        FROM mesh_download_holds h LEFT JOIN mesh_malware_checks c ON c.info_hash = h.info_hash
        WHERE h.state = 'held' ORDER BY h.held_at
        """)
    if not rows:
        return []
    reported = {
        infoHash: report
        for infoHash, report in (await reports.malwareReports(conn, [r["info_hash"] for r in rows])).items()
        if reports.malwareCounts(report)
    }
    settled = []
    for row in rows:
        title = row["title"] or "an unnamed release"
        if row["check_state"] == "confirmed":
            state = "blocked"
            detail = (
                f"Kinora's check found forbidden files in {title}, so its held automatic download was "
                "blocked and the next search picks another release"
            )
        elif row["check_state"] == "unconfirmed" or row["info_hash"] not in reported:
            state = "released"
            detail = f"Kinora's check found no forbidden files in {title}, so its held automatic download goes ahead"
            if row["info_hash"] not in reported and row["check_state"] != "unconfirmed":
                detail = f"The malware report on {title} is gone, so its held automatic download goes ahead"
        elif row["due"]:
            state = "expired"
            detail = _expiredDetail(title)
        else:
            continue
        updated = await conn.fetchval(
            "UPDATE mesh_download_holds SET state = $2, resolved_at = (NOW() AT TIME ZONE 'UTC') WHERE id = $1 AND state = 'held' RETURNING 1",
            row["id"],
            state,
        )
        if not updated:
            continue
        await _log(conn, detail)
        table = media_types.itemTable(row["media_type"])
        if table:
            await conn.execute(f"UPDATE {table} SET last_search_at = NULL WHERE id = $1", row["media_id"])
        settled.append({"media_type": row["media_type"], "media_id": row["media_id"], "state": state})
    return settled


async def searchableNow(conn: asyncpg.Connection, item: Dict[str, Any]) -> bool:
    """Whether a settled item can be searched again right away, a movie with no file or a wanted album, neither downloading."""
    if item["media_type"] == "movie":
        sql = f"SELECT 1 FROM movies WHERE id = $1 AND has_file = FALSE AND status NOT IN {ACTIVE_DOWNLOAD_SQL}"
    elif item["media_type"] == "album":
        sql = "SELECT 1 FROM albums WHERE id = $1 AND status = 'wanted'"
    else:
        return False
    return bool(await conn.fetchval(sql, item["media_id"]))


async def listHolds(conn: asyncpg.Connection) -> List[Dict[str, Any]]:
    """Downloads held now, and those settled within RECENT_HOURS, newest first, for the activity page."""
    rows = await conn.fetch(
        """
        SELECT id, info_hash, media_type, media_id, title, reason, state, held_at, hold_until, resolved_at
        FROM mesh_download_holds
        WHERE state = 'held' OR resolved_at > (NOW() AT TIME ZONE 'UTC') - make_interval(hours => $1)
        ORDER BY (state = 'held') DESC, COALESCE(resolved_at, held_at) DESC LIMIT $2
        """,
        RECENT_HOURS,
        RECENT_LIMIT,
    )
    return [dict(r) for r in rows]
