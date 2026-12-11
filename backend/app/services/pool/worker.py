"""
A compute pool worker, run on another of the user's machines from the backend image:

    python -m app.services.pool.worker pair SERVER CODE [--name NAME]
    python -m app.services.pool.worker run

pair connects to the relay at SERVER, a host name or address with an optional :port, proves
the pairing code Kinora showed, and keeps its key and the relay's key in the state folder,
KINORA_WORKER_DIR. run keeps a link to the relay open, connecting again after a drop, and runs
the jobs the relay sends.

The worker has no access to the library. ffmpeg reads each input from a small HTTP server on
the loopback address that answers ranges by asking the relay for the bytes over the link, so
seeking works like on a local file. Files a job writes go back over the link, for live
conversion each chunk as soon as ffmpeg lists it in its playlist and for other jobs all at
the end. Jobs run at the lowest priority and in their own folder under the state folder,
removed when the job ends.

The worker reports every few seconds whether its machine is idle, since background jobs go only
to idle machines and a machine that stops being idle hands its background jobs back. Live
conversions go to it whenever it is on. Idle means the CPU time taken by everything other than
this worker's jobs stayed under IDLE_CPU_SHARE over the last IDLE_WINDOW_SECONDS, and on NVIDIA
machines also that the GPU was not busy while no job of this worker used it. Docker Desktop runs containers in a
virtual machine, so there only the load inside that machine counts.
"""

import argparse
import asyncio
import collections
import json
import logging
import os
import re
import shutil
import signal
import socket
import ssl
import sys
import time
import uuid
from typing import Any, Deque, Dict, List, Optional, Tuple

from aiohttp import web

from app.services import ffmpeg_hardware
from app.services.ffmpeg_hardware import HardwareInfo
from app.services.mesh.protocol import clientContext
from app.services.pool import benchmark, link

logger = logging.getLogger("kinora.pool.worker")

STATE_DIR = os.getenv("KINORA_WORKER_DIR", "/var/lib/kinora-worker")
STATE_FILE = "worker.json"
JOBS_FOLDER = "jobs"
VERSION = os.getenv("APP_VERSION", "1")
RECONNECT_MIN_SECONDS = 1.0
RECONNECT_MAX_SECONDS = 30.0
UNPAIRED_POLL_SECONDS = 30.0
LOAD_SECONDS = 5.0
READ_TIMEOUT_SECONDS = 30.0
# Reads in flight per ffmpeg input request.
READ_WINDOW = 8
WATCH_SECONDS = 0.1
NICENESS = 19
IDLE_CPU_SHARE = 0.25
IDLE_GPU_PERCENT = 30
IDLE_WINDOW_SECONDS = 60
HLS_PLAYLIST = "chunks.m3u8"
HLS_INIT = "init.mp4"
MUSIC_SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "music_features_worker.py")
LUT_NAME = re.compile(r"lut3d=file=([^:,]+/tonemap-(pq|hlg)(?:-([a-z]+))?-\d+\.cube)")
LUT_TRANSFERS = {"pq": "smpte2084", "hlg": "arib-std-b67"}


# State


def statePath() -> str:
    return os.path.join(STATE_DIR, STATE_FILE)


def loadState() -> Dict[str, Any]:
    try:
        with open(statePath(), encoding="utf-8") as stateFile:
            state = json.load(stateFile)
            return state if isinstance(state, dict) else {}
    except OSError, ValueError:
        return {}


def saveState(state: Dict[str, Any]) -> None:
    os.makedirs(STATE_DIR, exist_ok=True)
    temporary = statePath() + ".tmp"
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stateFile:
        json.dump(state, stateFile)
    os.replace(temporary, statePath())


def workerKey(state: Dict[str, Any]):
    if not state.get("privateKey"):
        state["privateKey"] = link.keyToHex(link.newKey())
    return link.keyFromHex(state["privateKey"])


