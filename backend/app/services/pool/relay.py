"""
The compute pool relay, run by the pool container on the main server:

    python -m app.services.pool.relay

It listens for workers on LINK_PORT, the one port the pool container publishes, with the
handshake of link, and for jobs from the stream service and the Celery workers on API_PORT,
which only the internal networks reach. It is the only part of the main server that talks to
workers, so the stream service keeps its network without a route out.

API, every call with the token of client.localToken:
- POST /choose with kind, codec and the caller's own load answers with the worker a job
  should go to, or local
- POST /run with a job answers with a stream of link frames, see client.openRun. The relay
  opens each input from the library mount and checks it still has the size and modification
  time the caller saw, sends the job to its worker, serves the worker's reads from the open
  inputs and passes everything the worker sends back to the caller. When the worker goes
  offline the stream ends with handBack and the caller continues on the main server. When the
  caller goes away the job is stopped
- POST /jobs/{jobId}/signal with pause, resume or stop
- GET /health

The relay keeps the paired workers' rows from the database, takes requests from the API
through Dragonfly at client.REQUESTS_KEY (benchmarks and registry refreshes), runs the main
server's own benchmark once when it has none, and publishes what it knows at
client.STATUS_KEY for the pool page.
"""

import argparse
import asyncio
import collections
import json
import logging
import os
import shutil
import signal
import sys
import time
import uuid
from typing import Any, Dict, List, Optional

from aiohttp import web

from app.benchmarks import runner
from app.services import ffmpeg_hardware
from app.services.ffmpeg_hardware import HardwareInfo
from app.services.mesh.identity import tlsFiles
from app.services.mesh.protocol import serverContext
from app.services.pool import benchmark, client, link, scheduler, store

logger = logging.getLogger("kinora.pool")

LINK_PORT = int(os.getenv("KINORA_POOL_LINK_PORT", str(link.DEFAULT_PORT)))
API_PORT = int(os.getenv("KINORA_POOL_API_PORT", "8791"))
INPUT_ROOTS = tuple(
    os.path.realpath(root) for root in os.getenv("KINORA_POOL_INPUT_ROOTS", "/kinora").split(":") if root
)
PING_SECONDS = 5.0
# A worker that sends nothing for this long is offline.
SILENT_SECONDS = 20.0
STATUS_SECONDS = 3.0
STATUS_TTL_SECONDS = 15
REQUEST_POLL_SECONDS = 1.0
REGISTRY_SECONDS = 30.0
POOL_SIZE = 4
STATEMENT_TIMEOUT_SECONDS = 30
MAX_ARGS = 400
MAX_ARG_LENGTH = 8192
# Output bytes held for one job before the worker's link stops being read, so a slow caller slows its
# worker through TCP instead of filling the relay's memory.
JOB_QUEUE_BYTES = 8 * link.DATA_CHUNK_BYTES
# A caller that takes no output for this long is stuck. Its job is stopped and handed back so the
# other jobs on the same link keep moving. It stays under SILENT_SECONDS so the wait never reads as
# a silent worker.
JOB_STALL_SECONDS = SILENT_SECONDS / 2


