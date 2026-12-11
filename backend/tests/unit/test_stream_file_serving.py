"""
Direct play through the RSGI entry point of the stream service, with a fake Granian protocol
that reads the named pipe of a file response on a thread as Granian does. Covers 206 with
Content-Range, 200, 416 and HEAD, sequential and concurrent ranges, reads retried after ENOMEM,
a response that keeps reading after its session ends, a client that leaves mid body or never
opens the pipe, and that a slow client holds the reads back.
"""

import asyncio
import errno
import json
import os
import shutil
import subprocess
import threading
import time
import uuid

import pytest

from app.core.stream_tokens import signStreamToken
from app.services.ffmpeg_hardware import assumedHardware
from app.stream import file_reads
from app.stream.main import RsgiApp
from app.stream.service import StreamResponse, StreamService

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")


class FakeClient:
    """The Dragonfly calls a session check makes, on a dict."""

    def __init__(self):
        self.values = {}

    async def get(self, key):
        return self.values.get(key)

    async def exists(self, key):
        return int(key in self.values)


class FakeScope:
    def __init__(self, path, query, headers, method="GET"):
        self.proto = "http"
        self.method = method
        self.path = path
        self.query_string = query
        self.headers = headers


class FakeTransport:
    def __init__(self, failAfter=None):
        self.sent = []
        self.failAfter = failAfter

    async def send_bytes(self, data):
        if self.failAfter is not None and len(self.sent) >= self.failAfter:
            raise ConnectionResetError("client went away")
        self.sent.append(bytes(data))


class FakeProtocol:
    """
    Records the response call a request makes. A file response is read on a thread like
    Granian's I/O thread does, up to readLimit bytes when the client leaves early, after
    readDelay seconds when the client is slow, or never when openPipe is False.
    """

    def __init__(self, transport=None, readLimit=None, readDelay=0.0, openPipe=True):
        self.call = None
        self.body = None
        self.transport = transport or FakeTransport()
        self.readLimit = readLimit
        self.readDelay = readDelay
        self.openPipe = openPipe
        self.reader = None

    def response_file(self, status, headers, path):
        self.call = ("file", status, dict(headers), path)
        if self.openPipe:
            self.reader = threading.Thread(target=self._read, args=(path,))
            self.reader.start()

    def _read(self, path):
        with open(path, "rb", buffering=0) as source:
            time.sleep(self.readDelay)
            body = bytearray()
            while self.readLimit is None or len(body) < self.readLimit:
                data = source.read(65536)
                if not data:
                    break
                body += data
        self.body = bytes(body)

    def response_file_range(self, status, headers, path, start, end):
        self.call = ("fileRange", status, dict(headers), path, start, end)

    def response_bytes(self, status, headers, body):
        self.call = ("bytes", status, dict(headers), body)

    def response_empty(self, status, headers):
        self.call = ("empty", status, dict(headers))

    def response_stream(self, status, headers):
        self.call = ("stream", status, dict(headers))
        return self.transport

    def finish(self):
        if self.reader is not None:
            self.reader.join(timeout=30)
        return self.body


@pytest.fixture(scope="module")
def sampleFile(tmp_path_factory):
    path = tmp_path_factory.mktemp("direct-play") / "sample.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=640x360:rate=24,noise=alls=8:allf=t",
            "-t",
            "2",
            "-c:v",
            "libx264",
            "-b:v",
            "6M",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
    )
    return str(path)


def openDescriptors():
    return set(os.listdir("/proc/self/fd"))


async def descriptorsAfterFirstRequest(app, playSessionId, token):
    """Open descriptors once the session has opened its file, which its first request does."""
    await request(app, playSessionId, token, {"range": "bytes=0-0"})
    return openDescriptors()


@pytest.fixture
def served(tmp_path, sampleFile):
    """An RSGI app around a service with one direct play session of the sample file."""
    client = FakeClient()

    async def factory():
        return client

    app = RsgiApp()
    app.service = StreamService(
        str(tmp_path / "cache"), 1024**3, clientFactory=factory, hardwareInfo=assumedHardware("cpu")
    )
    playSessionId = str(uuid.uuid4())
    client.values[f"playback:session:{playSessionId}"] = json.dumps(
        {
            "playSessionId": playSessionId,
            "userId": 7,
            "fileId": 3,
            "path": sampleFile,
            "streamType": "file",
            "segmentStarts": [0.0],
            "decision": {},
        }
    )
    token = signStreamToken({"u": 7, "s": playSessionId, "f": 3}, 60)
    with open(sampleFile, "rb") as source:
        original = source.read()
    yield app, playSessionId, token, original
    for session in list(app.service.sessions.values()):
        for descriptor in (session.fd, session.mediaFd):
            if descriptor is not None:
                os.close(descriptor)


async def request(app, playSessionId, token, headers=None, method="GET", protocol=None):
    protocol = protocol or FakeProtocol()
    scope = FakeScope(f"/stream/{playSessionId}/file", f"t={token}", headers or {}, method)
    await app.__rsgi__(scope, protocol)
    body = await asyncio.to_thread(protocol.finish)
    return protocol.call, body


