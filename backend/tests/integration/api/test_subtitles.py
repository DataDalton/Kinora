"""
Subtitles end to end, on files generated with ffmpeg in a temp folder.

Covers the session fields per subtitle format, the stream routes for ASS, PGS and fonts,
search and download with the providers replaced by fakes, alignment with ffsubsync on a clip
whose subtitle is shifted, offsets per profile, the profile subtitle style, permissions, and
the automatic downloads after import and at night. Nothing reaches a subtitle provider.
"""

import json
import os
import shutil
import subprocess

import pytest
from babelfish import Language
from subliminal import Subtitle

from app.services.subtitles import search as subtitle_search
from app.services.subtitles import sync as subtitle_sync
from tests.integration.api.librarySupport import insertRow
from tests.integration.api.subtitleMedia import pgsDisplaySets, run, speechClip, speechCues, srtText
from tests.integration.api.test_playback_streaming import (  # noqa: F401 (fixtures)
    CHROME,
    apiAs,
    relative,
    startSession,
    stream,
    token,
    viewer,
)
from tests.integration.apiSupport import runTask

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")

PLAY_ALL = ["movies.play", "shows.play", "anime.play", "music.play", "playback.transcode"]
WITH_DOWNLOAD = PLAY_ALL + ["subtitles.download"]
FONT_BYTES = b"font bytes the test only compares"
PGS_CUES = [(1.0, 3.0), (5.0, 7.0)]
SYNC_SHIFT = 2.5


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    """Film.mkv with SubRip, ASS and PGS tracks and a font, an ASS and a PGS sidecar, and a speech clip."""
    root = tmp_path_factory.mktemp("subtitle-media")
    work = root / "work"
    work.mkdir()
    (work / "a.srt").write_text(srtText([(1.0, 3.0)]), encoding="utf-8")
    run("-i", str(work / "a.srt"), str(work / "a.ass"))
    (work / "a.sup").write_bytes(pgsDisplaySets(PGS_CUES))
    (work / "Body.ttf").write_bytes(FONT_BYTES)

    film = root / "film"
    film.mkdir()
    paths = {"film": str(film / "Film.mkv")}
    run(
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=320x240:rate=24",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=48000",
        "-i",
        str(work / "a.srt"),
        "-i",
        str(work / "a.ass"),
        "-i",
        str(work / "a.sup"),
        "-t",
        "10",
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-map",
        "2:s",
        "-map",
        "3:s",
        "-map",
        "4:s",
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
        "-c:s:0",
        "srt",
        "-c:s:1",
        "ass",
        "-c:s:2",
        "copy",
        "-metadata:s:s:0",
        "language=eng",
        "-metadata:s:s:1",
        "language=jpn",
        "-metadata:s:s:2",
        "language=eng",
        "-attach",
        str(work / "Body.ttf"),
        "-metadata:s:t:0",
        "mimetype=application/x-truetype-font",
        paths["film"],
    )
    shutil.copyfile(work / "a.ass", film / "Film.de.ass")
    shutil.copyfile(work / "a.sup", film / "Film.en.sup")
    paths["sidecarAss"] = str(film / "Film.de.ass")
    paths["sidecarSup"] = str(film / "Film.en.sup")
    paths["sup"] = str(work / "a.sup")

    clip = root / "clip"
    clip.mkdir()
    paths["clip"] = str(clip / "Clip.mkv")
    cues = speechCues()
    speechClip(paths["clip"], str(work / "speech.wav"), cues)
    (clip / "Clip.en.srt").write_text(srtText(cues, SYNC_SHIFT), encoding="utf-8")
    paths["clipCues"] = cues
    yield paths
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture(scope="module")
async def library(pool, media):
    profileId = await pool.fetchval(
        "INSERT INTO media_profiles (name, subtitle_languages) VALUES ('Subtitle test profile', '{en}') RETURNING id"
    )
    ids = {"mediaProfile": profileId}
    for key in ("film", "clip"):
        ids[key] = await insertRow(
            pool,
            "movies",
            title=f"Subtitles {key}",
            status="downloaded",
            monitored=True,
            has_file=True,
            file_path=media[key],
            media_profile_id=profileId,
        )
    yield ids
    await pool.execute("DELETE FROM movies WHERE id = ANY($1::int[])", [ids["film"], ids["clip"]])
    await pool.execute("DELETE FROM media_files WHERE file_path = ANY($1::text[])", [media["film"], media["clip"]])
    await pool.execute("DELETE FROM media_profiles WHERE id = $1", profileId)


