"""Library tie-ins without a database: byte ranges of partial files, the file a download plays from, file health
counting, the agreement of members' markers and subtitle delays, the record checks of both mesh kinds, the ready to
play text, the time left of a download, and the stream service's waiting reads of a partial file, sent through a
pipe with the full Content-Length, read again after ENOMEM, held back by a slow client and closed with the response."""

import asyncio
import os
from types import SimpleNamespace

import pytest

from app.services.library_tie_ins import arriving, file_health, imports, partial, partial_ranges
from app.services.mesh import markers, offsets, records
from app.stream import file_reads
from app.stream import partial as streamPartial
from app.stream.main import RsgiApp
from tests.helpers.mesh import makeIdentity

HASH = "ab" * 20


# Byte ranges


def test_file_offset_follows_earlier_files_and_pad_alignment():
    files = [
        {"index": 0, "size": 100, "piece_range": [0, 6]},
        {"index": 1, "size": 50, "piece_range": [6, 9]},
    ]
    assert partial_ranges.fileOffset(files, 1, 16) == 100
    padded = [
        {"index": 0, "size": 100, "piece_range": [0, 6]},
        {"index": 1, "size": 50, "piece_range": [7, 10]},
    ]
    assert partial_ranges.fileOffset(padded, 1, 16) == 112, "a pad file starts the next file on a piece"
    with pytest.raises(ValueError):
        partial_ranges.fileOffset(files, 5, 16)


def test_file_ranges_from_piece_states():
    # A file of 40 bytes starting 10 bytes into the torrent spans the 16 byte pieces 0 to 3.
    assert partial_ranges.fileRanges([2, 0, 2, 2], 16, 10, 40) == [(0, 5), (22, 39)]
    assert partial_ranges.fileRanges([2, 2, 2, 2], 16, 10, 40) == [(0, 39)]
    assert partial_ranges.fileRanges([2, 2, 2, 0], 16, 10, 40) == [(0, 37)]
    assert partial_ranges.fileRanges([0, 1, 0, 0], 16, 10, 40) == []
    assert partial_ranges.fileRanges([2], 16, 10, 40) == [(0, 5)], "piece states shorter than the file"
    assert partial_ranges.mergeRanges([(5, 9), (0, 4), (20, 30), (25, 26)]) == [(0, 9), (20, 30)]


def test_contiguous_prefix_and_tail():
    ranges = [(0, 99), (150, 199)]
    assert partial_ranges.contiguousEnd(ranges, 10) == 99
    assert partial_ranges.contiguousEnd(ranges, 120) == 119, "a missing byte ends before itself"
    assert partial_ranges.prefixBytes(ranges) == 100
    assert partial_ranges.prefixBytes([(5, 9)]) == 0
    assert partial_ranges.hasTail(ranges, 200, 50) is True
    assert partial_ranges.hasTail(ranges, 200, 60) is False
    value = partial_ranges.decode(partial_ranges.encode(200, ranges, False))
    assert value == {"size": 200, "ranges": [[0, 99], [150, 199]], "complete": False}
    assert partial_ranges.decode("not json") is None and partial_ranges.decode(None) is None


# The file a download plays from


FILES = [
    {"index": 0, "name": "Show.S01/Show.S01E01.1080p.mkv", "size": 900},
    {"index": 1, "name": "Show.S01/Show.S01E02.1080p.mkv", "size": 950},
    {"index": 2, "name": "Show.S01/Sample/Show.S01E02.sample.mkv", "size": 10},
    {"index": 3, "name": "Show.S01/Show.S01E03.1080p.mkv", "size": 990, "priority": 0},
    {"index": 4, "name": "Show.S01/info.nfo", "size": 1},
]