def pipesLeft():
    return os.listdir(file_reads.pipeFolder())


async def test_a_range_is_206_with_content_range_and_exact_bytes(served):
    app, playSessionId, token, original = served
    (kind, status, headers, path), body = await request(app, playSessionId, token, {"range": "bytes=100-199"})
    assert (kind, status) == ("file", 206)
    assert headers["content-range"] == f"bytes 100-199/{len(original)}"
    assert headers["content-length"] == "100"
    assert headers["accept-ranges"] == "bytes"
    assert body == original[100:200]
    assert not os.path.exists(path)


async def test_open_ended_suffix_and_whole_file_requests(served):
    app, playSessionId, token, original = served
    size = len(original)
    (_, status, headers, _), body = await request(app, playSessionId, token, {"range": "bytes=1000-"})
    assert status == 206 and headers["content-range"] == f"bytes 1000-{size - 1}/{size}"
    assert body == original[1000:]
    (_, status, headers, _), body = await request(app, playSessionId, token, {"range": "bytes=-50"})
    assert status == 206 and headers["content-range"] == f"bytes {size - 50}-{size - 1}/{size}"
    assert body == original[-50:]
    (_, status, headers, _), body = await request(app, playSessionId, token)
    assert status == 200 and headers["content-length"] == str(size)
    assert body == original


async def test_a_range_past_the_end_is_416_and_head_reads_nothing(served):
    app, playSessionId, token, original = served
    (kind, status, headers, body), _ = await request(app, playSessionId, token, {"range": f"bytes={len(original)}-"})
    assert (kind, status, body) == ("bytes", 416, b"")
    assert headers["content-range"] == f"bytes */{len(original)}"
    before = await descriptorsAfterFirstRequest(app, playSessionId, token)
    (kind, status, headers), _ = await request(app, playSessionId, token, {"range": "bytes=0-9"}, method="HEAD")
    assert (kind, status) == ("empty", 206)
    assert headers["content-range"] == f"bytes 0-9/{len(original)}"
    assert openDescriptors() == before


async def test_sequential_ranges_cover_the_file_exactly(served):
    app, playSessionId, token, original = served
    size = len(original)
    piece = size // 7 + 1
    joined = bytearray()
    for offset in range(0, size, piece):
        last = min(size, offset + piece) - 1
        (_, status, headers, _), body = await request(app, playSessionId, token, {"range": f"bytes={offset}-{last}"})
        assert status == 206 and headers["content-length"] == str(last - offset + 1)
        joined += body
    assert bytes(joined) == original
    assert len(app.service.sessions) == 1
    assert pipesLeft() == []


async def test_concurrent_readers_of_one_session_each_get_their_range(served):
    app, playSessionId, token, original = served
    size = len(original)
    step = size // 40 + 1
    ranges = [(offset, min(size, offset + 3 * step) - 1) for offset in range(0, size, step)]
    before = await descriptorsAfterFirstRequest(app, playSessionId, token)
    results = await asyncio.gather(
        *(request(app, playSessionId, token, {"range": f"bytes={first}-{last}"}) for first, last in ranges)
    )
    for (first, last), (call, body) in zip(ranges, results):
        assert call[1] == 206
        assert body == original[first : last + 1]
    assert openDescriptors() == before
    assert pipesLeft() == []


async def test_reads_are_tried_again_after_enomem(served, monkeypatch):
    app, playSessionId, token, original = served
    failures = {"left": 5}
    realPread = os.pread

    def flakyPread(descriptor, length, offset):
        if failures["left"]:
            failures["left"] -= 1
            raise OSError(errno.ENOMEM, "Cannot allocate memory")
        return realPread(descriptor, length, offset)

    monkeypatch.setattr(file_reads.os, "pread", flakyPread)
    (_, status, _, _), body = await request(app, playSessionId, token, {"range": "bytes=0-"})
    assert status == 206 and body == original
    assert failures["left"] == 0


async def test_short_reads_are_completed(tmp_path):
    path = tmp_path / "data.bin"
    path.write_bytes(bytes(range(256)) * 64)
    realPread = os.pread
    descriptor = os.open(path, os.O_RDONLY)
    try:
        calls = []

        def shortPread(fd, length, offset):
            calls.append(length)
            return realPread(fd, min(length, 1000), offset)

        original = file_reads.os.pread
        file_reads.os.pread = shortPread
        try:
            data = await file_reads.readRange(descriptor, 10, 5000)
        finally:
            file_reads.os.pread = original
        assert data == path.read_bytes()[10:5010]
        assert len(calls) == 5
    finally:
        os.close(descriptor)


