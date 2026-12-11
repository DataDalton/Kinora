"""
Library lists filter by genre and return genres and keywords, detail pages return the stored
keywords, ratings, studios, people and trailer, and adding, refreshing and the backfill job
store them from recorded provider payloads. No test reaches TMDB or AniList.
"""

import json
from pathlib import Path

import pytest

from tests.integration.apiSupport import runTask, systemAdminClient  # noqa: F401

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "metadata"
# Genre names no other test uses, so list counts are exact.
NOIR = "Kinora Test Noir"
HEIST = "Kinora Test Heist"
SYNTH = "Kinora Test Synthwave"


def loadFixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


async def insertRow(pool, table: str, **values) -> int:
    columns = list(values)
    placeholders = ", ".join(f"${index + 1}" for index in range(len(columns)))
    return await pool.fetchval(
        f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders}) RETURNING id", *values.values()
    )


@pytest.fixture
async def library(pool):
    """Movies, shows, anime, artists and albums with known genres and keywords, deleted afterwards."""
    ids = {"movies": [], "shows": [], "anime": [], "artists": [], "albums": []}
    common = {"status": "wanted", "monitored": True}
    ids["movies"].append(
        await insertRow(
            pool,
            "movies",
            title="Genre Movie Both",
            genres=[NOIR, HEIST],
            keywords=["vault", "double cross"],
            has_file=False,
            **common,
        )
    )
    ids["movies"].append(
        await insertRow(pool, "movies", title="Genre Movie Noir", genres=[NOIR], has_file=False, **common)
    )
    ids["movies"].append(
        await insertRow(pool, "movies", title="Genre Movie Without", genres=None, has_file=False, **common)
    )
    ids["shows"].append(
        await insertRow(pool, "shows", title="Genre Show Both", genres=[NOIR, HEIST], keywords=["crew"], **common)
    )
    ids["shows"].append(await insertRow(pool, "shows", title="Genre Show Heist", genres=[HEIST], **common))
    ids["anime"].append(
        await insertRow(
            pool,
            "anime",
            title="Genre Anime Both",
            genres=[{"name": NOIR}, {"name": HEIST}],
            keywords=["Detective"],
            has_file=False,
            **common,
        )
    )
    ids["anime"].append(
        await insertRow(pool, "anime", title="Genre Anime Noir", genres=[{"name": NOIR}], has_file=False, **common)
    )
    artistWithGenre = await insertRow(
        pool, "artists", name="Genre Artist Own", genres=[{"name": SYNTH}], monitored=True, has_files=False
    )
    artistFromAlbum = await insertRow(pool, "artists", name="Genre Artist Albums", monitored=True, has_files=False)
    artistWithout = await insertRow(pool, "artists", name="Genre Artist None", monitored=True, has_files=False)
    ids["artists"] += [artistWithGenre, artistFromAlbum, artistWithout]
    ids["albums"].append(
        await insertRow(
            pool,
            "albums",
            title="Genre Album Synth",
            artist_id=artistFromAlbum,
            genres=[{"id": 1, "name": SYNTH}, {"id": 2, "name": NOIR}],
            has_file=False,
            **common,
        )
    )
    ids["albums"].append(
        await insertRow(
            pool, "albums", title="Genre Album Other", artist_id=artistWithout, genres=None, has_file=False, **common
        )
    )
    yield ids
    for table in ("albums", "artists", "anime", "shows", "movies"):
        await pool.execute(f"DELETE FROM {table} WHERE id = ANY($1)", ids[table])


def titlesOf(rows, key="title"):
    return {row[key] for row in rows if row[key].startswith("Genre ")}


async def test_movie_list_filters_by_every_requested_genre(systemAdminClient, library):
    noir = (await systemAdminClient.get("/movies/", params={"genre": NOIR, "limit": 500})).json()
    assert titlesOf(noir["movies"]) == {"Genre Movie Both", "Genre Movie Noir"}
    assert noir["total"] == 2
    both = (await systemAdminClient.get("/movies/", params=[("genre", NOIR), ("genre", HEIST)])).json()
    assert titlesOf(both["movies"]) == {"Genre Movie Both"}
    assert both["total"] == 1
    row = both["movies"][0]
    assert row["genres"] == [NOIR, HEIST]
    assert row["keywords"] == ["vault", "double cross"]
    assert "tags" in row
    folded = (await systemAdminClient.get("/movies/", params={"genre": NOIR.upper(), "search": "Noir"})).json()
    assert titlesOf(folded["movies"]) == {"Genre Movie Noir"}


