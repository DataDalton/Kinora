"""
The benchmark run.

Clips are generated with ffmpeg's test sources, never taken from the library, and kept in a
folder between runs. Every timed command is built by the same code a real conversion uses
(ffmpeg_hardware.buildVideoArgs and the stream service's audio arguments), so the numbers
describe the pipeline playback and batch conversion run.

Speeds are wall clock. realtime is seconds of media converted per second, so a realtime of
3 keeps up with three viewers. The capacity test runs N conversions of one kind at once,
doubling N while every one of them stays above REALTIME_NEEDED and then narrowing down
between the last N that held and the first that did not. GPU encodes past the driver's
session limit use the CPU encoder, as the stream service does.
"""

import asyncio
import logging
import os
import platform
import re
import shutil
import socket
import time
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional

from app.services import ffmpeg_hardware as fh
from app.services.ffmpeg_hardware import HardwareInfo
from app.services.playback import encoder_sessions

logger = logging.getLogger(__name__)

RESULT_VERSION = 1
VIDEO_SECONDS = 10
AUDIO_SECONDS = 60
FRAME_RATE = 24
# Speed every conversion of a capacity trial must hold for N viewers to count as sustained.
# Above 1 so seeks and the segments the player buffers ahead still arrive in time.
REALTIME_NEEDED = 1.1
MAX_VIDEO_STREAMS = 64
MAX_AUDIO_STREAMS = 256
COMMAND_TIMEOUT_SECONDS = 600
CLIP_VERSION = 2

VIDEO_BITRATES = {1080: 8_000_000, 2160: 20_000_000}
AUDIO_TESTS = (
    ("AAC stereo", {"audioAction": "convert", "audioCodec": "aac", "audioChannels": 2, "audioBitrate": 192000}),
    ("AAC 5.1", {"audioAction": "convert", "audioCodec": "aac", "audioChannels": 6, "audioBitrate": 384000}),
    ("FLAC 5.1", {"audioAction": "convert", "audioCodec": "flac", "audioChannels": 6}),
)
CAPACITY_KINDS = (
    ("video1080", "1080p H.264 from HEVC"),
    ("hdr4k", "4K HDR to 1080p SDR"),
    ("audio", "Audio only"),
)
CODEC_LABELS = {"h264": "H.264", "hevc": "HEVC", "av1": "AV1", "vp9": "VP9"}

Progress = Callable[[str, float], Awaitable[None]]


async def _noProgress(text: str, fraction: float) -> None:
    return None


def _ffmpeg() -> List[str]:
    return [fh.FFMPEG, "-hide_banner", "-nostdin", "-loglevel", "error", "-y"]


async def runCommand(args: List[str], timeout: float = COMMAND_TIMEOUT_SECONDS) -> tuple[int, float, str]:
    """Run ffmpeg and return its exit code, wall seconds and the end of its error output."""
    started = time.perf_counter()
    try:
        process = await asyncio.create_subprocess_exec(
            *args, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
        )
    except (FileNotFoundError, PermissionError) as error:
        return 127, 0.0, str(error)
    try:
        _out, errors = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        return -1, time.perf_counter() - started, "timed out"
    lines = errors.decode("utf-8", "replace").strip().splitlines()
    return process.returncode, time.perf_counter() - started, lines[-1] if lines else ""


# Clips


def clipFolder() -> str:
    base = os.getenv("STREAM_CACHE_DIR") or os.path.join(os.getenv("TMPDIR") or "/tmp", "kinora")
    return os.path.join(base, "benchmark")


CLIPS = {
    "hevc1080": {"size": "1920x1080", "hdr": False, "bitrate": "8M"},
    "hevc4k": {"size": "3840x2160", "hdr": False, "bitrate": "20M"},
    "hdr4k": {"size": "3840x2160", "hdr": True, "bitrate": "20M"},
}


