"""Shared renditions of the stream service: segment joins, pacing, the stall watchdog, GPU encoder fallback and requests."""

import asyncio
import json
import os
import signal
import uuid

import pytest

from app.services import ffmpeg_hardware as fh
from app.services.playback import encoder_sessions
from app.stream import service as streamService
from app.stream.service import FfmpegJob, PlaySession, Rendition, StreamService, joinChunks


class FakeProcess:
    def __init__(self):
        self.returncode = None
        self.signals = []

    def send_signal(self, number):
        self.signals.append(number)


class FakeClient:
    def __init__(self):
        self.values = {}
        self.lists = {}

    async def get(self, key):
        return self.values.get(key)

    async def set(self, key, value, **_):
        self.values[key] = value

    async def exists(self, key):
        return int(key in self.values)

    async def lpop(self, key):
        items = self.lists.get(key) or []
        return items.pop(0) if items else None

    async def rpush(self, key, value):
        self.lists.setdefault(key, []).append(value)


def makeService(tmp_path, hw=None, client=None):
    client = client or FakeClient()

    async def factory():
        return client

    service = StreamService(
        str(tmp_path / "cache"), 1024**3, clientFactory=factory, hardwareInfo=hw or fh.assumedHardware("cpu")
    )
    service.prepareCache()
    service._doviStrip = True
    return service


def makeRecord(path, segments=20, **decision):
    return {
        "playSessionId": str(uuid.uuid4()),
        "userId": 1,
        "fileId": 5,
        "path": str(path),
        "duration": segments * 6.0,
        "startPosition": 0,
        "streamType": "hls",
        "method": "transcode" if decision.get("videoAction") == "convert" else "remux",
        "decision": {
            "videoAction": "copy",
            "videoCodec": "h264",
            "audioAction": "copy",
            "audioCodec": "aac",
            **decision,
        },
        "video": {"index": 0, "codec": "hevc", "pixFmt": "yuv420p", "hdrType": "SDR", "width": 1920, "height": 1080},
        "audioIndex": 1,
        "segmentStarts": [index * 6.0 for index in range(segments)],
        "burnSubtitle": None,
    }


@pytest.fixture
def media(tmp_path):
    path = tmp_path / "movie.mkv"
    path.write_bytes(b"not really a movie")
    return path


def test_one_chunk_is_renamed_and_several_are_joined(tmp_path):
    first, second = tmp_path / "c0.m4s", tmp_path / "c1.m4s"
    first.write_bytes(b"one")
    second.write_bytes(b"two")
    target = tmp_path / "out" / "seg0.m4s"
    joinChunks(str(target), [str(first)])
    assert target.read_bytes() == b"one" and not first.exists()
    first.write_bytes(b"one")
    joined = tmp_path / "seg1.m4s"
    joinChunks(str(joined), [str(first), str(second)])
    assert joined.read_bytes() == b"onetwo"
    assert not first.exists() and not second.exists()
    second.write_bytes(b"again")
    joinChunks(str(joined), [str(second)])
    assert joined.read_bytes() == b"onetwo" and not second.exists()


async def test_sessions_with_the_same_output_share_a_rendition(tmp_path, media):
    service = makeService(tmp_path)
    first = PlaySession(service, makeRecord(media, videoAction="convert", targetBitrate=4_000_000))
    second = PlaySession(service, makeRecord(media, videoAction="convert", targetBitrate=4_000_000))
    other = makeRecord(media, videoAction="convert", targetBitrate=4_000_000)
    other["audioIndex"] = 2
    third = PlaySession(service, other)
    assert await first.hls() is await second.hls()
    assert await third.hls() is not await first.hls()
    assert len(service.renditions) == 2
    await first.close()
    assert len(service.renditions) == 2
    await second.close()
    await third.close()
    assert service.renditions == {}


class FakeSlots:
    """encoder_sessions.acquire and release over an in-memory set, yielding to the loop like a Dragonfly call."""

    def __init__(self, monkeypatch, taken=0):
        self.claims = {f"elsewhere{index}" for index in range(taken)}
        monkeypatch.setattr(encoder_sessions, "acquire", self.acquire)
        monkeypatch.setattr(encoder_sessions, "release", self.release)

    async def acquire(self, client, claimId, limit):
        await asyncio.sleep(0)
        if claimId not in self.claims and limit and len(self.claims) >= limit:
            return False
        self.claims.add(claimId)
        return True

    async def release(self, client, claimId):
        await asyncio.sleep(0)
        self.claims.discard(claimId)


