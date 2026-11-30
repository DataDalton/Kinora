"""
Local checks of malware reports from mesh members.

A malware report carries only a hash, so a member could report any torrent. Kinora checks
each reported torrent itself before the report blocks anything:
- the report is queued the moment it arrives, and moved to the front when a reported torrent
  is about to be considered for an automatic download
- a Celery task adds the torrent to qBittorrent with stopCondition MetadataReceived and the
  single tag METADATA_CHECK_TAG. qBittorrent stops it the moment the metadata arrives, before
  any file data can be requested, and the task removes it again without deleting files,
  since it has none
- the file list goes through Kinora's own validator, and only the files Kinora itself always
  forbids count, the same rule that decides whether this instance reports a torrent

Results:
- confirmed, the file list has forbidden files. Automatic downloads skip the torrent.
- unconfirmed, the file list has none. The report stays a warning, and each member's report
  that said executable files is marked contradicted. A report of a fake release cannot be
  contradicted by a file list and is marked unverifiable.
- pending, not checked yet or the metadata could not be read. It stays a warning, and a
  failed fetch is tried again later with a growing delay.

Safety rules:
- only a torrent this instance may share is checked, which leaves out every hash it never
  indexed from a sharing source and every private source or private-flag torrent
- the magnet holds only the hash and the public tracker URLs of a magnet an indexer that may
  share the release listed, never a link and never a tracker of a private or unshared indexer.
  With no such magnet it holds the hash alone
- no check starts while qBittorrent's download queue is full, and few run at once
- a torrent already in qBittorrent is read in place and never removed
- a metadata-only torrent that received any file data is stopped and removed at once
- the WebUI API must know stopCondition, or no check runs
"""

import logging
import urllib.parse
from typing import Any, Dict, List, Optional, Set

import asyncpg

from app.services.download_clients.qbittorrent import METADATA_CHECK_TAG
from app.services.mesh import privacy, reports
from app.services.mesh.records import isInfoHash

logger = logging.getLogger("kinora.mesh")

# Checks waiting for metadata at once, and checks started per run.
MAX_CONCURRENT = 2
STARTS_PER_RUN = 2

# A metadata-only torrent that has no metadata after this long is removed and tried again later.
FETCH_TIMEOUT_SECONDS = 600

# Retries after a failed fetch, with a delay that doubles from the first one up to the cap.
MAX_ATTEMPTS = 8
RETRY_FIRST_MINUTES = 30
RETRY_MAX_MINUTES = 24 * 60

# A torrent already in qBittorrent without metadata is looked at again after this long.
EXISTING_RECHECK_MINUTES = 10

# The first WebUI API version that accepts stopCondition when adding a torrent and exports a
# torrent file, qBittorrent 4.5. Seed help needs both.
STOP_CONDITION_MIN_WEBAPI = (2, 8, 18)

# Forbidden file names kept per check, for the activity log and the settings page.
FORBIDDEN_FILES_KEPT = 20

STOP_CONDITION = "MetadataReceived"


def retryDelayMinutes(attempts: int) -> int:
    return min(RETRY_FIRST_MINUTES * 2 ** max(attempts - 1, 0), RETRY_MAX_MINUTES)


async def enqueue(conn: asyncpg.Connection, infoHash: str) -> None:
    """Queue a reported hash for a check, inside the caller's transaction. A finished check is kept."""
    await conn.execute(
        "INSERT INTO mesh_malware_checks (info_hash) VALUES ($1) ON CONFLICT (info_hash) DO NOTHING", infoHash
    )


async def prioritize(conn: asyncpg.Connection, infoHashes: List[str]) -> None:
    """Move unfinished checks of these hashes to the front, for a torrent about to be considered for download."""
    if infoHashes:
        await conn.execute(
            "UPDATE mesh_malware_checks SET next_attempt_at = (NOW() AT TIME ZONE 'UTC') "
            "WHERE info_hash = ANY($1::text[]) AND state = 'pending' AND next_attempt_at > (NOW() AT TIME ZONE 'UTC')",
            infoHashes,
        )


def evaluateFiles(files: List[Dict[str, Any]]) -> List[str]:
    """The files in a file list that Kinora always forbids, by its own validator rules."""
    from app.services.torrent_validator import TorrentValidator, builtin_executable_files

    report = TorrentValidator().validate_files(files, "movie")
    return builtin_executable_files(report)


