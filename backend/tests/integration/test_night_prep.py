"""
Night prep end to end. A library file the common devices cannot play gets its bitrate need
measured and a copy queued by the pass, the stream service makes the copy, the next pass
stores it, a play session on a browser plays the copy directly while subtitles stay with the
file, and removing the copies takes the file away again.
"""

import json
import os
import shutil
import subprocess
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import httpx
import pytest

from app.core.cache import getCacheClient
from app.services import media_files
from app.services.ffmpeg_hardware import HardwareInfo
from app.services.night_prep import plan, store
from app.services.pool import store as poolStore
from app.stream.main import buildAsgiApp
from app.stream.service import StreamService
from app.tasks import night_prep as nightPrepTask
from tests.integration.api.librarySupport import insertRow

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")

CPU = HardwareInfo(kind="cpu", encoders={"libx264", "aac"}, decoders={"h264"}, filters={"scale", "format"})
CHROME = {
    "videoCodecs": ["h264", "vp9", "av1"],
    "audioCodecs": ["aac", "mp3", "opus", "flac"],
    "containers": ["mp4", "webm"],
    "mse": True,
    "maxHeight": 1080,
    "maxAudioChannels": 2,
}
KEYS = (plan.QUEUE_KEY, plan.RESULTS_KEY, plan.PRESENT_KEY, plan.PROGRESS_KEY)


@pytest.fixture
async def cache():
    client = await getCacheClient()
    await client.delete(*KEYS)
    yield client
    await client.delete(*KEYS)


@pytest.fixture
async def movie(pool, tmp_path):
    """A movie whose stored probe says VC-1 in a large MKV, which no common device plays as it is."""
    folder = tmp_path / "library" / "Night Movie (2020)"
    folder.mkdir(parents=True)
    path = folder / "Night Movie.mkv"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=640x360:rate=24",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000",
            "-t",
            "20",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    movieId = await insertRow(
        pool, "movies", title="Night Movie", status="downloaded", monitored=True, has_file=True, file_path=str(path)
    )
    async with pool.acquire() as conn:
        row = await media_files.probeAndStore(conn, "movie", movieId, str(path), False)
        streams = row["streams"]
        for stream in streams:
            if stream.get("type") == "video":
                stream["codec"] = "vc1"
        await conn.execute(
            "UPDATE media_files SET streams = $2::text::jsonb, file_size = $3 WHERE id = $1",
            row["id"],
            json.dumps(streams),
            plan.MIN_SOURCE_BYTES + 1,
        )
        await poolStore.saveNightPrepSettings(conn, enabled=True, maxBytes=10 * 1024**3)
    yield {"id": movieId, "fileId": row["id"], "path": str(path)}
    await pool.execute("DELETE FROM movies WHERE id = $1", movieId)
    await pool.execute("DELETE FROM media_files WHERE id = $1", row["id"])
    await pool.execute("DELETE FROM content_bitrate_needs")
    await pool.execute("DELETE FROM night_prep_copies")
    async with pool.acquire() as conn:
        await poolStore.saveNightPrepSettings(conn, enabled=False, maxBytes=50 * 1024**3)


@pytest.fixture
async def viewer(pool):
    from app.core.sessions import createSession
    from app.services.profiles import createDefaultProfile

    userId = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('night-viewer', NULL, true) RETURNING id"
    )
    async with pool.acquire() as conn:
        sessionId = await createSession(conn, userId, "Mozilla/5.0 Chrome/140.0", "127.0.0.1")
        await createDefaultProfile(conn, userId, "night-viewer")
    yield {"id": userId, "sessionId": sessionId}
    await pool.execute("DELETE FROM users WHERE id = $1", userId)


