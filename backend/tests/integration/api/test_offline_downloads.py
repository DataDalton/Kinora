"""
Device downloads end to end. Sample files are generated with ffmpeg in a temp folder, a real
account signs in, and the stream service runs in process on the same Dragonfly index. Covers
the quality choices, a converted download prepared by the background pass and the stream
worker, sending it with byte ranges, subtitles converted to WebVTT, an original download sent
from the library, seasons, licences that refresh and stop after revocation, a lost permission
or a removed download, offline progress where the latest position wins, removal of unused
files and the space cap.
"""

import json
import os
import shutil
import subprocess
import time
import uuid

import httpx
import pytest
from jose import jwt

from app.core.cache import getCacheClient
from app.core.security import get_password_hash
from app.core.sessions import revokeSessions
from app.services import watch_progress
from app.services.ffmpeg_hardware import HardwareInfo
from app.services.offline import licences, plan, store
from app.stream.main import buildAsgiApp
from app.stream.service import StreamService
from tests.integration.api.librarySupport import insertRow

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")

PASSWORD = "correct horse battery"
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
NO_H264 = {**CHROME, "videoCodecs": ["vp9"]}
SUBTITLE = "1\n00:00:01,000 --> 00:00:03,000\nHello offline\n"


def makeVideo(path: str, seconds: int = 4) -> None:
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
            str(seconds),
            "-c:v",
            "libx264",
            "-g",
            "48",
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


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    root = tmp_path_factory.mktemp("offline-media")
    paths = {}
    for name in ("Feature", "Pilot", "Second"):
        folder = root / name
        folder.mkdir()
        path = str(folder / f"{name}.mp4")
        makeVideo(path)
        paths[name] = path
    (root / "Feature" / "Feature.en.srt").write_text(SUBTITLE, encoding="utf-8")
    yield paths
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture(scope="module")
async def library(pool, media):
    movieId = await insertRow(
        pool,
        "movies",
        title="Offline Feature",
        status="downloaded",
        monitored=True,
        has_file=True,
        file_path=media["Feature"],
    )
    showId = await insertRow(pool, "shows", title="Offline Show", status="downloaded", monitored=True)
    episodes = []
    for number, name in enumerate(("Pilot", "Second"), start=1):
        episodes.append(
            await insertRow(
                pool,
                "episodes",
                show_id=showId,
                season_number=1,
                episode_number=number,
                monitored=True,
                has_file=True,
                file_path=media[name],
            )
        )
    yield {"movieId": movieId, "showId": showId, "episodes": episodes}
    await pool.execute(
        "DELETE FROM device_downloads WHERE media_file_id IN (SELECT id FROM media_files WHERE file_path = ANY($1::text[]))",
        list(media.values()),
    )
    await pool.execute(
        "DELETE FROM offline_renditions WHERE media_file_id IN (SELECT id FROM media_files WHERE file_path = ANY($1::text[]))",
        list(media.values()),
    )
    await pool.execute("DELETE FROM movies WHERE id = $1", movieId)
    await pool.execute("DELETE FROM shows WHERE id = $1", showId)
    await pool.execute("DELETE FROM media_files WHERE file_path = ANY($1::text[])", list(media.values()))


@pytest.fixture
async def users(pool):
    made = []

    async def make(prefix: str, groupNames=("viewer",)) -> dict:
        username = f"{prefix}-{uuid.uuid4().hex[:8]}"
        userId = await pool.fetchval(
            "INSERT INTO users (username, hashed_password, is_active) VALUES ($1, $2, true) RETURNING id",
            username,
            get_password_hash(PASSWORD),
        )
        for name in groupNames:
            await pool.execute(
                "INSERT INTO user_groups (user_id, group_id) SELECT $1, id FROM permission_groups WHERE name = $2",
                userId,
                name,
            )
        made.append(userId)
        return {"id": userId, "username": username}

    yield make
    for userId in made:
        await pool.execute("DELETE FROM device_downloads WHERE user_id = $1", userId)
        await pool.execute("DELETE FROM user_groups WHERE user_id = $1", userId)
        await pool.execute("DELETE FROM users WHERE id = $1", userId)


@pytest.fixture
async def client(pool):
    from app.main import app

    address = f"10.41.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250 + 1}"
    transport = httpx.ASGITransport(app=app, client=(address, 50000))
    async with httpx.AsyncClient(transport=transport, base_url="http://kinora.test/api/v1") as signedOut:
        yield signedOut


