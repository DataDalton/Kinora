"""
The transcode dashboard end to end. A viewer plays a generated sample file through the API
and the in-process stream service, and an administrator reads GET /playback/activity, sees
the stream service's live figures once the dashboard is open, stops the session with a
message the viewer's player receives, and finds every ending in the playback history.
"""

import json
import shutil
import subprocess
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import httpx
import pytest

from app.core.cache import getCacheClient
from app.services.ffmpeg_hardware import HardwareInfo
from app.services.playback import activity, history, records
from app.stream.main import buildAsgiApp
from app.stream.service import StreamService
from tests.integration.api.librarySupport import insertRow

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")

PLAY_ALL = ["movies.play", "shows.play", "anime.play", "music.play", "playback.transcode"]
CHROME = {
    "videoCodecs": ["h264", "vp9", "av1"],
    "audioCodecs": ["aac", "mp3", "opus", "flac"],
    "containers": ["mp4", "webm"],
    "nativeHls": False,
    "mse": True,
    "hdr": {"hdr10": False, "hlg": False, "dolbyVision": False},
    "maxHeight": 1080,
    "maxAudioChannels": 2,
}
FAKE_HOST = {
    "cpu": {"percent": 12.5, "perCore": [10.0, 15.0], "cores": 2},
    "memory": {"totalBytes": 8 * 1024**3, "usedBytes": 2 * 1024**3},
    "gpus": [
        {
            "index": 0,
            "name": "Test GPU",
            "utilization": 30.0,
            "encoderUtilization": 20.0,
            "decoderUtilization": 5.0,
            "memoryUsedBytes": 1024**3,
            "memoryTotalBytes": 4 * 1024**3,
        }
    ],
}


class FakeSampler:
    """Host load with fixed values, so the test does not depend on the machine."""

    def __init__(self):
        self.samples = 0
        self.resets = 0

    def reset(self):
        self.resets += 1

    async def sample(self):
        self.samples += 1
        return FAKE_HOST


@pytest.fixture(scope="module")
async def movie(pool, tmp_path_factory):
    folder = tmp_path_factory.mktemp("dashboard-media") / "Dashboard"
    folder.mkdir()
    path = str(folder / "Dashboard.mp4")
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x240:rate=24",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000",
            "-ac",
            "2",
            "-t",
            "8",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            path,
        ],
        check=True,
        capture_output=True,
    )
    movieId = await insertRow(
        pool,
        "movies",
        title="Dashboard Movie",
        status="downloaded",
        monitored=True,
        has_file=True,
        file_path=path,
    )
    yield movieId
    await pool.execute("DELETE FROM playback_history WHERE media_type = 'movie' AND media_id = $1", movieId)
    await pool.execute("DELETE FROM movies WHERE id = $1", movieId)
    await pool.execute("DELETE FROM media_files WHERE file_path = $1", path)
    shutil.rmtree(folder, ignore_errors=True)


async def makeUser(pool, name):
    from app.core.sessions import createSession
    from app.services.profiles import createDefaultProfile

    userId = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ($1, NULL, true) RETURNING id", name
    )
    async with pool.acquire() as conn:
        sessionId = await createSession(conn, userId, "Mozilla/5.0 (Windows NT 10.0) Chrome/140.0", "127.0.0.1")
        profileId = await createDefaultProfile(conn, userId, name)
    return {"id": userId, "sessionId": sessionId, "profileId": profileId, "username": name}


@pytest.fixture
async def viewer(pool):
    user = await makeUser(pool, "dashboard-viewer")
    yield user
    await pool.execute("DELETE FROM users WHERE id = $1", user["id"])


@pytest.fixture
async def admin(pool):
    user = await makeUser(pool, "dashboard-admin")
    yield user
    await pool.execute("DELETE FROM users WHERE id = $1", user["id"])


@asynccontextmanager
async def apiAs(user, permissions):
    from app.api.v1.endpoints.auth import get_current_user, optionalCurrentUser
    from app.core.permissions import expandPermissions
    from app.main import app
    from app.schemas.user import UserWithPermissions

    now = datetime.now(timezone.utc)
    current = UserWithPermissions(
        id=user["id"],
        username=user["username"],
        is_active=True,
        permissions=sorted(expandPermissions(set(permissions))),
        created_at=now,
        updated_at=now,
    )
    current.sessionId = user.get("sessionId")

    async def currentUser():
        return current

    app.dependency_overrides[get_current_user] = currentUser
    app.dependency_overrides[optionalCurrentUser] = currentUser
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://kinora.test/api/v1"
        ) as client:
            yield client
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(optionalCurrentUser, None)


