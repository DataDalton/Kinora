"""Versions of movies and episodes. The Watch detail lists them, a session without a fileId plays the best one the
device plays without converting within the profile's quality limit, and a version the profile picks is remembered
for the movie, or for the show across its episodes, by resolution, HDR format and edition."""

import os

import pytest

from app.services import media_files
from tests.integration.api.librarySupport import insertRow
from tests.integration.api.watchSupport import PLAY_ALL, VIEW_ALL, account, watchApi

__all__ = ["account"]

ALL = VIEW_ALL + PLAY_ALL
CHROME = {
    "videoCodecs": ["h264", "vp9", "av1"],
    "audioCodecs": ["aac", "mp3", "opus", "flac"],
    "containers": ["mp4", "webm"],
    "nativeHls": False,
    "mse": True,
    "hdr": {"hdr10": False, "hlg": False, "dolbyVision": False},
    "maxHeight": 2160,
    "maxAudioChannels": 2,
}


def streams(codec, width, height):
    return [
        {"type": "video", "index": 0, "codec": codec, "width": width, "height": height, "pixFmt": "yuv420p"},
        {"type": "audio", "index": 1, "codec": "aac", "channels": 2, "language": "en", "default": True},
    ]


async def addVersion(pool, path, ownerType, ownerId, codec, width, height):
    """A file on disk under the test's folder with a current stored probe."""
    with open(path, "wb") as handle:
        handle.write(b"\0" * 64)
    return await insertRow(
        pool,
        "media_files",
        media_type=ownerType,
        media_id=ownerId,
        file_path=path,
        file_name=os.path.basename(path),
        file_size=64,
        container="MP4",
        resolution=f"{width}x{height}",
        codec=codec.upper(),
        audio_codec="AAC",
        audio_channels="stereo",
        duration_seconds=60.0,
        bit_rate=1_000_000,
        streams=streams(codec, width, height),
        chapters=[],
        probe_version=media_files.PROBE_VERSION,
    )


@pytest.fixture
async def versionedMovie(pool, tmp_path):
    """A movie with an SD recorded file, a 720p Extended version and a 4K HEVC IMAX version."""
    folder = tmp_path / "Versions Movie (2020)"
    folder.mkdir()
    recorded = str(folder / "Versions Movie (2020).mp4")
    movieId = await insertRow(
        pool,
        "movies",
        title="Versions Movie",
        status="downloaded",
        monitored=True,
        has_file=True,
        file_path=recorded,
    )
    ids = {
        "recorded": await addVersion(pool, recorded, "movie", movieId, "h264", 640, 360),
        "extended": await addVersion(
            pool, str(folder / "Versions Movie (2020) - Extended.mp4"), "movie", movieId, "h264", 1280, 720
        ),
        "imax": await addVersion(
            pool, str(folder / "Versions Movie (2020) - IMAX.mp4"), "movie", movieId, "hevc", 3840, 2160
        ),
    }
    yield {"id": movieId, **ids}
    await pool.execute("DELETE FROM show_preferences WHERE show_type = 'movie' AND show_id = $1", movieId)
    await pool.execute("DELETE FROM media_files WHERE media_type = 'movie' AND media_id = $1", movieId)
    await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


