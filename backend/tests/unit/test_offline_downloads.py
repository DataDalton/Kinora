"""
Device download planning, licences and the stream worker's room rule: qualities and their
sizes, rendition keys, the conversion command, progress lines, licence and download token
checks, and prepare requests waiting while live conversions fill the room.
"""

import json
import time

import pytest

from app.core import stream_tokens
from app.core.stream_tokens import StreamTokenError, signStreamTokenUntil, verifyStreamToken
from app.services.ffmpeg_hardware import HardwareInfo
from app.services.offline import licences, plan
from app.stream.offline import OfflineWorker

VIDEO = {"index": 0, "codec": "hevc", "width": 3840, "height": 2160, "pixFmt": "yuv420p10le", "hdrType": "HDR10"}
CPU = HardwareInfo(
    kind="cpu",
    encoders={"libx264"},
    decoders={"hevc", "h264"},
    filters={"scale", "format", "zscale", "tonemap"},
    toneMapFilter="zscale+tonemap",
)
DOWNLOAD = {
    "id": 5,
    "user_id": 3,
    "profile_id": 9,
    "user_session_id": "6f1c1d36-55a8-4f43-9c43-5d0f6b2bb1f7",
    "media_file_id": 44,
    "media_type": "episode",
    "media_id": 120,
}


@pytest.fixture(autouse=True)
def secretsDir(tmp_path, monkeypatch):
    monkeypatch.setenv("KINORA_SECRETS_DIR", str(tmp_path))
    stream_tokens._cachedKey.clear()
    yield tmp_path
    stream_tokens._cachedKey.clear()


def test_converted_qualities_never_upscale_and_shrink_in_order():
    high = plan.outputFor(plan.QUALITY_1080, False, VIDEO, 1)
    middle = plan.outputFor(plan.QUALITY_720, False, VIDEO, 1)
    saver = plan.outputFor(plan.QUALITY_SAVER, False, VIDEO, 1)
    assert (high.targetHeight, middle.targetHeight, saver.targetHeight) == (1080, 720, 480)
    assert high.targetBitrate > middle.targetBitrate > saver.targetBitrate
    assert saver.audioBitrate < middle.audioBitrate
    small = plan.outputFor(plan.QUALITY_1080, False, {**VIDEO, "width": 640, "height": 360}, 1)
    assert small.targetHeight == 360
    original = plan.outputFor(plan.QUALITY_ORIGINAL, False, VIDEO, 1)
    assert not original.converted and original.targetHeight is None


def test_music_takes_original_or_aac_only():
    assert plan.outputFor(plan.QUALITY_AUDIO, True, None, 0).kind == plan.KIND_AUDIO
    with pytest.raises(ValueError):
        plan.outputFor(plan.QUALITY_720, True, None, 0)
    with pytest.raises(ValueError):
        plan.outputFor(plan.QUALITY_AUDIO, False, VIDEO, 0)


def test_estimated_sizes_come_from_bitrates_or_the_file():
    middle = plan.outputFor(plan.QUALITY_720, False, VIDEO, 1)
    assert plan.estimatedBytes(middle, 10**9, 100) == (middle.targetBitrate + middle.audioBitrate) * 100 // 8
    assert plan.estimatedBytes(plan.outputFor(plan.QUALITY_ORIGINAL, False, VIDEO, 1), 12345, 100) == 12345
    assert plan.estimatedBytes(middle, None, None) is None


def test_rendition_keys_change_with_the_file_and_the_output():
    middle = plan.outputFor(plan.QUALITY_720, False, VIDEO, 1)
    key = plan.renditionKey(1, 100, 5, middle, [10000, 3])
    assert key == plan.renditionKey(1, 100, 5, middle, [3, 10000])
    assert key != plan.renditionKey(1, 100, 6, middle, [3, 10000])
    assert key != plan.renditionKey(1, 100, 5, plan.outputFor(plan.QUALITY_SAVER, False, VIDEO, 1), [3, 10000])
    assert key != plan.renditionKey(1, 100, 5, plan.outputFor(plan.QUALITY_720, False, VIDEO, 2), [3, 10000])
    assert key.isalnum() and len(key) == 32


def test_the_conversion_writes_sdr_h264_with_the_index_first():
    request = {
        "path": "/media/show.mkv",
        "kind": plan.KIND_VIDEO,
        "video": VIDEO,
        "audioIndex": 2,
        "targetHeight": 720,
        "targetBitrate": 3_000_000,
        "audioBitrate": 160_000,
    }
    args = plan.buildConvertCommand(request, CPU, "/out/media.mp4", sourceHdrType="HDR10")
    text = " ".join(args)
    assert "-c:v libx264" in text and "-c:a aac" in text and "-b:a 160000" in text
    assert "-map 0:0" in text and "-map 0:2" in text
    assert "+faststart" in text and "-progress pipe:1" in text and args[-1] == "/out/media.mp4"
    assert "bt709" in text
    music = plan.buildConvertCommand(
        {"path": "/music/a.flac", "kind": plan.KIND_AUDIO, "audioIndex": None, "audioBitrate": 256_000},
        CPU,
        "/out/media.m4a",
    )
    assert "-vn" in music and "0:a:0" in music and "libx264" not in music


