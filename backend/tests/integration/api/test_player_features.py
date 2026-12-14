"""
Player settings, loudness, server audio and screenshots through the API.

A profile keeps partial player settings and saved equalizer presets, a title keeps an audio and
picture override, and a play session answers with both merged, the profile's presets, the
loudness of its audio track once measured and the frame rate. A session asking for serverAudio
converts only the audio to Dolby Digital through the filter chain, and the stream command built
from its record writes AC-3 into the stream. Screenshots are taken from the session's file at
full size, with a PGS subtitle drawn at its own time, then listed, served and deleted. Deleting
an account removes its screenshot files.
"""

import os
import shutil
import subprocess

import pytest

from app.api.v1.endpoints import screenshots as screenshotRoutes
from app.core.cache import getCacheClient
from app.core.config import settings
from app.services import media_files
from app.services.ffmpeg_hardware import assumedHardware
from app.services.media_analysis import loudness
from app.services.playback import player_settings, records
from app.stream import commands
from tests.integration.api.librarySupport import insertRow
from tests.integration.apiSupport import systemAdminClient  # noqa: F401
from tests.integration.api.subtitleMedia import pgsDisplaySets, run, srtText
from tests.integration.api.test_profile_playback import (  # noqa: F401
    CHROME,
    account,
    apiAs,
    stopSession,
    watchAs,
)

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")

WIDTH, HEIGHT = 320, 240
DURATION = 62
CUE = (2.0, 5.0)
# Where pgsDisplaySets draws its white rectangle on a WIDTH by HEIGHT picture.
RECTANGLE = (100, 210, 220, 230)
SURROUND = "|".join(["0.2*sin(440*2*PI*t)"] * 3 + ["0"] + ["0.2*sin(660*2*PI*t)"] * 2)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    """A black film with English 5.1 audio, a SubRip and a PGS subtitle showing from CUE start to end."""
    root = tmp_path_factory.mktemp("player-features")
    srt = root / "words.srt"
    srt.write_text(srtText([CUE]), encoding="utf-8")
    sup = root / "boxes.sup"
    sup.write_bytes(pgsDisplaySets([CUE], WIDTH, HEIGHT))
    # The apostrophe and the comma check the escaping of the subtitle filter's file name.
    path = str(root / "It's here, again.mkv")
    # -copyts keeps the subtitle files' own times, which would otherwise move to start at zero.
    run(
        "-copyts",
        "-f",
        "lavfi",
        "-i",
        f"color=black:size={WIDTH}x{HEIGHT}:rate=10",
        "-f",
        "lavfi",
        "-i",
        f"aevalsrc={SURROUND}:c=5.1:s=48000",
        "-i",
        str(srt),
        "-i",
        str(sup),
        "-t",
        str(DURATION),
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-map",
        "2:s",
        "-map",
        "3:s",
        "-c:v",
        "libx264",
        "-g",
        "10",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-c:s:0",
        "srt",
        "-c:s:1",
        "copy",
        "-metadata:s:a:0",
        "language=eng",
        "-metadata:s:s:0",
        "language=eng",
        "-metadata:s:s:1",
        "language=eng",
        path,
    )
    yield path
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
async def movie(pool, media):
    movieId = await insertRow(
        pool, "movies", title="Feature Film", status="downloaded", monitored=True, has_file=True, file_path=media
    )
    yield movieId
    await pool.execute("DELETE FROM media_files WHERE file_path = $1", media)
    await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


async def startSession(api, movieId, **extra):
    answer = await api.post(
        "/playback/sessions", json={"mediaType": "movie", "mediaId": movieId, "capabilities": CHROME, **extra}
    )
    assert answer.status_code == 200, answer.text
    return answer.json()


