"""Watch progress goes through the Dragonfly buffer to Postgres, readers merge unflushed reports, watched
toggles, the next episode follows play order, continue watching lists unfinished items, and every route
checks the view permission of the item's library. Progress belongs to the default profile of the
watcher's account, which the routes use for a sign-in without a chosen profile."""

from contextlib import asynccontextmanager
from datetime import datetime, timezone

import pytest

from app.core.cache import getCacheClient
from app.services import watch_progress
from app.services.watch_progress import DIRTY_KEY, WATCHED_FRACTION, itemKey, profileKey
from tests.integration.api.librarySupport import insertRow

DURATION = 2400.0
VIEW_ALL = ["movies.view", "shows.view", "anime.view", "music.view"]


@asynccontextmanager
async def clientAs(profileId: int, permissions: list):
    """
    An httpx client signed in as the account owning the profile, holding the given permissions
    expanded through the hierarchy. The sign-in has no session, so it watches as the default profile.
    """
    import httpx

    from app.api.v1.endpoints.auth import get_current_user
    from app.core.permissions import expandPermissions
    from app.db import get_pool
    from app.main import app
    from app.schemas.user import UserWithPermissions

    userId = await (await get_pool()).fetchval("SELECT user_id FROM viewer_profiles WHERE id = $1", profileId)

    now = datetime.now(timezone.utc)
    user = UserWithPermissions(
        id=userId,
        username="watcher",
        is_active=True,
        permissions=sorted(expandPermissions(set(permissions))),
        created_at=now,
        updated_at=now,
    )

    async def currentUser():
        return user

    app.dependency_overrides[get_current_user] = currentUser
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://kinora.test/api/v1") as client:
            yield client
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def clearBuffer(profileId: int) -> None:
    client = await getCacheClient()
    keys = [key async for key in client.scan_iter(f"watchprogress:profile-item:{profileId}:*")]
    if keys:
        await client.delete(*keys)
    await client.delete(profileKey(profileId))
    members = [member for member in await client.smembers(DIRTY_KEY) if member.startswith(f"{profileId}:")]
    if members:
        await client.srem(DIRTY_KEY, *members)


@pytest.fixture
async def watcher(pool):
    """
    The default profile of a user of its own, with an empty buffer. Deleting the user removes
    the profile and its progress rows.
    """
    from app.services.profiles import createDefaultProfile

    userId = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('watch-progress-user', NULL, true) "
        "RETURNING id"
    )
    profileId = await createDefaultProfile(pool, userId, "watch-progress-user")
    await clearBuffer(profileId)
    yield profileId
    await clearBuffer(profileId)
    await pool.execute("DELETE FROM users WHERE id = $1", userId)


@pytest.fixture
async def library(pool):
    """A movie, a show with two seasons, a missing file and a special, an anime and a track."""
    movieId = await insertRow(
        pool,
        "movies",
        title="Progress Movie",
        status="wanted",
        monitored=True,
        has_file=True,
        poster_path="/p.jpg",
        backdrop_path="/b.jpg",
    )
    showId = await insertRow(
        pool,
        "shows",
        title="Progress Show",
        status="wanted",
        monitored=True,
        poster_path="/sp.jpg",
        backdrop_path="/sb.jpg",
    )
    episodes = {}
    for key, season, number, hasFile in (
        ("s1e1", 1, 1, True),
        ("s1e2", 1, 2, True),
        ("s1e3", 1, 3, False),
        ("s1e4", 1, 4, True),
        ("s2e1", 2, 1, True),
        ("special", 0, 1, True),
    ):
        episodes[key] = await insertRow(
            pool,
            "episodes",
            show_id=showId,
            season_number=season,
            episode_number=number,
            title=f"Episode {key}",
            has_file=hasFile,
            monitored=True,
        )
    animeId = await insertRow(
        pool, "anime", title="Progress Anime", status="wanted", monitored=True, has_file=True, poster_path="/ap.jpg"
    )
    animeEpisodes = [
        await insertRow(pool, "anime_episodes", anime_id=animeId, episode_number=number, monitored=True, has_file=True)
        for number in (1, 2)
    ]
    albumId = await insertRow(
        pool, "albums", title="Progress Album", status="wanted", monitored=True, has_file=True, cover_big="/cover.jpg"
    )
    trackId = await insertRow(
        pool, "tracks", title="Progress Track", has_file=True, album_id=albumId, artist_name="Someone"
    )
    yield {
        "movie": movieId,
        "show": showId,
        "episodes": episodes,
        "anime": animeId,
        "animeEpisodes": animeEpisodes,
        "album": albumId,
        "track": trackId,
    }
    await pool.execute("DELETE FROM tracks WHERE id = $1", trackId)
    await pool.execute("DELETE FROM albums WHERE id = $1", albumId)
    await pool.execute("DELETE FROM anime_episodes WHERE anime_id = $1", animeId)
    await pool.execute("DELETE FROM anime WHERE id = $1", animeId)
    await pool.execute("DELETE FROM episodes WHERE show_id = $1", showId)
    await pool.execute("DELETE FROM shows WHERE id = $1", showId)
    await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


