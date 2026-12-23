"""
The missing episode search of shows and anime, the route behind the search button of a
detail page, the search an add queues, and the notice a requester gets on a decision.
"""

from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app.services import release_matching, series_search
from app.services.automation import search_engine as engineModule
from tests.integration.api.librarySupport import adminInGroup, insertRow, rootFolders  # noqa: F401
from tests.integration.apiSupport import systemAdminClient  # noqa: F401

TMDB_ID = 9900411
AIRED = date.today() - timedelta(days=400)
UPCOMING = date.today() + timedelta(days=30)


@pytest.fixture
async def show(pool):
    """
    A monitored show with a profile. Season 1 has three aired episodes and one that has
    not aired, and season 2 has one aired episode. No episode has a file.
    """
    profileId = await pool.fetchval("INSERT INTO media_profiles (name) VALUES ('Series search profile') RETURNING id")
    showId = await insertRow(
        pool, "shows", title="Wanted Show", monitored=True, media_profile_id=profileId, status="continuing"
    )
    episodes = {}
    for season, number, airDate in ((1, 1, AIRED), (1, 2, AIRED), (1, 3, AIRED), (1, 4, UPCOMING), (2, 1, AIRED)):
        episodes[(season, number)] = await insertRow(
            pool, "episodes", show_id=showId, season_number=season, episode_number=number, air_date=airDate,
            has_file=False, monitored=True,
        )  # fmt: skip
    yield SimpleNamespace(id=showId, profileId=profileId, episodes=episodes)
    await pool.execute("DELETE FROM download_history WHERE media_type = 'show' AND media_id = $1", showId)
    await pool.execute("DELETE FROM episodes WHERE show_id = $1", showId)
    await pool.execute("DELETE FROM shows WHERE id = $1", showId)
    await pool.execute("DELETE FROM media_profiles WHERE id = $1", profileId)


@pytest.fixture
def searches(monkeypatch):
    """Records each engine search. A query listed in found starts a download holding the given episodes."""
    record = SimpleNamespace(queries=[], targets=[], calls=[], found={})

    async def fakeSearch(self, query, profile, **kwargs):
        record.queries.append(query)
        record.targets.append(kwargs.get("episode_target"))
        record.calls.append(kwargs)
        episodeIds = record.found.get(query)
        if episodeIds is None:
            return None
        infoHash = f"{len(record.queries):040x}"
        await kwargs["history_conn"].execute(
            "INSERT INTO download_history (torrent_hash, torrent_title, indexer, media_type, media_id, status, episode_ids) "
            "VALUES ($1, $2, 'test', $3, $4, 'downloading', $5)",
            infoHash, query, kwargs["media_type"], kwargs["history_media_id"], episodeIds,
        )  # fmt: skip
        return infoHash

    monkeypatch.setattr(engineModule.SearchEngine, "search_and_download", fakeSearch)
    return record


async def test_a_season_is_searched_once_before_its_episodes(pool, show, searches):
    async with pool.acquire() as conn:
        result = await series_search.searchMissingEpisodes(conn, "show", show.id)
    assert searches.queries == [
        "Wanted Show S01",
        "Wanted Show S01E01",
        "Wanted Show S01E02",
        "Wanted Show S01E03",
        "Wanted Show S02E01",
    ], "the unaired episode is left out, and a season with one wanted episode gets no season search"
    assert result == {"searched": 5, "downloaded": 0}
    assert searches.targets[0]["episode"] is None and searches.targets[0]["wanted"] is True
    attempts = await pool.fetch(
        "SELECT search_attempts FROM episodes WHERE show_id = $1 AND air_date < NOW()", show.id
    )
    assert [row["search_attempts"] for row in attempts] == [1, 1, 1, 1]


