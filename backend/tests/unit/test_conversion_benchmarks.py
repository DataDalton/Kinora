"""Benchmark planning, the capacity search, the result table, the Automatic limit and the hardware helpers they use."""

from array import array
from dataclasses import replace

import pytest

from app.benchmarks import runner, store
from app.benchmarks.table import formatRun
from app.services import ffmpeg_hardware as fh
from app.services.playback import limits

CLIPS = {"hevc1080": "/c/1080.mkv", "hevc4k": "/c/4k.mkv", "hdr4k": "/c/hdr.mkv", "surround": "/c/51.mka"}


def encoderOf(args):
    return args[args.index("-c:v") + 1] if "-c:v" in args else None


def test_a_gpu_run_tests_every_working_encoder_and_both_decoders():
    hw = fh.assumedHardware("nvidia")
    hw.toneMapFilter = "lut3d"
    tests = runner.plannedTests(hw, CLIPS, 10, 60)
    groups = [test["group"] for test in tests]
    assert groups.count("decode") == 4
    encoders = {test["encoder"] for test in tests if test["group"] == "video"}
    assert encoders == {"h264_nvenc", "libx264", "hevc_nvenc", "libx265", "av1_nvenc", "libsvtav1"}
    toneMaps = [test["detail"] for test in tests if test["group"] == "tonemap"]
    assert toneMaps == ["4K HDR10 to 1080p H.264 with lut3d", "4K HDR10 to 1080p H.264 with zscale+tonemap"]
    assert [test["name"] for test in tests if test["group"] == "audio"] == ["AAC stereo", "AAC 5.1", "FLAC 5.1"]
    gpuDecode = next(test for test in tests if test["detail"] == "GPU decoder")
    assert "-hwaccel_output_format" in gpuDecode["args"]
    x264 = next(test for test in tests if test["encoder"] == "libx264" and test["name"] == "H.264 1080p")
    assert "-hwaccel" in x264["args"], "a CPU encoder still gets frames from the GPU decoder"
    for test in tests:
        assert test["args"][-3:] == ["-f", "null", "-"]


def test_a_cpu_run_decodes_on_the_cpu_only():
    tests = runner.plannedTests(fh.assumedHardware("cpu"), CLIPS, 10, 60)
    assert {test["detail"] for test in tests if test["group"] == "decode"} == {"CPU decoder"}
    assert all("-hwaccel" not in test["args"] for test in tests)


def test_capacity_conversions_past_the_gpu_limit_encode_on_the_cpu():
    hw = fh.assumedHardware("nvidia")
    assert encoderOf(runner.capacityCommand("video1080", hw, CLIPS, True, None)) == "h264_nvenc"
    fallback = runner.capacityCommand("video1080", hw, CLIPS, False, 4)
    assert encoderOf(fallback) == "libx264"
    assert fallback[fallback.index("-threads") + 1] == "4"
    hdr = runner.capacityCommand("hdr4k", hw, CLIPS, True, None)
    assert "-color_trc" in hdr
    audio = runner.capacityCommand("audio", hw, CLIPS, False, None)
    assert audio[audio.index("-c:a") + 1] == "aac" and "-vn" in audio


async def test_the_capacity_search_doubles_then_narrows(monkeypatch):
    tried = []

    async def runTrial(kind, streams, hw, clips, seconds, client):
        tried.append(streams)
        speed = 22.0 / streams
        return {"streams": streams, "minSpeed": speed, "totalSpeed": speed * streams, "gpuEncodes": 0, "error": None}

    monkeypatch.setattr(runner, "runTrial", runTrial)

    async def progress(text, fraction):
        return None

    result = await runner.measureCapacity("video1080", fh.assumedHardware("cpu"), CLIPS, 10, None, progress, 0.5)
    assert result["streams"] == 20, "22 over 1.1 times real time"
    assert not result["atLeast"]
    assert tried[:6] == [1, 2, 4, 8, 16, 32]
    assert [trial["streams"] for trial in result["trials"]] == sorted(tried)


