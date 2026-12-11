"""
Load test of the stream service. It is not part of the test suite and runs on its own:

    python tests/load/streamLoad.py --viewers 4 --seconds 60

It starts the stream service with Granian on a free port, generates sample files with ffmpeg
in a temporary folder, writes play session records for them straight into Dragonfly and
plays N sessions of every method at once: direct play byte ranges, remuxed HLS, audio
conversion and full conversion. Each simulated player keeps BUFFER_SECONDS of media ahead of
its playhead like a browser player does, and counts a stall whenever the playhead reaches a
segment that has not arrived.

It reports per method the time to the first response headers, the time to the first segment, segment latency, stalls and
throughput, and for the whole run the CPU and memory of the server with its ffmpeg runs and
the latency of /health, which shows when the event loop falls behind. Every number is
measured during the run.

Needs Dragonfly (DRAGONFLY_HOST and DRAGONFLY_PORT, as the backend reads them) and ffmpeg.
--app-dir runs another copy of the backend source as the server, to compare two versions.
--same-file plays one file per method for every viewer, so viewers share conversions.
"""

import argparse
import asyncio
import json
import os
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from concurrent.futures import ProcessPoolExecutor
from typing import Dict, List, Optional

BACKEND = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BACKEND)

import httpx  # noqa: E402

BUFFER_SECONDS = 30.0
DIRECT_CHUNK_BYTES = 2 * 1024 * 1024
METHODS = ("direct", "remux", "audio", "transcode")
SAMPLE_SECONDS = 1.0
HEALTH_SECONDS = 0.25
# Load generating processes. One Python process reading every response falls behind the
# server well before the server does, which shows as slow first bytes and /health answers.
DEFAULT_CLIENTS = 8
# Time the client processes get to start, so every viewer begins at the same moment.
CLIENT_START_SECONDS = 3.0


def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y", *args], check=True)


def encoderWorks(name: str) -> bool:
    """
    Whether the encoder opens on this machine. ffmpeg lists every encoder it was built with,
    including NVENC on machines without an NVIDIA GPU, so one frame is encoded to find out.
    """
    command = ["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-f", "lavfi"]
    command += ["-i", "testsrc2=size=256x144:rate=1", "-frames:v", "1", "-c:v", name, "-f", "null", "-"]
    return subprocess.run(command, capture_output=True).returncode == 0


def makeMedia(folder: str, seconds: int) -> Dict[str, str]:
    """One sample file per method, with grain so the video has a realistic bitrate."""
    video = ["-f", "lavfi", "-i", f"testsrc2=size=1920x1080:rate=24,noise=alls=8:allf=t", "-t", str(seconds)]
    tone = ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", str(seconds)]
    nvenc = encoderWorks("h264_nvenc")
    h264 = ["-c:v", "h264_nvenc", "-preset", "p4"] if nvenc else ["-c:v", "libx264", "-preset", "ultrafast"]
    hevc = ["-c:v", "hevc_nvenc", "-preset", "p4"] if nvenc else ["-c:v", "libx265", "-preset", "ultrafast"]
    rate = ["-b:v", "8M", "-maxrate", "8M", "-bufsize", "16M", "-g", "48", "-pix_fmt", "yuv420p"]
    paths = {method: os.path.join(folder, f"{method}{'.mp4' if method == 'direct' else '.mkv'}") for method in METHODS}
    if all(os.path.exists(path) for path in paths.values()):
        return paths
    ffmpeg(*video, *tone, *h264, *rate, "-c:a", "aac", "-movflags", "+faststart", paths["direct"])
    ffmpeg("-i", paths["direct"], "-c", "copy", paths["remux"])
    ffmpeg(
        "-i", paths["direct"], "-map", "0:v", "-map", "0:a", "-c:v", "copy", "-c:a", "eac3", "-ac", "6", paths["audio"]
    )
    ffmpeg(*video, *tone, *hevc, *rate, "-c:a", "aac", paths["transcode"])
    return paths


