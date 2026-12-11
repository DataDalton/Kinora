"""
The native AAC encoder on the speech-like clip of the subtitle tests.

A stall of ffmpeg's AAC encoder was reported on this exact input: 16 kHz mono speech from
subtitleMedia.speechClip muxed with a lavfi testsrc2 video, limited with -t, written to
MKV. This runs that command with -c:a aac, and the 48 kHz stereo AAC the player's audio
conversion writes from it, under a timeout, so a stall fails the test instead of hanging.
"""

import shutil
import subprocess

import pytest

from app.stream.commands import audioArgs
from tests.integration.api.subtitleMedia import speechClip, speechCues

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")

ENCODE_TIMEOUT_SECONDS = 60


def encode(*args):
    return subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-y", *args],
        capture_output=True,
        timeout=ENCODE_TIMEOUT_SECONDS,
    )


def duration(path):
    output = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return float(output.strip())


def test_the_speech_clip_encodes_to_aac(tmp_path):
    cues = speechCues()
    wavPath = tmp_path / "speech.wav"
    speechClip(str(tmp_path / "speech.mkv"), str(wavPath), cues)
    output = tmp_path / "aac.mkv"
    result = encode(
        "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=10", "-i", str(wavPath), "-t", "60",
        "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(output),
    )  # fmt: skip
    assert result.returncode == 0, result.stderr.decode()
    assert abs(duration(output) - 60) < 0.5

    converted = tmp_path / "converted.mp4"
    decision = {"audioAction": "convert", "audioCodec": "aac", "audioChannels": 2, "audioBitrate": 192000}
    result = encode("-i", str(output), "-map", "0:a:0", *audioArgs(decision), str(converted))
    assert result.returncode == 0, result.stderr.decode()
    assert abs(duration(converted) - 60) < 0.5
