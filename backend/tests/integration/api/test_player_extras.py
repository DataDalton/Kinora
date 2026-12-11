"""
Player extras end to end. Sample files are generated with ffmpeg in a temp folder and the stream
service runs in process on the same Dragonfly index. Covers the profile settings, bookmarks,
cinema mode trailers, listen mode sessions, spoiler-free sessions, prepared starts written
ahead and joined by a real session, first bytes prefetching, and clips cut, served, shared with
another account and by an expiring link, and deleted.
"""

import asyncio
import json
import os
import shutil
import subprocess
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import httpx
import pytest

from app.core.cache import getCacheClient
from app.services import profiles, watch_progress
from app.services.ffmpeg_hardware import HardwareInfo
from app.services.offline import plan
from app.services.playback import clips, prepare, records
from app.stream.main import buildAsgiApp
from app.stream.service import StreamService
from tests.integration.api.librarySupport import insertRow

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")

PLAY_ALL = ["movies.play", "shows.play", "anime.play", "playback.transcode", "playback.clips"]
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


def run(*args):
    subprocess.run(args, check=True, capture_output=True)


def lavfi(seconds: int, audio: str, path: str) -> None:
    run(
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
        "-keyint_min",
        "48",
        "-sc_threshold",
        "0",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        audio,
        "-b:a",
        "128k",
        path,
    )


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    root = tmp_path_factory.mktemp("player-extras-media")
    paths = {}
    for name, extension, audio in (("Direct", "mp4", "aac"), ("Remux", "mkv", "aac"), ("Surround", "mkv", "ac3")):
        folder = root / name
        folder.mkdir()
        paths[name] = str(folder / f"{name}.{extension}")
        lavfi(20, audio, paths[name])
    yield paths
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture(scope="module")
async def library(pool, media):
    ids = {}
    for name, trailer in (("Direct", "trailerDirect"), ("Remux", "trailerRemux"), ("Surround", None)):
        ids[name] = await insertRow(
            pool,
            "movies",
            title=f"Extras {name}",
            status="downloaded",
            monitored=True,
            has_file=True,
            file_path=media[name],
            trailer_key=trailer,
            backdrop_path="/backdrop.jpg",
        )
    showId = await insertRow(pool, "shows", title="Extras Show", status="downloaded", monitored=True)
    ids["episode"] = await insertRow(
        pool,
        "episodes",
        show_id=showId,
        season_number=1,
        episode_number=1,
        monitored=True,
        has_file=True,
        file_path=media["Direct"],
        overview="Secret things happen",
    )
    ids["show"] = showId
    yield ids
    await pool.execute(
        "DELETE FROM playback_clips WHERE media_file_id IN (SELECT id FROM media_files WHERE file_path = ANY($1::text[]))",
        list(media.values()),
    )
    await pool.execute("DELETE FROM episodes WHERE show_id = $1", showId)
    await pool.execute("DELETE FROM shows WHERE id = $1", showId)
    await pool.execute("DELETE FROM movies WHERE id = ANY($1::int[])", [ids["Direct"], ids["Remux"], ids["Surround"]])
    await pool.execute("DELETE FROM media_files WHERE file_path = ANY($1::text[])", list(media.values()))


@pytest.fixture
async def people(pool):
    """Two accounts in the viewer group, each with a sign-in session and a default profile."""
    from app.core.sessions import createSession
    from app.services.profiles import createDefaultProfile

    made = []
    for prefix in ("extras-owner", "extras-friend"):
        username = f"{prefix}-{uuid.uuid4().hex[:8]}"
        userId = await pool.fetchval(
            "INSERT INTO users (username, hashed_password, is_active) VALUES ($1, NULL, true) RETURNING id", username
        )
        await pool.execute(
            "INSERT INTO user_groups (user_id, group_id) SELECT $1, id FROM permission_groups WHERE name = 'viewer'",
            userId,
        )
        async with pool.acquire() as conn:
            sessionId = await createSession(conn, userId, "Mozilla/5.0 (Windows NT 10.0) Chrome/140.0", "127.0.0.1")
            profileId = await createDefaultProfile(conn, userId, username)
        made.append({"id": userId, "username": username, "sessionId": sessionId, "profileId": profileId})
    yield made
    for person in made:
        await pool.execute("DELETE FROM playback_clips WHERE user_id = $1", person["id"])
        await pool.execute("DELETE FROM user_groups WHERE user_id = $1", person["id"])
        await pool.execute("DELETE FROM users WHERE id = $1", person["id"])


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


