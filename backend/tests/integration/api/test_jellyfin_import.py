"""
The Jellyfin history import through /jellyfin-import against an in-memory Jellyfin: listing
users, the preview with its counts and samples, the import into watch_progress per profile
without lowering stored progress, the report, and credentials that never reach Dragonfly.
"""

import asyncio
import logging
import secrets

import pytest

from app.core.cache import getCacheClient
from app.services import jellyfin_import
from tests.helpers import jellyfinFake as fake
from tests.integration.api.librarySupport import clientWith, insertRow

BASE_URL = "http://jellyfin.test:8096"
API_KEY = "fake-api-key-" + secrets.token_hex(6)
PASSWORD = "fake-password-" + secrets.token_hex(6)
TAG = secrets.token_hex(3)
# TMDB ids far above any real one, so rows other tests insert cannot match.
TMDB_BASE = 900_000_000 + secrets.randbelow(1_000_000) * 10


@pytest.fixture
def jellyfinServer(monkeypatch):
    server = fake.FakeJellyfin(BASE_URL, API_KEY, PASSWORD)
    server.install(monkeypatch)
    monkeypatch.setattr(jellyfin_import, "PAGE_SIZE", 2)
    return server


@pytest.fixture
async def library(pool):
    """Movies, a show with episodes, an anime and tracks with unique titles and ids. Removed after the test."""
    made = {}
    made["movie"] = await insertRow(
        pool,
        "movies",
        title=f"Arrival {TAG}",
        status="released",
        monitored=True,
        has_file=True,
        tmdb_id=TMDB_BASE + 1,
    )
    made["moviePath"] = await insertRow(
        pool,
        "movies",
        title=f"Path Film {TAG}",
        status="released",
        monitored=True,
        has_file=True,
        file_path=f"/media/movies/Path Film {TAG}/film.mkv",
    )
    made["twinA"] = await insertRow(
        pool, "movies", title=f"Twin {TAG}", status="released", monitored=True, has_file=True
    )
    made["twinB"] = await insertRow(
        pool, "movies", title=f"Twin {TAG}", status="released", monitored=True, has_file=True
    )
    made["ahead"] = await insertRow(
        pool, "movies", title=f"Ahead {TAG}", status="released", monitored=True, has_file=True, tmdb_id=TMDB_BASE + 2
    )
    made["show"] = await insertRow(
        pool, "shows", title=f"Severance {TAG}", status="continuing", monitored=True, tvdb_id=TMDB_BASE + 3
    )
    made["episode"] = await insertRow(
        pool, "episodes", show_id=made["show"], season_number=1, episode_number=2, monitored=True, has_file=True
    )
    made["anime"] = await insertRow(
        pool, "anime", title=f"Frieren {TAG}", status="finished", monitored=True, has_file=True, tmdb_id=TMDB_BASE + 4
    )
    made["animeEpisode"] = await insertRow(
        pool, "anime_episodes", anime_id=made["anime"], episode_number=3, monitored=True, has_file=True
    )
    made["track"] = await insertRow(
        pool, "tracks", title=f"Teardrop {TAG}", artist_name=f"Massive {TAG}", album_title="Mezzanine", has_file=True
    )
    yield made
    for table, key in (("episodes", "episode"), ("anime_episodes", "animeEpisode"), ("tracks", "track")):
        await pool.execute(f"DELETE FROM {table} WHERE id = $1", made[key])
    await pool.execute("DELETE FROM shows WHERE id = $1", made["show"])
    await pool.execute("DELETE FROM anime WHERE id = $1", made["anime"])
    await pool.execute(
        "DELETE FROM movies WHERE id = ANY($1::int[])",
        [made[key] for key in ("movie", "moviePath", "twinA", "twinB", "ahead")],
    )


@pytest.fixture
async def viewers(pool):
    """Two accounts with a profile each. Removed with their progress after the test."""
    ids = {}
    for name in ("anna", "ben"):
        userId = await pool.fetchval(
            "INSERT INTO users (username, is_active) VALUES ($1, true) RETURNING id", f"jf-{name}-{TAG}"
        )
        profileId = await pool.fetchval(
            "INSERT INTO viewer_profiles (user_id, name) VALUES ($1, $2) RETURNING id", userId, name.title()
        )
        ids[name] = {"userId": userId, "profileId": profileId}
    yield ids
    await pool.execute("DELETE FROM users WHERE id = ANY($1::int[])", [account["userId"] for account in ids.values()])