async def test_movie_list_without_a_genre_lists_everything_as_before(systemAdminClient, library):
    everything = (await systemAdminClient.get("/movies/", params={"limit": 500, "search": "Genre Movie"})).json()
    assert titlesOf(everything["movies"]) == {"Genre Movie Both", "Genre Movie Noir", "Genre Movie Without"}
    blank = (await systemAdminClient.get("/movies/", params={"genre": " ", "search": "Genre Movie"})).json()
    assert blank["total"] == 3


async def test_show_and_anime_lists_filter_by_genre(systemAdminClient, library):
    shows = (await systemAdminClient.get("/shows/", params=[("genre", HEIST), ("limit", 200)])).json()
    assert titlesOf(shows["shows"]) == {"Genre Show Both", "Genre Show Heist"}
    shows = (await systemAdminClient.get("/shows/", params=[("genre", HEIST), ("genre", NOIR)])).json()
    assert titlesOf(shows["shows"]) == {"Genre Show Both"}
    assert shows["total"] == 1
    assert shows["shows"][0]["keywords"] == ["crew"]
    anime = (await systemAdminClient.get("/anime/", params=[("genre", NOIR), ("limit", 200)])).json()
    assert titlesOf(anime["anime"]) == {"Genre Anime Both", "Genre Anime Noir"}
    anime = (
        await systemAdminClient.get("/anime/", params=[("genre", NOIR), ("genre", HEIST), ("status", "wanted")])
    ).json()
    assert titlesOf(anime["anime"]) == {"Genre Anime Both"}
    assert anime["total"] == 1
    assert anime["anime"][0]["genres"] == [{"name": NOIR}, {"name": HEIST}]


async def test_music_lists_filter_by_genre(systemAdminClient, library):
    artists = (await systemAdminClient.get("/music/artists", params={"genre": SYNTH, "limit": 200})).json()
    assert titlesOf(artists["artists"], "name") == {"Genre Artist Own", "Genre Artist Albums"}
    assert artists["total"] == 2
    byName = {artist["name"]: artist for artist in artists["artists"]}
    assert byName["Genre Artist Albums"]["genres"] == [{"name": NOIR}, {"name": SYNTH}] or byName[
        "Genre Artist Albums"
    ]["genres"] == [{"name": SYNTH}, {"name": NOIR}]
    assert byName["Genre Artist Own"]["genres"] == [{"name": SYNTH}]
    assert "album_genres" not in byName["Genre Artist Own"]
    both = (await systemAdminClient.get("/music/artists", params=[("genre", SYNTH), ("genre", NOIR)])).json()
    assert titlesOf(both["artists"], "name") == {"Genre Artist Albums"}
    albums = (await systemAdminClient.get("/music/albums", params={"genre": SYNTH.lower(), "limit": 200})).json()
    assert titlesOf(albums["albums"]) == {"Genre Album Synth"}
    assert albums["total"] == 1
    everything = (await systemAdminClient.get("/music/albums", params={"search": "Genre Album"})).json()
    assert titlesOf(everything["albums"]) == {"Genre Album Synth", "Genre Album Other"}


async def test_artist_detail_lists_its_albums_genres(systemAdminClient, library):
    artistId = library["artists"][1]
    detail = (await systemAdminClient.get(f"/music/artists/{artistId}")).json()
    assert {genre["name"] for genre in detail["genres"]} == {SYNTH, NOIR}
    empty = (await systemAdminClient.get(f"/music/artists/{library['artists'][2]}")).json()
    assert not empty["genres"]


async def test_genre_lists_count_each_library(systemAdminClient, library):
    def counts(payload):
        return {genre["name"]: genre["count"] for genre in payload["genres"] if genre["name"].startswith("Kinora")}

    assert counts((await systemAdminClient.get("/movies/genres")).json()) == {NOIR: 2, HEIST: 1}
    assert counts((await systemAdminClient.get("/shows/genres")).json()) == {NOIR: 1, HEIST: 2}
    assert counts((await systemAdminClient.get("/anime/genres")).json()) == {NOIR: 2, HEIST: 1}
    assert counts((await systemAdminClient.get("/music/genres")).json()) == {SYNTH: 2, NOIR: 1}


async def test_genre_filters_are_bounded(systemAdminClient, library):
    many = [("genre", f"Genre {index}") for index in range(40)] + [("search", "Genre Movie")]
    response = await systemAdminClient.get("/movies/", params=many)
    assert response.status_code == 200
    assert response.json()["total"] == 0


