"""
Playback problems players report per file, and the releases they flag.

The web player and the TV app report three kinds of problem with the play session they saw it
in:
- decode, the player could not decode the picture or sound of the stream.
- segment, a stream segment failed to load with a server error or could not be parsed.
- stall, playback stood still for a long time while the player waited for data.

Each session keeps one row per file and kind with how often it saw the problem. A file counts
the sessions that saw a decode or segment problem, and the sessions that stalled near the
same moment as another session, since a stall that moves around is the network or the server
rather than the file. Once FLAG_SESSIONS sessions count, the file's release is flagged and the
admins get a notification. Flagging changes nothing in the library. An admin then downloads a
replacement, which blocklists the release for the item and searches again through the usual
profile rules, or dismisses the flag. A dismissed flag comes back only after FLAG_SESSIONS more
sessions count. Kinora never deletes or blocklists anything without that confirmation.
"""

import logging
from typing import Any, Dict, List, Optional, Sequence

from app.services import hash_blocklist
from app.services.library_tie_ins import release_files
from app.services.notifications import FILE_HEALTH_PREFIX

logger = logging.getLogger(__name__)

REPORT_KINDS = ("decode", "segment", "stall")
CLIENTS = ("web", "tv")
# Sessions that must count before a release is flagged.
FLAG_SESSIONS = 3
# Stalls of different sessions this close together count as the same place in the file.
STALL_NEAR_SECONDS = 30.0
# Sessions that must stall near the same moment before their stalls count.
STALL_SESSIONS = 2
DETAIL_MAX_CHARS = 200
REPLACEMENT_REASON = "Playback problems in several sessions"

KIND_LABELS = {
    "decode": "could not be decoded",
    "segment": "had broken stream segments",
    "stall": "stalled at the same place",
}


def countedSessions(reports: Sequence[Dict[str, Any]]) -> List[str]:
    """
    The sessions whose reports count toward the flag, sorted. A decode or segment report
    always counts. A stall counts when another session stalled within STALL_NEAR_SECONDS.
    """
    counted = {r["play_session_id"] for r in reports if r["kind"] in ("decode", "segment")}
    stalls = [
        (r["play_session_id"], float(r["position_seconds"]))
        for r in reports
        if r["kind"] == "stall" and r.get("position_seconds") is not None
    ]
    for session, position in stalls:
        near = {other for other, at in stalls if abs(at - position) <= STALL_NEAR_SECONDS}
        if len(near) >= STALL_SESSIONS:
            counted.add(session)
    return sorted(counted)


async def _reports(conn, fileId: int) -> List[Dict[str, Any]]:
    rows = await conn.fetch(
        "SELECT play_session_id, kind, client, position_seconds, occurrences, first_at, last_at "
        "FROM file_health_reports WHERE media_file_id = $1",
        fileId,
    )
    return [dict(row) for row in rows]


async def recordReport(
    conn,
    fileId: int,
    playSessionId: str,
    kind: str,
    client: str,
    userId: Optional[int],
    position: Optional[float],
    detail: Optional[str],
) -> Dict[str, Any]:
    """
    Store one report and flag the file's release once enough sessions count. Returns whether
    the file is flagged now and whether this report flagged it.
    """
    if kind not in REPORT_KINDS or client not in CLIENTS:
        raise ValueError(f"unknown report {kind} from {client}")
    detail = (detail or "").strip()[:DETAIL_MAX_CHARS] or None
    async with conn.transaction():
        await conn.execute(
            """
            INSERT INTO file_health_reports
                (media_file_id, play_session_id, kind, client, user_id, position_seconds, detail)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            ON CONFLICT (media_file_id, play_session_id, kind) DO UPDATE SET
                occurrences = file_health_reports.occurrences + 1, last_at = NOW(),
                detail = COALESCE(EXCLUDED.detail, file_health_reports.detail)
            """,
            fileId,
            playSessionId,
            kind,
            client,
            userId,
            position,
            detail,
        )
        await conn.execute(
            "INSERT INTO file_health (media_file_id) VALUES ($1) ON CONFLICT (media_file_id) DO NOTHING", fileId
        )
        state = await conn.fetchrow(
            "SELECT flagged_at, dismissed_sessions FROM file_health WHERE media_file_id = $1 FOR UPDATE", fileId
        )
        counted = len(countedSessions(await _reports(conn, fileId)))
        newlyFlagged = state["flagged_at"] is None and counted >= state["dismissed_sessions"] + FLAG_SESSIONS
        if newlyFlagged:
            await conn.execute(
                "UPDATE file_health SET flagged_at = NOW(), updated_at = NOW() WHERE media_file_id = $1", fileId
            )
    if newlyFlagged:
        await _notifyFlagged(conn, fileId, counted)
    return {"flagged": state["flagged_at"] is not None or newlyFlagged, "newlyFlagged": newlyFlagged}