def checkMagnet(infoHash: str, storedMagnet: Optional[str]) -> str:
    """A magnet with only the hash and the public UDP and HTTP trackers of the stored magnet."""
    magnet = f"magnet:?xt=urn:btih:{infoHash}"
    if storedMagnet and storedMagnet.lower().startswith("magnet:") and infoHash in storedMagnet.lower():
        query = urllib.parse.urlparse(storedMagnet).query
        for tracker in urllib.parse.parse_qs(query).get("tr", [])[:20]:
            scheme = urllib.parse.urlparse(tracker).scheme.lower()
            if scheme in ("udp", "http", "https"):
                magnet += "&tr=" + urllib.parse.quote(tracker, safe="")
    return magnet


async def _log(conn: asyncpg.Connection, detail: str) -> None:
    from app.services.mesh.membership import logActivity

    await logActivity(conn, None, "system", detail, "malware")


async def recordResult(
    conn: asyncpg.Connection, infoHash: str, files: List[Dict[str, Any]], privateFlag: Optional[bool]
) -> str:
    """Store the outcome of a file list check and mark each member's report. Returns the new state."""
    forbidden = evaluateFiles(files)
    state = "confirmed" if forbidden else "unconfirmed"
    short = reports.shortHash(infoHash)
    if forbidden:
        detail = (
            f"Checked torrent {short} that members reported as malware. Its file list has files Kinora always "
            f"forbids, so automatic downloads skip it"
        )
    else:
        detail = (
            f"Checked torrent {short} that members reported as malware. Its file list has no forbidden files, "
            "so the report only shows as a warning"
        )
    async with conn.transaction():
        await conn.execute(
            """
            UPDATE mesh_malware_checks SET state = $2, checked_at = (NOW() AT TIME ZONE 'UTC'), file_count = $3, forbidden_files = $4,
                detail = $5, added_torrent = FALSE, started_at = NULL
            WHERE info_hash = $1
            """,
            infoHash,
            state,
            len(files),
            forbidden[:FORBIDDEN_FILES_KEPT],
            detail,
        )
        await conn.execute(
            """
            UPDATE mesh_malware_reports SET verdict = CASE
                WHEN $2 THEN 'confirmed' WHEN reason = 'executable' THEN 'contradicted' ELSE 'unverifiable' END
            WHERE info_hash = $1
            """,
            infoHash,
            bool(forbidden),
        )
        if privateFlag:
            await privacy.markPrivateTorrent(conn, infoHash)
        await _log(conn, detail)
    return state


async def _retry(conn: asyncpg.Connection, infoHash: str, detail: str) -> None:
    attempts = await conn.fetchval(
        "UPDATE mesh_malware_checks SET attempts = attempts + 1 WHERE info_hash = $1 RETURNING attempts", infoHash
    )
    attempts = attempts or MAX_ATTEMPTS
    if attempts < MAX_ATTEMPTS:
        detail = f"{detail}. Trying again in {retryDelayMinutes(attempts)} minutes"
    else:
        detail = f"{detail}. No more tries, so the report stays a warning"
    await conn.execute(
        """
        UPDATE mesh_malware_checks SET state = 'unavailable', added_torrent = FALSE, started_at = NULL,
            detail = $2, next_attempt_at = (NOW() AT TIME ZONE 'UTC') + make_interval(mins => $3)
        WHERE info_hash = $1
        """,
        infoHash,
        detail[:1000],
        retryDelayMinutes(attempts),
    )


def _isOwnCheck(torrent: Any) -> bool:
    return set(torrent.tags or []) == {METADATA_CHECK_TAG}


async def _remove(client: Any, torrent: Any) -> None:
    """Remove a metadata-only torrent this check added. Files are never deleted."""
    try:
        await client.pause_torrent(torrent.hash)
    except Exception:
        pass
    await client.delete_torrent(torrent.hash, delete_files=False)


