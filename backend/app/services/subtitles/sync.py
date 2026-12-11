"""
Subtitle alignment with ffsubsync.

ffsubsync finds the speech in the video's audio and shifts and stretches the subtitle until
its lines fall on that speech. An embedded subtitle is first copied out as SubRip. The
result is saved as a new sidecar Name.<lang>.synced.srt and the original stays as it was.
Jobs run on a Celery worker, and their state lives in Dragonfly under jobKey for the status
route to read.
"""

import asyncio
import importlib.util
import json
import logging
import os
import shutil
import sys
import tempfile
import uuid
from typing import Any, Dict, List, Optional

from app.services.subtitles import tracks

logger = logging.getLogger(__name__)

JOB_KEY_PREFIX = "subtitles:sync:"
JOB_TTL_SECONDS = 24 * 3600
SYNC_TIMEOUT_SECONDS = 20 * 60
EXTRACT_TIMEOUT_SECONDS = 10 * 60
FFMPEG = "ffmpeg"

STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_DONE = "done"
STATUS_FAILED = "failed"
# Steps a running job reports, in order.
STEP_EXTRACTING = "extracting"
STEP_ALIGNING = "aligning"
STEP_SAVING = "saving"


# Share of the work done when a job reaches each state or step, for the player's progress bar.
PROGRESS = {
    STATUS_QUEUED: 0.0,
    STATUS_RUNNING: 0.05,
    STEP_EXTRACTING: 0.1,
    STEP_ALIGNING: 0.3,
    STEP_SAVING: 0.9,
    STATUS_DONE: 1.0,
    STATUS_FAILED: 1.0,
}


def progressOf(job: Dict[str, Any]) -> float:
    """How far a job is, from 0 to 1. A running job counts by its step."""
    status = job.get("status")
    if status == STATUS_RUNNING and job.get("step") in PROGRESS:
        return PROGRESS[job["step"]]
    return PROGRESS.get(status, 0.0)


class SubtitleSyncError(Exception):
    """An alignment that failed, with a message for the player."""


def available() -> bool:
    """Whether ffsubsync is installed in this environment."""
    return importlib.util.find_spec("ffsubsync") is not None


def jobKey(jobId: str) -> str:
    return f"{JOB_KEY_PREFIX}{jobId}"


async def saveJob(client, job: Dict[str, Any]) -> None:
    await client.set(jobKey(job["jobId"]), json.dumps(job), ex=JOB_TTL_SECONDS)


async def loadJob(client, jobId: str) -> Optional[Dict[str, Any]]:
    raw = await client.get(jobKey(jobId))
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


async def updateJob(client, jobId: str, **fields) -> Optional[Dict[str, Any]]:
    job = await loadJob(client, jobId)
    if job is None:
        return None
    job.update(fields)
    await saveJob(client, job)
    return job


def extractCommand(videoPath: str, streamIndex: int, outputPath: str, ffmpeg: str = FFMPEG) -> List[str]:
    """Copy one embedded text subtitle out of a video as SubRip."""
    return [
        ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        "error",
        "-y",
        "-i",
        videoPath,
        "-map",
        f"0:{streamIndex}",
        "-c:s",
        "srt",
        "-f",
        "srt",
        outputPath,
    ]


def syncCommand(
    videoPath: str, subtitlePath: str, outputPath: str, extraArgs: Optional[List[str]] = None
) -> List[str]:
    """Run ffsubsync in the current interpreter, aligning subtitlePath to the audio of videoPath."""
    return [
        sys.executable,
        "-c",
        "import sys\nfrom ffsubsync.ffsubsync import main\nsys.exit(main())",
        videoPath,
        "-i",
        subtitlePath,
        "-o",
        outputPath,
        *(extraArgs or []),
    ]


async def runCommand(args: List[str], timeout: float) -> None:
    process = await asyncio.create_subprocess_exec(
        *args, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        output, errors = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        raise SubtitleSyncError("Aligning the subtitle took too long.")
    if process.returncode != 0:
        lines = (errors or output or b"").decode("utf-8", "replace").strip().splitlines()
        detail = lines[-1] if lines else f"exit code {process.returncode}"
        raise SubtitleSyncError(f"The subtitle could not be aligned. {detail}")


async def alignTrack(
    videoPath: str,
    track: Dict[str, Any],
    onStep=None,
    extraArgs: Optional[List[str]] = None,
) -> str:
    """
    Align one text subtitle track to the audio of its video and save the result next to the
    video. track is a numbered subtitle stream entry. Returns the new sidecar's path.
    """
    if not available():
        raise SubtitleSyncError("ffsubsync is not installed on this server.")
    if tracks.subtitleFormat(track) not in (tracks.FORMAT_TEXT, tracks.FORMAT_ASS):
        raise SubtitleSyncError("Only text subtitles can be aligned to the audio.")
    workDir = tempfile.mkdtemp(prefix="kinora-subsync-")
    try:
        if track.get("external"):
            source = track["path"]
        else:
            if onStep:
                await onStep(STEP_EXTRACTING)
            source = os.path.join(workDir, "source.srt")
            await runCommand(extractCommand(videoPath, int(track["index"]), source), EXTRACT_TIMEOUT_SECONDS)
        if onStep:
            await onStep(STEP_ALIGNING)
        aligned = os.path.join(workDir, "aligned.srt")
        await runCommand(syncCommand(videoPath, source, aligned, extraArgs), SYNC_TIMEOUT_SECONDS)
        if not os.path.exists(aligned) or os.path.getsize(aligned) == 0:
            raise SubtitleSyncError("ffsubsync wrote no subtitle.")
        if onStep:
            await onStep(STEP_SAVING)
        target = tracks.sidecarPath(
            videoPath,
            track.get("language"),
            forced=bool(track.get("forced")),
            hearingImpaired=bool(track.get("hearingImpaired")),
            synced=True,
            unique=False,
        )
        temporary = os.path.join(os.path.dirname(target), f".{uuid.uuid4().hex}.tmp")
        shutil.copyfile(aligned, temporary)
        os.replace(temporary, target)
        return target
    finally:
        shutil.rmtree(workDir, ignore_errors=True)
