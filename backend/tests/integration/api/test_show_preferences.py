"""A profile's choices for one show. Autoplay set for the show overrides the profile's setting, and the
audio language and subtitle picked in the player carry over to the next episodes until a request names
tracks itself."""

import shutil
import subprocess

import pytest

from app.services import profiles
from app.services.languages import normalizeLanguage
from tests.integration.api.librarySupport import insertRow
from tests.integration.api.test_profile_playback import (
    CHROME,
    SUBRIP,
    account,
    apiAs,
    stopSession,
    watchAs,
)  # noqa: F401

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")


@pytest.fixture(scope="module")
def episodeMedia(tmp_path_factory):
    """Two episode files with English and German audio, and English, German and forced German subtitles."""
    root = tmp_path_factory.mktemp("show-preference-media")
    subtitle = root / "words.srt"
    subtitle.write_text(SUBRIP, encoding="utf-8")
    paths = []
    for number in (1, 2):
        path = str(root / f"Show.S01E0{number}.mkv")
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
                "4",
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
                "-metadata:s:s:2",
                "language=ger",
                "-disposition:s:0",
                "0",
                "-disposition:s:1",
                "0",
                "-disposition:s:2",
                "forced",
                path,
            ],
            check=True,
            capture_output=True,
        )
        paths.append(path)
    yield paths
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
async def show(pool, episodeMedia):
    showId = await insertRow(pool, "shows", title="Preference Show", status="downloaded", monitored=True)
    episodeIds = [
        await insertRow(
            pool,
            "episodes",
            show_id=showId,
            season_number=1,
            episode_number=number,
            title=f"Preference Episode {number}",
            has_file=True,
            monitored=True,
            file_path=path,
        )
        for number, path in enumerate(episodeMedia, start=1)
    ]
    movieId = await insertRow(
        pool,
        "movies",
        title="Preference Movie",
        status="downloaded",
        monitored=True,
        has_file=True,
        file_path=episodeMedia[0],
    )
    profiles.clearRatingTable()
    yield {"showId": showId, "episodeIds": episodeIds, "movieId": movieId}
    await pool.execute("DELETE FROM media_files WHERE file_path = ANY($1::text[])", episodeMedia)
    await pool.execute("DELETE FROM episodes WHERE show_id = $1", showId)
    await pool.execute("DELETE FROM shows WHERE id = $1", showId)
    await pool.execute("DELETE FROM movies WHERE id = $1", movieId)
    profiles.clearRatingTable()


async def playEpisode(api, episodeId, **extra):
    answer = await api.post(
        "/playback/sessions",
        json={"mediaType": "episode", "mediaId": episodeId, "capabilities": CHROME, **extra},
    )
    assert answer.status_code == 200, answer.text
    session = answer.json()
    await stopSession(api, session)
    return session


def chosenAudio(session):
    return next(
        track["language"] for track in session["audioTracks"] if track["index"] == session["selectedAudioIndex"]
    )


def chosenSubtitle(session):
    track = next(
        (track for track in session["subtitleTracks"] if track["index"] == session["selectedSubtitleIndex"]), None
    )
    return None if track is None else (normalizeLanguage(track["language"]), track["forced"])


