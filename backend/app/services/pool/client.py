"""
What the stream service and the Celery workers call to hand a job to the compute pool.

The relay listens on the internal networks at RELAY_URL. Callers prove they belong to this
install with a token derived from the stream signing key, which every container that runs
jobs already holds, see localToken. Anything else on the networks gets 401.

A caller first asks choose for a worker. None means the main server keeps the job, which is
also the answer whenever the relay cannot be reached, so a stack without the pool container
works as before. With a worker, the caller builds its ffmpeg arguments for that worker's
hardware and runs them with RemoteTarget.run, or opens the frame stream itself with openRun
for live conversion. The arguments are rewritten for the worker:
- every argument that is an existing file outside the output folder is an input, sent as
  {inN}. The relay opens it, checks it still has the size and modification time the caller
  saw, and the worker reads it over the link as ffmpeg asks for it, so workers need no shared
  folders
- every argument inside the output folder points into {out}, the worker's job folder, and
  the files written there come back and are written into the output folder
- ffmpeg and ffprobe run as themselves, and the music features script as musicFeatures

A run that ends without an exit code was handed back, because the worker went offline, its
machine stopped being idle during a background job, or it refused the job. The caller then runs the job on the main server.
"""

import asyncio
import hashlib
import hmac
import json
import logging
import os
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional, Tuple

from app.services.ffmpeg_hardware import HardwareInfo
from app.services.pool import link

logger = logging.getLogger(__name__)

RELAY_URL = os.getenv("KINORA_POOL_URL", "http://pool:8791")
TOKEN_HEADER = "x-kinora-pool"
STATUS_KEY = "pool:status"
REQUESTS_KEY = "pool:requests"
# Seconds a choose call may take before the main server keeps the job.
CHOOSE_SECONDS = 2.0
CONNECT_SECONDS = 5.0
# The relay sends a keepalive frame at least this often, so a silent stream is a dead relay.
KEEPALIVE_SECONDS = 10.0
READ_SECONDS = 3 * KEEPALIVE_SECONDS
# Captured standard output and error kept per run.
MAX_CAPTURE_BYTES = 64 * 1024 * 1024
MAX_ERROR_BYTES = 4 * 1024 * 1024
PROGRAM_FFMPEG = "ffmpeg"
PROGRAM_FFPROBE = "ffprobe"
PROGRAM_MUSIC = "musicFeatures"
MUSIC_SCRIPT = "music_features_worker.py"
PROGRAMS = (PROGRAM_FFMPEG, PROGRAM_FFPROBE, PROGRAM_MUSIC)
OUTPUTS_FINAL = "final"
OUTPUTS_HLS = "hls"


def localToken() -> str:
    from app.core.stream_tokens import streamSigningKey

    return hmac.new(streamSigningKey(), b"kinora-pool-local", hashlib.sha256).hexdigest()


def tokenMatches(given: Optional[str]) -> bool:
    try:
        return isinstance(given, str) and hmac.compare_digest(localToken(), given)
    except Exception:
        return False


@dataclass
class PreparedArgs:
    program: str
    args: List[str]
    inputs: List[Dict[str, Any]]


class NotRemotable(ValueError):
    """The command cannot run on a worker."""


def programOf(args: List[str]) -> Tuple[str, List[str]]:
    """The pool program name of a command and the arguments after it."""
    if not args:
        raise NotRemotable("empty command")
    name = os.path.basename(args[0])
    if name in (PROGRAM_FFMPEG, PROGRAM_FFPROBE):
        return name, list(args[1:])
    if len(args) >= 2 and os.path.basename(args[1]) == MUSIC_SCRIPT and "python" in name:
        return PROGRAM_MUSIC, list(args[2:])
    raise NotRemotable(f"{name} does not run on workers")


def _inside(path: str, folder: Optional[str]) -> bool:
    if not folder:
        return False
    folder = os.path.abspath(folder)
    return os.path.abspath(path) == folder or os.path.abspath(path).startswith(folder + os.sep)