async def test_conversions_past_the_gpu_encoder_limit_encode_on_the_cpu(tmp_path, media, monkeypatch):
    hw = fh.assumedHardware("nvidia")
    hw.encoderSessionLimit = 2
    service = makeService(tmp_path, hw)
    slots = FakeSlots(monkeypatch, taken=2)
    busy = PlaySession(service, makeRecord(media, videoAction="convert", targetBitrate=4_000_000))
    rendition = await busy.hls()
    assert rendition.encode == streamService.CPU_ENCODE
    assert "h264_nvenc" not in rendition.hw.encoders
    assert "h264" in rendition.hw.decoders

    slots.claims.clear()
    other = makeRecord(media, videoAction="convert", targetBitrate=6_000_000)
    free = await PlaySession(service, other).hls()
    assert free.encode == streamService.GPU_ENCODE and "h264_nvenc" in free.hw.encoders
    assert free.reservedSlot in slots.claims
    # A later session of the busy output joins its CPU rendition, so both read one init segment.
    assert (
        await PlaySession(service, makeRecord(media, videoAction="convert", targetBitrate=4_000_000)).hls()
        is rendition
    )


async def test_renditions_created_together_never_share_a_gpu_slot(tmp_path, media, monkeypatch):
    hw = fh.assumedHardware("nvidia")
    hw.encoderSessionLimit = 2
    service = makeService(tmp_path, hw)
    slots = FakeSlots(monkeypatch)
    sessions = [
        PlaySession(service, makeRecord(media, videoAction="convert", targetBitrate=1_000_000 * (index + 1)))
        for index in range(6)
    ]
    renditions = await asyncio.gather(*(session.hls() for session in sessions))
    encodes = [rendition.encode for rendition in renditions]
    assert encodes.count(streamService.GPU_ENCODE) == 2
    assert slots.claims == {rendition.reservedSlot for rendition in renditions if rendition.reservedSlot}

    # Two sessions of one output starting at once join one rendition holding one slot.
    pair = [PlaySession(service, makeRecord(media, videoAction="convert", targetBitrate=9_000_000)) for _ in range(2)]
    slots.claims.clear()
    joined = await asyncio.gather(*(session.hls() for session in pair))
    assert joined[0] is joined[1] and joined[0].encode == streamService.GPU_ENCODE
    await asyncio.sleep(0.01)
    assert slots.claims == {joined[0].reservedSlot}

    # A rendition that ends before its first run gives its reserved slot back.
    for session in pair:
        await session.close()
    await asyncio.sleep(0.01)
    assert slots.claims == set()


async def test_a_reserved_gpu_slot_is_renewed_until_its_first_run(tmp_path, media, monkeypatch):
    hw = fh.assumedHardware("nvidia")
    hw.encoderSessionLimit = 2
    service = makeService(tmp_path, hw)
    FakeSlots(monkeypatch)
    renewed = []

    async def renew(client, claimId):
        renewed.append(claimId)

    monkeypatch.setattr(encoder_sessions, "renew", renew)
    rendition = await PlaySession(service, makeRecord(media, videoAction="convert", targetBitrate=4_000_000)).hls()
    assert rendition.encode == streamService.GPU_ENCODE and rendition.reservedSlot

    await service.renewReservedSlots()
    assert renewed == []
    rendition.reservedSlotRenewedAt -= streamService.SLOT_RENEW_SECONDS
    await service.renewReservedSlots()
    assert renewed == [rendition.reservedSlot]

    rendition.reservedSlot = None
    rendition.reservedSlotRenewedAt -= streamService.SLOT_RENEW_SECONDS
    await service.renewReservedSlots()
    assert len(renewed) == 1


def pacedRendition(service, media, segments=30):
    record = makeRecord(media, segments=segments)
    rendition = Rendition(service, "k" * 32, record, service._hardware, streamService.CPU_ENCODE)
    job = FfmpegJob(rendition, 0, [], 0.0, runFolder(service))
    job.process = FakeProcess()
    rendition.jobs.append(job)
    return rendition, job