@pytest.fixture
def cleanSidecars(media):
    """Remove the sidecars a test saved next to the sample files."""
    before = {folder: set(os.listdir(os.path.dirname(media[folder]))) for folder in ("film", "clip")}
    yield
    for folder, names in before.items():
        directory = os.path.dirname(media[folder])
        for name in set(os.listdir(directory)) - names:
            os.remove(os.path.join(directory, name))


def byFormat(session):
    return {track["format"]: track for track in session["subtitleTracks"]}


def trackOf(session, **match):
    return next(
        track for track in session["subtitleTracks"] if all(track.get(key) == value for key, value in match.items())
    )


async def test_session_fields_per_format(library, viewer):
    async with apiAs(viewer, PLAY_ALL) as api:
        session = await startSession(api, "movie", library["film"], subtitleStreamIndex=None)
    sessionId = session["playSessionId"]
    tracks = session["subtitleTracks"]
    assert [(track["format"], track["external"]) for track in tracks] == [
        ("text", False),
        ("ass", False),
        ("pgs", False),
        ("ass", True),
        ("pgs", True),
    ]
    text = tracks[0]
    assert text["url"] == text["vttUrl"] and text["url"].startswith(f"/stream/{sessionId}/subs/{text['index']}.vtt?t=")
    assert text["assUrl"] is None and text["supUrl"] is None
    assert text["trackKey"] == f"s:{text['index']}" and text["offsetMs"] == 0
    assert "hearingImpaired" in text
    ass = tracks[1]
    assert ass["assUrl"].startswith(f"/stream/{sessionId}/subs/{ass['index']}.ass?t=") and ass["vttUrl"]
    pgs = tracks[2]
    assert pgs["supUrl"].startswith(f"/stream/{sessionId}/subs/{pgs['index']}.sup?t=")
    assert pgs["vttUrl"] is None and pgs["assUrl"] is None
    assert tracks[4]["trackKey"] == "f:Film.en.sup"
    assert session["fontsUrl"] == f"/stream/{sessionId}/fonts?t={token(session['streamUrl'])}"
    assert session["fileId"]
    assert session["subtitleStyle"] == {
        "size": "medium",
        "color": "#ffffff",
        "background": "shadow",
        "position": "bottom",
        "font": "default",
        "sizePercent": None,
        "positionPercent": None,
        "horizontalPercent": None,
        "boxColor": "#000000",
        "boxOpacity": 75,
    }


async def test_pgs_is_drawn_by_the_player_and_not_burned_in(library, viewer):
    async with apiAs(viewer, PLAY_ALL) as api:
        plain = await startSession(api, "movie", library["film"], subtitleStreamIndex=None)
        pgsIndex = byFormat(plain)["pgs"]["index"]
        withPgs = await startSession(api, "movie", library["film"], subtitleStreamIndex=pgsIndex)
    assert withPgs["selectedSubtitleIndex"] == pgsIndex
    assert withPgs["method"] == plain["method"] != "transcode"