async def _itemLabel(conn, fileId: int) -> Dict[str, Any]:
    """The title of what a file plays, as Title or Show S01E06, with its item."""
    row = await conn.fetchrow(
        """
        SELECT mf.media_type, mf.media_id, mf.file_path,
               COALESCE(m.title, s.title, a.title) AS title,
               e.id AS episode_id, e.season_number AS season, e.episode_number AS episode,
               ae.id AS anime_episode_id, ae.episode_number AS absolute
        FROM media_files mf
        LEFT JOIN movies m ON mf.media_type = 'movie' AND m.id = mf.media_id
        LEFT JOIN shows s ON mf.media_type = 'show' AND s.id = mf.media_id
        LEFT JOIN anime a ON mf.media_type = 'anime' AND a.id = mf.media_id
        LEFT JOIN episodes e ON mf.media_type = 'show' AND e.file_path = mf.file_path
        LEFT JOIN anime_episodes ae ON mf.media_type = 'anime' AND ae.file_path = mf.file_path
        WHERE mf.id = $1
        """,
        fileId,
    )
    if row is None:
        return {"title": "A file", "mediaType": None, "mediaId": None}
    title = row["title"] or "A file"
    if row["episode"] is not None:
        title = f"{title} S{row['season'] or 0:02d}E{row['episode']:02d}"
    elif row["absolute"] is not None:
        title = f"{title} episode {row['absolute']}"
    return {
        "title": title,
        "mediaType": row["media_type"],
        "mediaId": row["media_id"],
        "episodeId": row["episode_id"],
        "animeEpisodeId": row["anime_episode_id"],
        "filePath": row["file_path"],
    }


async def _notifyFlagged(conn, fileId: int, sessions: int) -> None:
    from app.services.notifications import SEVERITY_WARNING, create_notification

    try:
        label = await _itemLabel(conn, fileId)
        await create_notification(
            f"{FILE_HEALTH_PREFIX}{fileId}",
            f"Playback problems with {label['title']}",
            f"Players reported problems with this file in {sessions} sessions. "
            "Open Folder health to download a replacement or dismiss the warning.",
            SEVERITY_WARNING,
            {"file_id": fileId},
            conn=conn,
        )
    except Exception as e:
        logger.warning(f"Could not send the file health notification for file {fileId}. {e}")


async def flaggedFiles(conn) -> List[Dict[str, Any]]:
    """Every flagged file with what reported it, its release and whether a replacement is downloading."""
    rows = await conn.fetch("""
        SELECT fh.media_file_id, fh.flagged_at, fh.replacement_requested_at
        FROM file_health fh JOIN media_files mf ON mf.id = fh.media_file_id
        WHERE fh.flagged_at IS NOT NULL
        ORDER BY fh.flagged_at DESC
        """)
    result = []
    for row in rows:
        result.append(await describeFile(conn, row["media_file_id"], dict(row)))
    return result


