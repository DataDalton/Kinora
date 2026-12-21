"""
Metadata and library requests hold no pool connection while a provider, download client or probe
answers, and take no second connection while they hold one. Each provider is replaced by a fake
that notes when it runs with a connection held, so a handler that kept its connection across the
call is recorded the same way a nested acquire is.
"""

import os

import pytest

from app.services.metadata.anilist import anilist_service
from app.services.metadata.deezer import deezer_service
from app.services.metadata.tmdb import tmdb_service
from tests.helpers.connectionNesting import recordConnectionNesting
from tests.integration.api.librarySupport import adminInGroup, insertRow, rootFolders, writeFile  # noqa: F401
from tests.integration.api.watchSupport import PLAY_ALL, VIEW_ALL, account, watchApi  # noqa: F401
from tests.integration.apiSupport import fakeClient, insertMovie, systemAdminClient  # noqa: F401

SHOW_TMDB_ID = 9810001
MOVIE_TMDB_ID = 9810002
ANILIST_ID = 9810003
IMPORT_ID = 9810004
ARTIST_DEEZER_ID = 9810005
REQUEST_TMDB_ID = 9810006
INFO_HASH = "e" * 40


@pytest.fixture
def recorder():
    with recordConnectionNesting() as recorder:
        yield recorder


def assertNothingHeld(recorder) -> None:
    assert not recorder.findings, recorder.describe()


@pytest.fixture
def providers(monkeypatch, recorder):
    """TMDB, AniList and Deezer fakes that note each call made while a connection is held."""

    async def getTv(tmdbId):
        recorder.note("providerWhileHeld", "tmdb tv")
        return {
            "id": tmdbId,
            "name": "Nesting Show",
            "first_air_date": "2020-01-01",
            "seasons": [{"season_number": 1, "episode_count": 1}],
            "credits": {"cast": [{"id": 1, "name": "Cast Member"}], "crew": []},
        }

    async def getTvSeasons(tmdbId, numbers):
        recorder.note("providerWhileHeld", "tmdb seasons")
        return {1: {"episodes": [{"episode_number": 1, "name": "Pilot", "air_date": "2020-01-01"}]}}

    async def getMovie(tmdbId):
        recorder.note("providerWhileHeld", "tmdb movie")
        return {
            "id": tmdbId,
            "title": "Nesting Movie",
            "release_date": "2020-01-01",
            "credits": {"cast": [{"id": 2, "name": "Lead"}], "crew": []},
        }

    async def getAnime(anilistId):
        recorder.note("providerWhileHeld", "anilist anime")
        return {"id": anilistId, "title": {"romaji": "Nesting Anime"}}

    async def getEpisodeSchedule(anilistId):
        recorder.note("providerWhileHeld", "anilist schedule")
        return {"episodes": 2, "airDates": {}, "status": "FINISHED"}

    async def getArtist(deezerId):
        recorder.note("providerWhileHeld", "deezer artist")
        return {"id": deezerId, "name": "Nesting Artist", "nb_album": 1, "nb_fan": 1}

    monkeypatch.setattr(tmdb_service, "get_tv", getTv)
    monkeypatch.setattr(tmdb_service, "get_tv_seasons", getTvSeasons)
    monkeypatch.setattr(tmdb_service, "get_movie", getMovie)
    monkeypatch.setattr(anilist_service, "get_anime", getAnime)
    monkeypatch.setattr(anilist_service, "getEpisodeSchedule", getEpisodeSchedule)
    monkeypatch.setattr(deezer_service, "get_artist", getArtist)


@pytest.fixture
async def cleanRows(pool):
    yield
    await pool.execute("DELETE FROM shows WHERE tmdb_id = ANY($1::int[])", [SHOW_TMDB_ID, IMPORT_ID])
    await pool.execute("DELETE FROM movies WHERE tmdb_id = ANY($1::int[])", [MOVIE_TMDB_ID, REQUEST_TMDB_ID])
    await pool.execute("DELETE FROM anime WHERE anilist_id = ANY($1::int[])", [ANILIST_ID, IMPORT_ID])
    await pool.execute("DELETE FROM artists WHERE deezer_id = $1", ARTIST_DEEZER_ID)
    await pool.execute("DELETE FROM media_requests WHERE external_id = $1", REQUEST_TMDB_ID)
    await pool.execute("DELETE FROM download_history WHERE torrent_hash = $1", INFO_HASH)
    # Validation of the fake client's files may blocklist the manual download.
    await pool.execute("DELETE FROM blocklist WHERE info_hash = $1 OR release_title LIKE 'Nesting%'", INFO_HASH)


def scanned(path, **fields):
    return {
        "title": "Nesting Import",
        "tmdb_id": IMPORT_ID,
        "anilist_id": IMPORT_ID,
        "scanned_file": {"file_path": path, "file_size": 5, **fields},
    }