async def test_stream_routes_for_ass_pgs_and_fonts(library, media, viewer, stream, tmp_path):
    async with apiAs(viewer, PLAY_ALL) as api:
        session = await startSession(api, "movie", library["film"], subtitleStreamIndex=None)
    tracks = session["subtitleTracks"]
    embeddedAss = await stream.get(tracks[1]["assUrl"])
    assert embeddedAss.status_code == 200, embeddedAss.text
    assert embeddedAss.headers["content-type"].startswith("text/x-ssa")
    assert "[Script Info]" in embeddedAss.text and "Line 1" in embeddedAss.text
    again = await stream.get(tracks[1]["assUrl"])
    assert again.content == embeddedAss.content

    sidecarAss = await stream.get(tracks[3]["assUrl"])
    assert sidecarAss.content == open(media["sidecarAss"], "rb").read()

    embeddedSup = await stream.get(tracks[2]["supUrl"])
    assert embeddedSup.status_code == 200, embeddedSup.text
    assert embeddedSup.content[:2] == b"PG"
    assert len(embeddedSup.content) == len(open(media["sup"], "rb").read())
    copied = tmp_path / "copied.sup"
    copied.write_bytes(embeddedSup.content)
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(copied)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert probe.stdout.strip() == "hdmv_pgs_subtitle"
    sidecarSup = await stream.get(tracks[4]["supUrl"])
    assert sidecarSup.content == open(media["sidecarSup"], "rb").read()

    fonts = await stream.get(session["fontsUrl"])
    assert fonts.status_code == 200
    listed = fonts.json()
    assert [(font["name"], font["mimetype"]) for font in listed] == [("Body.ttf", "font/ttf")]
    font = await stream.get(listed[0]["url"])
    assert font.status_code == 200 and font.content == FONT_BYTES
    assert font.headers["content-type"] == "font/ttf"
    assert (await stream.get(listed[0]["url"])).content == FONT_BYTES

    base = relative(tracks[0]["url"]).rsplit("/", 1)[0]
    query = f"?t={token(session['streamUrl'])}"
    assert (await stream.get(f"{base}/{tracks[0]['index']}.ass{query}")).status_code == 404
    assert (await stream.get(f"{base}/{tracks[0]['index']}.sup{query}")).status_code == 404
    fontsPath = relative(session["fontsUrl"])
    assert (await stream.get(f"{fontsPath}/99{query}")).status_code == 404
    assert (await stream.get(relative(tracks[1]["assUrl"]))).status_code == 401
    async with apiAs(viewer, PLAY_ALL) as api:
        other = await startSession(api, "movie", library["film"], subtitleStreamIndex=None)
    assert (await stream.get(f"{relative(tracks[2]['supUrl'])}?t={token(other['streamUrl'])}")).status_code == 403
    assert (await stream.get(f"{fontsPath}?t=forged.token")).status_code == 401


async def test_font_links_stay_the_same_across_sessions_and_outlive_them(library, viewer, stream):
    from app.services.playback import fonts as playbackFonts

    async with apiAs(viewer, PLAY_ALL) as api:
        first = await startSession(api, "movie", library["film"], subtitleStreamIndex=None)
        second = await startSession(api, "movie", library["film"], subtitleStreamIndex=None)
        assert first["playSessionId"] != second["playSessionId"]
        assert first["fonts"] == second["fonts"]
        [link] = first["fonts"]
        fileId = first["fileId"]
        assert (link["name"], link["mimetype"]) == ("Body.ttf", "font/ttf")
        assert link["url"].startswith(f"/stream/fonts/{fileId}/") and first["playSessionId"] not in link["url"]

        # The session's font list hands out the same cacheable link.
        listed = (await stream.get(first["fontsUrl"])).json()
        assert [entry["url"] for entry in listed] == [link["url"]]

        font = await stream.get(link["url"])
        assert font.status_code == 200, font.text
        assert font.content == FONT_BYTES and font.headers["content-type"] == "font/ttf"
        cacheControl = font.headers["cache-control"]
        assert "immutable" in cacheControl and "max-age=" in cacheControl

        # The session route and the cacheable route share one extracted file.
        sessionFont = await stream.get(
            f"{relative(first['fontsUrl'])}/{link['url'].split('?')[0].rsplit('/', 1)[1]}?t={token(first['streamUrl'])}"
        )
        assert sessionFont.content == FONT_BYTES
        assert len([name for name in os.listdir(stream.service.fontsDir) if name.endswith(".font")]) == 1

        for session in (first, second):
            await api.post(f"/playback/sessions/{session['playSessionId']}/stop", json={"position": 0})
    again = await stream.get(link["url"])
    assert again.status_code == 200 and again.content == FONT_BYTES

    path, query = link["url"].split("?", 1)
    params = dict(part.split("=", 1) for part in query.split("&"))
    assert (await stream.get(f"{path}?v=0000&t={params['t']}")).status_code == 404
    assert (await stream.get(f"{path.rsplit('/', 1)[0]}/99?v={params['v']}&t={params['t']}")).status_code == 404
    assert (await stream.get(f"{path}?v={params['v']}&t=forged.token")).status_code == 401
    otherFile = playbackFonts.fontToken(viewer["id"], fileId + 1)
    assert (await stream.get(f"{path}?v={params['v']}&t={otherFile}")).status_code == 403
    sessionToken = token(first["streamUrl"])
    assert (await stream.get(f"{path}?v={params['v']}&t={sessionToken}")).status_code == 403


