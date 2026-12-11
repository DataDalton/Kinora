"""How commands are rewritten for a worker, and the worker's own helpers."""

import os
import sys

import pytest

from app.services.pool import client, worker


def test_commands_are_rewritten_with_inputs_and_the_output_folder(tmp_path):
    source = tmp_path / "Movie.mkv"
    source.write_bytes(b"x" * 10)
    out = tmp_path / "out"
    out.mkdir()
    prepared = client.prepareArgs(
        ["/usr/local/bin/ffmpeg", "-i", str(source), "-vf", "scale=-2:720", str(out / "sheet%d.webp")], str(out)
    )
    assert prepared.program == "ffmpeg"
    assert prepared.args == ["-i", "{in0}", "-vf", "scale=-2:720", "{out}/sheet%d.webp"]
    info = os.stat(source)
    assert prepared.inputs == [{"path": str(source), "size": 10, "mtimeNs": info.st_mtime_ns}]
    music = client.prepareArgs([sys.executable, "/app/app/services/music_features_worker.py", str(source), "30.0"])
    assert music.program == "musicFeatures" and music.args == ["{in0}", "30.0"]
    with pytest.raises(client.NotRemotable):
        client.prepareArgs(["/bin/sh", "-c", "true"])


def test_output_names_from_a_worker_stay_inside_the_folder():
    assert client.safeOutputName("c3.m4s") == "c3.m4s"
    assert client.safeOutputName("subs/0.vtt") == os.path.normpath("subs/0.vtt")
    for name in ("../escape", "/etc/passwd", "", None, ".", "a\x00b"):
        assert client.safeOutputName(name) is None


def test_the_server_address_is_read_in_every_form():
    assert worker.parseServer("192.168.1.10") == ("192.168.1.10", 8790)
    assert worker.parseServer("kinora.lan:9000") == ("kinora.lan", 9000)
    assert worker.parseServer("https://kinora.lan/transcoding") == ("kinora.lan", 8790)
    assert worker.parseServer("[fd00::5]:8791") == ("fd00::5", 8791)
    with pytest.raises(ValueError):
        worker.parseServer("")


def test_tone_mapping_tables_point_at_the_worker_copy(monkeypatch, tmp_path):
    made = []

    def fakeLut(transfer, method=None):
        made.append((transfer, method))
        return str(tmp_path / f"{transfer}-{method}.cube")

    monkeypatch.setattr(worker.ffmpeg_hardware, "toneMapLutPath", fakeLut)
    args = worker.ensureToneMapTables(
        ["-vf", "scale=1280:-2,lut3d=file=/tmp/kinora-tonemap/tonemap-hlg-mobius-65.cube:interp=tetrahedral", "-y"]
    )
    assert made == [("arib-std-b67", "mobius")]
    assert args[1] == f"scale=1280:-2,lut3d=file={tmp_path / 'arib-std-b67-mobius.cube'}:interp=tetrahedral"
    assert args[2] == "-y"


def test_the_idle_meter_leaves_out_the_worker_own_jobs(monkeypatch):
    meter = worker.IdleMeter()
    totals = iter([(1000, 900), (2000, 1000), (3000, 2000)])
    ticks = iter([0, 800, 800])
    monkeypatch.setattr(worker.IdleMeter, "_cpuTotals", staticmethod(lambda: next(totals)))
    monkeypatch.setattr(worker.IdleMeter, "_processTicks", staticmethod(lambda pids: next(ticks)))
    meter.sample([1])
    meter.sample([1])
    assert meter.samples[-1] == pytest.approx(0.1)
    meter.sample([1])
    assert meter.samples[-1] == pytest.approx(0.0)
    assert meter.idle