@pytest.fixture
async def noJobs():
    """No import job is left over from another test, before or after."""

    async def clear():
        client = await getCacheClient()
        keys = [key async for key in client.scan_iter("jellyfinimport:*")]
        if keys:
            await client.delete(*keys)

    await clear()
    yield
    await asyncio.gather(*list(jellyfin_import._runningTasks), return_exceptions=True)
    await clear()


def populate(server: fake.FakeJellyfin, made) -> None:
    server.addUser(fake.userDto("u-anna", "Anna", isAdmin=True))
    server.addUser(fake.userDto("u-ben", "Ben"))
    server.addItem(fake.movieDto("m1", "Arrival", 2016, 7000, {"Tmdb": str(TMDB_BASE + 1), "Imdb": "tt0000001"}))
    server.addItem(fake.movieDto("m2", "Renamed In Jellyfin", 2001, 6000, {}, f"/jf/movies/Path Film {TAG}/film.mkv"))
    server.addItem(fake.movieDto("m3", f"Twin {TAG}", 2010, 6000))
    server.addItem(fake.movieDto("m4", "Unknown Movie", 1999, 6000, {"Tmdb": "1"}))
    server.addItem(fake.movieDto("m5", f"Ahead {TAG}", 2020, 6000, {"Tmdb": str(TMDB_BASE + 2)}))
    series = fake.seriesDto("s1", "Severance", 2022, {"Tvdb": str(TMDB_BASE + 3)})
    anime = fake.seriesDto("s2", "Frieren", 2023, {"Tmdb": str(TMDB_BASE + 4)})
    server.addItem(series)
    server.addItem(anime)
    server.addItem(fake.episodeDto("e1", series, 1, 2, "Half Loop", 3000))
    server.addItem(fake.episodeDto("e2", anime, 1, 3, "Killing Magic", 1440))
    server.addItem(fake.audioDto("a1", f"Teardrop {TAG}", f"Massive {TAG}", "Mezzanine", 330))
    when = "2026-11-20T21:04:05.1234567Z"
    server.play("u-anna", "m1", played=True, playCount=2, lastPlayed=when)
    server.play("u-anna", "m2", positionSeconds=1500, lastPlayed=when)
    server.play("u-anna", "m3", played=True, playCount=1)
    server.play("u-anna", "m4", played=True, playCount=1)
    server.play("u-anna", "m5", positionSeconds=600, lastPlayed="2020-01-01T00:00:00.0000000Z")
    server.play("u-anna", "e1", played=True, playCount=1, lastPlayed=when)
    server.play("u-anna", "e2", positionSeconds=1400, lastPlayed=when)
    server.play("u-anna", "a1", played=True, playCount=7, lastPlayed=when)
    server.play("u-ben", "m1", positionSeconds=2400, lastPlayed=when)


async def waitFor(client, jobId, statuses, attempts=200):
    for _ in range(attempts):
        job = (await client.get(f"/jellyfin-import/jobs/{jobId}")).json()
        if job["status"] in statuses:
            return job
        await asyncio.sleep(0.02)
    raise AssertionError(f"job stayed {job['status']}")


async def cacheValues():
    client = await getCacheClient()
    values = []
    async for key in client.scan_iter("jellyfinimport:*"):
        values.append(await client.get(key) or "")
    return values