@pytest.fixture
async def stream(tmp_path):
    service = StreamService(
        str(tmp_path / "cache"),
        1024**3,
        clientFactory=getCacheClient,
        hardwareInfo=HardwareInfo(kind="cpu", encoders={"libx264"}, decoders={"h264"}, filters={"scale", "format"}),
    )
    service.prepareCache()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=buildAsgiApp(service)), base_url="http://kinora.test", timeout=60
    ) as streamClient:
        yield service, streamClient
    await service.shutdown()


@pytest.fixture(autouse=True)
async def emptyQueues(monkeypatch):
    """No Celery broker in tests, and every test starts with empty stream service queues."""
    import app.tasks.offline_downloads as task

    monkeypatch.setattr(task, "queuePass", lambda: None)
    cache = await getCacheClient()
    await cache.delete(plan.QUEUE_KEY, plan.RESULTS_KEY, plan.PROGRESS_KEY)
    yield
    await cache.delete(plan.QUEUE_KEY, plan.RESULTS_KEY, plan.PROGRESS_KEY)


async def login(client, user: dict) -> dict:
    response = await client.post("/auth/login", data={"username": user["username"], "password": PASSWORD})
    assert response.status_code == 200, response.text
    return response.json()


def bearer(tokens: dict) -> dict:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def sidOf(tokens: dict) -> str:
    return jwt.get_unverified_claims(tokens["access_token"])["sid"]


async def prepareAll(pool, service) -> None:
    """Background passes and stream worker turns until nothing is queued or preparing."""
    cache = await getCacheClient()
    for _ in range(10):
        await store.runPass(pool, cache)
        while await cache.llen(plan.QUEUE_KEY):
            await service.offline.takeOne()
        await store.runPass(pool, cache)
        waiting = await pool.fetchval(
            "SELECT count(*) FROM offline_renditions WHERE status IN ('queued', 'preparing') AND error IS NULL"
        )
        if not waiting:
            return
    raise AssertionError("Renditions stayed in line")


async def download(client, tokens, target: dict, quality: str, capabilities=CHROME) -> httpx.Response:
    return await client.post(
        "/offline/downloads",
        json={"target": target, "quality": quality, "capabilities": capabilities},
        headers=bearer(tokens),
    )


async def test_the_viewer_group_can_download(pool):
    held = await pool.fetchval(
        "SELECT 1 FROM permission_group_permissions pgp JOIN permission_groups pg ON pg.id = pgp.group_id "
        "WHERE pg.name = 'viewer' AND pgp.permission_name = $1",
        store.DOWNLOAD_PERMISSION,
    )
    assert held == 1


async def test_options_offer_original_only_when_the_device_plays_it(client, users, library):
    tokens = await login(client, await users("dl-options"))
    movie = {"mediaType": "movie", "mediaId": library["movieId"]}
    answer = (
        await client.post("/offline/options", json={**movie, "capabilities": CHROME}, headers=bearer(tokens))
    ).json()
    qualities = {choice["quality"]: choice for choice in answer["qualities"]}
    assert set(qualities) == {"original", "1080p", "720p", "saver"}
    assert qualities["original"]["available"] and answer["defaultQuality"] == "original"
    assert qualities["720p"]["height"] == 240 and qualities["720p"]["converted"]
    assert qualities["saver"]["estimatedBytes"] < qualities["720p"]["estimatedBytes"]

    refused = (
        await client.post("/offline/options", json={**movie, "capabilities": NO_H264}, headers=bearer(tokens))
    ).json()
    original = next(choice for choice in refused["qualities"] if choice["quality"] == "original")
    assert not original["available"] and original["reason"]
    assert refused["defaultQuality"] == "1080p"
    single = await download(client, tokens, {"kind": "item", **movie}, "original", NO_H264)
    assert single.status_code == 400


async def test_a_user_without_the_permission_is_refused(client, users, library, pool):
    tokens = await login(client, await users("dl-none", groupNames=()))
    response = await download(
        client, tokens, {"kind": "item", "mediaType": "movie", "mediaId": library["movieId"]}, "720p"
    )
    assert response.status_code == 403