async def test_a_profile_keeps_partial_settings_and_presets(pool, account):
    await watchAs(pool, account, account["profileId"])
    profileId = account["profileId"]
    async with apiAs(account) as api:
        listed = (await api.get("/profiles")).json()
        own = next(profile for profile in listed if profile["id"] == profileId)
        assert own["playerSettings"] == player_settings.DEFAULT_SETTINGS
        assert own["eqPresets"] == []

        changed = await api.patch(
            f"/profiles/{profileId}",
            json={"playerSettings": {"audio": {"boost": 150, "dialog": "high"}, "music": {"shuffle": True}}},
        )
        assert changed.status_code == 200, changed.text
        settings_ = changed.json()["playerSettings"]
        assert settings_["audio"]["boost"] == 150 and settings_["audio"]["dialog"] == "high"
        assert settings_["music"]["shuffle"] is True
        assert settings_["picture"] == player_settings.DEFAULT_SETTINGS["picture"]

        changed = await api.patch(f"/profiles/{profileId}", json={"playerSettings": {"audio": {"boost": None}}})
        assert changed.json()["playerSettings"]["audio"]["boost"] == 100
        assert changed.json()["playerSettings"]["audio"]["dialog"] == "high"
        stored = await pool.fetchval("SELECT player_settings FROM viewer_profiles WHERE id = $1", profileId)
        assert stored == {"audio": {"dialog": "high"}, "music": {"shuffle": True}}

        for body in (
            {"playerSettings": {"audio": {"boost": 250}}},
            {"playerSettings": {"audio": {"delayMs": 10}}},
            {"playerSettings": {"picture": {"aspect": "wide"}}},
            {"playerSettings": {"subtitles": {"size": 1}}},
            {"eqPresets": [{"id": "a", "name": "A", "bands": [0] * 10}] * 2},
            {"eqPresets": [{"id": f"p{n}", "name": "P", "bands": [0] * 10} for n in range(21)]},
        ):
            refused = await api.patch(f"/profiles/{profileId}", json=body)
            assert refused.status_code == 422, (body, refused.text)

        warm = {"id": "warm", "name": "Warm", "bands": [3, 2, 1, 0, 0, 0, 0, -1, -2, -3]}
        changed = await api.patch(f"/profiles/{profileId}", json={"eqPresets": [warm]})
        assert changed.json()["eqPresets"] == [{**warm, "bands": [float(gain) for gain in warm["bands"]]}]

        reset = await api.patch(f"/profiles/{profileId}", json={"playerSettings": None, "eqPresets": None})
        assert reset.json()["playerSettings"] == player_settings.DEFAULT_SETTINGS
        assert reset.json()["eqPresets"] == []
        row = await pool.fetchrow("SELECT player_settings, eq_presets FROM viewer_profiles WHERE id = $1", profileId)
        assert (row["player_settings"], row["eq_presets"]) == (None, None)


async def test_a_session_merges_the_title_override_and_reports_loudness(pool, account, movie):
    await watchAs(pool, account, account["profileId"])
    preset = {"id": "film", "name": "Film", "bands": [1.0] * 10}
    async with apiAs(account) as api:
        await api.patch(
            f"/profiles/{account['profileId']}",
            json={"playerSettings": {"audio": {"boost": 150, "night": "light"}}, "eqPresets": [preset]},
        )
        session = await startSession(api, movie)
        await stopSession(api, session)
        assert session["playerSettings"]["audio"]["boost"] == 150
        assert session["playerSettingsRemembered"] is False
        assert session["eqPresets"] == [preset]
        assert session["loudness"] is None
        assert session["video"]["frameRate"] == pytest.approx(10.0)

        override = {"audio": {"boost": 120}, "picture": {"contrast": 10}}
        saved = await api.put(f"/playback/show-preferences/movie/{movie}", json={"playerSettings": override})
        assert saved.status_code == 200, saved.text
        assert saved.json()["playerSettings"] == override
        refused = await api.put(
            f"/playback/show-preferences/movie/{movie}", json={"playerSettings": {"music": {"shuffle": True}}}
        )
        assert refused.status_code == 422

        fileId = await pool.fetchval(
            "SELECT id FROM media_files WHERE file_path = (SELECT file_path FROM movies " "WHERE id = $1)", movie
        )
        targets = await loudness.targetsOfFile(pool, fileId)
        assert [target.streamIndex for target in targets] == [1]
        measured = await loudness.measure(pool, targets[0])
        assert measured["status"] == "measured", measured

        session = await startSession(api, movie)
        await stopSession(api, session)
        assert session["playerSettings"]["audio"]["boost"] == 120
        assert session["playerSettings"]["audio"]["night"] == "light"
        assert session["playerSettings"]["picture"]["contrast"] == 10
        assert session["playerSettingsRemembered"] is True
        assert session["showPreferences"] is None
        assert set(session["loudness"]) == {"integrated", "truePeak", "range"}
        assert -40 < session["loudness"]["integrated"] < 0
        print(f"\nMeasured loudness of the generated 5.1 track: {session['loudness']}")

        saved = await api.put(
            f"/playback/show-preferences/movie/{movie}", json={"playerSettings": {"audio": {"boost": None}}}
        )
        assert saved.json()["playerSettings"] == {"picture": {"contrast": 10}}
        forgotten = await api.put(f"/playback/show-preferences/movie/{movie}", json={"playerSettings": None})
        assert forgotten.json()["playerSettings"] is None
        assert (await api.get(f"/playback/show-preferences/movie/{movie}")).json()["playerSettings"] is None
        session = await startSession(api, movie)
        await stopSession(api, session)
        assert session["playerSettingsRemembered"] is False
        assert session["playerSettings"]["audio"]["boost"] == 150
        await api.patch(f"/profiles/{account['profileId']}", json={"playerSettings": None, "eqPresets": None})


