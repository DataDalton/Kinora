"""
Quote search over the library's text subtitles.

indexFile reads the text subtitle tracks of one media_files row into subtitle_cues, one row per
line with its start and end, and records the file's subtitle_indexed_at. A file holds at most
one indexed track per language. Sidecars come before embedded tracks, full tracks before
hearing impaired ones, and forced tracks are left out since they carry only a few lines.
Sidecars are read from disk. Embedded tracks are copied out with ffmpeg, which reads the whole
video, so the backfill copies them only while media analysis is on and the background work
governor has room. A file whose embedded tracks had to wait keeps no subtitle_indexed_at and is visited
again.

A track is read again only when its signature changes. A sidecar's signature is its size and
modification time, an embedded track's the video's size and modification time with the stream.

searchQuotes looks a line up through the GIN index on the cues' tsvector. The words of the
query must follow each other the way they were typed, and when no line has them in that order,
lines holding every word are returned. Results are cards of the items with the moment to play
from, through the viewer's permissions and content filter.
"""

import asyncio
import logging
import os
import re
import tempfile
import shutil
from typing import Any, Dict, List, Optional, Tuple

import asyncpg

from app.services.subtitles import tracks as subtitleTracks
from app.services.watch import cards as watchCards
from app.services.watch.cards import Viewer

logger = logging.getLogger(__name__)

# Owner type of a media_files row, the table of its playable items and their playable type.
PLAYABLE_OWNERS = {
    "movie": None,
    "show": ("episodes", "episode"),
    "anime": ("anime_episodes", "anime_episode"),
}
TEXT_FORMATS = (subtitleTracks.FORMAT_TEXT, subtitleTracks.FORMAT_ASS)
# Codecs whose tracks are text, as ffprobe and the sidecar listing name them.
TEXT_CODECS = sorted({"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text"} | set(subtitleTracks.ASS_CODECS))
# Longest text kept of one line, and most lines kept of one track.
MAX_CUE_LENGTH = 500
MAX_CUES = 20000
# Largest sidecar read, in bytes.
MAX_SIDECAR_BYTES = 20 * 1024 * 1024
# Seconds an ffmpeg copy of an embedded track may take.
EXTRACT_TIMEOUT_SECONDS = 15 * 60
# Encodings tried in order when a sidecar is not UTF-8.
FALLBACK_ENCODINGS = ("utf-8-sig", "cp1252", "latin-1")

MAX_QUERY_LENGTH = 200
MIN_QUERY_LENGTH = 2
MAX_RESULTS = 60
# Best ranked matching lines read, so a common word never turns the whole index into cards.
MAX_MATCHES = 2000
# Lines shown per item at most.
PER_ITEM = 3
# Seconds played before the line starts, so the line is heard in its context.
LEAD_SECONDS = 2.0

# Seconds between a file write and the index task it queues.
QUEUE_DELAY_SECONDS = 60
TASK_PRIORITY = 9

_TAG_PATTERN = re.compile(r"<[^>]+>|\{[^}]*\}")
_SPACE_PATTERN = re.compile(r"\s+")


class DeferredTrack(Exception):
    """An embedded track that may not be copied out now."""


# Reading subtitle text


def cleanText(text: str) -> str:
    """One line of plain text, without markup and with single spaces."""
    text = _TAG_PATTERN.sub("", text or "").replace("\\N", " ").replace("\\n", " ")
    return _SPACE_PATTERN.sub(" ", text).strip()[:MAX_CUE_LENGTH]


def decodeSubtitle(raw: bytes) -> str:
    for encoding in FALLBACK_ENCODINGS:
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def parseCues(text: str) -> List[Tuple[int, int, str]]:
    """(start ms, end ms, text) of every spoken line of SubRip, WebVTT, ASS or SSA text, in time order."""
    import pysubs2

    try:
        subtitles = pysubs2.SSAFile.from_string(text)
    except Exception as error:
        logger.info(f"A subtitle could not be read. {error}")
        return []
    cues = []
    for event in subtitles:
        if event.is_comment or event.is_drawing:
            continue
        line = cleanText(event.plaintext)
        if not line or event.end < event.start:
            continue
        cues.append((max(0, int(event.start)), max(0, int(event.end)), line))
        if len(cues) >= MAX_CUES:
            break
    cues.sort(key=lambda cue: (cue[0], cue[1]))
    return cues


def readSidecar(path: str) -> List[Tuple[int, int, str]]:
    if os.path.getsize(path) > MAX_SIDECAR_BYTES:
        return []
    with open(path, "rb") as source:
        return parseCues(decodeSubtitle(source.read()))