async def test_a_season_pack_download_ends_the_search_of_its_episodes(pool, show, searches):
    seasonOne = [show.episodes[(1, number)] for number in (1, 2, 3)]
    searches.found["Wanted Show S01"] = seasonOne
    async with pool.acquire() as conn:
        result = await series_search.searchMissingEpisodes(conn, "show", show.id)
    assert searches.queries == ["Wanted Show S01", "Wanted Show S02E01"]
    assert result == {"searched": 2, "downloaded": 1}
    assert await pool.fetchval("SELECT status FROM shows WHERE id = $1", show.id) == "downloading"

    # The episodes of the running download are left alone by the next search.
    searches.queries.clear()
    async with pool.acquire() as conn:
        await series_search.searchMissingEpisodes(conn, "show", show.id)
    assert searches.queries == ["Wanted Show S02E01"]


async def test_unmonitored_and_recently_searched_episodes_wait(pool, show, searches):
    await pool.execute("UPDATE episodes SET monitored = FALSE WHERE id = $1", show.episodes[(1, 2)])
    await pool.execute(
        "UPDATE episodes SET last_search_at = NOW(), search_attempts = 3 WHERE id = $1", show.episodes[(2, 1)]
    )
    async with pool.acquire() as conn:
        await series_search.searchMissingEpisodes(conn, "show", show.id, monitoredOnly=True, dueOnly=True)
    assert searches.queries == ["Wanted Show S01", "Wanted Show S01E01", "Wanted Show S01E03"]
    assert searches.targets[0]["monitored_only"] is True

    # A search asked for by hand on an unmonitored show covers every aired missing episode.
    searches.queries.clear()
    async with pool.acquire() as conn:
        await series_search.searchMissingEpisodes(conn, "show", show.id, monitoredOnly=False)
    assert "Wanted Show S01E02" in searches.queries and "Wanted Show S02E01" in searches.queries


async def test_the_scheduled_search_covers_monitored_shows_only(pool, show, searches):
    from app.tasks.wanted_search import searchWantedEpisodes

    async with pool.acquire() as conn:
        searched, downloaded = await searchWantedEpisodes(conn, "show")
    assert searches.queries[0] == "Wanted Show S01" and downloaded == 0 and searched >= 1

    searches.queries.clear()
    await pool.execute("UPDATE episodes SET last_search_at = NULL, search_attempts = 0 WHERE show_id = $1", show.id)
    await pool.execute("UPDATE shows SET monitored = FALSE WHERE id = $1", show.id)
    async with pool.acquire() as conn:
        await searchWantedEpisodes(conn, "show")
    assert not [query for query in searches.queries if query.startswith("Wanted Show")]


def library(overrides=None):
    """Three season 1 episodes as the wanted check reads them. overrides maps an episode number to changed fields."""
    rows = []
    for number in (1, 2, 3):
        row = {"season": 1, "episode": number, "absolute": None, "has_file": False, "quality": None,
               "monitored": True, "aired": True}  # fmt: skip
        row.update((overrides or {}).get(number, {}))
        rows.append(row)
    return rows


@pytest.mark.parametrize(
    "title, rows, monitoredOnly, episode, expected",
    [
        ("Wanted Show S01 1080p", library(), True, None, True),
        # A pack may not replace an episode that already has a file of the same quality.
        ("Wanted Show S01 1080p", library({2: {"has_file": True, "quality": "1080p"}}), True, None, False),
        ("Wanted Show S01 2160p", library({2: {"has_file": True, "quality": "1080p"}}), True, None, True),
        # A pack holding an unmonitored missing episode is refused unless every episode is wanted.
        ("Wanted Show S01 1080p", library({3: {"monitored": False}}), True, None, False),
        ("Wanted Show S01 1080p", library({3: {"monitored": False}}), False, None, True),
        ("Wanted Show S01E02 1080p", library(), True, 2, True),
        ("Wanted Show S01E03 1080p", library(), True, 2, False),
        # A pack whose only episodes all have files gains nothing.
        ("Wanted Show S01 2160p", library({n: {"has_file": True, "quality": "1080p"} for n in (1, 2, 3)}), True, None, False),
    ],
)  # fmt: skip
def test_wanted_release_check(monkeypatch, title, rows, monitoredOnly, episode, expected):
    monkeypatch.setattr(
        engineModule.media_profile_service,
        "needs_upgrade",
        lambda current, new, profile, mediaType, upgrade_allowed=None: (current, new) == ("1080p", "2160p"),
    )
    target = release_matching.MatchTarget(kind="show", titles=["Wanted Show"], season=1, episode=episode)
    check = engineModule._episodeWantedCheck(target, rows, None, "show", True, monitoredOnly)
    quality = "2160p" if "2160p" in title else "1080p"
    assert check(SimpleNamespace(title=title, quality=quality)) is expected