async def test_offsets_per_profile(pool, library, viewer):
    async with apiAs(viewer, PLAY_ALL) as api:
        session = await startSession(api, "movie", library["film"], subtitleStreamIndex=None)
        sidecar = trackOf(session, format="pgs", external=True)
        saved = await api.put(
            "/subtitles/offset",
            json={"mediaType": "movie", "mediaId": library["film"], "track": sidecar["index"], "offsetMs": -1250},
        )
        assert saved.status_code == 200, saved.text
        assert saved.json() == {
            "fileId": session["fileId"],
            "track": sidecar["index"],
            "trackKey": "f:Film.en.sup",
            "offsetMs": -1250,
        }
        tooFar = await api.put(
            "/subtitles/offset",
            json={"mediaType": "movie", "mediaId": library["film"], "track": sidecar["index"], "offsetMs": 10**8},
        )
        assert tooFar.status_code == 422
        missing = await api.put(
            "/subtitles/offset",
            json={"mediaType": "movie", "mediaId": library["film"], "track": 4321, "offsetMs": 100},
        )
        assert missing.status_code == 400
        again = await startSession(api, "movie", library["film"], subtitleStreamIndex=None)
        assert trackOf(again, trackKey="f:Film.en.sup")["offsetMs"] == -1250
        assert trackOf(again, format="text")["offsetMs"] == 0

    otherProfile = await pool.fetchval(
        "INSERT INTO viewer_profiles (user_id, name) VALUES ($1, 'Second') RETURNING id", viewer["id"]
    )
    await pool.execute("UPDATE user_sessions SET profile_id = $2 WHERE id = $1", viewer["sessionId"], otherProfile)
    try:
        async with apiAs(viewer, PLAY_ALL) as api:
            other = await startSession(api, "movie", library["film"], subtitleStreamIndex=None)
            assert trackOf(other, trackKey="f:Film.en.sup")["offsetMs"] == 0
    finally:
        await pool.execute("UPDATE user_sessions SET profile_id = NULL WHERE id = $1", viewer["sessionId"])
        await pool.execute("DELETE FROM viewer_profiles WHERE id = $1", otherProfile)

    async with apiAs(viewer, PLAY_ALL) as api:
        cleared = await api.put(
            "/subtitles/offset",
            json={"mediaType": "movie", "mediaId": library["film"], "track": sidecar["index"], "offsetMs": 0},
        )
        assert cleared.json()["offsetMs"] == 0
    assert await pool.fetchval("SELECT count(*) FROM subtitle_offsets WHERE profile_id = $1", viewer["profileId"]) == 0

    async with apiAs(viewer, ["movies.view"]) as api:
        refused = await api.put(
            "/subtitles/offset",
            json={"mediaType": "movie", "mediaId": library["film"], "track": sidecar["index"], "offsetMs": 100},
        )
        assert refused.status_code == 403


