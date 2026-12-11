"""Watch mode browse filters and banner summaries. Movies filter by watch state, rating, runtime, age rating and
picture. Shows filter by airing status and type as well. The options list the age ratings with their certification,
and the summary of each section counts what its banner shows, for the viewer's profile."""

from datetime import datetime

import pytest

from tests.integration.api.librarySupport import insertRow
from tests.integration.api.watchSupport import PLAY_ALL, VIEW_ALL, account, setProgress, watchApi

ALL = VIEW_ALL + PLAY_ALL
FILTERED = "Wtst Filterable"

__all__ = ["account"]


async def addFile(pool, mediaType, mediaId, path, resolution, hdrType=None, dvProfile=None):
    return await insertRow(
        pool,
        "media_files",
        media_type=mediaType,
        media_id=mediaId,
        file_path=path,
        file_name=path.rsplit("/", 1)[-1],
        resolution=resolution,
        hdr=False,
        hdr_type=hdrType,
        dv_profile=dvProfile,
    )


async def removeFilterLibrary(pool):
    """Delete every row this module adds, found by its Wtst F title or path, so an interrupted run leaves nothing."""
    await pool.execute("DELETE FROM media_files WHERE file_path LIKE '/wtstf/%'")
    await pool.execute(
        "DELETE FROM watch_progress WHERE media_type = 'movie' AND media_id IN (SELECT id FROM movies WHERE title LIKE 'Wtst F %')"
    )
    await pool.execute("DELETE FROM tracks WHERE album_id IN (SELECT id FROM albums WHERE title LIKE 'Wtst F %')")
    await pool.execute("DELETE FROM albums WHERE title LIKE 'Wtst F %'")
    await pool.execute("DELETE FROM artists WHERE name LIKE 'Wtst F %'")
    await pool.execute(
        "DELETE FROM anime_episodes WHERE anime_id IN (SELECT id FROM anime WHERE title LIKE 'Wtst F %')"
    )
    await pool.execute("DELETE FROM anime WHERE title LIKE 'Wtst F %'")
    await pool.execute("DELETE FROM episodes WHERE show_id IN (SELECT id FROM shows WHERE title LIKE 'Wtst F %')")
    await pool.execute("DELETE FROM shows WHERE title LIKE 'Wtst F %'")
    await pool.execute("DELETE FROM movies WHERE title LIKE 'Wtst F %'")


@pytest.fixture(scope="module")
async def filterLibrary(pool):
    """Three movies, three shows and an anime of one genre, with runtimes, ratings, certifications and files."""
    await removeFilterLibrary(pool)
    ids = {}
    common = {"status": "downloaded", "monitored": True, "genres": [FILTERED]}
    ids["short"] = await insertRow(
        pool,
        "movies",
        title="Wtst F Short",
        runtime=80,
        rating=5.0,
        certifications={"US": "G"},
        release_date=datetime(2001, 1, 1),
        has_file=True,
        backdrop_path="/wtstShort.jpg",
        **common,
    )
    ids["standard"] = await insertRow(
        pool,
        "movies",
        title="Wtst F Standard",
        runtime=120,
        rating=7.5,
        certifications={"US": "PG-13"},
        release_date=datetime(2002, 1, 1),
        has_file=True,
        **common,
    )
    ids["long"] = await insertRow(
        pool,
        "movies",
        title="Wtst F Long",
        runtime=170,
        rating=8.5,
        certifications={"US": "R"},
        release_date=datetime(2003, 1, 1),
        has_file=True,
        **common,
    )
    ids["running"] = await insertRow(
        pool,
        "shows",
        title="Wtst F Running",
        metadata_status="Returning Series",
        rating=8.0,
        certifications={"US": "TV-14"},
        **common,
    )
    ids["ended"] = await insertRow(
        pool,
        "shows",
        title="Wtst F Ended",
        metadata_status="Ended",
        rating=6.0,
        certifications={"US": "TV-PG"},
        **common,
    )
    ids["legacy"] = await insertRow(pool, "shows", title="Wtst F Legacy", in_production=True, **common)
    ids["runningEpisodes"] = [
        await insertRow(
            pool,
            "episodes",
            show_id=ids["running"],
            season_number=1,
            episode_number=number,
            has_file=True,
            monitored=True,
        )
        for number in (1, 2)
    ]
    ids["endedEpisode"] = await insertRow(
        pool, "episodes", show_id=ids["ended"], season_number=1, episode_number=1, has_file=True, monitored=True
    )
    ids["legacyEpisode"] = await insertRow(
        pool, "episodes", show_id=ids["legacy"], season_number=1, episode_number=1, has_file=True, monitored=True
    )
    ids["anime"] = await insertRow(
        pool,
        "anime",
        title="Wtst F Anime",
        metadata_status="FINISHED",
        rating=7.0,
        is_adult=False,
        has_file=True,
        **{**common, "genres": [{"name": FILTERED}]},
    )
    ids["animeEpisode"] = await insertRow(
        pool, "anime_episodes", anime_id=ids["anime"], episode_number=1, has_file=True, monitored=True
    )
    await addFile(pool, "movie", ids["short"], "/wtstf/short.mkv", "1920x1080", "SDR")
    await addFile(pool, "movie", ids["standard"], "/wtstf/standard.mkv", "3840x2160", "HDR10")
    await addFile(pool, "movie", ids["long"], "/wtstf/long.mkv", "3840x1600", "DV", 8)
    yield ids
    await removeFilterLibrary(pool)