@asynccontextmanager
async def apiAs(user, permissions=("movies.play", "playback.transcode")):
    from app.api.v1.endpoints.auth import get_current_user
    from app.core.permissions import expandPermissions
    from app.main import app
    from app.schemas.user import UserWithPermissions

    now = datetime.now(timezone.utc)
    current = UserWithPermissions(
        id=user["id"],
        username="night-viewer",
        is_active=True,
        permissions=sorted(expandPermissions(set(permissions))),
        created_at=now,
        updated_at=now,
    )
    current.sessionId = user["sessionId"]

    async def currentUser():
        return current

    app.dependency_overrides[get_current_user] = currentUser
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://kinora.test/api/v1"
        ) as api:
            yield api
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_night_prep_copies_a_file_and_playback_uses_the_copy(pool, cache, movie, viewer, tmp_path):
    first = await nightPrepTask.runNightPrep()
    assert first["queued"] >= 1, first
    async with pool.acquire() as conn:
        factor = await store.factorFor(conn, movie["fileId"], plan.MIN_SOURCE_BYTES + 1)
    assert factor is not None and 0 < factor <= 1.5
    request = json.loads(await cache.lindex(plan.QUEUE_KEY, 0))
    assert request["fileId"] == movie["fileId"] and request["targetHeight"] is None and request["height"] == 360

    service = StreamService(str(tmp_path / "cache"), 1024**3, clientFactory=getCacheClient, hardwareInfo=CPU)
    service.prepareCache()
    request["size"] = os.stat(movie["path"]).st_size
    await cache.lset(plan.QUEUE_KEY, 0, json.dumps(request))
    assert await service.nightPrep.listPresent()
    outcome = await service.nightPrep.takeOne()
    assert outcome["status"] == "done", outcome
    copyPath = outcome["path"]
    assert os.path.dirname(copyPath) == service.nightPrep.folder and os.path.getsize(copyPath) > 0

    # The pass compares the copy row with the stored size, which the test row fakes.
    stored = json.loads(await cache.hget(plan.RESULTS_KEY, request["key"]))
    stored["request"]["size"] = plan.MIN_SOURCE_BYTES + 1
    await cache.hset(plan.RESULTS_KEY, request["key"], json.dumps(stored))
    second = await nightPrepTask.runNightPrep()
    assert second["collected"] == 1 and second["missing"] == 0
    async with pool.acquire() as conn:
        copy = await store.readyCopy(conn, movie["fileId"], plan.MIN_SOURCE_BYTES + 1)
    assert copy["path"] == copyPath and copy["size_bytes"] == os.path.getsize(copyPath)

    async with apiAs(viewer) as api:
        response = await api.post(
            "/playback/sessions", json={"mediaType": "movie", "mediaId": movie["id"], "capabilities": CHROME}
        )
    assert response.status_code == 200, response.text
    session = response.json()
    assert session["method"] == "direct" and "prepared copy" in session["reasons"][0]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=buildAsgiApp(service)), base_url="http://kinora.test"
    ) as stream:
        served = await stream.get(session["streamUrl"], headers={"range": "bytes=0-99"})
    assert served.status_code == 206
    with open(copyPath, "rb") as copyFile:
        assert served.content == copyFile.read(100)
    async with pool.acquire() as conn:
        assert (await store.readyCopy(conn, movie["fileId"], None))["last_used_at"] is not None

    async with apiAs(viewer, ("system.admin",)) as admin:
        removed = await admin.delete("/compute-pool/night-prep/copies")
    assert removed.json() == {"removed": 1}
    # A copy being played stays until its playback ends, and the next pass removes it then.
    await service.nightPrep.takeOne()
    assert os.path.exists(copyPath)
    await service.endSession(session["playSessionId"])
    third = await nightPrepTask.runNightPrep()
    assert third["orphans"] == 1
    await service.nightPrep.takeOne()
    await service.shutdown()
    assert not os.path.exists(copyPath)
    assert os.path.basename(copyPath) not in await cache.smembers(plan.PRESENT_KEY)