async def storedRow(pool, profileId, mediaType, mediaId):
    return await pool.fetchrow(
        "SELECT * FROM watch_progress WHERE profile_id = $1 AND media_type = $2 AND media_id = $3",
        profileId,
        mediaType,
        mediaId,
    )


async def test_reports_wait_in_the_buffer_until_the_flush_writes_the_latest(pool, conn, watcher, library):
    movieId = library["movie"]
    await watch_progress.recordProgress(watcher, "movie", movieId, 100.0, DURATION)
    await watch_progress.recordProgress(watcher, "movie", movieId, 300.0, DURATION)
    assert await storedRow(pool, watcher, "movie", movieId) is None
    cache = await getCacheClient()
    assert await cache.sismember(DIRTY_KEY, f"{watcher}:movie:{movieId}")

    assert await watch_progress.flushBuffer(conn) >= 1
    row = await storedRow(pool, watcher, "movie", movieId)
    assert row["position_seconds"] == 300.0
    assert row["duration_seconds"] == DURATION
    assert row["watched"] is False
    assert row["play_count"] == 0
    assert not await cache.sismember(DIRTY_KEY, f"{watcher}:movie:{movieId}")


async def test_reaching_the_watched_point_counts_one_play_per_completion(pool, conn, watcher, library):
    movieId = library["movie"]
    point = DURATION * WATCHED_FRACTION
    await watch_progress.recordProgress(watcher, "movie", movieId, point, DURATION)
    await watch_progress.recordProgress(watcher, "movie", movieId, point + 30, DURATION)
    await watch_progress.flushBuffer(conn)
    await watch_progress.recordProgress(watcher, "movie", movieId, point + 60, DURATION, ended=True)
    await watch_progress.flushBuffer(conn)
    row = await storedRow(pool, watcher, "movie", movieId)
    assert row["watched"] is True
    assert row["play_count"] == 1
    assert await cacheCompletions(watcher, "movie", movieId) == 0

    # A second viewing from the start counts again once it reaches the watched point.
    await watch_progress.recordProgress(watcher, "movie", movieId, 120.0, DURATION)
    await watch_progress.recordProgress(watcher, "movie", movieId, point, DURATION)
    await watch_progress.flushBuffer(conn)
    assert (await storedRow(pool, watcher, "movie", movieId))["play_count"] == 2


async def cacheCompletions(profileId, mediaType, mediaId) -> int:
    cache = await getCacheClient()
    return int(await cache.hget(itemKey(profileId, mediaType, mediaId), "completions") or 0)


async def test_the_flush_task_saves_the_buffer(pool, watcher, library):
    from app.tasks.watch_progress import flush_watch_progress
    from tests.integration.apiSupport import runTask

    trackId = library["track"]
    await watch_progress.recordProgress(watcher, "track", trackId, 90.0, 200.0)
    result = runTask(flush_watch_progress)
    assert result["written"] >= 1
    assert (await storedRow(pool, watcher, "track", trackId))["position_seconds"] == 90.0