async def test_a_show_import_fetches_tmdb_before_its_transaction(
    systemAdminClient, pool, rootFolders, providers, recorder, cleanRows
):
    source = writeFile(os.path.join(rootFolders["shows"]["downloads"], "Nesting.Import.S01E01.mkv"))
    response = await systemAdminClient.post(
        "/library-import/import",
        json={
            "scanned_files": [scanned(source, season=1, episode=1)],
            "media_type": "show",
            "root_folder_path": rootFolders["shows"]["root"],
        },
    )
    assert response.json()["success_count"] == 1, response.text
    assertNothingHeld(recorder)
    showId = await pool.fetchval("SELECT id FROM shows WHERE tmdb_id = $1", IMPORT_ID)
    assert await pool.fetchval(
        "SELECT has_file FROM episodes WHERE show_id = $1 AND season_number = 1 AND episode_number = 1", showId
    )
    assert await pool.fetchval("SELECT episodes_synced_at IS NOT NULL FROM shows WHERE id = $1", showId)


async def test_an_anime_import_fetches_anilist_before_its_transaction(
    systemAdminClient, pool, rootFolders, providers, recorder, cleanRows
):
    source = writeFile(os.path.join(rootFolders["anime"]["downloads"], "Nesting Import - 01.mkv"))
    response = await systemAdminClient.post(
        "/library-import/import",
        json={
            "scanned_files": [scanned(source, episode=1)],
            "media_type": "anime",
            "root_folder_path": rootFolders["anime"]["root"],
        },
    )
    assert response.json()["success_count"] == 1, response.text
    assertNothingHeld(recorder)
    animeId = await pool.fetchval("SELECT id FROM anime WHERE anilist_id = $1", IMPORT_ID)
    assert await pool.fetchval("SELECT count(*) FROM anime_episodes WHERE anime_id = $1", animeId) == 2


async def test_adding_refreshing_and_crediting_a_show_hold_nothing_over_tmdb(
    systemAdminClient, pool, rootFolders, adminInGroup, providers, recorder, cleanRows
):
    added = await systemAdminClient.post(
        "/shows/", json={"tmdb_id": SHOW_TMDB_ID, "monitored": False, "root_folder_id": rootFolders["shows"]["id"]}
    )
    assert added.status_code == 201, added.text
    showId = added.json()["id"]
    assert await pool.fetchval("SELECT count(*) FROM episodes WHERE show_id = $1", showId) == 1
    refreshed = await systemAdminClient.post(f"/shows/{showId}/refresh-metadata")
    assert refreshed.status_code == 200, refreshed.text
    credits = await systemAdminClient.get(f"/shows/{showId}/credits")
    assert credits.json()["cast"][0]["name"] == "Cast Member"
    assertNothingHeld(recorder)


async def test_adding_and_crediting_a_movie_hold_nothing_over_tmdb(
    systemAdminClient, pool, rootFolders, adminInGroup, providers, recorder, cleanRows
):
    added = await systemAdminClient.post(
        "/movies/",
        json={"tmdb_id": MOVIE_TMDB_ID, "monitored": False, "root_folder_id": rootFolders["movies"]["id"]},
    )
    assert added.status_code == 201, added.text
    movieId = added.json()["id"]
    credits = await systemAdminClient.get(f"/movies/{movieId}/credits")
    assert credits.json()["cast"][0]["name"] == "Lead"
    refreshed = await systemAdminClient.post("/bulk/movie/refresh-metadata", json={"ids": [movieId]})
    assert refreshed.json()["processed"] == 1, refreshed.text
    assertNothingHeld(recorder)


async def test_adding_an_anime_holds_nothing_over_anilist(
    systemAdminClient, pool, rootFolders, adminInGroup, providers, recorder, cleanRows
):
    added = await systemAdminClient.post(
        "/anime/",
        json={
            "anilist_id": ANILIST_ID,
            "monitored": False,
            "root_folder_id": rootFolders["anime"]["id"],
            "add_sequels": False,
        },
    )
    assert added.status_code == 201, added.text
    assert await pool.fetchval("SELECT count(*) FROM anime_episodes WHERE anime_id = $1", added.json()["id"]) == 2
    assertNothingHeld(recorder)


async def test_approving_a_request_holds_nothing_over_tmdb(
    systemAdminClient, pool, adminInGroup, providers, recorder, cleanRows
):
    requestId = await insertRow(
        pool,
        "media_requests",
        user_id=adminInGroup.id,
        media_type="movie",
        external_id=REQUEST_TMDB_ID,
        title="Nesting Request",
        status="pending",
    )
    response = await systemAdminClient.post(f"/requests/{requestId}/approve", json={})
    assert response.status_code == 200, response.text
    assert await pool.fetchval("SELECT count(*) FROM movies WHERE tmdb_id = $1", REQUEST_TMDB_ID) == 1
    assertNothingHeld(recorder)