def keyframes(path: str) -> List[float]:
    output = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-skip_frame",
            "nokey",
            "-show_entries",
            "frame=pts_time",
            "-of",
            "csv=p=0",
            path,
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [float(line) for line in output.split() if line.strip()]


def baseDecision(method: str) -> dict:
    decision = {
        "videoAction": "copy",
        "videoCodec": "h264",
        "targetHeight": None,
        "targetBitrate": None,
        "toneMap": False,
        "toneMapSource": None,
        "stripDolbyVision": False,
        "keepDolbyVision": False,
        "burnSubtitle": False,
        "audioAction": "copy",
        "audioCodec": "aac",
        "audioChannels": 2,
        "audioBitrate": None,
    }
    if method == "audio":
        decision.update(audioAction="convert", audioCodec="aac", audioChannels=2, audioBitrate=192000)
    if method == "transcode":
        decision.update(videoAction="convert", videoCodec="h264", targetBitrate=8_000_000)
    return decision


def makeRecord(method: str, path: str, duration: float, starts: Optional[List[float]], fileId: int) -> dict:
    return {
        "playSessionId": str(uuid.uuid4()),
        "userId": 1,
        "userSessionId": None,
        "profileId": 1,
        "mediaType": "movie",
        "mediaId": fileId,
        "fileId": fileId,
        "path": path,
        "duration": duration,
        "startPosition": 0,
        "method": method,
        "streamType": "file" if method == "direct" else "hls",
        "decision": baseDecision(method),
        "conversionKind": "video",
        "video": {
            "index": 0,
            "codec": "hevc" if method == "transcode" else "h264",
            "width": 1920,
            "height": 1080,
            "pixFmt": "yuv420p",
            "hdrType": "SDR",
            "fps": 24,
        },
        "audioIndex": 1,
        "segmentStarts": starts,
        "segmentKind": "fixed" if method == "transcode" else "keyframes",
        "subtitles": {},
        "imageSubtitles": {},
        "fonts": [],
        "burnSubtitle": None,
    }


def percentile(values: List[float], share: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(share * (len(ordered) - 1))))]


class Player:
    """One simulated viewer, keeping BUFFER_SECONDS ahead and counting stalls."""

    def __init__(self, client: httpx.AsyncClient, base: str, record: dict, token: str, seconds: float):
        self.client = client
        self.base = base
        self.record = record
        self.token = token
        self.seconds = seconds
        self.startTime: Optional[float] = None
        self.firstByte: Optional[float] = None
        self.opened: Optional[float] = None
        self.latencies: List[float] = []
        self.stalls = 0
        self.stallSeconds = 0.0
        self.bytes = 0
        self.errors: List[str] = []

    async def get(self, path: str, headers=None) -> httpx.Response:
        began = time.perf_counter()
        request = self.client.build_request("GET", f"{self.base}{path}?t={self.token}", headers=headers)
        response = await self.client.send(request, stream=True)
        if self.firstByte is None and self.opened is not None:
            self.firstByte = time.perf_counter() - self.opened
        try:
            await response.aread()
        finally:
            await response.aclose()
        self.latencies.append(time.perf_counter() - began)
        if response.status_code >= 400:
            self.errors.append(f"{response.status_code} {path} {response.text.strip()[:120]}")
        self.bytes += len(response.content)
        return response

    async def play(self, units: List[tuple], opened: float) -> None:
        """units are (media start, media end, fetch) in play order. opened is when the player started."""
        playStart = None
        for mediaStart, mediaEnd, fetch in units:
            if mediaStart >= self.seconds:
                break
            if playStart is not None:
                while mediaStart - (time.perf_counter() - playStart) > BUFFER_SECONDS:
                    await asyncio.sleep(0.05)
            await fetch()
            now = time.perf_counter()
            if playStart is None:
                self.startTime = now - opened
                playStart = now
                continue
            late = (now - playStart) - mediaStart
            if late > 0:
                self.stalls += 1
                self.stallSeconds += late
                playStart += late

    async def run(self) -> None:
        sessionPath = f"/stream/{self.record['playSessionId']}"
        opened = time.perf_counter()
        self.opened = opened
        try:
            if self.record["streamType"] == "file":
                size = os.path.getsize(self.record["path"])
                rate = size / self.record["duration"]
                units = []
                for offset in range(0, size, DIRECT_CHUNK_BYTES):
                    end = min(size, offset + DIRECT_CHUNK_BYTES) - 1

                    async def fetch(offset=offset, end=end):
                        await self.get(f"{sessionPath}/file", {"Range": f"bytes={offset}-{end}"})

                    units.append((offset / rate, (end + 1) / rate, fetch))
                await self.play(units, opened)
                return
            await self.get(f"{sessionPath}/master.m3u8")
            await self.get(f"{sessionPath}/v/index.m3u8")
            starts = self.record["segmentStarts"]
            ends = starts[1:] + [self.record["duration"]]
            units = []
            for index, (start, end) in enumerate(zip(starts, ends)):

                async def fetch(index=index, first=index == 0):
                    if first:
                        await self.get(f"{sessionPath}/v/init.mp4")
                    await self.get(f"{sessionPath}/v/{index}.m4s")

                units.append((start, end, fetch))
            await self.play(units, opened)
        except Exception as error:
            self.errors.append(f"{error.__class__.__name__} {error}")

    def result(self) -> dict:
        return {
            "method": self.record["method"],
            "startTime": self.startTime,
            "firstByte": self.firstByte,
            "latencies": self.latencies,
            "stalls": self.stalls,
            "stallSeconds": self.stallSeconds,
            "bytes": self.bytes,
            "errors": self.errors,
        }