async def test_preview_then_import_writes_history_per_profile_without_lowering_progress(
    pool, adminUser, jellyfinServer, library, viewers, noJobs, caplog
):
    caplog.set_level(logging.DEBUG)
    populate(jellyfinServer, library)
    anna, ben = viewers["anna"]["profileId"], viewers["ben"]["profileId"]
    # Kinora already holds a later position for this movie than Jellyfin does.
    await pool.execute(
        "INSERT INTO watch_progress (profile_id, user_id, media_type, media_id, position_seconds, duration_seconds, "
        "play_count, last_watched_at) VALUES ($1, $2, 'movie', $3, 3000, 6000, 0, '2026-11-30')",
        anna,
        viewers["anna"]["userId"],
        library["ahead"],
    )
    credentials = {"url": BASE_URL, "apiKey": API_KEY}
    async with clientWith(adminUser, ["system.admin"]) as client:
        listed = await client.post("/jellyfin-import/users", json=credentials)
        assert listed.status_code == 200, listed.text
        assert listed.json()["serverName"] == "Den"
        assert [user["name"] for user in listed.json()["users"]] == ["Anna", "Ben"]

        profiles = (await client.get("/jellyfin-import/profiles")).json()
        assert {profile["id"] for profile in profiles} >= {anna, ben}

        started = await client.post(
            "/jellyfin-import/preview",
            json={
                **credentials,
                "mappings": [
                    {"jellyfinUserId": "u-anna", "jellyfinUserName": "Anna", "profileId": anna},
                    {"jellyfinUserId": "u-ben", "jellyfinUserName": "Ben", "profileId": ben},
                ],
                "pathMappings": [{"kinora_path": "/media/movies", "jellyfin_path": "/jf/movies"}],
            },
        )
        assert started.status_code == 202, started.text
        jobId = started.json()["id"]
        job = await waitFor(client, jobId, {"ready", "failed"})
        assert job["status"] == "ready", job

        # Nothing is written before the import starts.
        count = await pool.fetchval(
            "SELECT count(*) FROM watch_progress WHERE profile_id = ANY($1::int[])", [anna, ben]
        )
        assert count == 1

        annaPreview, benPreview = job["preview"]["users"]
        assert annaPreview["profileName"] == "Anna"
        assert annaPreview["counts"]["movie"] == {"matched": 3, "ambiguous": 1, "unmatched": 1}
        assert annaPreview["counts"]["episode"]["matched"] == 2
        assert annaPreview["counts"]["track"]["matched"] == 1
        assert annaPreview["methods"] == {"tmdb": 3, "path": 1, "tvdb": 1, "title": 1}
        assert annaPreview["samples"]["ambiguous"][0]["name"] == f"Twin {TAG} (2010)"
        assert annaPreview["samples"]["unmatched"][0]["name"] == "Unknown Movie (1999)"
        assert benPreview["totals"] == {"matched": 1, "ambiguous": 0, "unmatched": 0}

        imported = await client.post(f"/jellyfin-import/jobs/{jobId}/import")
        assert imported.status_code == 202, imported.text
        job = await waitFor(client, jobId, {"done", "failed"})
        assert job["status"] == "done", job

        latest = (await client.get("/jellyfin-import/jobs/latest")).json()
        assert latest["id"] == jobId

    annaReport, benReport = job["report"]["users"]
    assert annaReport["imported"] == {"movie": 2, "episode": 1, "anime_episode": 1, "track": 1}
    assert annaReport["unchanged"] == 1
    assert annaReport["skippedCounts"] == {"ambiguous": 1, "unmatched": 1}
    assert annaReport["skipped"]["ambiguous"][0]["candidates"] == [f"Twin {TAG}", f"Twin {TAG}"]
    assert benReport["imported"]["movie"] == 1

    rows = {
        (row["profile_id"], row["media_type"], row["media_id"]): row
        for row in await pool.fetch("SELECT * FROM watch_progress WHERE profile_id = ANY($1::int[])", [anna, ben])
    }
    arrival = rows[(anna, "movie", library["movie"])]
    assert (arrival["watched"], arrival["play_count"]) == (True, 2)
    assert arrival["last_watched_at"].isoformat().startswith("2026-11-20T21:04:05")
    assert rows[(anna, "movie", library["moviePath"])]["position_seconds"] == pytest.approx(1500)
    assert rows[(anna, "movie", library["ahead"])]["position_seconds"] == pytest.approx(3000)
    assert rows[(anna, "episode", library["episode"])]["watched"] is True
    assert rows[(anna, "anime_episode", library["animeEpisode"])]["watched"] is True
    assert rows[(anna, "track", library["track"])]["play_count"] == 7
    benArrival = rows[(ben, "movie", library["movie"])]
    assert (benArrival["watched"], benArrival["position_seconds"]) == (False, pytest.approx(2400))
    assert benArrival["user_id"] == viewers["ben"]["userId"]

    # An API key reads only. The import never writes to Jellyfin.
    assert {call["method"] for call in jellyfinServer.calls} == {"GET"}
    assert any(call["params"].get("StartIndex") == 2 for call in jellyfinServer.calls)
    for value in await cacheValues():
        assert API_KEY not in value
    assert API_KEY not in caplog.text