def runFolder(service):
    return os.path.join(service.cacheDir, "run-test")


def writeSegments(rendition, indexes):
    for index in indexes:
        with open(rendition.segmentPath(index), "wb") as segment:
            segment.write(b"x")


async def test_a_shared_run_keeps_pace_with_its_furthest_viewer(tmp_path, media):
    service = makeService(tmp_path)
    runAhead, resumeAhead = streamService.RUN_AHEAD_SEGMENTS, streamService.RESUME_AHEAD_SEGMENTS
    rendition, job = pacedRendition(service, media, segments=5 + 2 * runAhead)
    slow, fast = PlaySession(service, rendition.record), PlaySession(service, rendition.record)
    slow.lastSegment, fast.lastSegment = 1, 5
    job.viewers = {slow, fast}
    writeSegments(rendition, range(0, 5 + runAhead))
    job.written = 4 + runAhead
    rendition.pace(job)
    assert not job.paused, "one segment short of the run-ahead mark past the fast viewer"
    writeSegments(rendition, [5 + runAhead])
    job.written = 5 + runAhead
    rendition.pace(job)
    assert job.paused and job.process.signals == [signal.SIGSTOP]
    fast.lastSegment = 6 + runAhead - resumeAhead
    rendition.pace(job)
    assert not job.paused and job.process.signals[-1] == signal.SIGCONT


async def test_a_resumed_run_behind_cached_segments_moves_to_the_first_missing_one(tmp_path, media, monkeypatch):
    service = makeService(tmp_path)
    rendition, job = pacedRendition(service, media)
    viewer = PlaySession(service, rendition.record)
    job.viewers = {viewer}
    writeSegments(rendition, range(0, 20))
    job.written = 2
    job.paused = True
    viewer.lastSegment = 16
    moved = []

    async def moveTo(target, segment):
        moved.append((target, segment))

    monkeypatch.setattr(rendition, "_moveTo", moveTo)
    rendition.pace(job)
    await asyncio.sleep(0)
    assert moved == [(job, 20)]
    assert job.paused, "the run is replaced rather than resumed over existing segments"


def test_a_run_that_writes_nothing_is_killed(tmp_path, media, monkeypatch):
    service = makeService(tmp_path)
    rendition, job = pacedRendition(service, media)
    clock = {"now": 1000.0}
    monkeypatch.setattr(streamService.time, "monotonic", lambda: clock["now"])
    job.lastProgressAt = clock["now"]
    job._checkStall()
    clock["now"] += streamService.STALL_SECONDS / 2
    job._checkStall()
    assert not job.stalled
    clock["now"] += streamService.STALL_SECONDS
    job._checkStall()
    assert job.stalled and job.failed and job.process.signals == [signal.SIGKILL]


def test_a_paused_run_is_never_counted_as_stalled(tmp_path, media, monkeypatch):
    service = makeService(tmp_path)
    rendition, job = pacedRendition(service, media)
    clock = {"now": 1000.0}
    monkeypatch.setattr(streamService.time, "monotonic", lambda: clock["now"])
    job.paused = True
    for _ in range(3):
        clock["now"] += streamService.STALL_SECONDS
        job._checkStall()
    assert not job.stalled


def test_conversions_share_the_cpu_threads():
    assert fh.threadCount(0, 24) is None
    assert fh.threadCount(1, 24) == 12
    assert fh.threadCount(7, 24) == 3
    assert fh.threadCount(40, 24) == fh.MIN_CONVERSION_THREADS


async def test_requests_from_the_api_run_in_the_service(tmp_path, monkeypatch):
    from app.benchmarks import store

    client = FakeClient()
    service = makeService(tmp_path, client=client)
    detected, executed = [], []

    async def detect(refresh=False):
        detected.append(refresh)

    async def execute(cacheClient, runId, target, hw):
        executed.append((runId, target, hw.kind))
        return {"status": "done"}

    monkeypatch.setattr(service, "_detectHardware", detect)
    monkeypatch.setattr(store, "execute", execute)
    await client.rpush(store.STREAM_REQUESTS_KEY, json.dumps({"type": "detect"}))
    await client.rpush(store.STREAM_REQUESTS_KEY, json.dumps({"type": "benchmark", "runId": "run-1"}))
    await service.takeRequests()
    await service.benchmarkTask
    assert detected == [True]
    assert executed == [("run-1", "stream", "cpu")]
    assert client.lists[store.STREAM_REQUESTS_KEY] == []