def parseServer(text: str) -> Tuple[str, int]:
    """Host and port of SERVER, which may be host, host:port, [v6]:port or a URL."""
    value = (text or "").strip()
    value = re.sub(r"^[a-z]+://", "", value).split("/")[0]
    if value.startswith("["):
        host, _, rest = value[1:].partition("]")
        port = rest.lstrip(":")
    elif value.count(":") == 1:
        host, port = value.split(":")
    else:
        host, port = value, ""
    if not host:
        raise ValueError("Give the address of the Kinora server.")
    return host, int(port) if port else link.DEFAULT_PORT


# Idle measurement


class IdleMeter:
    def __init__(self):
        self.samples: Deque[float] = collections.deque(maxlen=max(2, int(IDLE_WINDOW_SECONDS / LOAD_SECONDS)))
        self.last: Optional[Tuple[int, int, int]] = None
        self.gpuBusy = False

    @staticmethod
    def _cpuTotals() -> Tuple[int, int]:
        with open("/proc/stat", encoding="utf-8") as stat:
            values = [int(value) for value in stat.readline().split()[1:]]
        idle = values[3] + (values[4] if len(values) > 4 else 0)
        return sum(values), idle

    @staticmethod
    def _processTicks(pids: List[int]) -> int:
        total = 0
        for pid in pids:
            try:
                with open(f"/proc/{pid}/stat", encoding="utf-8") as stat:
                    fields = stat.read().rsplit(")", 1)[1].split()
                total += sum(int(value) for value in fields[11:15])
            except OSError, ValueError, IndexError:
                pass
        return total

    def sample(self, ownPids: List[int]) -> None:
        try:
            total, idle = self._cpuTotals()
        except OSError, ValueError, IndexError:
            return
        own = self._processTicks(ownPids)
        if self.last is not None:
            lastTotal, lastIdle, lastOwn = self.last
            elapsed = total - lastTotal
            if elapsed > 0:
                busy = (elapsed - (idle - lastIdle)) - max(0, own - lastOwn)
                self.samples.append(max(0.0, busy / elapsed))
        self.last = (total, idle, own)

    async def sampleGpu(self, usingGpu: bool) -> None:
        if usingGpu or not shutil.which("nvidia-smi"):
            self.gpuBusy = False
            return
        try:
            process = await asyncio.create_subprocess_exec(
                "nvidia-smi",
                "--query-gpu=utilization.gpu",
                "--format=csv,noheader,nounits",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            output, _ = await asyncio.wait_for(process.communicate(), 10)
            values = [int(line.strip()) for line in output.decode().splitlines() if line.strip().isdigit()]
            self.gpuBusy = any(value >= IDLE_GPU_PERCENT for value in values)
        except Exception:
            self.gpuBusy = False

    @property
    def idle(self) -> bool:
        return len(self.samples) >= 2 and max(self.samples) < IDLE_CPU_SHARE and not self.gpuBusy


# Jobs


def ensureToneMapTables(args: List[str]) -> List[str]:
    """
    Tone mapping tables are files the main server makes on demand. A command naming one gets
    this machine's own copy, made the same way.
    """
    result = []
    for arg in args:
        match = LUT_NAME.search(arg)
        if match:
            transfer = LUT_TRANSFERS[match.group(2)]
            local = ffmpeg_hardware.toneMapLutPath(transfer, match.group(3))
            arg = arg.replace(match.group(1), local)
        result.append(arg)
    return result


class WorkerJob:
    def __init__(self, app: "WorkerApp", message: Dict[str, Any]):
        self.app = app
        self.jobId = str(uuid.UUID(message["job"]))
        self.kind = message.get("kind")
        self.program = message.get("program")
        self.args = [str(arg) for arg in message.get("args") or []]
        self.inputs = [int(entry.get("size") or 0) for entry in message.get("inputs") or []]
        self.outputs = message.get("outputs")
        self.priority = link.PRIORITY_LIVE if message.get("live") else link.PRIORITY_BACKGROUND
        self.folder = os.path.join(STATE_DIR, JOBS_FOLDER, self.jobId)
        self.process: Optional[asyncio.subprocess.Process] = None
        self.task: Optional[asyncio.Task] = None
        self.stopped = False
        self.sent: set = set()
        self.playlistStamp: Optional[Tuple[int, int]] = None
        self.playlistSent: Optional[str] = None

    @property
    def usesGpu(self) -> bool:
        return any(arg.endswith("_nvenc") or arg.endswith("_qsv") or arg.endswith("_vaapi") for arg in self.args)

    def command(self) -> List[str]:
        port = self.app.sourcePort
        args = []
        for arg in self.args:
            match = re.fullmatch(r"\{in(\d+)\}", arg)
            if match:
                args.append(f"http://127.0.0.1:{port}/{self.jobId}/{match.group(1)}")
            else:
                args.append(arg.replace("{out}", self.folder))
        args = ensureToneMapTables(args)
        if self.program == "musicFeatures":
            return [sys.executable, MUSIC_SCRIPT, *args]
        if self.program in ("ffmpeg", "ffprobe"):
            return [shutil.which(self.program) or self.program, *args]
        raise ValueError("This worker does not run that program.")

    def start(self) -> None:
        self.task = asyncio.create_task(self.run())

    async def run(self) -> None:
        link_ = self.app.link
        code: Optional[int] = None
        try:
            os.makedirs(self.folder, exist_ok=True)
            self.process = await asyncio.create_subprocess_exec(
                *self.command(),
                cwd=self.folder,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                os.setpriority(os.PRIO_PROCESS, self.process.pid, NICENESS)
            except OSError, AttributeError:
                pass
            pumps = [
                asyncio.create_task(self._pump(self.process.stdout, link.CHANNEL_STDOUT)),
                asyncio.create_task(self._pump(self.process.stderr, link.CHANNEL_STDERR)),
            ]
            if self.outputs == "hls":
                while self.process.returncode is None:
                    await self._sendHls()
                    try:
                        await asyncio.wait_for(self.process.wait(), WATCH_SECONDS)
                    except asyncio.TimeoutError:
                        pass
            code = await self.process.wait()
            await asyncio.gather(*pumps)
            if self.stopped:
                return
            if self.outputs == "hls":
                await self._sendHls()
            else:
                await self._sendAll()
            await link_.sendJson({"t": "exit", "job": self.jobId, "code": code}, self.priority)
        except asyncio.CancelledError:
            raise
        except ConnectionError:
            pass
        except Exception as error:
            logger.exception(f"Job {self.jobId[:8]} failed")
            if not self.stopped:
                try:
                    await link_.sendJson({"t": "handBack", "job": self.jobId, "reason": str(error)}, self.priority)
                except ConnectionError:
                    pass
        finally:
            self.kill()
            self.app.jobs.pop(self.jobId, None)
            await asyncio.to_thread(shutil.rmtree, self.folder, True)

    async def _pump(self, stream: asyncio.StreamReader, channel: int) -> None:
        while True:
            data = await stream.read(64 * 1024)
            if not data:
                return
            if not self.stopped:
                try:
                    await self.app.link.sendData(self.jobId, channel, 0, data, self.priority)
                except ConnectionError:
                    return

    async def _sendFile(self, path: str, name: str) -> None:
        await self.app.link.sendJson({"t": "file", "job": self.jobId, "name": name}, self.priority)
        with open(path, "rb") as source:
            while True:
                data = await asyncio.to_thread(source.read, link.DATA_CHUNK_BYTES)
                if not data:
                    break
                await self.app.link.sendData(self.jobId, link.CHANNEL_FILE, 0, data, self.priority)
        await self.app.link.sendJson({"t": "fileEnd", "job": self.jobId, "name": name}, self.priority)

    async def _sendHls(self) -> None:
        """Send the init segment and each chunk ffmpeg listed, then the playlist naming them."""
        path = os.path.join(self.folder, HLS_PLAYLIST)
        try:
            info = os.stat(path)
        except FileNotFoundError:
            return
        stamp = (info.st_mtime_ns, info.st_size)
        if stamp == self.playlistStamp:
            return
        with open(path, encoding="utf-8") as playlist:
            text = playlist.read()
        names = [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]
        if names and HLS_INIT not in self.sent and os.path.exists(os.path.join(self.folder, HLS_INIT)):
            await self._sendFile(os.path.join(self.folder, HLS_INIT), HLS_INIT)
            self.sent.add(HLS_INIT)
        for name in names:
            if name in self.sent or "/" in name:
                continue
            chunk = os.path.join(self.folder, name)
            if not os.path.exists(chunk):
                return
            await self._sendFile(chunk, name)
            self.sent.add(name)
            try:
                os.remove(chunk)
            except OSError:
                pass
        if text != self.playlistSent:
            await self.app.link.sendJson({"t": "file", "job": self.jobId, "name": HLS_PLAYLIST}, self.priority)
            await self.app.link.sendData(self.jobId, link.CHANNEL_FILE, 0, text.encode("utf-8"), self.priority)
            await self.app.link.sendJson({"t": "fileEnd", "job": self.jobId, "name": HLS_PLAYLIST}, self.priority)
            self.playlistSent = text
        self.playlistStamp = stamp

    async def _sendAll(self) -> None:
        for root, _dirs, names in os.walk(self.folder):
            for name in sorted(names):
                path = os.path.join(root, name)
                await self._sendFile(path, os.path.relpath(path, self.folder))

    def signal(self, name: str) -> None:
        if name == "stop":
            self.stopped = True
            self.kill()
            return
        number = signal.SIGSTOP if name == "pause" else signal.SIGCONT
        if self.process is not None and self.process.returncode is None:
            try:
                self.process.send_signal(number)
            except ProcessLookupError:
                pass

    def kill(self) -> None:
        if self.process is not None and self.process.returncode is None:
            try:
                self.process.send_signal(signal.SIGCONT)
                self.process.kill()
            except ProcessLookupError:
                pass


class WorkerApp:
    def __init__(self, state: Dict[str, Any]):
        self.state = state
        self.key = workerKey(state)
        self.hardware: Optional[HardwareInfo] = None
        self.link: Optional[link.Link] = None
        self.jobs: Dict[str, WorkerJob] = {}
        self.pending: Dict[int, asyncio.Future] = {}
        self.nextRead = 1
        self.sourcePort = 0
        self.idle = IdleMeter()
        self.benchmarking = False
        self.stopping = asyncio.Event()
        self.removed = False

    # Source server for ffmpeg

    async def startSourceServer(self) -> None:
        app = web.Application()
        app.add_routes([web.get("/{jobId}/{index}", self.serveSource)])
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        self.sourcePort = site._server.sockets[0].getsockname()[1]

    async def readRange(self, job: WorkerJob, index: int, offset: int, length: int) -> bytes:
        rid = self.nextRead
        self.nextRead = (self.nextRead + 1) % (2**31)
        future = asyncio.get_running_loop().create_future()
        self.pending[rid] = future
        try:
            await self.link.sendJson(
                {"t": "read", "job": job.jobId, "rid": rid, "input": index, "offset": offset, "length": length},
                job.priority,
            )
            return await asyncio.wait_for(future, READ_TIMEOUT_SECONDS)
        finally:
            self.pending.pop(rid, None)

    async def serveSource(self, request: web.Request) -> web.StreamResponse:
        job = self.jobs.get(request.match_info["jobId"])
        try:
            index = int(request.match_info["index"])
            size = job.inputs[index]
        except AttributeError, ValueError, IndexError:
            raise web.HTTPNotFound()
        start, end = 0, size - 1
        partial = False
        match = re.fullmatch(r"bytes=(\d*)-(\d*)", request.headers.get("Range", "").strip())
        if match and (match.group(1) or match.group(2)):
            if match.group(1):
                start = int(match.group(1))
                end = min(int(match.group(2)), size - 1) if match.group(2) else size - 1
            else:
                start = max(0, size - int(match.group(2)))
            partial = True
        if start >= size or start > end:
            return web.Response(status=416, headers={"Content-Range": f"bytes */{size}"})
        headers = {"Accept-Ranges": "bytes", "Content-Type": "application/octet-stream"}
        if partial:
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        response = web.StreamResponse(status=206 if partial else 200, headers=headers)
        response.content_length = end - start + 1
        await response.prepare(request)
        window: Deque[asyncio.Task] = collections.deque()
        position = start
        try:
            while position <= end or window:
                while len(window) < READ_WINDOW and position <= end:
                    length = min(link.DATA_CHUNK_BYTES, end - position + 1)
                    window.append(asyncio.create_task(self.readRange(job, index, position, length)))
                    position += length
                data = await window.popleft()
                if not data:
                    break
                await response.write(data)
        except ConnectionError, asyncio.CancelledError:
            pass
        finally:
            for task in window:
                task.cancel()
        return response

    # Link

    def info(self) -> Dict[str, Any]:
        return {
            "hardware": self.hardware.toDict() if self.hardware else None,
            "version": VERSION,
            "idle": self.idle.idle,
            "cpuCount": os.cpu_count() or 1,
        }

    async def connect(self, pairingCode: Optional[str] = None) -> link.WorkerHandshake:
        host, port = self.state["server"], int(self.state.get("port") or link.DEFAULT_PORT)
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port, ssl=clientContext(), server_hostname=""), link.HANDSHAKE_SECONDS
        )
        try:
            result = await link.workerHandshake(
                reader,
                writer,
                self.key,
                self.state.get("serverKey"),
                pairingCode,
                self.state.get("name") or socket.gethostname(),
                self.info(),
            )
        except BaseException:
            writer.close()
            raise
        self.link = link.Link(reader, writer)
        return result

    async def runLinked(self) -> None:
        self.link.start()
        loadTask = asyncio.create_task(self._reportLoad())
        try:
            while True:
                frame = await self.link.read()
                if isinstance(frame, link.DataFrame):
                    future = self.pending.get(frame.tag) if frame.channel == link.CHANNEL_READ else None
                    if future is not None and not future.done():
                        future.set_result(frame.payload)
                    continue
                await self.handle(frame)
                if self.removed:
                    return
        finally:
            loadTask.cancel()
            for job in list(self.jobs.values()):
                job.stopped = True
                job.kill()
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(ConnectionError("the link closed"))
            await self.link.close()

    async def handle(self, message: Dict[str, Any]) -> None:
        kind = message.get("t")
        if kind == "ping":
            await self.link.sendJson({"t": "pong"})
        elif kind == "start":
            await self.startJob(message)
        elif kind == "signal":
            job = self.jobs.get(str(message.get("job")))
            if job is not None:
                job.signal(str(message.get("signal")))
        elif kind == "readError":
            future = self.pending.get(message.get("rid"))
            if future is not None and not future.done():
                future.set_exception(OSError(str(message.get("reason") or "the relay could not read the input")))
        elif kind == "benchmark":
            asyncio.create_task(self.benchmark())
        elif kind == "removed":
            logger.warning("This machine was removed from the compute pool. Pair it again to add it back.")
            for key in ("serverKey", "workerId"):
                self.state.pop(key, None)
            saveState(self.state)
            self.removed = True

    async def startJob(self, message: Dict[str, Any]) -> None:
        try:
            job = WorkerJob(self, message)
            job.command()
        except (KeyError, ValueError, TypeError) as error:
            jobId = message.get("job")
            await self.link.sendJson({"t": "handBack", "job": jobId, "reason": f"The worker refused the job. {error}"})
            return
        self.jobs[job.jobId] = job
        logger.info(f"Running {job.kind} job {job.jobId[:8]}")
        job.start()

    async def benchmark(self) -> None:
        if self.benchmarking:
            return
        self.benchmarking = True
        try:
            result = await benchmark.runBenchmark(self.hardware or ffmpeg_hardware.assumedHardware("cpu"), STATE_DIR)
            logger.info(f"Benchmark: {benchmark.summary(result) or result.get('error')}")
            await self.link.sendJson({"t": "benchmarkResult", "result": result})
        except ConnectionError:
            pass
        finally:
            self.benchmarking = False

    async def _reportLoad(self) -> None:
        while True:
            pids = [job.process.pid for job in self.jobs.values() if job.process is not None]
            self.idle.sample(pids)
            await self.idle.sampleGpu(any(job.usesGpu for job in self.jobs.values()))
            try:
                await self.link.sendJson({"t": "load", "idle": self.idle.idle, "jobs": len(self.jobs)})
            except ConnectionError:
                return
            await asyncio.sleep(LOAD_SECONDS)

    async def detect(self) -> None:
        try:
            self.hardware = await ffmpeg_hardware._probeHardware()
        except Exception as error:
            logger.warning(f"Hardware detection failed, this machine converts on the CPU. {error}")
            self.hardware = ffmpeg_hardware.assumedHardware("cpu")
        logger.info(
            f"Video hardware is {self.hardware.kind} with encoders {', '.join(sorted(self.hardware.encoders)) or 'none'}"
        )

    async def run(self) -> int:
        shutil.rmtree(os.path.join(STATE_DIR, JOBS_FOLDER), ignore_errors=True)
        await self.detect()
        await self.startSourceServer()
        delay = RECONNECT_MIN_SECONDS
        while not self.stopping.is_set():
            self.state = loadState() or self.state
            if not self.state.get("serverKey") or not self.state.get("server"):
                logger.info(
                    "This machine is not paired. Add it under Settings, Playback, Compute Pool "
                    "and run the pair command shown there."
                )
                await self._wait(UNPAIRED_POLL_SECONDS)
                continue
            self.key = workerKey(self.state)
            self.removed = False
            try:
                result = await self.connect()
                logger.info(f"Connected to the Kinora server at {self.state['server']} as worker {result.workerId}")
                delay = RECONNECT_MIN_SECONDS
                await self.runLinked()
            except (
                OSError,
                ConnectionError,
                asyncio.TimeoutError,
                asyncio.IncompleteReadError,
                link.LinkError,
            ) as error:
                logger.info(f"The link to the Kinora server is down. {error.__class__.__name__} {error}".strip())
            if self.removed:
                continue
            await self._wait(delay)
            delay = min(RECONNECT_MAX_SECONDS, delay * 2)
        return 0

    async def _wait(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self.stopping.wait(), seconds)
        except asyncio.TimeoutError:
            pass


