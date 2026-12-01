"""The root folder chosen when adding or requesting media is stored, and approval queues the requested search."""

import pytest

from tests.integration.api.librarySupport import adminInGroup, insertRow, rootFolders  # noqa: F401
from tests.integration.apiSupport import systemAdminClient  # noqa: F401

TMDB_ID = 9900001


@pytest.fixture
def fakeTmdb(monkeypatch):
    """TMDB answers for one movie and one show without reaching the network."""
    from app.services.metadata.tmdb import tmdb_service

    async def getMovie(tmdbId):
        return {"id": tmdbId}

    async def getTv(tmdbId):
        return {"id": tmdbId}

    monkeypatch.setattr(tmdb_service, "get_movie", getMovie)
    monkeypatch.setattr(tmdb_service, "get_tv", getTv)
    monkeypatch.setattr(tmdb_service, "parse_movie_data", lambda data: {"title": "Root Movie", "tmdb_id": data["id"]})
    monkeypatch.setattr(tmdb_service, "parse_tv_data", lambda data: {"title": "Root Show", "tmdb_id": data["id"]})


@pytest.fixture
def queuedSearches(monkeypatch):
    """Records the per-item searches queued instead of sending them to Celery."""
    from app.tasks.manual_search import search_media_item

    queued = []
    monkeypatch.setattr(search_media_item, "delay", lambda *args: queued.append(args))
    return queued


@pytest.fixture
async def cleanRows(pool):
    yield
    await pool.execute("DELETE FROM movies WHERE tmdb_id = $1", TMDB_ID)
    await pool.execute("DELETE FROM shows WHERE tmdb_id = $1", TMDB_ID)
    await pool.execute("DELETE FROM media_requests WHERE external_id = $1", TMDB_ID)


async def test_adding_a_movie_and_a_show_stores_the_chosen_root_folder(
    systemAdminClient, adminInGroup, pool, fakeTmdb, rootFolders, cleanRows
):
    movie = await systemAdminClient.post(
        "/movies/", json={"tmdb_id": TMDB_ID, "root_folder_id": rootFolders["movies"]["id"]}
    )
    assert movie.status_code == 201, movie.text
    assert await pool.fetchval("SELECT root_folder_id FROM movies WHERE tmdb_id = $1", TMDB_ID) == (
        rootFolders["movies"]["id"]
    )
    show = await systemAdminClient.post(
        "/shows/", json={"tmdb_id": TMDB_ID, "root_folder_id": rootFolders["shows"]["id"]}
    )
    assert show.status_code == 201, show.text
    assert await pool.fetchval("SELECT root_folder_id FROM shows WHERE tmdb_id = $1", TMDB_ID) == (
        rootFolders["shows"]["id"]
    )


@pytest.mark.parametrize(
    "path, body, wrongScope",
    [
        ("/movies/", {"tmdb_id": TMDB_ID}, "shows"),
        ("/shows/", {"tmdb_id": TMDB_ID}, "movies"),
        ("/anime/", {"anilist_id": TMDB_ID}, "music"),
    ],
)
async def test_a_root_folder_of_another_library_is_refused(
    systemAdminClient, pool, rootFolders, cleanRows, path, body, wrongScope
):
    response = await systemAdminClient.post(path, json={**body, "root_folder_id": rootFolders[wrongScope]["id"]})
    assert response.status_code == 400
    assert await pool.fetchval("SELECT count(*) FROM movies WHERE tmdb_id = $1", TMDB_ID) == 0


@pytest.mark.parametrize("autoSearch, expected", [(True, 1), (False, 0)])
async def test_approving_a_request_keeps_its_root_folder_and_queues_the_search(
    systemAdminClient, adminInGroup, pool, fakeTmdb, queuedSearches, rootFolders, cleanRows, autoSearch, expected
):
    requestId = await insertRow(
        pool,
        "media_requests",
        user_id=adminInGroup.id,
        media_type="movie",
        external_id=TMDB_ID,
        title="Root Movie",
        root_folder_id=rootFolders["movies"]["id"],
        auto_search=autoSearch,
    )
    response = await systemAdminClient.post(f"/requests/{requestId}/approve")
    assert response.status_code == 200, response.text
    movie = await pool.fetchrow("SELECT id, root_folder_id FROM movies WHERE tmdb_id = $1", TMDB_ID)
    assert movie["root_folder_id"] == rootFolders["movies"]["id"]
    assert queuedSearches == [("movie", movie["id"])] * expected