def prepareArgs(args: List[str], outputDir: Optional[str] = None) -> PreparedArgs:
    """The command rewritten for a worker, see the module docstring. Raises NotRemotable."""
    program, rest = programOf(args)
    outputDir = os.path.abspath(outputDir) if outputDir else None
    rewritten: List[str] = []
    inputs: List[Dict[str, Any]] = []
    for arg in rest:
        if outputDir and outputDir in arg:
            rewritten.append(arg.replace(outputDir, "{out}"))
            continue
        if os.path.isabs(arg) and not _inside(arg, outputDir) and os.path.isfile(arg):
            if arg.startswith("/proc/"):
                raise NotRemotable("a held descriptor cannot be read by the relay")
            info = os.stat(arg)
            rewritten.append(f"{{in{len(inputs)}}}")
            inputs.append({"path": arg, "size": info.st_size, "mtimeNs": info.st_mtime_ns})
            continue
        rewritten.append(arg)
    return PreparedArgs(program, rewritten, inputs)


def safeOutputName(name: Any) -> Optional[str]:
    """A file name a worker sent, as a path inside the output folder, or None when it leaves it."""
    if not isinstance(name, str) or not name or "\x00" in name:
        return None
    normalized = os.path.normpath(name)
    if os.path.isabs(normalized) or normalized.startswith("..") or normalized == ".":
        return None
    return normalized


@dataclass
class RemoteResult:
    returncode: Optional[int]
    stdout: bytes = b""
    stderr: bytes = b""
    handedBack: bool = False
    reason: Optional[str] = None
    files: List[str] = field(default_factory=list)
    workerId: Optional[int] = None

    def errorLine(self) -> str:
        lines = self.stderr.decode("utf-8", "replace").strip().splitlines()
        return lines[-1] if lines else self.reason or f"exited with code {self.returncode}"


@dataclass
class RemoteTarget:
    workerId: int
    name: str
    hardware: HardwareInfo

    async def run(
        self,
        args: List[str],
        *,
        kind: str,
        outputDir: Optional[str] = None,
        label: Optional[str] = None,
        timeout: Optional[float] = None,
        onStdout: Optional[Callable[[bytes], Awaitable[None]]] = None,
    ) -> RemoteResult:
        """
        Run one command on this worker and write the files it makes into outputDir. Returns a
        handed back result when the command cannot run there, so the caller runs it locally.
        """
        try:
            prepared = prepareArgs(args, outputDir)
        except (NotRemotable, OSError) as error:
            return RemoteResult(None, handedBack=True, reason=str(error))
        spec = {
            "jobId": str(uuid.uuid4()),
            "workerId": self.workerId,
            "kind": kind,
            "label": label,
            "program": prepared.program,
            "args": prepared.args,
            "inputs": prepared.inputs,
            "outputs": OUTPUTS_FINAL,
            "priority": "background",
        }
        try:
            return await asyncio.wait_for(_collect(spec, outputDir, onStdout), timeout)
        except asyncio.TimeoutError:
            await stopJob(spec["jobId"])
            return RemoteResult(
                None, handedBack=False, reason="The job took too long on the worker.", workerId=self.workerId
            )


async def _collect(
    spec: Dict[str, Any], outputDir: Optional[str], onStdout: Optional[Callable[[bytes], Awaitable[None]]]
) -> RemoteResult:
    result = RemoteResult(None, workerId=spec.get("workerId"))
    stdout, stderr = bytearray(), bytearray()
    openFile = None
    openName = None
    try:
        async for frame in openRun(spec):
            if isinstance(frame, link.DataFrame):
                if frame.channel == link.CHANNEL_STDOUT:
                    if len(stdout) < MAX_CAPTURE_BYTES:
                        stdout.extend(frame.payload)
                    if onStdout is not None:
                        await onStdout(frame.payload)
                elif frame.channel == link.CHANNEL_STDERR:
                    stderr.extend(frame.payload)
                    del stderr[:-MAX_ERROR_BYTES]
                elif frame.channel == link.CHANNEL_FILE and openFile is not None:
                    await asyncio.to_thread(openFile.write, frame.payload)
                continue
            kind = frame.get("t")
            if kind == "file" and outputDir:
                name = safeOutputName(frame.get("name"))
                if openFile is not None:
                    openFile.close()
                openFile, openName = None, None
                if name is not None:
                    path = os.path.join(outputDir, name)
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    openFile, openName = open(path + ".part", "wb"), path
            elif kind == "fileEnd" and openFile is not None:
                openFile.close()
                os.replace(openName + ".part", openName)
                result.files.append(openName)
                openFile, openName = None, None
            elif kind == "exit":
                result.returncode = int(frame.get("code") if frame.get("code") is not None else -1)
            elif kind == "handBack":
                result.handedBack = True
                result.reason = str(frame.get("reason") or "The worker handed the job back.")
    except (RelayUnavailable, link.LinkError, OSError, asyncio.IncompleteReadError) as error:
        result.handedBack = result.returncode is None
        result.reason = result.reason or str(error) or error.__class__.__name__
    finally:
        if openFile is not None:
            openFile.close()
            try:
                os.remove(openName + ".part")
            except OSError:
                pass
    if result.returncode is None and not result.handedBack:
        result.handedBack = True
        result.reason = result.reason or "The worker ended the job without finishing it."
    result.stdout, result.stderr = bytes(stdout), bytes(stderr)
    return result