async def test_a_kind_that_never_falls_behind_reports_at_least(monkeypatch):
    async def runTrial(kind, streams, hw, clips, seconds, client):
        return {"streams": streams, "minSpeed": 50.0, "totalSpeed": 50.0 * streams, "gpuEncodes": 0, "error": None}

    async def progress(text, fraction):
        return None

    monkeypatch.setattr(runner, "runTrial", runTrial)
    monkeypatch.setattr(runner, "MAX_AUDIO_STREAMS", 8)
    result = await runner.measureCapacity("audio", fh.assumedHardware("cpu"), CLIPS, 60, None, progress, 0.9)
    assert result == {**result, "streams": 8, "atLeast": True}


def test_a_failed_conversion_never_counts_as_sustained():
    assert not runner.sustained({"minSpeed": 9.0, "error": "exit 1"})
    assert not runner.sustained({"minSpeed": 1.0, "error": None})
    assert runner.sustained({"minSpeed": runner.REALTIME_NEEDED, "error": None})


def sampleRun(**extra):
    run = {
        "runId": "r1",
        "target": "stream",
        "host": "box",
        "status": "done",
        "finishedAt": "2026-12-01T10:00:00+00:00",
        "ffmpegVersion": "n9.1",
        "cpu": {"model": "Test CPU", "threads": 8},
        "gpu": None,
        "hardware": fh.assumedHardware("cpu").toDict(),
        "realtimeNeeded": 1.1,
        "tests": [
            runner.testEntry("video", "H.264 1080p", "4K HEVC to 1080p", "libx264", 10, 0, 2.5, ""),
            runner.testEntry("audio", "AAC stereo", "source", "aac", 60, 1, 0.1, "Broken pipe"),
        ],
        "capacity": [
            {
                "kind": "video1080",
                "label": "1080p H.264 from HEVC",
                "streams": 6,
                "atLeast": False,
                "encoder": "libx264",
                "trials": [{"streams": 6, "minSpeed": 1.2, "totalSpeed": 7.4}],
            },
            {
                "kind": "hdr4k",
                "label": "4K HDR to 1080p SDR",
                "streams": 2,
                "atLeast": False,
                "encoder": "libx264",
                "trials": [{"streams": 2, "minSpeed": 1.3, "totalSpeed": 2.7}],
            },
        ],
    }
    run.update(extra)
    return run


def test_test_entries_compute_speed_from_the_wall_time():
    entry = runner.testEntry("video", "H.264 1080p", "x", "libx264", 10, 0, 2.5, "")
    assert entry["fps"] == 96.0 and entry["realtime"] == 4.0 and entry["error"] is None
    failed = runner.testEntry("audio", "AAC", "x", "aac", 60, 1, 0.1, "Broken pipe")
    assert failed["realtime"] is None and failed["error"] == "Broken pipe"


def test_the_table_lists_tests_and_viewers():
    text = formatRun(sampleRun())
    assert "H.264 1080p" in text and "4x" in text
    assert "failed: Broken pipe" in text
    assert "1080p H.264 from HEVC" in text and "6: 1.2x, 7.4x" in text


def test_automatic_limit_comes_from_the_newest_stream_run():
    history = [
        sampleRun(runId="t", target="transcode"),
        sampleRun(runId="failed", status="failed"),
        sampleRun(runId="new"),
        sampleRun(runId="old", capacity=[{"kind": "video1080", "streams": 1}]),
    ]
    run = store.latestCapacity(history)
    assert run["runId"] == "new"
    limit = limits.automaticLimit("auto", run)
    assert limit.streams == 6 and limit.weights["hdr"] == 3.0 and limit.benchmarkRunId == "new"
    assert limits.conversionLoad(["video", "hdr"], limit.weights) == 4.0
    assert limits.automaticLimit("auto", None).streams == limits.DEFAULT_MAX_CONVERSIONS


def test_conversion_kinds_and_setting_values():
    assert limits.conversionKind({"toneMap": True}) == "hdr"
    assert limits.conversionKind({"toneMap": False}) == "video"
    assert limits.validateMaxConversions(" Auto ") == "auto"
    assert limits.validateMaxConversions("007") == "7"
    for bad in ("-1", "two", "1.5", ""):
        with pytest.raises(ValueError):
            limits.validateMaxConversions(bad)


# Hardware helpers


