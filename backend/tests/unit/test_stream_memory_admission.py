"""Memory admission of live conversions and recovery from runs that could not open the GPU."""

import asyncio
import os

import pytest

from app.services import ffmpeg_hardware as fh
from app.stream import memory_budget
from app.stream import service as streamService
from app.stream.service import FfmpegJob, PlaySession

from tests.unit.test_stream_renditions import (
    FakeSlots,
    KillableProcess,
    makeRecord,
    makeService,
    runFolder,
)

MIB = 1024 * 1024
GIB = 1024 * MIB

CUDA_FAILURE_LOG = (
    "[CUDA @ 0x5c7c0312ba00] cu->cuCtxCreate(&hwctx->cuda_ctx, desired_flags, hwctx->internal->cuda_device) "
    "failed -> CUDA_ERROR_UNKNOWN: unknown error\n"
    "Device creation failed: -542398533.\n"
    "Failed to set value 'cuda=cu:0' for option 'init_hw_device': Generic error in an external library\n"
    "Error parsing global options: Generic error in an external library\n"
)


@pytest.fixture
def media(tmp_path):
    path = tmp_path / "movie.mkv"
    path.write_bytes(b"not really a movie")
    return path


# The budget arithmetic


def test_a_conversion_fits_while_free_memory_covers_it_and_the_reserve():
    total = 16 * GIB
    reserve = memory_budget.reserveBytes(total)
    estimate = 500 * MIB
    assert memory_budget.roomFor(reserve + estimate, total, [estimate], learned=estimate)
    assert not memory_budget.roomFor(reserve + estimate - 1, total, [estimate], learned=estimate)


def test_the_reserve_is_a_share_of_the_total_with_a_floor():
    assert memory_budget.reserveBytes(2 * GIB) == memory_budget.RESERVE_FLOOR_BYTES
    large = 256 * GIB
    assert memory_budget.reserveBytes(large) == int(large * memory_budget.RESERVE_SHARE)


def test_the_estimate_is_the_learned_size_or_the_default():
    assert memory_budget.conversionEstimate() == memory_budget.DEFAULT_CONVERSION_BYTES
    assert memory_budget.conversionEstimate(None) == memory_budget.DEFAULT_CONVERSION_BYTES
    # A learned size sets the estimate on its own, smaller or larger than the default.
    assert memory_budget.conversionEstimate(300 * MIB) == 300 * MIB
    assert memory_budget.conversionEstimate(1200 * MIB) == 1200 * MIB


def test_a_large_running_conversion_counts_in_the_free_memory_not_in_the_estimate():
    total = 4 * GIB
    reserve = memory_budget.reserveBytes(total)
    # A run alone holding every thread is large, and a shared run after it is expected at the default.
    solo = 1100 * MIB
    available = reserve + memory_budget.DEFAULT_CONVERSION_BYTES
    assert memory_budget.roomFor(available, total, [solo])
    assert not memory_budget.roomFor(available - 1, total, [solo])


def test_a_burst_of_young_conversions_is_admitted_by_the_default_not_their_current_size():
    total = 2 * GIB
    available = 1500 * MIB
    # Three runs started a moment ago and have barely allocated anything yet.
    young = [30 * MIB, 30 * MIB, 30 * MIB]
    assert not memory_budget.roomFor(available, total, young)
    # Once one settled at its real size, the estimate follows it.
    assert memory_budget.roomFor(available, total, [30 * MIB], learned=200 * MIB)


def test_a_conversion_that_just_started_counts_as_the_estimate():
    total = 16 * GIB
    reserve = memory_budget.reserveBytes(total)
    grown, young = 800 * MIB, 50 * MIB
    # The young run will still grow to the estimate, so its missing share is held back.
    needed = reserve + 800 * MIB + (800 * MIB - young)
    assert memory_budget.roomFor(needed, total, [grown, young], learned=800 * MIB)
    assert not memory_budget.roomFor(needed - 1, total, [grown, young], learned=800 * MIB)


def test_admissions_without_a_process_yet_count_as_the_estimate():
    total = 16 * GIB
    reserve = memory_budget.reserveBytes(total)
    estimate = memory_budget.DEFAULT_CONVERSION_BYTES
    assert memory_budget.roomFor(reserve + 2 * estimate, total, [], pending=1)
    assert not memory_budget.roomFor(reserve + 2 * estimate - 1, total, [], pending=1)