def test_choose_file_by_episode_and_size():
    assert partial.chooseFile(FILES, None)["index"] == 1, "a movie plays its largest video"
    assert partial.chooseFile(FILES, {"season": 1, "episode": 1, "absolute": None})["index"] == 0
    assert partial.chooseFile(FILES, {"season": 1, "episode": 3, "absolute": None}) is None, "a skipped file"
    anime = [
        {"index": 0, "name": "[Group] Title - 05 [1080p].mkv", "size": 5},
        {"index": 1, "name": "[Group] Title - 06 [1080p].mkv", "size": 5},
    ]
    assert partial.chooseFile(anime, {"season": 1, "episode": 6, "absolute": 6})["index"] == 1
    single = [{"index": 0, "name": "Movie.2020.mkv", "size": 5}]
    assert partial.chooseFile(single, {"season": 2, "episode": 9, "absolute": None})["index"] == 0


def test_start_bytes_and_paths(tmp_path, monkeypatch):
    assert partial.startBytes(10 * 1024**3) == int(10 * 1024**3 * partial.START_SHARE)
    assert partial.startBytes(partial.START_BYTES * 2) == partial.START_BYTES
    assert partial.startBytes(1000) == 1000, "a small file plays once complete"
    (tmp_path / "save").mkdir()
    (tmp_path / "save" / "a.mkv.!qB").write_bytes(b"x")
    raw = {"save_path": str(tmp_path / "save"), "download_path": ""}
    assert partial.resolvePath(raw, "a.mkv") == str(tmp_path / "save" / "a.mkv.!qB")
    assert partial.resolvePath(raw, "../escape.mkv") is None
    monkeypatch.setattr(partial, "DATA_ROOT", str(tmp_path))
    assert partial.insideDataRoot(str(tmp_path / "save" / "a.mkv"))
    assert not partial.insideDataRoot("/etc/passwd")


# File health


def report(session, kind, position=None):
    return {"play_session_id": session, "kind": kind, "position_seconds": position}


def test_counted_sessions():
    assert file_health.countedSessions([report("a", "decode"), report("b", "segment")]) == ["a", "b"]
    assert file_health.countedSessions([report("a", "stall", 100)]) == [], "a lone stall is the network"
    near = [report("a", "stall", 100), report("b", "stall", 120), report("c", "stall", 900)]
    assert file_health.countedSessions(near) == ["a", "b"], "stalls at the same place count"
    assert file_health.countedSessions([report("a", "stall", 100), report("a", "stall", 105)]) == []


# Markers and subtitle delays


def test_marker_agreement():
    entries = [
        {"author": "a", "kind": "intro", "start": 60_000, "end": 150_000},
        {"author": "b", "kind": "intro", "start": 61_000, "end": 151_000},
        {"author": "c", "kind": "intro", "start": 300_000, "end": 390_000},
        {"author": "a", "kind": "credits", "start": 1_000_000, "end": 1_100_000},
        {"author": "b", "kind": "recap", "start": 0, "end": 30_000},
        {"author": "c", "kind": "recap", "start": 40_000, "end": 80_000},
    ]
    agreed = {m["kind"]: m for m in markers.agree(entries)}
    assert agreed["intro"]["members"] == 2 and agreed["intro"]["confidence"] == markers.AGREED_CONFIDENCE
    assert agreed["intro"]["start"] == 60.5 and agreed["intro"]["end"] == 150.5
    assert agreed["credits"]["confidence"] == markers.MEMBER_CONFIDENCE, "one member gives the lower confidence"
    assert "recap" not in agreed, "two members that disagree leave the kind out"
    assert markers.MEMBER_CONFIDENCE < 0.95, "below what chapters and local analysis give"


def test_markers_body_shares_confident_local_markers_only():
    stored = [
        {"kind": "intro", "start": 60.0, "end": 150.25, "confidence": 0.8, "source": "fingerprint"},
        {"kind": "intro", "start": 61.0, "end": 149.0, "confidence": 0.95, "source": "manual"},
        {"kind": "credits", "start": 1300.0, "end": 1400.0, "confidence": 0.5, "source": "blackframes"},
        {"kind": "recap", "start": 0.0, "end": 30.0, "confidence": 0.7, "source": "mesh"},
    ]
    body = markers.markersBody(HASH.upper(), 1234, stored)
    assert body == {"info_hash": HASH, "size": 1234, "markers": [{"kind": "intro", "start": 61000, "end": 149000}]}
    signer = makeIdentity("x")
    records.build("c" * 32, "media.markers", signer.publicKey, body, signer.sign)
    assert markers.markersBody(HASH, 1234, stored[2:]) is None
    assert markers.markersBody("nothash", 1234, stored) is None


