"""A run that starts mid-file copies audio from the segment start on, checked with ffmpeg on generated media."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app.services.ffmpeg_hardware import HardwareInfo
from app.services.playback import segments
from app.stream import commands

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="ffmpeg is not installed"
)

# Dolby Digital frames hold this many samples.
AC3_FRAME_SAMPLES = 1536
SAMPLE_RATE = 48000
DURATION = 16.0


@pytest.fixture(scope="module")
def source(tmp_path_factory) -> Path:
    """H.264 with B-frames and a keyframe every two seconds, plus Dolby Digital audio."""
    path = tmp_path_factory.mktemp("copySeek") / "source.mkv"
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x240:rate=24",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate={SAMPLE_RATE}",
            "-t",
            str(DURATION),
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-g",
            "48",
            "-keyint_min",
            "48",
            "-sc_threshold",
            "0",
            "-bf",
            "2",
            "-c:a",
            "ac3",
            str(path),
        ],
        check=True,
        timeout=120,
    )
    return path


def _keyframes(path: Path) -> list[float]:
    output = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-skip_frame",
            "nokey",
            "-show_entries",
            "frame=pts_time",
            "-of",
            "csv=p=0",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [float(value) for value in output.split() if value]


def _firstPts(folder: Path) -> dict[int, float]:
    """The first packet time of each stream in the run's first chunk."""
    merged = folder / "first.mp4"
    merged.write_bytes((folder / commands.INIT_NAME).read_bytes() + (folder / "c0.m4s").read_bytes())
    output = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "packet=stream_index,pts_time", "-of", "json", str(merged)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    first: dict[int, float] = {}
    for packet in json.loads(output)["packets"]:
        first.setdefault(packet["stream_index"], float(packet["pts_time"]))
    return first


def _record(source: Path, videoAction: str) -> dict:
    starts = (
        segments.convertedSegmentStarts(DURATION)
        if videoAction == "convert"
        else segments.keyframeSegmentStarts(_keyframes(source), DURATION)
    )
    return {
        "path": str(source),
        "segmentStarts": starts,
        "video": {"index": 0, "codec": "h264", "pixFmt": "yuv420p", "hdrType": "SDR"},
        "audioIndex": 1,
        "decision": {
            "videoAction": videoAction,
            "audioAction": "copy",
            "videoCodec": "h264",
            "targetHeight": 180,
            "targetBitrate": 500_000,
        },
    }


@pytest.mark.parametrize("videoAction", ["copy", "convert"])
def test_a_mid_file_run_starts_copied_audio_at_the_segment(tmp_path, source, videoAction):
    record = _record(source, videoAction)
    segment = len(record["segmentStarts"]) - 2
    hardware = HardwareInfo(kind="cpu", encoders={"libx264"}, decoders={"h264"})
    command = commands.buildHlsCommand(record, hardware, segment)
    subprocess.run(command.args, cwd=tmp_path, check=True, timeout=120)

    first = _firstPts(tmp_path)
    frameSeconds = AC3_FRAME_SAMPLES / SAMPLE_RATE
    assert command.startTime > 0
    assert first[0] == pytest.approx(command.startTime, abs=1e-3)
    assert command.startTime - 1e-3 <= first[1] < command.startTime + frameSeconds