def test_meminfo_and_the_container_limit_are_read(tmp_path):
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal:       16045020 kB\nMemFree:         1000 kB\nMemAvailable:    4000000 kB\n")
    assert memory_budget.readMemInfo(str(meminfo)) == (16045020 * 1024, 4000000 * 1024)
    meminfo.write_text("MemTotal: 10 kB\n")
    assert memory_budget.readMemInfo(str(meminfo)) is None
    assert memory_budget.readMemInfo(str(tmp_path / "missing")) is None

    limit, current, stat = tmp_path / "memory.max", tmp_path / "memory.current", tmp_path / "memory.stat"
    paths = (str(limit), str(current), str(stat))
    current.write_text("1000\n")
    limit.write_text("max\n")
    assert memory_budget.cgroupRoom(*paths) is None
    limit.write_text("5000\n")
    assert memory_budget.cgroupRoom(*paths) == (5000, 4000)
    current.write_text("9000\n")
    assert memory_budget.cgroupRoom(*paths) == (5000, 0)
    # File cache the kernel can drop counts as free.
    current.write_text("3000\n")
    stat.write_text("anon 1000\nfile 2000\nactive_file 500\ninactive_file 1500\n")
    assert memory_budget.cgroupRoom(*paths) == (5000, 3500)


def test_a_machine_without_readable_figures_admits(monkeypatch):
    monkeypatch.setattr(memory_budget, "readMemInfo", lambda: None)
    assert memory_budget.hasRoom([10 * GIB] * 50, pending=50)


def test_the_container_limit_caps_the_free_memory_and_sizes_the_reserve(monkeypatch):
    monkeypatch.setattr(memory_budget, "readMemInfo", lambda: (64 * GIB, 40 * GIB))
    # One admission is already starting, so the next has to fit beside it.
    monkeypatch.setattr(memory_budget, "cgroupRoom", lambda: (4 * GIB, 100 * MIB))
    assert not memory_budget.hasRoom([], pending=1)
    monkeypatch.setattr(memory_budget, "cgroupRoom", lambda: None)
    assert memory_budget.hasRoom([], pending=1)
    # The reserve follows the container's limit, not the machine's total.
    fits = memory_budget.reserveBytes(4 * GIB) + 2 * memory_budget.DEFAULT_CONVERSION_BYTES
    assert memory_budget.reserveBytes(64 * GIB) > fits
    monkeypatch.setattr(memory_budget, "cgroupRoom", lambda: (4 * GIB, fits))
    assert memory_budget.hasRoom([], pending=1)


def test_an_idle_server_always_admits_one_conversion():
    total = 2 * GIB
    # Far too little memory for the estimate, yet with nothing running one still starts.
    assert memory_budget.roomFor(100 * MIB, total, [], learned=1100 * MIB)
    assert not memory_budget.roomFor(100 * MIB, total, [], pending=1, learned=1100 * MIB)
    assert not memory_budget.roomFor(100 * MIB, total, [400 * MIB], learned=1100 * MIB)


# Admission in the stream service


async def test_a_conversion_waits_for_memory_then_starts(tmp_path, monkeypatch):
    service = makeService(tmp_path)
    monkeypatch.setattr(streamService, "ADMISSION_POLL_SECONDS", 0.01)
    answers = iter([False, False, True])
    monkeypatch.setattr(memory_budget, "hasRoom", lambda residents, pending, learned=None: next(answers))
    await service.admitConversion()
    assert service._pendingConversions == 1
    service.conversionStarted()
    assert service._pendingConversions == 0