@pytest.mark.parametrize(
    "label, change",
    [
        ("no markers", {"markers": []}),
        ("an unknown kind", {"markers": [{"kind": "opening", "start": 0, "end": 5}]}),
        ("an end before its start", {"markers": [{"kind": "intro", "start": 50, "end": 5}]}),
        ("seconds as a float", {"markers": [{"kind": "intro", "start": 0.5, "end": 5}]}),
        ("a kind twice", {"markers": [{"kind": "intro", "start": 0, "end": 5}] * 2}),
        ("an extra field", {"markers": [{"kind": "intro", "start": 0, "end": 5, "title": "x"}]}),
        ("a size of zero", {"size": 0}),
    ],
)
def test_markers_record_refuses(label, change):
    signer = makeIdentity("x")
    body = {"info_hash": HASH, "size": 10, "markers": [{"kind": "intro", "start": 0, "end": 5}], **change}
    with pytest.raises(records.RecordError):
        records.build("c" * 32, "media.markers", signer.publicKey, body, signer.sign)
    assert label


def test_offset_agreement_and_body():
    assert offsets.agree([1000, 1100, 1200, -500]) == {"offsetMs": 1100, "members": 3}
    assert offsets.agree([1000, 5000]) is None, "two members that disagree suggest nothing"
    assert offsets.agree([]) is None
    body = offsets.offsetBody(HASH, 77, "s:3", "eng", -1500)
    assert body == {"info_hash": HASH, "size": 77, "track": "s:3", "lang": "en", "offset": -1500}
    signer = makeIdentity("x")
    records.build("c" * 32, "subtitle.offset", signer.publicKey, body, signer.sign)
    assert offsets.offsetBody(HASH, 77, "f:Movie.en.srt", "en", 100) is None, "a file name never goes out"
    assert offsets.offsetBody(HASH, 77, "s:3", "en", records.SUBTITLE_OFFSET_MAX_MS + 1) is None
    assert offsets.offsetBody(HASH, 77, "d:" + "e" * 64, None, 0)["lang"] is None


def test_offset_track_identity(tmp_path):
    sidecar = tmp_path / "Movie.en.srt"
    sidecar.write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n", encoding="utf-8")
    assert asyncio.run(offsets.trackIdentity({"index": 4})) == "s:4"
    identity = asyncio.run(offsets.trackIdentity({"external": True, "path": str(sidecar)}))
    assert identity.startswith("d:") and len(identity) == 66
    assert asyncio.run(offsets.trackIdentity({"external": True, "path": str(tmp_path / "gone.srt")})) is None


# Notifications and arriving


def test_ready_text():
    assert imports.readyText("Film", []) == "Film is ready to play"
    assert imports.readyText("Show", [(1, 6)]) == "Show S01E06 is ready to play"
    assert imports.readyText("Show", [(1, 6), (1, 7)]) == "2 episodes of Show are ready to play"
    assert imports.readyText("Anime", [(None, 12)]) == "Anime episode 12 is ready to play"


def test_seconds_left():
    torrent = SimpleNamespace(eta=1200, size=1000, download_speed=0, progress=0.5)
    assert arriving.secondsLeft(torrent, None) == 1200
    torrent = SimpleNamespace(eta=None, size=10_000_000, download_speed=10_000, progress=0.5)
    assert arriving.secondsLeft(torrent, None) == 500
    torrent = SimpleNamespace(eta=8640000, size=10_000_000, download_speed=10, progress=0.5)
    assert arriving.secondsLeft(torrent, None) is None, "no estimate for a stalled download"
    assert arriving.secondsLeft(None, 10) is None


# The stream service's reads of a partial file


class FakeCache:
    def __init__(self):
        self.values = {}

    async def get(self, key):
        return self.values.get(key)

    async def set(self, key, value, ex=None, nx=False):
        if nx and key in self.values:
            return False
        self.values[key] = value
        return True


