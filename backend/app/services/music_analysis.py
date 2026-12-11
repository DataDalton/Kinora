"""
Background audio analysis of library tracks.

Every track with a file gets a track_analysis row. ffmpeg's ebur128 filter measures the
integrated loudness, loudness range and true peak, and the ReplayGain 2.0 track gain is the
distance from REFERENCE_LOUDNESS. The album gain comes from the energy average of the
loudness of the album's analyzed tracks, weighted by their length, and the album peak is the
loudest track peak.

Tempo, key, energy and danceability come from librosa in music_features_worker.py, run as a
low priority child process. When librosa is not installed the row keeps loudness only and
features_version 0, and the pass fills the rest once it is. moodsFor derives the mood labels
the mood mixes and smart playlists read.

A track needs analysis when it has no row, its file path or size changed, or its row is from
an older LOUDNESS_VERSION or FEATURES_VERSION. A failed track is tried again after
RETRY_SECONDS, at most MAX_ATTEMPTS times per file.

runPass measures tracks while media analysis is on, newest albums first, as many at once as
the background work governor allows, until its time budget is spent.
"""

import asyncio
import importlib.util
import json
import logging
import math
import os
import re
import sys
import time
from typing import Any, Dict, List, Optional

from app.services.background import governor
from app.services.media_analysis import settings
from app.services.media_analysis.process import FFMPEG, AnalysisProcessError, runLowPriority, threadArgs
from app.services.pool.scheduler import KIND_MUSIC

logger = logging.getLogger(__name__)

LOUDNESS_VERSION = 1
FEATURES_VERSION = 1
# ReplayGain 2.0 reference level in LUFS.
REFERENCE_LOUDNESS = -18.0
RETRY_SECONDS = 24 * 3600
MAX_ATTEMPTS = 3
PASS_BATCH = 20
LOUDNESS_TIMEOUT_SECONDS = 15 * 60
FEATURES_TIMEOUT_SECONDS = 10 * 60
WORKER_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "music_features_worker.py")
MOODS = ("calm", "focus", "workout", "party")

_SUMMARY_VALUE = re.compile(r"^\s*(I|LRA|Peak):\s+(-?inf|-?\d+(?:\.\d+)?)\s", re.MULTILINE)


def featuresAvailable() -> bool:
    """True when librosa is installed, so tempo, key, energy and danceability can be measured."""
    return importlib.util.find_spec("librosa") is not None


# Measuring


def parseEbur128(stderr: str) -> Dict[str, Optional[float]]:
    """Integrated loudness, loudness range and true peak from the summary ebur128 prints last."""
    summary = stderr[stderr.rfind("Summary:") :] if "Summary:" in stderr else ""
    values: Dict[str, Optional[float]] = {"loudness": None, "loudnessRange": None, "truePeak": None}
    names = {"I": "loudness", "LRA": "loudnessRange", "Peak": "truePeak"}
    for label, raw in _SUMMARY_VALUE.findall(summary):
        values[names[label]] = None if "inf" in raw else float(raw)
    return values


def gainFor(loudness: Optional[float]) -> Optional[float]:
    """ReplayGain 2.0 gain in dB for an integrated loudness, None for silence or no measurement."""
    if loudness is None or loudness <= -70.0:
        return None
    return round(REFERENCE_LOUDNESS - loudness, 2)


def peakLinear(truePeakDb: Optional[float]) -> Optional[float]:
    if truePeakDb is None:
        return None
    return round(10 ** (truePeakDb / 20.0), 6)


