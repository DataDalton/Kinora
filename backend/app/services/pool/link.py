"""
The encrypted link between the relay on the main server and a worker.

Workers dial the relay. The connection is TLS 1.3 with the self-signed certificate the mesh
uses, made fresh by mesh.identity.tlsFiles when the relay starts, and the TLS contexts of
mesh.protocol. As in the mesh, neither side trusts the certificate. Each side has an Ed25519
key and proves it by signing the handshake nonces together with the channel binding, the
SHA-256 of the relay's certificate, so a relay in the middle with its own certificate makes
both signatures fail. The relay's key is the pool key in pool_settings, made with the same
code as the mesh key and kept apart from it, so rotating or revoking the mesh key leaves the
pool paired.

Pairing. Kinora shows a short code. The worker sends a tag, an HMAC of its nonce and key
under the code's hash, and the relay answers only when the tag matches an unused code. The
relay proves the same code with a second HMAC over the binding and its key, so the worker
learns the relay's key from a relay that knew the code. After pairing each side keeps the
other's key and later connections need no code. Until a hello names a paired key or a
current code, the relay says nothing and closes at the handshake timeout.

Handshake:
- worker sends hello with the version, a nonce, its key and, when pairing, the pairing tag
- relay sends challenge with its nonce, its key, its signature over serverProof and, when
  pairing, the pairing proof
- worker checks the key, the signature and the proof, then sends auth with its signature over
  workerProof, its name and what it runs
- relay checks the signature and sends ok with the worker's id, or error and closes

Frames. A 4-byte big-endian length, then that many bytes. The first byte is the frame type.
A JSON frame holds one UTF-8 JSON object with a "t" field naming the message. A data frame
holds a 16-byte job id, a channel byte, a 4-byte tag and the payload. Frames of one job go
out in the order they were queued, and live jobs go ahead of background jobs, see Link.
"""

import asyncio
import hashlib
import hmac
import json
import secrets
import struct
import uuid
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple, Union

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.services.mesh.identity import publicKeyHex
from app.services.mesh.protocol import channelBinding, peerBinding, verifySignature

LINK_VERSION = 1
DEFAULT_PORT = 8790
MAX_FRAME_BYTES = 4 * 1024 * 1024 + 64
# Largest payload of one data frame.
DATA_CHUNK_BYTES = 1024 * 1024
HANDSHAKE_SECONDS = 15
JSON_FRAME = 0
DATA_FRAME = 1
DATA_HEADER = struct.Struct(">16sBI")

# Data channels.
CHANNEL_STDOUT = ord("o")
CHANNEL_STDERR = ord("e")
CHANNEL_FILE = ord("f")
CHANNEL_READ = ord("r")

PRIORITY_LIVE = 0
PRIORITY_BACKGROUND = 1

# Pairing codes are ten characters of Crockford's base32, shown as two groups of five.
CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
CODE_LENGTH = 10
CODE_LOOKALIKES = str.maketrans({"O": "0", "I": "1", "L": "1", "U": "V"})

SERVER_CONTEXT = "kinora-pool-server|"
WORKER_CONTEXT = "kinora-pool-worker|"
PAIR_CONTEXT = "kinora-pool-pair|"
PAIRED_CONTEXT = "kinora-pool-paired|"

_RAW = serialization.Encoding.Raw
_RAW_PRIVATE = serialization.PrivateFormat.Raw


class LinkError(Exception):
    """The other side broke the protocol or failed a check."""


# Keys


def newKey() -> Ed25519PrivateKey:
    return Ed25519PrivateKey.generate()


def keyToHex(key: Ed25519PrivateKey) -> str:
    return key.private_bytes(_RAW, _RAW_PRIVATE, serialization.NoEncryption()).hex()


def keyFromHex(text: str) -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(text))


def publicHex(key: Ed25519PrivateKey) -> str:
    return publicKeyHex(key.public_key())


def sign(key: Ed25519PrivateKey, message: str) -> str:
    return key.sign(message.encode("utf-8")).hex()