async def test_progress_merges_unflushed_reports_over_stored_rows(conn, watcher, library):
    movieId = library["movie"]
    await watch_progress.recordProgress(watcher, "movie", movieId, 200.0, DURATION)
    await watch_progress.flushBuffer(conn)
    await watch_progress.recordProgress(watcher, "movie", movieId, 900.0, DURATION)
    progress = await watch_progress.progressFor(conn, watcher, [("movie", movieId), ("track", library["track"])])
    assert set(progress) == {f"movie:{movieId}"}
    entry = progress[f"movie:{movieId}"]
    assert entry["position"] == 900.0
    assert entry["watched"] is False
    assert entry["lastWatchedAt"].endswith("Z")
    assert await watch_progress.resumePosition(conn, watcher, "movie", movieId) == 900.0

    # Once the buffer is gone, the stored row answers alone.
    await clearBuffer(watcher)
    assert await watch_progress.resumePosition(conn, watcher, "movie", movieId) == 200.0


async def test_without_dragonfly_a_report_goes_straight_to_postgres(pool, watcher, library, monkeypatch):
    async def noClient():
        return None

    monkeypatch.setattr(watch_progress, "getCacheClient", noClient)
    movieId = library["movie"]
    await watch_progress.recordProgress(watcher, "movie", movieId, 400.0, DURATION)
    assert (await storedRow(pool, watcher, "movie", movieId))["position_seconds"] == 400.0
    await watch_progress.recordProgress(watcher, "movie", movieId, DURATION, DURATION)
    await watch_progress.recordProgress(watcher, "movie", movieId, DURATION, DURATION)
    row = await storedRow(pool, watcher, "movie", movieId)
    assert row["watched"] is True
    assert row["play_count"] == 1


async def test_marking_watched_and_unwatched(pool, watcher, library):
    movieId = library["movie"]
    await watch_progress.recordProgress(watcher, "movie", movieId, 700.0, DURATION)
    async with clientAs(watcher, VIEW_ALL) as client:
        marked = await client.post(
            "/playback/watched", json={"mediaType": "movie", "mediaId": movieId, "watched": True}
        )
        assert marked.status_code == 200, marked.text
        assert marked.json()["watched"] is True
        assert marked.json()["position"] == 0.0
        row = await storedRow(pool, watcher, "movie", movieId)
        assert (row["watched"], row["play_count"]) == (True, 1)

        again = await client.post(
            "/playback/watched", json={"mediaType": "movie", "mediaId": movieId, "watched": True}
        )
        assert again.status_code == 200
        assert (await storedRow(pool, watcher, "movie", movieId))["play_count"] == 1

        unmarked = await client.post(
            "/playback/watched", json={"mediaType": "movie", "mediaId": movieId, "watched": False}
        )
        assert unmarked.status_code == 200
        assert unmarked.json()["watched"] is False
        row = await storedRow(pool, watcher, "movie", movieId)
        assert (row["watched"], row["play_count"]) == (False, 1)

        progress = await client.get("/playback/progress", params={"items": f"movie:{movieId}"})
        assert progress.json()[f"movie:{movieId}"]["watched"] is False

        missing = await client.post("/playback/watched", json={"mediaType": "movie", "mediaId": 0, "watched": True})
        assert missing.status_code == 404
        unknown = await client.post("/playback/watched", json={"mediaType": "album", "mediaId": 1, "watched": True})
        assert unknown.status_code == 422


async def test_next_episode_crosses_seasons_skips_gaps_and_leaves_specials_last(watcher, library):
    episodes = library["episodes"]
    showId = library["show"]
    async with clientAs(watcher, VIEW_ALL) as client:

        async def nextId():
            response = await client.get(f"/playback/next/show/{showId}")
            assert response.status_code == 200, response.text
            body = response.json()
            return body["mediaId"] if body else None

        assert await nextId() == episodes["s1e1"]

        async def mark(key, watched=True):
            await client.post(
                "/playback/watched", json={"mediaType": "episode", "mediaId": episodes[key], "watched": watched}
            )

        await mark("s1e1")
        await mark("s1e2")
        assert await nextId() == episodes["s1e4"]
        await mark("s1e4")
        assert await nextId() == episodes["s2e1"]
        body = (await client.get(f"/playback/next/show/{showId}")).json()
        assert body["title"] == "S2E1"
        assert body["episodeTitle"] == "Episode s2e1"
        assert (body["seasonNumber"], body["episodeNumber"]) == (2, 1)

        # An episode in progress comes before the next unwatched one, a special included.
        await watch_progress.recordProgress(watcher, "episode", episodes["special"], 500.0, DURATION)
        body = (await client.get(f"/playback/next/show/{showId}")).json()
        assert body["mediaId"] == episodes["special"]
        assert body["resumePosition"] == 500.0
        await mark("special", watched=False)

        await mark("s2e1")
        assert await nextId() == episodes["special"]
        await mark("special")
        assert await nextId() is None

        assert (await client.get("/playback/next/show/0")).status_code == 404