async def test_refreshing_an_artist_holds_nothing_over_deezer(systemAdminClient, pool, providers, recorder, cleanRows):
    artistId = await insertRow(
        pool, "artists", name="Old Name", deezer_id=ARTIST_DEEZER_ID, monitored=False, has_files=False
    )
    response = await systemAdminClient.post(f"/music/artists/{artistId}/refresh-metadata")
    assert response.status_code == 200, response.text
    assert response.json()["artist"]["name"] == "Nesting Artist"
    assertNothingHeld(recorder)


async def test_the_person_page_holds_nothing_over_tmdb(pool, account, monkeypatch, recorder):
    from app.services.discovery import people

    async def fakePerson(personId):
        recorder.note("providerWhileHeld", "tmdb person")
        return {"name": "Nesting Person", "combined_credits": {"cast": [], "crew": []}}

    monkeypatch.setattr(people, "fetchTmdbPerson", fakePerson)
    async with watchApi(pool, account, VIEW_ALL + PLAY_ALL) as api:
        response = await api.get("/watch/people/tmdb/9810007")
    assert response.status_code == 200, response.text
    assert response.json()["person"]["name"] == "Nesting Person"
    assertNothingHeld(recorder)


async def test_a_manual_download_holds_nothing_while_the_client_adds_it(
    systemAdminClient, fakeClient, pool, rootFolders, monkeypatch, recorder, cleanRows
):
    movieId = await insertMovie(pool, "Nesting Download", MOVIE_TMDB_ID)
    addTorrent = fakeClient.add_torrent

    async def noteAdd(*args, **kwargs):
        recorder.note("clientWhileHeld", "add_torrent")
        return await addTorrent(*args, **kwargs)

    monkeypatch.setattr(fakeClient, "add_torrent", noteAdd)
    response = await systemAdminClient.post(
        "/search/download-release",
        json={
            "magnet_link": f"magnet:?xt=urn:btih:{INFO_HASH}&dn=Nesting.Download.2020.1080p.WEB-DL.x264-GRP",
            "media_type": "movie",
            "media_id": movieId,
            "title": "Nesting.Download.2020.1080p.WEB-DL.x264-GRP",
            "indexer": "YTS",
            "root_folder_id": rootFolders["movies"]["id"],
        },
    )
    assert response.status_code == 200, response.text
    assert await pool.fetchval("SELECT status FROM download_history WHERE torrent_hash = $1", INFO_HASH)
    assertNothingHeld(recorder)


async def test_listing_files_holds_nothing_while_a_new_file_is_probed(
    systemAdminClient, pool, rootFolders, monkeypatch, recorder, cleanRows
):
    from app.services import media_files

    path = writeFile(os.path.join(rootFolders["movies"]["root"], "Nesting Probe (2020)", "Nesting Probe (2020).mkv"))
    movieId = await insertMovie(
        pool, "Nesting Probe", MOVIE_TMDB_ID, file_path=path, has_file=True, root_folder_id=rootFolders["movies"]["id"]
    )
    probe = media_files._probe

    def noteProbe(filePath, isAudio):
        recorder.note("probeWhileHeld", os.path.basename(filePath))
        return probe(filePath, isAudio)

    monkeypatch.setattr(media_files, "_probe", noteProbe)
    try:
        response = await systemAdminClient.get(f"/files/movie/{movieId}")
        assert response.status_code == 200, response.text
        assert [entry["file_path"] for entry in response.json()["files"]] == [path]
    finally:
        await pool.execute("DELETE FROM media_files WHERE file_path = $1", path)
    assertNothingHeld(recorder)


async def test_saving_a_tmdb_key_holds_nothing_while_tmdb_checks_it(systemAdminClient, pool, monkeypatch, recorder):
    from app.core import http_client
    from app.services.metadata.tmdb import TMDB_API_KEY_SETTING

    class Answer:
        status_code = 200

    async def httpGet(url, *args, **kwargs):
        recorder.note("httpWhileHeld", "tmdb configuration")
        return Answer()

    monkeypatch.setattr(http_client, "http_get", httpGet)
    before = await pool.fetchrow("SELECT value FROM app_settings WHERE key = $1", TMDB_API_KEY_SETTING)
    try:
        response = await systemAdminClient.post("/setup/tmdb", json={"api_key": "k" * 32})
        assert response.status_code == 200, response.text
    finally:
        if before is None:
            await pool.execute("DELETE FROM app_settings WHERE key = $1", TMDB_API_KEY_SETTING)
        else:
            await pool.execute("UPDATE app_settings SET value = $2 WHERE key = $1", TMDB_API_KEY_SETTING, before[0])
    assertNothingHeld(recorder)


async def test_the_jellyfin_test_holds_nothing_while_jellyfin_answers(systemAdminClient, monkeypatch, recorder):
    from app.services import jellyfin

    async def testConnection(url, apiKey):
        recorder.note("httpWhileHeld", "jellyfin")
        return {"success": True, "serverName": "Nesting"}

    monkeypatch.setattr(jellyfin, "testConnection", testConnection)
    response = await systemAdminClient.post("/settings/jellyfin/test", json={"url": "http://jf.test", "api_key": "k"})
    assert response.status_code == 200, response.text
    assertNothingHeld(recorder)
