"""Background tasks hold no pool connection while they wait on outside work.

Each test replaces the outside call a task makes, such as an indexer search, a TMDB read, a download
client call or an ffmpeg run, with outsideWork, which runs a query of its own on the pool. The task
runs under recordConnectionNesting, so a task that still held its connection during the call shows
a nested acquire.
"""

import time

import pytest

from app.core.webtransport import webtransport_manager
from app.db import get_pool
from app.services import movie_series
from app.services.automation.search_engine import search_engine
from app.services.metadata.tmdb import tmdb_service
from app.tasks import download_monitor, manual_search, metadata_refresh, night_prep
from app.tasks import movie_series as movieSeriesTask
from tests.helpers.connectionNesting import recordConnectionNesting
from tests.integration.apiSupport import FakeDownloadClient, makeTorrent
from tests.integration.tasks.test_download_pipeline import HASH_A, folders, importingMovie, quietImport  # noqa: F401

COLLECTION = 9940001
OWNED = 9940011
MISSING = 9940012
POLLED_HASH = "e5" * 20


async def outsideWork() -> None:
    """Stands in for a call to another service. It takes a pool connection of its own."""
    await (await get_pool()).fetchval("SELECT 1")


@pytest.fixture
async def wantedMovie(pool):
    profileId = await pool.fetchval("INSERT INTO media_profiles (name) VALUES ('Nesting search') RETURNING id")
    movieId = await pool.fetchval(
        "INSERT INTO movies (title, tmdb_id, status, monitored, has_file, media_profile_id, release_date) "
        "VALUES ('Nesting Movie', 778001, 'wanted', TRUE, FALSE, $1, '2019-04-01') RETURNING id",
        profileId,
    )
    yield movieId
    await pool.execute("DELETE FROM download_history WHERE media_type = 'movie' AND media_id = $1", movieId)
    await pool.execute("DELETE FROM movies WHERE id = $1", movieId)
    await pool.execute("DELETE FROM media_profiles WHERE id = $1", profileId)


async def test_a_manual_search_holds_no_connection_while_indexers_are_searched(pool, wantedMovie, monkeypatch):
    searched = []

    async def searchAndDownload(**kwargs):
        await kwargs["history_conn"].fetchval("SELECT 1")
        await outsideWork()
        searched.append(kwargs["history_media_id"])
        return None

    monkeypatch.setattr(search_engine, "search_and_download", searchAndDownload)
    with recordConnectionNesting() as recorder:
        result = await manual_search.async_search_media_item("movie", wantedMovie)
    assert searched == [wantedMovie]
    assert result["status"] == "success"
    assert recorder.findings == [], recorder.describe()


async def test_the_download_poll_holds_no_connection_while_progress_is_sent(pool, wantedMovie, monkeypatch):
    await pool.execute(
        "INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status) "
        "VALUES ($1, 'movie', $2, 'Polled.Movie.2019.1080p', 'YTS', 'downloading')",
        wantedMovie,
        POLLED_HASH,
    )
    client = FakeDownloadClient(torrents=[makeTorrent(POLLED_HASH, "Polled.Movie.2019.1080p")])
    sent = []

    async def currentClient():
        return client

    async def sendUpdate(target, infoHash, progress, speed):
        await outsideWork()
        sent.append(infoHash)

    monkeypatch.setattr(download_monitor, "get_qbittorrent_client", currentClient)
    monkeypatch.setattr(webtransport_manager, "send_download_update", sendUpdate)
    with recordConnectionNesting() as recorder:
        result = await download_monitor.async_check_downloads()
    assert result["status"] == "success"
    assert POLLED_HASH in sent
    assert recorder.findings == [], recorder.describe()


async def test_an_import_holds_no_connection_while_its_files_are_placed(
    pool, importingMovie, quietImport, monkeypatch  # noqa: F811
):
    artworkCalls = []

    async def writeArtwork(*args, **kwargs):
        await outsideWork()
        artworkCalls.append(args)

    async def currentClient():
        return importingMovie["client"]

    monkeypatch.setattr(download_monitor.artwork, "write_video_artwork", writeArtwork)
    monkeypatch.setattr(download_monitor, "get_qbittorrent_client", currentClient)
    with recordConnectionNesting() as recorder:
        result = await download_monitor.async_process_completed_download(HASH_A)
    assert result["status"] == "ok"
    assert artworkCalls
    row = await pool.fetchrow("SELECT status FROM download_history WHERE torrent_hash = $1", HASH_A)
    assert row["status"] == "completed"
    assert await pool.fetchval("SELECT has_file FROM movies WHERE id = $1", importingMovie["movie"])
    assert recorder.findings == [], recorder.describe()