@asynccontextmanager
async def anonymous():
    from app.main import app

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://kinora.test/api/v1"
    ) as client:
        yield client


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
        transport=httpx.ASGITransport(app=buildAsgiApp(service)), base_url="http://kinora.test", timeout=120
    ) as client:
        client.service = service
        yield client
    await service.shutdown()


@pytest.fixture(autouse=True)
async def emptyQueues():
    cache = await getCacheClient()
    keys = (plan.QUEUE_KEY, plan.RESULTS_KEY, plan.PROGRESS_KEY, clips.CLIP_RESULTS_KEY, prepare.STREAM_REQUESTS_KEY)
    await cache.delete(*keys)
    yield
    await cache.delete(*keys)


async def startSession(api, mediaType, mediaId, capabilities=CHROME, **extra):
    response = await api.post(
        "/playback/sessions", json={"mediaType": mediaType, "mediaId": mediaId, "capabilities": capabilities, **extra}
    )
    assert response.status_code == 200, response.text
    return response.json()


def ffprobe(content: bytes) -> dict:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", "-"],
        input=content,
        capture_output=True,
        check=True,
    )
    return json.loads(result.stdout)


async def test_profile_saves_the_player_extras(people):
    owner = people[0]
    async with apiAs(owner, PLAY_ALL) as api:
        changed = await api.patch(
            f"/profiles/{owner['profileId']}", json={"ambientMode": True, "spoilerFree": True, "cinemaTrailers": 2}
        )
        assert changed.status_code == 200, changed.text
        body = changed.json()
        assert (body["ambientMode"], body["spoilerFree"], body["cinemaTrailers"]) == (True, True, 2)
        active = (await api.get("/profiles/active")).json()
        assert active["cinemaTrailers"] == 2 and active["ambientMode"]
        assert (await api.patch(f"/profiles/{owner['profileId']}", json={"cinemaTrailers": 4})).status_code == 422
        assert (await api.patch(f"/profiles/{owner['profileId']}", json={"spoilerFree": None})).status_code == 422


async def test_bookmarks_belong_to_the_profile(people, library):
    owner, friend = people
    movie = library["Direct"]
    async with apiAs(owner, PLAY_ALL) as api:
        first = await api.post(
            "/playback/bookmarks",
            json={"mediaType": "movie", "mediaId": movie, "position": 12.5, "note": "  Big moment "},
        )
        assert first.status_code == 201, first.text
        assert first.json()["note"] == "Big moment"
        second = await api.post("/playback/bookmarks", json={"mediaType": "movie", "mediaId": movie, "position": 3})
        assert second.json()["note"] is None
        listed = (await api.get("/playback/bookmarks", params={"mediaType": "movie", "mediaId": movie})).json()
        assert [entry["position"] for entry in listed["bookmarks"]] == [3.0, 12.5]
        recent = (await api.get("/playback/bookmarks/recent")).json()
        assert recent["bookmarks"][0]["id"] == second.json()["id"]
        assert (
            recent["bookmarks"][0]["title"] == "Extras Direct"
            and recent["bookmarks"][0]["imagePath"] == "/backdrop.jpg"
        )
        renamed = await api.patch(f"/playback/bookmarks/{second.json()['id']}", json={"note": "Start"})
        assert renamed.json()["note"] == "Start"
        refused = await api.post("/playback/bookmarks", json={"mediaType": "track", "mediaId": 1, "position": 1})
        assert refused.status_code == 422
    async with apiAs(friend, PLAY_ALL) as api:
        assert (await api.get("/playback/bookmarks", params={"mediaType": "movie", "mediaId": movie})).json() == {
            "bookmarks": []
        }
        assert (await api.delete(f"/playback/bookmarks/{first.json()['id']}")).status_code == 404
    async with apiAs(owner, ["shows.play"]) as api:
        assert (
            await api.get("/playback/bookmarks", params={"mediaType": "movie", "mediaId": movie})
        ).status_code == 403
        assert (await api.get("/playback/bookmarks/recent")).json()["bookmarks"] == []
    async with apiAs(owner, PLAY_ALL) as api:
        assert (await api.delete(f"/playback/bookmarks/{first.json()['id']}")).status_code == 204
        listed = (await api.get("/playback/bookmarks", params={"mediaType": "movie", "mediaId": movie})).json()
        assert len(listed["bookmarks"]) == 1