async def test_detail_pages_return_the_stored_extras(systemAdminClient, pool, library):
    movieId = library["movies"][0]
    await pool.execute(
        "UPDATE movies SET certifications = $2, studios = $3, directors = $4, top_cast = $5, trailer_key = $6 "
        "WHERE id = $1",
        movieId,
        {"US": "PG-13"},
        ["Studio One"],
        [{"id": 7, "name": "A Director"}],
        [{"id": 8, "name": "An Actor", "character": "Lead", "profilePath": "/a.jpg"}],
        "trailerKey1",
    )
    movie = (await systemAdminClient.get(f"/movies/{movieId}")).json()
    assert movie["keywords"] == ["vault", "double cross"]
    assert movie["certifications"] == {"US": "PG-13"}
    assert movie["studios"] == ["Studio One"]
    assert movie["directors"] == [{"id": 7, "name": "A Director"}]
    assert movie["topCast"][0]["character"] == "Lead"
    assert movie["trailerKey"] == "trailerKey1"
    assert movie["title"] == "Genre Movie Both"
    assert "tags" in movie

    show = (await systemAdminClient.get(f"/shows/{library['shows'][1]}")).json()
    assert show["keywords"] == [] and show["certifications"] == {} and show["topCast"] == []
    assert show["trailerKey"] is None and show["title"] == "Genre Show Heist"
    anime = (await systemAdminClient.get(f"/anime/{library['anime'][0]}")).json()
    assert anime["keywords"] == ["Detective"]
    assert anime["directors"] == [] and anime["studios"] == []


@pytest.fixture
def recordedProviders(monkeypatch):
    """TMDB and AniList answer from the recorded fixtures. Any other id fails like an unreachable provider."""
    from app.services.metadata.anilist import anilist_service
    from app.services.metadata.tmdb import tmdb_service

    movie, show, anime = loadFixture("tmdb_movie.json"), loadFixture("tmdb_tv.json"), loadFixture("anilist_anime.json")
    calls = []

    async def getMovie(tmdbId):
        calls.append(("movie", tmdbId))
        if tmdbId == 99603:
            raise ConnectionError("TMDB unreachable")
        return {**movie, "id": tmdbId}

    async def getTv(tmdbId):
        calls.append(("tv", tmdbId))
        return {**show, "id": tmdbId}

    async def getAnime(anilistId):
        calls.append(("anime", anilistId))
        return {**anime, "id": anilistId}

    async def getEpisodeSchedule(anilistId):
        # A refresh also syncs the episode list, built here from the recorded episode count and status.
        return {"episodes": anime.get("episodes"), "status": anime.get("status"), "nextEpisode": None, "airDates": {}}

    monkeypatch.setattr(tmdb_service, "get_movie", getMovie)
    monkeypatch.setattr(tmdb_service, "get_tv", getTv)
    monkeypatch.setattr(anilist_service, "get_anime", getAnime)
    monkeypatch.setattr(anilist_service, "getEpisodeSchedule", getEpisodeSchedule)
    return calls


async def test_refreshing_stores_the_extras(systemAdminClient, pool, recordedProviders):
    movieId = await insertRow(
        pool, "movies", title="Refresh Movie", tmdb_id=98603, status="wanted", monitored=True, has_file=False
    )
    showId = await insertRow(pool, "shows", title="Refresh Show", tmdb_id=98396, status="wanted", monitored=True)
    animeId = await insertRow(
        pool, "anime", title="Refresh Anime", anilist_id=98498, status="wanted", monitored=True, has_file=False
    )
    try:
        assert (await systemAdminClient.post(f"/movies/{movieId}/refresh-metadata")).status_code == 200
        assert (await systemAdminClient.post(f"/shows/{showId}/refresh-metadata")).status_code == 200
        assert (await systemAdminClient.post(f"/anime/{animeId}/refresh-metadata")).status_code == 200
        movie = await pool.fetchrow("SELECT * FROM movies WHERE id = $1", movieId)
        assert movie["certifications"] == {"US": "R", "GB": "15", "DE": "FSK 16"}
        assert movie["trailer_key"] == "officialHD0"
        assert movie["metadata_extras_at"] is not None
        assert movie["studios"][0] == "Village Roadshow Pictures"
        show = await pool.fetchrow("SELECT * FROM shows WHERE id = $1", showId)
        assert show["directors"] == [{"id": 66633, "name": "Vince Gilligan"}]
        assert show["keywords"] == ["drug dealer", "cancer", "new mexico"]
        anime = await pool.fetchrow("SELECT * FROM anime WHERE id = $1", animeId)
        assert anime["keywords"][:2] == ["Gore", "Military"]
        assert anime["top_cast"][0]["name"] == "Yuki Kaji"
        detail = (await systemAdminClient.get(f"/movies/{movieId}")).json()
        assert detail["topCast"][0]["name"] == "Keanu Reeves"
    finally:
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)
        await pool.execute("DELETE FROM shows WHERE id = $1", showId)
        await pool.execute("DELETE FROM anime WHERE id = $1", animeId)