async def test_running_the_import_twice_changes_nothing_the_second_time(
    pool, adminUser, jellyfinServer, library, viewers, noJobs
):
    populate(jellyfinServer, library)
    anna = viewers["anna"]["profileId"]
    body = {
        "url": BASE_URL,
        "apiKey": API_KEY,
        "mappings": [{"jellyfinUserId": "u-anna", "jellyfinUserName": "Anna", "profileId": anna}],
    }
    async with clientWith(adminUser, ["system.admin"]) as client:
        reports = []
        for _ in range(2):
            jobId = (await client.post("/jellyfin-import/preview", json=body)).json()["id"]
            await waitFor(client, jobId, {"ready"})
            await client.post(f"/jellyfin-import/jobs/{jobId}/import")
            reports.append((await waitFor(client, jobId, {"done"}))["report"]["users"][0])
    assert sum(reports[0]["imported"].values()) > 0
    assert sum(reports[1]["imported"].values()) == 0
    assert reports[1]["unchanged"] == sum(reports[0]["imported"].values())


async def test_a_password_sign_in_is_signed_out_and_the_password_is_not_kept(
    adminUser, jellyfinServer, library, viewers, noJobs, caplog
):
    caplog.set_level(logging.DEBUG)
    populate(jellyfinServer, library)
    body = {
        "url": BASE_URL,
        "username": "Ben",
        "password": PASSWORD,
        "mappings": [{"jellyfinUserId": "u-ben", "jellyfinUserName": "Ben", "profileId": viewers["ben"]["profileId"]}],
    }
    async with clientWith(adminUser, ["system.admin"]) as client:
        listed = await client.post("/jellyfin-import/users", json=body)
        # A user who is not a Jellyfin administrator sees only itself.
        assert [user["id"] for user in listed.json()["users"]] == ["u-ben"]
        jobId = (await client.post("/jellyfin-import/preview", json=body)).json()["id"]
        job = await waitFor(client, jobId, {"ready", "failed"})
        assert job["status"] == "ready", job
    assert jellyfinServer.sessions == {}
    logins = [call for call in jellyfinServer.calls if call["path"] == "/Users/AuthenticateByName"]
    logouts = [call for call in jellyfinServer.calls if call["path"] == "/Sessions/Logout"]
    assert len(logins) == len(logouts) == 2
    for value in await cacheValues():
        assert PASSWORD not in value
    assert PASSWORD not in caplog.text


async def test_wrong_credentials_and_bad_addresses_are_refused_with_a_message(adminUser, jellyfinServer, noJobs):
    populate(jellyfinServer, {})
    async with clientWith(adminUser, ["system.admin"]) as client:
        refused = await client.post("/jellyfin-import/users", json={"url": BASE_URL, "apiKey": "wrong"})
        assert refused.status_code == 400
        assert refused.json()["detail"] == "Jellyfin refused the API key"
        wrongPassword = await client.post(
            "/jellyfin-import/users", json={"url": BASE_URL, "username": "Anna", "password": "nope"}
        )
        assert wrongPassword.json()["detail"] == "Jellyfin refused the username or password"
        noScheme = await client.post("/jellyfin-import/users", json={"url": "jellyfin.test", "apiKey": API_KEY})
        assert noScheme.status_code == 400
        unreachable = await client.post("/jellyfin-import/users", json={"url": "http://other.test", "apiKey": API_KEY})
        assert unreachable.json()["detail"].startswith("Could not reach Jellyfin")


async def test_a_preview_for_a_user_the_key_cannot_read_fails_and_a_failed_job_cannot_be_imported(
    adminUser, jellyfinServer, viewers, noJobs
):
    populate(jellyfinServer, {})
    body = {
        "url": BASE_URL,
        "apiKey": API_KEY,
        "mappings": [
            {"jellyfinUserId": "u-gone", "jellyfinUserName": "Gone", "profileId": viewers["ben"]["profileId"]}
        ],
    }
    async with clientWith(adminUser, ["system.admin"]) as client:
        jobId = (await client.post("/jellyfin-import/preview", json=body)).json()["id"]
        job = await waitFor(client, jobId, {"failed", "ready"})
        assert job["status"] == "failed"
        assert "Gone" in job["error"]
        assert (await client.post(f"/jellyfin-import/jobs/{jobId}/import")).status_code == 409
        assert (await client.delete(f"/jellyfin-import/jobs/{jobId}")).status_code == 204
        assert (await client.get("/jellyfin-import/jobs/latest")).json() is None