async def test_cinema_mode_plays_unwatched_trailers(pool, people, library, monkeypatch):
    owner = people[0]
    async with apiAs(owner, PLAY_ALL) as api:
        off = (await api.get(f"/playback/cinema/{library['Surround']}")).json()
        assert off == {"trailers": []}
        await api.patch(f"/profiles/{owner['profileId']}", json={"cinemaTrailers": 3})
        before = (await api.get(f"/playback/cinema/{library['Surround']}")).json()["trailers"]
        assert {entry["trailerKey"] for entry in before} >= {"trailerDirect", "trailerRemux"}
        await api.post("/playback/watched", json={"mediaType": "movie", "mediaId": library["Direct"], "watched": True})
        after = (await api.get(f"/playback/cinema/{library['Remux']}")).json()["trailers"]
        keys = {entry["trailerKey"] for entry in after}
        assert "trailerDirect" not in keys and "trailerRemux" not in keys

        async def resumesPartway(conn, profileId, mediaType, mediaId):
            return 300.0

        monkeypatch.setattr(watch_progress, "resumePosition", resumesPartway)
        assert (await api.get(f"/playback/cinema/{library['Surround']}")).json() == {"trailers": []}
    async with apiAs(owner, ["shows.play"]) as api:
        assert (await api.get(f"/playback/cinema/{library['Remux']}")).status_code == 403


async def test_listen_mode_streams_the_audio_only(people, library, stream):
    owner = people[0]
    async with apiAs(owner, PLAY_ALL) as api:
        copied = await startSession(api, "movie", library["Direct"], audioOnly=True)
        converted = await startSession(api, "movie", library["Surround"], audioOnly=True)
        normal = await startSession(api, "movie", library["Direct"])
    assert copied["listen"] and copied["method"] == "audio" and copied["streamType"] == "hls"
    assert copied["video"] is None and "as it is stored" in copied["reasons"][0]
    assert "converted from Dolby Digital to AAC stereo" in converted["reasons"][0]
    assert not normal["listen"] and normal["method"] == "direct"
    master = await stream.get(converted["streamUrl"])
    assert master.status_code == 200
    base = converted["streamUrl"].split("?", 1)[0].rsplit("/", 1)[0]
    variant = next(line for line in master.text.splitlines() if line and not line.startswith("#"))
    playlist = (await stream.get(f"{base}/{variant}")).text
    variantBase = f"{base}/{variant.split('/', 1)[0]}"
    init = await stream.get(
        f"{variantBase}/{next(line for line in playlist.splitlines() if line.startswith('#EXT-X-MAP')).split(chr(34))[1]}"
    )
    first = await stream.get(
        f"{variantBase}/{next(line for line in playlist.splitlines() if line and not line.startswith('#'))}"
    )
    assert init.status_code == 200 and first.status_code == 200
    kinds = {entry["codec_type"]: entry["codec_name"] for entry in ffprobe(init.content + first.content)["streams"]}
    assert kinds == {"audio": "aac"}