async def test_next_anime_episode_follows_episode_numbers(pool, watcher, library):
    first, second = library["animeEpisodes"]
    async with clientAs(watcher, VIEW_ALL) as client:
        await client.post("/playback/watched", json={"mediaType": "anime_episode", "mediaId": first, "watched": True})
        body = (await client.get(f"/playback/next/anime/{library['anime']}")).json()
        assert body["mediaType"] == "anime_episode"
        assert body["mediaId"] == second
        assert body["title"] == "S1E2"

        # Absolute numbering names the episode by its absolute number alone.
        await pool.execute("UPDATE anime SET absolute_numbering = TRUE WHERE id = $1", library["anime"])
        body = (await client.get(f"/playback/next/anime/{library['anime']}")).json()
        assert (body["title"], body["episodeNumber"]) == ("E2", 2)


async def test_continue_lists_unfinished_items_newest_first_with_artwork(conn, watcher, library):
    episodeId = library["episodes"]["s2e1"]
    await watch_progress.recordProgress(watcher, "movie", library["movie"], 600.0, DURATION)
    await watch_progress.flushBuffer(conn)
    await watch_progress.recordProgress(watcher, "episode", episodeId, 800.0, DURATION)
    await watch_progress.recordProgress(watcher, "track", library["track"], 10.0, 200.0)
    await watch_progress.recordProgress(watcher, "anime_episode", library["animeEpisodes"][0], DURATION, DURATION)
    async with clientAs(watcher, VIEW_ALL) as client:
        response = await client.get("/playback/continue")
        assert response.status_code == 200, response.text
        items = response.json()
        assert [(item["mediaType"], item["mediaId"]) for item in items] == [
            ("episode", episodeId),
            ("movie", library["movie"]),
        ]
        episode, movie = items
        assert episode["show"] == {
            "type": "show",
            "id": library["show"],
            "title": "Progress Show",
            "seasonNumber": 2,
            "episodeNumber": 1,
        }
        assert episode["posterPath"] == "/sp.jpg"
        assert movie["title"] == "Progress Movie"
        assert movie["backdropPath"] == "/b.jpg"
        assert movie["position"] == 600.0

    async with clientAs(watcher, ["movies.view"]) as client:
        items = (await client.get("/playback/continue")).json()
        assert [item["mediaType"] for item in items] == ["movie"]


@pytest.mark.parametrize(
    "method, path, body",
    [
        ("get", "/playback/progress?items=movie:1", None),
        ("get", "/playback/progress?items=track:1,episode:1", None),
        ("post", "/playback/watched", {"mediaType": "movie", "mediaId": 1, "watched": True}),
        ("get", "/playback/next/show/1", None),
        ("get", "/playback/next/anime/1", None),
        ("get", "/playback/progress/series/show/1", None),
        ("get", "/playback/progress/series/anime/1", None),
        ("delete", "/playback/continue/movie/1", None),
    ],
)
async def test_routes_refuse_a_user_who_cannot_view_the_library(watcher, method, path, body):
    kwargs = {"json": body} if body is not None else {}
    async with clientAs(watcher, ["music.view"]) as client:
        response = await getattr(client, method)(path, **kwargs)
        assert response.status_code == 403, response.text


async def test_continue_lists_nothing_without_a_viewable_library(watcher, library):
    await watch_progress.recordProgress(watcher, "movie", library["movie"], 600.0, DURATION)
    async with clientAs(watcher, []) as client:
        response = await client.get("/playback/continue")
        assert response.status_code == 200
        assert response.json() == []