async def test_style_through_profile_patch(library, viewer):
    async with apiAs(viewer, PLAY_ALL) as api:
        changed = await api.patch(
            f"/profiles/{viewer['profileId']}",
            json={"subtitleStyle": {"size": "huge", "color": "#FFCC00", "background": "box"}},
        )
        assert changed.status_code == 200, changed.text
        assert changed.json()["subtitleStyle"] == {
            "size": "huge",
            "color": "#ffcc00",
            "background": "box",
            "position": "bottom",
            "font": "default",
            "sizePercent": None,
            "positionPercent": None,
            "horizontalPercent": None,
            "boxColor": "#000000",
            "boxOpacity": 75,
        }
        partial = await api.patch(f"/profiles/{viewer['profileId']}", json={"subtitleStyle": {"position": "raised"}})
        assert partial.json()["subtitleStyle"]["size"] == "huge"
        assert partial.json()["subtitleStyle"]["position"] == "raised"
        free = await api.patch(
            f"/profiles/{viewer['profileId']}",
            json={
                "subtitleStyle": {
                    "font": "serif",
                    "sizePercent": 150,
                    "positionPercent": 12,
                    "horizontalPercent": 30,
                    "boxColor": "#FFFF00",
                    "boxOpacity": 40,
                }
            },
        )
        assert free.status_code == 200, free.text
        assert free.json()["subtitleStyle"] == {
            "size": "huge",
            "color": "#ffcc00",
            "background": "box",
            "position": "raised",
            "font": "serif",
            "sizePercent": 150,
            "positionPercent": 12,
            "horizontalPercent": 30,
            "boxColor": "#ffff00",
            "boxOpacity": 40,
        }
        for wrong in (
            {"font": "comic"},
            {"sizePercent": 49},
            {"sizePercent": 301},
            {"sizePercent": 1.5},
            {"positionPercent": -1},
            {"positionPercent": 101},
            {"positionPercent": "12"},
            {"horizontalPercent": -1},
            {"horizontalPercent": 101},
            {"horizontalPercent": 30.5},
            {"boxColor": "yellow"},
            {"boxOpacity": 101},
            {"boxOpacity": -1},
        ):
            refused = await api.patch(f"/profiles/{viewer['profileId']}", json={"subtitleStyle": wrong})
            assert refused.status_code == 422, wrong
        followsPreset = await api.patch(
            f"/profiles/{viewer['profileId']}", json={"subtitleStyle": {"sizePercent": None, "font": None}}
        )
        assert followsPreset.json()["subtitleStyle"]["sizePercent"] is None
        assert followsPreset.json()["subtitleStyle"]["font"] == "default"
        assert followsPreset.json()["subtitleStyle"]["positionPercent"] == 12
        assert followsPreset.json()["subtitleStyle"]["horizontalPercent"] == 30
        partial = followsPreset
        active = await api.get("/profiles/active")
        assert active.json()["subtitleStyle"]["position"] == "raised"
        session = await startSession(api, "movie", library["film"])
        assert session["subtitleStyle"] == partial.json()["subtitleStyle"]
        assert (
            await api.patch(f"/profiles/{viewer['profileId']}", json={"subtitleStyle": {"size": "gigantic"}})
        ).status_code == 422
        assert (
            await api.patch(f"/profiles/{viewer['profileId']}", json={"subtitleStyle": {"color": "red"}})
        ).status_code == 422
        reset = await api.patch(f"/profiles/{viewer['profileId']}", json={"subtitleStyle": None})
        assert reset.json()["subtitleStyle"]["size"] == "medium"
        assert reset.json()["subtitleStyle"]["positionPercent"] is None
        assert reset.json()["subtitleStyle"]["horizontalPercent"] is None
        assert reset.json()["subtitleStyle"]["boxOpacity"] == 75


class FakeSubtitle(Subtitle):
    provider_name = "podnapisi"

    def __init__(self, language, subtitleId, release, matches, **flags):
        super().__init__(language, subtitleId, **flags)
        self.release = release
        self.fakeMatches = set(matches)

    @property
    def info(self):
        return self.release

    def get_matches(self, video):
        return set(self.fakeMatches)


@pytest.fixture
def fakeProviders(monkeypatch):
    """Providers that list two French subtitles and send SubRip text, recording every call."""
    calls = {"list": [], "download": []}

    def listSubtitles(video, language, providers, configs):
        calls["list"].append((video.name, str(language), list(providers)))
        return [
            FakeSubtitle(language, "weak", "Other.Release.720p", {"title", "year"}),
            FakeSubtitle(
                language,
                "best",
                "Film.2020.1080p.GROUP",
                {"title", "year", "release_group", "source"},
                hearing_impaired=True,
            ),
        ]

    def downloadContent(subtitle, providers, configs):
        calls["download"].append((subtitle.id, list(providers)))
        subtitle.set_content(srtText([(2.0, 4.0)]).encode("utf-8"))

    monkeypatch.setattr(subtitle_search, "listSubtitles", listSubtitles)
    monkeypatch.setattr(subtitle_search, "downloadContent", downloadContent)
    return calls


