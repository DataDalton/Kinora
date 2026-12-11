"""
The process layout of the background and web services. The Celery pool grows only for tasks
that wait and shrinks after it stops being full, beat loads no task modules, and the web
server's worker count comes from BACKEND_WORKERS.
"""

import importlib.util
import pathlib
import subprocess
import sys
import weakref

import pytest
from celery.worker import autoscale as celeryAutoscale
from celery.worker import state

from app.tasks import autoscale


class FakePool:
    def __init__(self, processes):
        self.num_processes = processes

    def grow(self, n):
        self.num_processes += n

    def shrink(self, n):
        self.num_processes -= n

    def maintain_pool(self):
        pass


class FakeRequest:
    def __init__(self, requestId, started=False):
        self.id = requestId
        self.time_start = 1.0 if started else None


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(autoscale, "monotonic", clock)
    monkeypatch.setattr(celeryAutoscale, "monotonic", clock)
    return clock


@pytest.fixture
def requests(monkeypatch):
    """The worker's reserved and active request sets, emptied for the test. Holds the requests alive."""
    reserved, active = weakref.WeakSet(), weakref.WeakSet()
    monkeypatch.setattr(state, "reserved_requests", reserved)
    monkeypatch.setattr(state, "active_requests", active)
    held = []

    def add(requestId, started=False):
        request = FakeRequest(requestId, started)
        held.append(request)
        reserved.add(request)
        if started:
            active.add(request)
        return request

    def finish(request):
        reserved.discard(request)
        active.discard(request)
        held.remove(request)

    add.finish = finish
    return add


def makeScaler(processes=2, maximum=8, minimum=2):
    return autoscale.WaitingWorkAutoscaler(FakePool(processes), maximum, minimum)


def test_the_event_loop_checks_the_pool_every_second():
    assert makeScaler().keepalive == autoscale.CHECK_SECONDS


def test_a_burst_the_running_processes_clear_adds_no_process(clock, requests):
    scaler = makeScaler()
    burst = [requests(f"tick-{n}") for n in range(10)]
    scaler.maybe_scale()
    assert scaler.processes == 2
    for request in burst:
        requests.finish(request)
    clock.now += 5
    scaler.maybe_scale()
    assert scaler.processes == 2


def test_tasks_left_waiting_grow_the_pool(clock, requests):
    scaler = makeScaler()
    requests("scan", started=True)
    requests("search", started=True)
    requests("import")
    requests("refresh")
    scaler.maybe_scale()
    assert scaler.processes == 2
    clock.now += autoscale.GROW_AFTER_SECONDS
    scaler.maybe_scale()
    assert scaler.processes == 4


def test_growth_stops_at_the_maximum(clock, requests):
    scaler = makeScaler(maximum=3)
    for n in range(6):
        requests(f"task-{n}", started=n < 2)
    scaler.maybe_scale()
    clock.now += autoscale.GROW_AFTER_SECONDS
    scaler.maybe_scale()
    assert scaler.processes == 3


def test_the_pool_shrinks_only_after_it_stopped_being_full(clock, requests):
    scaler = makeScaler(processes=2)
    running = [requests(f"long-{n}", started=True) for n in range(4)]
    scaler.maybe_scale()
    assert scaler.processes == 4
    for request in running:
        requests.finish(request)
    clock.now += autoscale.SHRINK_AFTER_SECONDS - 1
    scaler.maybe_scale()
    assert scaler.processes == 4
    clock.now += 2
    scaler.maybe_scale()
    assert scaler.processes == 2


def test_periodic_bursts_do_not_hold_off_shrinking(clock, requests):
    scaler = makeScaler(processes=2)
    running = [requests(f"long-{n}", started=True) for n in range(4)]
    scaler.maybe_scale()
    for request in running:
        requests.finish(request)
    for _ in range(int(autoscale.SHRINK_AFTER_SECONDS // 30) + 2):
        clock.now += 30
        tick = requests("tick", started=True)
        scaler.maybe_scale()
        requests.finish(tick)
    assert scaler.processes == 2


def test_the_pool_never_shrinks_below_the_minimum(clock, requests):
    scaler = makeScaler(processes=2, minimum=2)
    clock.now += autoscale.SHRINK_AFTER_SECONDS * 2
    scaler.maybe_scale()
    assert scaler.processes == 2


def test_the_worker_uses_the_waiting_work_autoscaler():
    from app.tasks.celery_app import celery_app

    assert celery_app.conf.worker_autoscaler == "app.tasks.autoscale:WaitingWorkAutoscaler"


def test_the_worker_freezes_its_objects_before_the_pool_forks(monkeypatch):
    import gc

    # app.tasks exports the Celery app under the module's own name, so import the module by path.
    module = importlib.import_module("app.tasks.celery_app")
    calls = []
    monkeypatch.setattr(gc, "collect", lambda: calls.append("collect"))
    monkeypatch.setattr(gc, "freeze", lambda: calls.append("freeze"))
    module.freezeBeforeFork()
    assert calls == ["collect", "freeze"]


def test_beat_loads_no_task_modules_and_keeps_the_schedule():
    """In its own interpreter, since clearing the include list changes the app the worker tests share."""
    script = "\n".join(
        [
            "import sys",
            "from app.tasks import beat",
            "from app.tasks.jobs import beatSchedule",
            "assert beat.celery_app.conf.include == []",
            "assert beat.celery_app.conf.beat_schedule == beatSchedule()",
            "beat.celery_app.loader.import_default_modules()",
            "kept = ('app.tasks.beat', 'app.tasks.celery_app', 'app.tasks.jobs')",
            "loaded = sorted(n for n in sys.modules if n.startswith('app.tasks.') and n not in kept)",
            "assert loaded == [], loaded",
        ]
    )
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr[-2000:]


def loadStartScript():
    path = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "start.py"
    spec = importlib.util.spec_from_file_location("kinoraStartScript", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_web_server_takes_its_worker_count_from_the_environment():
    start = loadStartScript()
    arguments = ["--interface", "asgi", "app.main:app"]
    assert start.granianArguments(arguments, {"BACKEND_WORKERS": "3"})[:3] == ["granian", "--workers", "3"]
    assert start.granianArguments(arguments, {})[:3] == ["granian", "--workers", "2"]


def test_a_worker_count_in_the_arguments_wins():
    start = loadStartScript()
    arguments = ["--workers", "1", "app.main:app"]
    assert start.granianArguments(arguments, {"BACKEND_WORKERS": "3"}) == ["granian", "--workers", "1", "app.main:app"]