async def test_spoiler_free_marks_unwatched_episodes(pool, people, library):
    owner = people[0]
    async with apiAs(owner, PLAY_ALL) as api:
        plain = await startSession(api, "episode", library["episode"])
        assert plain["spoilerFree"] is False and plain["ambientMode"] is False
        await api.patch(f"/profiles/{owner['profileId']}", json={"spoilerFree": True, "ambientMode": True})
        hidden = await startSession(api, "episode", library["episode"])
        assert hidden["spoilerFree"] is True and hidden["ambientMode"] is True
        await api.post(
            "/playback/watched", json={"mediaType": "episode", "mediaId": library["episode"], "watched": True}
        )
        watched = await startSession(api, "episode", library["episode"])
        assert watched["spoilerFree"] is False


async def test_prepared_start_writes_segments_a_session_joins(pool, people, library, stream):
    owner = people[0]
    service = stream.service
    cache = await getCacheClient()
    async with pool.acquire() as conn:
        profile = await profiles.profileOf(conn, owner["id"], owner["profileId"])
        planned = await prepare.planSession(
            conn,
            cache,
            userId=owner["id"],
            permissions=set(PLAY_ALL),
            profile=profile,
            mediaType="movie",
            mediaId=library["Remux"],
            capabilities=CHROME,
            clientAddress="127.0.0.1",
            startPosition=8.0,
        )
    record, chosen = planned
    assert chosen.method == "remux" and record["warm"]
    await prepare.saveWarmRecord(cache, record, prepare.WARM_RECORD_SECONDS)
    ready = await service.warm(record["playSessionId"], 2)
    assert ready == 2
    assert not await cache.exists(records.sessionKey(record["playSessionId"]))
    folders = os.listdir(service.renditionsDir)
    assert len(folders) == 1
    written = sorted(
        name for name in os.listdir(os.path.join(service.renditionsDir, folders[0])) if name.endswith(".m4s")
    )
    assert len(written) >= 2
    before = {name: os.stat(os.path.join(service.renditionsDir, folders[0], name)).st_mtime_ns for name in written}

    async with apiAs(owner, PLAY_ALL) as api:
        session = await startSession(api, "movie", library["Remux"], startPosition=8.0)
    assert session["method"] == "remux"
    master = await stream.get(session["streamUrl"])
    assert master.status_code == 200
    assert os.listdir(service.renditionsDir) == folders
    for name, mtime in before.items():
        assert os.stat(os.path.join(service.renditionsDir, folders[0], name)).st_mtime_ns == mtime


async def test_warm_records_stay_out_of_the_dashboard(pool, people, library):
    from app.api.v1.endpoints.playback_activity import liveRecords

    owner = people[0]
    cache = await getCacheClient()
    async with pool.acquire() as conn:
        profile = await profiles.profileOf(conn, owner["id"], owner["profileId"])
        record, _chosen = await prepare.planSession(
            conn,
            cache,
            userId=owner["id"],
            permissions=set(PLAY_ALL),
            profile=profile,
            mediaType="movie",
            mediaId=library["Remux"],
            capabilities=CHROME,
            clientAddress="127.0.0.1",
        )
    await prepare.saveWarmRecord(cache, record, 30)
    try:
        assert record["playSessionId"] not in {entry["playSessionId"] for entry in await liveRecords(cache)}
    finally:
        await records.endRecord(cache, record)


