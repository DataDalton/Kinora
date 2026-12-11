"""
Direct play reads of library files.

The library is often a network or VM file system, such as a Docker Desktop bind mount of a
Windows drive over 9p, where a read fails with ENOMEM while the kernel is short of memory and
succeeds when tried again. Granian's own file response ends the body at the first failed read,
which cuts the connection. Here every read goes through readRange, which retries those errors,
on a bounded pool of threads so the file system sees a limited number of reads at once.

Granian's RSGI streamed response queues every chunk without a limit, so a body is not streamed
from Python. sendThroughPipe writes the chunks of a body into a named pipe that Granian sends
as a file response. Granian reads the pipe only as fast as the client takes the body, a full pipe holds
the writer back, and a closed pipe tells the writer the client went away.

Each response reads through its own duplicate of the session's descriptor, so the end of the
session closes nothing a response still reads.
"""

import asyncio
import errno
import fcntl
import logging
import os
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import AsyncIterator, Optional

logger = logging.getLogger("kinora.stream")

READ_BYTES = 128 * 1024
READ_THREADS = 16
# Errors a read is tried again for, and for how long in total before the response ends.
RETRY_ERRNOS = frozenset({errno.ENOMEM, errno.EAGAIN, errno.EINTR})
RETRY_SECONDS = 15.0
RETRY_FIRST_DELAY = 0.01
RETRY_MAX_DELAY = 0.5
# Pipe capacity asked for. The kernel caps it at /proc/sys/fs/pipe-max-size.
PIPE_BYTES = 1024 * 1024
# How long Granian gets to open a pipe before the response is given up.
PIPE_OPEN_SECONDS = 30.0
PIPE_OPEN_POLL = 0.005

_readPool: Optional[ThreadPoolExecutor] = None


def readPool() -> ThreadPoolExecutor:
    global _readPool
    if _readPool is None:
        _readPool = ThreadPoolExecutor(max_workers=READ_THREADS, thread_name_prefix="file-read")
    return _readPool


def pipeFolder() -> str:
    folder = os.path.join(tempfile.gettempdir(), "kinora-stream-pipes")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    return folder


class FileRead:
    """An inclusive byte range of a file, read through a duplicate descriptor owned by the response."""

    def __init__(self, descriptor: int, start: int, end: int):
        self.descriptor: Optional[int] = os.dup(descriptor)
        self.start = start
        self.end = end

    @property
    def length(self) -> int:
        return self.end - self.start + 1

    def close(self) -> None:
        if self.descriptor is not None:
            try:
                os.close(self.descriptor)
            except OSError:
                pass
            self.descriptor = None

    async def chunks(self) -> AsyncIterator[bytes]:
        """The range in chunks of up to READ_BYTES. The descriptor is closed when the iteration ends."""
        try:
            offset = self.start
            while offset <= self.end:
                chunk = await readRange(self.descriptor, offset, min(READ_BYTES, self.end - offset + 1))
                if not chunk:
                    logger.warning(f"A file ended at byte {offset} before the range it was asked for")
                    return
                offset += len(chunk)
                yield chunk
        finally:
            self.close()


async def readRange(descriptor: int, offset: int, length: int) -> bytes:
    """
    Up to length bytes at offset, read on the read pool. A short read is completed with
    further reads, and ENOMEM, EAGAIN and EINTR are tried again for up to RETRY_SECONDS.
    Returns fewer bytes only at the end of the file.
    """
    loop = asyncio.get_running_loop()
    parts = []
    received = 0
    deadline = None
    delay = RETRY_FIRST_DELAY
    while received < length:
        try:
            part = await loop.run_in_executor(readPool(), os.pread, descriptor, length - received, offset + received)
        except OSError as error:
            if error.errno not in RETRY_ERRNOS:
                raise
            now = time.monotonic()
            deadline = deadline or now + RETRY_SECONDS
            if now >= deadline:
                raise
            logger.debug(f"Reading at byte {offset + received} failed with {error.strerror}, trying again")
            await asyncio.sleep(delay)
            delay = min(delay * 2, RETRY_MAX_DELAY)
            continue
        if not part:
            break
        parts.append(part)
        received += len(part)
        deadline = None
        delay = RETRY_FIRST_DELAY
    return parts[0] if len(parts) == 1 else b"".join(parts)


async def _openWriter(path: str) -> Optional[int]:
    """
    The write end of the pipe once Granian has opened the read end, or None when it has not
    within PIPE_OPEN_SECONDS, which happens when the client left before its response started.
    """
    deadline = time.monotonic() + PIPE_OPEN_SECONDS
    while True:
        try:
            return os.open(path, os.O_WRONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        except OSError as error:
            if error.errno != errno.ENXIO:
                raise
        if time.monotonic() >= deadline:
            return None
        await asyncio.sleep(PIPE_OPEN_POLL)


def _releaseReader(path: str) -> None:
    """
    Let a reader that is opening the pipe right now finish its open and see an empty body. An
    open for reading and writing never waits, and once it is closed the reader reads the end.
    """
    try:
        holder = os.open(path, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return
    try:
        os.unlink(path)
    except OSError:
        pass
    os.close(holder)


async def _writeAll(descriptor: int, data: bytes) -> None:
    """Write data to a non-blocking pipe, waiting while it is full. Raises BrokenPipeError once the reader is gone."""
    loop = asyncio.get_running_loop()
    view = memoryview(data)
    while view:
        try:
            written = os.write(descriptor, view)
            view = view[written:]
            continue
        except BlockingIOError:
            pass
        ready = loop.create_future()
        loop.add_writer(descriptor, lambda: ready.done() or ready.set_result(None))
        try:
            await ready
        finally:
            loop.remove_writer(descriptor)


async def sendThroughPipe(protocol, status: int, headers, chunks: AsyncIterator[bytes]) -> None:
    """
    Send chunks as the body of a response through a named pipe that Granian serves as a file.
    The iterator is closed when the body ends, when the client leaves, or when Granian never
    opens the pipe.
    """
    path = os.path.join(pipeFolder(), uuid.uuid4().hex)
    writer: Optional[int] = None
    try:
        os.mkfifo(path, 0o600)
        protocol.response_file(status, headers, path)
        try:
            writer = await _openWriter(path)
        finally:
            if writer is None:
                _releaseReader(path)
            else:
                os.unlink(path)
        if writer is None:
            logger.debug("A file response was not opened in time, the client most likely left")
            return
        try:
            fcntl.fcntl(writer, fcntl.F_SETPIPE_SZ, PIPE_BYTES)
        except OSError:
            pass
        async for chunk in chunks:
            await _writeAll(writer, chunk)
    except BrokenPipeError:
        logger.debug("The client left during a file response")
    except OSError as error:
        logger.warning(f"A file response ended early. {error}")
    finally:
        try:
            await chunks.aclose()
        except Exception as error:
            logger.debug(f"Closing the chunks of a file response failed. {error}")
        if writer is not None:
            os.close(writer)
        if os.path.lexists(path):
            try:
                os.unlink(path)
            except OSError:
                pass