async def _finishFetching(conn: asyncpg.Connection, client: Any) -> Dict[str, int]:
    from app.services.torrent_validator import TorrentValidator

    counts = {"finished": 0, "timed_out": 0}
    validator = TorrentValidator()
    rows = await conn.fetch(
        "SELECT info_hash, started_at, added_torrent FROM mesh_malware_checks WHERE state = 'fetching'"
    )
    now = await conn.fetchval("SELECT (NOW() AT TIME ZONE 'UTC')")
    for row in rows:
        infoHash = row["info_hash"]
        torrent = await client.get_torrent(infoHash)
        if torrent is None:
            await _retry(conn, infoHash, "The metadata-only torrent left qBittorrent before its metadata arrived")
            continue
        ours = row["added_torrent"] and _isOwnCheck(torrent)
        if row["added_torrent"] and not ours:
            # Someone started a real download of this torrent, so it is no longer this check's to remove.
            await conn.execute("UPDATE mesh_malware_checks SET added_torrent = FALSE WHERE info_hash = $1", infoHash)
        if ours and torrent.downloaded:
            await _remove(client, torrent)
            logger.warning(f"The metadata-only check of {infoHash[:8]} received file data, so it was removed at once")
            await _retry(conn, infoHash, "The metadata-only torrent started to receive file data and was removed")
            continue
        if validator.is_metadata_ready(torrent):
            files = await client.get_torrent_files(infoHash)
            if files:
                privateFlag = await client.is_private_torrent(infoHash)
                if ours:
                    await _remove(client, torrent)
                await recordResult(conn, infoHash, files, privateFlag)
                counts["finished"] += 1
                continue
        started = row["started_at"] or now
        if (now - started).total_seconds() >= FETCH_TIMEOUT_SECONDS:
            if ours:
                await _remove(client, torrent)
            await _retry(conn, infoHash, "The metadata could not be read from the swarm")
            counts["timed_out"] += 1
    return counts


async def _queueRoom(client: Any) -> Optional[int]:
    """How many more torrents qBittorrent's download queue lets start, or None when it has no limit."""
    from app.services.download_clients.base import TorrentState

    prefs = await client.get_preferences()
    if not prefs or not prefs.get("queueing_enabled"):
        return None
    limit = prefs.get("max_active_downloads", -1)
    if not isinstance(limit, int) or limit < 0:
        return None
    active = sum(1 for t in await client.get_torrents(filter="downloading") if t.state == TorrentState.DOWNLOADING)
    return max(limit - active, 0)


async def _checkMagnets(conn: asyncpg.Connection, infoHashes: List[str], policy: Dict[str, Any]) -> Dict[str, str]:
    """
    Per hash, the stored magnet of a release row whose own indexer listed it and may share it,
    so the trackers a check announces to never come from a private or unshared indexer.
    """
    rows = await conn.fetch(
        """
        SELECT info_hash, indexer, magnet_link FROM releases
        WHERE info_hash = ANY($1::text[]) AND magnet_link IS NOT NULL AND mesh_origin_key IS NULL
          AND NOT private_torrent AND mesh_source = indexer
        ORDER BY info_hash, id
        """,
        infoHashes,
    )
    found: Dict[str, str] = {}
    for row in rows:
        if row["info_hash"] not in found and privacy.indexerSharesIn(policy, row["indexer"], None):
            found[row["info_hash"]] = row["magnet_link"]
    return found