async def pair(server: str, code: str, name: Optional[str]) -> int:
    host, port = parseServer(server)
    state = loadState()
    state.update({"server": host, "port": port, "name": (name or state.get("name") or socket.gethostname())[:64]})
    state.pop("serverKey", None)
    app = WorkerApp(state)
    await app.detect()
    try:
        result = await app.connect(code)
    except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, link.LinkError, ssl.SSLError) as error:
        print(f"Pairing failed. {error}".strip())
        print("Check the address, that port " + str(port) + " is reachable, and that the code has not expired.")
        return 1
    await app.link.close()
    state["serverKey"] = result.serverKey
    state["workerId"] = result.workerId
    saveState(state)
    print(f"Paired with the Kinora server at {host} as worker {result.workerId}.")
    print("Start the worker with: docker compose -f docker-compose.worker.yml up -d")
    return 0


async def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Kinora compute pool worker")
    commands = parser.add_subparsers(dest="command", required=True)
    pairing = commands.add_parser("pair", help="pair this machine with a Kinora server")
    pairing.add_argument("server", help="address of the Kinora server, with :port when not the default")
    pairing.add_argument("code", help="pairing code shown in Kinora")
    pairing.add_argument("--name", help="name shown in Kinora, the host name when left out")
    commands.add_parser("run", help="take jobs from the paired Kinora server")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if args.command == "pair":
        return await pair(args.server, args.code, args.name)
    app = WorkerApp(loadState())
    loop = asyncio.get_running_loop()
    for signalNumber in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(signalNumber, app.stopping.set)
        except NotImplementedError, RuntimeError:
            pass
    return await app.run()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
