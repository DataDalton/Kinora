"""Play sessions follow the active viewer profile. Items its content filter hides are not found, its
watch limits refuse a session and stop a running one, its language preferences pick the tracks, and
its progress is kept apart from the account's other profiles."""

import json
import shutil
import subprocess
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import httpx
import pytest

from app.core.cache import getCacheClient
from app.services import profiles
from app.services.watch_progress import itemKey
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
SUBRIP = "1\n00:00:01,000 --> 00:00:03,000\nWords\n"


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    """One video with English and German audio and English and German subtitles."""
    root = tmp_path_factory.mktemp("profile-media")
    subtitle = root / "words.srt"
    subtitle.write_text(SUBRIP, encoding="utf-8")
    folder = root / "movie"
    folder.mkdir()
    path = str(folder / "Languages.mkv")
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=160x120:rate=24",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000",
            "-i",
            str(subtitle),
            "-t",
            "6",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-map",
            "1:a",
            "-map",
            "2:s",
            "-map",
            "2:s",
            "-c:v",
            "libx264",
            "-g",
            "48",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-ac",
            "2",
            "-c:s",
            "srt",
            "-metadata:s:a:0",
            "language=eng",
            "-metadata:s:a:1",
            "language=ger",
            "-metadata:s:s:0",
            "language=eng",
            "-metadata:s:s:1",
            "language=ger",
            path,
        ],
        check=True,
        capture_output=True,
    )
    yield path
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
async def movies(pool, media):
    """The same file as a family movie and a mature one."""
    ids = {}
    for key, certifications in (("family", {"US": "PG"}), ("mature", {"US": "R"})):
        ids[key] = await insertRow(
            pool,
            "movies",
            title=f"Profile {key}",
            status="downloaded",
            monitored=True,
            has_file=True,
            file_path=media,
            certifications=certifications,
        )
    profiles.clearRatingTable()
    yield ids
    await pool.execute("DELETE FROM media_files WHERE file_path = $1", media)
    await pool.execute("DELETE FROM movies WHERE id = ANY($1::int[])", list(ids.values()))
    profiles.clearRatingTable()


@pytest.fixture
async def account(pool):
    """An account with a sign-in session, its default profile and a kids profile."""
    from app.core.sessions import createSession

    userId = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('profile-player', NULL, true) RETURNING id"
    )
    async with pool.acquire() as conn:
        sessionId = await createSession(conn, userId, "Mozilla/5.0 (Windows NT 10.0) Chrome/140.0", "127.0.0.1")
        profileId = await profiles.createDefaultProfile(conn, userId, "profile-player")
    kidsId = await pool.fetchval(
        "INSERT INTO viewer_profiles (user_id, name, is_kids, max_age) VALUES ($1, 'Kid', TRUE, 12) RETURNING id",
        userId,
    )
    yield {"id": userId, "sessionId": sessionId, "profileId": profileId, "kidsId": kidsId}
    client = await getCacheClient()
    today = datetime.now().date().isoformat()
    await client.delete(profiles.watchTimeKey(profileId, today), profiles.watchTimeKey(kidsId, today))
    await pool.execute("DELETE FROM users WHERE id = $1", userId)


async def watchAs(pool, account, profileId):
    await pool.execute("UPDATE user_sessions SET profile_id = $2 WHERE id = $1::uuid", account["sessionId"], profileId)


@asynccontextmanager
async def apiAs(account):
    from app.api.v1.endpoints.auth import get_current_user, optionalCurrentUser
    from app.core.permissions import expandPermissions
    from app.main import app
    from app.schemas.user import UserWithPermissions

    now = datetime.now(timezone.utc)
    current = UserWithPermissions(
        id=account["id"],
        username="profile-player",
        is_active=True,
        permissions=sorted(expandPermissions(set(PLAY_ALL))),
        created_at=now,
        updated_at=now,
    )
    current.sessionId = account["sessionId"]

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


async def requestSession(api, movieId, **extra):
    return await api.post(
        "/playback/sessions", json={"mediaType": "movie", "mediaId": movieId, "capabilities": CHROME, **extra}
    )


async def stopSession(api, session):
    await api.post(f"/playback/sessions/{session['playSessionId']}/stop", json={"position": 1})