@pytest.fixture
async def versionedShow(pool, tmp_path):
    """A show whose first two episodes have an SD recorded file and a 720p v2 version, and a third with one file."""
    folder = tmp_path / "Versions Show" / "Season 01"
    folder.mkdir(parents=True)
    showId = await insertRow(pool, "shows", title="Versions Show", status="downloaded", monitored=True)
    episodes = {}
    for number in (1, 2, 3):
        recorded = str(folder / f"Versions Show - S01E0{number}.mp4")
        episodeId = await insertRow(
            pool,
            "episodes",
            show_id=showId,
            season_number=1,
            episode_number=number,
            title=f"Versions Episode {number}",
            has_file=True,
            monitored=True,
            file_path=recorded,
        )
        entry = {"id": episodeId, "recorded": await addVersion(pool, recorded, "show", showId, "h264", 640, 360)}
        if number < 3:
            entry["v2"] = await addVersion(
                pool, str(folder / f"Versions Show - S01E0{number} - v2.mp4"), "show", showId, "h264", 1280, 720
            )
        episodes[number] = entry
    yield {"id": showId, "episodes": episodes}
    await pool.execute("DELETE FROM show_preferences WHERE show_type = 'show' AND show_id = $1", showId)
    await pool.execute("DELETE FROM media_files WHERE media_type = 'show' AND media_id = $1", showId)
    await pool.execute("DELETE FROM episodes WHERE show_id = $1", showId)
    await pool.execute("DELETE FROM shows WHERE id = $1", showId)


async def play(api, mediaType, mediaId, **extra):
    """Start a session, stop it and return its answer."""
    answer = await api.post(
        "/playback/sessions",
        json={"mediaType": mediaType, "mediaId": mediaId, "capabilities": CHROME, **extra},
    )
    assert answer.status_code == 200, answer.text
    session = answer.json()
    await api.post(f"/playback/sessions/{session['playSessionId']}/stop", json={"position": 1})
    return session


async def test_the_movie_detail_and_the_versions_route_list_every_version(pool, account, versionedMovie):
    async with watchApi(pool, account, ALL) as api:
        detail = (await api.get(f"/watch/item/movie/{versionedMovie['id']}")).json()
        listed = await api.post(
            "/playback/versions",
            json={"mediaType": "movie", "mediaId": versionedMovie["id"], "capabilities": CHROME},
        )
    assert [entry["fileId"] for entry in detail["versions"]] == [
        versionedMovie["recorded"],
        versionedMovie["extended"],
        versionedMovie["imax"],
    ]
    first, extended, imax = detail["versions"]
    assert first["recorded"] is True and extended["recorded"] is False
    assert first["label"] == "SD · AAC Stereo · 1 MB"
    assert extended["label"] == "720p · AAC Stereo · Extended · 1 MB"
    assert (imax["resolution"], imax["edition"], imax["hdr"]) == ("4K", "IMAX", None)
    assert extended["sizeBytes"] == 64 and extended["audio"] == "AAC Stereo"

    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["versions"] == detail["versions"]
    # The 4K version needs HEVC, which this browser can't play, so the 720p version plays.
    assert body["defaultFileId"] == versionedMovie["extended"]
    assert body["rememberedFileId"] is None and body["remembered"] is None


async def test_a_session_without_a_file_plays_the_best_version_within_the_quality_limit(pool, account, versionedMovie):
    async with watchApi(pool, account, ALL) as api:
        session = await play(api, "movie", versionedMovie["id"])
        assert session["fileId"] == versionedMovie["extended"]
        assert [entry["fileId"] for entry in session["versions"]][0] == versionedMovie["recorded"]

        limited = await play(api, "movie", versionedMovie["id"], maxHeight=480)
        assert limited["fileId"] == versionedMovie["recorded"]

        await pool.execute("UPDATE viewer_profiles SET max_quality = '480' WHERE id = $1", account["profileId"])
        try:
            profileLimited = await play(api, "movie", versionedMovie["id"])
        finally:
            await pool.execute(
                "UPDATE viewer_profiles SET max_quality = 'original' WHERE id = $1", account["profileId"]
            )
        assert profileLimited["fileId"] == versionedMovie["recorded"]

        # A named file is played as named, so a version this account can't convert is refused.
        refused = await api.post(
            "/playback/sessions",
            json={
                "mediaType": "movie",
                "mediaId": versionedMovie["id"],
                "fileId": versionedMovie["imax"],
                "capabilities": CHROME,
            },
        )
        assert refused.status_code == 403