def verify(publicKey: str, signature: Any, message: str) -> bool:
    if not isinstance(signature, str) or not isinstance(publicKey, str):
        return False
    return verifySignature(publicKey, signature, message.encode("utf-8"))


# Pairing codes


def newPairingCode() -> str:
    raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
    return f"{raw[:5]}-{raw[5:]}"


def normalizeCode(code: str) -> str:
    """The code without separators, upper case, with look-alike letters read as Crockford does."""
    cleaned = "".join(character for character in (code or "").upper() if character.isalnum())
    return cleaned.translate(CODE_LOOKALIKES)


def codeHash(code: str) -> str:
    """The stored form of a code, also the HMAC key both sides derive from it."""
    return hashlib.sha256(("kinora-pool-code|" + normalizeCode(code)).encode("utf-8")).hexdigest()


def _mac(keyHex: str, message: str) -> str:
    return hmac.new(bytes.fromhex(keyHex), message.encode("utf-8"), hashlib.sha256).hexdigest()


def pairTag(codeKey: str, helloNonce: str, workerKey: str) -> str:
    return _mac(codeKey, f"{PAIR_CONTEXT}{helloNonce}|{workerKey}")


def pairedProof(codeKey: str, helloNonce: str, nonce: str, serverKey: str, binding: str) -> str:
    return _mac(codeKey, f"{PAIRED_CONTEXT}{helloNonce}|{nonce}|{serverKey}|{binding}")


def macMatches(expected: str, given: Any) -> bool:
    return isinstance(given, str) and hmac.compare_digest(expected, given)


def serverProof(helloNonce: str, nonce: str, workerKey: str, binding: str) -> str:
    return f"{SERVER_CONTEXT}{helloNonce}|{nonce}|{workerKey}|{binding}"


def workerProof(helloNonce: str, nonce: str, serverKey: str, binding: str) -> str:
    return f"{WORKER_CONTEXT}{helloNonce}|{nonce}|{serverKey}|{binding}"


def newNonce() -> str:
    return secrets.token_hex(16)


# Frames


def encodeJson(message: Dict[str, Any]) -> bytes:
    body = bytes([JSON_FRAME]) + json.dumps(message, separators=(",", ":")).encode("utf-8")
    if len(body) > MAX_FRAME_BYTES:
        raise LinkError("outgoing frame is too large")
    return struct.pack(">I", len(body)) + body


def encodeData(jobId: str, channel: int, tag: int, payload: bytes) -> bytes:
    body = bytes([DATA_FRAME]) + DATA_HEADER.pack(uuid.UUID(jobId).bytes, channel, tag) + payload
    if len(body) > MAX_FRAME_BYTES:
        raise LinkError("outgoing frame is too large")
    return struct.pack(">I", len(body)) + body


@dataclass
class DataFrame:
    jobId: str
    channel: int
    tag: int
    payload: bytes


Frame = Union[Dict[str, Any], DataFrame]


def decodeBody(body: bytes) -> Frame:
    if not body:
        raise LinkError("empty frame")
    if body[0] == JSON_FRAME:
        try:
            message = json.loads(body[1:].decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError) as error:
            raise LinkError("frame is not UTF-8 JSON") from error
        if not isinstance(message, dict) or not isinstance(message.get("t"), str):
            raise LinkError("frame has no message type")
        return message
    if body[0] == DATA_FRAME and len(body) >= 1 + DATA_HEADER.size:
        jobBytes, channel, tag = DATA_HEADER.unpack_from(body, 1)
        return DataFrame(str(uuid.UUID(bytes=jobBytes)), channel, tag, body[1 + DATA_HEADER.size :])
    raise LinkError("unknown frame type")


async def readFrame(reader: asyncio.StreamReader) -> Frame:
    """One frame. Raises LinkError, or IncompleteReadError at the end of the stream."""
    (length,) = struct.unpack(">I", await reader.readexactly(4))
    if length == 0 or length > MAX_FRAME_BYTES:
        raise LinkError("frame size is out of range")
    return decodeBody(await reader.readexactly(length))