@pytest.fixture
def queued(monkeypatch):
    """Records the per-item searches queued instead of sending them to Celery."""
    from app.tasks.manual_search import search_media_item

    calls = []
    monkeypatch.setattr(search_media_item, "delay", lambda *args: calls.append(args))
    return calls


async def test_the_search_button_queues_the_item_search(systemAdminClient, pool, show, queued):
    response = await systemAdminClient.post(
        "/search/search-download", json={"media_type": "show", "media_id": show.id}
    )
    assert response.status_code == 202, response.text
    assert queued == [("show", show.id)]

    missing = await systemAdminClient.post(
        "/search/search-download", json={"media_type": "show", "media_id": 999_999_999}
    )
    assert missing.status_code == 404
    album = await systemAdminClient.post("/search/search-download", json={"media_type": "album", "media_id": 1})
    assert album.status_code == 400

    await pool.execute("UPDATE shows SET media_profile_id = NULL WHERE id = $1", show.id)
    noProfile = await systemAdminClient.post(
        "/search/search-download", json={"media_type": "show", "media_id": show.id}
    )
    assert noProfile.status_code == 400 and queued == [("show", show.id)]
    await pool.execute("UPDATE shows SET media_profile_id = $2 WHERE id = $1", show.id, show.profileId)


@pytest.fixture
def fakeTmdb(monkeypatch):
    from app.services.metadata.tmdb import tmdb_service

    async def getMovie(tmdbId):
        return {"id": tmdbId}

    monkeypatch.setattr(tmdb_service, "get_movie", getMovie)
    monkeypatch.setattr(
        tmdb_service, "parse_movie_data", lambda data: {"title": "Queued Movie", "tmdb_id": data["id"]}
    )


@pytest.mark.parametrize("monitored, withProfile, expected", [(True, True, 1), (False, True, 0), (True, False, 0)])
async def test_adding_a_movie_with_its_search_on_queues_the_search(
    systemAdminClient, adminInGroup, pool, fakeTmdb, rootFolders, queued, show, monitored, withProfile, expected
):
    body = {"tmdb_id": TMDB_ID, "monitored": monitored, "root_folder_id": rootFolders["movies"]["id"]}
    if withProfile:
        body["media_profile_id"] = show.profileId
    try:
        response = await systemAdminClient.post("/movies/", json=body)
        assert response.status_code == 201, response.text
        movieId = await pool.fetchval("SELECT id FROM movies WHERE tmdb_id = $1", TMDB_ID)
        assert queued == [("movie", movieId)] * expected
    finally:
        await pool.execute("DELETE FROM movies WHERE tmdb_id = $1", TMDB_ID)


