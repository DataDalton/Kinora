"""
A real benchmark run on small generated clips: every planned command runs with this
container's ffmpeg, and the capacity search runs real conversions at once.
"""

import shutil

import pytest

from app.benchmarks import runner
from app.benchmarks.table import formatRun
from app.services import ffmpeg_hardware as fh

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")


@pytest.fixture
def smallClips(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "clipFolder", lambda: str(tmp_path / "clips"))
    small = {name: {**spec, "size": "320x180" if "1080" in name else "640x360"} for name, spec in runner.CLIPS.items()}
    monkeypatch.setattr(runner, "CLIPS", small)


def cpuHardware():
    hw = fh.assumedHardware("cpu")
    hw.encoders = {"libx264", "libx265"}
    return hw


async def test_a_run_measures_every_test_on_the_cpu(smallClips):
    stages = []

    async def progress(text, fraction):
        stages.append((text, fraction))

    result = await runner.runBenchmark(
        cpuHardware(), target="stream", progress=progress, videoSeconds=1, audioSeconds=2, capacity=False
    )
    failures = [test for test in result["tests"] if test["error"]]
    assert failures == []
    assert {test["group"] for test in result["tests"]} == {"decode", "video", "tonemap", "audio"}
    assert all(test["realtime"] > 0 for test in result["tests"])
    assert result["ffmpegVersion"] != "unknown" and result["cpu"]["threads"] >= 1
    assert stages[-1] == ("Finished", 1.0)
    assert "HDR to SDR" in formatRun(result)


async def test_a_second_run_reuses_the_clips(smallClips, tmp_path):
    await runner.prepareClips(cpuHardware(), 1, 2, runner._noProgress)
    made = sorted((tmp_path / "clips").iterdir())
    stamps = [path.stat().st_mtime_ns for path in made]
    await runner.prepareClips(cpuHardware(), 1, 2, runner._noProgress)
    assert [path.stat().st_mtime_ns for path in sorted((tmp_path / "clips").iterdir())] == stamps


async def test_the_capacity_search_runs_conversions_at_once(smallClips, monkeypatch):
    monkeypatch.setattr(runner, "MAX_AUDIO_STREAMS", 4)
    clips = await runner.prepareClips(cpuHardware(), 1, 2, runner._noProgress)
    result = await runner.measureCapacity("audio", cpuHardware(), clips, 2, None, runner._noProgress, 0.0)
    assert result["streams"] == 4 and result["atLeast"]
    assert [trial["streams"] for trial in result["trials"]] == [1, 2, 4]
    assert all(trial["error"] is None and trial["totalSpeed"] >= trial["minSpeed"] for trial in result["trials"])


async def test_the_gpu_scaler_kernels_are_compiled_into_the_kernel_cache(tmp_path, monkeypatch):
    if not await fh.nvidiaPresent():
        pytest.skip("No NVIDIA GPU in this container")
    hw = fh.assumedHardware("nvidia")
    folder = tmp_path / "kernels"
    monkeypatch.setenv("CUDA_CACHE_PATH", str(folder))
    assert await fh.warmGpuKernels(hw)
    # The driver writes an index file on its own. Compiled kernels are far larger than it.
    cachedBytes = sum(path.stat().st_size for path in folder.rglob("*") if path.is_file())
    assert cachedBytes > 100_000, "the warm-up left no compiled kernels in the kernel cache"