def albumLoudness(tracks: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """
    Album loudness, gain and peak over tracks of {loudness, duration, peak}. The loudness is
    the duration weighted energy average. None when no track has a loudness.
    """
    weighted = [
        (track["loudness"], max(float(track.get("duration") or 1.0), 1.0), track.get("peak"))
        for track in tracks
        if track.get("loudness") is not None and track["loudness"] > -70.0
    ]
    if not weighted:
        return None
    totalSeconds = sum(seconds for _, seconds, _ in weighted)
    energy = sum(seconds * 10 ** (loudness / 10.0) for loudness, seconds, _ in weighted) / totalSeconds
    loudness = round(10 * math.log10(energy), 2)
    peaks = [peak for _, _, peak in weighted if peak is not None]
    return {
        "loudness": loudness,
        "gain": gainFor(loudness),
        "peak": max(peaks) if peaks else None,
        "trackCount": len(weighted),
    }


def moodsFor(
    tempo: Optional[float], energy: Optional[float], danceability: Optional[float], mode: Optional[str]
) -> List[str]:
    """
    Mood labels of a track. calm is quiet and unhurried, focus is steady with mid energy and
    little pull to dance, workout is energetic at a running or lifting tempo, and party is
    energetic and danceable. A track can carry several moods or none.
    """
    if energy is None:
        return []
    moods = []
    danceable = danceability or 0.0
    if energy < 0.4 and (tempo is None or tempo < 110):
        moods.append("calm")
    if 0.2 <= energy <= 0.6 and danceable < 0.55:
        moods.append("focus")
    if energy >= 0.6 and tempo is not None and 115 <= tempo <= 180:
        moods.append("workout")
    if energy >= 0.55 and danceable >= 0.6:
        moods.append("party")
    return moods


async def measureLoudness(path: str) -> Dict[str, Optional[float]]:
    """ebur128 values of the first audio stream. Raises AnalysisProcessError when ffmpeg fails."""
    args = [FFMPEG, "-nostats", "-hide_banner", "-nostdin", *threadArgs(), "-i", path, "-map", "0:a:0"]
    args += ["-af", "ebur128=peak=true:framelog=quiet", "-f", "null", "-"]
    result = await runLowPriority(args, LOUDNESS_TIMEOUT_SECONDS, kind=KIND_MUSIC)
    if result.returncode != 0:
        raise AnalysisProcessError(result.errorLine())
    values = parseEbur128(result.stderr.decode("utf-8", "replace"))
    if values["loudness"] is None and values["truePeak"] is None:
        raise AnalysisProcessError("ffmpeg printed no loudness summary")
    return values


async def measureFeatures(path: str, duration: Optional[float]) -> Dict[str, Any]:
    """Tempo, key, energy and danceability from the worker. Raises AnalysisProcessError when it fails."""
    args = [sys.executable, WORKER_PATH, path, f"{float(duration or 0):.1f}"]
    result = await runLowPriority(args, FEATURES_TIMEOUT_SECONDS, kind=KIND_MUSIC)
    lines = result.stdout.decode("utf-8", "replace").strip().splitlines()
    try:
        payload = json.loads(lines[-1]) if lines else {}
    except ValueError:
        payload = {}
    if result.returncode != 0 or "error" in payload or not payload:
        reason = payload.get("error") if isinstance(payload, dict) else None
        raise AnalysisProcessError(reason or result.errorLine())
    return payload


# Database


_CANDIDATE_SQL = """
    SELECT t.id, t.file_path, t.file_size, t.duration, t.album_id
    FROM tracks t
    LEFT JOIN albums al ON al.id = t.album_id
    LEFT JOIN track_analysis ta ON ta.track_id = t.id
    WHERE t.has_file AND t.file_path IS NOT NULL
      AND (
          ta.track_id IS NULL
          OR ta.file_path <> t.file_path
          OR ta.file_size IS DISTINCT FROM t.file_size
          OR ((ta.loudness_version < $1 OR ($3 AND ta.features_version < $2))
              AND ta.attempts < $4 AND (ta.error IS NULL OR ta.analyzed_at < now() - make_interval(secs => $5)))
      )
    ORDER BY al.added_at DESC NULLS LAST, t.album_id, t.disk_number NULLS FIRST, t.track_position NULLS FIRST, t.id
    LIMIT $6
"""


async def candidates(db, limit: int, withFeatures: Optional[bool] = None) -> List[Dict[str, Any]]:
    """Tracks that need analysis, newest albums first."""
    withFeatures = featuresAvailable() if withFeatures is None else withFeatures
    rows = await db.fetch(
        _CANDIDATE_SQL,
        LOUDNESS_VERSION,
        FEATURES_VERSION,
        withFeatures,
        MAX_ATTEMPTS,
        float(RETRY_SECONDS),
        limit,
    )
    return [dict(row) for row in rows]


async def pendingCounts(db) -> Dict[str, int]:
    row = await db.fetchrow("""
        SELECT count(*) FILTER (WHERE t.has_file AND t.file_path IS NOT NULL) AS tracks,
               count(ta.track_id) FILTER (WHERE ta.loudness_version > 0) AS loudness,
               count(ta.track_id) FILTER (WHERE ta.features_version > 0) AS features,
               count(ta.track_id) FILTER (WHERE ta.error IS NOT NULL) AS failed
        FROM tracks t LEFT JOIN track_analysis ta ON ta.track_id = t.id
        """)
    return {key: int(row[key] or 0) for key in ("tracks", "loudness", "features", "failed")}


_UPSERT_SQL = """
    INSERT INTO track_analysis AS ta (
        track_id, file_path, file_size, duration_seconds, loudness, loudness_range, true_peak, track_gain,
        track_peak, tempo, musical_key, key_mode, key_confidence, energy, danceability, moods,
        loudness_version, features_version, attempts, error, analyzed_at
    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, $17, $18, $19, $20, now())
    ON CONFLICT (track_id) DO UPDATE SET
        file_path = EXCLUDED.file_path, file_size = EXCLUDED.file_size, duration_seconds = EXCLUDED.duration_seconds,
        loudness = EXCLUDED.loudness, loudness_range = EXCLUDED.loudness_range, true_peak = EXCLUDED.true_peak,
        track_gain = EXCLUDED.track_gain, track_peak = EXCLUDED.track_peak, tempo = EXCLUDED.tempo,
        musical_key = EXCLUDED.musical_key, key_mode = EXCLUDED.key_mode, key_confidence = EXCLUDED.key_confidence,
        energy = EXCLUDED.energy, danceability = EXCLUDED.danceability, moods = EXCLUDED.moods,
        loudness_version = EXCLUDED.loudness_version, features_version = EXCLUDED.features_version,
        attempts = EXCLUDED.attempts, error = EXCLUDED.error, analyzed_at = now()
"""


async def _previousAttempts(db, track: Dict[str, Any]) -> int:
    """Failed attempts on the same file so far. A changed file starts again from zero."""
    row = await db.fetchrow(
        "SELECT attempts, file_path, file_size FROM track_analysis WHERE track_id = $1", track["id"]
    )
    if row is None or row["file_path"] != track["file_path"] or row["file_size"] != track.get("file_size"):
        return 0
    return int(row["attempts"] or 0)


async def updateAlbumLoudness(db, albumId: Optional[int]) -> Optional[Dict[str, Any]]:
    """Store the album's ReplayGain values over its analyzed tracks, or remove them when none has a loudness."""
    if albumId is None:
        return None
    rows = await db.fetch(
        """
        SELECT ta.loudness, COALESCE(ta.duration_seconds, t.duration) AS duration, ta.track_peak AS peak
        FROM tracks t JOIN track_analysis ta ON ta.track_id = t.id
        WHERE t.album_id = $1 AND t.has_file
        """,
        albumId,
    )
    values = albumLoudness([dict(row) for row in rows])
    if values is None or values["gain"] is None:
        await db.execute("DELETE FROM album_loudness WHERE album_id = $1", albumId)
        return None
    await db.execute(
        """
        INSERT INTO album_loudness (album_id, loudness, album_gain, album_peak, track_count, updated_at)
        VALUES ($1, $2, $3, $4, $5, now())
        ON CONFLICT (album_id) DO UPDATE SET loudness = EXCLUDED.loudness, album_gain = EXCLUDED.album_gain,
            album_peak = EXCLUDED.album_peak, track_count = EXCLUDED.track_count, updated_at = now()
        """,
        albumId,
        values["loudness"],
        values["gain"],
        values["peak"],
        values["trackCount"],
    )
    return values


async def analyzeTrack(pool, track: Dict[str, Any], withFeatures: Optional[bool] = None) -> Dict[str, Any]:
    """Measure one track and store the result. A failure is stored on the row and returned."""
    withFeatures = featuresAvailable() if withFeatures is None else withFeatures
    started = time.monotonic()
    path = track["file_path"]
    async with pool.acquire() as conn:
        attempts = await _previousAttempts(conn, track)
    error = None
    loudness: Dict[str, Optional[float]] = {"loudness": None, "loudnessRange": None, "truePeak": None}
    features: Dict[str, Any] = {}
    loudnessVersion = featuresVersion = 0
    if not await asyncio.to_thread(os.path.isfile, path):
        error = "File not found"
    else:
        try:
            loudness = await measureLoudness(path)
            loudnessVersion = LOUDNESS_VERSION
            if withFeatures:
                features = await measureFeatures(path, track.get("duration"))
                featuresVersion = FEATURES_VERSION
        except AnalysisProcessError as failure:
            error = str(failure) or "Analysis failed"
            logger.warning(f"Music analysis of {path} failed. {error}")
    key = features.get("key") or {}
    tempo, energy, danceability = features.get("tempo"), features.get("energy"), features.get("danceability")
    duration = track.get("duration")
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                _UPSERT_SQL,
                track["id"],
                path,
                track.get("file_size"),
                float(duration) if duration else None,
                loudness["loudness"],
                loudness["loudnessRange"],
                loudness["truePeak"],
                gainFor(loudness["loudness"]),
                peakLinear(loudness["truePeak"]),
                tempo,
                key.get("key"),
                key.get("mode"),
                key.get("confidence"),
                energy,
                danceability,
                moodsFor(tempo, energy, danceability, key.get("mode")),
                loudnessVersion,
                featuresVersion,
                attempts + 1 if error else 0,
                error,
            )
            await updateAlbumLoudness(conn, track.get("album_id"))
    if error:
        return {"status": "error", "trackId": track["id"], "error": error}
    return {"status": "analyzed", "trackId": track["id"], "seconds": round(time.monotonic() - started, 2)}