def clipCommand(name: str, path: str, seconds: int, hw: HardwareInfo) -> List[str]:
    """
    A generated test clip. Moving test patterns with a little grain decode and encode like
    filmed video, where the bare pattern compresses to almost nothing.
    """
    spec = CLIPS[name]
    source = f"testsrc2=size={spec['size']}:rate={FRAME_RATE},noise=alls=8:allf=t"
    args = _ffmpeg() + ["-f", "lavfi", "-i", source, "-t", str(seconds)]
    nvenc = "hevc_nvenc" in hw.encoders
    if spec["hdr"]:
        # libx265 writes the mastering display metadata of a real HDR10 release, which NVENC
        # cannot add to generated frames and tonemap_vaapi needs.
        args += ["-vf", "format=yuv420p10le,setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc"]
        args += [*fh.HDR10_COLOR_ARGS, "-c:v", "libx265", "-preset", "ultrafast", "-x265-params", fh.HDR10_X265_PARAMS]
    elif nvenc:
        args += ["-c:v", "hevc_nvenc", "-preset", "p4", "-profile:v", "main"]
    else:
        args += ["-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=error"]
    args += ["-b:v", spec["bitrate"], "-g", str(FRAME_RATE * 2), path]
    return args


def audioClipCommand(path: str, seconds: int) -> List[str]:
    """Six channels of noise encoded as Dolby Digital Plus 5.1, the usual surround track of a release."""
    graph = "[0]asplit=6[a][b][c][d][e][f];[a][b][c][d][e][f]join=inputs=6:channel_layout=5.1[out]"
    return _ffmpeg() + [
        "-f",
        "lavfi",
        "-i",
        "anoisesrc=color=pink:sample_rate=48000:amplitude=0.2",
        "-filter_complex",
        graph,
        "-map",
        "[out]",
        "-t",
        str(seconds),
        "-c:a",
        "eac3",
        "-b:a",
        "640k",
        path,
    ]


def removeOldClips(folder: str) -> None:
    """Delete clips this module generated under an earlier CLIP_VERSION, since no run reads them again."""
    current = f"-v{CLIP_VERSION}."
    for name in os.listdir(folder):
        if re.search(r"-v\d+\.mk[av]$", name) and current not in name:
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                pass


async def prepareClips(hw: HardwareInfo, videoSeconds: int, audioSeconds: int, progress: Progress) -> Dict[str, str]:
    """The clips of a run, generated once per length and kept in clipFolder."""
    folder = clipFolder()
    os.makedirs(folder, exist_ok=True)
    removeOldClips(folder)
    paths = {}
    for name in CLIPS:
        path = os.path.join(folder, f"{name}-{videoSeconds}s-v{CLIP_VERSION}.mkv")
        if not os.path.exists(path):
            await progress(f"Generating the {name} clip", 0.0)
            temporary = f"{path}.{uuid.uuid4().hex}.mkv"
            code, _wall, error = await runCommand(clipCommand(name, temporary, videoSeconds, hw))
            if code != 0:
                raise RuntimeError(f"The {name} clip could not be generated. {error}")
            os.replace(temporary, path)
        paths[name] = path
    path = os.path.join(folder, f"surround-{audioSeconds}s-v{CLIP_VERSION}.mka")
    if not os.path.exists(path):
        await progress("Generating the audio clip", 0.0)
        temporary = f"{path}.{uuid.uuid4().hex}.mka"
        code, _wall, error = await runCommand(audioClipCommand(temporary, audioSeconds))
        if code != 0:
            raise RuntimeError(f"The audio clip could not be generated. {error}")
        os.replace(temporary, path)
    paths["surround"] = path
    return paths


# Commands


def onlyEncoder(hw: HardwareInfo, encoder: str) -> HardwareInfo:
    """hw with a single encoder, so buildVideoArgs picks that one."""
    return replace(hw, encoders={encoder})


def videoCommand(
    hw: HardwareInfo,
    source: str,
    *,
    sourceHdrType: str,
    sourcePixFmt: str,
    targetCodec: str,
    targetHeight: Optional[int],
    targetBitrate: int,
    toneMap: bool = False,
    threads: Optional[int] = None,
) -> List[str]:
    video = fh.buildVideoArgs(
        hw,
        sourceCodec="hevc",
        sourceHdrType=sourceHdrType,
        sourcePixFmt=sourcePixFmt,
        targetCodec=targetCodec,
        targetHeight=targetHeight,
        targetBitrate=targetBitrate,
        toneMap=toneMap,
        keyframeSeconds=6.0,
        threads=threads,
    )
    args = _ffmpeg() + video.inputArgs + ["-i", source, "-map", "0:v:0"]
    return args + video.filterArgs + video.encoderArgs + ["-an", "-f", "null", "-"]