async def test_loudness_measures_the_primary_track_of_every_file_first(pool):
    def streams(defaultIndex):
        entries = [{"index": 0, "type": "video", "codec": "h264"}]
        for index in (1, 2):
            entries.append({"index": index, "type": "audio", "codec": "aac", "default": index == defaultIndex})
        entries.append({"index": None, "type": "subtitle", "external": True})
        return entries

    ids = []
    for name, defaultIndex in (("first", 2), ("second", None)):
        ids.append(
            await insertRow(
                pool,
                "media_files",
                media_type="movie",
                media_id=1,
                file_path=f"/nowhere/loudness-{name}.mkv",
                file_size=1000,
                duration_seconds=600.0,
                probe_version=media_files.PROBE_VERSION,
                streams=streams(defaultIndex),
            )
        )
    try:
        due = [
            (target.fileId, target.streamIndex)
            for target in await loudness.candidates(pool, 500)
            if target.fileId in ids
        ]
        first, second = ids
        assert due == [(second, 1), (first, 2), (second, 2), (first, 1)]
        missing = await loudness.measure(pool, (await loudness.targetsOfFile(pool, first))[0])
        assert missing["status"] == "missing"
        due = [(t.fileId, t.streamIndex) for t in await loudness.candidates(pool, 500) if t.fileId in ids]
        assert (first, 2) not in due
        assert await loudness.loudnessFor(pool, first, 2) is None
    finally:
        await pool.execute("DELETE FROM media_files WHERE id = ANY($1::int[])", ids)


async def test_server_audio_converts_only_the_audio_to_dolby_digital(pool, account, movie, tmp_path):
    await watchAs(pool, account, account["profileId"])
    async with apiAs(account) as api:
        refused = await api.post(
            "/playback/sessions",
            json={"mediaType": "movie", "mediaId": movie, "capabilities": CHROME, "serverAudio": {"boost": 500}},
        )
        assert refused.status_code == 422
        assert "serverAudio.boost" in refused.json()["detail"]

        session = await startSession(api, movie, serverAudio={"dialog": "medium", "night": "light"})
        try:
            assert session["method"] == "audio"
            assert (
                session["reasons"][-1]
                == "The audio settings are applied on the server, in Dolby Digital 5.1 surround."
            )
            record = await records.loadRecord(await getCacheClient(), session["playSessionId"])
            decision = record["decision"]
            assert decision["videoAction"] == "copy"
            assert (decision["audioCodec"], decision["audioChannels"], decision["audioBitrate"]) == ("ac3", 6, 640000)
            assert "FC=1.99526*FC" in decision["audioFilter"] and "acompressor" in decision["audioFilter"]
            command = commands.buildHlsCommand(record, assumedHardware("cpu"), 0)
            finished = subprocess.run(command.args, cwd=tmp_path, capture_output=True, timeout=120)
            assert finished.returncode == 0, finished.stderr.decode()
            init = (tmp_path / commands.INIT_NAME).read_bytes()
            assert b"ac-3" in init and b"dac3" in init
            assert any(name.endswith(".m4s") for name in os.listdir(tmp_path))
        finally:
            await stopSession(api, session)


def brightest(imagePath, box):
    """The brightest luma inside box (left, top, right, bottom) of an image."""
    left, top, right, bottom = box
    finished = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", imagePath, "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True,
        check=True,
        timeout=60,
    )
    pixels = finished.stdout
    assert len(pixels) == WIDTH * HEIGHT
    return max(pixels[row * WIDTH + column] for row in range(top, bottom) for column in range(left, right))