def test_the_cleanup_keeps_the_segments_around_each_playhead(tmp_path, media):
    service = makeService(tmp_path)
    service.maxCacheBytes = 0
    total = 40 + streamService.RUN_AHEAD_SEGMENTS
    rendition, _job = pacedRendition(service, media, segments=total)
    viewer = PlaySession(service, rendition.record)
    viewer.rendition = rendition
    viewer.lastSegment = 30
    service.sessions[viewer.playSessionId] = viewer
    writeSegments(rendition, range(0, total))
    service.trimCache()
    left = sorted(int(name[3:-4]) for name in os.listdir(rendition.folder) if name.startswith("seg"))
    assert left == list(range(29, 30 + streamService.RUN_AHEAD_SEGMENTS + 2))


async def test_a_missing_init_segment_starts_a_run_even_over_cached_segments(tmp_path, media, monkeypatch):
    service = makeService(tmp_path)
    session = PlaySession(service, makeRecord(media, segments=4))
    rendition = await session.hls()
    writeSegments(rendition, range(0, 4))
    started = []

    async def startJob(segment):
        job = FfmpegJob(rendition, segment, [], 0.0, runFolder(service))
        job.process = FakeProcess()
        started.append(segment)
        rendition.jobs.append(job)
        return job

    monkeypatch.setattr(rendition, "_startJob", startJob)
    await rendition.ensureRunning(session, 2)
    assert started == []
    await rendition.ensureRunning(session, 9, force=True)
    assert started == [3] and session.job is rendition.jobs[0]


async def test_the_chunk_playlist_is_read_again_only_after_it_changes(tmp_path, media, monkeypatch):
    service = makeService(tmp_path)
    rendition, job = pacedRendition(service, media)
    os.makedirs(job.workDir, exist_ok=True)
    reads = []
    parse = streamService.segments.parseChunkPlaylist
    monkeypatch.setattr(
        streamService.segments, "parseChunkPlaylist", lambda text, start: reads.append(text) or parse(text, start)
    )
    playlist = os.path.join(job.workDir, "chunks.m3u8")
    for name in ("c0.m4s", "c1.m4s"):
        with open(os.path.join(job.workDir, name), "wb") as chunk:
            chunk.write(name.encode())
    with open(playlist, "w") as text:
        text.write("#EXTM3U\n#EXTINF:6.0,\nc0.m4s\n")
    for _ in range(3):
        await job.collect(finished=False)
    assert len(reads) == 1
    with open(playlist, "w") as text:
        text.write("#EXTM3U\n#EXTINF:6.0,\nc0.m4s\n#EXTINF:6.0,\nc1.m4s\n")
    await job.collect(finished=False)
    assert len(reads) == 2 and os.path.exists(rendition.segmentPath(0))
    await job.collect(finished=True)
    assert len(reads) == 3 and os.path.exists(rendition.segmentPath(1)), "the last read of a finished run always runs"


@pytest.mark.parametrize("converting", [True, False])
async def test_video_conversions_run_at_a_lower_priority(tmp_path, media, converting):
    service = makeService(tmp_path)
    decision = {"videoAction": "convert", "targetBitrate": 4_000_000} if converting else {}
    rendition = Rendition(
        service, "p" * 32, makeRecord(media, **decision), service._hardware, streamService.CPU_ENCODE
    )
    job = FfmpegJob(rendition, 0, ["sleep", "30"], 0.0, runFolder(service))
    await job.start()
    try:
        expected = streamService.CONVERSION_NICENESS if converting else os.getpriority(os.PRIO_PROCESS, 0)
        assert os.getpriority(os.PRIO_PROCESS, job.process.pid) == expected
    finally:
        await job.stop()


class KillableProcess(FakeProcess):
    def kill(self):
        self.returncode = -9

    async def wait(self):
        return self.returncode