class FrameBuffer:
    """Frames from a byte stream that arrives in pieces, for HTTP bodies read chunk by chunk."""

    def __init__(self):
        self.buffer = bytearray()

    def feed(self, data: bytes) -> list:
        self.buffer.extend(data)
        frames = []
        while len(self.buffer) >= 4:
            (length,) = struct.unpack_from(">I", self.buffer)
            if length == 0 or length > MAX_FRAME_BYTES:
                raise LinkError("frame size is out of range")
            if len(self.buffer) < 4 + length:
                break
            frames.append(decodeBody(bytes(self.buffer[4 : 4 + length])))
            del self.buffer[: 4 + length]
        return frames


class Link:
    """
    One connection with a sender task. Frames queued with PRIORITY_LIVE go out before frames
    of PRIORITY_BACKGROUND, so a night prep transfer never holds up a live stream. Each queue
    is bounded, so a fast producer waits for the network.
    """

    QUEUE_FRAMES = 32

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader = reader
        self.writer = writer
        self.queues = (asyncio.Queue(self.QUEUE_FRAMES), asyncio.Queue(self.QUEUE_FRAMES))
        self.ready = asyncio.Event()
        self.closed = asyncio.Event()
        self.sender: Optional[asyncio.Task] = None

    def start(self) -> None:
        self.sender = asyncio.create_task(self._send())

    async def _send(self) -> None:
        try:
            while True:
                frame = None
                for queue in self.queues:
                    if not queue.empty():
                        frame = queue.get_nowait()
                        break
                if frame is None:
                    self.ready.clear()
                    if all(queue.empty() for queue in self.queues):
                        await self.ready.wait()
                    continue
                self.writer.write(frame)
                await self.writer.drain()
        except ConnectionError, OSError:
            pass
        finally:
            self.closed.set()

    async def _put(self, frame: bytes, priority: int) -> None:
        """
        Queue a frame, waiting while its queue is full. Raises ConnectionError when the link is
        closed, also when it closes during the wait, since nothing drains the queue after that.
        """
        if self.closed.is_set():
            raise ConnectionError("the link is closed")
        queue = self.queues[priority]
        if queue.full():
            putter = asyncio.ensure_future(queue.put(frame))
            closer = asyncio.ensure_future(self.closed.wait())
            try:
                await asyncio.wait((putter, closer), return_when=asyncio.FIRST_COMPLETED)
            finally:
                closer.cancel()
                if not putter.done():
                    putter.cancel()
            if putter.cancelled() or not putter.done():
                raise ConnectionError("the link closed while a frame waited")
        else:
            queue.put_nowait(frame)
        self.ready.set()

    async def sendJson(self, message: Dict[str, Any], priority: int = PRIORITY_LIVE) -> None:
        await self._put(encodeJson(message), priority)

    async def sendData(self, jobId: str, channel: int, tag: int, payload: bytes, priority: int) -> None:
        await self._put(encodeData(jobId, channel, tag, payload), priority)

    async def read(self) -> Frame:
        return await readFrame(self.reader)

    async def close(self) -> None:
        if self.sender is not None:
            self.sender.cancel()
        self.closed.set()
        try:
            self.writer.close()
            await asyncio.wait_for(self.writer.wait_closed(), 5)
        except Exception:
            pass


# Handshake, worker side


@dataclass
class WorkerHandshake:
    serverKey: str
    workerId: int