@pytest.mark.parametrize("flushed", [True, False], ids=["stored", "buffered"])
async def test_an_item_taken_off_continue_returns_once_played_again(conn, watcher, library, flushed):
    movieId = library["movie"]
    earlier = datetime.now(timezone.utc).timestamp() - 60
    await watch_progress.recordProgress(watcher, "movie", movieId, 600.0, DURATION, at=earlier)
    await watch_progress.recordProgress(watcher, "episode", library["episodes"]["s2e1"], 800.0, DURATION, at=earlier)
    if flushed:
        await watch_progress.flushBuffer(conn)

    async with clientAs(watcher, VIEW_ALL) as client:

        async def listed():
            return [item["mediaType"] for item in (await client.get("/playback/continue")).json()]

        assert sorted(await listed()) == ["episode", "movie"]
        response = await client.delete(f"/playback/continue/movie/{movieId}")
        assert response.status_code == 204, response.text
        assert await listed() == ["episode"]
        # The flush of a report made before the removal does not bring the item back.
        await watch_progress.flushBuffer(conn)
        assert await listed() == ["episode"]
        # It is still unwatched and resumes where it stopped.
        progress = (await client.get("/playback/progress", params={"items": f"movie:{movieId}"})).json()
        assert progress[f"movie:{movieId}"]["watched"] is False
        assert await watch_progress.resumePosition(conn, watcher, "movie", movieId) == 600.0

        await watch_progress.recordProgress(watcher, "movie", movieId, 700.0, DURATION)
        assert await listed() == ["movie", "episode"]
        await watch_progress.flushBuffer(conn)
        assert await listed() == ["movie", "episode"]


async def test_taking_an_unplayed_item_off_continue_stores_nothing(conn, watcher, library):
    async with clientAs(watcher, VIEW_ALL) as client:
        assert (await client.delete(f"/playback/continue/movie/{library['movie']}")).status_code == 204
        assert (await client.delete(f"/playback/continue/album/{library['movie']}")).status_code == 422
    assert await conn.fetchval("SELECT count(*) FROM watch_progress WHERE profile_id = $1", watcher) == 0


async def test_progress_refuses_malformed_items(watcher):
    async with clientAs(watcher, VIEW_ALL) as client:
        assert (await client.get("/playback/progress", params={"items": "movie:x"})).status_code == 400
        assert (await client.get("/playback/progress", params={"items": "show:1"})).status_code == 400


async def test_series_progress_lists_every_played_episode_of_one_series(conn, watcher, library):
    episodes = library["episodes"]
    await watch_progress.recordProgress(watcher, "episode", episodes["s1e1"], DURATION, DURATION)
    await watch_progress.flushBuffer(conn)
    # Stored then buffered, so the buffered report wins.
    await watch_progress.recordProgress(watcher, "episode", episodes["s1e2"], 100.0, DURATION)
    await watch_progress.flushBuffer(conn)
    await watch_progress.recordProgress(watcher, "episode", episodes["s1e2"], 500.0, DURATION)
    # Buffered only.
    await watch_progress.recordProgress(watcher, "episode", episodes["s2e1"], 300.0, DURATION)
    # Other series and items stay out.
    await watch_progress.recordProgress(watcher, "anime_episode", library["animeEpisodes"][0], 50.0, DURATION)
    await watch_progress.recordProgress(watcher, "movie", library["movie"], 50.0, DURATION)

    async with clientAs(watcher, VIEW_ALL) as client:
        response = await client.get(f"/playback/progress/series/show/{library['show']}")
        assert response.status_code == 200, response.text
        body = response.json()
        anime = (await client.get(f"/playback/progress/series/anime/{library['anime']}")).json()
        missing = await client.get("/playback/progress/series/show/0")
        badType = await client.get(f"/playback/progress/series/movie/{library['movie']}")

    assert set(body) == {f"episode:{episodes[key]}" for key in ("s1e1", "s1e2", "s2e1")}
    assert body[f"episode:{episodes['s1e1']}"]["watched"] is True
    assert body[f"episode:{episodes['s1e2']}"]["position"] == 500.0
    assert body[f"episode:{episodes['s2e1']}"]["position"] == 300.0
    assert body[f"episode:{episodes['s2e1']}"]["lastWatchedAt"].endswith("Z")
    assert set(anime) == {f"anime_episode:{library['animeEpisodes'][0]}"}
    assert missing.status_code == 404 and badType.status_code == 422

    # The series answer matches the per item answer for the same episodes.
    perItem = await watch_progress.progressFor(
        conn, watcher, [("episode", episodeId) for episodeId in episodes.values()]
    )
    assert perItem == body