class RelayJob:
    """One job on one worker and the bounded queue of frames for its caller."""

    def __init__(self, jobId: str, worker: "WorkerConn", spec: Dict[str, Any], descriptors: List[int]):
        self.jobId = jobId
        self.worker = worker
        self.kind = spec.get("kind")
        self.label = spec.get("label")
        self.priority = link.PRIORITY_LIVE if spec.get("priority") == "live" else link.PRIORITY_BACKGROUND
        self.descriptors = descriptors
        self.frames: collections.deque = collections.deque()
        self.queuedBytes = 0
        self.readable = asyncio.Event()
        self.writable = asyncio.Event()
        self.writable.set()
        self.finished = False
        self.startedAt = time.time()

    def _append(self, frame: Optional[bytes]) -> None:
        self.frames.append(frame)
        self.queuedBytes += len(frame) if frame else 0
        if self.queuedBytes >= JOB_QUEUE_BYTES:
            self.writable.clear()
        self.readable.set()

    async def forward(self, frame: bytes) -> bool:
        """Queue a frame for the caller, waiting while the queue is full.

        Answers False when the caller took nothing for JOB_STALL_SECONDS. The job is then finished
        with a hand back and the frame is dropped.
        """
        while not self.finished and self.queuedBytes >= JOB_QUEUE_BYTES:
            try:
                await asyncio.wait_for(self.writable.wait(), JOB_STALL_SECONDS)
            except asyncio.TimeoutError:
                self.finish(link.encodeJson({"t": "handBack", "reason": "The caller stopped taking output."}))
                return False
        if self.finished:
            return True
        self._append(frame)
        return True

    def finish(self, frame: Optional[bytes] = None) -> None:
        """End the queue. The closing frame goes past the byte bound because it is small and comes once."""
        if self.finished:
            return
        if frame is not None:
            self._append(frame)
        self.finished = True
        self._append(None)
        self.writable.set()

    async def next(self, timeout: float) -> Optional[bytes]:
        """The next frame for the caller, None at the end. Raises asyncio.TimeoutError after timeout."""
        while not self.frames:
            self.readable.clear()
            await asyncio.wait_for(self.readable.wait(), timeout)
        frame = self.frames.popleft()
        self.queuedBytes -= len(frame) if frame else 0
        if self.queuedBytes < JOB_QUEUE_BYTES:
            self.writable.set()
        return frame

    def close(self) -> None:
        for descriptor in self.descriptors:
            try:
                os.close(descriptor)
            except OSError:
                pass
        self.descriptors = []

    def describe(self) -> Dict[str, Any]:
        return {"jobId": self.jobId, "kind": self.kind, "label": self.label, "startedAt": self.startedAt}


class WorkerConn:
    """The link of one connected worker."""

    def __init__(self, relay: "Relay", workerId: int, channel: link.Link, info: Dict[str, Any], address: str):
        self.relay = relay
        self.workerId = workerId
        self.link = channel
        self.info = info
        self.address = address
        self.idle = bool(info.get("idle"))
        self.connectedAt = time.time()
        self.lastHeard = time.monotonic()
        self.jobs: Dict[str, RelayJob] = {}
        self.benchmarking = False
        self.closing = False

    @property
    def hardware(self) -> Optional[Dict[str, Any]]:
        hardware = self.info.get("hardware")
        return hardware if isinstance(hardware, dict) and hardware.get("kind") else None

    async def run(self) -> None:
        pinger = asyncio.create_task(self._ping())
        try:
            while True:
                frame = await self.link.read()
                self.lastHeard = time.monotonic()
                if isinstance(frame, link.DataFrame):
                    job = self.jobs.get(frame.jobId)
                    if job is not None:
                        await self.forwardTo(
                            job, link.encodeData(frame.jobId, frame.channel, frame.tag, frame.payload)
                        )
                    continue
                await self.handle(frame)
        except (asyncio.IncompleteReadError, ConnectionError, OSError, link.LinkError) as error:
            if not self.closing:
                logger.info(f"Worker {self.workerId} went offline. {error.__class__.__name__}")
        finally:
            pinger.cancel()
            await self.link.close()
            self.relay.dropped(self)

    async def forwardTo(self, job: RelayJob, frame: bytes) -> None:
        """Pass a frame to a job's caller. A full queue holds the link, which slows the worker through TCP."""
        if await job.forward(frame):
            return
        logger.warning(f"The caller of pool job {job.jobId} stopped taking output, so the job was handed back")
        try:
            await self.link.sendJson({"t": "signal", "job": job.jobId, "signal": "stop"})
        except ConnectionError:
            pass

    async def _ping(self) -> None:
        while True:
            await asyncio.sleep(PING_SECONDS)
            if time.monotonic() - self.lastHeard > SILENT_SECONDS:
                logger.warning(f"Worker {self.workerId} sent nothing for {SILENT_SECONDS:.0f} seconds")
                await self.link.close()
                return
            try:
                await self.link.sendJson({"t": "ping"})
            except ConnectionError:
                return

    async def handle(self, message: Dict[str, Any]) -> None:
        kind = message.get("t")
        jobId = message.get("job")
        job = self.jobs.get(jobId) if isinstance(jobId, str) else None
        if kind == "read" and job is not None:
            asyncio.create_task(self.serveRead(job, message))
        elif kind in ("file", "fileEnd") and job is not None:
            await self.forwardTo(job, link.encodeJson({"t": kind, "name": message.get("name")}))
        elif kind == "exit" and job is not None:
            job.finish(link.encodeJson({"t": "exit", "code": message.get("code")}))
        elif kind == "handBack" and job is not None:
            job.finish(link.encodeJson({"t": "handBack", "reason": message.get("reason")}))
        elif kind == "load":
            wasIdle, self.idle = self.idle, bool(message.get("idle"))
            if wasIdle and not self.idle:
                await self.handBackBackground("This machine is in use.")
        elif kind == "benchmarkResult":
            self.benchmarking = False
            result = message.get("result")
            if isinstance(result, dict):
                await self.relay.saveWorkerBenchmark(self.workerId, result)

    async def handBackBackground(self, reason: str) -> None:
        """Give the background jobs back to their callers, which run them on the main server."""
        for job in list(self.jobs.values()):
            if job.priority != link.PRIORITY_BACKGROUND:
                continue
            job.finish(link.encodeJson({"t": "handBack", "reason": reason}))
            try:
                await self.link.sendJson({"t": "signal", "job": job.jobId, "signal": "stop"})
            except ConnectionError:
                return

    async def serveRead(self, job: RelayJob, message: Dict[str, Any]) -> None:
        rid = message.get("rid")
        index, offset, length = message.get("input"), message.get("offset"), message.get("length")
        valid = all(isinstance(value, int) and value >= 0 for value in (rid, index, offset, length))
        try:
            if not valid or index >= len(job.descriptors) or length > link.DATA_CHUNK_BYTES:
                raise ValueError("The read is out of range.")
            data = await asyncio.to_thread(os.pread, job.descriptors[index], length, offset)
            if not job.descriptors:
                # The job ended during the read and its descriptor number may name another file by now.
                return
            await self.link.sendData(job.jobId, link.CHANNEL_READ, rid, data, job.priority)
        except (ValueError, OSError) as error:
            try:
                await self.link.sendJson(
                    {"t": "readError", "job": job.jobId, "rid": rid, "reason": str(error)}, job.priority
                )
            except ConnectionError:
                pass
        except ConnectionError:
            pass