async def test_files_that_need_no_copy_are_noted_once(pool, cache, movie):
    async with pool.acquire() as conn:
        await conn.execute("UPDATE media_files SET file_size = 1000 WHERE id = $1", movie["fileId"])
        await poolStore.saveNightPrepSettings(conn, enabled=True)
    summary = await nightPrepTask.runNightPrep()
    assert not summary.get("queued")
    assert await cache.llen(plan.QUEUE_KEY) == 0


async def test_copies_in_flight_count_against_the_slots_and_are_not_queued_twice(pool, cache, movie):
    settings = {"enabled": True, "maxBytes": 10 * 1024**3}
    other = {"type": plan.REQUEST_PREPARE, "fileId": -1, "estimateBytes": 1000}
    await cache.rpush(plan.QUEUE_KEY, json.dumps(other))
    async with pool.acquire() as conn:
        assert await nightPrepTask.inFlight(cache) == (1, {-1}, 1000)
        assert await nightPrepTask.queueCopies(conn, cache, settings, 1, time.monotonic() + 60) == 0
        assert await nightPrepTask.queueCopies(conn, cache, settings, 3, time.monotonic() + 60) == 1
        count, fileIds, reserved = await nightPrepTask.inFlight(cache)
        assert count == 2 and fileIds == {-1, movie["fileId"]} and reserved > 1000
        # The movie is in flight now, so a pass with more slots has nothing else to queue.
        assert await nightPrepTask.queueCopies(conn, cache, settings, 3, time.monotonic() + 60) == 0
    queued = [json.loads(raw) for raw in await cache.lrange(plan.QUEUE_KEY, 0, -1)]
    assert [request["fileId"] for request in queued] == [-1, movie["fileId"]]
    assert queued[1]["estimateBytes"] > 0 and "pauseAtConversions" not in queued[1]


async def test_the_pass_does_nothing_while_night_prep_is_off(pool, cache, movie):
    async with pool.acquire() as conn:
        await poolStore.saveNightPrepSettings(conn, enabled=False)
    summary = await nightPrepTask.runNightPrep()
    assert "queued" not in summary and "measured" not in summary
    assert await cache.llen(plan.QUEUE_KEY) == 0


async def test_a_copy_finished_during_a_pass_stays_and_a_stopped_copy_does_not_block_the_queue(pool, cache, tmp_path):
    service = StreamService(str(tmp_path / "cache"), 1024**3, clientFactory=getCacheClient, hardwareInfo=CPU)
    service.prepareCache()
    os.makedirs(service.nightPrep.folder, exist_ok=True)
    key = "a" * 32
    with open(os.path.join(service.nightPrep.folder, key + plan.COPY_EXTENSION), "wb") as copyFile:
        copyFile.write(b"copy")
    # A copy that was in the making when the stream service stopped.
    await cache.hset(plan.PROGRESS_KEY, "b" * 32, json.dumps({"fileId": 1, "fraction": 0.5}))
    assert await service.nightPrep.listPresent()
    assert await cache.hlen(plan.PROGRESS_KEY) == 0

    # The copy's result arrived after the pass collected results, so it has no row yet.
    await cache.hset(plan.RESULTS_KEY, key, json.dumps({"request": {}, "outcome": {}}))
    settings = {"enabled": True, "maxBytes": 10 * 1024**3}
    async with pool.acquire() as conn:
        assert (await nightPrepTask.reconcile(conn, cache))["orphans"] == 0
        assert await nightPrepTask.inFlight(cache) == (0, set(), 0)
        assert await nightPrepTask.queueCopies(conn, cache, settings, 1, time.monotonic() + 60) == 0
    assert await cache.llen(plan.QUEUE_KEY) == 0

    await cache.hdel(plan.RESULTS_KEY, key)
    async with pool.acquire() as conn:
        assert (await nightPrepTask.reconcile(conn, cache))["orphans"] == 1
    await service.shutdown()