async def test_series_progress_reads_stored_rows_without_dragonfly(conn, watcher, library, monkeypatch):
    episodeId = library["episodes"]["s1e1"]
    await watch_progress.recordProgress(watcher, "episode", episodeId, 700.0, DURATION)
    await watch_progress.flushBuffer(conn)

    async def noClient():
        return None

    monkeypatch.setattr(watch_progress, "getCacheClient", noClient)
    progress = await watch_progress.seriesProgress(conn, watcher, "show", library["show"])
    assert progress[f"episode:{episodeId}"]["position"] == 700.0


@pytest.mark.parametrize("flushed", [True, False])
async def test_playing_a_watched_movie_again_resumes_and_keeps_it_watched(pool, conn, watcher, library, flushed):
    movieId = library["movie"]
    await watch_progress.setWatched(conn, watcher, "movie", movieId, True)
    await watch_progress.recordProgress(watcher, "movie", movieId, 700.0, DURATION)
    if flushed:
        await watch_progress.flushBuffer(conn)
    progress = await watch_progress.progressFor(conn, watcher, [("movie", movieId)])
    assert progress[f"movie:{movieId}"]["watched"] is True and progress[f"movie:{movieId}"]["position"] == 700.0
    assert await watch_progress.resumePosition(conn, watcher, "movie", movieId) == 700.0
    listed = await watch_progress.continueWatching(conn, watcher, ["movies"])
    assert [(item["mediaId"], item["position"]) for item in listed] == [(movieId, 700.0)]

    await watch_progress.recordProgress(watcher, "movie", movieId, DURATION, DURATION, ended=True)
    await watch_progress.flushBuffer(conn)
    row = await storedRow(pool, watcher, "movie", movieId)
    assert (row["watched"], row["play_count"]) == (True, 2)
    assert await watch_progress.continueWatching(conn, watcher, ["movies"]) == []


async def test_a_watched_track_neither_resumes_nor_continues(conn, watcher, library):
    trackId = library["track"]
    await watch_progress.setWatched(conn, watcher, "track", trackId, True)
    await watch_progress.recordProgress(watcher, "track", trackId, 700.0, DURATION)
    await watch_progress.flushBuffer(conn)
    assert await watch_progress.resumePosition(conn, watcher, "track", trackId) == 0.0
    assert await watch_progress.continueWatching(conn, watcher, ["music"]) == []


async def test_an_item_finished_early_leaves_nothing_to_resume(pool, conn, watcher, library):
    movieId = library["movie"]
    await watch_progress.recordProgress(watcher, "movie", movieId, DURATION * 0.8, DURATION, ended=True)
    await watch_progress.flushBuffer(conn)
    row = await storedRow(pool, watcher, "movie", movieId)
    assert (row["watched"], row["play_count"], row["position_seconds"]) == (True, 1, DURATION)
    assert await watch_progress.resumePosition(conn, watcher, "movie", movieId) == 0.0