async def test_search_and_download(library, media, viewer, stream, fakeProviders, cleanSidecars):
    query = {"mediaType": "movie", "mediaId": library["film"], "language": "fr"}
    async with apiAs(viewer, WITH_DOWNLOAD) as api:
        found = await api.get("/subtitles/search", params=query)
        assert found.status_code == 200, found.text
        results = found.json()["results"]
        assert [result["releaseName"] for result in results] == ["Film.2020.1080p.GROUP", "Other.Release.720p"]
        best = results[0]
        assert set(best) == {
            "id",
            "provider",
            "language",
            "releaseName",
            "hearingImpaired",
            "forced",
            "score",
            "matchesRelease",
        }
        assert best["provider"] == "podnapisi" and best["language"] == "fr"
        assert best["hearingImpaired"] is True and best["matchesRelease"] is True
        assert results[1]["matchesRelease"] is False and best["score"] > results[1]["score"]
        assert fakeProviders["list"][0][1:] == ("fr", ["podnapisi"])

        session = await startSession(api, "movie", library["film"], subtitleStreamIndex=None)
        saved = await api.post(
            "/subtitles/download",
            json={
                "mediaType": "movie",
                "mediaId": library["film"],
                "resultId": best["id"],
                "playSessionId": session["playSessionId"],
            },
        )
        assert saved.status_code == 200, saved.text
        track = saved.json()
        assert track["language"] == "fr" and track["format"] == "text" and track["external"] is True
        assert track["hearingImpaired"] is True and track["trackKey"] == "f:Film.fr.sdh.srt"
        assert track["index"] not in [existing["index"] for existing in session["subtitleTracks"]]
        assert track["vttUrl"].startswith(f"/stream/{session['playSessionId']}/subs/{track['index']}.vtt?t=")
        assert fakeProviders["download"] == [("best", ["podnapisi"])]
    assert os.path.isfile(os.path.join(os.path.dirname(media["film"]), "Film.fr.sdh.srt"))

    served = await stream.get(track["vttUrl"])
    assert served.status_code == 200, served.text
    assert served.text.startswith("WEBVTT") and "Line 1" in served.text

    async with apiAs(viewer, WITH_DOWNLOAD) as api:
        fresh = await startSession(api, "movie", library["film"], subtitleStreamIndex=None)
        assert trackOf(fresh, trackKey="f:Film.fr.sdh.srt")["language"] == "fr"
        withoutSession = await api.post(
            "/subtitles/download",
            json={"mediaType": "movie", "mediaId": library["film"], "resultId": results[1]["id"]},
        )
        assert withoutSession.status_code == 200, withoutSession.text
        plain = withoutSession.json()
        assert plain["trackKey"] == "f:Film.fr.srt" and plain["vttUrl"] is None
        assert (
            plain["index"]
            == trackOf(
                await startSession(api, "movie", library["film"], subtitleStreamIndex=None), trackKey="f:Film.fr.srt"
            )["index"]
        )
        expired = await api.post(
            "/subtitles/download", json={"mediaType": "movie", "mediaId": library["film"], "resultId": "unknown"}
        )
        assert expired.status_code == 404
        wrongItem = await api.post(
            "/subtitles/download", json={"mediaType": "movie", "mediaId": library["clip"], "resultId": best["id"]}
        )
        assert wrongItem.status_code == 404


