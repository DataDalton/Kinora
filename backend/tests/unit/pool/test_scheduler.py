"""Which machine of the compute pool takes a job."""

from app.services.pool import scheduler
from app.services.pool.scheduler import Machine


def bench(gpuH264=0.0, cpuH264=0.0, gpuHevc=0.0, decode=0.0):
    return {
        "video": {"h264": {"gpu": gpuH264, "cpu": cpuH264}, "hevc": {"gpu": gpuHevc}, "av1": {}},
        "decodeFps": decode,
    }


SERVER = Machine(None, "Main server", bench(cpuH264=100, decode=300))


def test_a_faster_gpu_worker_takes_video_jobs():
    worker = Machine(1, "Desktop", bench(gpuH264=600, cpuH264=150, gpuHevc=500, decode=900))
    assert scheduler.choose([SERVER, worker], scheduler.KIND_LIVE, "h264") is worker
    assert scheduler.choose([SERVER, worker], scheduler.KIND_LIVE, "hevc") is worker


def test_the_main_server_keeps_jobs_without_a_clear_advantage_or_benchmark():
    close = Machine(1, "Laptop", bench(cpuH264=110, decode=310))
    assert scheduler.choose([SERVER, close], scheduler.KIND_LIVE, "h264") is None
    assert scheduler.choose([SERVER, close], scheduler.KIND_ANALYSIS) is None
    unmeasured = Machine(2, "New", None)
    assert scheduler.choose([SERVER, unmeasured], scheduler.KIND_LIVE, "h264") is None
    noServerBench = Machine(None, "Main server", None)
    fast = Machine(3, "Fast", bench(gpuH264=900))
    assert scheduler.choose([noServerBench, fast], scheduler.KIND_LIVE, "h264") is None


def test_gpu_kinds_prefer_gpu_machines_and_cpu_only_workers_skip_hevc():
    cpuBeast = Machine(1, "Threadripper", bench(cpuH264=400, decode=2000))
    gpu = Machine(2, "Gaming PC", bench(gpuH264=300, gpuHevc=280, decode=500))
    assert scheduler.choose([SERVER, cpuBeast, gpu], scheduler.KIND_NIGHT_PREP, "h264") is gpu
    assert scheduler.choose([SERVER, cpuBeast], scheduler.KIND_LIVE, "hevc") is None
    assert scheduler.choose([SERVER, cpuBeast, gpu], scheduler.KIND_ANALYSIS) is cpuBeast
    gpuServer = Machine(None, "Main server", bench(gpuH264=500, cpuH264=100))
    assert scheduler.choose([gpuServer, cpuBeast], scheduler.KIND_LIVE, "h264") is None


def test_load_unavailability_and_room():
    worker = Machine(1, "Desktop", bench(gpuH264=600, decode=900))
    assert scheduler.choose([SERVER, worker], scheduler.KIND_LIVE, "h264") is worker
    busy = Machine(1, "Desktop", bench(cpuH264=150, decode=900), load=3)
    assert scheduler.choose([SERVER, busy], scheduler.KIND_LIVE, "h264") is None
    off = Machine(1, "Desktop", bench(gpuH264=600), available=False)
    assert scheduler.choose([SERVER, off], scheduler.KIND_LIVE, "h264") is None
    assert scheduler.hasRoom([SERVER, worker]) and not scheduler.hasRoom([SERVER, off])
    loaded = Machine(1, "Desktop", bench(gpuH264=600), load=1)
    assert not scheduler.hasRoom([SERVER, loaded])
