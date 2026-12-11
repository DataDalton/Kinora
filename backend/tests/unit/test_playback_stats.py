"""The stats overlay's session details and the encoder entry the stream service stores."""

import json

import pytest

from app.services.playback import records
from app.services.playback import stats


class FakeClient:
    """The Dragonfly calls the encoder entry makes, on a dict."""

    def __init__(self):
        self.values = {}
        self.expiries = {}

    async def set(self, key, value, ex=None):
        self.values[key] = value
        self.expiries[key] = ex

    async def get(self, key):
        return self.values.get(key)


def converted(**decision):
    return {
        "playSessionId": "abc",
        "method": "transcode",
        "streamType": "hls",
        "container": "matroska,webm",
        "bitRate": 24_000_000,
        "video": {
            "codec": "hevc",
            "profile": "Main 10",
            "width": 3840,
            "height": 2160,
            "fps": 23.976,
            "pixFmt": "yuv420p10le",
            "hdrType": "HDR10",
        },
        "decision": {
            "videoAction": "convert",
            "videoCodec": "h264",
            "targetHeight": 1080,
            "targetBitrate": 8_000_000,
            "toneMap": True,
            "audioAction": "convert",
            "audioCodec": "aac",
            "audioChannels": 2,
            **decision,
        },
    }


def test_encoder_entry_names_the_gpu_kind():
    assert stats.encoderEntry(stats.ENCODE_GPU, "nvidia") == {
        "location": "gpu",
        "hardware": "nvidia",
        "worker": None,
    }


def test_encoder_entry_on_the_cpu_ignores_the_gpu_kind():
    entry = stats.encoderEntry(stats.ENCODE_CPU, "nvidia")
    assert entry["hardware"] == "cpu"
    assert stats.encoderLabel(entry) == "CPU"


def test_remote_encoder_names_the_worker():
    entry = stats.encoderEntry(stats.ENCODE_REMOTE, "intel", "den-pc")
    assert entry["worker"] == "den-pc"
    assert stats.encoderLabel(entry) == "Intel Quick Sync on den-pc"


def test_remote_encoder_without_a_name():
    entry = stats.encoderEntry(stats.ENCODE_REMOTE, None, "")
    assert stats.encoderLabel(entry) == "On a pool worker"


def test_session_stats_of_a_conversion():
    result = stats.sessionStats(converted(), stats.encoderEntry(stats.ENCODE_GPU, "nvidia"))
    assert result["container"] == "matroska,webm"
    assert result["sourceBitrate"] == 24_000_000
    assert result["video"]["profile"] == "Main 10"
    assert result["video"]["fps"] == 23.976
    assert result["output"]["videoCodec"] == "h264"
    assert result["output"]["height"] == 1080
    assert result["output"]["toneMap"] is True
    assert result["encoder"]["label"] == "NVIDIA NVENC"


def test_session_stats_without_a_video_conversion_name_no_encoder():
    result = stats.sessionStats(
        converted(videoAction="copy", videoCodec=None, toneMap=False),
        stats.encoderEntry(stats.ENCODE_CPU, "cpu"),
    )
    assert result["encoder"] is None
    assert result["output"]["videoAction"] == "copy"


def test_session_stats_of_an_older_record():
    result = stats.sessionStats({"playSessionId": "old", "method": "direct", "streamType": "file"}, None)
    assert result["video"] is None
    assert result["container"] is None
    assert result["encoder"] is None
    assert result["output"]["toneMap"] is False


@pytest.mark.asyncio
async def test_encoder_entry_round_trip():
    client = FakeClient()
    entry = stats.encoderEntry(stats.ENCODE_REMOTE, "nvidia", "den-pc")
    await records.saveEncoder(client, "abc", entry)
    assert client.expiries[records.encoderKey("abc")] == records.SESSION_TTL_SECONDS
    assert await records.loadEncoder(client, "abc") == entry
    client.values[records.encoderKey("bad")] = "not json"
    assert await records.loadEncoder(client, "bad") is None
    assert await records.loadEncoder(client, "missing") is None
    assert json.loads(client.values[records.encoderKey("abc")])["worker"] == "den-pc"
