"""
Partial files of releases that are still downloading, see app.services.library_tie_ins.partial.

A play session with partial in its record reads a file the download client is still writing.
Bytes the download client has not reported as downloaded may hold anything, so nothing is
sent from the file before the backend's availability record in Dragonfly covers it, see
partial_ranges. A response holds the requested range and sends it as the pieces arrive,
waiting up to WAIT_SECONDS for each missing stretch, and ends early when the wait runs out.
Its Content-Length is the whole range, so a response that ends early is cut short and the
player asks again. Reads go through app.stream.file_reads, retried after transient errors,
through a duplicate descriptor of the response's own, and the stream service sends the body
through a pipe that Granian reads only as fast as the client takes it.

Direct play reads the file at /stream/{id}/file like any session. HLS runs ffmpeg on the
file through /stream/{id}/source on this service itself, checked with the source key of the
session record in place of a stream token, so ffmpeg waits for the pieces the same way.

A text subtitle inside the file is converted from the bytes present from the start of the
file without a gap, which ffmpeg reads from a pipe and ends at. MKV interleaves subtitles with
the video, so this gives the cues up to where the download has reached. The r value of the
link caps how many bytes are read, so one link always gives the same cues and a later link
with a larger value reads further.
"""

import asyncio
import hashlib
import hmac
import os
import time
import uuid
from typing import Any, AsyncIterator, Dict, Optional, Tuple

from app.services.library_tie_ins import partial_ranges
from app.services.playback import records
from app.stream.file_reads import FileRead, readRange
from app.stream.ranges import RangeNotSatisfiable, parseRange

# A missing stretch is waited for this long before the response ends.
WAIT_SECONDS = 120.0
# How often a waiting response looks for new pieces.
POLL_SECONDS = 0.5
# An availability record read from Dragonfly answers for this long.
READ_SECONDS = 1.0
CHUNK_BYTES = 1024 * 1024
# Where ffmpeg reaches this service, the address Granian listens on inside the container.
SOURCE_BASE = os.getenv("STREAM_SOURCE_URL", "http://127.0.0.1:8000")
SOURCE_TYPE = "application/octet-stream"


def sourceUrl(record: Dict[str, Any]) -> str:
    info = record["partial"]
    return f"{SOURCE_BASE}/stream/{record['playSessionId']}/source?k={info['sourceKey']}"


