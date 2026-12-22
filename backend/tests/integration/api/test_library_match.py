"""Fix match searches by title or link, moves an item onto the chosen title with its files, episodes and
watch history kept, and changes nothing when the provider fails or another item holds the title."""

import json
import os
from datetime import datetime
from pathlib import Path

import pytest

from app.services import library_match, media_types
from tests.integration.api.librarySupport import (
    clientWith,
    insertRow,
    rootFolders,
    viewerClient,
    writeFile,
)  # noqa: F401
from tests.integration.apiSupport import systemAdminClient  # noqa: F401

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "metadata"
WRONG_ID = 970001
RIGHT_ID = 970002
HELD_ID = 970003
BROKEN_ID = 970004


def loadFixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def seasonPayload(number: int, count: int) -> dict:
    return {
        "season_number": number,
        "name": f"Right Season {number}",
        "air_date": "2010-01-01",
        "episodes": [
            {"episode_number": index, "name": f"Right {number}x{index}", "air_date": "2010-01-01", "runtime": 40}
            for index in range(1, count + 1)
        ],
    }


@pytest.fixture
def providers(monkeypatch):
    """TMDB and AniList answer from the recorded fixtures under any id but BROKEN_ID. Yields what the test may change."""
    from app.services import artwork
    from app.services.metadata.anilist import anilist_service
    from app.services.metadata.tmdb import tmdb_service

    movie, show, anime = loadFixture("tmdb_movie.json"), loadFixture("tmdb_tv.json"), loadFixture("anilist_anime.json")
    state = {"seasons": {1: 2}, "listed": None, "searches": [], "animeEpisodes": 2, "artwork": []}

    def refuse(externalId):
        if externalId == BROKEN_ID:
            raise ConnectionError("provider unreachable")

    async def getMovie(tmdbId):
        refuse(tmdbId)
        return {**movie, "id": tmdbId}

    async def getTv(tmdbId):
        refuse(tmdbId)
        listed = state["listed"] or list(state["seasons"])
        return {**show, "id": tmdbId, "seasons": [{"season_number": number} for number in listed]}

    async def getTvSeasons(tmdbId, numbers):
        return {n: seasonPayload(n, state["seasons"][n]) for n in numbers if n in state["seasons"]}

    async def getAnime(anilistId):
        refuse(anilistId)
        return {**anime, "id": anilistId}

    async def getEpisodeSchedule(anilistId):
        return {"episodes": state["animeEpisodes"], "status": "FINISHED", "nextEpisode": None, "airDates": {}}

    async def searchMovie(query, year=None):
        state["searches"].append(query)
        return [
            {"id": tmdbId, "title": f"Found {tmdbId}", "release_date": "1999-03-31", "poster_path": "/found.jpg"}
            for tmdbId in (RIGHT_ID, WRONG_ID, HELD_ID)
        ]

    async def findByImdbId(imdbId, kind):
        state["searches"].append((imdbId, kind))
        return [{"id": RIGHT_ID, "title": "The Matrix", "release_date": "1999-03-31"}] if kind == "movie" else []

    async def writeArtwork(folder, poster, backdrop):
        state["artwork"].append((folder, poster))
        return 2

    monkeypatch.setattr(tmdb_service, "get_movie", getMovie)
    monkeypatch.setattr(tmdb_service, "get_tv", getTv)
    monkeypatch.setattr(tmdb_service, "get_tv_seasons", getTvSeasons)
    monkeypatch.setattr(tmdb_service, "search_movie", searchMovie)
    monkeypatch.setattr(tmdb_service, "findByImdbId", findByImdbId)
    monkeypatch.setattr(anilist_service, "get_anime", getAnime)
    monkeypatch.setattr(anilist_service, "getEpisodeSchedule", getEpisodeSchedule)
    monkeypatch.setattr(artwork, "write_video_artwork", writeArtwork)
    return state


@pytest.fixture
async def rows(pool):
    """Adds library rows and deletes them afterwards."""
    added = []

    async def add(table, **values):
        rowId = await insertRow(pool, table, **{"status": "wanted", "monitored": True, **values})
        added.append((table, rowId))
        return rowId

    yield add
    for table, rowId in reversed(added):
        await pool.execute(f"DELETE FROM {table} WHERE id = $1", rowId)


@pytest.mark.parametrize(
    "kind, query, expected",
    [
        ("movie", "  The Matrix ", library_match.Lookup(title="The Matrix")),
        ("movie", "1917", library_match.Lookup(title="1917")),
        ("movie", "https://www.imdb.com/title/tt0133093/?ref_=x", library_match.Lookup(imdbId="tt0133093")),
        ("show", "tt0903747", library_match.Lookup(imdbId="tt0903747")),
        ("movie", "https://www.themoviedb.org/movie/603-the-matrix", library_match.Lookup(externalId=603)),
        ("show", "themoviedb.org/tv/1396", library_match.Lookup(externalId=1396)),
        ("anime", "https://anilist.co/anime/1535/Death-Note/", library_match.Lookup(externalId=1535)),
    ],
)
def test_links_and_titles_are_told_apart(kind, query, expected):
    assert library_match.parseQuery(library_match.MATCHABLE[kind], query) == expected