class RelayUnavailable(ConnectionError):
    """The relay refused the job or cannot be reached."""


def _headers() -> Dict[str, str]:
    return {TOKEN_HEADER: localToken()}


async def _post(path: str, body: Dict[str, Any], timeout: float) -> Tuple[int, Any]:
    import aiohttp

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session:
        async with session.post(RELAY_URL + path, json=body, headers=_headers()) as response:
            try:
                payload = await response.json(content_type=None)
            except ValueError:
                payload = None
            return response.status, payload


async def choose(kind: str, codec: Optional[str] = None, localLoad: Optional[int] = None) -> Optional[RemoteTarget]:
    """The worker a job should go to, or None to keep it on the main server."""
    try:
        status, payload = await _post(
            "/choose", {"kind": kind, "codec": codec, "localLoad": localLoad}, timeout=CHOOSE_SECONDS
        )
    except Exception as error:
        logger.debug(f"The compute pool relay could not be asked. {error}")
        return None
    if status != 200 or not isinstance(payload, dict) or not isinstance(payload.get("worker"), dict):
        return None
    worker = payload["worker"]
    try:
        return RemoteTarget(
            int(worker["id"]), str(worker.get("name") or ""), HardwareInfo.fromDict(worker["hardware"])
        )
    except KeyError, TypeError, ValueError:
        return None


async def openRun(spec: Dict[str, Any]) -> AsyncIterator[link.Frame]:
    """
    The frames of one run on a worker as they come. Raises RelayUnavailable when the relay
    refuses the job or goes away. Leaving the iteration early stops the job.
    """
    import aiohttp

    timeout = aiohttp.ClientTimeout(total=None, connect=CONNECT_SECONDS, sock_read=READ_SECONDS)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(RELAY_URL + "/run", json=spec, headers=_headers()) as response:
                if response.status != 200:
                    text = (await response.text())[:300]
                    raise RelayUnavailable(f"The relay refused the job. {text}".strip())
                frames = link.FrameBuffer()
                async for chunk in response.content.iter_any():
                    for frame in frames.feed(chunk):
                        if isinstance(frame, dict) and frame.get("t") == "alive":
                            continue
                        yield frame
    except (aiohttp.ClientError, asyncio.TimeoutError) as error:
        raise RelayUnavailable(f"The relay stream ended. {error}".strip()) from error


async def signalJob(jobId: str, name: str) -> bool:
    """Pause, resume or stop a job on its worker."""
    try:
        status, _payload = await _post(f"/jobs/{jobId}/signal", {"signal": name}, timeout=CONNECT_SECONDS)
        return status == 200
    except Exception as error:
        logger.debug(f"Could not {name} pool job {jobId}. {error}")
        return False


async def stopJob(jobId: str) -> bool:
    return await signalJob(jobId, "stop")


# Status for the API, read from Dragonfly where the relay publishes it.


async def readStatus(client) -> Optional[Dict[str, Any]]:
    try:
        raw = await client.get(STATUS_KEY) if client is not None else None
        return json.loads(raw) if raw else None
    except Exception:
        return None


async def hasRoom(client) -> bool:
    """Whether a worker is online, switched on and free for one more live conversion."""
    status = await readStatus(client)
    return bool(status and status.get("liveRoom"))


async def request(client, message: Dict[str, Any]) -> None:
    await client.rpush(REQUESTS_KEY, json.dumps(message))