def decodeCommand(hw: HardwareInfo, source: str, onGpu: bool) -> List[str]:
    """Decode only. GPU frames stay on the card, so the time is the decoder's alone."""
    args = _ffmpeg()
    domain = fh.KIND_DOMAINS.get(hw.kind)
    if onGpu and domain == "cuda":
        args += ["-hwaccel", "cuda", "-hwaccel_device", hw.device or "0", "-hwaccel_output_format", "cuda"]
    elif onGpu and domain == "vaapi":
        args += ["-hwaccel", "vaapi", "-hwaccel_device", hw.device or "/dev/dri/renderD128"]
        args += ["-hwaccel_output_format", "vaapi"]
    return args + ["-i", source, "-map", "0:v:0", "-c:v", fh.PASSTHROUGH_ENCODER, "-f", "null", "-"]


def audioCommand(source: str, decision: Dict[str, Any], threads: Optional[int] = None) -> List[str]:
    from app.stream.commands import audioArgs

    args = _ffmpeg() + ["-i", source, "-map", "0:a:0", "-vn", *audioArgs(decision)]
    if threads:
        args += ["-threads", str(threads)]
    return args + ["-f", "null", "-"]


def testEntry(
    group: str, name: str, detail: str, encoder: Optional[str], seconds: float, code: int, wall: float, error: str
):
    entry = {"group": group, "name": name, "detail": detail, "encoder": encoder, "seconds": seconds}
    if code != 0 or wall <= 0:
        entry.update({"wallSeconds": round(wall, 3), "fps": None, "realtime": None, "error": error or f"exit {code}"})
        return entry
    entry.update(
        {
            "wallSeconds": round(wall, 3),
            "fps": round(seconds * FRAME_RATE / wall, 1) if group != "audio" else None,
            "realtime": round(seconds / wall, 2),
            "error": None,
        }
    )
    return entry


def encodersByCodec(hw: HardwareInfo) -> List[tuple[str, str]]:
    """(target codec, encoder) for every working encoder, GPU encoders first."""
    pairs = []
    for codec in fh.TARGET_CODECS:
        for encoder in fh.HARDWARE_ENCODERS.get(hw.kind, {}).get(codec, ()):
            if encoder in hw.encoders:
                pairs.append((codec, encoder))
        software = next((name for name in fh.SOFTWARE_ENCODERS[codec] if name in hw.encoders), None)
        if software:
            pairs.append((codec, software))
    return pairs


def plannedTests(hw: HardwareInfo, clips: Dict[str, str], videoSeconds: int, audioSeconds: int) -> List[dict]:
    """Every single-conversion test of a run as {group, name, detail, encoder, seconds, args}."""
    tests = []
    for onGpu in ([True, False] if fh.KIND_DOMAINS.get(hw.kind) and "hevc" in hw.decoders else [False]):
        place = "GPU" if onGpu else "CPU"
        for clip, label in (("hevc1080", "1080p HEVC"), ("hevc4k", "4K HEVC")):
            tests.append(
                {
                    "group": "decode",
                    "name": f"Decode {label}",
                    "detail": f"{place} decoder",
                    "encoder": None,
                    "seconds": videoSeconds,
                    "args": decodeCommand(hw, clips[clip], onGpu),
                }
            )
    for codec, encoder in encodersByCodec(hw):
        single = onlyEncoder(hw, encoder)
        for height, detail in ((1080, "4K HEVC to 1080p"), (2160, "4K HEVC to 4K")):
            tests.append(
                {
                    "group": "video",
                    "name": f"{CODEC_LABELS[codec]} {'1080p' if height == 1080 else '4K'}",
                    "detail": detail,
                    "encoder": encoder,
                    "seconds": videoSeconds,
                    "args": videoCommand(
                        single,
                        clips["hevc4k"],
                        sourceHdrType="SDR",
                        sourcePixFmt="yuv420p",
                        targetCodec=codec,
                        targetHeight=height if height == 1080 else None,
                        targetBitrate=VIDEO_BITRATES[height],
                    ),
                }
            )
    toneMaps = [hw.toneMapFilter] if hw.toneMapFilter else []
    if hw.toneMapFilter and hw.toneMapFilter != "zscale+tonemap" and {"zscale", "tonemap"} <= hw.filters:
        toneMaps.append("zscale+tonemap")
    encoder = fh.chooseEncoder(hw, "h264")
    for toneMap in toneMaps:
        mapped = replace(hw, toneMapFilter=toneMap)
        tests.append(
            {
                "group": "tonemap",
                "name": "HDR to SDR",
                "detail": f"4K HDR10 to 1080p H.264 with {toneMap}",
                "encoder": encoder,
                "seconds": videoSeconds,
                "args": videoCommand(
                    mapped,
                    clips["hdr4k"],
                    sourceHdrType="HDR10",
                    sourcePixFmt="yuv420p10le",
                    targetCodec="h264",
                    targetHeight=1080,
                    targetBitrate=VIDEO_BITRATES[1080],
                    toneMap=True,
                ),
            }
        )
    for name, decision in AUDIO_TESTS:
        tests.append(
            {
                "group": "audio",
                "name": name,
                "detail": "Dolby Digital Plus 5.1 source",
                "encoder": decision["audioCodec"],
                "seconds": audioSeconds,
                "args": audioCommand(clips["surround"], decision),
            }
        )
    return tests