class Relay:
    def __init__(self, linkPort: int = LINK_PORT, apiPort: int = API_PORT, detectServer: bool = True):
        self.linkPort = linkPort
        self.apiPort = apiPort
        self.detectServer = detectServer
        self.pool = None
        self.cache = None
        self.key = None
        self.certificateDer = b""
        self.registry: Dict[int, Dict[str, Any]] = {}
        self.conns: Dict[int, WorkerConn] = {}
        self.jobs: Dict[str, RelayJob] = {}
        self.serverHardware: Optional[HardwareInfo] = None
        self.serverBenchmark: Optional[Dict[str, Any]] = None
        self.serverBenchmarking = False
        self.stopping = asyncio.Event()
        self._tasks: List[asyncio.Task] = []

    # Setup

    async def start(self, pool, cache) -> None:
        self.pool = pool
        self.cache = cache
        async with pool.acquire() as conn:
            self.key = await store.relayKey(conn)
            self.serverBenchmark = await store.serverBenchmark(conn)
        await self.loadRegistry()
        certPath, keyPath, self.certificateDer = tlsFiles()
        try:
            context = serverContext(certPath, keyPath)
        finally:
            shutil.rmtree(os.path.dirname(certPath), ignore_errors=True)
        self.linkServer = await asyncio.start_server(self.acceptWorker, "0.0.0.0", self.linkPort, ssl=context)
        self.linkPort = self.linkServer.sockets[0].getsockname()[1]
        app = web.Application(client_max_size=1024 * 1024)
        app.add_routes(
            [
                web.get("/health", self.health),
                web.post("/choose", self.chooseRoute),
                web.post("/run", self.runRoute),
                web.post("/jobs/{jobId}/signal", self.signalRoute),
            ]
        )
        self.runner = web.AppRunner(app, access_log=None)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "0.0.0.0", self.apiPort)
        await site.start()
        self.apiPort = site._server.sockets[0].getsockname()[1]
        self._tasks = [
            asyncio.create_task(self._statusLoop()),
            asyncio.create_task(self._requestLoop()),
            asyncio.create_task(self._registryLoop()),
        ]
        if self.detectServer:
            self._tasks.append(asyncio.create_task(self._detectServer()))
        logger.info(f"Compute pool relay listening for workers on port {self.linkPort}")

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        for conn in list(self.conns.values()):
            conn.closing = True
            await conn.link.close()
        self.linkServer.close()
        await self.runner.cleanup()

    async def _detectServer(self) -> None:
        try:
            self.serverHardware = await ffmpeg_hardware.detectHardware()
        except Exception as error:
            logger.warning(f"Hardware detection failed, the main server counts as CPU only. {error}")
            self.serverHardware = ffmpeg_hardware.assumedHardware("cpu")
        if not self.serverBenchmark:
            await self.benchmarkServer()
        else:
            await self.nameServerGpu()

    async def nameServerGpu(self) -> None:
        """Bring the GPU name stored with the benchmark in line with the GPU it was measured on."""
        measured = self.serverBenchmark
        if measured is None or self.serverHardware is None or measured.get("hardwareKind") != self.serverHardware.kind:
            return
        name = await runner.gpuName(self.serverHardware)
        if not name or name == measured.get("gpu"):
            return
        async with self.pool.acquire() as conn:
            await store.saveServerGpuName(conn, name)
        measured["gpu"] = name

    async def benchmarkServer(self) -> None:
        if self.serverBenchmarking or self.serverHardware is None:
            return
        self.serverBenchmarking = True
        try:
            result = await benchmark.runBenchmark(self.serverHardware)
            if not result.get("error"):
                self.serverBenchmark = result
            async with self.pool.acquire() as conn:
                await store.saveServerBenchmark(conn, result)
            logger.info(f"Main server benchmark: {benchmark.summary(result) or result.get('error')}")
        finally:
            self.serverBenchmarking = False

    async def loadRegistry(self) -> None:
        async with self.pool.acquire() as conn:
            rows = await store.listWorkers(conn)
        self.registry = {row["id"]: row for row in rows}
        for workerId, conn in list(self.conns.items()):
            if workerId not in self.registry:
                logger.info(f"Worker {workerId} was removed from the pool")
                try:
                    await conn.link.sendJson({"t": "removed"})
                    await asyncio.sleep(0.2)
                except ConnectionError:
                    pass
                conn.closing = True
                await conn.link.close()

    async def saveWorkerBenchmark(self, workerId: int, result: Dict[str, Any]) -> None:
        async with self.pool.acquire() as conn:
            await store.saveWorkerBenchmark(conn, workerId, result)
        await self.loadRegistry()
        logger.info(f"Worker {workerId} benchmark: {benchmark.summary(result) or result.get('error')}")

    # Workers

    async def acceptWorker(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        started = time.monotonic()
        peer = writer.get_extra_info("peername")
        address = peer[0] if isinstance(peer, tuple) and peer else ""
        try:
            conn = await self.handshake(reader, writer, address)
        except (link.LinkError, asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError, OSError) as error:
            logger.debug(f"A worker connection from {address} was refused. {error}")
            conn = None
        if conn is None:
            # A refused connection hears nothing and closes at the handshake timeout.
            remaining = link.HANDSHAKE_SECONDS - (time.monotonic() - started)
            if remaining > 0:
                await asyncio.sleep(remaining)
            writer.close()
            return
        previous = self.conns.get(conn.workerId)
        if previous is not None:
            previous.closing = True
            await previous.link.close()
        self.conns[conn.workerId] = conn
        conn.link.start()
        logger.info(f"Worker {conn.workerId} connected from {address}")
        row = self.registry.get(conn.workerId) or {}
        if not row.get("benchmark"):
            await self.requestWorkerBenchmark(conn.workerId)
        await conn.run()

    async def handshake(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, address: str
    ) -> Optional[WorkerConn]:
        hello = link.readHello(await asyncio.wait_for(link.readFrame(reader), link.HANDSHAKE_SECONDS))
        async with self.pool.acquire() as db:
            row = await store.workerByKey(db, hello.workerKey)
            codeKey = link.matchingCode(hello, await store.activeCodeHashes(db)) if hello.pairTag else None
        if row is None and codeKey is None:
            return None
        challenge, nonce, binding = link.challengeFor(hello, self.key, self.certificateDer, codeKey)
        writer.write(link.encodeJson(challenge))
        await writer.drain()
        auth = link.checkAuth(
            await asyncio.wait_for(link.readFrame(reader), link.HANDSHAKE_SECONDS),
            hello,
            nonce,
            link.publicHex(self.key),
            binding,
        )
        info = auth.get("info") if isinstance(auth.get("info"), dict) else {}
        info = {key: info.get(key) for key in ("hardware", "version", "idle", "cpuCount")}
        info["address"] = address
        async with self.pool.acquire() as db:
            if codeKey:
                workerId = await store.pairWorker(db, codeKey, hello.workerKey, str(auth.get("name") or ""), info)
                if workerId is None:
                    writer.write(link.encodeJson({"t": "error", "reason": "The pairing code was used or expired."}))
                    await writer.drain()
                    return None
                logger.info(f"Paired worker {workerId} from {address}")
            else:
                workerId = row["id"]
                await store.markSeen(db, workerId, info)
        writer.write(link.encodeJson({"t": "ok", "workerId": workerId}))
        await writer.drain()
        await self.loadRegistry()
        return WorkerConn(self, workerId, link.Link(reader, writer), info, address)

    def dropped(self, conn: WorkerConn) -> None:
        if self.conns.get(conn.workerId) is conn:
            del self.conns[conn.workerId]
        for job in list(conn.jobs.values()):
            job.finish(link.encodeJson({"t": "handBack", "reason": "The worker went offline."}))
        conn.jobs.clear()

    def available(self, conn: Optional[WorkerConn], kind: str = scheduler.KIND_LIVE) -> bool:
        """
        Whether a worker takes a job of a kind now. Live conversions go to any worker that is on,
        background kinds only to one whose machine reported itself idle.
        """
        if conn is None or conn.closing or conn.benchmarking or conn.link.closed.is_set():
            return False
        row = self.registry.get(conn.workerId)
        if row is None or not row.get("enabled") or not conn.hardware:
            return False
        return kind == scheduler.KIND_LIVE or conn.idle

    async def requestWorkerBenchmark(self, workerId: int) -> bool:
        conn = self.conns.get(workerId)
        if conn is None or conn.benchmarking:
            return False
        conn.benchmarking = True
        try:
            await conn.link.sendJson({"t": "benchmark", "id": uuid.uuid4().hex})
            return True
        except ConnectionError:
            conn.benchmarking = False
            return False

    # Scheduling

    async def serverLoad(self, given: Any) -> int:
        if isinstance(given, int) and given >= 0:
            return given
        from app.services.playback import records

        try:
            return await records.activeConversions(self.cache)
        except Exception:
            return 0

    def machines(self, serverLoad: int, kind: str = scheduler.KIND_LIVE) -> List[scheduler.Machine]:
        listed = [scheduler.Machine(None, "Main server", self.serverBenchmark, serverLoad)]
        for workerId, row in self.registry.items():
            conn = self.conns.get(workerId)
            listed.append(
                scheduler.Machine(
                    workerId,
                    row.get("name") or "",
                    row.get("benchmark"),
                    len(conn.jobs) if conn else 0,
                    self.available(conn, kind),
                    conn.hardware if conn else None,
                )
            )
        return listed

    # API

    def _authorized(self, request: web.Request) -> bool:
        return client.tokenMatches(request.headers.get(client.TOKEN_HEADER))

    async def health(self, request: web.Request) -> web.Response:
        return web.Response(text="ok\n")

    async def chooseRoute(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        body = await request.json()
        kind = body.get("kind")
        if kind not in scheduler.KINDS:
            return web.json_response({"error": "unknown kind"}, status=400)
        codec = body.get("codec") if isinstance(body.get("codec"), str) else None
        chosen = scheduler.choose(self.machines(await self.serverLoad(body.get("localLoad")), kind), kind, codec)
        if chosen is None:
            return web.json_response({"local": True})
        return web.json_response({"worker": {"id": chosen.workerId, "name": chosen.name, "hardware": chosen.hardware}})

    def _openInputs(self, inputs: Any) -> List[int]:
        """Open each input and check it is the file the caller saw. Raises ValueError otherwise."""
        if not isinstance(inputs, list):
            raise ValueError("inputs must be a list")
        descriptors: List[int] = []
        try:
            for entry in inputs:
                path = entry.get("path") if isinstance(entry, dict) else None
                if not isinstance(path, str) or not os.path.isabs(path):
                    raise ValueError("An input is not an absolute path.")
                real = os.path.realpath(path)
                if not any(real == root or real.startswith(root + os.sep) for root in INPUT_ROOTS):
                    raise ValueError("An input is outside the library.")
                # The resolved path holds no links, so a link put in its place since is refused.
                descriptor = os.open(real, os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0))
                descriptors.append(descriptor)
                info = os.fstat(descriptor)
                if info.st_size != entry.get("size") or info.st_mtime_ns != entry.get("mtimeNs"):
                    raise ValueError("An input changed since the job was planned.")
            return descriptors
        except BaseException:
            for descriptor in descriptors:
                os.close(descriptor)
            raise

    @staticmethod
    def _validArgs(args: Any) -> bool:
        return (
            isinstance(args, list)
            and len(args) <= MAX_ARGS
            and all(isinstance(arg, str) and len(arg) <= MAX_ARG_LENGTH for arg in args)
        )

    async def runRoute(self, request: web.Request) -> web.StreamResponse:
        if not self._authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        spec = await request.json()
        kind = spec.get("kind")
        if (
            kind not in scheduler.KINDS
            or spec.get("program") not in client.PROGRAMS
            or not self._validArgs(spec.get("args"))
            or spec.get("outputs") not in (client.OUTPUTS_FINAL, client.OUTPUTS_HLS)
        ):
            return web.json_response({"error": "The job is not valid."}, status=400)
        try:
            jobId = str(uuid.UUID(str(spec.get("jobId"))))
        except ValueError:
            return web.json_response({"error": "The job id is not valid."}, status=400)
        if jobId in self.jobs:
            return web.json_response({"error": "The job already runs."}, status=409)
        workerId = spec.get("workerId")
        conn = self.conns.get(workerId) if isinstance(workerId, int) else None
        if not self.available(conn, kind):
            return web.json_response({"error": "The worker is not available.", "local": True}, status=409)
        try:
            descriptors = self._openInputs(spec.get("inputs"))
        except (ValueError, OSError) as error:
            return web.json_response({"error": str(error), "local": True}, status=409)
        job = RelayJob(jobId, conn, spec, descriptors)
        self.jobs[jobId] = job
        conn.jobs[jobId] = job
        response = web.StreamResponse(headers={"content-type": "application/octet-stream"})
        try:
            await conn.link.sendJson(
                {
                    "t": "start",
                    "job": jobId,
                    "kind": kind,
                    "program": spec["program"],
                    "args": spec["args"],
                    "inputs": [{"size": os.fstat(descriptor).st_size} for descriptor in descriptors],
                    "outputs": spec["outputs"],
                    "live": job.priority == link.PRIORITY_LIVE,
                },
                job.priority,
            )
            await response.prepare(request)
            await response.write(link.encodeJson({"t": "assigned", "workerId": conn.workerId}))
            while True:
                try:
                    frame = await job.next(client.KEEPALIVE_SECONDS)
                except asyncio.TimeoutError:
                    await response.write(link.encodeJson({"t": "alive"}))
                    continue
                if frame is None:
                    break
                await response.write(frame)
        except (ConnectionError, asyncio.CancelledError) as error:
            logger.debug(f"The caller of pool job {jobId} went away. {error.__class__.__name__}")
        finally:
            if not job.finished:
                job.finished = True
                try:
                    await conn.link.sendJson({"t": "signal", "job": jobId, "signal": "stop"})
                except ConnectionError:
                    pass
            job.close()
            self.jobs.pop(jobId, None)
            conn.jobs.pop(jobId, None)
        return response

    async def signalRoute(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        job = self.jobs.get(request.match_info["jobId"])
        body = await request.json()
        name = body.get("signal")
        if job is None or name not in ("pause", "resume", "stop"):
            return web.json_response({"error": "There is no such job."}, status=404)
        try:
            await job.worker.link.sendJson({"t": "signal", "job": job.jobId, "signal": name}, job.priority)
        except ConnectionError:
            return web.json_response({"error": "The worker went offline."}, status=409)
        if name == "stop":
            job.finish(link.encodeJson({"t": "handBack", "reason": "The job was stopped."}))
        return web.json_response({"ok": True})

    # Background

    def status(self, serverLoad: int) -> Dict[str, Any]:
        workers = {}
        for workerId, row in self.registry.items():
            conn = self.conns.get(workerId)
            workers[str(workerId)] = {
                "online": conn is not None,
                "available": self.available(conn),
                "idle": conn.idle if conn else None,
                "takesBackground": self.available(conn, scheduler.KIND_ANALYSIS) and bool(row.get("benchmark")),
                "benchmarking": conn.benchmarking if conn else False,
                "connectedAt": conn.connectedAt if conn else None,
                "address": conn.address if conn else None,
                "hardware": conn.hardware if conn else None,
                "jobs": [job.describe() for job in conn.jobs.values()] if conn else [],
            }
        machines = self.machines(serverLoad)
        return {
            "updatedAt": time.time(),
            "linkPort": self.linkPort,
            "server": {
                "load": serverLoad,
                "hardware": self.serverHardware.toDict() if self.serverHardware else None,
                "benchmarking": self.serverBenchmarking,
            },
            "workers": workers,
            "liveRoom": scheduler.hasRoom(machines),
        }

    async def _statusLoop(self) -> None:
        while True:
            try:
                load = await self.serverLoad(None)
                await self.cache.set(client.STATUS_KEY, json.dumps(self.status(load)), ex=STATUS_TTL_SECONDS)
            except Exception as error:
                logger.debug(f"Could not publish the pool status. {error}")
            await asyncio.sleep(STATUS_SECONDS)

    async def _requestLoop(self) -> None:
        while True:
            await asyncio.sleep(REQUEST_POLL_SECONDS)
            try:
                while True:
                    raw = await self.cache.lpop(client.REQUESTS_KEY)
                    if not raw:
                        break
                    await self.takeRequest(json.loads(raw))
            except Exception:
                logger.exception("Taking a pool request failed")

    async def takeRequest(self, message: Dict[str, Any]) -> None:
        kind = message.get("type")
        if kind == "refresh":
            await self.loadRegistry()
        elif kind == "benchmark" and message.get("server"):
            asyncio.create_task(self.benchmarkServer())
        elif kind == "benchmark" and isinstance(message.get("workerId"), int):
            await self.requestWorkerBenchmark(message["workerId"])

    async def _registryLoop(self) -> None:
        while True:
            await asyncio.sleep(REGISTRY_SECONDS)
            try:
                await self.loadRegistry()
            except Exception as error:
                logger.warning(f"Could not read the pool workers. {error}")


async def main() -> int:
    from app.core.cache import getCacheClient
    from app.db import close_pool
    from app.db.connection import initDirectPool

    parser = argparse.ArgumentParser(description="Kinora compute pool relay")
    parser.add_argument("--link-port", type=int, default=LINK_PORT)
    parser.add_argument("--api-port", type=int, default=API_PORT)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    relay = Relay(args.link_port, args.api_port)
    loop = asyncio.get_running_loop()
    for signalNumber in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(signalNumber, relay.stopping.set)
        except NotImplementedError, RuntimeError:
            pass
    pool = None
    while not relay.stopping.is_set():
        try:
            pool = await initDirectPool(POOL_SIZE, STATEMENT_TIMEOUT_SECONDS, "kinora-pool")
            break
        except Exception as error:
            logger.warning(f"Waiting for the database. {type(error).__name__} {error}")
            await asyncio.sleep(5)
    if pool is None:
        return 0
    cache = await getCacheClient()
    await relay.start(pool, cache)
    await relay.stopping.wait()
    await relay.stop()
    await close_pool()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
