"""Movie series against the session database, with TMDB replaced by in-memory answers.

Owning one movie of a collection tracks the collection, the sync adds the movies it lacks, the
series' monitoring choice decides whether they start monitored, and a movie deleted from the
library stays out.
"""

from datetime import date, datetime

import pytest

from app.services import movie_series
from app.services.metadata.tmdb import tmdb_service
from app.tasks import movie_series as movie_series_task
from tests.integration.apiSupport import systemAdminClient  # noqa: F401

COLLECTION = 9930001
OWNED = 9930011
RELEASED = 9930012
UPCOMING = 9930013
UNDATED = 9930014
TODAY = date(2024, 6, 1)
RELEASE_DATES = {OWNED: "2020-05-01", RELEASED: "2022-05-01", UPCOMING: "2030-05-01", UNDATED: ""}


class FakeTmdb:
    """A TMDB collection whose parts a test edits between syncs."""

    def __init__(self):
        self.parts = [OWNED, RELEASED, UPCOMING, UNDATED]
        self.down = False

    async def collection(self, collectionId):
        if self.down:
            raise RuntimeError("TMDB is unreachable")
        return {
            "id": collectionId,
            "name": "Series Test Collection",
            "poster_path": "/series.jpg",
            "backdrop_path": "/seriesBackdrop.jpg",
            "parts": [{"id": tmdbId, "title": f"Part {tmdbId}"} for tmdbId in self.parts],
        }

    async def movie(self, tmdbId):
        return {
            "id": tmdbId,
            "title": f"Part {tmdbId}",
            "release_date": RELEASE_DATES[tmdbId],
            "belongs_to_collection": {"id": COLLECTION, "name": "Series Test Collection"},
        }


@pytest.fixture
def fakeTmdb(monkeypatch):
    fake = FakeTmdb()
    monkeypatch.setattr(tmdb_service, "get_movie_collection", fake.collection)
    monkeypatch.setattr(tmdb_service, "get_movie", fake.movie)
    return fake


@pytest.fixture
async def ownedMovie(pool):
    async def make(monitored=False, seriesMonitoring=None, seriesAddedOn=None):
        await pool.execute(
            "INSERT INTO movies (title, tmdb_id, status, monitored, has_file, collection_id, collection_name, release_date) "
            "VALUES ('Part Owned', $1, 'downloaded', $2, TRUE, $3, 'Series Test Collection', '2020-05-01')",
            OWNED,
            monitored,
            COLLECTION,
        )
        async with pool.acquire() as conn:
            await movie_series.trackSeries(conn)
        if seriesMonitoring is not None:
            await pool.execute(
                "UPDATE movie_series SET monitoring = $2, created_at = COALESCE($3, created_at) WHERE tmdb_collection_id = $1",
                COLLECTION,
                seriesMonitoring,
                seriesAddedOn,
            )

    yield make
    await pool.execute("DELETE FROM movies WHERE collection_id = $1", COLLECTION)
    await pool.execute("DELETE FROM movie_series WHERE tmdb_collection_id = $1", COLLECTION)
    await pool.execute("DELETE FROM movie_series_removed WHERE tmdb_collection_id = $1", COLLECTION)


async def monitoredByTmdbId(pool):
    rows = await pool.fetch("SELECT tmdb_id, monitored FROM movies WHERE collection_id = $1", COLLECTION)
    return dict(rows)


async def test_owning_a_movie_tracks_its_series_and_the_sync_adds_the_rest_without_files(
    pool, conn, fakeTmdb, ownedMovie
):
    await ownedMovie()
    series = await movie_series.getSeries(conn, COLLECTION)
    assert (series["monitored"], series["monitoring"], series["synced_at"]) == (False, "future", None)

    assert await movie_series.syncSeries(conn, COLLECTION) == 3
    rows = await pool.fetch(
        "SELECT tmdb_id, has_file, status, monitored FROM movies WHERE collection_id = $1 AND tmdb_id <> $2",
        COLLECTION,
        OWNED,
    )
    assert {row["tmdb_id"] for row in rows} == {RELEASED, UPCOMING, UNDATED}
    assert all((row["has_file"], row["status"], row["monitored"]) == (False, "wanted", False) for row in rows)
    series = await movie_series.getSeries(conn, COLLECTION)
    assert series["poster_path"] == "/series.jpg" and series["synced_at"] is not None

    # A second pass finds nothing to add.
    assert await movie_series.syncSeries(conn, COLLECTION) == 0


@pytest.mark.parametrize(
    "monitoring, expected",
    [
        ("all", {RELEASED: True, UPCOMING: True, UNDATED: True}),
        ("future", {RELEASED: False, UPCOMING: True, UNDATED: True}),
        ("existing", {RELEASED: True, UPCOMING: False, UNDATED: False}),
        ("none", {RELEASED: False, UPCOMING: False, UNDATED: False}),
    ],
)
async def test_added_movies_start_monitored_by_the_series_choice(
    pool, conn, fakeTmdb, ownedMovie, monitoring, expected
):
    await ownedMovie(monitored=True, seriesMonitoring=monitoring, seriesAddedOn=datetime(2024, 6, 1))
    assert (await movie_series.getSeries(conn, COLLECTION))["monitored"] is True
    await movie_series.syncSeries(conn, COLLECTION)
    monitored = await monitoredByTmdbId(pool)
    assert {tmdbId: monitored[tmdbId] for tmdbId in expected} == expected


