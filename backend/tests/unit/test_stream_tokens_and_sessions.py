"""The stream service accepts a request only with a valid token for a live session of the same user and file."""

import json
import uuid

import pytest

from app.core.stream_tokens import signStreamToken
from app.services.ffmpeg_hardware import assumedHardware
from app.stream.service import StreamService


class FakeClient:
    """The few Dragonfly calls a session check makes, on a dict."""

    def __init__(self):
        self.values = {}

    async def get(self, key):
        return self.values.get(key)

    async def exists(self, key):
        return int(key in self.values)


def makeService(tmp_path, client):
    async def factory():
        return client

    return StreamService(str(tmp_path), 1024**3, clientFactory=factory, hardwareInfo=assumedHardware("cpu"))


def storeRecord(client, playSessionId, userId=7, fileId=3, streamType="file"):
    client.values[f"playback:session:{playSessionId}"] = json.dumps(
        {
            "playSessionId": playSessionId,
            "userId": userId,
            "fileId": fileId,
            "path": "/media/a.mp4",
            "streamType": streamType,
            "segmentStarts": [0.0],
            "decision": {},
        }
    )


@pytest.fixture
def ids():
    return str(uuid.uuid4()), str(uuid.uuid4())


async def statusOf(service, path, token):
    response = await service.handle("GET", path, {"t": token} if token is not None else {}, {})
    return response.status


async def test_tokens_must_be_signed_and_name_the_session(tmp_path, ids):
    client = FakeClient()
    service = makeService(tmp_path, client)
    first, second = ids
    storeRecord(client, first)
    good = signStreamToken({"u": 7, "s": first, "f": 3}, 60)
    tampered = good[:-2] + ("AA" if not good.endswith("AA") else "BB")
    assert await statusOf(service, f"/stream/{first}/file", None) == 401
    assert await statusOf(service, f"/stream/{first}/file", "garbage") == 401
    assert await statusOf(service, f"/stream/{first}/file", tampered) == 401
    assert await statusOf(service, f"/stream/{first}/file", signStreamToken({"u": 7, "s": first, "f": 3}, -5)) == 401
    assert await statusOf(service, f"/stream/{second}/file", good) == 403


async def test_tokens_must_match_the_record(tmp_path, ids):
    client = FakeClient()
    service = makeService(tmp_path, client)
    first, _ = ids
    storeRecord(client, first)
    assert (
        await statusOf(service, f"/stream/{first}/master.m3u8", signStreamToken({"u": 8, "s": first, "f": 3}, 60))
        == 403
    )
    service.sessions.clear()
    assert (
        await statusOf(service, f"/stream/{first}/master.m3u8", signStreamToken({"u": 7, "s": first, "f": 4}, 60))
        == 403
    )


async def test_a_missing_record_is_gone(tmp_path, ids):
    client = FakeClient()
    service = makeService(tmp_path, client)
    first, _ = ids
    token = signStreamToken({"u": 7, "s": first, "f": 3}, 60)
    assert await statusOf(service, f"/stream/{first}/file", token) == 410
    storeRecord(client, first, streamType="hls")
    assert await statusOf(service, f"/stream/{first}/file", token) == 404
    assert first in service.sessions
    del client.values[f"playback:session:{first}"]
    assert await statusOf(service, f"/stream/{first}/v/index.m3u8", token) == 410
    assert first not in service.sessions


async def test_unknown_paths_and_methods(tmp_path, ids):
    service = makeService(tmp_path, FakeClient())
    assert (await service.handle("POST", "/stream/x/file", {}, {})).status == 405
    assert (await service.handle("GET", "/elsewhere", {}, {})).status == 404
    assert (await service.handle("GET", "/stream/not-a-uuid/file", {}, {})).status == 404
    assert (await service.handle("GET", "/health", {}, {})).status == 200