def test_partial_reads_wait_for_pieces(tmp_path, monkeypatch):
    data = os.urandom(5000)
    path = tmp_path / "Partial.mkv"
    path.write_bytes(data)
    cache = FakeCache()
    service = SimpleNamespace(optionalClient=lambda: _value(cache))
    files = streamPartial.PartialFiles(service)
    info = {"hash": HASH, "fileIndex": 0, "size": len(data)}
    monkeypatch.setattr(streamPartial, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(streamPartial, "READ_SECONDS", 0.0)

    async def scenario():
        await partial_ranges.writeAvailability(cache, HASH, 0, len(data), [(0, 1999)], False)
        fd = os.open(path, os.O_RDONLY)
        try:
            received = []

            async def read():
                async for chunk in files.chunks(fd, info, 1000, 4999):
                    received.append(chunk)

            reader = asyncio.ensure_future(read())
            await asyncio.sleep(0.1)
            assert b"".join(received) == data[1000:2000], "only the downloaded part is sent"
            await partial_ranges.writeAvailability(cache, HASH, 0, len(data), [(0, 4999)], True)
            await asyncio.wait_for(reader, 2)
            assert b"".join(received) == data[1000:5000]

            del cache.values[partial_ranges.availabilityKey(HASH, 0)]
            whole = [chunk async for chunk in files.chunks(fd, info, 0, 4999)]
            assert b"".join(whole) == data, "a finished file stays readable after its availability record expires"

            monkeypatch.setattr(streamPartial, "WAIT_SECONDS", 0.05)
            other = {"hash": HASH, "fileIndex": 1, "size": len(data)}
            await partial_ranges.writeAvailability(cache, HASH, 1, len(data), [(0, 99)], False)
            short = [chunk async for chunk in files.chunks(fd, other, 0, 4999)]
            assert b"".join(short) == data[:100], "the response ends once the wait runs out"
        finally:
            os.close(fd)

    asyncio.run(scenario())


async def _value(value):
    return value


def partialService(tmp_path, monkeypatch, data, ranges, complete=False):
    """A partial file of data with the given downloaded ranges, its PartialFiles and its cache."""
    path = tmp_path / "Partial.mkv"
    path.write_bytes(data)
    cache = FakeCache()
    service = SimpleNamespace(optionalClient=lambda: _value(cache))
    files = streamPartial.PartialFiles(service)
    info = {"hash": HASH, "fileIndex": 0, "size": len(data)}
    monkeypatch.setattr(streamPartial, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(streamPartial, "READ_SECONDS", 0.0)
    asyncio.run(partial_ranges.writeAvailability(cache, HASH, 0, len(data), ranges, complete))
    return path, cache, files, info


def openDescriptors():
    return set(os.listdir("/proc/self/fd"))


async def sendPartial(files, fd, info, rangeHeader, protocol, method="GET"):
    """Send a partial file response through the stream service's RSGI entry point."""
    from tests.unit.test_stream_file_serving import FakeScope

    app = RsgiApp()

    async def handle(*_):
        response = files._response(fd, info, rangeHeader, "video/x-matroska")
        response.headOnly = method == "HEAD"
        return response

    app.service = SimpleNamespace(handle=handle)
    await app.__rsgi__(FakeScope("/stream/x/file", "", {}, method), protocol)
    return await asyncio.to_thread(protocol.finish)


def test_a_partial_range_goes_through_the_pipe_and_waits_for_pieces(tmp_path, monkeypatch):
    from tests.unit.test_stream_file_serving import FakeProtocol

    data = os.urandom(300_000)
    path, cache, files, info = partialService(tmp_path, monkeypatch, data, [(0, 99_999)])

    async def scenario():
        fd = os.open(path, os.O_RDONLY)
        try:
            before = openDescriptors()
            protocol = FakeProtocol()
            sending = asyncio.ensure_future(sendPartial(files, fd, info, "bytes=50000-249999", protocol))
            await asyncio.sleep(0.2)
            assert not sending.done(), "the response waits for the missing pieces"
            await partial_ranges.writeAvailability(cache, HASH, 0, len(data), [(0, len(data) - 1)], True)
            body = await asyncio.wait_for(sending, 5)
            kind, status, headers, pipe = protocol.call
            assert (kind, status) == ("file", 206)
            assert headers["content-range"] == f"bytes 50000-249999/{len(data)}"
            assert headers["content-length"] == "200000"
            assert body == data[50_000:250_000]
            assert openDescriptors() == before, "the response's duplicate descriptor is closed"
            assert not os.path.exists(pipe)
            assert os.pread(fd, 10, 0) == data[:10], "the session's own descriptor stays open"
        finally:
            os.close(fd)

    asyncio.run(scenario())


def test_a_partial_response_that_runs_out_of_wait_is_shorter_than_its_length(tmp_path, monkeypatch):
    from tests.unit.test_stream_file_serving import FakeProtocol

    data = os.urandom(20_000)
    path, _, files, info = partialService(tmp_path, monkeypatch, data, [(0, 4_999)])
    monkeypatch.setattr(streamPartial, "WAIT_SECONDS", 0.05)

    async def scenario():
        fd = os.open(path, os.O_RDONLY)
        try:
            before = openDescriptors()
            protocol = FakeProtocol()
            body = await sendPartial(files, fd, info, None, protocol)
            _, status, headers, _ = protocol.call
            assert status == 200 and headers["content-length"] == str(len(data))
            # The client sees fewer bytes than the Content-Length, a cut response it asks again for.
            assert body == data[:5_000]
            assert openDescriptors() == before
        finally:
            os.close(fd)

    asyncio.run(scenario())


def test_partial_reads_are_tried_again_after_enomem(tmp_path, monkeypatch):
    import errno

    from tests.unit.test_stream_file_serving import FakeProtocol

    data = os.urandom(50_000)
    path, _, files, info = partialService(tmp_path, monkeypatch, data, [(0, len(data) - 1)], complete=True)
    failures = {"left": 4}
    realPread = os.pread

    def flakyPread(descriptor, length, offset):
        if failures["left"]:
            failures["left"] -= 1
            raise OSError(errno.ENOMEM, "Cannot allocate memory")
        return realPread(descriptor, length, offset)

    monkeypatch.setattr(file_reads.os, "pread", flakyPread)

    async def scenario():
        fd = os.open(path, os.O_RDONLY)
        try:
            body = await sendPartial(files, fd, info, "bytes=100-", FakeProtocol())
            assert body == data[100:]
            assert failures["left"] == 0
        finally:
            os.close(fd)

    asyncio.run(scenario())


def test_a_slow_client_holds_partial_reads_back_and_head_reads_nothing(tmp_path, monkeypatch):
    from tests.unit.test_stream_file_serving import FakeProtocol

    data = os.urandom(600_000)
    path, _, files, info = partialService(tmp_path, monkeypatch, data, [(0, len(data) - 1)], complete=True)
    monkeypatch.setattr(streamPartial, "CHUNK_BYTES", 16384)
    monkeypatch.setattr(file_reads, "PIPE_BYTES", 65536)
    readBytes = {"total": 0}
    realPread = os.pread

    def countingPread(descriptor, length, offset):
        part = realPread(descriptor, length, offset)
        readBytes["total"] += len(part)
        return part

    monkeypatch.setattr(file_reads.os, "pread", countingPread)

    async def scenario():
        fd = os.open(path, os.O_RDONLY)
        try:
            before = openDescriptors()
            protocol = FakeProtocol(readDelay=1.0)
            sending = asyncio.ensure_future(sendPartial(files, fd, info, None, protocol))
            await asyncio.sleep(0.6)
            # While the client reads nothing, only what fits in the pipe and one chunk in hand is read.
            assert readBytes["total"] <= 65536 + 2 * 16384
            assert await sending == data
            readBytes["total"] = 0
            headProtocol = FakeProtocol()
            await sendPartial(files, fd, info, "bytes=0-99", headProtocol, method="HEAD")
            assert headProtocol.call[0] == "empty" and readBytes["total"] == 0
            assert openDescriptors() == before
        finally:
            os.close(fd)

    asyncio.run(scenario())