async def test_prefetch_sends_first_bytes_or_queues_a_prepared_start(pool, people, library, media, stream):
    owner = people[0]
    cache = await getCacheClient()
    for prefix in (prepare.PREFETCH_PREFIX, prepare.PREPARED_PREFIX):
        stale = [key async for key in cache.scan_iter(match=f"{prefix}*")]
        if stale:
            await cache.delete(*stale)
    async with apiAs(owner, PLAY_ALL) as api:
        direct = (
            await api.post(
                "/playback/prefetch", json={"mediaType": "movie", "mediaId": library["Direct"], "capabilities": CHROME}
            )
        ).json()
        assert direct["method"] == "direct" and direct["firstBytesUrl"]
        part = await stream.get(direct["firstBytesUrl"], headers={"Range": "bytes=0-1023"})
        assert part.status_code == 206 and part.content == open(media["Direct"], "rb").read()[:1024]
        again = (
            await api.post(
                "/playback/prefetch", json={"mediaType": "movie", "mediaId": library["Direct"], "capabilities": CHROME}
            )
        ).json()
        assert again["firstBytesUrl"] is None
        streamed = (
            await api.post(
                "/playback/prefetch", json={"mediaType": "movie", "mediaId": library["Remux"], "capabilities": CHROME}
            )
        ).json()
        assert streamed["method"] == "remux" and streamed["prepared"]
    queued = [json.loads(raw) for raw in await cache.lrange(prepare.STREAM_REQUESTS_KEY, 0, -1)]
    assert queued and queued[-1]["type"] == "warm"
    await stream.service.takeRequests()
    for _ in range(300):
        if not await cache.exists(records.sessionKey(queued[-1]["playSessionId"])):
            break
        await asyncio.sleep(0.1)
    assert not await cache.exists(records.sessionKey(queued[-1]["playSessionId"]))


async def test_clips_are_cut_served_shared_and_deleted(pool, people, library, stream):
    owner, friend = people
    service = stream.service
    async with apiAs(owner, PLAY_ALL) as api:
        tooLong = await api.post(
            "/playback/clips", json={"mediaType": "movie", "mediaId": library["Direct"], "start": 0, "duration": 61}
        )
        assert tooLong.status_code == 400 and "at most 60 seconds" in tooLong.json()["detail"]
        created = await api.post(
            "/playback/clips",
            json={"mediaType": "movie", "mediaId": library["Direct"], "start": 4, "duration": 3, "title": "Wave"},
        )
        assert created.status_code == 201, created.text
        clip = created.json()
        assert clip["status"] == "queued" and clip["fileUrl"] is None and clip["mine"]
        while await (await getCacheClient()).llen(plan.QUEUE_KEY):
            await service.offline.takeOne()
        listed = (await api.get("/playback/clips")).json()
        ready = next(entry for entry in listed["mine"] if entry["id"] == clip["id"])
        assert ready["status"] == "ready" and ready["fileUrl"].startswith(f"/stream/clips/{clip['id']}/file?t=")
        assert listed["maxSeconds"] == 60 and listed["canCreate"]
        file = await stream.get(ready["fileUrl"])
        assert file.status_code == 200 and file.headers["content-type"] == "video/mp4"
        probe = ffprobe(file.content)
        assert 2.5 <= float(probe["format"]["duration"]) <= 3.6
        assert {entry["codec_name"] for entry in probe["streams"]} == {"h264", "aac"}
        forged = await stream.get(ready["fileUrl"].replace(f"/clips/{clip['id']}/", f"/clips/{clip['id'] + 1}/"))
        assert forged.status_code == 401

        candidates = (await api.get("/playback/clips/people")).json()["users"]
        assert friend["id"] in {person["id"] for person in candidates}
        shared = await api.post(f"/playback/clips/{clip['id']}/shares", json={"userId": friend["id"]})
        assert shared.status_code == 200 and shared.json()["sharedWith"][0]["id"] == friend["id"]
        linked = (await api.post(f"/playback/clips/{clip['id']}/link", json={"hours": 2})).json()
        assert linked["link"]["path"].startswith(f"/clip/{clip['id']}.")
    token = linked["link"]["path"].rsplit("/", 1)[1]

    async with apiAs(friend, ["movies.play"]) as api:
        theirs = (await api.get("/playback/clips")).json()
        assert [entry["id"] for entry in theirs["shared"]] == [clip["id"]] and theirs["mine"] == []
        assert theirs["shared"][0]["sharedWith"] == [] and theirs["shared"][0]["link"] is None
        assert not theirs["canCreate"]
        refused = await api.post(
            "/playback/clips", json={"mediaType": "movie", "mediaId": library["Direct"], "start": 0, "duration": 2}
        )
        assert refused.status_code == 403
        assert (await api.delete(f"/playback/clips/{clip['id']}")).status_code == 404

    async with anonymous() as public:
        opened = await public.get(f"/clips/link/{token}")
        assert opened.status_code == 200 and opened.json()["title"] == "Wave"
        assert (await stream.get(opened.json()["fileUrl"])).status_code == 200
        assert (await public.get(f"/clips/link/{clip['id']}.{'A' * 32}")).status_code == 404

    async with apiAs(owner, PLAY_ALL) as api:
        closed = (await api.delete(f"/playback/clips/{clip['id']}/link")).json()
        assert closed["link"] is None
    async with anonymous() as public:
        assert (await public.get(f"/clips/link/{token}")).status_code == 404

    key = await pool.fetchval("SELECT rendition_key FROM playback_clips WHERE id = $1", clip["id"])
    folder = os.path.join(service.offline.folder, key)
    assert os.path.isdir(folder)
    async with apiAs(owner, PLAY_ALL) as api:
        assert (await api.delete(f"/playback/clips/{clip['id']}")).status_code == 204
    while await (await getCacheClient()).llen(plan.QUEUE_KEY):
        await service.offline.takeOne()
    assert not os.path.isdir(folder)