class PartialFiles:
    """Serves the partial files of play sessions for one stream service."""

    def __init__(self, service):
        self.service = service
        self._read: Dict[Tuple[str, int], Tuple[float, Optional[Dict[str, Any]]]] = {}
        # Files whose download finished. The backend stops writing their availability once they
        # are complete and the record expires, but a finished file stays whole for every session
        # that holds it open.
        self._complete: Dict[Tuple[str, int], Dict[str, Any]] = {}

    async def availability(self, info: Dict[str, Any], fresh: bool = False) -> Optional[Dict[str, Any]]:
        key = (info["hash"], int(info["fileIndex"]))
        cached = self._read.get(key)
        now = time.monotonic()
        if cached is not None and not fresh and now - cached[0] < READ_SECONDS:
            return cached[1]
        if key in self._complete:
            return self._complete[key]
        client = await self.service.optionalClient()
        value = await partial_ranges.readAvailability(client, info["hash"], int(info["fileIndex"]))
        if value is not None and value.get("complete"):
            self._complete[key] = value
        self._read[key] = (now, value)
        return value

    async def chunks(self, fd: int, info: Dict[str, Any], start: int, end: int) -> AsyncIterator[bytes]:
        """The bytes start to end of the file, each sent once the download client has it."""
        offset = start
        waitedSince: Optional[float] = None
        while offset <= end:
            value = await self.availability(info, fresh=waitedSince is not None)
            upto = partial_ranges.contiguousEnd(value["ranges"], offset) if value else offset - 1
            if upto < offset:
                now = time.monotonic()
                waitedSince = waitedSince or now
                if now - waitedSince > WAIT_SECONDS:
                    return
                await asyncio.sleep(POLL_SECONDS)
                continue
            waitedSince = None
            length = min(CHUNK_BYTES, end - offset + 1, upto - offset + 1)
            chunk = await readRange(fd, offset, length)
            if not chunk:
                return
            offset += len(chunk)
            yield chunk

    def _response(self, fd: int, info: Dict[str, Any], rangeHeader: Optional[str], contentType: str):
        from app.stream.service import NO_STORE, StreamResponse

        size = int(info["size"])
        headers = [("content-type", contentType), ("accept-ranges", "bytes"), NO_STORE]
        try:
            byteRange = parseRange(rangeHeader, size)
        except RangeNotSatisfiable:
            return StreamResponse(416, headers + [("content-range", f"bytes */{size}")])
        start, end = byteRange if byteRange is not None else (0, size - 1)
        # The response owns this duplicate, which the stream service closes with the response.
        fileRead = FileRead(fd, start, end)
        chunks = self.chunks(fileRead.descriptor, info, start, end)
        if byteRange is None:
            return StreamResponse(200, headers + [("content-length", str(size))], chunks=chunks, fileRead=fileRead)
        return StreamResponse(
            206,
            headers + [("content-range", f"bytes {start}-{end}/{size}"), ("content-length", str(end - start + 1))],
            chunks=chunks,
            fileRead=fileRead,
        )

    async def serveFile(self, session, rangeHeader: Optional[str]):
        """The partial file of a direct play session."""
        from app.stream.service import CONTENT_TYPES, StreamError

        if session.record.get("streamType") != "file":
            raise StreamError(404, "This session is streamed as HLS.")
        extension = os.path.splitext(session.record["path"])[1].lstrip(".").lower()
        return self._response(
            session.openFile(),
            session.record["partial"],
            rangeHeader,
            CONTENT_TYPES.get(extension, "application/octet-stream"),
        )

    async def serveSource(self, playSessionId: str, key: Optional[str], rangeHeader: Optional[str]):
        """The partial file of an HLS session, for the session's own ffmpeg runs."""
        from app.stream.service import StreamError

        session = self.service.sessions.get(playSessionId)
        record = session.record if session is not None else None
        if record is None:
            client = await self.service.client()
            record = await records.loadRecord(client, playSessionId)
        info = (record or {}).get("partial")
        if not info or not key or not hmac.compare_digest(str(info.get("sourceKey")).encode(), key.encode()):
            raise StreamError(404, "Not found.")
        if session is None:
            raise StreamError(410, "This playback session has ended.")
        return self._response(session.openFile(), info, rangeHeader, SOURCE_TYPE)

    async def serveSubtitle(self, session, entry: Dict[str, Any], readableBytes: Optional[str]):
        """One text subtitle inside the partial file of a session, as WebVTT of the cues present so far."""
        from app.stream.service import PRIVATE_CACHE, StreamError, StreamResponse

        info = session.record["partial"]
        value = await self.availability(info, fresh=True)
        if value is None:
            raise StreamError(503, "How much of the file has arrived is not known yet.")
        size = int(info["size"])
        present = size if value.get("complete") else partial_ranges.prefixBytes(value["ranges"])
        upto = present
        if readableBytes is not None and str(readableBytes).isdigit():
            upto = min(present, int(readableBytes))
        if upto <= 0:
            raise StreamError(409, "The start of the file has not arrived yet.")
        streamIndex = entry.get("index")
        identity = f"partial|{info['hash']}|{info['fileIndex']}|{streamIndex}|{upto}"
        key = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]
        target = os.path.join(self.service.subtitlesDir, f"{key}.vtt")
        if not os.path.exists(target):
            lock = self.service._subtitleLocks.setdefault(key, asyncio.Lock())
            async with lock:
                if not os.path.exists(target):
                    await self._convertPresent(session, streamIndex, upto, target)
            self.service._subtitleLocks.pop(key, None)
        try:
            os.utime(target)
        except OSError:
            pass
        return StreamResponse(200, [("content-type", "text/vtt; charset=utf-8"), PRIVATE_CACHE], filePath=target)

    async def _convertPresent(self, session, streamIndex: Optional[int], upto: int, target: str) -> None:
        """Convert one subtitle stream to WebVTT from the first upto bytes of the file, fed to ffmpeg through a pipe."""
        from app.stream import commands
        from app.stream.service import SUBTITLE_TIMEOUT_SECONDS, StreamError

        os.makedirs(self.service.subtitlesDir, exist_ok=True)
        temporary = f"{target}.{uuid.uuid4().hex}.tmp.vtt"
        args = commands.buildSubtitleCommand("pipe:0", streamIndex, temporary, ffmpeg=self.service.ffmpeg)
        fd = session.openFile()
        process = await asyncio.create_subprocess_exec(
            *args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
        )
        errors = asyncio.ensure_future(process.stderr.read())

        async def feed() -> None:
            offset = 0
            try:
                while offset < upto:
                    chunk = await readRange(fd, offset, min(CHUNK_BYTES, upto - offset))
                    if not chunk:
                        break
                    process.stdin.write(chunk)
                    await process.stdin.drain()
                    offset += len(chunk)
            except BrokenPipeError, ConnectionResetError:
                # ffmpeg stopped reading, which it does once it has what it needs.
                pass
            finally:
                try:
                    process.stdin.close()
                except BrokenPipeError, ConnectionResetError:
                    pass

        try:
            await asyncio.wait_for(asyncio.gather(feed(), process.wait()), timeout=SUBTITLE_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            errors.cancel()
            raise StreamError(504, "The subtitle took too long to convert.")
        detail = (await errors).decode("utf-8", "replace").strip().splitlines()
        # The input ends where the download has reached, so ffmpeg may report a cut off file
        # and still write every cue before that point.
        if not os.path.exists(temporary) or os.path.getsize(temporary) == 0:
            try:
                os.remove(temporary)
            except OSError:
                pass
            raise StreamError(500, f"The subtitle could not be converted. {detail[-1] if detail else ''}".strip())
        os.replace(temporary, target)
