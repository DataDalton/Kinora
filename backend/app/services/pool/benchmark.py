"""
The compute pool benchmark of one machine.

It is short on purpose, since it runs when a worker pairs and again when asked from the pool
page. One generated 1080p clip with the grain of filmed video is converted with every
encoder the machine has for H.264, HEVC and AV1, through the arguments the stream service
uses, and decoded once more the way analysis work reads files. The result holds frames per
second for each encoder and the decode rate, see scheduler for how they are used.
"""

import asyncio
import logging
import os
import shutil
import tempfile
import time
from dataclasses import replace
from typing import Any, Dict, List, Optional

from app.benchmarks import runner
from app.services import ffmpeg_hardware as fh
from app.services.ffmpeg_hardware import HardwareInfo
from app.services.media_analysis.process import ANALYSIS_THREADS, threadArgs

logger = logging.getLogger(__name__)

RESULT_VERSION = 1
CLIP_SECONDS = 8
CLIP_RATE = 24
CLIP_FRAMES = CLIP_SECONDS * CLIP_RATE
CLIP_BITRATE = 8_000_000
CODECS = ("h264", "hevc", "av1")
COMMAND_TIMEOUT_SECONDS = 300


def clipCommand(path: str) -> List[str]:
    source = f"testsrc2=size=1920x1080:rate={CLIP_RATE},noise=alls=8:allf=t"
    return runner._ffmpeg() + [
        "-f",
        "lavfi",
        "-i",
        source,
        "-t",
        str(CLIP_SECONDS),
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-b:v",
        "12M",
        path,
    ]


def encodeCommand(hw: HardwareInfo, source: str, codec: str) -> List[str]:
    video = fh.buildVideoArgs(
        hw,
        sourceCodec="h264",
        sourceHdrType="SDR",
        sourcePixFmt="yuv420p",
        targetCodec=codec,
        targetHeight=None,
        targetBitrate=CLIP_BITRATE,
        toneMap=False,
        keyframeSeconds=6.0,
    )
    args = runner._ffmpeg() + video.inputArgs + ["-i", source, "-map", "0:v:0"]
    return args + video.filterArgs + video.encoderArgs + ["-an", "-f", "null", "-"]


def decodeCommand(source: str) -> List[str]:
    return runner._ffmpeg() + threadArgs(ANALYSIS_THREADS) + ["-i", source, "-map", "0:v:0", "-f", "null", "-"]


def gpuEncoder(hw: HardwareInfo, codec: str) -> Optional[str]:
    for encoder in fh.HARDWARE_ENCODERS.get(hw.kind, {}).get(codec, ()):
        if encoder in hw.encoders:
            return encoder
    return None


async def _rate(args: List[str]) -> float:
    code, seconds, error = await runner.runCommand(args, COMMAND_TIMEOUT_SECONDS)
    if code != 0 or seconds <= 0:
        logger.info(f"A pool benchmark command failed. {error}")
        return 0.0
    return round(CLIP_FRAMES / seconds, 1)


async def runBenchmark(hw: HardwareInfo, folder: Optional[str] = None) -> Dict[str, Any]:
    """Measure this machine. Never raises, a failed test counts as zero."""
    started = time.monotonic()
    work = tempfile.mkdtemp(prefix="kinora-pool-bench-", dir=folder)
    try:
        clip = os.path.join(work, "clip.mp4")
        code, _seconds, error = await runner.runCommand(clipCommand(clip), COMMAND_TIMEOUT_SECONDS)
        if code != 0:
            return {"version": RESULT_VERSION, "error": f"The test clip could not be made. {error}"}
        video: Dict[str, Dict[str, float]] = {}
        for codec in CODECS:
            entry: Dict[str, float] = {}
            encoder = gpuEncoder(hw, codec)
            if encoder:
                entry["gpu"] = await _rate(encodeCommand(replace(hw, encoders={encoder}), clip, codec))
            if codec == "h264":
                entry["cpu"] = await _rate(encodeCommand(fh.softwareOnly(hw), clip, codec))
            video[codec] = entry
        return {
            "version": RESULT_VERSION,
            "video": video,
            "decodeFps": await _rate(decodeCommand(clip)),
            "cpuCount": os.cpu_count() or 1,
            "cpu": runner.cpuModel(),
            "gpu": await runner.gpuName(hw),
            "hardwareKind": hw.kind,
            "seconds": round(time.monotonic() - started, 1),
            "measuredAt": runner.nowIso(),
        }
    except Exception as error:
        logger.exception("The pool benchmark failed")
        return {"version": RESULT_VERSION, "error": str(error) or error.__class__.__name__}
    finally:
        await asyncio.to_thread(shutil.rmtree, work, True)


def summary(benchmark: Optional[Dict[str, Any]]) -> Optional[str]:
    """A one line description of a benchmark for the pool page."""
    if not benchmark or benchmark.get("error"):
        return None
    video = benchmark.get("video") or {}
    parts = []
    h264 = video.get("h264") or {}
    if h264.get("gpu"):
        parts.append(f"GPU H.264 {h264['gpu']:.0f} fps")
    if h264.get("cpu"):
        parts.append(f"CPU H.264 {h264['cpu']:.0f} fps")
    for codec, label in (("hevc", "HEVC"), ("av1", "AV1")):
        rate = (video.get(codec) or {}).get("gpu")
        if rate:
            parts.append(f"GPU {label} {rate:.0f} fps")
    if benchmark.get("decodeFps"):
        parts.append(f"analysis {benchmark['decodeFps']:.0f} fps")
    return ", ".join(parts) or None