async def test_a_request_waiting_when_its_session_ends_starts_no_run(tmp_path, media, monkeypatch):
    service = makeService(tmp_path)
    monkeypatch.setattr(streamService, "POLL_SECONDS", 0.01)
    session = PlaySession(service, makeRecord(media, segments=4))
    rendition = await session.hls()
    started = []

    async def startJob(segment):
        job = FfmpegJob(rendition, segment, [], 0.0, runFolder(service))
        job.process = KillableProcess()
        started.append(segment)
        rendition.jobs.append(job)
        return job

    monkeypatch.setattr(rendition, "_startJob", startJob)
    await rendition.ensureRunning(session, 1)
    waiting = asyncio.ensure_future(rendition.waitFor(session, rendition.segmentPath(1), 1))
    await asyncio.sleep(0.03)
    await session.close()
    with pytest.raises(streamService.StreamError) as raised:
        await asyncio.wait_for(waiting, 2)
    assert raised.value.status == 410
    assert started == [1], "the ended session started no second run"
    assert not rendition.jobs and rendition.key not in service.renditions
    with pytest.raises(streamService.StreamError):
        await session.hls()
    with pytest.raises(streamService.StreamError):
        session.openFile()


def initSegment(config: bytes) -> bytes:
    """A stand-in init segment holding one avcC box with the given payload."""
    box = (8 + len(config)).to_bytes(4, "big") + b"avcC" + config
    return b"\x00\x00\x00\x10ftypiso6\x00\x00\x00\x00" + b"moov" + box


async def test_a_run_from_another_encoder_replaces_the_init_and_renews_its_sessions(tmp_path, media, monkeypatch):
    service = makeService(tmp_path)
    rendition, _job = pacedRendition(service, media)
    viewer = PlaySession(service, rendition.record)
    rendition.sessions.add(viewer)
    expired = []
    monkeypatch.setattr(service, "expireSession", expired.append)

    first = tmp_path / "first-init.mp4"
    first.write_bytes(initSegment(b"worker sps and pps"))
    rendition.adoptInit(str(first))
    writeSegments(rendition, range(0, 4))

    same = tmp_path / "same-init.mp4"
    same.write_bytes(initSegment(b"worker sps and pps") + b"other trailing bytes")
    rendition.adoptInit(str(same))
    assert expired == [], "the same decoder configuration keeps the segments and the sessions"
    assert os.path.exists(rendition.segmentPath(3))

    other = tmp_path / "server-init.mp4"
    other.write_bytes(initSegment(b"server sps and pps"))
    rendition.adoptInit(str(other))
    assert streamService.decoderConfig(rendition.initPath) == streamService.decoderConfig(str(other))
    assert not any(os.path.exists(rendition.segmentPath(index)) for index in range(0, 4))
    assert expired == [viewer.playSessionId]


async def test_an_expired_session_loses_its_record(tmp_path, media, monkeypatch):
    service = makeService(tmp_path)
    record = makeRecord(media)
    ended = []

    async def loadRecord(_client, playSessionId):
        return record if playSessionId == record["playSessionId"] else None

    async def endRecord(_client, found):
        ended.append(found["playSessionId"])

    monkeypatch.setattr(streamService.records, "loadRecord", loadRecord)
    monkeypatch.setattr(streamService.records, "endRecord", endRecord)
    service.sessions[record["playSessionId"]] = PlaySession(service, record)
    service.expireSession(record["playSessionId"])
    await asyncio.gather(*list(service._background), return_exceptions=True)
    assert ended == [record["playSessionId"]]
    assert record["playSessionId"] not in service.sessions


def test_segment_counts_round_a_span_up_to_whole_segments():
    seconds = streamService.segments.SEGMENT_SECONDS
    assert streamService.segmentsFor(seconds * 3) == 3
    assert streamService.segmentsFor(seconds * 2.5) == 3
    assert streamService.segmentsFor(seconds / 10) == 1


def measuredRun(service, media, startSegment=0, written=4):
    rendition, job = pacedRendition(service, media, segments=40)
    job.startSegment, job.written = startSegment, written
    return rendition, job


def test_a_run_is_waited_for_while_it_beats_a_new_run_by_its_measured_speed(tmp_path, media):
    rendition, job = measuredRun(makeService(tmp_path), media)
    segmentLength = rendition.segmentEnd(0)
    rendition.startupSeconds = 2.0
    job.speed = segmentLength
    assert job.reaches(5), "the segment the run is writing now"
    assert not job.reaches(job.startSegment - 1)
    assert job.reaches(6), "two seconds away, as long as a new run takes to start"
    assert not job.reaches(7)
    job.speed = segmentLength * 2
    assert job.reaches(8) and not job.reaches(9)