async def test_screenshots_are_taken_listed_served_and_deleted(pool, account, movie, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "SCREENSHOT_ROOT", str(tmp_path / "shots"))

    async def cpuOnly(refresh=False):
        return assumedHardware("cpu")

    monkeypatch.setattr(screenshotRoutes, "detectHardware", cpuOnly)
    await watchAs(pool, account, account["profileId"])
    async with apiAs(account) as api:
        session = await startSession(api, movie)
        # The subtitle files beside the film are listed as sidecars as well.
        tracks = {(track["codec"], track["external"]): track["index"] for track in session["subtitleTracks"]}
        pgsIndex, srtIndex = tracks[("hdmv_pgs_subtitle", False)], tracks[("subrip", False)]
        pgsSidecar = tracks[("hdmv_pgs_subtitle", True)]
        sessionId = session["playSessionId"]
        try:

            async def take(position, subtitles, subtitleIndex=None):
                answer = await api.post(
                    f"/playback/sessions/{sessionId}/screenshot",
                    json={"position": position, "subtitles": subtitles, "subtitleIndex": subtitleIndex},
                )
                assert answer.status_code == 201, answer.text
                return answer.json()

            async def image(shot):
                answer = await api.get(shot["imageUrl"].removeprefix("/api/v1"))
                assert answer.status_code == 200, answer.text
                assert answer.headers["content-type"] == "image/jpeg"
                path = tmp_path / f"shot-{shot['id']}.jpg"
                path.write_bytes(answer.content)
                return str(path)

            boxed = await take(3.0, True, pgsIndex)
            assert (boxed["width"], boxed["height"], boxed["withSubtitles"]) == (WIDTH, HEIGHT, True)
            assert boxed["title"].startswith("Feature Film")
            assert (boxed["mediaType"], boxed["mediaId"], boxed["position"]) == ("movie", movie, 3.0)
            assert brightest(await image(boxed), RECTANGLE) > 200

            plain = await take(3.0, False)
            assert plain["withSubtitles"] is False
            assert brightest(await image(plain), RECTANGLE) < 60
            early = await take(1.0, True, pgsIndex)
            assert brightest(await image(early), RECTANGLE) < 60
            sidecar = await take(4.5, True, pgsSidecar)
            assert brightest(await image(sidecar), RECTANGLE) > 200
            worded = await take(3.0, True, srtIndex)
            assert worded["withSubtitles"] is True
            await image(worded)
            past = await take(DURATION + 30, False)
            assert past["position"] < DURATION

            missing = await api.post(
                f"/playback/sessions/{sessionId}/screenshot",
                json={"position": 1, "subtitles": True, "subtitleIndex": 77},
            )
            assert missing.status_code == 400

            listed = (await api.get("/screenshots")).json()
            assert [shot["id"] for shot in listed["screenshots"]] == [
                past["id"],
                worded["id"],
                sidecar["id"],
                early["id"],
                plain["id"],
                boxed["id"],
            ]
            assert listed["more"] is False
            page = (await api.get("/screenshots", params={"limit": 2, "offset": 1})).json()
            assert [shot["id"] for shot in page["screenshots"]] == [worded["id"], sidecar["id"]]
            assert page["more"] is True

            assert (await api.get(f"/screenshots/{boxed['id']}/image")).status_code == 200
            forged = await api.get(f"/screenshots/{boxed['id']}/image", params={"t": "bad.token"})
            assert forged.status_code == 401
            crossed = plain["imageUrl"].removeprefix("/api/v1").replace(f"/{plain['id']}/", f"/{boxed['id']}/")
            assert (await api.get(crossed)).status_code == 401

            stored = await pool.fetchval("SELECT image_path FROM screenshots WHERE id = $1", boxed["id"])
            assert os.path.isfile(os.path.join(settings.SCREENSHOT_ROOT, stored))
            assert (await api.delete(f"/screenshots/{boxed['id']}")).status_code == 204
            assert not os.path.isfile(os.path.join(settings.SCREENSHOT_ROOT, stored))
            assert (await api.get(f"/screenshots/{boxed['id']}/image")).status_code == 404
            assert (await api.delete(f"/screenshots/{boxed['id']}")).status_code == 404
        finally:
            await stopSession(api, session)
            await pool.execute("DELETE FROM screenshots WHERE user_id = $1", account["id"])
        ended = await api.post(f"/playback/sessions/{sessionId}/screenshot", json={"position": 1})
        assert ended.status_code == 410


async def test_deleting_a_user_removes_their_screenshot_files(pool, account, systemAdminClient, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "SCREENSHOT_ROOT", str(tmp_path / "shots"))
    leaving = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('screenshot-leaver', NULL, true) RETURNING id"
    )
    try:
        stored = {}
        for userId in (leaving, account["id"]):
            relative = f"{userId}/frame.jpg"
            path = tmp_path / "shots" / relative
            path.parent.mkdir(parents=True)
            path.write_bytes(b"\xff\xd8\xff\xd9")
            await pool.execute(
                "INSERT INTO screenshots (user_id, media_type, media_id, title, position, width, height, image_path) "
                "VALUES ($1, 'movie', 1, 'Film', 1, 2, 2, $2)",
                userId,
                relative,
            )
            stored[userId] = path

        assert (await systemAdminClient.delete(f"/users/{leaving}")).status_code == 204
        assert not stored[leaving].exists() and not stored[leaving].parent.exists()
        assert await pool.fetchval("SELECT count(*) FROM screenshots WHERE user_id = $1", leaving) == 0
        assert stored[account["id"]].is_file()
    finally:
        await pool.execute("DELETE FROM screenshots WHERE user_id = $1", account["id"])
        await pool.execute("DELETE FROM users WHERE id = $1", leaving)