async def playGroup(base: str, specs: List[dict], seconds: float, startAt: float) -> List[dict]:
    """Play every viewer of specs from one client, all starting at the wall clock time startAt."""
    async with httpx.AsyncClient(timeout=180, limits=httpx.Limits(max_connections=1000)) as http:
        players = [Player(http, base, spec["record"], spec["token"], seconds) for spec in specs]
        await asyncio.sleep(max(0.0, startAt - time.time()))
        await asyncio.gather(*(player.run() for player in players))
    return [player.result() for player in players]


def runClient(base: str, specs: List[dict], seconds: float, startAt: float) -> List[dict]:
    """One load generating process. Several of them keep the client side from limiting what is measured."""
    return asyncio.run(playGroup(base, specs, seconds, startAt))


class Sampler:
    """
    CPU and memory of the server and its ffmpeg runs, which share the server's process group,
    and /health latency. Processes outside the group, such as the load generating clients and
    whatever else runs in the container, are left out.
    """

    def __init__(self, base: str, serverGroup: int):
        self.base = base
        self.serverGroup = serverGroup
        self.cpu: List[float] = []
        self.serverCpu: List[float] = []
        self.rss: List[int] = []
        self.health: List[float] = []
        self.ticks = os.sysconf("SC_CLK_TCK")
        self.pageSize = os.sysconf("SC_PAGE_SIZE")

    def totals(self) -> tuple:
        """CPU jiffies of every process, CPU jiffies of the processes that are not ffmpeg, and resident pages."""
        jiffies, serverJiffies, pages = 0, 0, 0
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            try:
                with open(f"/proc/{name}/stat") as stat:
                    text = stat.read()
                command = text[text.index("(") + 1 : text.rindex(")")]
                fields = text.rsplit(")", 1)[1].split()
                if int(fields[2]) != self.serverGroup:
                    continue
                used = int(fields[11]) + int(fields[12])
                jiffies += used
                if command != "ffmpeg":
                    serverJiffies += used
                pages += int(fields[21])
            except OSError, IndexError, ValueError:
                continue
        return jiffies, serverJiffies, pages

    async def sampleCpu(self, stop: asyncio.Event) -> None:
        last, lastServer, _ = self.totals()
        lastAt = time.perf_counter()
        while not stop.is_set():
            await asyncio.sleep(SAMPLE_SECONDS)
            jiffies, serverJiffies, pages = self.totals()
            now = time.perf_counter()
            self.cpu.append(max(0, jiffies - last) / self.ticks / (now - lastAt) * 100)
            self.serverCpu.append(max(0, serverJiffies - lastServer) / self.ticks / (now - lastAt) * 100)
            self.rss.append(pages * self.pageSize)
            last, lastServer, lastAt = jiffies, serverJiffies, now

    async def sampleHealth(self, client: httpx.AsyncClient, stop: asyncio.Event) -> None:
        while not stop.is_set():
            began = time.perf_counter()
            try:
                await client.get(f"{self.base}/health")
                self.health.append(time.perf_counter() - began)
            except httpx.HTTPError:
                pass
            await asyncio.sleep(HEALTH_SECONDS)