def test_a_run_without_a_measured_speed_is_waited_for_within_the_fallback_distance(tmp_path, media):
    _rendition, job = measuredRun(makeService(tmp_path), media)
    assert job.reaches(4 + streamService.RESTART_DISTANCE_SEGMENTS)
    assert not job.reaches(5 + streamService.RESTART_DISTANCE_SEGMENTS)


def test_a_finished_run_reaches_only_what_it_wrote(tmp_path, media):
    _rendition, job = measuredRun(makeService(tmp_path), media)
    job.done = True
    assert job.reaches(4) and not job.reaches(5)
    job.failed = "exit 1"
    assert not job.reaches(4)


def test_a_run_still_starting_counts_the_rest_of_its_start(tmp_path, media):
    rendition, job = measuredRun(makeService(tmp_path), media, startSegment=10, written=9)
    rendition.startupSeconds = 2.0
    job.speed = rendition.segmentEnd(0)
    job.startedAt = streamService.time.monotonic()
    assert job.reaches(10) and not job.reaches(11)
    job.startedAt -= rendition.startupSeconds
    assert job.reaches(11)


def test_a_run_measures_its_start_and_its_speed_but_not_across_a_pause(tmp_path, media, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(streamService.time, "monotonic", lambda: clock[0])
    rendition, job = measuredRun(makeService(tmp_path), media, startSegment=10, written=9)
    job.startedAt = job.lastResumeAt = clock[0]
    segmentLength = rendition.segmentEnd(0)

    def write(index, at):
        clock[0] = at
        job._noteWritten(index)
        job.written = index

    write(10, 102.5)
    assert rendition.startupSeconds == 2.5 and rendition.speed is None
    write(11, 103.5)
    assert job.speed == rendition.speed == segmentLength
    job.pause()
    clock[0] = 110.0
    job.resume()
    write(12, 111.0)
    assert job.speed == segmentLength, "the span with the pause in it gives no sample"
    write(13, 112.5)
    assert job.speed == rendition.speed == (segmentLength + segmentLength / 1.5) / 2


def test_a_run_from_the_start_of_the_file_does_not_measure_the_start(tmp_path, media, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(streamService.time, "monotonic", lambda: clock[0])
    rendition, job = measuredRun(makeService(tmp_path), media, startSegment=0, written=-1)
    job.startedAt = job.lastResumeAt = clock[0]
    clock[0] = 109.0
    job._noteWritten(0)
    assert rendition.startupSeconds is None


async def test_only_the_newest_request_of_a_session_starts_runs(tmp_path, media, monkeypatch):
    service = makeService(tmp_path)
    monkeypatch.setattr(streamService, "POLL_SECONDS", 0.01)
    session = PlaySession(service, makeRecord(media, segments=40))
    rendition = await session.hls()
    started = []

    async def startJob(segment):
        job = FfmpegJob(rendition, segment, [], 0.0, runFolder(service))
        job.process = FakeProcess()
        started.append(segment)
        rendition.jobs.append(job)
        return job

    monkeypatch.setattr(rendition, "_startJob", startJob)
    older, newer = session.newRequest(), session.newRequest()
    await rendition.ensureRunning(session, 30, ticket=older)
    assert started == [], "a replaced request leaves the runs as they are"
    await rendition.ensureRunning(session, 5, ticket=newer)
    assert started == [5]
    with pytest.raises(streamService.StreamError) as raised:
        await asyncio.wait_for(rendition.waitFor(session, rendition.segmentPath(30), 30, ticket=older), 2)
    assert raised.value.status == 409
    waiting = asyncio.ensure_future(rendition.waitFor(session, rendition.segmentPath(6), 6, ticket=older))
    await asyncio.sleep(0.03)
    writeSegments(rendition, [6])
    assert await asyncio.wait_for(waiting, 2) == rendition.segmentPath(6)
    assert started == [5], "a replaced request whose segment the run reaches waits for it"


async def backfillSetup(tmp_path, media, monkeypatch, room=True, start=60):
    """A rendition whose seek run starts at start and has just passed the backfill mark."""
    service = makeService(tmp_path)
    session = PlaySession(service, makeRecord(media, segments=120))
    rendition = await session.hls()
    started = []

    async def startJob(segment):
        job = FfmpegJob(rendition, segment, [], 0.0, runFolder(service))
        job.process = KillableProcess()
        started.append(segment)
        rendition.jobs.append(job)
        return job

    async def roomForBackfill(_rendition):
        return room

    monkeypatch.setattr(rendition, "_startJob", startJob)
    monkeypatch.setattr(service, "roomForBackfill", roomForBackfill)
    seek = await startJob(start)
    rendition._assign(session, seek)
    seek.written = start + streamService.BACKFILL_AFTER_SEGMENTS - 1
    return service, session, rendition, seek, started


async def settle():
    for _ in range(5):
        await asyncio.sleep(0)


async def test_a_seek_run_past_its_start_backfills_nearest_first(tmp_path, media, monkeypatch):
    _service, _session, rendition, seek, started = await backfillSetup(tmp_path, media, monkeypatch)
    near, far = streamService.BACKFILL_STEPS
    seek.written -= 1
    rendition.pace(seek)
    await settle()
    assert started == [60], "no backfill before the seek run is far enough past its start"
    seek.written += 1
    rendition.pace(seek)
    await settle()
    assert started == [60, 60 - near]
    first = rendition.jobs[-1]
    assert first.stopBefore == 60 and first.parent is seek
    assert first.reaches(60 - near) and not first.reaches(60)
    rendition.pace(seek)
    await settle()
    assert started == [60, 60 - near], "one backfill step at a time"
    first.done = True
    rendition.pace(seek)
    await settle()
    assert started == [60, 60 - near, 60 - far] and rendition.jobs[-1].stopBefore == 60 - near
    rendition.jobs[-1].done = True
    rendition.pace(seek)
    await settle()
    assert len(started) == 3, "the backfill ends after its last step"


async def test_a_backfill_starts_at_the_first_missing_segment_or_skips_the_step(tmp_path, media, monkeypatch):
    near, far = streamService.BACKFILL_STEPS
    _service, _session, rendition, seek, started = await backfillSetup(tmp_path, media, monkeypatch)
    writeSegments(rendition, range(60 - near, 60 - near + 2))
    rendition.pace(seek)
    await settle()
    assert started == [60, 60 - near + 2]
    _service, _session, rendition, seek, started = await backfillSetup(tmp_path / "near", media, monkeypatch)
    writeSegments(rendition, range(60 - near, 60))
    rendition.pace(seek)
    await settle()
    assert started == [60, 60 - far] and rendition.jobs[-1].stopBefore == 60 - near


async def test_no_backfill_without_room_or_from_the_start_of_the_file(tmp_path, media, monkeypatch):
    _service, _session, rendition, seek, started = await backfillSetup(tmp_path, media, monkeypatch, room=False)
    rendition.pace(seek)
    await settle()
    assert started == [60]
    _service, _session, rendition, seek, started = await backfillSetup(tmp_path / "start", media, monkeypatch, start=0)
    rendition.pace(seek)
    await settle()
    assert started == [0]


async def test_a_backfill_is_waited_for_and_lives_as_long_as_its_seek_run(tmp_path, media, monkeypatch):
    _service, session, rendition, seek, started = await backfillSetup(tmp_path, media, monkeypatch)
    near = streamService.BACKFILL_STEPS[0]
    rendition.pace(seek)
    await settle()
    backfill = rendition.jobs[-1]
    await rendition.ensureRunning(session, 60 - near + 1)
    assert session.job is seek and started == [60, 60 - near]
    assert backfill.viewers == set()
    monkeypatch.setattr(streamService, "IDLE_STOP_SECONDS", 3600)
    await rendition.stopIdle()
    assert backfill in rendition.jobs, "a backfill has no viewers of its own and keeps running"
    async with rendition.lock:
        await rendition._stopJob(seek)
    assert rendition.jobs == [] and backfill.done


async def test_a_backfill_stops_when_its_viewers_move_to_another_run(tmp_path, media, monkeypatch):
    _service, session, rendition, seek, started = await backfillSetup(tmp_path, media, monkeypatch)
    rendition.pace(seek)
    await settle()
    backfill = rendition.jobs[-1]
    assert backfill.parent is seek and not backfill.done
    elsewhere = await rendition._startJob(100)
    rendition._assign(session, elsewhere)
    rendition.pace(seek)
    await settle()
    assert backfill.done and backfill not in rendition.jobs
    assert seek in rendition.jobs, "the run itself only pauses"
    assert started == [60, 60 - streamService.BACKFILL_STEPS[0], 100]


class SlowExitProcess(KillableProcess):
    """A process that exits only once the test lets it, like ffmpeg releasing the GPU after a kill."""

    def __init__(self):
        super().__init__()
        self.exited = asyncio.Event()

    async def wait(self):
        await self.exited.wait()
        return self.returncode


async def test_a_seek_starts_its_run_without_waiting_for_the_old_runs_to_exit(tmp_path, media, monkeypatch):
    _service, session, rendition, seek, started = await backfillSetup(tmp_path, media, monkeypatch)
    rendition.pace(seek)
    await settle()
    backfill = rendition.jobs[-1]
    seek.process, backfill.process = SlowExitProcess(), SlowExitProcess()
    os.makedirs(seek.workDir, exist_ok=True)
    released = []

    async def releaseSlot(job):
        released.append(job)

    monkeypatch.setattr(FfmpegJob, "releaseSlot", releaseSlot)
    await asyncio.wait_for(rendition.ensureRunning(session, 100), timeout=1)
    assert started[-1] == 100 and session.job.startSegment == 100
    assert seek.process.returncode == -9 and backfill.process.returncode == -9, "both old runs are killed at once"
    assert released == [seek, backfill], "their encoder slots are free before the new run starts"
    assert rendition.jobs == [session.job]
    assert not seek.done and os.path.isdir(seek.workDir)
    seek.process.exited.set()
    backfill.process.exited.set()
    await settle()
    assert seek.done and backfill.done and not os.path.exists(seek.workDir)


async def test_runs_ahead_of_their_viewers_yield_while_another_viewer_waits(tmp_path, media, monkeypatch):
    service, session, rendition, ahead, started = await backfillSetup(tmp_path, media, monkeypatch)
    lead = streamService.YIELD_AHEAD_SEGMENTS
    session.lastSegment = 60
    writeSegments(rendition, range(61, 61 + lead))
    other = PlaySession(service, makeRecord(media, segments=120))
    assert await other.hls() is rendition
    waitingRun = await rendition._startJob(100)
    rendition._assign(other, waitingRun)
    other.waiting = 1
    rendition.pace(ahead)
    await settle()
    assert ahead.paused, "a run with enough lead pauses for the waiting viewer"
    assert started == [60, 100], "and starts no backfill meanwhile"
    rendition.pace(waitingRun)
    assert not waitingRun.paused, "the waiting viewer's run keeps going"
    other.waiting = 0
    rendition.pace(ahead)
    assert not ahead.paused, "it goes on once nobody waits"
    os.remove(rendition.segmentPath(60 + lead))
    other.waiting = 1
    rendition.pace(ahead)
    assert not ahead.paused, "a run with less lead than the yield mark keeps going"


async def test_a_backfill_yields_while_a_viewer_waits(tmp_path, media, monkeypatch):
    service, session, rendition, seek, started = await backfillSetup(tmp_path, media, monkeypatch)
    rendition.pace(seek)
    await settle()
    backfill = rendition.jobs[-1]
    assert backfill.stopBefore is not None
    other = PlaySession(service, makeRecord(media, segments=120))
    await other.hls()
    waitingRun = await rendition._startJob(100)
    rendition._assign(other, waitingRun)
    other.waiting = 1
    rendition.pace(backfill)
    assert backfill.paused
    other.waiting = 0
    rendition.pace(backfill)
    assert not backfill.paused
    # A viewer waiting for a segment the backfill writes is waiting on the backfill itself.
    session.lastSegment = backfill.startSegment
    session.waiting = 1
    rendition.pace(backfill)
    assert not backfill.paused


async def test_a_run_without_viewers_starts_no_backfill(tmp_path, media, monkeypatch):
    _service, session, rendition, seek, started = await backfillSetup(tmp_path, media, monkeypatch)
    rendition._assign(session, None)
    rendition.pace(seek)
    await settle()
    assert started == [60] and seek.backfillReach == 0