def test_progress_lines_give_the_newest_output_time():
    lines = ["frame=10", "out_time_us=1500000", "progress=continue", "out_time_us=2500000", "progress=continue"]
    assert plan.parseProgress(lines) == 2.5
    assert plan.parseProgress(["progress=continue"]) is None
    assert plan.parseProgress(["out_time_us=-50"]) == 0.0


def test_licences_carry_the_binding_and_renew_after_expiry():
    token = licences.signLicence(DOWNLOAD)
    claims = licences.readLicence(token)
    assert (claims["u"], claims["p"], claims["s"], claims["d"], claims["f"]) == (
        3,
        9,
        DOWNLOAD["user_session_id"],
        5,
        44,
    )
    assert claims["refreshAfter"] < claims["exp"]
    expired = licences.signLicence(DOWNLOAD, now=time.time() - licences.LICENCE_SECONDS - 60)
    with pytest.raises(StreamTokenError):
        verifyStreamToken(expired)
    assert licences.readLicence(expired)["d"] == 5
    with pytest.raises(licences.LicenceError):
        licences.readLicence(expired[:-2] + "xx")
    with pytest.raises(licences.LicenceError):
        licences.readLicence(licences.signDownloadToken(DOWNLOAD))


def test_download_tokens_name_one_download_and_expire():
    token = licences.signDownloadToken(DOWNLOAD)
    assert licences.readDownloadToken(token, 5)["s"] == DOWNLOAD["user_session_id"]
    with pytest.raises(licences.LicenceError):
        licences.readDownloadToken(token, 6)
    with pytest.raises(licences.LicenceError):
        licences.readDownloadToken(licences.signLicence(DOWNLOAD), 5)
    stale = signStreamTokenUntil({"kind": licences.DOWNLOAD_KIND, "d": 5}, int(time.time()) - 1)
    with pytest.raises(licences.LicenceError):
        licences.readDownloadToken(stale, 5)


class FakeRendition:
    def __init__(self, converting: bool, sessions: int):
        self.converting = converting
        self.sessions = set(range(sessions))


class FakeService:
    def __init__(self, cacheDir: str, client):
        self.cacheDir = cacheDir
        self.renditions = {}
        self._client = client

    async def optionalClient(self):
        return self._client


class FakeClient:
    def __init__(self):
        self.lists = {}
        self.hashes = {}

    async def lindex(self, key, index):
        items = self.lists.get(key) or []
        return items[index] if items else None

    async def lpop(self, key):
        items = self.lists.get(key) or []
        return items.pop(0) if items else None

    async def hset(self, key, field, value):
        self.hashes.setdefault(key, {})[field] = value


async def test_a_prepare_request_waits_while_live_conversions_fill_the_room(tmp_path):
    client = FakeClient()
    service = FakeService(str(tmp_path), client)
    worker = OfflineWorker(service)
    request = {
        "type": plan.REQUEST_PREPARE,
        "key": "abc",
        "requestId": "r1",
        "path": str(tmp_path / "missing.mkv"),
        "pauseAtConversions": 1,
    }
    client.lists[plan.QUEUE_KEY] = [json.dumps(request)]
    service.renditions = {"one": FakeRendition(True, 1)}
    assert await worker.takeOne() is None
    assert len(client.lists[plan.QUEUE_KEY]) == 1
    assert json.loads(client.hashes[plan.PROGRESS_KEY]["abc"])["requestId"] == "r1"
    service.renditions = {"one": FakeRendition(False, 1), "two": FakeRendition(True, 0)}
    outcome = await worker.takeOne()
    assert outcome["status"] == "failed" and "no longer exists" in outcome["error"]
    assert client.lists[plan.QUEUE_KEY] == []
    assert json.loads(client.hashes[plan.RESULTS_KEY]["abc"])["requestId"] == "r1"


async def test_remove_and_prune_requests_clear_folders(tmp_path):
    client = FakeClient()
    worker = OfflineWorker(FakeService(str(tmp_path), client))
    for name in ("keep", "drop", "other", "half.1234.tmp"):
        (tmp_path / plan.FOLDER / name).mkdir(parents=True)
    client.lists[plan.QUEUE_KEY] = [json.dumps({"type": plan.REQUEST_REMOVE, "keys": ["drop", "../keep"]})]
    await worker.takeOne()
    assert sorted(p.name for p in (tmp_path / plan.FOLDER).iterdir()) == ["half.1234.tmp", "keep", "other"]
    worker.clearTemporary()
    client.lists[plan.QUEUE_KEY] = [json.dumps({"type": plan.REQUEST_PRUNE, "keep": ["keep"]})]
    await worker.takeOne()
    assert [p.name for p in (tmp_path / plan.FOLDER).iterdir()] == ["keep"]