@pytest.mark.parametrize("action, severity", [("approve", "success"), ("deny", "warning")])
async def test_the_requester_is_told_of_the_decision(
    systemAdminClient, adminInGroup, pool, fakeTmdb, queued, monkeypatch, action, severity
):
    from app.services import notifications, web_push

    sent = []

    async def recordNotice(userId, noticeId, type, title, **fields):
        sent.append((userId, noticeId, type, title, fields))

    monkeypatch.setattr(notifications, "notifyUser", recordNotice)
    requesterId = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('series-search-requester', NULL, true) RETURNING id"
    )
    requestId = await insertRow(
        pool, "media_requests", user_id=requesterId, media_type="movie", external_id=TMDB_ID, title="Queued Movie",
        auto_search=False,
    )  # fmt: skip
    try:
        response = await systemAdminClient.post(f"/requests/{requestId}/{action}", json={"notes": "Seen"})
        assert response.status_code == 200, response.text
        ((userId, noticeId, noticeType, title, fields),) = sent
        assert (userId, noticeId, noticeType) == (requesterId, requestId, notifications.REQUEST_DECISION)
        assert title == f"Request {'approved' if action == 'approve' else 'denied'}, Queued Movie"
        assert fields["severity"] == severity and fields["message"] == "Seen"
        assert ("media_id" in fields["data"]) is (action == "approve")

        # The push for a personal notice goes to that user alone, never to administrators.
        category = web_push.categoryForType(notifications.REQUEST_DECISION)
        async with pool.acquire() as conn:
            recipients = await web_push.resolveRecipients(
                conn, {"type": noticeType, "data": {"recipient_user_id": requesterId}}, category
            )
        assert category.key == "requests" and recipients == [requesterId]
    finally:
        await pool.execute("DELETE FROM media_requests WHERE id = $1", requestId)
        await pool.execute("DELETE FROM movies WHERE tmdb_id = $1", TMDB_ID)
        await pool.execute("DELETE FROM users WHERE id = $1", requesterId)


async def test_a_reviewer_is_not_told_of_their_own_decision(systemAdminClient, adminInGroup, pool, monkeypatch):
    from app.services import notifications

    sent = []

    async def recordNotice(*args, **fields):
        sent.append(args)

    monkeypatch.setattr(notifications, "notifyUser", recordNotice)
    requestId = await insertRow(
        pool, "media_requests", user_id=adminInGroup.id, media_type="movie", external_id=TMDB_ID, title="Own Request"
    )
    try:
        response = await systemAdminClient.post(f"/requests/{requestId}/deny")
        assert response.status_code == 200, response.text
        assert sent == []
    finally:
        await pool.execute("DELETE FROM media_requests WHERE id = $1", requestId)


async def test_nothing_left_to_search_is_not_a_success(pool, show, searches):
    from app.tasks.manual_search import async_search_media_item

    await pool.execute("UPDATE episodes SET has_file = TRUE WHERE show_id = $1", show.id)
    result = await async_search_media_item("show", show.id)
    assert (result["status"], result["searched"]) == ("skipped", 0) and result["reason"]
    assert searches.queries == []


async def test_a_daily_show_is_searched_by_date_first(pool, show, searches):
    """An episode aired on most days of a run, so releases carry its date instead of its number."""
    await pool.execute("DELETE FROM episodes WHERE show_id = $1", show.id)
    days = [AIRED + timedelta(days=offset) for offset in range(30) if (AIRED + timedelta(days=offset)).weekday() < 5]
    for number, day in enumerate(days, start=1):
        await insertRow(
            pool, "episodes", show_id=show.id, season_number=1, episode_number=number, air_date=day,
            has_file=number != 1, monitored=True,
        )  # fmt: skip
    async with pool.acquire() as conn:
        await series_search.searchMissingEpisodes(conn, "show", show.id)
    assert searches.queries == [f"Wanted Show {days[0]:%Y %m %d}", "Wanted Show S01E01"]


@pytest.fixture
async def anime(pool):
    """Adds a finished monitored anime with episodes that have no air date. Yields a function returning its id."""
    ids = []

    async def add(form, episodeCount):
        profileId = await pool.fetchval("SELECT id FROM media_profiles ORDER BY id LIMIT 1")
        animeId = await insertRow(
            pool, "anime", title="Old Film", monitored=True, media_profile_id=profileId, status="wanted",
            metadata_status="FINISHED", format=form, has_file=False, absolute_numbering=True, episode_monitoring="all",
        )  # fmt: skip
        ids.append(animeId)
        for number in range(1, episodeCount + 1):
            await insertRow(
                pool, "anime_episodes", anime_id=animeId, episode_number=number, monitored=True, has_file=False
            )
        return animeId

    yield add
    await pool.execute("DELETE FROM anime WHERE id = ANY($1)", ids)