async def test_a_kids_profile_can_not_open_what_its_filter_hides(pool, account, movies):
    await watchAs(pool, account, account["kidsId"])
    async with apiAs(account) as api:
        hidden = await requestSession(api, movies["mature"])
        assert hidden.status_code == 404
        assert hidden.json()["detail"] == "This item is not available on this profile."
        allowed = await requestSession(api, movies["family"])
        assert allowed.status_code == 200, allowed.text
        await stopSession(api, allowed.json())
    await watchAs(pool, account, account["profileId"])
    async with apiAs(account) as api:
        adult = await requestSession(api, movies["mature"])
        assert adult.status_code == 200, adult.text
        await stopSession(api, adult.json())


async def test_a_kids_profile_can_not_mark_what_its_filter_hides(pool, account, movies):
    await watchAs(pool, account, account["kidsId"])
    try:
        async with apiAs(account) as api:
            hidden = await api.post(
                "/playback/watched", json={"mediaType": "movie", "mediaId": movies["mature"], "watched": True}
            )
            assert hidden.status_code == 404
            allowed = await api.post(
                "/playback/watched", json={"mediaType": "movie", "mediaId": movies["family"], "watched": True}
            )
            assert allowed.status_code == 200, allowed.text
            assert allowed.json()["watched"] is True
    finally:
        await watchAs(pool, account, account["profileId"])


async def test_used_up_watch_time_refuses_and_stops_playback(pool, account, movies):
    client = await getCacheClient()
    dayKey = profiles.watchTimeKey(account["kidsId"], datetime.now().date().isoformat())
    await pool.execute("UPDATE viewer_profiles SET daily_minutes = 1 WHERE id = $1", account["kidsId"])
    await watchAs(pool, account, account["kidsId"])
    async with apiAs(account) as api:
        await client.set(dayKey, "30")
        session = await requestSession(api, movies["family"])
        assert session.status_code == 200, session.text
        session = session.json()
        progressUrl = f"/playback/sessions/{session['playSessionId']}/progress"
        assert (await api.post(progressUrl, json={"position": 2, "paused": False})).status_code == 204

        await client.set(dayKey, "60")
        stopped = await api.post(progressUrl, json={"position": 3, "paused": False})
        assert stopped.status_code == 200
        assert stopped.json() == {"stop": True, "reason": "Kid has used up today's watch time. It resets at midnight."}
        assert (await api.post(progressUrl, json={"position": 4, "paused": False})).status_code == 410

        refused = await requestSession(api, movies["family"])
        assert refused.status_code == 403
        assert refused.json()["detail"] == "Kid has used up today's watch time. It resets at midnight."


async def test_profile_preferences_choose_tracks_and_progress_stays_with_the_profile(pool, account, movies):
    await pool.execute(
        "UPDATE viewer_profiles SET audio_language = 'de', subtitle_language = 'en', autoplay_next = FALSE "
        "WHERE id = $1",
        account["profileId"],
    )
    await watchAs(pool, account, account["profileId"])
    async with apiAs(account) as api:
        session = (await requestSession(api, movies["family"])).json()
        languages = {track["index"]: track["language"] for track in session["audioTracks"]}
        subtitles = {track["index"]: track["language"] for track in session["subtitleTracks"]}
        assert languages[session["selectedAudioIndex"]] in ("ger", "de")
        assert subtitles[session["selectedSubtitleIndex"]] in ("eng", "en")
        assert session["autoplayNext"] is False

        # A request naming tracks wins over the preferences.
        english = min(index for index, language in languages.items() if language in ("eng", "en"))
        chosen = (
            await requestSession(api, movies["family"], audioStreamIndex=english, subtitleStreamIndex=None)
        ).json()
        assert chosen["selectedAudioIndex"] == english
        assert chosen["selectedSubtitleIndex"] is None
        await stopSession(api, chosen)

        url = f"/playback/sessions/{session['playSessionId']}/progress"
        assert (await api.post(url, content=json.dumps({"position": 4.5, "paused": True}))).status_code == 204
        await api.post(f"/playback/sessions/{session['playSessionId']}/stop", json={})
    client = await getCacheClient()
    assert float((await client.hgetall(itemKey(account["profileId"], "movie", movies["family"])))["position"]) == 4.5
    assert await client.hgetall(itemKey(account["kidsId"], "movie", movies["family"])) == {}
    await client.delete(itemKey(account["profileId"], "movie", movies["family"]))
