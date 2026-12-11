"""The pool link, pairing codes, frames and the handshake between a worker and the relay over TLS."""

import asyncio
import shutil
import os

import pytest

from app.services.mesh.identity import tlsFiles
from app.services.mesh.protocol import serverContext
from app.services.pool import link


def test_pairing_codes_read_the_same_however_they_are_typed():
    code = link.newPairingCode()
    assert len(code) == 11 and code[5] == "-"
    assert all(character in link.CODE_ALPHABET for character in code.replace("-", ""))
    assert link.normalizeCode("abcde-fgh0o") == "ABCDEFGH00"
    assert link.normalizeCode(" il ") == "11"
    assert link.codeHash("ABCDE-FGH00") == link.codeHash("abcde fgho0")
    assert link.codeHash("ABCDE-FGH00") != link.codeHash("ABCDE-FGH01")


def test_frames_round_trip_and_arrive_in_pieces():
    jobId = "8a4a1a49-3b9f-4c38-b0d2-0b9de0a9b4f1"
    stream = link.encodeJson({"t": "hello", "n": 1}) + link.encodeData(jobId, link.CHANNEL_FILE, 7, b"payload")
    buffer = link.FrameBuffer()
    frames = []
    for index in range(0, len(stream), 3):
        frames.extend(buffer.feed(stream[index : index + 3]))
    assert frames[0] == {"t": "hello", "n": 1}
    assert frames[1] == link.DataFrame(jobId, link.CHANNEL_FILE, 7, b"payload")


def test_malformed_frames_are_refused():
    with pytest.raises(link.LinkError):
        link.decodeBody(b"\x00not json")
    with pytest.raises(link.LinkError):
        link.decodeBody(b"\x00[]")
    with pytest.raises(link.LinkError):
        link.FrameBuffer().feed(b"\xff\xff\xff\xff")
    with pytest.raises(link.LinkError):
        link.readHello({"t": "hello", "v": link.LINK_VERSION, "nonce": "zz", "key": "00" * 32})


class MiniRelay:
    """The relay side of the handshake with the paired keys and codes given, without a database."""

    def __init__(self, pairedKeys=(), codes=()):
        self.key = link.newKey()
        self.pairedKeys = set(pairedKeys)
        self.codes = [link.codeHash(code) for code in codes]
        self.accepted = []

    async def start(self):
        certPath, keyPath, self.certificateDer = tlsFiles()
        context = serverContext(certPath, keyPath)
        shutil.rmtree(os.path.dirname(certPath), ignore_errors=True)
        self.server = await asyncio.start_server(self.handle, "127.0.0.1", 0, ssl=context)
        self.port = self.server.sockets[0].getsockname()[1]

    async def handle(self, reader, writer):
        try:
            hello = link.readHello(await link.readFrame(reader))
            codeKey = link.matchingCode(hello, self.codes)
            if hello.workerKey not in self.pairedKeys and codeKey is None:
                await asyncio.sleep(0.3)
                return
            challenge, nonce, binding = link.challengeFor(hello, self.key, self.certificateDer, codeKey)
            writer.write(link.encodeJson(challenge))
            await writer.drain()
            auth = link.checkAuth(await link.readFrame(reader), hello, nonce, link.publicHex(self.key), binding)
            self.accepted.append((hello.workerKey, auth.get("name"), codeKey is not None))
            writer.write(link.encodeJson({"t": "ok", "workerId": len(self.accepted)}))
            await writer.drain()
        except link.LinkError, asyncio.IncompleteReadError:
            pass
        finally:
            writer.close()


async def connectWorker(relay, key, serverKey=None, code=None):
    from app.services.mesh.protocol import clientContext

    reader, writer = await asyncio.open_connection("127.0.0.1", relay.port, ssl=clientContext(), server_hostname="")
    try:
        return await asyncio.wait_for(
            link.workerHandshake(reader, writer, key, serverKey, code, "Test machine", {"version": "1"}), 5
        )
    finally:
        writer.close()


async def test_a_worker_pairs_with_the_code_and_learns_the_relay_key():
    relay = MiniRelay(codes=["ABCDE-FGHJK"])
    await relay.start()
    try:
        workerKey = link.newKey()
        result = await connectWorker(relay, workerKey, code="abcde fghjk")
        assert result.serverKey == link.publicHex(relay.key)
        assert relay.accepted == [(link.publicHex(workerKey), "Test machine", True)]
        relay.pairedKeys.add(link.publicHex(workerKey))
        again = await connectWorker(relay, workerKey, serverKey=result.serverKey)
        assert again.workerId == 2
    finally:
        relay.server.close()


async def test_a_wrong_code_or_an_unknown_key_hears_nothing():
    relay = MiniRelay(codes=["ABCDE-FGHJK"])
    await relay.start()
    try:
        with pytest.raises((asyncio.IncompleteReadError, link.LinkError, ConnectionError)):
            await connectWorker(relay, link.newKey(), code="ZZZZZ-ZZZZZ")
        with pytest.raises((asyncio.IncompleteReadError, link.LinkError, ConnectionError)):
            await connectWorker(relay, link.newKey(), serverKey=link.publicHex(relay.key))
        assert relay.accepted == []
    finally:
        relay.server.close()


async def test_a_worker_refuses_a_relay_with_another_key():
    workerKey = link.newKey()
    relay = MiniRelay(pairedKeys=[link.publicHex(workerKey)])
    await relay.start()
    try:
        with pytest.raises(link.LinkError):
            await connectWorker(relay, workerKey, serverKey=link.publicHex(link.newKey()))
    finally:
        relay.server.close()


def test_the_pairing_proof_binds_the_certificate():
    codeKey = link.codeHash("ABCDE-FGHJK")
    first = link.pairedProof(codeKey, "a" * 32, "b" * 32, "c" * 64, "binding-one")
    second = link.pairedProof(codeKey, "a" * 32, "b" * 32, "c" * 64, "binding-two")
    assert first != second
    assert link.macMatches(first, first) and not link.macMatches(first, second) and not link.macMatches(first, None)


class StuckWriter:
    """A writer whose network never drains, so the link's queues fill up."""

    def write(self, data):
        pass

    async def drain(self):
        await asyncio.Event().wait()

    def close(self):
        pass

    async def wait_closed(self):
        pass


async def test_a_frame_waiting_on_a_full_queue_fails_when_the_link_closes():
    channel = link.Link(asyncio.StreamReader(), StuckWriter())
    for _ in range(link.Link.QUEUE_FRAMES):
        await channel.sendJson({"t": "ping"}, link.PRIORITY_BACKGROUND)
    waiting = asyncio.create_task(channel.sendJson({"t": "ping"}, link.PRIORITY_BACKGROUND))
    await asyncio.sleep(0.05)
    assert not waiting.done()
    await channel.close()
    with pytest.raises(ConnectionError):
        await asyncio.wait_for(waiting, 2)
    with pytest.raises(ConnectionError):
        await channel.sendJson({"t": "ping"})