@pytest.fixture
async def stream(tmp_path):
    service = StreamService(
        str(tmp_path / "cache"),
        1024**3,
        clientFactory=getCacheClient,
        hardwareInfo=HardwareInfo(kind="cpu", encoders={"libx264"}, decoders={"h264"}, filters={"scale"}),
    )
    service.liveStats.sampler = FakeSampler()
    service.prepareCache()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=buildAsgiApp(service)), base_url="http://kinora.test", timeout=60
    ) as client:
        client.service = service
        yield client
    await service.shutdown()


@pytest.fixture
async def published(monkeypatch):
    """Realtime messages the API sends, captured instead of published."""
    from app.core.webtransport import webtransport_manager

    sent = []

    async def capture(message, userId=None, permission=None, deviceId=None):
        sent.append({"message": message, "userId": userId, "permission": permission})

    monkeypatch.setattr(webtransport_manager, "publish", capture)
    return sent


async def startSession(api, movieId):
    response = await api.post(
        "/playback/sessions", json={"mediaType": "movie", "mediaId": movieId, "capabilities": CHROME}
    )
    assert response.status_code == 200, response.text
    return response.json()


def relative(url):
    return url.split("?", 1)[0]


async def historyRow(pool, playSessionId):
    return await pool.fetchrow("SELECT * FROM playback_history WHERE play_session_id = $1::uuid", playSessionId)


async def test_activity_needs_the_settings_permission(viewer):
    async with apiAs(viewer, PLAY_ALL) as api:
        assert (await api.get("/playback/activity")).status_code == 403
        assert (await api.post("/playback/activity/x/stop", json={})).status_code == 403
        assert (await api.get("/playback/history")).status_code == 403


async def test_dashboard_lists_the_session_with_live_figures(pool, movie, viewer, admin, stream):
    client = await getCacheClient()
    await client.delete(activity.WATCHED_KEY, activity.LIVE_STATS_KEY, activity.LOAD_HISTORY_KEY)
    async with apiAs(viewer, PLAY_ALL) as api:
        session = await startSession(api, movie)
        playSessionId = session["playSessionId"]
        progress = await api.post(f"/playback/sessions/{playSessionId}/progress", json={"position": 3.5})
        assert progress.status_code == 204

    row = await historyRow(pool, playSessionId)
    assert row is not None and row["ended_at"] is None
    assert row["username"] == "dashboard-viewer" and row["title"] == "Dashboard Movie"
    assert row["method"] == session["method"] and row["remote"] is False

    # Nothing is sampled while no dashboard is open.
    sampler = stream.service.liveStats.sampler
    assert await stream.service.liveStats.tick() is False
    assert sampler.samples == 0

    served = await stream.get(session["streamUrl"])
    assert served.status_code == 200
    async with apiAs(admin, ["system.admin"]) as api:
        first = (await api.get("/playback/activity")).json()
        assert await client.exists(activity.WATCHED_KEY)
        assert await stream.service.liveStats.tick() is True
        second = (await api.get("/playback/activity")).json()

    entry = next(item for item in first["sessions"] if item["playSessionId"] == playSessionId)
    assert entry["user"]["username"] == "dashboard-viewer"
    assert entry["profile"]["name"] == "dashboard-viewer"
    assert entry["device"]["browser"] and entry["device"]["address"] == "127.0.0.1"
    assert entry["remote"] is False
    assert entry["media"]["title"] == "Dashboard Movie"
    assert entry["method"] == session["method"]
    assert entry["position"] == 3.5 and entry["paused"] is False
    assert entry["video"]["source"]["codec"] == "h264"
    assert entry["audio"]["source"]["codec"] == "aac"
    assert entry["startedAt"]
    assert first["host"]["conversions"]["limit"] >= 0

    live = next(item for item in second["sessions"] if item["playSessionId"] == playSessionId)["live"]
    assert live["bytesSent"] == len(served.content)
    assert live["sharedWith"] == 1
    assert second["host"]["load"] == FAKE_HOST
    assert first["loadHistory"] == []
    assert len(second["loadHistory"]) == 1
    assert second["loadHistory"][0]["at"] == second["host"]["sampledAt"]
    assert second["host"]["cache"]["maxBytes"] == 1024**3
    assert sampler.samples == 1

    # The dashboard closing stops the sampling on the next tick.
    await client.delete(activity.WATCHED_KEY)
    assert await stream.service.liveStats.tick() is False
    assert sampler.resets == 1