async def test_other_read_errors_and_lasting_enomem_end_the_read(tmp_path, monkeypatch):
    path = tmp_path / "data.bin"
    path.write_bytes(b"x" * 100)
    descriptor = os.open(path, os.O_RDONLY)
    monkeypatch.setattr(file_reads, "RETRY_SECONDS", 0.05)
    try:
        monkeypatch.setattr(file_reads.os, "pread", lambda *_: (_ for _ in ()).throw(OSError(errno.EIO, "I/O")))
        with pytest.raises(OSError) as raised:
            await file_reads.readRange(descriptor, 0, 10)
        assert raised.value.errno == errno.EIO
        monkeypatch.setattr(file_reads.os, "pread", lambda *_: (_ for _ in ()).throw(OSError(errno.ENOMEM, "mem")))
        with pytest.raises(OSError) as raised:
            await file_reads.readRange(descriptor, 0, 10)
        assert raised.value.errno == errno.ENOMEM
    finally:
        os.close(descriptor)


async def test_a_response_keeps_reading_after_its_session_ends(served):
    app, playSessionId, token, original = served
    protocol = FakeProtocol(readDelay=0.3)
    task = asyncio.create_task(request(app, playSessionId, token, {"range": "bytes=0-"}, protocol=protocol))
    while protocol.call is None:
        await asyncio.sleep(0.01)
    await app.service.endSession(playSessionId)
    # A file opened after the session closed its descriptor must not take the response's place.
    taken = os.open(os.devnull, os.O_RDONLY)
    try:
        _, body = await task
    finally:
        os.close(taken)
    assert body == original


async def test_a_client_that_leaves_mid_body_ends_the_reads(served):
    app, playSessionId, token, original = served
    before = await descriptorsAfterFirstRequest(app, playSessionId, token)
    protocol = FakeProtocol(readLimit=65536)
    (_, status, _, path), body = await request(app, playSessionId, token, {"range": "bytes=0-"}, protocol=protocol)
    assert status == 206 and body == original[: len(body)] and len(body) < len(original)
    assert openDescriptors() == before
    assert not os.path.exists(path)


async def test_a_pipe_nobody_opens_is_given_up(served, monkeypatch):
    app, playSessionId, token, _ = served
    monkeypatch.setattr(file_reads, "PIPE_OPEN_SECONDS", 0.1)
    before = await descriptorsAfterFirstRequest(app, playSessionId, token)
    protocol = FakeProtocol(openPipe=False)
    (_, status, _, path), _ = await request(app, playSessionId, token, {"range": "bytes=0-"}, protocol=protocol)
    assert status == 206
    assert not os.path.exists(path)
    assert openDescriptors() == before


async def test_a_slow_client_holds_the_reads_back(served, monkeypatch):
    app, playSessionId, token, original = served
    monkeypatch.setattr(file_reads, "READ_BYTES", 16384)
    monkeypatch.setattr(file_reads, "PIPE_BYTES", 65536)
    readBytes = {"total": 0}
    realPread = os.pread

    def countingPread(descriptor, length, offset):
        data = realPread(descriptor, length, offset)
        readBytes["total"] += len(data)
        return data

    monkeypatch.setattr(file_reads.os, "pread", countingPread)
    assert len(original) > 4 * 65536
    protocol = FakeProtocol(readDelay=1.0)
    task = asyncio.create_task(request(app, playSessionId, token, {"range": "bytes=0-"}, protocol=protocol))
    await asyncio.sleep(0.6)
    # While the client reads nothing, only what fits in the pipe and one chunk in hand is read.
    assert readBytes["total"] <= 65536 + 2 * 16384
    _, body = await task
    assert body == original


async def test_a_chunked_response_is_closed_when_the_client_goes_away(served):
    app, _, _, _ = served
    state = {"read": 0, "closed": False}

    async def chunks():
        try:
            while True:
                state["read"] += 1
                yield b"x" * 16
        finally:
            state["closed"] = True

    async def handle(method, path, query, headers):
        return StreamResponse(206, [("content-length", "4096")], chunks=chunks())

    app.service.handle = handle
    protocol = FakeProtocol(readLimit=64)
    await app.__rsgi__(FakeScope("/stream/x/file", "", {}), protocol)
    body = await asyncio.to_thread(protocol.finish)
    # A chunked body goes through the pipe like a file, never through Granian's unbounded stream.
    assert protocol.call[0] == "file"
    assert body[:64] == b"x" * 64
    assert state["closed"]
    assert pipesLeft() == []


async def test_a_head_request_closes_an_unread_chunked_response(served):
    app, _, _, _ = served
    state = {"started": False}

    async def chunks():
        state["started"] = True
        yield b"never sent"

    responseChunks = chunks()

    async def handle(method, path, query, headers):
        return StreamResponse(200, [], chunks=responseChunks, headOnly=True)

    app.service.handle = handle
    protocol = FakeProtocol()
    await app.__rsgi__(FakeScope("/stream/x/file", "", {}, "HEAD"), protocol)
    assert protocol.call[0] == "empty"
    assert not state["started"]
    with pytest.raises(StopAsyncIteration):
        await responseChunks.__anext__()