@pytest.mark.parametrize(
    "form, count, expected", [("MOVIE", 1, ["Old Film"]), ("TV", 2, ["Old Film 01", "Old Film 02"])]
)
async def test_an_old_anime_without_air_dates_is_searched(pool, show, searches, anime, form, count, expected):
    animeId = await anime(form, count)
    async with pool.acquire() as conn:
        result = await series_search.searchMissingEpisodes(conn, "anime", animeId)
    assert result["searched"] >= count
    assert [query for query in expected if query not in searches.queries] == [], searches.queries


async def test_future_monitoring_leaves_the_old_episodes_of_a_finished_anime(pool, show, anime):
    from app.services import anime_sync

    animeId = await anime("TV", 2)
    await pool.execute("UPDATE anime SET episode_monitoring = 'future' WHERE id = $1", animeId)
    await anime_sync.applyEpisodeMonitoring(pool, animeId)
    rows = await pool.fetch("SELECT monitored FROM anime_episodes WHERE anime_id = $1", animeId)
    assert [row["monitored"] for row in rows] == [False, False]


async def test_a_replacement_search_looks_only_for_what_the_download_held(pool, show, searches):
    """The other missing episodes were not asked for, and an unmonitored one that was downloading still is."""
    from app.tasks import manual_search

    chosen = show.episodes[(1, 2)]
    await pool.execute("UPDATE episodes SET monitored = FALSE WHERE id = $1", chosen)
    result = await manual_search._searchReplacement("show", show.id, [chosen], False)
    assert searches.queries == ["Wanted Show S01E02"] and result["searched"] == 1
    wanted = {row["episode"]: row["monitored"] for row in searches.targets[0]["library"] if row["season"] == 1}
    assert wanted[2] is True

    searches.queries.clear()
    result = await manual_search._searchReplacement("show", show.id, [], False)
    assert searches.queries == [] and result["searched"] == 0


async def test_a_replaced_upgrade_only_takes_a_better_file(pool, show, searches):
    from app.tasks import manual_search

    owned, other = show.episodes[(1, 1)], show.episodes[(1, 2)]
    await pool.execute(
        "UPDATE episodes SET has_file = TRUE, monitored = FALSE, quality_detected = '720p', last_search_at = NOW() "
        "WHERE id = ANY($1::int[])",
        [owned, other],
    )
    await manual_search._searchReplacement("show", show.id, [owned], True)
    assert searches.queries == ["Wanted Show S01E01"]
    assert searches.calls[0]["download_mode"] == "upgrade" and searches.calls[0]["current_quality"] == "720p"

    # The same download as anything but an upgrade leaves the file alone.
    searches.queries.clear()
    await manual_search._searchReplacement("show", show.id, [owned], False)
    assert searches.queries == []


async def test_a_replaced_movie_upgrade_keeps_its_quality_rule(pool, show, searches):
    from app.tasks import manual_search

    profileId = await pool.fetchval("SELECT media_profile_id FROM shows WHERE id = $1", show.id)
    movieId = await insertRow(
        pool, "movies", title="Owned Movie", status="completed", monitored=False, has_file=True,
        quality_detected="720p", release_date=date(2020, 1, 1), media_profile_id=profileId,
    )  # fmt: skip
    try:
        assert (await manual_search._searchReplacement("movie", movieId, [], True))["status"] == "success"
        assert searches.queries == ["Owned Movie 2020"]
        assert searches.calls[0]["download_mode"] == "upgrade" and searches.calls[0]["current_quality"] == "720p"
    finally:
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)