def test_vulkan_listing_tells_a_gpu_from_software():
    output = "\n".join(
        [
            "[Vulkan @ 0x5a] GPU listing:",
            "[Vulkan @ 0x5a]     0: llvmpipe (LLVM 19.1.7, 256 bits) (software) (0x0)",
            "[Vulkan @ 0x5a]     1: NVIDIA GeForce RTX 4090 (discrete) (0x2684)",
            "[Vulkan @ 0x5a] Device 0 selected: llvmpipe (LLVM 19.1.7, 256 bits) (software) (0x0)",
        ]
    )
    devices = fh.parseVulkanDevices(output)
    assert [(device.name, device.software) for device in devices] == [
        ("llvmpipe (LLVM 19.1.7, 256 bits)", True),
        ("NVIDIA GeForce RTX 4090", False),
    ]
    assert fh.vulkanNote(devices, "nvidia", "windows") is None


def test_software_vulkan_keeps_libplacebo_out_with_a_plain_reason():
    software = [fh.VulkanDevice("llvmpipe (LLVM 19.1.7, 256 bits)", "software")]
    docker = fh.vulkanNote(software, "nvidia", "windows")
    assert "Docker Desktop on Windows" in docker and "lookup table" in docker
    linux = fh.vulkanNote(software, "amd", None)
    assert "(llvmpipe)" in linux and "LLVM" not in linux
    assert "graphics capability" in fh.vulkanNote([], "nvidia", None)


def test_nvenc_uses_the_fast_preset_and_threads_cap_cpu_work():
    hw = fh.assumedHardware("nvidia")
    args = fh.buildVideoArgs(
        hw,
        sourceCodec="hevc",
        sourceHdrType="SDR",
        sourcePixFmt="yuv420p",
        targetCodec="h264",
        targetHeight=1080,
        targetBitrate=8_000_000,
        toneMap=False,
        keyframeSeconds=6,
        threads=3,
    )
    assert args.encoderArgs[args.encoderArgs.index("-preset") + 1] == fh.NVENC_PRESET
    assert args.inputArgs[:4] == ["-threads", "3", "-filter_threads", "3"]
    assert "-threads" not in args.encoderArgs, "NVENC has no encoder threads to cap"
    cpu = fh.buildVideoArgs(
        fh.withoutGpuEncoders(hw),
        sourceCodec="hevc",
        sourceHdrType="SDR",
        sourcePixFmt="yuv420p",
        targetCodec="h264",
        targetHeight=1080,
        targetBitrate=8_000_000,
        toneMap=False,
        keyframeSeconds=6,
        threads=3,
    )
    assert cpu.encoderArgs[cpu.encoderArgs.index("-threads") + 1] == "3"
    assert cpu.encoderArgs[cpu.encoderArgs.index("-c:v") + 1] == "libx264"
    assert "-hwaccel" in cpu.inputArgs, "the GPU still decodes past the encoder limit"


def test_the_session_limit_survives_the_cache_round_trip():
    info = replace(fh.assumedHardware("nvidia"), encoderSessionLimit=12)
    assert fh.HardwareInfo.fromDict(info.toDict()).encoderSessionLimit == 12


def test_the_lookup_table_grid_round_trips_through_a_cube_file():
    grid = fh.lutGrid(3)
    values = array("H")
    values.frombytes(grid)
    assert len(values) == 3 * 27
    assert list(values[:9]) == [0, 0, 0, 32768, 0, 0, 65535, 0, 0], "red changes fastest"
    text = fh.cubeText(3, grid)
    lines = text.splitlines()
    assert lines[0] == "LUT_3D_SIZE 3" and len(lines) == 28
    assert lines[2] == "0.500008 0.000000 0.000000"
    with pytest.raises(ValueError):
        fh.cubeText(4, grid)