async def describeFile(conn, fileId: int, state: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if state is None:
        found = await conn.fetchrow(
            "SELECT flagged_at, replacement_requested_at FROM file_health WHERE media_file_id = $1", fileId
        )
        state = dict(found) if found else {}
    reports = await _reports(conn, fileId)
    kinds: Dict[str, int] = {}
    for report in reports:
        kinds[report["kind"]] = kinds.get(report["kind"], 0) + 1
    label = await _itemLabel(conn, fileId)
    release = await release_files.releaseOfFile(conn, fileId)
    downloading = False
    if label.get("mediaType") and label.get("mediaId"):
        downloading = bool(
            await conn.fetchval(
                "SELECT 1 FROM download_history WHERE media_type = $1 AND media_id = $2 "
                "AND status IN ('pending', 'downloading', 'processing') LIMIT 1",
                label["mediaType"],
                label["mediaId"],
            )
        )
    return {
        "fileId": fileId,
        "title": label["title"],
        "mediaType": label.get("mediaType"),
        "mediaId": label.get("mediaId"),
        "filePath": label.get("filePath"),
        "flaggedAt": state.get("flagged_at"),
        "replacementRequestedAt": state.get("replacement_requested_at"),
        "replacementDownloading": downloading,
        "sessions": len({r["play_session_id"] for r in reports}),
        "countedSessions": len(countedSessions(reports)),
        "reports": {kind: kinds.get(kind, 0) for kind in REPORT_KINDS},
        "lastReportAt": max((r["last_at"] for r in reports), default=None),
        "release": ({"infoHash": release["info_hash"], "title": release.get("release_title")} if release else None),
    }


async def dismiss(conn, fileId: int) -> bool:
    """Clear a file's flag. It comes back once FLAG_SESSIONS more sessions count."""
    counted = len(countedSessions(await _reports(conn, fileId)))
    status = await conn.execute(
        "UPDATE file_health SET flagged_at = NULL, dismissed_at = NOW(), dismissed_sessions = $2, updated_at = NOW() "
        "WHERE media_file_id = $1 AND flagged_at IS NOT NULL",
        fileId,
        counted,
    )
    return status.endswith(" 1")


async def blocklistRelease(conn, fileId: int) -> Dict[str, Any]:
    """
    Blocklist the release of a flagged file for its item, by hash and by title, so the
    replacement search passes over it. The hash entry carries the title, so a title entry of
    its own is added only when the hash was already blocklisted under another title. Returns
    whether the hash and the title are blocklisted for the item now.
    """
    release = await release_files.releaseOfFile(conn, fileId)
    if release is None:
        return {"byHash": False, "byTitle": False, "infoHash": None}
    mediaType, mediaId = release["media_type"], release["media_id"]
    title = release.get("release_title")
    await hash_blocklist.blockHash(
        conn,
        release["info_hash"],
        title,
        REPLACEMENT_REASON,
        mediaType,
        mediaId,
        scope=hash_blocklist.SCOPE_ITEM,
    )
    byTitle = False
    if title:
        exists = await conn.fetchval(
            "SELECT 1 FROM blocklist WHERE media_type = $1 AND media_id = $2 AND release_title = $3 LIMIT 1",
            mediaType,
            mediaId,
            title,
        )
        if not exists:
            await conn.execute(
                "INSERT INTO blocklist (media_type, media_id, release_title, reason) VALUES ($1, $2, $3, $4)",
                mediaType,
                mediaId,
                title,
                REPLACEMENT_REASON,
            )
        byTitle = True
    byHash = await hash_blocklist.isHashBlocked(conn, release["info_hash"], mediaType, mediaId)
    return {"byHash": byHash, "byTitle": byTitle, "infoHash": release["info_hash"]}


async def markReplacementRequested(conn, fileId: int, userId: Optional[int]) -> None:
    await conn.execute(
        "UPDATE file_health SET replacement_requested_at = NOW(), replacement_requested_by = $2, updated_at = NOW() "
        "WHERE media_file_id = $1",
        fileId,
        userId,
    )
