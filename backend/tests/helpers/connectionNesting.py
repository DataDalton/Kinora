"""
Records code that holds a pool connection while it waits for something else. A task that takes a
second connection while it, or the task that started it, still holds one is recorded. So is an
outside HTTP call or subprocess started while a connection is held. Sibling tasks do not see each
other's connections, so concurrent work that each holds one connection is not recorded.
"""

import asyncio
import traceback
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Dict, Iterator, List

import asyncpg

_held: ContextVar[tuple] = ContextVar("heldPoolConnections", default=())


def _appFrames() -> List[str]:
    frames = []
    for frame in traceback.extract_stack()[:-2]:
        path = frame.filename.replace("\\", "/")
        if (
            "/app/" in path
            and "/tests/" not in path
            and "/db/connection.py" not in path
            and "site-packages" not in path
        ):
            frames.append(f"{path.rsplit('/app/', 1)[1]}:{frame.lineno} {frame.name}")
    return frames


class NestingRecorder:
    """Findings gathered while installed. Each finding names its kind and the app frames that led to it."""

    def __init__(self):
        self.out: Dict[int, object] = {}
        self.findings: List[dict] = []

    def heldNow(self) -> bool:
        return any(id(conn) in self.out for conn in _held.get())

    def note(self, kind: str, detail: str = "") -> None:
        if self.heldNow():
            self.findings.append({"kind": kind, "detail": detail, "at": _appFrames()})

    def describe(self) -> str:
        return "\n".join(f"{f['kind']} {f['detail']} at {' > '.join(f['at'][-6:])}" for f in self.findings)


@contextmanager
def recordConnectionNesting() -> Iterator[NestingRecorder]:
    """Patch the pool, httpx, aiohttp and subprocess creation for the duration of the block."""
    import httpx

    from app.db.connection import BoundedPool

    recorder = NestingRecorder()
    originalAcquire = BoundedPool._acquire
    originalRelease = asyncpg.Pool.release
    originalSend = httpx.AsyncClient.send
    originalExec = asyncio.create_subprocess_exec
    originalShell = asyncio.create_subprocess_shell

    async def acquire(self, timeout):
        recorder.note("nestedAcquire")
        conn = await originalAcquire(self, timeout)
        recorder.out[id(conn)] = conn
        _held.set(_held.get() + (conn,))
        return conn

    async def release(self, connection, *, timeout=None):
        recorder.out.pop(id(connection), None)
        return await originalRelease(self, connection, timeout=timeout)

    async def send(self, request, *args, **kwargs):
        recorder.note("httpWhileHeld", str(request.url.host))
        return await originalSend(self, request, *args, **kwargs)

    async def createExec(program, *args, **kwargs):
        recorder.note("subprocessWhileHeld", str(program))
        return await originalExec(program, *args, **kwargs)

    async def createShell(command, *args, **kwargs):
        recorder.note("subprocessWhileHeld", str(command).split(" ", 1)[0])
        return await originalShell(command, *args, **kwargs)

    BoundedPool._acquire = acquire
    asyncpg.Pool.release = release
    httpx.AsyncClient.send = send
    asyncio.create_subprocess_exec = createExec
    asyncio.create_subprocess_shell = createShell
    aiohttpPatched = None
    try:
        import aiohttp

        originalRequest = aiohttp.ClientSession._request

        async def request(self, method, url, *args, **kwargs):
            recorder.note("httpWhileHeld", str(url))
            return await originalRequest(self, method, url, *args, **kwargs)

        aiohttp.ClientSession._request = request
        aiohttpPatched = (aiohttp.ClientSession, originalRequest)
    except ImportError:
        pass
    try:
        yield recorder
    finally:
        BoundedPool._acquire = originalAcquire
        asyncpg.Pool.release = originalRelease
        httpx.AsyncClient.send = originalSend
        asyncio.create_subprocess_exec = originalExec
        asyncio.create_subprocess_shell = originalShell
        if aiohttpPatched:
            aiohttpPatched[0]._request = aiohttpPatched[1]