def test_lut_tone_mapping_reads_the_table_for_the_source_transfer(tmp_path, monkeypatch):
    monkeypatch.setenv("KINORA_TONEMAP_DIR", str(tmp_path))
    monkeypatch.setattr(fh, "writeToneMapLut", lambda path, transfer, **_: open(path, "w").write(transfer))
    hw = fh.assumedHardware("cpu")
    for hdrType, name in (("HDR10", "pq"), ("HLG", "hlg")):
        args = fh.buildVideoArgs(
            hw,
            sourceCodec="hevc",
            sourceHdrType=hdrType,
            sourcePixFmt="yuv420p10le",
            targetCodec="h264",
            targetHeight=None,
            targetBitrate=4_000_000,
            toneMap=True,
            keyframeSeconds=6,
        )
        chain = args.filterArgs[1].split(",")
        lut = next(item for item in chain if item.startswith("lut3d="))
        assert f"tonemap-{name}-{fh.TONE_MAP_LUT_SIZE}.cube" in lut
        assert chain[-1] == "format=yuv420p"
        assert (tmp_path / f"tonemap-{name}-{fh.TONE_MAP_LUT_SIZE}.cube").exists()


def _sessionCount(args):
    return sum(1 for arg in args if arg == "-map")


async def test_the_session_limit_is_the_most_sessions_that_open_together(monkeypatch):
    counts = []

    async def run(args, timeout=0):
        count = _sessionCount(args)
        counts.append(count)
        return (0 if count <= 12 else 187), ""

    monkeypatch.setattr(fh, "_run", run)
    assert await fh.encoderSessionLimit("h264_nvenc", activeElsewhere=2) == 14
    assert 12 in counts and 13 in counts
    assert len(counts) <= fh.SESSION_TEST_RUNS


async def test_all_test_sessions_open_in_one_process(monkeypatch):
    commands = []

    async def run(args, timeout=0):
        commands.append(args)
        return 0, ""

    monkeypatch.setattr(fh, "_run", run)
    await fh.encoderSessionLimit("h264_nvenc")
    command = commands[-1]
    count = _sessionCount(command)
    assert f"split={count}" in command[command.index("-filter_complex") + 1]
    assert command.count("h264_nvenc") == count
    assert command.index("-t") < command.index("-i")


async def test_no_session_limit_when_every_count_or_none_opens(monkeypatch):
    async def allOpen(args, timeout=0):
        return 0, ""

    monkeypatch.setattr(fh, "_run", allOpen)
    assert await fh.encoderSessionLimit("h264_nvenc") is None

    async def noneOpen(args, timeout=0):
        return 187, ""

    monkeypatch.setattr(fh, "_run", noneOpen)
    assert await fh.encoderSessionLimit("h264_nvenc") is None


async def test_the_session_limit_test_waits_for_another_container(monkeypatch):
    class LockClient:
        def __init__(self):
            self.values = {fh.SESSION_TEST_LOCK: "other"}
            self.tries = 0

        async def set(self, key, value, nx=False, ex=None):
            self.tries += 1
            if self.tries == 3:
                self.values.pop(key, None)
            if nx and key in self.values:
                return False
            self.values[key] = value
            return True

        async def get(self, key):
            return self.values.get(key)

        async def delete(self, key):
            self.values.pop(key, None)

        async def zcount(self, *args):
            return 0

    async def limit(encoder, activeElsewhere=0):
        return 12

    async def noWait(seconds):
        return None

    client = LockClient()
    monkeypatch.setattr(fh, "encoderSessionLimit", limit)
    monkeypatch.setattr(fh.asyncio, "sleep", noWait)
    assert await fh.measuredSessionLimit("h264_nvenc", client) == 12
    assert client.tries == 3 and fh.SESSION_TEST_LOCK not in client.values


def test_the_hdr_clip_carries_hdr10_mastering_metadata():
    for hw in (fh.assumedHardware("nvidia"), fh.assumedHardware("intel")):
        command = runner.clipCommand("hdr4k", "/tmp/clip.mkv", 2, hw)
        assert command[command.index("-c:v") + 1] == "libx265"
        assert "master-display=" in command[command.index("-x265-params") + 1]


def test_clips_of_an_earlier_version_are_removed(tmp_path):
    old = tmp_path / f"hdr4k-10s-v{runner.CLIP_VERSION - 1}.mkv"
    current = tmp_path / f"hdr4k-10s-v{runner.CLIP_VERSION}.mkv"
    unrelated = tmp_path / "notes.txt"
    for path in (old, current, unrelated):
        path.write_text("x")
    runner.removeOldClips(str(tmp_path))
    assert not old.exists()
    assert current.exists() and unrelated.exists()
