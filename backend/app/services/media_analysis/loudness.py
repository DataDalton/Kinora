"""
Loudness of the audio tracks of library videos, for volume leveling in the players.

Each audio stream of an analyzed video gets a media_loudness row with the integrated loudness
in LUFS, the true peak in dBTP and the loudness range in LU that ffmpeg's ebur128 filter
measures over the whole stream. The track a session plays without a preference, the default
track or else the first one, is measured for every file before any other track, newest files
first. A failed measurement keeps its error and is tried again after RETRY_SECONDS, and a file
whose size changed is measured again. Runs go through the analysis pass and its governor slots
at the lowest priority, see app.services.media_analysis.process.
"""

import asyncio
import os
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from app.services.media_analysis.process import FFMPEG, AnalysisProcessError, runLowPriority, threadArgs
from app.services.media_analysis.store import _VIDEO_FILTER, RETRY_SECONDS
from app.services.music_analysis import parseEbur128
from app.services.pool.scheduler import KIND_ANALYSIS

LOUDNESS_TIMEOUT_SECONDS = 60 * 60


@dataclass
class LoudnessTarget:
    """One audio stream of a file to measure."""

    fileId: int
    path: str
    fileSize: Optional[int]
    streamIndex: int


def loudnessCommand(path: str, streamIndex: int, ffmpeg: str = FFMPEG) -> List[str]:
    """One ffmpeg run that decodes one audio stream through ebur128 and prints its summary."""
    return [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-nostats",
        *threadArgs(),
        "-i",
        path,
        "-map",
        f"0:{streamIndex}",
        "-vn",
        "-sn",
        "-dn",
        "-af",
        "ebur128=peak=true:framelog=quiet",
        "-f",
        "null",
        "-",
    ]


async def measureStream(path: str, streamIndex: int, ffmpeg: str = FFMPEG) -> Dict[str, Optional[float]]:
    """loudness, loudnessRange and truePeak of one stream. Raises AnalysisProcessError when ffmpeg fails."""
    result = await runLowPriority(
        loudnessCommand(path, streamIndex, ffmpeg), LOUDNESS_TIMEOUT_SECONDS, kind=KIND_ANALYSIS
    )
    if result.returncode != 0:
        raise AnalysisProcessError(result.errorLine())
    values = parseEbur128(result.stderr.decode("utf-8", "replace"))
    if values["loudness"] is None and values["truePeak"] is None:
        raise AnalysisProcessError("ffmpeg printed no loudness summary")
    return values


async def save(
    db, target: LoudnessTarget, values: Optional[Dict[str, Optional[float]]], error: Optional[str] = None
) -> None:
    values = values or {}
    await db.execute(
        """
        INSERT INTO media_loudness (media_file_id, stream_index, integrated_lufs, true_peak_dbtp, loudness_range,
                                    file_size, error, measured_at)
        VALUES ($1, $2, $3, $4, $5, $6, $7, NOW())
        ON CONFLICT (media_file_id, stream_index) DO UPDATE SET
            integrated_lufs = EXCLUDED.integrated_lufs, true_peak_dbtp = EXCLUDED.true_peak_dbtp,
            loudness_range = EXCLUDED.loudness_range, file_size = EXCLUDED.file_size,
            error = EXCLUDED.error, measured_at = EXCLUDED.measured_at
        """,
        target.fileId,
        target.streamIndex,
        values.get("loudness"),
        values.get("truePeak"),
        values.get("loudnessRange"),
        target.fileSize,
        error[:1000] if error else None,
    )


async def measure(pool, target: LoudnessTarget) -> Dict[str, Any]:
    """Measure and store one stream. Failures are stored on its row and returned."""
    result = {"fileId": target.fileId, "streamIndex": target.streamIndex}
    if not await asyncio.to_thread(os.path.isfile, target.path):
        await save(pool, target, None, "File not found")
        return {**result, "status": "missing"}
    try:
        values = await measureStream(target.path, target.streamIndex)
    except Exception as error:
        reason = str(error) or error.__class__.__name__
        await save(pool, target, None, reason)
        return {**result, "status": "error", "error": reason}
    await save(pool, target, values)
    return {**result, "status": "measured", **values}


