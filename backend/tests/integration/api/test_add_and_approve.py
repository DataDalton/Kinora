"""The root folder chosen when adding or requesting media is stored, and approval queues the requested search."""

from datetime import date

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


async def requestFor(pool, user, mediaType, **fields):
    return await insertRow(
        pool,
        "media_requests",
        user_id=user.id,
        media_type=mediaType,
        external_id=TMDB_ID,
        title="Root title",
        auto_search=True,
        **fields,
    )


async def test_approving_a_movie_already_in_the_library_makes_it_wanted(
    systemAdminClient, adminInGroup, pool, fakeTmdb, queuedSearches, rootFolders, cleanRows
):
    """An unmonitored title would otherwise stay unmonitored, and the request would change nothing."""
    movieId = await insertRow(
        pool, "movies", title="Root Movie", tmdb_id=TMDB_ID, monitored=False, status="wanted", has_file=False
    )
    profileId = await pool.fetchval("SELECT id FROM media_profiles ORDER BY id LIMIT 1")
    requestId = await requestFor(
        pool, adminInGroup, "movie", root_folder_id=rootFolders["movies"]["id"], media_profile_id=profileId
    )
    response = await systemAdminClient.post(f"/requests/{requestId}/approve")
    assert response.status_code == 200, response.text
    assert response.json()["createdMediaId"] == movieId
    movie = await pool.fetchrow("SELECT * FROM movies WHERE id = $1", movieId)
    assert (movie["monitored"], movie["root_folder_id"], movie["media_profile_id"]) == (
        True,
        rootFolders["movies"]["id"],
        profileId,
    )
    assert queuedSearches == [("movie", movieId)]


async def test_a_title_with_files_keeps_their_folder_when_approved(
    systemAdminClient, adminInGroup, pool, fakeTmdb, queuedSearches, rootFolders, cleanRows
):
    otherFolder = await insertRow(
        pool, "root_folders", media_type="movies", name="Other", root_path="/tmp/o", download_path="/tmp/od"
    )
    movieId = await insertRow(
        pool,
        "movies",
        title="Root Movie",
        tmdb_id=TMDB_ID,
        monitored=False,
        status="completed",
        has_file=True,
        root_folder_id=otherFolder,
    )
    try:
        requestId = await requestFor(pool, adminInGroup, "movie", root_folder_id=rootFolders["movies"]["id"])
        assert (await systemAdminClient.post(f"/requests/{requestId}/approve")).status_code == 200
        movie = await pool.fetchrow("SELECT * FROM movies WHERE id = $1", movieId)
        assert (movie["monitored"], movie["status"], movie["root_folder_id"]) == (True, "completed", otherFolder)
    finally:
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)
        await pool.execute("DELETE FROM root_folders WHERE id = $1", otherFolder)


@pytest.mark.parametrize(
    "monitored, monitoring, expected",
    [(False, "none", ("all", True)), (False, "all", ("all", True)), (True, "future", ("future", False))],
)
async def test_an_approved_show_already_in_the_library_monitors_its_episodes(
    systemAdminClient, adminInGroup, pool, fakeTmdb, queuedSearches, cleanRows, monitored, monitoring, expected
):
    showId = await insertRow(
        pool,
        "shows",
        title="Root Show",
        tmdb_id=TMDB_ID,
        monitored=monitored,
        season_monitoring=monitoring,
        status="wanted",
    )
    seasonId = await insertRow(pool, "seasons", show_id=showId, season_number=1, monitored=False)
    episodeId = await insertRow(
        pool,
        "episodes",
        show_id=showId,
        season_id=seasonId,
        season_number=1,
        episode_number=1,
        monitored=False,
        has_file=False,
        air_date=date(2010, 1, 1),
    )
    requestId = await requestFor(pool, adminInGroup, "show")
    response = await systemAdminClient.post(f"/requests/{requestId}/approve")
    assert response.status_code == 200, response.text
    assert await pool.fetchval("SELECT monitored FROM shows WHERE id = $1", showId) is True
    assert await pool.fetchval("SELECT season_monitoring FROM shows WHERE id = $1", showId) == expected[0]
    assert await pool.fetchval("SELECT monitored FROM episodes WHERE id = $1", episodeId) is expected[1]


async def test_a_new_request_is_announced_to_its_approvers_and_nobody_else(
    systemAdminClient, adminInGroup, pool, monkeypatch, cleanRows
):
    from app.services import notifications

    sent = []

    async def record(userId, noticeId, type, title, **kwargs):
        sent.append((userId, type, title))

    monkeypatch.setattr(notifications, "notifyUser", record)
    adminGroup = await pool.fetchval("SELECT id FROM permission_groups WHERE name = 'administrator'")
    approver, viewer = [
        await insertRow(pool, "users", username=name, hashed_password="x", is_active=True)
        for name in ("approver", "onlooker")
    ]
    await insertRow(pool, "user_groups", user_id=approver, group_id=adminGroup)
    try:
        response = await systemAdminClient.post(
            "/requests/", json={"mediaType": "movie", "externalId": TMDB_ID, "title": "Root Movie"}
        )
        assert response.status_code == 201, response.text
        mine = [entry for entry in sent if entry[0] in (approver, viewer, adminInGroup.id)]
        assert mine == [(approver, notifications.REQUEST_NEW, "New request, Root Movie")]
    finally:
        await pool.execute("DELETE FROM media_requests WHERE external_id = $1", TMDB_ID)
        await pool.execute("DELETE FROM users WHERE id = ANY($1)", [approver, viewer])