async def test_creating_a_movie_from_a_request_stores_the_extras(pool, recordedProviders):
    from app.api.v1.endpoints.requests import createMovie, createShow

    async with pool.acquire() as conn:
        movieId = await createMovie(conn, 97603)
        showId = await createShow(conn, 97396)
    try:
        assert await pool.fetchval("SELECT certifications->>'US' FROM movies WHERE id = $1", movieId) == "R"
        assert await pool.fetchval("SELECT certifications->>'US' FROM shows WHERE id = $1", showId) == "TV-MA"
    finally:
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)
        await pool.execute("DELETE FROM shows WHERE id = $1", showId)


async def test_backfill_fills_items_without_extras_and_sets_failures_aside(pool, recordedProviders):
    from app.core.cache import cacheSet
    from app.tasks import metadata_extras

    await pool.execute("UPDATE movies SET metadata_extras_at = NOW() WHERE metadata_extras_at IS NULL")
    await pool.execute("UPDATE shows SET metadata_extras_at = NOW() WHERE metadata_extras_at IS NULL")
    await pool.execute("UPDATE anime SET metadata_extras_at = NOW() WHERE metadata_extras_at IS NULL")
    for table in metadata_extras.CANDIDATE_QUERIES:
        await cacheSet(metadata_extras.failedKey(table), [], expire=60)
    movieId = await insertRow(
        pool, "movies", title="Backfill Movie", tmdb_id=96603, status="wanted", monitored=True, has_file=False
    )
    failingId = await insertRow(
        pool, "movies", title="Backfill Failing", tmdb_id=99603, status="wanted", monitored=True, has_file=False
    )
    noIdMovie = await insertRow(
        pool, "movies", title="Backfill No Id", status="wanted", monitored=True, has_file=False
    )
    showId = await insertRow(pool, "shows", title="Backfill Show", tmdb_id=96396, status="wanted", monitored=True)
    animeId = await insertRow(
        pool, "anime", title="Backfill Anime", anilist_id=96498, status="wanted", monitored=True, has_file=False
    )
    try:
        result = await metadata_extras.backfillMetadataExtras(batchSize=10, pauseSeconds=0)
        assert result == {"status": "ok", "visited": 5, "stored": 3, "failed": 1}
        assert await pool.fetchval("SELECT trailer_key FROM movies WHERE id = $1", movieId) == "officialHD0"
        assert await pool.fetchval("SELECT metadata_extras_at FROM movies WHERE id = $1", noIdMovie) is not None
        assert await pool.fetchval("SELECT metadata_extras_at FROM movies WHERE id = $1", failingId) is None
        assert await pool.fetchval("SELECT certifications->>'US' FROM shows WHERE id = $1", showId) == "TV-MA"
        assert await pool.fetchval("SELECT trailer_key FROM anime WHERE id = $1", animeId) == "LHtdKWJdif4"
        assert failingId in await metadata_extras.failedIds("movies")

        recordedProviders.clear()
        again = await metadata_extras.backfillMetadataExtras(batchSize=10, pauseSeconds=0)
        assert again == {"status": "ok", "visited": 0, "stored": 0, "failed": 0}
        assert recordedProviders == []
    finally:
        await pool.execute("DELETE FROM movies WHERE id = ANY($1)", [movieId, failingId, noIdMovie])
        await pool.execute("DELETE FROM shows WHERE id = $1", showId)
        await pool.execute("DELETE FROM anime WHERE id = $1", animeId)


async def test_backfill_batches_are_small(pool, recordedProviders):
    from app.tasks import metadata_extras

    await pool.execute("UPDATE movies SET metadata_extras_at = NOW() WHERE metadata_extras_at IS NULL")
    ids = [
        await insertRow(
            pool,
            "movies",
            title=f"Batch {index}",
            tmdb_id=95000 + index,
            status="wanted",
            monitored=True,
            has_file=False,
        )
        for index in range(4)
    ]
    try:
        result = await metadata_extras.backfillMetadataExtras(batchSize=3, pauseSeconds=0)
        assert result["visited"] == 3
        assert (
            await pool.fetchval("SELECT count(*) FROM movies WHERE id = ANY($1) AND metadata_extras_at IS NULL", ids)
            == 1
        )
    finally:
        await pool.execute("DELETE FROM movies WHERE id = ANY($1)", ids)


def test_the_backfill_is_a_registered_dispatched_job():
    from app.tasks import jobs, metadata_extras
    from app.tasks.celery_app import celery_app

    job = jobs.JOBS_BY_KEY[metadata_extras.BACKFILL_JOB_KEY]
    assert job.task == metadata_extras.BACKFILL_TASK
    assert job.dispatched and job.interval
    assert metadata_extras.BACKFILL_TASK in celery_app.tasks