async def test_a_running_job_blocks_a_second_and_one_whose_process_stopped_reads_as_interrupted(
    adminUser, jellyfinServer, viewers, noJobs
):
    populate(jellyfinServer, {})
    job = jellyfin_import._newJob(adminUser.id, [])
    await jellyfin_import._saveJob(job)
    client = await getCacheClient()
    await client.set(jellyfin_import.LATEST_KEY, job["id"])
    await client.set(f"{jellyfin_import.ALIVE_KEY_PREFIX}{job['id']}", "1")
    body = {
        "url": BASE_URL,
        "apiKey": API_KEY,
        "mappings": [{"jellyfinUserId": "u-ben", "jellyfinUserName": "Ben", "profileId": viewers["ben"]["profileId"]}],
    }
    async with clientWith(adminUser, ["system.admin"]) as api:
        assert (await api.post("/jellyfin-import/preview", json=body)).status_code == 409
        await client.delete(f"{jellyfin_import.ALIVE_KEY_PREFIX}{job['id']}")
        latest = (await api.get("/jellyfin-import/jobs/latest")).json()
        assert latest["status"] == "interrupted"
        assert (await api.post("/jellyfin-import/preview", json=body)).status_code == 202


async def test_the_import_routes_need_the_administrator_permission(adminUser, noJobs):
    async with clientWith(adminUser, ["system.settings", "movies.view"]) as client:
        assert (await client.get("/jellyfin-import/profiles")).status_code == 403
        assert (await client.post("/jellyfin-import/users", json={"url": BASE_URL})).status_code == 403
        assert (await client.get("/jellyfin-import/jobs/latest")).status_code == 403


async def test_two_previews_or_two_imports_started_at_once_run_only_once(
    adminUser, jellyfinServer, library, viewers, noJobs, monkeypatch
):
    populate(jellyfinServer, library)
    body = {
        "url": BASE_URL,
        "apiKey": API_KEY,
        "mappings": [{"jellyfinUserId": "u-ben", "jellyfinUserName": "Ben", "profileId": viewers["ben"]["profileId"]}],
    }
    # Each launched step waits for the gate, so a step started by the first request is still
    # running when the other three arrive, however fast the fake server answers.
    gate = asyncio.Event()
    launch = jellyfin_import._launch

    async def heldUntilOpen(coroutine):
        await gate.wait()
        await coroutine

    monkeypatch.setattr(jellyfin_import, "_launch", lambda jobId, coroutine: launch(jobId, heldUntilOpen(coroutine)))
    async with clientWith(adminUser, ["system.admin"]) as client:
        previews = await asyncio.gather(*(client.post("/jellyfin-import/preview", json=body) for _ in range(4)))
        assert sorted(response.status_code for response in previews) == [202, 409, 409, 409]
        jobId = next(response.json()["id"] for response in previews if response.status_code == 202)
        gate.set()
        await waitFor(client, jobId, {"ready"})
        gate.clear()
        imports = await asyncio.gather(*(client.post(f"/jellyfin-import/jobs/{jobId}/import") for _ in range(4)))
        assert sorted(response.status_code for response in imports) == [202, 409, 409, 409]
        gate.set()
        job = await waitFor(client, jobId, {"done"})
        assert job["report"]["users"][0]["imported"]["movie"] == 1
        again = await client.post("/jellyfin-import/preview", json=body)
        assert again.status_code == 202
        await waitFor(client, again.json()["id"], {"ready", "failed"})


async def test_job_routes_answer_503_when_the_cache_is_down(noJobs, adminUser, viewers, monkeypatch):
    from redis.exceptions import ConnectionError as RedisConnectionError

    from app.core import cache

    class DownCache:
        def __getattr__(self, name):
            async def fail(*args, **kwargs):
                raise RedisConnectionError("Connection refused")

            return fail

    async def downClient():
        return DownCache()

    async def noClient():
        return None

    body = {
        "url": BASE_URL,
        "apiKey": API_KEY,
        "mappings": [{"jellyfinUserId": "u-ben", "jellyfinUserName": "Ben", "profileId": viewers["ben"]["profileId"]}],
    }
    async with clientWith(adminUser, ["system.admin"]) as client:
        for replacement in (downClient, noClient):
            monkeypatch.setattr(cache, "getCacheClient", replacement)
            assert (await client.get("/jellyfin-import/jobs/latest")).status_code == 503
            assert (await client.get("/jellyfin-import/jobs/abc")).status_code == 503
            assert (await client.post("/jellyfin-import/jobs/abc/import")).status_code == 503
            assert (await client.delete("/jellyfin-import/jobs/abc")).status_code == 503
        monkeypatch.setattr(cache, "getCacheClient", downClient)
        assert (await client.post("/jellyfin-import/preview", json=body)).status_code == 503