async def test_converted_download_prepares_serves_licences_and_syncs(client, users, library, pool, stream):
    service, streamClient = stream
    user = await users("dl-flow")
    tokens = await login(client, user)
    target = {"kind": "item", "mediaType": "movie", "mediaId": library["movieId"]}
    created = await download(client, tokens, target, "720p")
    assert created.status_code == 200, created.text
    entry = created.json()["downloads"][0]
    assert entry["status"] == "queued" and entry["quality"] == "720p"
    assert entry["media"]["title"] == "Offline Feature"
    downloadId = entry["id"]

    await prepareAll(pool, service)
    detail = (await client.get(f"/offline/downloads/{downloadId}", headers=bearer(tokens))).json()
    assert detail["status"] == "ready", detail
    assert detail["fileUrl"].startswith(f"/stream/offline/{downloadId}/file?t=")
    assert detail["duration"] and detail["duration"] > 3
    assert [subtitle["language"] for subtitle in detail["subtitles"]] == ["en"]

    whole = await streamClient.get(detail["fileUrl"])
    assert whole.status_code == 200 and whole.headers["content-type"] == "video/mp4"
    assert int(whole.headers["content-length"]) == len(whole.content) == detail["fileBytes"]
    part = await streamClient.get(detail["fileUrl"], headers={"Range": "bytes=100-199"})
    assert part.status_code == 206 and part.content == whole.content[100:200]
    assert part.headers["content-range"] == f"bytes 100-199/{len(whole.content)}"
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,height", "-of", "json", "-"],
        input=whole.content,
        capture_output=True,
        check=True,
    )
    codecs = {stream["codec_name"]: stream.get("height") for stream in json.loads(probe.stdout)["streams"]}
    assert codecs == {"h264": 240, "aac": None}
    vtt = await streamClient.get(detail["subtitles"][0]["url"])
    assert vtt.status_code == 200 and "Hello offline" in vtt.text
    forged = await streamClient.get(
        detail["fileUrl"].replace(f"/offline/{downloadId}/", f"/offline/{downloadId + 1}/")
    )
    assert forged.status_code == 401

    stored = await client.post(
        f"/offline/downloads/{downloadId}/stored", json={"sizeBytes": len(whole.content)}, headers=bearer(tokens)
    )
    assert stored.status_code == 204
    listed = (await client.get("/offline/downloads", headers=bearer(tokens))).json()
    device = listed["devices"][0]
    assert device["current"] and device["sessionId"] == sidOf(tokens)
    assert device["downloads"][0]["storedAt"] and device["downloads"][0]["sizeBytes"] == len(whole.content)

    licence = detail["licence"]
    claims = licences.readLicence(licence)
    assert claims["d"] == downloadId and claims["s"] == sidOf(tokens) and claims["exp"] > claims["refreshAfter"]
    refreshed = (await client.post("/offline/licences", json={"licences": [licence, "forged.token"]})).json()
    assert refreshed["results"][0]["licence"] and refreshed["results"][1]["refusal"] == "invalid"

    profileId = claims["p"]
    now = time.time()
    synced = (
        await client.post(
            "/offline/progress",
            json={"reports": [{"licence": licence, "position": 2.0, "recordedAt": now - 5}]},
        )
    ).json()
    assert synced["results"][0]["applied"]
    progress = await watch_progress.progressFor(pool, profileId, [("movie", library["movieId"])])
    assert progress[f"movie:{library['movieId']}"]["position"] == 2.0
    older = (
        await client.post(
            "/offline/progress",
            json={"reports": [{"licence": licence, "position": 1.0, "recordedAt": now - 3600}]},
        )
    ).json()
    assert older["results"][0] == {"downloadId": downloadId, "applied": False, "reason": "newer"}
    finished = (
        await client.post(
            "/offline/progress",
            json={"reports": [{"licence": licence, "position": 3.9, "ended": True, "recordedAt": time.time()}]},
        )
    ).json()
    assert finished["results"][0]["applied"]
    progress = await watch_progress.progressFor(pool, profileId, [("movie", library["movieId"])])
    assert progress[f"movie:{library['movieId']}"]["watched"] is True

    async with pool.acquire() as conn:
        await revokeSessions(conn, [sidOf(tokens)])
    revoked = (await client.post("/offline/licences", json={"licences": [licence]})).json()
    assert revoked["results"][0]["refusal"] == "signedOut"
    refusedFile = await streamClient.get(detail["fileUrl"])
    assert refusedFile.status_code == 403
    skipped = (
        await client.post(
            "/offline/progress", json={"reports": [{"licence": licence, "position": 1.0, "recordedAt": time.time()}]}
        )
    ).json()
    assert skipped["results"][0]["reason"] == "signedOut"

    # Signing in again on the device takes its downloads over to the new session.
    stranger = await users("dl-stranger")
    strangerTokens = await login(client, stranger)
    refused = await client.post("/offline/licences", json={"licences": [licence]}, headers=bearer(strangerTokens))
    assert refused.json()["results"][0]["refusal"] == "signedOut"
    again = await login(client, user)
    renewed = (await client.post("/offline/licences", json={"licences": [licence]}, headers=bearer(again))).json()
    assert licences.readLicence(renewed["results"][0]["licence"])["s"] == sidOf(again)
    listed = (await client.get("/offline/downloads", headers=bearer(again))).json()
    assert listed["devices"][0]["current"] and listed["devices"][0]["downloads"][0]["id"] == downloadId