@pytest.fixture
async def ownedSeriesMovie(pool):
    await pool.execute(
        "INSERT INTO movies (title, tmdb_id, status, monitored, has_file, collection_id, collection_name, release_date) "
        "VALUES ('Nesting Part', $1, 'downloaded', FALSE, TRUE, $2, 'Nesting Collection', '2020-05-01')",
        OWNED,
        COLLECTION,
    )
    await movie_series.trackSeries(pool)
    yield
    await pool.execute(
        "DELETE FROM movies WHERE collection_id = $1 OR tmdb_id = ANY($2::int[])", COLLECTION, [OWNED, MISSING]
    )
    await pool.execute("DELETE FROM movie_series WHERE tmdb_collection_id = $1", COLLECTION)


async def test_a_movie_series_sync_holds_no_connection_while_tmdb_is_read(pool, ownedSeriesMovie, monkeypatch):
    async def collection(collectionId):
        await outsideWork()
        parts = [OWNED, MISSING] if collectionId == COLLECTION else []
        return {"id": collectionId, "name": "Nesting Collection", "parts": [{"id": part} for part in parts]}

    async def movie(tmdbId):
        await outsideWork()
        return {"id": tmdbId, "title": f"Part {tmdbId}", "release_date": "2022-05-01"}

    monkeypatch.setattr(tmdb_service, "get_movie_collection", collection)
    monkeypatch.setattr(tmdb_service, "get_movie", movie)
    with recordConnectionNesting() as recorder:
        result = await movieSeriesTask.syncMovieSeries(batchSize=50, budgetSeconds=60, pauseSeconds=0)
    assert result["series_failed"] == 0
    assert await pool.fetchval("SELECT COUNT(*) FROM movies WHERE tmdb_id = $1", MISSING) == 1
    assert recorder.findings == [], recorder.describe()


async def test_a_failed_tmdb_read_adds_no_movie_of_the_series(pool, ownedSeriesMovie, monkeypatch):
    async def collection(collectionId):
        parts = [OWNED, MISSING] if collectionId == COLLECTION else []
        return {"id": collectionId, "name": "Nesting Collection", "parts": [{"id": part} for part in parts]}

    async def movie(tmdbId):
        raise RuntimeError("TMDB is unreachable")

    monkeypatch.setattr(tmdb_service, "get_movie_collection", collection)
    monkeypatch.setattr(tmdb_service, "get_movie", movie)
    with pytest.raises(RuntimeError):
        await movie_series.syncSeries(pool, COLLECTION)
    assert await pool.fetchval("SELECT COUNT(*) FROM movies WHERE tmdb_id = $1", MISSING) == 0


async def test_measuring_a_title_holds_no_connection_while_ffmpeg_runs(pool, monkeypatch):
    row = {"id": -1, "file_path": "/nowhere/title.mkv", "duration_seconds": 60, "streams": [], "file_size": 1}
    saved = []

    async def unmeasured(db, limit):
        return [row]

    async def measureBitrate(*args):
        await outsideWork()
        return 5_000_000

    async def saveFactor(db, fileId, size, factor, bitrate):
        await db.fetchval("SELECT 1")
        saved.append(fileId)

    monkeypatch.setattr(night_prep.store, "unmeasured", unmeasured)
    monkeypatch.setattr(night_prep.measure, "measureBitrate", measureBitrate)
    monkeypatch.setattr(night_prep.store, "saveFactor", saveFactor)
    with recordConnectionNesting() as recorder:
        measured = await night_prep.measureTitles(await get_pool(), None, time.monotonic() + 60)
    assert measured == 1
    assert saved == [-1]
    assert recorder.findings == [], recorder.describe()


async def test_recomputing_release_dates_holds_no_connection_while_tmdb_is_read(pool, wantedMovie, monkeypatch):
    read = []

    async def releaseRegion():
        return "US"

    async def movie(tmdbId):
        await outsideWork()
        read.append(tmdbId)
        return {}

    monkeypatch.setattr(tmdb_service, "getReleaseRegion", releaseRegion)
    monkeypatch.setattr(tmdb_service, "get_movie", movie)
    with recordConnectionNesting() as recorder:
        await metadata_refresh.asyncRecomputeReleaseDates()
    assert 778001 in read
    assert recorder.findings == [], recorder.describe()