@pytest.mark.parametrize(
    "kind, query",
    [
        ("movie", "https://www.themoviedb.org/tv/1396"),
        ("show", "https://www.themoviedb.org/movie/603"),
        ("movie", "https://anilist.co/anime/1535"),
        ("anime", "https://www.imdb.com/title/tt0877057/"),
    ],
)
def test_a_link_to_another_kind_of_title_is_refused(kind, query):
    with pytest.raises(library_match.MatchError):
        library_match.parseQuery(library_match.MATCHABLE[kind], query)


async def test_searching_marks_the_current_title_and_the_ones_already_in_the_library(
    systemAdminClient, providers, rows
):
    movieId = await rows(
        "movies", title="Wrong", tmdb_id=WRONG_ID, has_file=True, file_path="/m/The.Matrix.1999.1080p.mkv"
    )
    heldId = await rows("movies", title="Held", tmdb_id=HELD_ID, has_file=False)

    response = await systemAdminClient.get(f"/library-match/movie/{movieId}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["query"] == "The Matrix", "the first search did not come from the file name"
    found = {entry["externalId"]: entry for entry in body["candidates"]}
    assert (found[RIGHT_ID]["current"], found[RIGHT_ID]["libraryId"]) == (False, None)
    assert (found[WRONG_ID]["current"], found[WRONG_ID]["libraryId"]) == (True, None)
    assert (found[HELD_ID]["current"], found[HELD_ID]["libraryId"]) == (False, heldId)
    assert found[RIGHT_ID]["year"] == 1999

    linked = await systemAdminClient.get(
        f"/library-match/movie/{movieId}", params={"query": "https://www.imdb.com/title/tt0133093/"}
    )
    assert [entry["title"] for entry in linked.json()["candidates"]] == ["The Matrix"]
    assert providers["searches"] == ["The Matrix", ("tt0133093", "movie")]


async def test_a_movie_takes_the_new_title_and_keeps_its_file_and_history(
    systemAdminClient, pool, adminUser, providers, rows, rootFolders  # noqa: F811
):
    folder = rootFolders["movies"]
    path = writeFile(os.path.join(folder["root"], "Wrong (2001)", "Wrong.mkv"))
    movieId = await rows(
        "movies",
        title="Wrong",
        tmdb_id=WRONG_ID,
        imdb_id="tt0000001",
        tagline="Old tagline",
        collection_id=5,
        collection_name="Old Series",
        keywords=["old"],
        logo_path="/old.png",
        digital_release_date=datetime(2001, 1, 1).date(),
        has_file=True,
        file_path=path,
        root_folder_id=folder["id"],
        monitored=False,
    )
    userId = adminUser.id
    profileId = await pool.fetchval("SELECT min(id) FROM viewer_profiles WHERE user_id = $1", userId)
    ownProfile = profileId is None
    if ownProfile:
        profileId = await insertRow(pool, "viewer_profiles", user_id=userId, name="Match")
    await insertRow(
        pool,
        "watch_progress",
        profile_id=profileId,
        user_id=userId,
        media_type="movie",
        media_id=movieId,
        position_seconds=600.0,
    )
    try:
        response = await systemAdminClient.post(f"/library-match/movie/{movieId}", json={"externalId": RIGHT_ID})
        assert response.status_code == 200, response.text
        assert response.json() == {"id": movieId, "title": "The Matrix"}
        movie = await pool.fetchrow("SELECT * FROM movies WHERE id = $1", movieId)
        assert (movie["title"], movie["tmdb_id"], movie["imdb_id"]) == ("The Matrix", RIGHT_ID, "tt0133093")
        assert (movie["file_path"], movie["has_file"], movie["monitored"]) == (path, True, False)
        assert movie["keywords"] != ["old"] and movie["logo_path"] is None and movie["collection_id"] != 5
        assert movie["digital_release_date"] != datetime(2001, 1, 1).date()
        assert os.path.exists(path)
        position = await pool.fetchval(
            "SELECT position_seconds FROM watch_progress WHERE profile_id = $1 AND media_type = 'movie' AND media_id = $2",
            profileId,
            movieId,
        )
        assert position == 600.0
        assert providers["artwork"] == [(os.path.dirname(path), movie["poster_path"])]
    finally:
        await pool.execute("DELETE FROM watch_progress WHERE media_type = 'movie' AND media_id = $1", movieId)
        if ownProfile:
            await pool.execute("DELETE FROM viewer_profiles WHERE id = $1", profileId)


async def test_a_show_lines_its_episodes_up_by_number(systemAdminClient, pool, providers, rows):
    showId = await rows("shows", title="Wrong Show", tmdb_id=WRONG_ID, tvdb_id=11)
    seasonId = await insertRow(pool, "seasons", show_id=showId, season_number=1, title="Old Season", monitored=True)
    episodes = {}
    for number, hasFile in ((1, True), (2, False), (3, True), (4, False)):
        episodes[number] = await insertRow(
            pool,
            "episodes",
            show_id=showId,
            season_id=seasonId,
            season_number=1,
            episode_number=number,
            title=f"Old {number}",
            still_path="/old.jpg",
            monitored=False,
            has_file=hasFile,
            file_path=f"/s/{number}.mkv" if hasFile else None,
        )
    response = await systemAdminClient.post(f"/library-match/show/{showId}", json={"externalId": RIGHT_ID})
    assert response.status_code == 200, response.text
    show = await pool.fetchrow("SELECT * FROM shows WHERE id = $1", showId)
    assert (show["title"], show["tmdb_id"], show["tvdb_id"]) == ("Breaking Bad", RIGHT_ID, None)
    stored = {
        row["episode_number"]: row for row in await pool.fetch("SELECT * FROM episodes WHERE show_id = $1", showId)
    }
    # The new title lists two episodes. Episode 3 stays because it has a file, without the old name.
    assert set(stored) == {1, 2, 3}
    assert [stored[number]["id"] for number in (1, 2, 3)] == [episodes[number] for number in (1, 2, 3)]
    assert [stored[number]["title"] for number in (1, 2, 3)] == ["Right 1x1", "Right 1x2", None]
    assert all(row["still_path"] is None and row["monitored"] is False for row in stored.values())
    assert stored[1]["file_path"] == "/s/1.mkv" and stored[3]["file_path"] == "/s/3.mkv"
    assert await pool.fetchval("SELECT title FROM seasons WHERE id = $1", seasonId) == "Right Season 1"


async def test_an_anime_takes_the_new_title_and_keeps_its_episode_files(systemAdminClient, pool, providers, rows):
    animeId = await rows("anime", title="Wrong Anime", anilist_id=WRONG_ID, mal_id=1, tmdb_id=2, has_file=True)
    first = await insertRow(
        pool,
        "anime_episodes",
        anime_id=animeId,
        episode_number=1,
        title="Old",
        monitored=True,
        has_file=True,
        file_path="/a/1.mkv",
    )
    response = await systemAdminClient.post(f"/library-match/anime/{animeId}", json={"externalId": RIGHT_ID})
    assert response.status_code == 200, response.text
    anime = await pool.fetchrow("SELECT * FROM anime WHERE id = $1", animeId)
    assert anime["title"] != "Wrong Anime" and anime["anilist_id"] == RIGHT_ID and anime["tmdb_id"] is None
    stored = await pool.fetch("SELECT * FROM anime_episodes WHERE anime_id = $1 ORDER BY episode_number", animeId)
    assert [(row["episode_number"], row["title"]) for row in stored] == [(1, None), (2, None)]
    assert (stored[0]["id"], stored[0]["file_path"]) == (first, "/a/1.mkv")


async def test_a_title_another_item_holds_is_refused(systemAdminClient, pool, providers, rows):
    movieId = await rows("movies", title="Wrong", tmdb_id=WRONG_ID, has_file=False)
    await rows("movies", title="Held", tmdb_id=HELD_ID, has_file=False)
    response = await systemAdminClient.post(f"/library-match/movie/{movieId}", json={"externalId": HELD_ID})
    assert response.status_code == 409
    assert "already in the library" in response.json()["detail"]
    assert await pool.fetchval("SELECT title FROM movies WHERE id = $1", movieId) == "Wrong"


async def test_a_failed_or_partial_answer_changes_nothing(systemAdminClient, pool, providers, rows):
    showId = await rows("shows", title="Wrong Show", tmdb_id=WRONG_ID)
    broken = await systemAdminClient.post(f"/library-match/show/{showId}", json={"externalId": BROKEN_ID})
    providers["listed"] = [1, 2]
    partial = await systemAdminClient.post(f"/library-match/show/{showId}", json={"externalId": RIGHT_ID})
    assert (broken.status_code, partial.status_code) == (400, 400)
    assert "Nothing was changed" in partial.json()["detail"]
    assert dict(await pool.fetchrow("SELECT title, tmdb_id FROM shows WHERE id = $1", showId)) == {
        "title": "Wrong Show",
        "tmdb_id": WRONG_ID,
    }


async def test_matching_needs_the_manage_permission_and_a_library_item(
    adminUser, viewerClient, providers, rows  # noqa: F811
):
    movieId = await rows("movies", title="Wrong", tmdb_id=WRONG_ID, has_file=False)
    assert (await viewerClient.get(f"/library-match/movie/{movieId}")).status_code == 403
    assert (
        await viewerClient.post(f"/library-match/movie/{movieId}", json={"externalId": RIGHT_ID})
    ).status_code == 403
    async with clientWith(adminUser, ["movies.manage"]) as client:
        assert (await client.get("/library-match/movie/0")).status_code == 404
        assert (await client.get(f"/library-match/show/{movieId}")).status_code == 403
        assert (await client.get(f"/library-match/album/{movieId}")).status_code in (403, 422)


def test_every_matchable_kind_names_its_provider():
    assert set(library_match.MATCHABLE) == {"movie", "show", "anime"}
    assert all(kind.externalIdColumn for kind in library_match.MATCHABLE.values())
    assert media_types.ALBUM.key not in library_match.MATCHABLE