def freePort() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


async def waitForServer(base: str, timeout: float = 60) -> None:
    deadline = time.time() + timeout
    async with httpx.AsyncClient() as client:
        while time.time() < deadline:
            try:
                if (await client.get(f"{base}/health")).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.2)
    raise RuntimeError("The stream service did not start")


async def forgetHardware(client) -> None:
    """Drop cached detection results, so the server under test detects with its own code."""
    from app.services.ffmpeg_hardware import CACHE_KEY_PREFIX
    from app.services.playback.limits import STREAM_HARDWARE_KEY

    await client.delete(STREAM_HARDWARE_KEY)
    async for key in client.scan_iter(match=f"{CACHE_KEY_PREFIX}*"):
        await client.delete(key)


async def waitForHardware(client, timeout: float = 120) -> None:
    """Wait for the server's hardware detection, which the first conversion would otherwise wait for."""
    from app.services.playback.limits import STREAM_HARDWARE_KEY

    deadline = time.time() + timeout
    while time.time() < deadline:
        if await client.exists(STREAM_HARDWARE_KEY):
            return
        await asyncio.sleep(0.2)
    print("The server did not report its hardware, so the first conversions include detection", file=sys.stderr)


def formatSeconds(value: Optional[float]) -> str:
    return "" if value is None else f"{value:.3f}"


def report(players: Dict[str, List[dict]], sampler: Sampler, wall: float) -> dict:
    summary = {"wallSeconds": round(wall, 1), "methods": {}}
    for method, group in players.items():
        latencies = [value for player in group for value in player["latencies"]]
        starts = [player["startTime"] for player in group if player["startTime"] is not None]
        firstBytes = [player["firstByte"] for player in group if player["firstByte"] is not None]
        errors = [error for player in group for error in player["errors"]]
        summary["methods"][method] = {
            "viewers": len(group),
            "startP50": percentile(starts, 0.5),
            "startMax": max(starts) if starts else None,
            "firstByteP50": percentile(firstBytes, 0.5),
            "firstByteMax": max(firstBytes) if firstBytes else None,
            "latencyP50": percentile(latencies, 0.5),
            "latencyP95": percentile(latencies, 0.95),
            "latencyMax": max(latencies) if latencies else None,
            "stalls": sum(player["stalls"] for player in group),
            "stallSeconds": round(sum(player["stallSeconds"] for player in group), 2),
            "megabitsPerSecond": round(sum(player["bytes"] for player in group) * 8 / 1e6 / wall, 1),
            "errorCount": len(errors),
            "errors": errors[:5],
        }
    summary["cpuPercentMean"] = round(statistics.mean(sampler.cpu), 1) if sampler.cpu else None
    summary["cpuPercentPeak"] = round(max(sampler.cpu), 1) if sampler.cpu else None
    summary["serverCpuPercentMean"] = round(statistics.mean(sampler.serverCpu), 1) if sampler.serverCpu else None
    summary["serverCpuPercentPeak"] = round(max(sampler.serverCpu), 1) if sampler.serverCpu else None
    summary["rssPeakMegabytes"] = round(max(sampler.rss) / 1e6, 1) if sampler.rss else None
    summary["healthP50"] = percentile(sampler.health, 0.5)
    summary["healthP99"] = percentile(sampler.health, 0.99)
    return summary