# Capacity


def capacityCommand(kind: str, hw: HardwareInfo, clips: Dict[str, str], onGpu: bool, threads: Optional[int]):
    """One conversion of a capacity kind. onGpu False keeps the GPU decoder but encodes on the CPU."""
    if kind == "audio":
        return audioCommand(clips["surround"], AUDIO_TESTS[0][1], threads)
    encoderHw = hw if onGpu else fh.withoutGpuEncoders(hw)
    if kind == "video1080":
        return videoCommand(
            encoderHw,
            clips["hevc1080"],
            sourceHdrType="SDR",
            sourcePixFmt="yuv420p",
            targetCodec="h264",
            targetHeight=None,
            targetBitrate=VIDEO_BITRATES[1080],
            threads=threads,
        )
    return videoCommand(
        encoderHw,
        clips["hdr4k"],
        sourceHdrType="HDR10",
        sourcePixFmt="yuv420p10le",
        targetCodec="h264",
        targetHeight=1080,
        targetBitrate=VIDEO_BITRATES[1080],
        toneMap=True,
        threads=threads,
    )


async def runTrial(kind: str, streams: int, hw: HardwareInfo, clips: Dict[str, str], seconds: float, client) -> dict:
    """streams conversions of one kind at once, each as fast as it goes."""
    gpu = kind != "audio" and fh.usesGpuEncoder(hw, "h264")
    threads = fh.threadCount(streams - 1)
    claims: List[Optional[str]] = []
    commands = []
    for _ in range(streams):
        claim = None
        if gpu:
            candidate = f"benchmark:{uuid.uuid4().hex}"
            if await encoder_sessions.acquire(client, candidate, hw.encoderSessionLimit):
                claim = candidate
        claims.append(claim)
        commands.append(capacityCommand(kind, hw, clips, claim is not None, threads))
    try:
        results = await asyncio.gather(*(runCommand(args) for args in commands))
    finally:
        for claim in claims:
            if claim:
                await encoder_sessions.release(client, claim)
    failed = [error for code, _wall, error in results if code != 0]
    speeds = [seconds / wall if code == 0 and wall > 0 else 0.0 for code, wall, _error in results]
    return {
        "streams": streams,
        "minSpeed": round(min(speeds), 2),
        "totalSpeed": round(sum(speeds), 2),
        "gpuEncodes": sum(1 for claim in claims if claim),
        "error": failed[0] if failed else None,
    }


def sustained(trial: dict) -> bool:
    return trial["error"] is None and trial["minSpeed"] >= REALTIME_NEEDED