async def test_a_picked_movie_version_is_remembered_until_it_is_forgotten(pool, account, versionedMovie):
    movieId = versionedMovie["id"]
    async with watchApi(pool, account, ALL) as api:
        saved = await api.put(
            f"/playback/versions/movie/{movieId}/choice", json={"fileId": versionedMovie["recorded"]}
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["remembered"] == {"resolution": "SD", "hdr": None, "edition": None}
        assert saved.json()["rememberedFileId"] == versionedMovie["recorded"]

        session = await play(api, "movie", movieId)
        assert session["fileId"] == versionedMovie["recorded"]
        listed = (
            await api.post(
                "/playback/versions", json={"mediaType": "movie", "mediaId": movieId, "capabilities": CHROME}
            )
        ).json()
        assert listed["defaultFileId"] == versionedMovie["recorded"]
        assert listed["rememberedFileId"] == versionedMovie["recorded"]

        wrong = await api.put(f"/playback/versions/movie/{movieId}/choice", json={"fileId": -1})
        assert wrong.status_code == 400

        forgotten = await api.put(f"/playback/versions/movie/{movieId}/choice", json={"fileId": None})
        assert forgotten.json()["remembered"] is None
        session = await play(api, "movie", movieId)
        assert session["fileId"] == versionedMovie["extended"]

    # Other profiles keep their own choice.
    async with watchApi(pool, account, ALL) as api:
        await api.put(f"/playback/versions/movie/{movieId}/choice", json={"fileId": versionedMovie["recorded"]})
    async with watchApi(pool, account, ALL, profileId=account["otherId"]) as api:
        session = await play(api, "movie", movieId)
        assert session["fileId"] == versionedMovie["extended"]


async def test_episode_versions_are_found_in_the_season_folder(pool, account, versionedShow):
    first, second, third = (versionedShow["episodes"][number] for number in (1, 2, 3))
    async with pool.acquire() as conn:
        files = await media_files.playableFiles(conn, "episode", first["id"])
        single = await media_files.playableFiles(conn, "episode", third["id"])
    assert [row["id"] for row in files] == [first["recorded"], first["v2"]]
    assert [row["id"] for row in single] == [third["recorded"]]

    async with watchApi(pool, account, ALL) as api:
        detail = (await api.get(f"/watch/item/show/{versionedShow['id']}")).json()
    episodes = {episode["id"]: episode for episode in detail["seasons"][0]["episodes"]}
    assert [entry["fileId"] for entry in episodes[first["id"]]["versions"]] == [first["recorded"], first["v2"]]
    assert [entry["fileId"] for entry in episodes[second["id"]]["versions"]] == [second["recorded"], second["v2"]]
    assert episodes[third["id"]]["versions"] == []
    assert episodes[first["id"]]["versions"][1]["label"] == "720p · AAC Stereo · 1 MB"
    assert detail["versions"] == []


async def test_a_version_picked_for_one_episode_carries_over_to_the_next(pool, account, versionedShow):
    first, second, third = (versionedShow["episodes"][number] for number in (1, 2, 3))
    async with watchApi(pool, account, ALL) as api:
        automatic = await play(api, "episode", first["id"])
        assert automatic["fileId"] == first["v2"]

        picked = await play(api, "episode", first["id"], fileId=first["recorded"], rememberVersion=True)
        assert picked["fileId"] == first["recorded"]

        following = await play(api, "episode", second["id"])
        assert following["fileId"] == second["recorded"]
        # An episode without a matching version still plays its own file.
        assert (await play(api, "episode", third["id"]))["fileId"] == third["recorded"]

        # A session that names a file without rememberVersion leaves the choice alone.
        await play(api, "episode", second["id"], fileId=second["v2"])
        assert (await play(api, "episode", second["id"]))["fileId"] == second["recorded"]

        await api.put(f"/playback/versions/episode/{first['id']}/choice", json={"fileId": first["v2"]})
        assert (await play(api, "episode", second["id"]))["fileId"] == second["v2"]