async def test_a_clip_cut_lost_to_a_stream_restart_is_cut_again_once(pool, people, library, stream):
    owner = people[0]
    service = stream.service
    cache = await getCacheClient()
    async with apiAs(owner, PLAY_ALL) as api:
        made = await api.post(
            "/playback/clips", json={"mediaType": "movie", "mediaId": library["Direct"], "start": 2, "duration": 3}
        )
        assert made.status_code == 201, made.text
        clip = made.json()
        # A restart between taking the request and writing the result leaves nothing behind.
        await cache.delete(plan.QUEUE_KEY, plan.PROGRESS_KEY)
        listed = (await api.get("/playback/clips")).json()
        assert listed["mine"][0]["status"] == "queued", "a fresh clip is not counted as lost"
        await pool.execute(
            "UPDATE playback_clips SET created_at = NOW() - make_interval(secs => $2) WHERE id = $1",
            clip["id"],
            float(clips.LOST_SECONDS + 60),
        )
        listed = (await api.get("/playback/clips")).json()
        assert listed["mine"][0]["status"] == "queued"
        retried = await pool.fetchval("SELECT request_id FROM playback_clips WHERE id = $1", clip["id"])
        assert retried.startswith(clips.RETRY_PREFIX)
        assert await cache.llen(plan.QUEUE_KEY) == 1
        await service.offline.takeOne()
        ready = (await api.get("/playback/clips")).json()["mine"][0]
        assert ready["status"] == "ready", ready
        assert (await stream.get(ready["fileUrl"])).status_code == 200

        again = (
            await api.post(
                "/playback/clips",
                json={"mediaType": "movie", "mediaId": library["Direct"], "start": 4, "duration": 3},
            )
        ).json()
        await pool.execute(
            "UPDATE playback_clips SET request_id = $2, created_at = NOW() - make_interval(secs => $3) WHERE id = $1",
            again["id"],
            clips.RETRY_PREFIX + "lost",
            float(clips.LOST_SECONDS + 60),
        )
        await cache.delete(plan.QUEUE_KEY, plan.PROGRESS_KEY)
        failed = next(
            entry for entry in (await api.get("/playback/clips")).json()["mine"] if entry["id"] == again["id"]
        )
        assert failed["status"] == "failed" and failed["error"] == clips.LOST_ERROR
        assert await cache.llen(plan.QUEUE_KEY) == 0


def imageSize(content: bytes) -> tuple:
    [video] = [entry for entry in ffprobe(content)["streams"] if entry["codec_type"] == "video"]
    return video["width"], video["height"]


