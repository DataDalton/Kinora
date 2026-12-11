"""
Entry points of the stream service.

rsgiApp is what the stream container runs:
    granian --interface rsgi --workers 1 app.stream.main:rsgiApp
Granian sends segments and other cache files from its own I/O threads. Direct play and partial
files read the library file in Python with retries and hand Granian the bytes through a pipe,
see app.stream.file_reads. asgiApp wraps the same service for in-process tests and for servers
without RSGI.

Configuration comes from the environment:
- KINORA_SECRETS_DIR holds stream_signing_key, which must exist. The service never creates it.
- STREAM_CACHE_DIR is where segments and converted subtitles are kept.
- STREAM_CACHE_MAX_GB caps the cache, oldest files first.
- DRAGONFLY_HOST, DRAGONFLY_PORT and DRAGONFLY_URL reach Dragonfly as in the backend.
"""

import asyncio
import logging
import os
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qsl

from app.core import stream_tokens
from app.stream.file_reads import sendThroughPipe
from app.stream.service import StreamResponse, StreamService

logger = logging.getLogger("kinora.stream")

DEFAULT_CACHE_DIR = "/cache"
DEFAULT_CACHE_MAX_GB = 20.0
ASGI_CHUNK_BYTES = 1024 * 1024


class SigningKeyMissing(RuntimeError):
    """The stream signing key file is absent or unreadable."""


def loadSigningKey() -> bytes:
    """
    Read the signing key the bootstrap generated and cache it for token checks, so
    stream_tokens never reaches its create-on-first-use path in this process.
    """
    path = stream_tokens.streamKeyPath()
    try:
        with open(path, "rb") as keyFile:
            key = keyFile.read()
    except OSError as error:
        raise SigningKeyMissing(f"The stream signing key at {path} can't be read. {error}")
    if len(key) != stream_tokens.STREAM_KEY_BYTES:
        raise SigningKeyMissing(f"The stream signing key at {path} has the wrong length")
    stream_tokens._cachedKey[path] = key
    return key


def serviceFromEnvironment() -> StreamService:
    cacheDir = os.getenv("STREAM_CACHE_DIR", DEFAULT_CACHE_DIR)
    try:
        maxGigabytes = float(os.getenv("STREAM_CACHE_MAX_GB", DEFAULT_CACHE_MAX_GB))
    except ValueError:
        maxGigabytes = DEFAULT_CACHE_MAX_GB
    return StreamService(cacheDir, int(maxGigabytes * 1024**3))


def splitQuery(queryString: str) -> Dict[str, str]:
    return dict(parse_qsl(queryString or "", keep_blank_values=True))


class RsgiApp:
    """The service as an RSGI application with one service per worker process."""

    def __init__(self):
        self.service: Optional[StreamService] = None

    def __rsgi_init__(self, loop) -> None:
        logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper())
        loadSigningKey()
        self.service = serviceFromEnvironment()
        self.service.prepareCache()
        loop.call_soon(self.service.startBackground)

    def __rsgi_del__(self, loop) -> None:
        if self.service is not None:
            self.service.killAll()

    async def __rsgi__(self, scope, protocol) -> None:
        if scope.proto != "http":
            return
        headers = {key.lower(): value for key, value in scope.headers.items()}
        response = await self.service.handle(scope.method, scope.path, splitQuery(scope.query_string), headers)
        if response.headOnly:
            protocol.response_empty(response.status, response.headers)
            await closeBody(response)
        elif response.chunks is not None or response.fileRead is not None:
            # A partial file brings its own chunks, which wait for the download.
            chunks = response.chunks if response.chunks is not None else response.fileRead.chunks()
            try:
                await sendThroughPipe(protocol, response.status, response.headers, chunks)
            finally:
                await closeBody(response)
        elif response.filePath and response.fileRange:
            start, end = response.fileRange
            protocol.response_file_range(response.status, response.headers, response.filePath, start, end + 1)
        elif response.filePath:
            protocol.response_file(response.status, response.headers, response.filePath)
        else:
            protocol.response_bytes(response.status, response.headers, response.body)


rsgiApp = RsgiApp()


async def closeBody(response: StreamResponse) -> None:
    """Close what a response reads its body from at once, so its descriptor ends with the response."""
    if response.fileRead is not None:
        response.fileRead.close()
    close = getattr(response.chunks, "aclose", None)
    if close is not None:
        try:
            await close()
        except Exception as error:
            logger.debug(f"Closing a chunked response failed. {error}")


def _readRange(response: StreamResponse, offset: int, length: int) -> bytes:
    with open(response.filePath, "rb") as source:
        source.seek(offset)
        return source.read(length)


def _encodeHeaders(headers: List[Tuple[str, str]]) -> List[Tuple[bytes, bytes]]:
    return [(name.encode("latin-1"), value.encode("latin-1")) for name, value in headers]


def buildAsgiApp(service: StreamService):
    """An ASGI application around a service. Files are read in a thread and sent in chunks."""

    async def application(scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    service.prepareCache()
                    service.startBackground()
                    await send({"type": "lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    await service.shutdown()
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope["type"] != "http":
            return
        headers = {name.decode("latin-1").lower(): value.decode("latin-1") for name, value in scope["headers"]}
        response = await service.handle(
            scope["method"], scope["path"], splitQuery(scope["query_string"].decode("latin-1")), headers
        )
        responseHeaders = list(response.headers)
        if (
            response.filePath
            and not response.fileRange
            and not any(name == "content-length" for name, _ in responseHeaders)
        ):
            responseHeaders.append(("content-length", str(os.path.getsize(response.filePath))))
        await send(
            {"type": "http.response.start", "status": response.status, "headers": _encodeHeaders(responseHeaders)}
        )
        if response.headOnly:
            await closeBody(response)
            await send({"type": "http.response.body", "body": b""})
            return
        if response.chunks is None and response.fileRead is not None:
            response.chunks = response.fileRead.chunks()
        if response.chunks is not None:
            try:
                async for chunk in response.chunks:
                    await send({"type": "http.response.body", "body": chunk, "more_body": True})
            finally:
                await closeBody(response)
            await send({"type": "http.response.body", "body": b""})
            return
        if response.filePath:
            if response.fileRange:
                offset, end = response.fileRange
            else:
                offset, end = 0, os.path.getsize(response.filePath) - 1
            finished = False
            while offset <= end:
                length = min(ASGI_CHUNK_BYTES, end - offset + 1)
                chunk = await asyncio.to_thread(_readRange, response, offset, length)
                if not chunk:
                    break
                offset += len(chunk)
                finished = offset > end
                await send({"type": "http.response.body", "body": chunk, "more_body": not finished})
            if not finished:
                await send({"type": "http.response.body", "body": b""})
            return
        await send({"type": "http.response.body", "body": response.body})

    return application


def asgiApp():
    """An ASGI application configured from the environment, for servers without RSGI."""
    loadSigningKey()
    return buildAsgiApp(serviceFromEnvironment())