async def tracksOf(db, kind: str, itemId: int) -> List[Dict[str, Any]]:
    """The tracks with a file of one track, album or artist."""
    column = {"track": "t.id", "album": "t.album_id", "artist": "al.artist_id"}[kind]
    rows = await db.fetch(
        f"""
        SELECT t.id, t.file_path, t.file_size, t.duration, t.album_id
        FROM tracks t LEFT JOIN albums al ON al.id = t.album_id
        WHERE {column} = $1 AND t.has_file AND t.file_path IS NOT NULL
        ORDER BY t.album_id, t.disk_number NULLS FIRST, t.track_position NULLS FIRST, t.id
        """,
        itemId,
    )
    return [dict(row) for row in rows]


# Passes


async def runPass(pool, client, budgetSeconds: float, force: bool = False, decisionOf=None) -> Dict[str, Any]:
    """The automatic pass, see the module docstring. force runs it while media analysis is off."""
    from app.services import music_soundtracks

    deadline = time.monotonic() + budgetSeconds
    summary: Dict[str, Any] = {"status": "ok", "analyzed": 0, "failed": 0, "soundtracks": 0}
    summary["soundtracks"] = await music_soundtracks.linkSoundtracks(pool)
    async with pool.acquire() as conn:
        enabled = await settings.analysisEnabled(conn)
        decision = await governor.current(client, conn)
    if not enabled and not force:
        summary["status"] = "off"
        return summary
    if decision.paused:
        summary["status"] = "paused for playback"
        return summary
    withFeatures = featuresAvailable()
    while time.monotonic() < deadline:
        async with pool.acquire() as conn:
            batch = await candidates(conn, PASS_BATCH, withFeatures)
        if not batch:
            break
        results, status = await governor.runWithSlots(
            client, KIND_MUSIC, batch, lambda track: analyzeTrack(pool, track, withFeatures), deadline, decisionOf
        )
        for result in results:
            summary["analyzed" if result["status"] == "analyzed" else "failed"] += 1
        if status == "paused":
            summary["status"] = "paused for playback"
            return summary
        if status == "budget":
            break
    return summary


async def analyzeItem(pool, kind: str, itemId: int) -> Dict[str, Any]:
    """Analyze every track of one track, album or artist now, whatever their state."""
    async with pool.acquire() as conn:
        tracks = await tracksOf(conn, kind, itemId)
    withFeatures = featuresAvailable()
    results = [await analyzeTrack(pool, track, withFeatures) for track in tracks]
    return {"status": "ok", "tracks": len(tracks), "results": results}