async def test_a_device_away_for_longer_than_a_sign_in_lasts_keeps_its_downloads(client, users, library, pool, stream):
    service, _streamClient = stream
    user = await users("dl-away")
    tokens = await login(client, user)
    target = {"kind": "item", "mediaType": "movie", "mediaId": library["movieId"]}
    created = await download(client, tokens, target, "720p")
    downloadId = created.json()["downloads"][0]["id"]
    await prepareAll(pool, service)
    licence = (await client.get(f"/offline/downloads/{downloadId}", headers=bearer(tokens))).json()["licence"]
    await pool.execute(
        "UPDATE user_sessions SET last_seen_at = NOW() - interval '10 days' WHERE id = $1::uuid", sidOf(tokens)
    )
    # Signing in on another device clears out old sessions, but not one that has downloads.
    await login(client, user)
    report = {"licence": licence, "position": 2.0, "recordedAt": time.time() - 8 * 24 * 3600}
    synced = (await client.post("/offline/progress", json={"reports": [report]})).json()
    assert synced["results"][0]["applied"], synced
    renewed = (await client.post("/offline/licences", json={"licences": [licence]})).json()
    assert renewed["results"][0].get("licence"), renewed


async def test_losing_the_permission_or_the_download_refuses_the_licence(client, users, library, pool, stream):
    service, streamClient = stream
    user = await users("dl-lose")
    tokens = await login(client, user)
    created = await download(
        client, tokens, {"kind": "item", "mediaType": "movie", "mediaId": library["movieId"]}, "original"
    )
    downloadId = created.json()["downloads"][0]["id"]
    await prepareAll(pool, service)
    detail = (await client.get(f"/offline/downloads/{downloadId}", headers=bearer(tokens))).json()
    assert detail["status"] == "ready" and detail["quality"] == "original"
    original = await streamClient.get(detail["fileUrl"])
    with open(await filePathOf(pool, downloadId), "rb") as source:
        assert original.content == source.read()
    assert original.headers["content-type"] == "video/mp4"
    assert detail["subtitles"] and "Hello offline" in (await streamClient.get(detail["subtitles"][0]["url"])).text
    licence = detail["licence"]

    await pool.execute("DELETE FROM user_groups WHERE user_id = $1", user["id"])
    lost = (await client.post("/offline/licences", json={"licences": [licence]})).json()
    assert lost["results"][0]["refusal"] == "permission"
    await pool.execute(
        "INSERT INTO user_groups (user_id, group_id) SELECT $1, id FROM permission_groups WHERE name = 'viewer'",
        user["id"],
    )
    assert (await client.post("/offline/licences", json={"licences": [licence]})).json()["results"][0]["licence"]

    deleted = await client.delete(f"/offline/downloads/{downloadId}", headers=bearer(tokens))
    assert deleted.status_code == 204
    gone = (await client.post("/offline/licences", json={"licences": [licence]})).json()
    assert gone["results"][0]["refusal"] == "removed"
    assert (await streamClient.get(detail["fileUrl"])).status_code == 410


async def filePathOf(pool, downloadId: int) -> str:
    return await pool.fetchval(
        "SELECT mf.file_path FROM media_files mf JOIN offline_renditions r ON r.media_file_id = mf.id "
        "JOIN device_downloads d ON d.rendition_key = r.key WHERE d.id = $1",
        downloadId,
    )