async def test_marking_a_season_a_show_and_everything_up_to_an_episode(pool, conn, watcher, library):
    episodes, showId = library["episodes"], library["show"]
    await pool.execute("UPDATE episodes SET air_date = '2020-01-01' WHERE id = $1", episodes["s1e3"])

    async def watchedKeys():
        progress = await watch_progress.seriesProgress(conn, watcher, "show", showId)
        return {key for key, value in episodes.items() if progress.get(f"episode:{value}", {}).get("watched")}

    async with clientAs(watcher, VIEW_ALL) as client:

        async def mark(watched, **part):
            body = {"showType": "show", "showId": showId, "watched": watched, **part}
            response = await client.post("/playback/watched/series", json=body)
            assert response.status_code == 200, response.text
            return response.json()["episodes"]

        # A finished play the flush has not stored yet does not bring back an unwatched mark.
        await watch_progress.recordProgress(watcher, "episode", episodes["s1e2"], DURATION, DURATION)
        assert await mark(True, upToEpisodeId=episodes["s1e2"]) == 2
        assert await watchedKeys() == {"s1e1", "s1e2"}
        assert await mark(True, seasonNumber=1) == 4
        assert await watchedKeys() == {"s1e1", "s1e2", "s1e3", "s1e4"}
        assert (await storedRow(pool, watcher, "episode", episodes["s1e1"]))["play_count"] == 1
        assert await mark(True) == 6
        assert await watchedKeys() == set(episodes)
        await watch_progress.recordProgress(watcher, "episode", episodes["s2e1"], DURATION, DURATION)
        assert await mark(False, seasonNumber=2) == 1
        await watch_progress.flushBuffer(conn)
        assert await watchedKeys() == set(episodes) - {"s2e1"}
        assert await mark(False) == 6
        assert await watchedKeys() == set()

        async def refused(**body):
            return (await client.post("/playback/watched/series", json={"watched": True, **body})).status_code

        assert await refused(showType="show", showId=0) == 404
        assert await refused(showType="show", showId=showId, upToEpisodeId=0) == 404
        both = {"seasonNumber": 1, "upToEpisodeId": episodes["s1e1"]}
        assert await refused(showType="show", showId=showId, **both) == 422
    async with clientAs(watcher, ["movies.view"]) as client:
        body = {"showType": "show", "showId": showId, "watched": True}
        assert (await client.post("/playback/watched/series", json=body)).status_code == 403


async def test_what_plays_next_is_the_following_episode_whatever_was_watched(conn, watcher, library):
    from app.api.v1.endpoints.playback import nextItem

    episodes = library["episodes"]
    for key in ("s1e1", "s1e2", "s1e4"):
        await watch_progress.setWatched(conn, watcher, "episode", episodes[key], True)
    assert (await nextItem(conn, "episode", episodes["s1e1"]))["mediaId"] == episodes["s1e2"]
    # The third episode has no file.
    assert (await nextItem(conn, "episode", episodes["s1e2"]))["mediaId"] == episodes["s1e4"]
    assert await nextItem(conn, "episode", episodes["special"]) is None


@pytest.mark.parametrize("flushed", [True, False], ids=["stored", "buffered"])
async def test_a_second_viewing_taken_off_continue_lets_the_series_go_on(conn, watcher, library, flushed):
    episodes, showId = library["episodes"], library["show"]
    await watch_progress.setWatched(conn, watcher, "episode", episodes["s1e1"], True)
    await watch_progress.setWatched(conn, watcher, "episode", episodes["s1e2"], True)

    async def upNext():
        return (await watch_progress.nextEpisode(conn, watcher, "show", showId))["mediaId"]

    await watch_progress.recordProgress(watcher, "episode", episodes["s1e1"], 600.0, DURATION)
    if flushed:
        await watch_progress.flushBuffer(conn)
    assert await upNext() == episodes["s1e1"]
    assert await watch_progress.nextUnstartedEpisodes(conn, watcher, "show", [showId]) == {}
    async with clientAs(watcher, VIEW_ALL) as client:
        assert (await client.delete(f"/playback/continue/episode/{episodes['s1e1']}")).status_code == 204
    assert await upNext() == episodes["s1e4"]
    picked = await watch_progress.nextUnstartedEpisodes(conn, watcher, "show", [showId])
    assert picked == {showId: episodes["s1e4"]}


async def test_marking_a_whole_show_keeps_when_its_episodes_were_watched(pool, conn, watcher, library):
    episodes = library["episodes"]
    await watch_progress.setWatched(conn, watcher, "episode", episodes["s1e1"], True)
    await pool.execute(
        "UPDATE watch_progress SET last_watched_at = NOW() - INTERVAL '30 days' WHERE profile_id = $1", watcher
    )
    before = (await storedRow(pool, watcher, "episode", episodes["s1e1"]))["last_watched_at"]
    async with clientAs(watcher, VIEW_ALL) as client:
        body = {"showType": "show", "showId": library["show"], "watched": True}
        assert (await client.post("/playback/watched/series", json=body)).status_code == 200
    assert (await storedRow(pool, watcher, "episode", episodes["s1e1"]))["last_watched_at"] == before
    assert (await storedRow(pool, watcher, "episode", episodes["s1e2"]))["last_watched_at"] > before