async def workerHandshake(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    key: Ed25519PrivateKey,
    serverKey: Optional[str],
    pairingCode: Optional[str],
    name: str,
    info: Dict[str, Any],
) -> WorkerHandshake:
    """
    Prove this worker's key to the relay. With pairingCode the relay's key is learned from a
    relay that proves the code, otherwise it must be serverKey.
    """
    helloNonce = newNonce()
    workerKey = publicHex(key)
    codeKey = codeHash(pairingCode) if pairingCode else None
    hello = {"t": "hello", "v": LINK_VERSION, "nonce": helloNonce, "key": workerKey}
    if codeKey:
        hello["pair"] = pairTag(codeKey, helloNonce, workerKey)
    writer.write(encodeJson(hello))
    await writer.drain()
    challenge = await asyncio.wait_for(readFrame(reader), HANDSHAKE_SECONDS)
    if not isinstance(challenge, dict):
        raise LinkError("the relay sent no challenge")
    if challenge.get("t") == "error":
        raise LinkError(str(challenge.get("reason") or "the relay refused the connection"))
    if challenge.get("t") != "challenge":
        raise LinkError("the relay sent no challenge")
    nonce, relayKey = challenge.get("nonce"), challenge.get("key")
    if not isinstance(nonce, str) or not isinstance(relayKey, str):
        raise LinkError("the challenge is incomplete")
    binding = peerBinding(writer)
    if codeKey:
        if not macMatches(pairedProof(codeKey, helloNonce, nonce, relayKey, binding), challenge.get("proof")):
            raise LinkError("the relay does not know this pairing code")
    elif relayKey != serverKey:
        raise LinkError("the relay answered with another key than the one this worker paired with")
    if not verify(relayKey, challenge.get("sig"), serverProof(helloNonce, nonce, workerKey, binding)):
        raise LinkError("the relay's signature does not verify")
    auth = {"t": "auth", "sig": sign(key, workerProof(helloNonce, nonce, relayKey, binding)), "name": name}
    auth["info"] = info
    writer.write(encodeJson(auth))
    await writer.drain()
    answer = await asyncio.wait_for(readFrame(reader), HANDSHAKE_SECONDS)
    if not isinstance(answer, dict) or answer.get("t") != "ok" or not isinstance(answer.get("workerId"), int):
        reason = answer.get("reason") if isinstance(answer, dict) else None
        raise LinkError(str(reason or "the relay refused this worker"))
    return WorkerHandshake(relayKey, answer["workerId"])


# Handshake, relay side


@dataclass
class Hello:
    nonce: str
    workerKey: str
    pairTag: Optional[str]


def readHello(message: Any) -> Hello:
    if not isinstance(message, dict) or message.get("t") != "hello" or message.get("v") != LINK_VERSION:
        raise LinkError("not a hello of this version")
    nonce, key, tag = message.get("nonce"), message.get("key"), message.get("pair")
    if not isinstance(nonce, str) or len(nonce) != 32 or not isinstance(key, str) or len(key) != 64:
        raise LinkError("the hello is malformed")
    try:
        bytes.fromhex(nonce), bytes.fromhex(key)
    except ValueError as error:
        raise LinkError("the hello is malformed") from error
    return Hello(nonce, key, tag if isinstance(tag, str) else None)


def matchingCode(hello: Hello, codeKeys) -> Optional[str]:
    """The stored code hash whose pairing tag the hello carries, or None."""
    if not hello.pairTag:
        return None
    for codeKey in codeKeys:
        if macMatches(pairTag(codeKey, hello.nonce, hello.workerKey), hello.pairTag):
            return codeKey
    return None


def challengeFor(
    hello: Hello, relayKey: Ed25519PrivateKey, certificateDer: bytes, codeKey: Optional[str]
) -> Tuple[Dict[str, Any], str, str]:
    """The challenge message, the relay's nonce and the binding the worker's auth must sign."""
    nonce = newNonce()
    binding = channelBinding(certificateDer)
    serverKey = publicHex(relayKey)
    message = {
        "t": "challenge",
        "nonce": nonce,
        "key": serverKey,
        "sig": sign(relayKey, serverProof(hello.nonce, nonce, hello.workerKey, binding)),
    }
    if codeKey:
        message["proof"] = pairedProof(codeKey, hello.nonce, nonce, serverKey, binding)
    return message, nonce, binding


def checkAuth(message: Any, hello: Hello, nonce: str, serverKey: str, binding: str) -> Dict[str, Any]:
    if not isinstance(message, dict) or message.get("t") != "auth":
        raise LinkError("the worker sent no auth")
    if not verify(hello.workerKey, message.get("sig"), workerProof(hello.nonce, nonce, serverKey, binding)):
        raise LinkError("the worker's signature does not verify")
    return message