async def test_search_permissions(pool, library, viewer, fakeProviders):
    query = {"mediaType": "movie", "mediaId": library["film"], "language": "fr"}
    async with apiAs(viewer, PLAY_ALL) as api:
        assert (await api.get("/subtitles/search", params=query)).status_code == 403
    async with apiAs(viewer, ["subtitles.download", "shows.play"]) as api:
        assert (await api.get("/subtitles/search", params=query)).status_code == 403
    async with apiAs(viewer, ["movies.manage"]) as api:
        found = await api.get("/subtitles/search", params=query)
        assert found.status_code == 200
        resultId = found.json()["results"][0]["id"]
    otherUser = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('subtitle-other', NULL, true) RETURNING id"
    )
    try:
        async with apiAs({"id": otherUser}, WITH_DOWNLOAD) as api:
            stolen = await api.post(
                "/subtitles/download", json={"mediaType": "movie", "mediaId": library["film"], "resultId": resultId}
            )
            assert stolen.status_code == 404
    finally:
        await pool.execute("DELETE FROM users WHERE id = $1", otherUser)
    async with apiAs(viewer, WITH_DOWNLOAD) as api:
        bad = await api.get("/subtitles/search", params={**query, "language": "zz"})
        assert bad.status_code == 422
        music = await api.get("/subtitles/search", params={**query, "mediaType": "track"})
        assert music.status_code == 400


async def test_sync_is_refused_without_ffsubsync(library, viewer, monkeypatch):
    monkeypatch.setattr(subtitle_sync, "available", lambda: False)
    async with apiAs(viewer, WITH_DOWNLOAD) as api:
        refused = await api.post(
            "/subtitles/sync", json={"mediaType": "movie", "mediaId": library["clip"], "track": 0}
        )
    assert refused.status_code == 503


@pytest.mark.skipif(not subtitle_sync.available(), reason="ffsubsync is not installed in this image")
async def test_sync_aligns_a_shifted_subtitle(library, media, viewer, monkeypatch, cleanSidecars):
    from app.tasks import subtitle_sync as syncTasks

    queued = []
    monkeypatch.setattr(syncTasks.sync_subtitle, "delay", lambda jobId: queued.append(jobId))
    async with apiAs(viewer, WITH_DOWNLOAD) as api:
        session = await startSession(api, "movie", library["clip"], subtitleStreamIndex=None)
        source = trackOf(session, trackKey="f:Clip.en.srt")
        started = await api.post(
            "/subtitles/sync", json={"mediaType": "movie", "mediaId": library["clip"], "track": source["index"]}
        )
        assert started.status_code == 202, started.text
        taskId = started.json()["taskId"]
        assert started.json()["status"] == "queued" and queued == [taskId]
        waiting = (await api.get(f"/subtitles/sync/{taskId}")).json()
        assert waiting == {"status": "queued", "progress": 0.0, "track": None, "error": None}

        outcome = runTask(syncTasks.sync_subtitle, taskId, timeout=600)
        assert outcome["status"] == "done", outcome
        done = (await api.get(f"/subtitles/sync/{taskId}")).json()
        assert done["status"] == "done" and done["progress"] == 1.0 and done["error"] is None
        track = done["track"]
        assert track["trackKey"] == "f:Clip.en.synced.srt" and track["language"] == "en"
        assert (await api.get(f"/subtitles/sync/{taskId}")).json()["track"] == track

        notText = await api.post(
            "/subtitles/sync", json={"mediaType": "movie", "mediaId": library["film"], "track": 4321}
        )
        assert notText.status_code == 400
    folder = os.path.dirname(media["clip"])
    assert os.path.isfile(os.path.join(folder, "Clip.en.srt"))
    aligned = open(os.path.join(folder, "Clip.en.synced.srt"), encoding="utf-8").read()
    firstLine = aligned.split("\n")[1]
    hours, minutes, seconds = firstLine.split(" --> ")[0].replace(",", ".").split(":")
    start = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    assert abs(start - media["clipCues"][0][0]) < 0.3, firstLine


async def test_sync_of_another_users_task_is_hidden(pool, viewer):
    from app.core.cache import getCacheClient

    await subtitle_sync.saveJob(await getCacheClient(), {"jobId": "foreignjob", "userId": -1, "status": "queued"})
    async with apiAs(viewer, WITH_DOWNLOAD) as api:
        assert (await api.get("/subtitles/sync/foreignjob")).status_code == 404