async def test_track_choices_carry_over_to_the_next_episodes(pool, account, show):
    await pool.execute(
        "UPDATE viewer_profiles SET audio_language = 'en', subtitle_language = NULL WHERE id = $1",
        account["profileId"],
    )
    await watchAs(pool, account, account["profileId"])
    first, second = show["episodeIds"]
    async with apiAs(account) as api:
        session = await playEpisode(api, first)
        assert chosenAudio(session) in ("eng", "en")
        assert chosenSubtitle(session) is None
        assert session["showPreferences"] == {
            "showType": "show",
            "showId": show["showId"],
            "autoplayNext": None,
            "profileAutoplayNext": True,
            "effectiveAutoplayNext": True,
            "audioLanguage": None,
            "subtitle": None,
            "playerSettings": None,
        }

        saved = await api.put(
            f"/playback/show-preferences/episode/{first}",
            json={"audioLanguage": "ger", "subtitle": {"enabled": True, "language": "eng", "forced": False}},
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["audioLanguage"] == "de"
        assert saved.json()["subtitle"] == {
            "enabled": True,
            "language": "en",
            "forced": False,
            "hearingImpaired": False,
        }

        session = await playEpisode(api, second)
        assert chosenAudio(session) in ("ger", "de")
        assert chosenSubtitle(session) == ("en", False)

        # Forced flags pick the forced track of the language.
        await api.put(
            f"/playback/show-preferences/show/{show['showId']}",
            json={"subtitle": {"enabled": True, "language": "de", "forced": True}},
        )
        session = await playEpisode(api, second)
        assert chosenSubtitle(session) == ("de", True)
        assert chosenAudio(session) in ("ger", "de")

        # Subtitles turned off stay off even with a profile subtitle language.
        await pool.execute("UPDATE viewer_profiles SET subtitle_language = 'en' WHERE id = $1", account["profileId"])
        await api.put(f"/playback/show-preferences/episode/{second}", json={"subtitle": {"enabled": False}})
        session = await playEpisode(api, first)
        assert chosenSubtitle(session) is None

        # A request naming tracks wins over the stored choices.
        english = next(track["index"] for track in session["audioTracks"] if track["language"] in ("eng", "en"))
        subtitle = next(track["index"] for track in session["subtitleTracks"] if track["language"] in ("eng", "en"))
        session = await playEpisode(api, first, audioStreamIndex=english, subtitleStreamIndex=subtitle)
        assert session["selectedAudioIndex"] == english
        assert session["selectedSubtitleIndex"] == subtitle

        # Forgetting the subtitle choice brings back the profile's language.
        await api.put(f"/playback/show-preferences/show/{show['showId']}", json={"subtitle": None})
        session = await playEpisode(api, first)
        assert chosenSubtitle(session) == ("en", False)

        movie = (
            await api.post(
                "/playback/sessions",
                json={"mediaType": "movie", "mediaId": show["movieId"], "capabilities": CHROME},
            )
        ).json()
        assert movie["showPreferences"] is None
        assert chosenAudio(movie) in ("eng", "en")
        await stopSession(api, movie)

    other = await pool.fetchval("SELECT count(*) FROM show_preferences WHERE profile_id = $1", account["kidsId"])
    assert other == 0


async def test_autoplay_for_a_show_overrides_the_profile(pool, account, show):
    await pool.execute("UPDATE viewer_profiles SET autoplay_next = TRUE WHERE id = $1", account["profileId"])
    await watchAs(pool, account, account["profileId"])
    first = show["episodeIds"][0]
    async with apiAs(account) as api:
        off = await api.put(f"/playback/show-preferences/show/{show['showId']}", json={"autoplayNext": False})
        assert off.status_code == 200
        assert off.json()["autoplayNext"] is False and off.json()["effectiveAutoplayNext"] is False
        session = await playEpisode(api, first)
        assert session["autoplayNext"] is False

        # Audio and subtitle choices stay when only autoplay changes.
        await api.put(f"/playback/show-preferences/episode/{first}", json={"audioLanguage": "de"})
        read = (await api.get(f"/playback/show-preferences/episode/{first}")).json()
        assert read["autoplayNext"] is False and read["audioLanguage"] == "de"

        await pool.execute("UPDATE viewer_profiles SET autoplay_next = FALSE WHERE id = $1", account["profileId"])
        on = await api.put(f"/playback/show-preferences/show/{show['showId']}", json={"autoplayNext": True})
        assert on.json()["effectiveAutoplayNext"] is True and on.json()["profileAutoplayNext"] is False
        assert (await playEpisode(api, first))["autoplayNext"] is True

        # Null follows the profile again, and a row with nothing set is removed.
        await api.put(
            f"/playback/show-preferences/show/{show['showId']}", json={"autoplayNext": None, "audioLanguage": None}
        )
        assert (await playEpisode(api, first))["autoplayNext"] is False
        assert (
            await pool.fetchval("SELECT count(*) FROM show_preferences WHERE profile_id = $1", account["profileId"])
            == 0
        )

        assert (await api.get("/playback/show-preferences/show/999999")).status_code == 404
        assert (await api.get(f"/playback/show-preferences/track/{show['movieId']}")).status_code == 422


async def test_a_movie_plays_with_its_own_track_choice(pool, account, show):
    await pool.execute(
        "UPDATE viewer_profiles SET audio_language = 'en', subtitle_language = NULL WHERE id = $1",
        account["profileId"],
    )
    await watchAs(pool, account, account["profileId"])

    async def playMovie(api):
        answer = await api.post(
            "/playback/sessions", json={"mediaType": "movie", "mediaId": show["movieId"], "capabilities": CHROME}
        )
        assert answer.status_code == 200, answer.text
        session = answer.json()
        await stopSession(api, session)
        return session

    async with apiAs(account) as api:
        saved = await api.put(
            f"/playback/show-preferences/movie/{show['movieId']}",
            json={"audioLanguage": "ger", "subtitle": {"enabled": True, "language": "ger", "forced": True}},
        )
        assert saved.status_code == 200, saved.text
        session = await playMovie(api)
        assert chosenAudio(session) in ("ger", "de")
        assert chosenSubtitle(session) == ("de", True)
        # Movies have no autoplay, so the session reports no series choices.
        assert session["showPreferences"] is None

        # The movie's choice leaves the show's episodes alone.
        episode = await playEpisode(api, show["episodeIds"][0])
        assert chosenAudio(episode) in ("eng", "en")