async def test_stop_ends_the_session_and_tells_the_viewer(pool, movie, viewer, admin, stream, published):
    async with apiAs(viewer, PLAY_ALL) as api:
        session = await startSession(api, movie)
        playSessionId = session["playSessionId"]
        await api.post(f"/playback/sessions/{playSessionId}/progress", json={"position": 2.0})
    assert (await stream.get(session["streamUrl"])).status_code == 200

    async with apiAs(admin, ["system.settings"]) as api:
        response = await api.post(
            f"/playback/activity/{playSessionId}/stop", json={"message": "Server maintenance in five minutes."}
        )
        assert response.status_code == 204
        again = await api.post(f"/playback/activity/{playSessionId}/stop", json={})
        assert again.status_code == 404

    client = await getCacheClient()
    assert await records.loadRecord(client, playSessionId) is None
    assert (await stream.get(session["streamUrl"])).status_code == 410
    stopped = [item for item in published if item["message"].get("type") == activity.STOPPED_MESSAGE]
    assert stopped == [
        {
            "message": {
                "type": activity.STOPPED_MESSAGE,
                "playSessionId": playSessionId,
                "reason": "Server maintenance in five minutes.",
            },
            "userId": viewer["id"],
            "permission": None,
        }
    ]

    # A player that missed the socket message gets it from its next progress report.
    async with apiAs(viewer, PLAY_ALL) as api:
        progress = await api.post(f"/playback/sessions/{playSessionId}/progress", json={"position": 4.0})
        assert progress.status_code == 200
        assert progress.json()["stop"] is True
        assert progress.json()["reason"] == "Server maintenance in five minutes."
        assert (await api.post(f"/playback/sessions/{playSessionId}/stop", json={"position": 4.0})).status_code == 204

    row = await historyRow(pool, playSessionId)
    assert row["end_reason"] == history.END_ADMIN
    assert row["stopped_by"] == admin["id"]
    assert row["stop_message"] == "Server maintenance in five minutes."
    assert row["last_position"] == 2.0
    assert row["ended_at"] is not None


async def test_stop_without_a_message_uses_the_default(movie, viewer, admin):
    async with apiAs(viewer, PLAY_ALL) as api:
        session = await startSession(api, movie)
    async with apiAs(admin, ["system.admin"]) as api:
        response = await api.post(f"/playback/activity/{session['playSessionId']}/stop", json={"message": "  "})
        assert response.status_code == 204
    client = await getCacheClient()
    assert await activity.stoppedMessage(client, session["playSessionId"]) == activity.DEFAULT_STOP_MESSAGE


async def test_history_records_viewer_stops_and_expired_sessions(pool, movie, viewer, admin):
    client = await getCacheClient()
    async with apiAs(viewer, PLAY_ALL) as api:
        stoppedSession = await startSession(api, movie)
        stoppedId = stoppedSession["playSessionId"]
        await api.post(f"/playback/sessions/{stoppedId}/progress", json={"position": 1.0})
        assert (await api.post(f"/playback/sessions/{stoppedId}/stop", json={"position": 5.0})).status_code == 204

        expiredSession = await startSession(api, movie)
        expiredId = expiredSession["playSessionId"]
        await api.post(f"/playback/sessions/{expiredId}/progress", json={"position": 6.0, "paused": True})

    row = await historyRow(pool, stoppedId)
    assert row["end_reason"] == history.END_VIEWER and row["last_position"] == 5.0
    assert await activity.positionOf(client, stoppedId) is None

    # The record expires without a stop call, as when a tab is closed.
    await client.delete(records.sessionKey(expiredId))
    await client.hset(activity.POSITIONS_KEY, "00000000-0000-0000-0000-000000000000", json.dumps({"at": time.time()}))
    async with pool.acquire() as conn:
        result = await history.closeFinished(conn, client)
    assert result["closed"] >= 1 and result["positionsDropped"] >= 1
    row = await historyRow(pool, expiredId)
    assert row["end_reason"] == history.END_EXPIRED and row["last_position"] == 6.0
    assert not await client.hexists(activity.POSITIONS_KEY, "00000000-0000-0000-0000-000000000000")

    async with apiAs(admin, ["system.admin"]) as api:
        listed = (await api.get("/playback/history", params={"limit": 200})).json()
    ids = [item["playSessionId"] for item in listed["items"]]
    assert stoppedId in ids and expiredId in ids
    entry = next(item for item in listed["items"] if item["playSessionId"] == stoppedId)
    assert entry["username"] == "dashboard-viewer" and entry["endReason"] == history.END_VIEWER
    assert entry["watchedSeconds"] is not None and entry["details"]["reasons"] is not None
    assert listed["total"] >= 2