async def readEmbedded(videoPath: str, streamIndex: int) -> List[Tuple[int, int, str]]:
    """Copy one embedded text track out as SubRip and read its lines."""
    from app.services.subtitles import sync

    workDir = tempfile.mkdtemp(prefix="kinora-quotes-")
    try:
        output = os.path.join(workDir, "track.srt")
        await sync.runCommand(sync.extractCommand(videoPath, streamIndex, output), EXTRACT_TIMEOUT_SECONDS)
        return await asyncio.to_thread(readSidecar, output)
    finally:
        shutil.rmtree(workDir, ignore_errors=True)


# Choosing tracks


def _fileSignature(path: str) -> Optional[str]:
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return f"{stat.st_size}:{stat.st_mtime_ns}"


def chooseTracks(streams: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """The text tracks to index, one per language, best first by the module's order."""
    candidates = []
    for stream in streams or []:
        if stream.get("type") != "subtitle" or stream.get("forced"):
            continue
        if subtitleTracks.subtitleFormat(stream) not in TEXT_FORMATS:
            continue
        key = subtitleTracks.trackKey(stream)
        if not key:
            continue
        candidates.append(stream)
    candidates.sort(key=lambda stream: (0 if stream.get("external") else 1, 1 if stream.get("hearingImpaired") else 0))
    chosen: Dict[str, Dict[str, Any]] = {}
    for stream in candidates:
        language = (stream.get("language") or "und").lower()
        chosen.setdefault(language, stream)
    return list(chosen.values())


async def playableOf(conn, fileRow: Dict[str, Any]) -> Optional[Tuple[str, int]]:
    """The playable item a media_files row plays as, or None for files Watch mode does not play."""
    ownerType = fileRow["media_type"]
    if ownerType not in PLAYABLE_OWNERS:
        return None
    if ownerType == "movie":
        return "movie", fileRow["media_id"]
    table, playableType = PLAYABLE_OWNERS[ownerType]
    itemId = await conn.fetchval(f"SELECT id FROM {table} WHERE file_path = $1 LIMIT 1", fileRow["file_path"])
    return (playableType, itemId) if itemId is not None else None


# Indexing


async def _storeTrack(
    conn,
    fileId: int,
    stream: Dict[str, Any],
    playable: Tuple[str, int],
    signature: str,
    cues: List[Tuple[int, int, str]],
) -> None:
    key = subtitleTracks.trackKey(stream)
    async with conn.transaction():
        trackId = await conn.fetchval(
            """
            INSERT INTO subtitle_text_tracks (media_file_id, track_key, language, media_type, media_id, signature,
                                              cue_count, indexed_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, NOW())
            ON CONFLICT (media_file_id, track_key) DO UPDATE SET
                language = EXCLUDED.language, media_type = EXCLUDED.media_type, media_id = EXCLUDED.media_id,
                signature = EXCLUDED.signature, cue_count = EXCLUDED.cue_count, indexed_at = NOW()
            RETURNING id
            """,
            fileId,
            key,
            (stream.get("language") or None),
            playable[0],
            playable[1],
            signature,
            len(cues),
        )
        await conn.execute("DELETE FROM subtitle_cues WHERE track_id = $1", trackId)
        if cues:
            await conn.copy_records_to_table(
                "subtitle_cues",
                records=[(trackId, start, end, text) for start, end, text in cues],
                columns=["track_id", "start_ms", "end_ms", "text"],
            )


async def indexFile(conn, fileId: int, allowEmbedded: bool = True) -> Dict[str, Any]:
    """
    Index the text subtitles of one media_files row. Returns what happened, with the tracks
    read, kept and deferred. The file's subtitle_indexed_at is set unless a track was deferred.
    conn may be the pool, which takes a connection only for each track's write, so none is held
    while ffmpeg copies an embedded track out of the video.
    """
    row = await conn.fetchrow(
        "SELECT id, media_type, media_id, file_path, streams FROM media_files WHERE id = $1", fileId
    )
    if row is None:
        return {"status": "missing"}
    fileRow = dict(row)
    streams = fileRow["streams"]
    if isinstance(streams, str):
        import json

        streams = json.loads(streams)
    playable = await playableOf(conn, fileRow)
    chosen = chooseTracks(streams) if playable else []
    existing = {
        record["track_key"]: record
        for record in await conn.fetch(
            "SELECT id, track_key, signature, media_type, media_id FROM subtitle_text_tracks WHERE media_file_id = $1",
            fileId,
        )
    }
    keep = {subtitleTracks.trackKey(stream) for stream in chosen}
    stale = [record["id"] for key, record in existing.items() if key not in keep]
    if stale:
        await conn.execute("DELETE FROM subtitle_text_tracks WHERE id = ANY($1::int[])", stale)
    videoSignature = await asyncio.to_thread(_fileSignature, fileRow["file_path"])
    read = kept = deferred = 0
    for stream in chosen:
        key = subtitleTracks.trackKey(stream)
        if stream.get("external"):
            signature = await asyncio.to_thread(_fileSignature, stream.get("path") or "")
        else:
            signature = f"{videoSignature}:{stream.get('index')}" if videoSignature else None
        if signature is None:
            continue
        stored = existing.get(key)
        if (
            stored is not None
            and stored["signature"] == signature
            and (stored["media_type"], stored["media_id"]) == playable
        ):
            kept += 1
            continue
        try:
            if stream.get("external"):
                cues = await asyncio.to_thread(readSidecar, stream["path"])
            elif not allowEmbedded:
                raise DeferredTrack(key)
            else:
                cues = await readEmbedded(fileRow["file_path"], int(stream["index"]))
        except DeferredTrack:
            deferred += 1
            continue
        except Exception as error:
            logger.info(f"Subtitle text of {fileRow['file_path']} track {key} could not be read. {error}")
            cues = []
        if isinstance(conn, asyncpg.Pool):
            async with conn.acquire() as writer:
                await _storeTrack(writer, fileId, stream, playable, signature, cues)
        else:
            await _storeTrack(conn, fileId, stream, playable, signature, cues)
        read += 1
    if not deferred:
        await conn.execute("UPDATE media_files SET subtitle_indexed_at = NOW() WHERE id = $1", fileId)
    return {"status": "indexed" if not deferred else "deferred", "read": read, "kept": kept, "deferred": deferred}


# Files with a text subtitle track that were written after their subtitles were last read. While
# embedded tracks may not be copied out, only files with a text sidecar qualify.
_CANDIDATES_SQL = """
    SELECT f.id FROM media_files f
    WHERE f.media_type IN ('movie', 'show', 'anime')
      AND (f.subtitle_indexed_at IS NULL OR f.subtitle_indexed_at < f.updated_at)
      AND jsonb_typeof(f.streams) = 'array'
      AND EXISTS (
          SELECT 1 FROM jsonb_array_elements(f.streams) s
          WHERE s ->> 'type' = 'subtitle' AND lower(s ->> 'codec') = ANY($1::text[])
            AND ($4::boolean OR s ->> 'external' = 'true')
      )
      AND f.id <> ALL($3::int[])
    ORDER BY f.subtitle_indexed_at NULLS FIRST, f.id DESC
    LIMIT $2
"""


async def backfillCandidates(
    conn, limit: int, skip: Optional[List[int]] = None, allowEmbedded: bool = True
) -> List[int]:
    rows = await conn.fetch(_CANDIDATES_SQL, TEXT_CODECS, limit, list(skip or []), allowEmbedded)
    return [row["id"] for row in rows]


def hasTextSubtitles(streams: Any) -> bool:
    return isinstance(streams, list) and any(
        isinstance(stream, dict)
        and stream.get("type") == "subtitle"
        and (stream.get("codec") or "").lower() in TEXT_CODECS
        for stream in streams
    )


def queueFileIndex(row: Optional[Dict[str, Any]]) -> None:
    """
    Queue the subtitle index of a media_files row just written, when it is a video with text
    subtitles. A queueing failure is logged and left to the backfill job.
    """
    if not row or row.get("media_type") not in PLAYABLE_OWNERS or not hasTextSubtitles(row.get("streams")):
        return
    try:
        from app.tasks.subtitle_index import index_subtitle_file

        index_subtitle_file.apply_async(args=[row["id"]], countdown=QUEUE_DELAY_SECONDS, priority=TASK_PRIORITY)
    except Exception as error:
        logger.warning(f"Could not queue the subtitle index of file {row.get('id')}. {error}")


# Searching


def normalizeQuery(query: str) -> str:
    return _SPACE_PATTERN.sub(" ", (query or "").replace('"', " ")).strip()[:MAX_QUERY_LENGTH]


def formatTime(milliseconds: int) -> str:
    seconds = max(0, milliseconds // 1000)
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


# Every matching line is ranked before the best ones are kept, so the limit never drops a better
# line than one it keeps. The GIN index finds the matches and a top-N sort keeps the best.
_SEARCH_SQL = """
    SELECT c.id, c.track_id, c.start_ms, c.end_ms, c.text, t.language, t.media_type, t.media_id,
           ts_rank(c.text_search, {query}) AS rank
    FROM subtitle_cues c JOIN subtitle_text_tracks t ON t.id = c.track_id
    WHERE c.text_search @@ {query} AND t.media_type = ANY($2::text[])
      AND ($3::text IS NULL OR lower(t.language) = $3::text)
    ORDER BY rank DESC, t.media_type, t.media_id, c.start_ms
    LIMIT $4
"""


async def _matches(conn, function: str, query: str, types: List[str], language: Optional[str]) -> List[Dict[str, Any]]:
    sql = _SEARCH_SQL.format(query=f"{function}('simple'::regconfig, $1)")
    return [dict(row) for row in await conn.fetch(sql, query, types, language, MAX_MATCHES)]


# The line before and the line after each match on its track, read through the track and time index.
_CONTEXT_SQL = """
    SELECT m.id,
           (SELECT p.text FROM subtitle_cues p WHERE p.track_id = m.track_id AND p.start_ms < m.start_ms
            ORDER BY p.start_ms DESC LIMIT 1) AS before,
           (SELECT n.text FROM subtitle_cues n WHERE n.track_id = m.track_id AND n.start_ms > m.start_ms
            ORDER BY n.start_ms LIMIT 1) AS after
    FROM unnest($1::bigint[], $2::int[], $3::int[]) AS m(id, track_id, start_ms)
"""


async def contextLines(conn, matches: List[Dict[str, Any]]) -> Dict[int, Dict[str, Optional[str]]]:
    """The lines spoken just before and after each match, keyed by the match's cue id."""
    if not matches:
        return {}
    rows = await conn.fetch(
        _CONTEXT_SQL,
        [match["id"] for match in matches],
        [match["track_id"] for match in matches],
        [match["start_ms"] for match in matches],
    )
    return {row["id"]: {"before": row["before"], "after": row["after"]} for row in rows}


async def searchQuotes(conn, viewer: Viewer, query: str, language: Optional[str] = None) -> Dict[str, Any]:
    """Lines matching the query, grouped by item, with cards and the position to play from."""
    text = normalizeQuery(query)
    if len(text) < MIN_QUERY_LENGTH:
        return {"query": text, "results": [], "exact": True}
    types = [mediaType for mediaType in ("movie", "episode", "anime_episode") if viewer.canView(mediaType)]
    if not types:
        return {"query": text, "results": [], "exact": True}
    wanted = (language or "").strip().lower() or None
    exact = True
    matches = await _matches(conn, "phraseto_tsquery", text, types, wanted)
    if not matches:
        exact = False
        matches = await _matches(conn, "plainto_tsquery", text, types, wanted)
    byItem: Dict[Tuple[str, int], List[Dict[str, Any]]] = {}
    for match in matches:
        lines = byItem.setdefault((match["media_type"], match["media_id"]), [])
        if len(lines) >= PER_ITEM or any(abs(line["start_ms"] - match["start_ms"]) < 3000 for line in lines):
            continue
        lines.append(match)
    refs = list(byItem)
    cards = await watchCards.playableCards(conn, viewer, refs)
    context = await contextLines(conn, [line for ref in refs if ref in cards for line in byItem[ref]])
    results = []
    for ref in refs:
        card = cards.get(ref)
        if card is None:
            continue
        for line in byItem[ref]:
            results.append(
                {
                    "card": card,
                    "text": line["text"],
                    "before": context.get(line["id"], {}).get("before"),
                    "after": context.get(line["id"], {}).get("after"),
                    "language": line["language"],
                    "startSeconds": line["start_ms"] / 1000,
                    "endSeconds": line["end_ms"] / 1000,
                    "position": max(0.0, line["start_ms"] / 1000 - LEAD_SECONDS),
                    "time": formatTime(line["start_ms"]),
                }
            )
            if len(results) >= MAX_RESULTS:
                break
        if len(results) >= MAX_RESULTS:
            break
    return {"query": text, "results": results, "exact": exact}


async def indexStatus(conn) -> Dict[str, int]:
    """How many tracks and lines are indexed, and how many files wait to be read."""
    row = await conn.fetchrow(
        "SELECT (SELECT count(*) FROM subtitle_text_tracks) AS tracks, "
        "(SELECT COALESCE(sum(cue_count), 0) FROM subtitle_text_tracks) AS lines"
    )
    return {"tracks": int(row["tracks"]), "lines": int(row["lines"])}