# Audio streams of analyzable videos with a primary flag, true for the track a session plays
# without a preference. Sidecar files carry no audio, and only embedded streams have an index.
_AUDIO_STREAMS = f"""
    FROM media_files mf
    CROSS JOIN LATERAL (
        SELECT (a.stream->>'index')::int AS stream_index,
               CASE WHEN bool_or(COALESCE((a.stream->>'default')::boolean, false)) OVER ()
                    THEN COALESCE((a.stream->>'default')::boolean, false)
                    ELSE row_number() OVER (ORDER BY a.position) = 1
               END AS is_primary,
               a.position
        FROM jsonb_array_elements(mf.streams) WITH ORDINALITY AS a(stream, position)
        WHERE a.stream->>'type' = 'audio'
          AND NOT COALESCE((a.stream->>'external')::boolean, false)
          AND a.stream->>'index' IS NOT NULL
    ) s
    LEFT JOIN media_loudness ml ON ml.media_file_id = mf.id AND ml.stream_index = s.stream_index
    WHERE {_VIDEO_FILTER}
"""
# Streams without a current measurement. $1 is RETRY_SECONDS.
_MEASUREMENT_DUE = """
    AND (ml.media_file_id IS NULL OR ml.file_size IS DISTINCT FROM mf.file_size
         OR (ml.error IS NOT NULL AND ml.measured_at < NOW() - make_interval(secs => $1)))
"""


async def candidates(db, limit: int) -> List[LoudnessTarget]:
    """Streams that need measuring, primary tracks of every file first, newest import first."""
    rows = await db.fetch(
        f"""
        SELECT mf.id, mf.file_path, mf.file_size, s.stream_index
        {_AUDIO_STREAMS}
        {_MEASUREMENT_DUE}
        ORDER BY s.is_primary DESC, mf.created_at DESC, mf.id DESC, s.position
        LIMIT $2
        """,
        float(RETRY_SECONDS),
        limit,
    )
    return [
        LoudnessTarget(
            fileId=row["id"], path=row["file_path"], fileSize=row["file_size"], streamIndex=row["stream_index"]
        )
        for row in rows
    ]


async def targetsOfFile(db, fileId: int) -> List[LoudnessTarget]:
    """Every audio stream of one file, the primary track first, whatever its state."""
    rows = await db.fetch(
        f"""
        SELECT mf.id, mf.file_path, mf.file_size, s.stream_index
        {_AUDIO_STREAMS}
          AND mf.id = $1
        ORDER BY s.is_primary DESC, s.position
        """,
        fileId,
    )
    return [
        LoudnessTarget(
            fileId=row["id"], path=row["file_path"], fileSize=row["file_size"], streamIndex=row["stream_index"]
        )
        for row in rows
    ]


async def loudnessFor(db, fileId: int, streamIndex: Optional[int]) -> Optional[Dict[str, Optional[float]]]:
    """
    The measured loudness of one stream as {integrated, truePeak, range}, or None when it was
    not measured yet, its measurement failed, or the file changed since.
    """
    if streamIndex is None:
        return None
    row = await db.fetchrow(
        """
        SELECT ml.integrated_lufs, ml.true_peak_dbtp, ml.loudness_range
        FROM media_loudness ml JOIN media_files mf ON mf.id = ml.media_file_id
        WHERE ml.media_file_id = $1 AND ml.stream_index = $2 AND ml.error IS NULL
          AND ml.file_size IS NOT DISTINCT FROM mf.file_size
        """,
        fileId,
        int(streamIndex),
    )
    if row is None or row["integrated_lufs"] is None:
        return None
    return {
        "integrated": row["integrated_lufs"],
        "truePeak": row["true_peak_dbtp"],
        "range": row["loudness_range"],
    }