async def test_frame_links_take_one_frame_from_the_file_and_cache_it(people, library, stream):
    owner = people[0]
    async with apiAs(owner, PLAY_ALL) as api:
        response = await api.get(f"/playback/frames/movie/{library['Direct']}", params={"at": 7.6})
        assert response.status_code == 200, response.text
        url = response.json()["url"]
        assert url.startswith("/stream/frames/") and "/7.webp?v=" in url
        picture = await stream.get(url)
        assert picture.status_code == 200, picture.text
        assert picture.headers["content-type"] == "image/webp"
        assert "immutable" in picture.headers["cache-control"]
        assert imageSize(picture.content) == (640, 480)
        folder = os.path.join(stream.service.frames.folder, url.split("v=", 1)[1].split("&", 1)[0])
        assert os.listdir(folder) == ["7.webp"]
        again = await stream.get(url)
        assert again.content == picture.content

        late = await api.get(f"/playback/frames/movie/{library['Direct']}", params={"at": 500})
        assert "/19.webp?v=" in late.json()["url"], "a time past the end shows the last second"

        fileId = int(url.split("/")[3])
        forged = await stream.get(url.replace(f"/frames/{fileId}/", f"/frames/{fileId + 1}/"))
        assert forged.status_code == 401, "the token names another file"
        unsigned = await stream.get(url.split("&t=", 1)[0])
        assert unsigned.status_code == 401
        stale = await stream.get(url.replace("v=", "v=old"))
        assert stale.status_code == 404


async def test_frame_links_crop_the_thumbnail_sheet_when_it_exists(pool, people, library, media, stream):
    from app.services.media_analysis import store, thumbnails

    owner = people[0]
    async with apiAs(owner, PLAY_ALL) as api:
        first = await api.get(f"/playback/frames/movie/{library['Remux']}", params={"at": 1})
        assert first.status_code == 200, first.text
        fileId = await pool.fetchval("SELECT id FROM media_files WHERE file_path = $1", media["Remux"])
        key = thumbnails.keyForPath(fileId, media["Remux"])
        layout = thumbnails.SheetLayout(5, 2, 2, 160, 120)
        sheets = os.path.join(stream.service.cacheDir, thumbnails.FOLDER, key)
        os.makedirs(sheets)
        run(
            "ffmpeg",
            "-v",
            "error",
            "-i",
            media["Remux"],
            "-vf",
            "fps=1/5,scale=160:120,tile=2x2",
            "-frames:v",
            "1",
            "-c:v",
            "libwebp",
            "-update",
            "1",
            os.path.join(sheets, "0.webp"),
        )
        await store.saveThumbnails(pool, fileId, layout, 1, key, os.path.getsize(media["Remux"]))
        try:
            response = await api.get(f"/playback/frames/movie/{library['Remux']}", params={"at": 12})
            url = response.json()["url"]
            stream.service.frames._sources.clear()
            picture = await stream.get(url)
            assert picture.status_code == 200, picture.text
            assert imageSize(picture.content) == (160, 120), "the tile is cut out of the sheet"
        finally:
            await pool.execute("DELETE FROM media_thumbnails WHERE media_file_id = $1", fileId)


async def test_frame_links_follow_the_content_filter_and_the_play_permission(pool, people, library):
    owner = people[0]
    items = [
        {"mediaType": "movie", "mediaId": library["Direct"], "at": 3},
        {"mediaType": "episode", "mediaId": library["episode"], "at": 4},
        {"mediaType": "movie", "mediaId": 0, "at": 1},
    ]
    async with apiAs(owner, PLAY_ALL) as api:
        batch = await api.post("/playback/frames", json={"items": items})
        assert batch.status_code == 200, batch.text
        direct, episode, missing = batch.json()["frames"]
        assert "/3.webp?v=" in direct and "/4.webp?v=" in episode and missing is None
        await pool.execute("UPDATE viewer_profiles SET is_kids = TRUE WHERE id = $1", owner["profileId"])
        try:
            hidden = await api.get(f"/playback/frames/movie/{library['Direct']}", params={"at": 3})
            assert hidden.status_code == 404, "an unrated movie is hidden on a kids profile"
            batch = await api.post("/playback/frames", json={"items": items})
            assert batch.json()["frames"] == [None, None, None]
        finally:
            await pool.execute("UPDATE viewer_profiles SET is_kids = FALSE WHERE id = $1", owner["profileId"])
    async with apiAs(owner, ["shows.play"]) as api:
        refused = await api.get(f"/playback/frames/movie/{library['Direct']}", params={"at": 3})
        assert refused.status_code == 403
        batch = await api.post("/playback/frames", json={"items": items})
        assert batch.json()["frames"][0] is None and batch.json()["frames"][1] is not None