async def insertCopies(pool, ages):
    """One ready copy per entry of ages, each a size in bytes and a last use this many days ago."""
    fileIds = []
    for number, (sizeBytes, daysAgo) in enumerate(ages):
        fileId = await pool.fetchval(
            "INSERT INTO media_files (media_type, media_id, file_path, file_size) VALUES ('movie', $1, $2, 0) RETURNING id",
            900000 + number,
            f"/nowhere/cap-test-{number}.mkv",
        )
        await pool.execute(
            """
            INSERT INTO night_prep_copies (file_id, source_size, source_mtime_ns, status, path, size_bytes, last_used_at)
            VALUES ($1, 0, 0, 'ready', $2, $3, (now() AT TIME ZONE 'UTC') - make_interval(days => $4))
            """,
            fileId,
            f"/cache/prepared/cap{number}{plan.COPY_EXTENSION}",
            sizeBytes,
            daysAgo,
        )
        fileIds.append(fileId)
    return fileIds


@pytest.fixture
async def copyFiles(pool):
    created = []
    yield created
    await pool.execute("DELETE FROM media_files WHERE id = ANY($1::int[])", created)


async def removedNames(cache):
    names = []
    for raw in await cache.lrange(plan.QUEUE_KEY, 0, -1):
        request = json.loads(raw)
        if request.get("type") == plan.REQUEST_REMOVE:
            names += request["names"]
    return names


async def test_a_lowered_cap_removes_copies_least_recently_used_first(pool, cache, copyFiles):
    # Oldest use first among the unprotected copies, then the protected copies by age.
    oldest, recent, older, newest = await insertCopies(pool, [(400, 30), (400, 1), (400, 20), (400, 0)])
    copyFiles += [oldest, recent, older, newest]
    async with pool.acquire() as conn:
        assert await nightPrepTask.trimToCap(conn, cache, 1600) == 0
        assert await nightPrepTask.trimToCap(conn, cache, 1000) == 2
        remaining = {row["file_id"] for row in await store.readyPaths(conn)}
        assert remaining == {recent, newest}
        # A cap below what the recently used copies take still holds.
        assert await nightPrepTask.trimToCap(conn, cache, 500) == 1
        assert {row["file_id"] for row in await store.readyPaths(conn)} == {newest}
        assert await store.usedBytes(conn) <= 500
    assert await removedNames(cache) == [
        f"cap0{plan.COPY_EXTENSION}",
        f"cap2{plan.COPY_EXTENSION}",
        f"cap1{plan.COPY_EXTENSION}",
    ]


async def test_the_pass_trims_to_the_cap_while_night_prep_is_off(pool, cache, copyFiles):
    copyFiles += await insertCopies(pool, [(600, 30), (600, 20)])
    async with pool.acquire() as conn:
        await poolStore.saveNightPrepSettings(conn, enabled=False, maxBytes=700)
    try:
        summary = await nightPrepTask.runNightPrep()
        assert summary["trimmed"] == 1
        async with pool.acquire() as conn:
            assert {row["file_id"] for row in await store.readyPaths(conn)} == {copyFiles[1]}
    finally:
        async with pool.acquire() as conn:
            await poolStore.saveNightPrepSettings(conn, enabled=False, maxBytes=50 * 1024**3)


async def test_saving_a_lower_cap_removes_copies_over_it_at_once(pool, cache, copyFiles):
    from app.api.v1.endpoints.compute_pool import NightPrepUpdate, saveNightPrep

    copyFiles += await insertCopies(pool, [(1024**3, 30), (1024**3, 20)])
    try:
        async with pool.acquire() as conn:
            await saveNightPrep(NightPrepUpdate(maxGb=1), conn, None)
            assert {row["file_id"] for row in await store.readyPaths(conn)} == {copyFiles[1]}
    finally:
        async with pool.acquire() as conn:
            await poolStore.saveNightPrepSettings(conn, enabled=False, maxBytes=50 * 1024**3)