async def test_a_movie_deleted_from_the_library_is_not_added_again_until_it_is_added_back(
    pool, conn, fakeTmdb, ownedMovie
):
    await ownedMovie()
    await movie_series.syncSeries(conn, COLLECTION)
    await pool.execute("DELETE FROM movies WHERE tmdb_id = $1", RELEASED)

    assert await movie_series.syncSeries(conn, COLLECTION) == 0
    assert RELEASED not in await monitoredByTmdbId(pool)

    await pool.execute(
        "INSERT INTO movies (title, tmdb_id, status, monitored, has_file, collection_id) "
        "VALUES ('Back', $1, 'wanted', FALSE, FALSE, $2)",
        RELEASED,
        COLLECTION,
    )
    removed = await pool.fetchval("SELECT count(*) FROM movie_series_removed WHERE tmdb_id = $1", RELEASED)
    assert removed == 0


@pytest.mark.parametrize(
    "monitored, monitoring, expected",
    [
        (True, "all", {OWNED: True, RELEASED: True, UPCOMING: True, UNDATED: True}),
        (True, "future", {OWNED: False, RELEASED: False, UPCOMING: True, UNDATED: True}),
        (True, "existing", {OWNED: True, RELEASED: True, UPCOMING: False, UNDATED: False}),
        (True, "none", {OWNED: False, RELEASED: False, UPCOMING: False, UNDATED: False}),
        (False, "all", {OWNED: False, RELEASED: False, UPCOMING: False, UNDATED: False}),
    ],
)
async def test_a_monitoring_choice_applies_to_the_movies_a_series_already_has(
    pool, conn, fakeTmdb, ownedMovie, monitored, monitoring, expected
):
    await ownedMovie()
    await movie_series.syncSeries(conn, COLLECTION)
    # Every movie starts the opposite of what the choice gives it, so each one has to be written.
    for tmdbId, value in expected.items():
        await pool.execute("UPDATE movies SET monitored = $2 WHERE tmdb_id = $1", tmdbId, not value)

    series = await movie_series.setMonitoring(conn, COLLECTION, monitored, monitoring, TODAY)

    assert (series["monitored"], series["monitoring"]) == (monitored, monitoring)
    assert await monitoredByTmdbId(pool) == expected


async def test_the_job_tracks_and_syncs_due_series_and_moves_past_one_tmdb_cannot_answer_for(
    pool, fakeTmdb, ownedMovie
):
    await ownedMovie()
    fakeTmdb.down = True
    result = await movie_series_task.syncMovieSeries(pauseSeconds=0)
    assert result["series_failed"] >= 1 and result["movies_added"] == 0
    assert await pool.fetchval("SELECT synced_at FROM movie_series WHERE tmdb_collection_id = $1", COLLECTION)

    fakeTmdb.down = False
    await pool.execute("UPDATE movie_series SET synced_at = NULL WHERE tmdb_collection_id = $1", COLLECTION)
    result = await movie_series_task.syncMovieSeries(pauseSeconds=0)
    assert result["movies_added"] == 3
    # A series read within the last day is not due again.
    async with pool.acquire() as conn:
        assert COLLECTION not in await movie_series.dueSeries(conn, 500, movie_series_task.RESYNC_SECONDS)


async def test_a_series_is_dropped_when_its_last_movie_leaves_the_library(pool, conn, ownedMovie):
    await ownedMovie()
    await pool.execute("DELETE FROM movies WHERE collection_id = $1", COLLECTION)
    await movie_series.trackSeries(conn)
    assert await movie_series.getSeries(conn, COLLECTION) is None
    assert (
        await pool.fetchval("SELECT count(*) FROM movie_series_removed WHERE tmdb_collection_id = $1", COLLECTION) == 0
    )


async def test_the_series_endpoints_list_a_series_and_store_its_choice(systemAdminClient, pool, fakeTmdb, ownedMovie):
    await ownedMovie()
    listed = await systemAdminClient.get("/movies/series")
    assert listed.status_code == 200, listed.text
    (series,) = [entry for entry in listed.json()["series"] if entry["tmdb_collection_id"] == COLLECTION]
    assert (series["movie_count"], series["movies_with_file"], series["monitoring"]) == (1, 1, "future")

    updated = await systemAdminClient.put(
        f"/movies/series/{COLLECTION}/monitoring", json={"monitored": True, "seasonMonitoring": "all"}
    )
    assert updated.status_code == 200, updated.text
    assert (updated.json()["monitored"], updated.json()["monitoring"]) == (True, "all")
    assert await monitoredByTmdbId(pool) == {OWNED: True}

    unknown = await systemAdminClient.put(f"/movies/series/{COLLECTION}/monitoring", json={"seasonMonitoring": "some"})
    assert unknown.status_code == 422
    missing = await systemAdminClient.put("/movies/series/1/monitoring", json={"monitored": True})
    assert missing.status_code == 404