async def titles(api, section, **params):
    response = await api.get(
        f"/watch/browse/{section}", params={"genre": FILTERED, "sort": "title", "limit": 120, **params}
    )
    assert response.status_code == 200, response.text
    return [card["title"] for card in response.json()["items"] if card["title"].startswith("Wtst F ")]


async def summary(api, section):
    response = await api.get(f"/watch/browse/{section}/summary")
    assert response.status_code == 200, response.text
    return response.json()


async def test_movies_filter_by_watch_state(pool, filterLibrary, account):
    profileId = account["profileId"]
    await setProgress(pool, profileId, "movie", filterLibrary["standard"], 7200, 7200, watched=True)
    await setProgress(pool, profileId, "movie", filterLibrary["long"], 600, 10200)
    async with watchApi(pool, account, ALL) as api:
        assert await titles(api, "movies", watch="unwatched") == ["Wtst F Short"]
        assert await titles(api, "movies", watch="inProgress") == ["Wtst F Long"]
        assert await titles(api, "movies", watch="watched") == ["Wtst F Standard"]
        # The older unwatched flag keeps everything not finished, in progress included.
        assert await titles(api, "movies", unwatched="true") == ["Wtst F Long", "Wtst F Short"]
        assert (await api.get("/watch/browse/movies", params={"watch": "skipped"})).status_code == 400
    async with watchApi(pool, account, ALL, profileId=account["otherId"]) as api:
        assert len(await titles(api, "movies", watch="unwatched")) == 3


async def test_movies_filter_by_rating_runtime_and_age(pool, filterLibrary, account):
    async with watchApi(pool, account, ALL) as api:
        assert await titles(api, "movies", minRating=7) == ["Wtst F Long", "Wtst F Standard"]
        assert await titles(api, "movies", minRating=8.5) == ["Wtst F Long"]
        assert await titles(api, "movies", runtime="short") == ["Wtst F Short"]
        assert await titles(api, "movies", runtime="standard") == ["Wtst F Standard"]
        assert await titles(api, "movies", runtime="long") == ["Wtst F Long"]
        assert await titles(api, "movies", maxAge=13) == ["Wtst F Short", "Wtst F Standard"]
        assert await titles(api, "movies", maxAge=0) == ["Wtst F Short"]
        assert (await api.get("/watch/browse/movies", params={"runtime": "epic"})).status_code == 400
        assert (await api.get("/watch/browse/movies", params={"minRating": 11})).status_code == 422


async def test_movies_filter_by_picture(pool, filterLibrary, account):
    async with watchApi(pool, account, ALL) as api:
        assert await titles(api, "movies", picture="4k") == ["Wtst F Long", "Wtst F Standard"]
        # An SDR file is probed with hdr_type SDR and does not count as HDR.
        assert await titles(api, "movies", picture="hdr") == ["Wtst F Long", "Wtst F Standard"]
        assert await titles(api, "movies", picture="dv") == ["Wtst F Long"]
        assert await titles(api, "movies", hdr="true") == ["Wtst F Long", "Wtst F Standard"]
        assert await titles(api, "movies", resolution="2160p") == ["Wtst F Long", "Wtst F Standard"]
        assert (await api.get("/watch/browse/movies", params={"picture": "8k"})).status_code == 400


async def test_shows_filter_by_status_type_and_watch_state(pool, filterLibrary, account):
    profileId = account["profileId"]
    await setProgress(pool, profileId, "episode", filterLibrary["runningEpisodes"][0], 2500, 2500, watched=True)
    await setProgress(pool, profileId, "episode", filterLibrary["endedEpisode"], 2500, 2500, watched=True)
    async with watchApi(pool, account, ALL) as api:
        assert await titles(api, "shows", status="continuing") == ["Wtst F Legacy", "Wtst F Running"]
        assert await titles(api, "shows", status="ended") == ["Wtst F Anime", "Wtst F Ended"]
        assert await titles(api, "shows", kind="anime") == ["Wtst F Anime"]
        assert await titles(api, "shows", kind="show") == ["Wtst F Ended", "Wtst F Legacy", "Wtst F Running"]
        assert await titles(api, "shows", watch="inProgress") == ["Wtst F Running"]
        assert await titles(api, "shows", watch="watched") == ["Wtst F Ended"]
        assert await titles(api, "shows", watch="unwatched") == ["Wtst F Anime", "Wtst F Legacy"]
        assert await titles(api, "shows", minRating=7, kind="show") == ["Wtst F Running"]
        assert await titles(api, "shows", maxAge=10) == ["Wtst F Ended"]
        assert await titles(api, "shows", picture="4k") == []
        assert (await api.get("/watch/browse/shows", params={"kind": "cartoon"})).status_code == 400