async def test_downloads_after_import_add_profile_languages_when_switched_on(
    pool, library, media, viewer, monkeypatch
):
    from app.tasks import subtitle_search as searchTask

    asked = []

    def downloadBest(videos, languages, **kwargs):
        asked.append({str(language) for language in languages})
        return {}

    monkeypatch.setattr(searchTask, "download_best_subtitles", downloadBest)
    await pool.execute("DELETE FROM app_settings WHERE key = 'subtitle_languages'")
    await pool.execute("UPDATE viewer_profiles SET subtitle_language = 'fr' WHERE id = $1", viewer["profileId"])
    result = await searchTask.async_search_subtitles(library["film"], "movie", media["film"])
    assert result["reason"] == "No subtitles found"
    # English comes from the media profile and is left out, since Film.en.sup is next to the file.
    assert asked == [{"fr"}]

    await pool.execute("UPDATE media_profiles SET subtitle_languages = '{}' WHERE id = $1", library["mediaProfile"])
    try:
        result = await searchTask.async_search_subtitles(library["film"], "movie", media["film"])
        assert result["reason"] == "All languages already present"
        assert len(asked) == 1
    finally:
        await pool.execute(
            "UPDATE media_profiles SET subtitle_languages = '{en}' WHERE id = $1", library["mediaProfile"]
        )


async def test_nightly_download_of_missing_profile_languages(pool, library, media, viewer, monkeypatch):
    from app.tasks import subtitle_search as searchTask

    calls = []

    async def fakeSearch(mediaId, mediaType, path, info_hash=None, season=None, episode=None, languages=None):
        calls.append((mediaId, mediaType, path, list(languages or [])))
        if path == media["clip"]:
            with open(os.path.join(os.path.dirname(path), "Clip.fr.srt"), "w", encoding="utf-8") as output:
                output.write(srtText([(1.0, 2.0)]))
            return {"status": "success", "subtitles_downloaded": 1}
        return {"status": "success", "subtitles_downloaded": 0}

    monkeypatch.setattr(searchTask, "async_search_subtitles", fakeSearch)
    await pool.execute("UPDATE viewer_profiles SET subtitle_language = 'fr' WHERE id = $1", viewer["profileId"])
    async with apiAs(viewer, PLAY_ALL) as api:
        await startSession(api, "movie", library["film"])
        await startSession(api, "movie", library["clip"])
    fileIds = {
        row["file_path"]: row["id"]
        for row in await pool.fetch(
            "SELECT id, file_path FROM media_files WHERE file_path = ANY($1::text[])", [media["film"], media["clip"]]
        )
    }
    try:
        outcome = await searchTask.downloadMissingSubtitles(limit=10_000)
        assert outcome["status"] == "success"
        mine = {call[2]: call for call in calls if call[2] in fileIds}
        assert mine[media["film"]][:2] == (library["film"], "movie")
        assert "fr" in mine[media["film"]][3] and "en" not in mine[media["film"]][3]
        attempts = {
            (row["media_file_id"], row["language"]): row["found"]
            for row in await pool.fetch(
                "SELECT * FROM subtitle_download_attempts WHERE media_file_id = ANY($1::int[])", list(fileIds.values())
            )
        }
        assert attempts[(fileIds[media["clip"]], "fr")] is True
        assert attempts[(fileIds[media["film"]], "fr")] is False

        calls.clear()
        await searchTask.downloadMissingSubtitles(limit=10_000)
        assert not [call for call in calls if call[2] in fileIds]

        await pool.execute(
            "DELETE FROM subtitle_download_attempts WHERE media_file_id = ANY($1::int[])", list(fileIds.values())
        )
        await pool.execute(
            "UPDATE media_profiles SET subtitle_languages = '{}' WHERE id = $1", library["mediaProfile"]
        )
        calls.clear()
        await searchTask.downloadMissingSubtitles(limit=10_000)
        assert not [call for call in calls if call[2] in fileIds]
    finally:
        await pool.execute(
            "UPDATE media_profiles SET subtitle_languages = '{en}' WHERE id = $1", library["mediaProfile"]
        )
        await pool.execute(
            "DELETE FROM subtitle_download_attempts WHERE media_file_id = ANY($1::int[])", list(fileIds.values())
        )
        await pool.execute("UPDATE viewer_profiles SET subtitle_language = NULL WHERE id = $1", viewer["profileId"])
        clipFr = os.path.join(os.path.dirname(media["clip"]), "Clip.fr.srt")
        if os.path.exists(clipFr):
            os.remove(clipFr)