def printReport(summary: dict) -> None:
    rows = [
        [
            "Method",
            "Viewers",
            "First byte p50",
            "max",
            "Start p50",
            "Start max",
            "Latency p50",
            "p95",
            "max",
            "Stalls",
            "Stall s",
            "Mbit/s",
        ]
    ]
    for method, entry in summary["methods"].items():
        rows.append(
            [
                method,
                str(entry["viewers"]),
                formatSeconds(entry["firstByteP50"]),
                formatSeconds(entry["firstByteMax"]),
                formatSeconds(entry["startP50"]),
                formatSeconds(entry["startMax"]),
                formatSeconds(entry["latencyP50"]),
                formatSeconds(entry["latencyP95"]),
                formatSeconds(entry["latencyMax"]),
                str(entry["stalls"]),
                str(entry["stallSeconds"]),
                str(entry["megabitsPerSecond"]),
            ]
        )
    widths = [max(len(row[index]) for row in rows) for index in range(len(rows[0]))]
    for row in rows:
        print("  ".join(value.ljust(width) for value, width in zip(row, widths)))
    print(
        f"\nWall {summary['wallSeconds']} s. Server and ffmpeg CPU mean {summary['cpuPercentMean']}% and peak "
        f"{summary['cpuPercentPeak']}% of one core, of that the server process mean "
        f"{summary['serverCpuPercentMean']}% and peak {summary['serverCpuPercentPeak']}%, memory peak {summary['rssPeakMegabytes']} MB. /health latency "
        f"p50 {formatSeconds(summary['healthP50'])} s and p99 {formatSeconds(summary['healthP99'])} s."
    )
    for method, entry in summary["methods"].items():
        if entry["errorCount"]:
            print(f"{method} had {entry['errorCount']} failed requests, the first ones:")
        for error in entry["errors"]:
            print(f"{method} error: {error}")


async def endRecords(records, specs: List[dict]) -> None:
    if not specs:
        return
    from app.core.cache import getCacheClient

    try:
        client = await getCacheClient()
        for spec in specs:
            await records.endRecord(client, spec["record"])
    except Exception as error:
        print(f"Could not end the run's play session records. {error}", file=sys.stderr)