async def measureCapacity(
    kind: str, hw: HardwareInfo, clips: Dict[str, str], seconds: float, client, progress: Progress, fraction: float
) -> dict:
    """The most conversions of a kind that all hold REALTIME_NEEDED, by doubling and then halving the step."""
    limit = MAX_AUDIO_STREAMS if kind == "audio" else MAX_VIDEO_STREAMS
    trials = []
    held, failedAt = 0, None
    streams = 1
    while streams <= limit:
        await progress(f"Capacity of {dict(CAPACITY_KINDS)[kind]} with {streams} at once", fraction)
        trial = await runTrial(kind, streams, hw, clips, seconds, client)
        trials.append(trial)
        if not sustained(trial):
            failedAt = streams
            break
        held = streams
        streams *= 2
    if failedAt is not None:
        low, high = held, failedAt
        while high - low > 1:
            middle = (low + high) // 2
            await progress(f"Capacity of {dict(CAPACITY_KINDS)[kind]} with {middle} at once", fraction)
            trial = await runTrial(kind, middle, hw, clips, seconds, client)
            trials.append(trial)
            if sustained(trial):
                low = middle
            else:
                high = middle
        held = low
    return {
        "kind": kind,
        "label": dict(CAPACITY_KINDS)[kind],
        "streams": held,
        "atLeast": failedAt is None,
        "encoder": "aac" if kind == "audio" else fh.chooseEncoder(hw, "h264"),
        "trials": sorted(trials, key=lambda trial: trial["streams"]),
    }


# Run


async def ffmpegVersion() -> str:
    code, output = await fh._run([fh.FFMPEG, "-hide_banner", "-version"], fh.LIST_TIMEOUT_SECONDS)
    first = output.splitlines()[0] if code == 0 and output else ""
    return first.replace("ffmpeg version ", "").split(" Copyright")[0].strip() or "unknown"


def cpuModel() -> str:
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as info:
            for line in info:
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or platform.machine()


async def gpuName(hw: HardwareInfo) -> Optional[str]:
    """
    The model of the GPU that does the work. The VAAPI driver line stands in when the model is
    unknown, since one driver serves every GPU of a vendor and does not tell them apart.
    """
    if hw.kind == "nvidia" and shutil.which("nvidia-smi"):
        code, output = await fh._run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"], 15)
        if code == 0 and output.strip():
            return output.strip().splitlines()[0]
    if hw.kind in ("intel", "amd") and hw.device:
        title = await asyncio.to_thread(fh.gpuTitle, hw.kind, hw.device)
        return title or await fh.vainfoDriver(hw.device) or fh.VENDOR_LABELS[hw.kind]
    return None


def nowIso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def runBenchmark(
    hw: HardwareInfo,
    *,
    target: str,
    runId: Optional[str] = None,
    progress: Progress = _noProgress,
    client=None,
    videoSeconds: int = VIDEO_SECONDS,
    audioSeconds: int = AUDIO_SECONDS,
    capacity: bool = True,
) -> Dict[str, Any]:
    """A whole run on this container's hardware. target names where it ran, stream or transcode."""
    result: Dict[str, Any] = {
        "version": RESULT_VERSION,
        "runId": runId or str(uuid.uuid4()),
        "target": target,
        "host": socket.gethostname(),
        "startedAt": nowIso(),
        "ffmpegVersion": await ffmpegVersion(),
        "cpu": {"model": cpuModel(), "threads": os.cpu_count() or 1},
        "gpu": await gpuName(hw),
        "hardware": hw.toDict(),
        "videoSeconds": videoSeconds,
        "audioSeconds": audioSeconds,
        "realtimeNeeded": REALTIME_NEEDED,
        "tests": [],
        "capacity": [],
    }
    clips = await prepareClips(hw, videoSeconds, audioSeconds, progress)
    await fh.warmGpuKernels(hw)
    tests = plannedTests(hw, clips, videoSeconds, audioSeconds)
    steps = len(tests) + (len(CAPACITY_KINDS) if capacity else 0)
    for index, test in enumerate(tests):
        await progress(f"{test['name']}, {test['detail']}", index / steps)
        code, wall, error = await runCommand(test["args"])
        result["tests"].append(
            testEntry(test["group"], test["name"], test["detail"], test["encoder"], test["seconds"], code, wall, error)
        )
    if capacity:
        for offset, (kind, _label) in enumerate(CAPACITY_KINDS):
            if kind == "hdr4k" and not hw.toneMapFilter:
                continue
            seconds = audioSeconds if kind == "audio" else videoSeconds
            fraction = (len(tests) + offset) / steps
            result["capacity"].append(await measureCapacity(kind, hw, clips, seconds, client, progress, fraction))
    result["finishedAt"] = nowIso()
    await progress("Finished", 1.0)
    return result