async def test_options_list_age_ratings_with_their_certification(pool, filterLibrary, account):
    async with watchApi(pool, account, ALL) as api:
        options = (await api.get("/watch/browse/movies/options")).json()
        ages = {entry["age"]: entry for entry in options["ageRatings"]}
        assert [entry["age"] for entry in options["ageRatings"]] == sorted(ages)
        assert ages[13]["label"] == "PG-13" and ages[13]["count"] >= 1
        assert ages[0]["count"] >= 1
        assert (await api.get("/watch/browse/albums/options")).json()["ageRatings"] == []
    async with watchApi(pool, account, ALL, profileId=account["kidsId"]) as api:
        options = (await api.get("/watch/browse/movies/options")).json()
        assert all(entry["age"] <= 12 for entry in options["ageRatings"])


async def test_movie_summary_counts_what_the_banner_shows(pool, filterLibrary, account):
    async with watchApi(pool, account, ALL) as api:
        before = await summary(api, "movies")
        movieId = await insertRow(
            pool,
            "movies",
            title="Wtst F Summary",
            status="downloaded",
            monitored=True,
            has_file=True,
            backdrop_path="/wtstSummary.jpg",
        )
        fileId = await addFile(pool, "movie", movieId, "/wtstf/summary.mkv", "3840x2160", "HDR10")
        try:
            after = await summary(api, "movies")
            delta = {key: after["stats"][key] - before["stats"][key] for key in before["stats"]}
            assert delta == {"total": 1, "unwatched": 1, "inProgress": 0, "continuing": 0}
            assert all(isinstance(image, str) and image for image in after["images"])
            assert 0 < len(after["images"]) <= 16
            await setProgress(pool, account["profileId"], "movie", movieId, 300, 6000)
            started = await summary(api, "movies")
            assert started["stats"]["unwatched"] == before["stats"]["unwatched"]
            assert started["stats"]["inProgress"] == before["stats"]["inProgress"] + 1
        finally:
            await pool.execute("DELETE FROM watch_progress WHERE media_type = 'movie' AND media_id = $1", movieId)
            await pool.execute("DELETE FROM media_files WHERE id = $1", fileId)
            await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


async def test_show_and_music_summaries(pool, filterLibrary, account):
    async with watchApi(pool, account, ALL) as api:
        shows = (await summary(api, "shows"))["stats"]
        assert shows["total"] == shows["shows"] + shows["anime"]
        before = await summary(api, "albums")
        showId = await insertRow(
            pool, "shows", title="Wtst F Airing", status="downloaded", monitored=True, metadata_status="In Production"
        )
        await insertRow(
            pool, "episodes", show_id=showId, season_number=1, episode_number=1, has_file=True, monitored=True
        )
        artistId = await insertRow(pool, "artists", name="Wtst F Artist", monitored=True, has_files=True)
        albumId = await insertRow(
            pool,
            "albums",
            title="Wtst F Album",
            artist_id=artistId,
            artist_name="Wtst F Artist",
            cover_xl="https://cdn.example/wtstf.jpg",
            has_file=True,
            status="downloaded",
            monitored=True,
        )
        for number in (1, 2):
            await insertRow(
                pool,
                "tracks",
                title=f"Wtst F Song {number}",
                album_id=albumId,
                track_position=number,
                disk_number=1,
                has_file=True,
            )
        await insertRow(
            pool, "tracks", title="Wtst F Missing", album_id=albumId, track_position=3, disk_number=1, has_file=False
        )
        try:
            afterShows = (await summary(api, "shows"))["stats"]
            assert afterShows["shows"] == shows["shows"] + 1
            assert afterShows["continuing"] == shows["continuing"] + 1
            assert afterShows["unwatched"] == shows["unwatched"] + 1
            after = await summary(api, "albums")
            delta = {key: after["stats"][key] - before["stats"][key] for key in before["stats"]}
            assert delta == {"albums": 1, "artists": 1, "tracks": 2}
            assert "https://cdn.example/wtstf.jpg" in after["images"] or len(after["images"]) == 16
        finally:
            await pool.execute("DELETE FROM tracks WHERE album_id = $1", albumId)
            await pool.execute("DELETE FROM albums WHERE id = $1", albumId)
            await pool.execute("DELETE FROM artists WHERE id = $1", artistId)
            await pool.execute("DELETE FROM episodes WHERE show_id = $1", showId)
            await pool.execute("DELETE FROM shows WHERE id = $1", showId)


async def test_summary_follows_the_view_permissions(pool, filterLibrary, account):
    async with watchApi(pool, account, ["movies.view"]) as api:
        shows = await summary(api, "shows")
        assert shows == {
            "stats": {
                "total": 0,
                "unwatched": 0,
                "inProgress": 0,
                "continuing": 0,
                "shows": 0,
                "anime": 0,
            },
            "images": [],
        }
        assert (await api.get("/watch/browse/everything/summary")).status_code == 422