async def main(arguments) -> int:
    from app.core.cache import getCacheClient
    from app.core.stream_tokens import signStreamToken
    from app.services.playback import records, segments

    work = tempfile.mkdtemp(prefix="kinora-load-")
    secrets = os.path.join(work, "secrets")
    os.makedirs(secrets)
    os.environ["KINORA_SECRETS_DIR"] = secrets
    signStreamToken({"probe": True}, 60)
    mediaFolder = arguments.media or os.path.join(work, "media")
    os.makedirs(mediaFolder, exist_ok=True)
    print(f"Generating {arguments.media_seconds} s sample files in {mediaFolder}", file=sys.stderr)
    paths = makeMedia(mediaFolder, arguments.media_seconds)

    await forgetHardware(await getCacheClient())
    port = freePort()
    base = f"http://127.0.0.1:{port}"
    appDir = os.path.abspath(arguments.app_dir or BACKEND)
    env = dict(os.environ, PYTHONPATH=appDir, STREAM_CACHE_DIR=os.path.join(work, "cache"), STREAM_CACHE_MAX_GB="50")
    granian = shutil.which("granian") or os.path.join(os.path.dirname(sys.executable), "granian")
    server = subprocess.Popen(
        [
            granian,
            "--interface",
            "rsgi",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--workers",
            str(arguments.workers),
            "--no-ws",
            "--log-level",
            arguments.server_log_level,
            *(
                ["--runtime-blocking-threads", str(arguments.runtime_blocking_threads)]
                if arguments.runtime_blocking_threads
                else []
            ),
            "app.stream.main:rsgiApp",
        ],
        cwd=appDir,
        env=env,
        start_new_session=True,
    )
    specs: List[dict] = []
    try:
        await waitForServer(base)
        client = await getCacheClient()
        await waitForHardware(client)
        methods = [method for method in arguments.methods.split(",") if method in METHODS]
        fileId = 900000
        keyframeCache: Dict[str, List[float]] = {}
        async with httpx.AsyncClient(timeout=60) as http:
            for method in methods:
                for viewer in range(arguments.viewers):
                    path = paths[method]
                    if not arguments.same_file and viewer > 0:
                        copy = f"{os.path.splitext(path)[0]}-{viewer}{os.path.splitext(path)[1]}"
                        if not os.path.exists(copy):
                            shutil.copyfile(path, copy)
                        path = copy
                    duration = float(arguments.media_seconds)
                    if method == "transcode":
                        starts = segments.convertedSegmentStarts(duration)
                    elif method == "direct":
                        starts = None
                    else:
                        keyframeCache.setdefault(paths[method], keyframes(paths[method]))
                        starts = segments.keyframeSegmentStarts(keyframeCache[paths[method]], duration)
                    fileId += 1
                    record = makeRecord(
                        method, path, duration, starts, fileId if not arguments.same_file else hash(method) % 1000
                    )
                    await records.saveRecord(client, record)
                    token = signStreamToken({"u": 1, "s": record["playSessionId"], "f": record["fileId"]}, 3600)
                    specs.append({"record": record, "token": token})
            clients = max(1, min(arguments.clients, len(specs)))
            groups = [specs[index::clients] for index in range(clients)]
            sampler = Sampler(base, server.pid)
            stop = asyncio.Event()
            samplers = [
                asyncio.create_task(sampler.sampleCpu(stop)),
                asyncio.create_task(sampler.sampleHealth(http, stop)),
            ]
            loop = asyncio.get_running_loop()
            with ProcessPoolExecutor(max_workers=clients) as pool:
                startAt = time.time() + CLIENT_START_SECONDS
                began = time.perf_counter() + CLIENT_START_SECONDS
                results = await asyncio.gather(
                    *(
                        loop.run_in_executor(pool, runClient, base, group, arguments.seconds, startAt)
                        for group in groups
                    )
                )
            wall = time.perf_counter() - began
            stop.set()
            await asyncio.gather(*samplers)
        players: Dict[str, List[dict]] = {method: [] for method in methods}
        for result in results:
            for player in result:
                players[player["method"]].append(player)
        summary = report(players, sampler, wall)
        summary.update(
            {
                "workers": arguments.workers,
                "runtimeBlockingThreads": arguments.runtime_blocking_threads,
                "clients": clients,
                "sameFile": arguments.same_file,
                "appDir": appDir,
            }
        )
        if arguments.json:
            print(json.dumps(summary, indent=1))
        else:
            printReport(summary)
    finally:
        # Ends every record the run saved, after a failed or interrupted run as well, so none
        # stays listed as a live play session until it expires.
        await endRecords(records, specs)
        os.killpg(server.pid, signal.SIGTERM)
        try:
            server.wait(timeout=20)
        except subprocess.TimeoutExpired:
            os.killpg(server.pid, signal.SIGKILL)
        if not arguments.keep:
            shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Kinora stream service load test")
    parser.add_argument("--viewers", type=int, default=4, help="sessions of every method at once")
    parser.add_argument("--methods", default=",".join(METHODS))
    parser.add_argument("--seconds", type=float, default=60, help="media seconds each viewer plays")
    parser.add_argument("--media-seconds", type=int, default=90, help="length of the sample files")
    parser.add_argument("--media", help="folder for the sample files, kept between runs")
    parser.add_argument("--workers", type=int, default=1, help="Granian workers of the server")
    parser.add_argument(
        "--clients", type=int, default=DEFAULT_CLIENTS, help="load generating processes the viewers are spread over"
    )
    parser.add_argument("--app-dir", help="backend source the server runs, the current one by default")
    parser.add_argument("--same-file", action="store_true", help="every viewer of a method plays the same file")
    parser.add_argument(
        "--runtime-blocking-threads",
        type=int,
        help="Granian I/O threads that open and read files for file responses, Granian's default when left out",
    )
    parser.add_argument(
        "--server-log-level", default="warning", help="Granian log level, info shows files Granian could not open"
    )
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--keep", action="store_true", help="keep the temporary folder")
    sys.exit(asyncio.run(main(parser.parse_args())))