async def test_a_conversion_is_refused_busy_when_memory_stays_short(tmp_path, monkeypatch):
    service = makeService(tmp_path)
    monkeypatch.setattr(streamService, "ADMISSION_POLL_SECONDS", 0.01)
    monkeypatch.setattr(streamService, "ADMISSION_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(memory_budget, "hasRoom", lambda residents, pending, learned=None: False)
    with pytest.raises(streamService.StreamError) as raised:
        await service.admitConversion()
    assert raised.value.status == 503
    assert service._pendingConversions == 0


async def test_conversions_admitted_together_never_count_the_same_free_memory(tmp_path, monkeypatch):
    service = makeService(tmp_path)
    monkeypatch.setattr(streamService, "ADMISSION_POLL_SECONDS", 0.01)
    monkeypatch.setattr(streamService, "ADMISSION_WAIT_SECONDS", 0.1)
    # Room for two conversions in total. A third has to wait and is then refused.
    monkeypatch.setattr(
        memory_budget, "hasRoom", lambda residents, pending, learned=None: len(residents) + pending < 2
    )
    results = await asyncio.gather(*(service.admitConversion() for _ in range(3)), return_exceptions=True)
    refused = [result for result in results if isinstance(result, streamService.StreamError)]
    assert len(refused) == 1 and refused[0].status == 503
    assert service._pendingConversions == 2


async def test_a_conversion_run_closes_its_admission_even_when_it_fails_to_start(tmp_path, media, monkeypatch):
    service = makeService(tmp_path)
    monkeypatch.setattr(memory_budget, "hasRoom", lambda residents, pending, learned=None: True)
    session = PlaySession(service, makeRecord(media, videoAction="convert", targetBitrate=4_000_000))
    rendition = await session.hls()

    async def failingStart(segment):
        assert service._pendingConversions == 1
        raise OSError("ffmpeg could not be started")

    monkeypatch.setattr(rendition, "_startLocalJob", failingStart)
    with pytest.raises(OSError):
        await rendition._startJob(0)
    assert service._pendingConversions == 0


async def test_a_copy_run_needs_no_admission(tmp_path, media, monkeypatch):
    service = makeService(tmp_path)

    def refuse(residents, pending, learned=None):
        raise AssertionError("a run that does not convert video was checked against memory")

    monkeypatch.setattr(memory_budget, "hasRoom", refuse)
    session = PlaySession(service, makeRecord(media))
    rendition = await session.hls()

    async def start(segment):
        return "started"

    monkeypatch.setattr(rendition, "_startLocalJob", start)
    assert await rendition._startJob(0) == "started"


async def test_only_settled_conversions_teach_the_learned_size_and_it_expires(tmp_path, media, monkeypatch):
    service = makeService(tmp_path)
    session = PlaySession(service, makeRecord(media, videoAction="convert", targetBitrate=4_000_000))
    rendition = await session.hls()
    clock = {"now": 1000.0}
    monkeypatch.setattr(streamService.time, "monotonic", lambda: clock["now"])
    sizes = {201: 40 * MIB}
    monkeypatch.setattr(memory_budget, "residentBytes", lambda pid: sizes.get(pid))
    job = FfmpegJob(rendition, 0, [], 0.0, runFolder(service))
    job.process = KillableProcess()
    job.process.pid = 201
    job.startedAt = clock["now"]
    rendition.jobs.append(job)

    service.conversionResidents()
    assert service.learnedConversionPeak(shared=False) is None, "a run still filling its buffers teaches nothing"

    sizes[201] = 450 * MIB
    clock["now"] += streamService.CONVERSION_SETTLE_SECONDS
    service.conversionResidents()
    assert service.learnedConversionPeak(shared=False) == 450 * MIB

    # A dip later on keeps the largest size the run reached.
    sizes[201] = 300 * MIB
    service.conversionResidents()
    assert service.learnedConversionPeak(shared=False) == 450 * MIB and job.peakResident == 450 * MIB

    # Once old, the learned size lapses, and newer runs set it again.
    rendition.jobs.clear()
    clock["now"] += streamService.CONVERSION_PEAK_SECONDS + 1
    assert service.learnedConversionPeak(shared=False) is None
    service.notePeak(250 * MIB, clock["now"], False)
    assert service.learnedConversionPeak(shared=False) == 250 * MIB


async def test_a_run_teaches_its_size_when_it_finishes_or_stops_after_settling(tmp_path, media, monkeypatch):
    service = makeService(tmp_path)
    session = PlaySession(service, makeRecord(media, videoAction="convert", targetBitrate=4_000_000))
    rendition = await session.hls()
    clock = {"now": 1000.0}
    monkeypatch.setattr(streamService.time, "monotonic", lambda: clock["now"])

    def run(pid, written, sharesThreads=True):
        job = FfmpegJob(rendition, 0, [], 0.0, runFolder(service) + f"-{pid}")
        job.process = KillableProcess()
        job.process.pid = pid
        job.startedAt = clock["now"]
        job.written = written
        job.sharesThreads = sharesThreads
        return job

    sizes = {301: 350 * MIB, 302: 120 * MIB, 303: 500 * MIB}
    monkeypatch.setattr(memory_budget, "residentBytes", lambda pid: sizes.get(pid))

    # A run that finished after a few segments teaches its sampled peak at once.
    finished = run(301, written=streamService.TEACH_SEGMENTS - 1)
    finished._sampleResident()
    finished._teachPeak()
    assert service.learnedConversionPeak(shared=True) == 350 * MIB

    # A run that finished after a sliver of video teaches nothing.
    fresh = makeService(tmp_path / "fresh")
    sliver = run(302, written=0)
    monkeypatch.setattr(rendition, "service", fresh)
    sliver._sampleResident()
    sliver._teachPeak()
    assert fresh.learnedConversionPeak(shared=True) is None

    # A run stopped before it settled teaches nothing, and one stopped after does.
    early = run(303, written=20)
    early._sampleResident()
    await early.stop()
    assert fresh.learnedConversionPeak(shared=True) is None
    late = run(303, written=20)
    late._sampleResident()
    clock["now"] += streamService.CONVERSION_SETTLE_SECONDS
    await late.stop()
    assert fresh.learnedConversionPeak(shared=True) == 500 * MIB


def test_runs_that_had_every_thread_and_runs_that_shared_them_are_learned_apart(tmp_path):
    service = makeService(tmp_path)
    now = streamService.time.monotonic()
    service.notePeak(1000 * MIB, now, False)
    # A shared conversion never borrows the larger size of a run that had every thread.
    assert service.learnedConversionPeak(shared=True) is None
    service.notePeak(300 * MIB, now, True)
    assert service.learnedConversionPeak(shared=True) == 300 * MIB
    assert service.learnedConversionPeak(shared=False) == 1000 * MIB
    # A run alone never borrows the smaller shared size.
    other = makeService(tmp_path / "other")
    other.notePeak(300 * MIB, now, True)
    assert other.learnedConversionPeak(shared=False) is None


async def test_paused_conversions_count_toward_memory_and_finished_ones_do_not(tmp_path, media, monkeypatch):
    service = makeService(tmp_path)
    session = PlaySession(service, makeRecord(media, videoAction="convert", targetBitrate=4_000_000))
    rendition = await session.hls()
    sizes = {101: 400 * MIB, 102: 600 * MIB, 103: 900 * MIB}
    monkeypatch.setattr(memory_budget, "residentBytes", lambda pid: sizes.get(pid))
    for pid, paused, done in ((101, False, False), (102, True, False), (103, False, True)):
        job = FfmpegJob(rendition, 0, [], 0.0, runFolder(service))
        job.process = KillableProcess()
        job.process.pid = pid
        job.paused, job.done = paused, done
        rendition.jobs.append(job)
    assert sorted(service.conversionResidents()) == [400 * MIB, 600 * MIB]


# Runs that could not open the GPU


async def test_a_failure_opening_the_gpu_is_recognised_from_ffmpeg_output(tmp_path, media, monkeypatch):
    service = makeService(tmp_path)
    session = PlaySession(service, makeRecord(media, videoAction="convert", targetBitrate=4_000_000))
    rendition = await session.hls()
    job = FfmpegJob(rendition, 0, [], 0.0, runFolder(service))
    job.process = KillableProcess()
    job.process.returncode = 187

    async def collect(finished):
        return None

    monkeypatch.setattr(job, "collect", collect)
    os.makedirs(job.workDir, exist_ok=True)
    with open(os.path.join(job.workDir, "ffmpeg.log"), "w") as log:
        log.write(CUDA_FAILURE_LOG)
    await job._watch()
    assert job.done and job.hardwareStartFailed
    assert "Generic error in an external library" in job.failed

    other = FfmpegJob(rendition, 0, [], 0.0, runFolder(service) + "-other")
    other.process = KillableProcess()
    other.process.returncode = 1
    monkeypatch.setattr(other, "collect", collect)
    os.makedirs(other.workDir, exist_ok=True)
    with open(os.path.join(other.workDir, "ffmpeg.log"), "w") as log:
        log.write("Invalid data found when processing input\n")
    await other._watch()
    assert other.done and not other.hardwareStartFailed


def failingRuns(rendition, service, failures, started):
    """A _startJob whose first runs fail while opening the GPU, and whose next run writes the segment."""

    async def startJob(segment):
        job = FfmpegJob(rendition, segment, [], 0.0, runFolder(service) + f"-{len(started)}")
        job.process = KillableProcess()
        started.append(rendition.hw.kind)
        rendition.jobs.append(job)
        if len(started) <= failures:
            job.failed = "Error parsing global options: Generic error in an external library"
            job.hardwareStartFailed = True
            job.done = True
        else:
            with open(rendition.segmentPath(segment), "wb") as written:
                written.write(b"x")
        return job

    return startJob


async def test_a_run_that_could_not_open_the_gpu_starts_again_on_the_same_hardware(tmp_path, media, monkeypatch):
    service = makeService(tmp_path, fh.assumedHardware("nvidia"))
    FakeSlots(monkeypatch)
    monkeypatch.setattr(streamService, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(streamService, "HARDWARE_RETRY_SECONDS", 0)
    session = PlaySession(service, makeRecord(media, segments=4, videoAction="convert", targetBitrate=4_000_000))
    rendition = await session.hls()
    started = []
    monkeypatch.setattr(rendition, "_startJob", failingRuns(rendition, service, 1, started))
    await rendition.ensureRunning(session, 1)
    path = await asyncio.wait_for(rendition.waitFor(session, rendition.segmentPath(1), 1), 2)
    assert path == rendition.segmentPath(1)
    assert started == ["nvidia", "nvidia"]
    assert rendition.hardwareFailures == 1 and rendition.encode == streamService.GPU_ENCODE


async def test_a_second_failure_opening_the_gpu_moves_the_rendition_to_the_cpu(tmp_path, media, monkeypatch):
    service = makeService(tmp_path, fh.assumedHardware("nvidia"))
    slots = FakeSlots(monkeypatch)
    monkeypatch.setattr(streamService, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(streamService, "HARDWARE_RETRY_SECONDS", 0)
    session = PlaySession(service, makeRecord(media, segments=4, videoAction="convert", targetBitrate=4_000_000))
    rendition = await session.hls()
    assert rendition.encode == streamService.GPU_ENCODE and rendition.reservedSlot
    started = []
    monkeypatch.setattr(rendition, "_startJob", failingRuns(rendition, service, 2, started))
    await rendition.ensureRunning(session, 1)
    await asyncio.wait_for(rendition.waitFor(session, rendition.segmentPath(1), 1), 2)
    assert started == ["nvidia", "nvidia", "cpu"]
    assert rendition.encode == streamService.CPU_ENCODE and rendition.hw.kind == "cpu"
    assert "h264_nvenc" not in rendition.hw.encoders
    assert rendition.reservedSlot is None and slots.claims == set()


async def test_a_cpu_rendition_that_keeps_failing_to_open_hardware_answers_an_error(tmp_path, media, monkeypatch):
    service = makeService(tmp_path)
    monkeypatch.setattr(streamService, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(streamService, "HARDWARE_RETRY_SECONDS", 0)
    session = PlaySession(service, makeRecord(media, segments=4, videoAction="convert", targetBitrate=4_000_000))
    rendition = await session.hls()
    started = []
    monkeypatch.setattr(rendition, "_startJob", failingRuns(rendition, service, 5, started))
    await rendition.ensureRunning(session, 1)
    with pytest.raises(streamService.StreamError) as raised:
        await asyncio.wait_for(rendition.waitFor(session, rendition.segmentPath(1), 1), 2)
    assert raised.value.status == 500
    assert started == ["cpu", "cpu"]


async def test_sessions_sharing_a_failed_run_recover_from_it_once(tmp_path, media, monkeypatch):
    service = makeService(tmp_path, fh.assumedHardware("nvidia"))
    FakeSlots(monkeypatch)
    monkeypatch.setattr(streamService, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(streamService, "HARDWARE_RETRY_SECONDS", 0.05)
    record = makeRecord(media, segments=4, videoAction="convert", targetBitrate=4_000_000)
    first = PlaySession(service, record)
    second = PlaySession(service, dict(record, playSessionId="another"))
    rendition = await first.hls()
    assert await second.hls() is rendition
    shared = FfmpegJob(rendition, 1, [], 0.0, runFolder(service))
    shared.process = KillableProcess()

    async def startShared(segment):
        rendition.jobs.append(shared)
        return shared

    monkeypatch.setattr(rendition, "_startJob", startShared)
    await rendition.ensureRunning(first, 1)
    await rendition.ensureRunning(second, 1)
    assert first.job is shared and second.job is shared
    shared.failed = "Error parsing global options: Generic error in an external library"
    shared.hardwareStartFailed = shared.done = True
    started = ["nvidia"]
    monkeypatch.setattr(rendition, "_startJob", failingRuns(rendition, service, 1, started))
    await asyncio.wait_for(
        asyncio.gather(
            rendition.waitFor(first, rendition.segmentPath(1), 1),
            rendition.waitFor(second, rendition.segmentPath(1), 1),
        ),
        2,
    )
    assert rendition.hardwareFailures == 1
    assert started == ["nvidia", "nvidia"]