async def _startDue(conn: asyncpg.Connection, client: Any) -> Dict[str, int]:
    counts = {"started": 0, "read_in_place": 0, "deferred": 0, "not_shareable": 0}
    fetching = await conn.fetchval("SELECT COUNT(*) FROM mesh_malware_checks WHERE state = 'fetching'")
    slots = min(MAX_CONCURRENT - fetching, STARTS_PER_RUN)
    if slots <= 0:
        return counts
    due = await conn.fetch(
        """
        SELECT c.info_hash FROM mesh_malware_checks c
        WHERE c.state IN ('pending', 'unavailable') AND c.next_attempt_at <= (NOW() AT TIME ZONE 'UTC') AND c.attempts < $1
        ORDER BY c.next_attempt_at LIMIT 50
        """,
        MAX_ATTEMPTS,
    )
    if not due:
        return counts
    policy = await privacy.sharingPolicy(conn)
    shareable = await privacy.shareableHashes(conn, [r["info_hash"] for r in due], policy)
    waiting = [r for r in due if r["info_hash"] in shareable and isInfoHash(r["info_hash"])]
    waitingHashes = {r["info_hash"] for r in waiting}
    skipped = [r["info_hash"] for r in due if r["info_hash"] not in waitingHashes]
    if skipped:
        counts["not_shareable"] = len(skipped)
        await conn.execute(
            """
            UPDATE mesh_malware_checks SET detail = $2, next_attempt_at = (NOW() AT TIME ZONE 'UTC') + INTERVAL '1 hour'
            WHERE info_hash = ANY($1::text[])
            """,
            skipped,
            "Not checked. Kinora only checks torrents it found on a source it shares, never private ones",
        )
    if not waiting:
        return counts

    version = await client.webapi_version()
    if version is None or version < STOP_CONDITION_MIN_WEBAPI:
        logger.info("qBittorrent is too old to add a torrent for its metadata only, so malware reports stay warnings")
        return counts
    room = await _queueRoom(client)
    if room is not None:
        if room <= 0:
            counts["deferred"] = len(waiting)
            return counts
        slots = min(slots, room)

    magnets = await _checkMagnets(conn, sorted(waitingHashes), policy)
    for row in waiting:
        if counts["started"] >= slots:
            break
        infoHash = row["info_hash"]
        existing = await client.get_torrent(infoHash)
        if existing is not None:
            files = await client.get_torrent_files(infoHash) if existing.size else []
            if files:
                await recordResult(conn, infoHash, files, await client.is_private_torrent(infoHash))
                counts["read_in_place"] += 1
            else:
                await conn.execute(
                    "UPDATE mesh_malware_checks SET next_attempt_at = (NOW() AT TIME ZONE 'UTC') + make_interval(mins => $2) "
                    "WHERE info_hash = $1",
                    infoHash,
                    EXISTING_RECHECK_MINUTES,
                )
            continue
        claimed = await conn.fetchval(
            """
            UPDATE mesh_malware_checks SET state = 'fetching', started_at = (NOW() AT TIME ZONE 'UTC'), added_torrent = TRUE,
                detail = 'Reading the file list from the swarm'
            WHERE info_hash = $1 AND state IN ('pending', 'unavailable') RETURNING 1
            """,
            infoHash,
        )
        if not claimed:
            continue
        try:
            await client.add_torrent(
                checkMagnet(infoHash, magnets.get(infoHash)),
                tags=[METADATA_CHECK_TAG],
                known_hash=infoHash,
                stop_condition=STOP_CONDITION,
            )
            counts["started"] += 1
        except Exception as e:
            await _retry(conn, infoHash, f"qBittorrent did not take the metadata-only torrent. {type(e).__name__}")
    return counts


async def _sweepOrphans(conn: asyncpg.Connection, client: Any) -> int:
    """Remove metadata-only torrents with no check waiting on them, such as after a restart. Files are never deleted."""
    torrents = await client.get_torrents(tag=METADATA_CHECK_TAG)
    if not torrents:
        return 0
    tracked: Set[str] = {
        r["info_hash"]
        for r in await conn.fetch(
            "SELECT info_hash FROM mesh_malware_checks WHERE state = 'fetching' AND added_torrent"
        )
    }
    removed = 0
    for torrent in torrents:
        if torrent.hash.lower() not in tracked and _isOwnCheck(torrent) and not torrent.downloaded:
            await _remove(client, torrent)
            removed += 1
    return removed


async def runChecks(conn: asyncpg.Connection, client: Any) -> Dict[str, Any]:
    """One pass over the malware checks. Short, it never waits for metadata."""
    settings = await reports.featureSettings(conn)
    if not reports.featureOn(settings, "malware", use=True):
        return {"status": "skipped", "reason": "malware reports are off"}
    result: Dict[str, Any] = {"status": "success"}
    result.update(await _finishFetching(conn, client))
    result["orphans_removed"] = await _sweepOrphans(conn, client)
    result.update(await _startDue(conn, client))
    return result


async def runOnce() -> Dict[str, Any]:
    """Run one pass with the configured qBittorrent client. Never raises."""
    from app.db import get_pool
    from app.services.download_clients.qbittorrent import get_qbittorrent_client

    try:
        client = await get_qbittorrent_client()
        if not client:
            return {"status": "skipped", "reason": "qBittorrent not configured"}
        pool = await get_pool()
        async with pool.acquire() as conn:
            return await runChecks(conn, client)
    except Exception as e:
        logger.warning(f"Mesh malware checks failed. {type(e).__name__} {e}")
        return {"status": "error", "message": str(e)}


def verificationLabel(state: Optional[str]) -> str:
    """confirmed, unconfirmed or pending, as the search badge shows it."""
    return state if state in ("confirmed", "unconfirmed") else "pending"