async def test_episodes_without_a_still_get_a_cover_frame_in_the_show_detail_and_rows(
    pool, people, library, media, stream
):
    from app.services import media_files
    from app.services.playback.frame_links import COVER_SHARE
    from tests.integration.api.watchSupport import setProgress

    owner = people[0]
    showId = library["show"]
    second = await insertRow(
        pool,
        "episodes",
        show_id=showId,
        season_number=1,
        episode_number=2,
        monitored=True,
        has_file=True,
        file_path=media["Remux"],
    )
    stilled = await insertRow(
        pool,
        "episodes",
        show_id=showId,
        season_number=1,
        episode_number=3,
        monitored=True,
        has_file=True,
        file_path=media["Surround"],
        still_path="/still3.jpg",
    )
    missing = await insertRow(
        pool, "episodes", show_id=showId, season_number=1, episode_number=4, monitored=True, has_file=False
    )
    added = [second, stilled, missing]
    async with pool.acquire() as conn:
        for episodeId in (library["episode"], second, stilled):
            await media_files.playableFiles(conn, "episode", episodeId)
    remuxFile = await pool.fetchval("SELECT id FROM media_files WHERE file_path = $1", media["Remux"])
    shareSecond = int(20 * COVER_SHARE)
    try:
        async with apiAs(owner, PLAY_ALL) as api:
            detail = (await api.get(f"/watch/item/show/{showId}")).json()
            episodes = {episode["id"]: episode for episode in detail["seasons"][0]["episodes"]}
            first = episodes[library["episode"]]["frameUrl"]
            assert first.startswith("/stream/frames/") and f"/{shareSecond}.webp?v=" in first
            assert f"/{shareSecond}.webp?v=" in episodes[second]["frameUrl"]
            assert episodes[stilled]["frameUrl"] is None, "the TMDB still is shown instead"
            assert episodes[missing]["frameUrl"] is None, "an episode without a file keeps the placeholder"
            picture = await stream.get(first)
            assert picture.status_code == 200, picture.text
            assert picture.headers["content-type"] == "image/webp"

            await setProgress(pool, owner["profileId"], "episode", library["episode"], 90, 2500)
            continuing = (await api.get("/watch/rows/continue")).json()["items"]
            card = next(card for card in continuing if card["id"] == library["episode"])
            assert f"/{shareSecond}.webp?v=" in card["frameUrl"]

            await pool.execute(
                "INSERT INTO media_markers (media_file_id, kind, start_seconds, end_seconds, confidence, source) "
                "VALUES ($1, 'intro', 0, 4, 1.0, 'manual')",
                remuxFile,
            )
            await setProgress(pool, owner["profileId"], "episode", library["episode"], 2500, 2500, watched=True)
            nextUp = (await api.get("/watch/rows/nextup")).json()["items"]
            card = next(card for card in nextUp if card["id"] == second)
            assert "/19.webp?v=" in card["frameUrl"], "the frame comes after the intro, inside the file"
    finally:
        await pool.execute("DELETE FROM media_markers WHERE media_file_id = $1", remuxFile)
        await pool.execute("DELETE FROM watch_progress WHERE profile_id = $1", owner["profileId"])
        await pool.execute("DELETE FROM episodes WHERE id = ANY($1::int[])", added)