async def test_a_season_shares_renditions_between_devices(client, users, library, pool, stream):
    service, _ = stream
    user = await users("dl-season")
    phone = await login(client, user)
    laptop = await login(client, user)
    season = {"kind": "season", "showType": "show", "showId": library["showId"], "seasonNumber": 1}
    first = (await download(client, phone, season, "saver")).json()
    assert [entry["mediaId"] for entry in first["downloads"]] == library["episodes"]
    second = (await download(client, laptop, season, "saver")).json()
    assert len(second["downloads"]) == 2
    keys = await pool.fetch("SELECT DISTINCT rendition_key FROM device_downloads WHERE user_id = $1", user["id"])
    assert len(keys) == 2
    await prepareAll(pool, service)
    listed = (await client.get("/offline/downloads", headers=bearer(phone))).json()
    assert [device["current"] for device in listed["devices"]] == [True, False]
    assert all(entry["status"] == "ready" for device in listed["devices"] for entry in device["downloads"])
    other = listed["devices"][1]["downloads"][0]
    foreign = (await client.get(f"/offline/downloads/{other['id']}", headers=bearer(phone))).json()
    assert foreign["status"] == "ready" and "fileUrl" not in foreign


async def test_unused_renditions_are_removed_and_the_space_cap_holds_requests(client, users, library, pool, stream):
    service, _ = stream
    tokens = await login(client, await users("dl-space"))
    created = (
        await download(
            client, tokens, {"kind": "item", "mediaType": "episode", "mediaId": library["episodes"][0]}, "1080p"
        )
    ).json()
    downloadId = created["downloads"][0]["id"]
    await prepareAll(pool, service)
    key = await pool.fetchval("SELECT rendition_key FROM device_downloads WHERE id = $1", downloadId)
    folder = plan.renditionFolder(service.cacheDir, key)
    assert (await pool.fetchval("SELECT status FROM offline_renditions WHERE key = $1", key)) == "ready"

    await client.delete(f"/offline/downloads/{downloadId}", headers=bearer(tokens))
    cache = await getCacheClient()
    await store.runPass(pool, cache)
    assert await pool.fetchval("SELECT count(*) FROM offline_renditions WHERE key = $1", key) == 0
    await service.offline.takeOne()
    assert not os.path.exists(folder)

    async with pool.acquire() as conn:
        await store.saveSpaceCap(conn, 1)
    try:
        held = (
            await download(
                client, tokens, {"kind": "item", "mediaType": "episode", "mediaId": library["episodes"][1]}, "720p"
            )
        ).json()
        await pool.execute(
            "UPDATE offline_renditions SET estimated_bytes = $1 WHERE key = (SELECT rendition_key FROM device_downloads WHERE id = $2)",
            2 * 1024**3,
            held["downloads"][0]["id"],
        )
        await store.runPass(pool, cache)
        waiting = (await client.get(f"/offline/downloads/{held['downloads'][0]['id']}", headers=bearer(tokens))).json()
        assert waiting["status"] == "queued" and waiting["error"] == store.WAITING_FOR_SPACE
        assert await cache.llen(plan.QUEUE_KEY) == 0
    finally:
        await pool.execute("DELETE FROM app_settings WHERE key = $1", store.SPACE_KEY)


async def test_a_lost_request_is_queued_again(client, users, library, pool):
    tokens = await login(client, await users("dl-stale"))
    created = (
        await download(
            client, tokens, {"kind": "item", "mediaType": "episode", "mediaId": library["episodes"][1]}, "saver"
        )
    ).json()
    key = await pool.fetchval(
        "SELECT rendition_key FROM device_downloads WHERE id = $1", created["downloads"][0]["id"]
    )
    cache = await getCacheClient()
    await store.runPass(pool, cache)
    assert await pool.fetchval("SELECT status FROM offline_renditions WHERE key = $1", key) == "preparing"
    await cache.delete(plan.QUEUE_KEY)
    await pool.execute("UPDATE offline_renditions SET requested_at = NOW() - interval '1 hour' WHERE key = $1", key)
    async with pool.acquire() as conn:
        assert await store.requeueStale(conn, cache) == 1
    assert await pool.fetchval("SELECT status FROM offline_renditions WHERE key = $1", key) == "queued"


async def test_admins_set_the_space(apiClient):
    saved = await apiClient.put("/offline/space", json={"gigabytes": 12})
    try:
        assert saved.status_code == 200 and saved.json()["gigabytes"] == 12
        assert (await apiClient.get("/offline/space")).json()["gigabytes"] == 12
        assert (await apiClient.put("/offline/space", json={"gigabytes": 0})).status_code == 422
    finally:
        await apiClient.put("/offline/space", json={"gigabytes": store.DEFAULT_SPACE_GB})
