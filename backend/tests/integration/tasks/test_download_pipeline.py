"""The download pipeline from adding a release to importing and cleaning it up, against the session database.

qBittorrent is the in-memory fake, so no torrent of the real client is ever read or changed. Library and
download folders are temporary directories, and every row a test creates is deleted afterwards.
"""

import errno
import os
from datetime import datetime, timedelta

import pytest

from app.services import release_vocab, torrent_contents
from app.services.automation_settings import mergeAutomation
from app.services.download_clients.base import TorrentState
from app.services.indexers.base import TorrentRelease
from app.services.seeding_rules import SeedingRulesEngine
from app.tasks import download_monitor, rss_monitor
from tests.integration.apiSupport import FakeDownloadClient, fakeClient, makeTorrent, runTask  # noqa: F401
from tests.integration.tasks.test_tasks import MAGNET_HASH, db, feedRelease, installFeed, wantedMovie  # noqa: F401

HASH_A = "a1" * 20
HASH_B = "b2" * 20
HASH_C = "c3" * 20


def releaseWithHash(title, infoHash):
    return TorrentRelease(
        title=title,
        magnet=f"magnet:?xt=urn:btih:{infoHash}",
        info_hash=infoHash,
        seeders=80,
        size=2_000_000_000,
        indexer="YTS",
        **release_vocab.parseVideoTitle(title),
    )


@pytest.fixture
async def folders(pool, tmp_path):
    """A show and a movie root folder whose library and download paths are temporary directories."""
    library = tmp_path / "library"
    downloads = tmp_path / "downloads"
    library.mkdir()
    downloads.mkdir()
    ids = []
    for mediaType in ("show", "movie"):
        ids.append(
            await pool.fetchval(
                "INSERT INTO root_folders (media_type, name, root_path, download_path, is_active) "
                "VALUES ($1, $2, $3, $4, FALSE) RETURNING id",
                mediaType,
                f"Pipeline {mediaType}",
                str(library),
                str(downloads),
            )
        )
    yield {"show": ids[0], "movie": ids[1], "library": library, "downloads": downloads}
    await pool.execute("DELETE FROM root_folders WHERE id = ANY($1)", ids)


@pytest.fixture
async def show(pool):
    """A monitored show with season 1 episodes 1 to 3 and no files."""
    showId = await pool.fetchval(
        "INSERT INTO shows (title, status, monitored) VALUES ('Pipeline Show', 'downloading', true) RETURNING id"
    )
    for episode in (1, 2, 3):
        await pool.execute(
            "INSERT INTO episodes (show_id, season_number, episode_number, monitored, has_file) "
            "VALUES ($1, 1, $2, true, false)",
            showId,
            episode,
        )
    yield showId
    await pool.execute("DELETE FROM import_queue WHERE media_id = $1 AND media_type = 'show'", showId)
    await pool.execute("DELETE FROM download_history WHERE media_id = $1 AND media_type = 'show'", showId)
    await pool.execute("DELETE FROM episodes WHERE show_id = $1", showId)
    await pool.execute("DELETE FROM shows WHERE id = $1", showId)


async def _queueFile(pool, folders, showId, name, content):
    source = folders["downloads"] / "Pack" / name
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(content)
    itemId = await pool.fetchval(
        "INSERT INTO import_queue (torrent_hash, torrent_name, file_path, media_type, media_id, root_folder_id) "
        "VALUES ($1, 'Pack', $2, 'show', $3, $4) RETURNING id",
        HASH_A,
        str(source),
        showId,
        folders["show"],
    )
    return dict(await pool.fetchrow("SELECT * FROM import_queue WHERE id = $1", itemId)), source


async def test_a_manual_episode_import_records_the_episode_and_keeps_existing_files(pool, folders, show, monkeypatch):
    from app.services import import_queue

    monkeypatch.setattr(import_queue.MetadataExtractor, "extract_metadata", lambda self, path: {"quality": "1080p"})
    item, source = await _queueFile(pool, folders, show, "first.mkv", b"first")
    async with pool.acquire() as conn:
        destination = await import_queue.resolve_import_item(conn, item, show, 1, 2)
    assert os.path.samefile(destination, source)
    episode = await pool.fetchrow(
        "SELECT has_file, file_path, file_size, quality_detected FROM episodes "
        "WHERE show_id = $1 AND season_number = 1 AND episode_number = 2",
        show,
    )
    assert dict(episode) == {"has_file": True, "file_path": destination, "file_size": 5, "quality_detected": "1080p"}
    series = await pool.fetchrow("SELECT status, root_folder_id FROM shows WHERE id = $1", show)
    assert dict(series) == {"status": "completed", "root_folder_id": folders["show"]}

    # A second file for the same episode lands beside the first, which stays as it was.
    second, _ = await _queueFile(pool, folders, show, "second.mkv", b"second")
    async with pool.acquire() as conn:
        secondDestination = await import_queue.resolve_import_item(conn, second, show, 1, 2)
    assert secondDestination != destination
    with open(destination, "rb") as existing:
        assert existing.read() == b"first"


async def test_a_manual_import_for_an_episode_the_library_lacks_places_no_file(pool, folders, show, monkeypatch):
    from app.services import import_queue

    monkeypatch.setattr(import_queue.MetadataExtractor, "extract_metadata", lambda self, path: None)
    item, _ = await _queueFile(pool, folders, show, "missing.mkv", b"x")
    async with pool.acquire() as conn:
        with pytest.raises(ValueError, match="No season 1 episode 9"):
            await import_queue.resolve_import_item(conn, item, show, 1, 9)
    assert list(folders["library"].iterdir()) == []


@pytest.fixture
async def movie(pool):
    """A wanted movie without a file and with no profile."""
    movieId = await pool.fetchval(
        "INSERT INTO movies (title, tmdb_id, status, monitored, has_file) "
        "VALUES ('Pipeline Movie', 777001, 'downloading', true, false) RETURNING id"
    )
    yield movieId
    await pool.execute("DELETE FROM download_history WHERE media_id = $1 AND media_type = 'movie'", movieId)
    await pool.execute("DELETE FROM blocklist WHERE media_id = $1 AND media_type = 'movie'", movieId)
    await pool.execute("DELETE FROM notifications")
    await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


async def test_downloading_a_removed_release_again_restarts_its_tracking(pool, movie):
    from app.services.automation import search_engine

    await pool.execute(
        "INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status, progress, "
        "error_message, completed_at) VALUES ($1, 'movie', $2, 'Old', 'YTS', 'removed', 1.0, 'gone', NOW())",
        movie,
        HASH_A,
    )
    async with pool.acquire() as conn:
        await search_engine._record_download_history(
            conn, HASH_A, releaseWithHash("Pipeline.Movie.2021.1080p.WEB-DL.x264-GRP", HASH_A), movie, "movie"
        )
    row = await pool.fetchrow(
        "SELECT status, progress, error_message, completed_at FROM download_history WHERE torrent_hash = $1", HASH_A
    )
    assert dict(row) == {"status": "downloading", "progress": 0, "error_message": None, "completed_at": None}


async def test_an_active_download_keeps_its_state_when_recorded_again(pool, movie):
    from app.services.automation import search_engine

    await pool.execute(
        "INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status, progress) "
        "VALUES ($1, 'movie', $2, 'Old', 'YTS', 'processing', 1.0)",
        movie,
        HASH_A,
    )
    async with pool.acquire() as conn:
        await search_engine._record_download_history(
            conn, HASH_A, releaseWithHash("Pipeline.Movie.2021.1080p.WEB-DL.x264-GRP", HASH_A), movie, "movie"
        )
    row = await pool.fetchrow("SELECT status, progress FROM download_history WHERE torrent_hash = $1", HASH_A)
    assert dict(row) == {"status": "processing", "progress": 1.0}


def test_rss_restarts_a_removed_release_of_the_same_hash(fakeClient, wantedMovie, db, monkeypatch):
    db.execute(
        "INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status, progress, "
        "completed_at, updated_at) VALUES (%s, 'movie', %s, 'Old', 'YTS', 'removed', 1.0, NOW(), "
        "NOW() - INTERVAL '1 day')",
        (wantedMovie, MAGNET_HASH),
    )
    installFeed(monkeypatch, [feedRelease("Example.Movie.2021.1080p.WEB-DL.x264-GRP")])
    assert runTask(rss_monitor.monitor_rss_feeds)["downloaded"] == 1
    row = db.execute(
        "SELECT status, progress, completed_at FROM download_history WHERE torrent_hash = %s", (MAGNET_HASH,)
    ).fetchone()
    assert row == ("downloading", 0, None)


@pytest.mark.parametrize("status, age", [("completed", "3 days"), ("removed", "1 hour"), ("import_failed", "1 hour")])
def test_rss_does_not_repeat_a_release_the_movie_just_had(fakeClient, wantedMovie, db, monkeypatch, status, age):
    """The feed still lists a release after its download ended without a file for the movie."""
    title = "Example.Movie.2021.1080p.WEB-DL.x264-GRP"
    db.execute(
        "INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status, updated_at) "
        f"VALUES (%s, 'movie', %s, %s, 'YTS', %s, NOW() - INTERVAL '{age}')",
        (wantedMovie, HASH_B, title.lower(), status),
    )
    installFeed(monkeypatch, [feedRelease(title)])
    assert runTask(rss_monitor.monitor_rss_feeds)["downloaded"] == 0
    assert fakeClient.called("add_torrent") == []


def test_rss_leaves_the_movie_wanted_when_validation_fails(fakeClient, wantedMovie, db, monkeypatch):
    fakeClient.files[MAGNET_HASH] = [{"index": 0, "name": "Example/readme.txt", "size": 100}]
    installFeed(monkeypatch, [feedRelease("Example.Movie.2021.1080p.WEB-DL.x264-GRP")])
    assert runTask(rss_monitor.monitor_rss_feeds)["downloaded"] == 0
    assert db.execute("SELECT status FROM movies WHERE id = %s", (wantedMovie,)).fetchone()[0] == "wanted"
    status = db.execute("SELECT status FROM download_history WHERE torrent_hash = %s", (MAGNET_HASH,)).fetchone()[0]
    assert status == "validation_failed"
    db.execute("DELETE FROM blocklist WHERE info_hash = %s", (MAGNET_HASH,))


def test_rss_skips_a_movie_that_already_has_an_active_download(fakeClient, wantedMovie, db, monkeypatch):
    db.execute(
        "INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status) "
        "VALUES (%s, 'movie', %s, 'Other release', 'YTS', 'downloading')",
        (wantedMovie, HASH_B),
    )
    installFeed(monkeypatch, [feedRelease("Example.Movie.2021.1080p.WEB-DL.x264-GRP")])
    assert runTask(rss_monitor.monitor_rss_feeds)["downloaded"] == 0
    assert fakeClient.called("add_torrent") == []


@pytest.fixture
def rssShow(db):
    """A monitored show on an open 1080p profile, with S01E03 and S01E04 lacking files."""
    profileId = db.execute(
        "INSERT INTO media_profiles (name, safety_template, show_resolutions, show_indexers) "
        "VALUES ('Pipeline RSS', 'open', '{1080p}', '{}') RETURNING id"
    ).fetchone()[0]
    showId = db.execute(
        "INSERT INTO shows (title, status, monitored, media_profile_id) "
        "VALUES ('Example Show', 'continuing', true, %s) RETURNING id",
        (profileId,),
    ).fetchone()[0]
    episodeIds = {}
    for episode in (3, 4):
        episodeIds[episode] = db.execute(
            "INSERT INTO episodes (show_id, season_number, episode_number, monitored, has_file) "
            "VALUES (%s, 1, %s, true, false) RETURNING id",
            (showId, episode),
        ).fetchone()[0]
    yield showId, episodeIds
    db.execute("DELETE FROM download_history WHERE media_id = %s AND media_type = 'show'", (showId,))
    db.execute("DELETE FROM notifications")
    db.execute("DELETE FROM episodes WHERE show_id = %s", (showId,))
    db.execute("DELETE FROM shows WHERE id = %s", (showId,))
    db.execute("DELETE FROM media_profiles WHERE id = %s", (profileId,))


def test_rss_downloads_one_release_per_episode_in_a_cycle(fakeClient, rssShow, monkeypatch):
    installFeed(
        monkeypatch,
        [
            releaseWithHash("Example.Show.S01E03.1080p.WEB-DL.x264-GRP", HASH_A),
            releaseWithHash("Example.Show.S01E03.1080p.WEB-DL.x264-OTHER", HASH_B),
            releaseWithHash("Example.Show.S01E04.1080p.WEB-DL.x264-GRP", HASH_C),
        ],
    )
    assert runTask(rss_monitor.monitor_rss_feeds)["downloaded"] == 2
    added = [call[1][0] for call in fakeClient.called("add_torrent")]
    assert [HASH_A in magnet for magnet in added] == [True, False]
    assert HASH_C in added[1]


def test_rss_skips_an_episode_an_active_download_covers(fakeClient, rssShow, db, monkeypatch):
    showId, episodeIds = rssShow
    db.execute(
        "INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status, episode_ids) "
        "VALUES (%s, 'show', %s, 'Example.Show.S01E03.720p', 'YTS', 'downloading', %s)",
        (showId, HASH_C, [episodeIds[3]]),
    )
    installFeed(monkeypatch, [releaseWithHash("Example.Show.S01E03.1080p.WEB-DL.x264-GRP", HASH_A)])
    assert runTask(rss_monitor.monitor_rss_feeds)["downloaded"] == 0
    assert fakeClient.called("add_torrent") == []


@pytest.fixture
def trackedMovies(db):
    """Three movies in downloading status, each with one download row."""
    ids = []
    for index, (infoHash, age) in enumerate(((HASH_A, "1 hour"), (HASH_B, "0 minutes"), (HASH_C, "0 minutes"))):
        movieId = db.execute(
            "INSERT INTO movies (title, tmdb_id, status, monitored, has_file) "
            "VALUES (%s, %s, 'downloading', true, false) RETURNING id",
            (f"Tracked {index}", 778000 + index),
        ).fetchone()[0]
        db.execute(
            "INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status, "
            f"updated_at) VALUES (%s, 'movie', %s, 'Tracked', 'YTS', 'downloading', NOW() - INTERVAL '{age}')",
            (movieId, infoHash),
        )
        ids.append(movieId)
    yield ids
    db.execute("DELETE FROM download_history WHERE media_id = ANY(%s) AND media_type = 'movie'", (ids,))
    db.execute("DELETE FROM movies WHERE id = ANY(%s)", (ids,))
    db.execute("DELETE FROM transfer_history")


def test_the_poll_reconciles_deleted_torrents_and_releases_failed_items(fakeClient, trackedMovies, db, monkeypatch):
    monkeypatch.setattr(download_monitor.process_completed_download, "delay", lambda h: None)
    # HASH_A was deleted in the client an hour ago, HASH_B was just added and is not listed yet.
    fakeClient.torrents = {HASH_C: makeTorrent(HASH_C, "Broken", state=TorrentState.ERROR, progress=0.2)}
    assert runTask(download_monitor.check_downloads)["status"] == "success"
    rows = dict(
        db.execute(
            "SELECT torrent_hash, status FROM download_history WHERE torrent_hash = ANY(%s)",
            ([HASH_A, HASH_B, HASH_C],),
        ).fetchall()
    )
    assert rows == {HASH_A: "removed", HASH_B: "downloading", HASH_C: "failed"}
    statuses = [
        db.execute("SELECT status FROM movies WHERE id = %s", (movieId,)).fetchone()[0] for movieId in trackedMovies
    ]
    assert statuses == ["wanted", "downloading", "wanted"]


def test_a_torrent_still_checking_its_files_is_not_claimed(fakeClient, trackedMovies, db, monkeypatch):
    dispatched = []
    monkeypatch.setattr(download_monitor.process_completed_download, "delay", lambda h: dispatched.append(h))
    fakeClient.torrents = {
        HASH_B: makeTorrent(HASH_B, "Moving", state=TorrentState.CHECKING, progress=1.0),
        HASH_C: makeTorrent(HASH_C, "Done", state=TorrentState.PAUSED, progress=1.0),
    }
    runTask(download_monitor.check_downloads)
    assert dispatched == [HASH_C]
    assert db.execute("SELECT status FROM download_history WHERE torrent_hash = %s", (HASH_B,)).fetchone()[0] == (
        "downloading"
    )


def test_an_import_whose_torrent_left_the_client_releases_the_item(fakeClient, trackedMovies, db):
    db.execute("UPDATE download_history SET status = 'processing' WHERE torrent_hash = %s", (HASH_B,))
    result = runTask(download_monitor.process_completed_download, HASH_B)
    assert result["status"] == "failed"
    assert db.execute("SELECT status FROM movies WHERE id = %s", (trackedMovies[1],)).fetchone()[0] == "wanted"


@pytest.fixture
async def importingMovie(pool, folders):
    """A movie on a profile without hardlinks, with a processing download of one video in the download folder."""
    profileId = await pool.fetchval(
        "INSERT INTO media_profiles (name, use_hardlinks) VALUES ('Pipeline copies', FALSE) RETURNING id"
    )
    movieId = await pool.fetchval(
        "INSERT INTO movies (title, tmdb_id, status, monitored, has_file, media_profile_id, release_date) "
        "VALUES ('Copied Movie', 777002, 'downloading', true, false, $1, '2021-05-01') RETURNING id",
        profileId,
    )
    await pool.execute(
        "INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status, "
        "root_folder_id) VALUES ($1, 'movie', $2, 'Copied.Movie.2021.1080p', 'YTS', 'processing', $3)",
        movieId,
        HASH_A,
        folders["movie"],
    )
    source = folders["downloads"] / "Copied.Movie.2021.1080p" / "movie.mkv"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"video")
    client = FakeDownloadClient(
        torrents=[makeTorrent(HASH_A, "Copied.Movie.2021.1080p", save_path=str(folders["downloads"]))],
        files={HASH_A: [{"index": 0, "name": "Copied.Movie.2021.1080p/movie.mkv", "size": 5}]},
    )
    yield {"movie": movieId, "source": source, "client": client}
    from app.core.cache import cacheDelete

    await cacheDelete(download_monitor._importAttemptKey(HASH_A))
    await pool.execute("DELETE FROM media_files WHERE media_id = $1", movieId)
    await pool.execute("DELETE FROM download_history WHERE torrent_hash = $1", HASH_A)
    await pool.execute("DELETE FROM notifications")
    await pool.execute("DELETE FROM movies WHERE id = $1", movieId)
    await pool.execute("DELETE FROM media_profiles WHERE id = $1", profileId)


@pytest.fixture
def quietImport(monkeypatch):
    """ffprobe, artwork and the follow-up tasks of an import replaced with fixed results."""
    from app.tasks import subtitle_search, transcoding

    async def noArtwork(*args, **kwargs):
        return None

    monkeypatch.setattr(
        download_monitor.MetadataExtractor,
        "extract_metadata",
        lambda self, path: {"video": {"codec": "h264"}, "quality": "1080p"},
    )
    monkeypatch.setattr(download_monitor.artwork, "write_video_artwork", noArtwork)
    monkeypatch.setattr(subtitle_search.search_subtitles, "delay", lambda *args: None)
    monkeypatch.setattr(transcoding.check_and_apply_transcoding_rules, "delay", lambda *args: None)


async def _runImport(pool, importingMovie):
    client = importingMovie["client"]
    async with pool.acquire() as conn:
        record = dict(await conn.fetchrow("SELECT * FROM download_history WHERE torrent_hash = $1", HASH_A))
        await download_monitor.handle_completed_download(conn, record, await client.get_torrent(HASH_A), client)
    return await pool.fetchrow("SELECT status, error_message FROM download_history WHERE torrent_hash = $1", HASH_A)


async def test_a_profile_without_hardlinks_copies_the_file(pool, importingMovie, quietImport):
    row = await _runImport(pool, importingMovie)
    assert row["status"] == "completed"
    path = await pool.fetchval("SELECT file_path FROM movies WHERE id = $1", importingMovie["movie"])
    assert not os.path.samefile(path, importingMovie["source"])
    with open(path, "rb") as copied:
        assert copied.read() == b"video"


async def test_an_import_error_that_repeats_fails_the_import_with_the_error(
    pool, importingMovie, quietImport, monkeypatch
):
    def broken(*args, **kwargs):
        raise ValueError("bad naming format")

    monkeypatch.setattr(download_monitor.naming_tokens, "render", broken)
    row = await _runImport(pool, importingMovie)
    assert row["status"] == "import_failed"
    assert "bad naming format" in row["error_message"]
    assert await pool.fetchval("SELECT status FROM movies WHERE id = $1", importingMovie["movie"]) == "wanted"


async def test_a_transient_import_error_retries_a_bounded_number_of_times(
    pool, importingMovie, quietImport, monkeypatch
):
    def diskFull(self, *args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(download_monitor.FileManager, "link_into_library", diskFull)
    for attempt in range(1, download_monitor.MAX_IMPORT_ATTEMPTS):
        row = await _runImport(pool, importingMovie)
        assert row["status"] == "processing"
        assert row["error_message"].startswith(f"Import attempt {attempt} failed with OSError")
    row = await _runImport(pool, importingMovie)
    assert row["status"] == "import_failed"
    assert "No space left on device" in row["error_message"]


async def test_a_transient_import_error_with_the_cache_down_fails_after_the_retry_window(
    pool, importingMovie, quietImport, monkeypatch
):
    async def noCache():
        return None

    def diskFull(self, *args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(download_monitor, "getCacheClient", noCache)
    monkeypatch.setattr(download_monitor.FileManager, "link_into_library", diskFull)
    for _attempt in range(2):
        row = await _runImport(pool, importingMovie)
        assert row["status"] == "processing"
        assert row["error_message"].startswith("Import failed with OSError")
    firstFailure = await pool.fetchval(
        "SELECT import_retry_started_at FROM download_history WHERE torrent_hash = $1", HASH_A
    )
    assert firstFailure is not None
    # A download that is still retrying has not completed.
    assert await pool.fetchval("SELECT completed_at FROM download_history WHERE torrent_hash = $1", HASH_A) is None
    await pool.execute(
        "UPDATE download_history SET import_retry_started_at = import_retry_started_at - $2::interval - INTERVAL '1 minute' "
        "WHERE torrent_hash = $1",
        HASH_A,
        download_monitor.IMPORT_RETRY_WINDOW,
    )
    row = await _runImport(pool, importingMovie)
    assert row["status"] == "import_failed"
    assert "No space left on device" in row["error_message"]
    assert (
        await pool.fetchval("SELECT import_retry_started_at FROM download_history WHERE torrent_hash = $1", HASH_A)
        is None
    )


async def test_files_not_on_disk_yet_send_the_download_back_to_the_poll(pool, importingMovie, quietImport):
    importingMovie["source"].unlink()
    row = await _runImport(pool, importingMovie)
    assert row["status"] == "downloading"
    assert "not on disk yet" in row["error_message"]


def _listMissingSubtitle(importingMovie):
    """Add a subtitle to the torrent's file list that is not on disk, as after a user deleted it."""
    importingMovie["client"].files[HASH_A].append(
        {"index": 1, "name": "Copied.Movie.2021.1080p/movie.en.srt", "size": 3}
    )


async def _backToImporting(pool):
    await pool.execute("UPDATE download_history SET status = 'processing' WHERE torrent_hash = $1", HASH_A)


async def test_a_missing_file_waits_while_the_attempt_budget_lasts_then_imports_the_rest(
    pool, importingMovie, quietImport
):
    _listMissingSubtitle(importingMovie)
    for _attempt in range(1, download_monitor.MAX_IMPORT_ATTEMPTS):
        row = await _runImport(pool, importingMovie)
        assert row["status"] == "downloading"
        assert "not on disk yet" in row["error_message"]
        await _backToImporting(pool)
    row = await _runImport(pool, importingMovie)
    assert row["status"] == "completed"
    assert "movie.en.srt" in row["error_message"]
    assert await pool.fetchval("SELECT has_file FROM movies WHERE id = $1", importingMovie["movie"]) is True
    notification = await pool.fetchrow(
        "SELECT message FROM notifications WHERE type = $1", download_monitor.IMPORT_MISSING_FILES_NOTIFICATION
    )
    assert notification and "movie.en.srt" in notification["message"]


async def test_a_missing_file_with_the_cache_down_imports_the_present_files_at_once(
    pool, importingMovie, quietImport, monkeypatch
):
    async def noCache():
        return None

    monkeypatch.setattr(download_monitor, "getCacheClient", noCache)
    _listMissingSubtitle(importingMovie)
    row = await _runImport(pool, importingMovie)
    assert row["status"] == "completed"
    assert "movie.en.srt" in row["error_message"]


async def test_no_file_on_disk_after_the_budget_fails_the_import(pool, importingMovie, quietImport, monkeypatch):
    async def noCache():
        return None

    monkeypatch.setattr(download_monitor, "getCacheClient", noCache)
    importingMovie["source"].unlink()
    row = await _runImport(pool, importingMovie)
    assert row["status"] == "import_failed"
    assert "none of the torrent's files are on disk" in row["error_message"]


def _complete(infoHash, **fields):
    values = dict(state=TorrentState.SEEDING, progress=1.0, ratio=5.0, ratio_limit=1.0, num_complete=0)
    values.update(fields)
    return makeTorrent(infoHash, "Seeding", **values)


async def _evaluate(conn, client, torrent, automation, ruleState=None):
    engine = SeedingRulesEngine()
    history = await engine._load_history(conn, [torrent.hash])
    actions = {"paused": 0, "resumed": 0, "cleaned": 0, "recovered": 0}
    now = datetime.now()
    await engine._evaluate(
        conn,
        client,
        torrent,
        history.get(torrent.hash),
        automation,
        {},
        {torrent.hash: ruleState or {}},
        now,
        now.hour,
        now.weekday(),
        False,
        actions,
    )
    return actions


@pytest.mark.parametrize(
    "status, pendingImport, cleaned",
    [
        ("completed", False, True),
        ("downloading", False, False),
        ("import_failed", False, False),
        ("completed", True, False),
    ],
)
async def test_cleanup_deletes_only_imported_torrents(pool, movie, status, pendingImport, cleaned):
    await pool.execute(
        "INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status) "
        "VALUES ($1, 'movie', $2, 'Seeding', 'YTS', $3)",
        movie,
        HASH_A,
        status,
    )
    if pendingImport:
        await pool.execute(
            "INSERT INTO import_queue (torrent_hash, file_path, media_type, media_id) VALUES ($1, '/x.mkv', 'movie', $2)",
            HASH_A,
            movie,
        )
    client = FakeDownloadClient()
    automation = mergeAutomation({"seed_then_cleanup_enabled": True})
    try:
        async with pool.acquire() as conn:
            actions = await _evaluate(conn, client, _complete(HASH_A), automation)
    finally:
        await pool.execute("DELETE FROM import_queue WHERE torrent_hash = $1", HASH_A)
    assert (actions["cleaned"] == 1) is cleaned
    assert bool(client.called("delete_torrent")) is cleaned


async def test_cleanup_and_recovery_never_touch_torrents_kinora_did_not_add(pool):
    client = FakeDownloadClient()
    automation = mergeAutomation({"seed_then_cleanup_enabled": True, "auto_recovery_enabled": True})
    stalledSince = {"stalled_since": datetime.now() - timedelta(days=1)}
    async with pool.acquire() as conn:
        await _evaluate(conn, client, _complete(HASH_B), automation)
        stalled = makeTorrent(HASH_B, "User torrent", progress=0.1, num_complete=0, download_speed=0)
        await _evaluate(conn, client, stalled, automation, stalledSince)
    assert client.called("delete_torrent") == []


async def test_recovering_a_stalled_upgrade_keeps_the_movie_completed(pool, movie):
    await pool.execute("UPDATE movies SET has_file = TRUE WHERE id = $1", movie)
    await pool.execute(
        "INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status, "
        "download_mode) VALUES ($1, 'movie', $2, 'Stalled upgrade', 'YTS', 'downloading', 'upgrade')",
        movie,
        HASH_A,
    )
    client = FakeDownloadClient()
    automation = mergeAutomation({"auto_recovery_enabled": True})
    stalled = makeTorrent(HASH_A, "Stalled upgrade", progress=0.1, num_complete=0, download_speed=0)
    async with pool.acquire() as conn:
        actions = await _evaluate(
            conn, client, stalled, automation, {"stalled_since": datetime.now() - timedelta(days=1)}
        )
    assert actions["recovered"] == 1
    assert await pool.fetchval("SELECT status FROM movies WHERE id = $1", movie) == "completed"
    assert await pool.fetchval("SELECT status FROM download_history WHERE torrent_hash = $1", HASH_A) == "failed"


async def test_a_second_seeding_pass_waits_for_the_first(pool):
    from app.core.cache import getCacheClient
    from app.tasks import seeding_monitor
    from app.tasks.celery_app import acquirePassLock, releasePassLock

    cache = await getCacheClient()
    token = await acquirePassLock(cache, seeding_monitor.LOCK_KEY, 60)
    assert token is not None
    try:
        assert await seeding_monitor._runLocked() == {"status": "skipped", "reason": "another pass is running"}
    finally:
        await releasePassLock(cache, seeding_monitor.LOCK_KEY, token)


async def test_the_validation_monitor_skips_a_torrent_the_immediate_check_holds(fakeClient):
    from app.services import torrent_validator
    from app.tasks import validation_monitor

    fakeClient.torrents = {HASH_C: makeTorrent(HASH_C, "Validating", state=TorrentState.PAUSED, tags=["validating"])}
    fakeClient.files[HASH_C] = [{"index": 0, "name": "Movie/movie.mkv", "size": 900}]
    claim = await torrent_validator.claimValidation(HASH_C, 60)
    assert claim is not None and claim[1] is not None
    try:
        report = await torrent_validator.validate_and_resume_torrent(HASH_C, fakeClient, None, "movie")
        assert report.result == torrent_validator.ValidationResult.PENDING
        result = await validation_monitor.async_check_validating_torrents()
        assert (result["validated"], result["failed"]) == (0, 0)
        assert fakeClient.called("remove_tags") == []
    finally:
        await torrent_validator.releaseValidation(HASH_C, claim)
    result = await validation_monitor.async_check_validating_torrents()
    assert result["validated"] == 1


async def test_the_client_follows_changes_to_its_settings_row(pool, monkeypatch):
    from app.core.security import encrypt_value
    from app.services.download_clients import qbittorrent

    monkeypatch.setattr(qbittorrent, "qbittorrent_client", None)
    clientId = await pool.fetchval(
        "INSERT INTO download_clients (name, client_type, host, port, username, encrypted_password, use_ssl, "
        "is_enabled, is_default, test_status) VALUES ('pipeline', 'qbittorrent', 'qb-one.invalid', 8080, 'admin', $1, "
        "FALSE, TRUE, TRUE, 'untested') RETURNING id",
        encrypt_value("secret"),
    )
    try:
        first = await qbittorrent.get_qbittorrent_client()
        assert (first.host, first.port) == ("qb-one.invalid", 8080)
        assert await qbittorrent.get_qbittorrent_client() is first
        await pool.execute("UPDATE download_clients SET port = 9090, updated_at = NOW() WHERE id = $1", clientId)
        second = await qbittorrent.get_qbittorrent_client()
        assert second is not first and second.port == 9090
        await pool.execute("UPDATE download_clients SET is_enabled = FALSE WHERE id = $1", clientId)
        assert await qbittorrent.get_qbittorrent_client() is None
    finally:
        await pool.execute("DELETE FROM download_clients WHERE id = $1", clientId)


async def _retryStartedAt(pool, infoHash):
    return await pool.fetchval(
        "SELECT import_retry_started_at FROM download_history WHERE torrent_hash = $1", infoHash
    )


async def test_cleanup_clears_the_import_retry_window(pool, movie):
    await pool.execute(
        "INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status, "
        "import_retry_started_at) VALUES ($1, 'movie', $2, 'Seeding', 'YTS', 'completed', NOW())",
        movie,
        HASH_A,
    )
    client = FakeDownloadClient()
    automation = mergeAutomation({"seed_then_cleanup_enabled": True})
    async with pool.acquire() as conn:
        actions = await _evaluate(conn, client, _complete(HASH_A), automation)
    assert actions["cleaned"] == 1
    assert await _retryStartedAt(pool, HASH_A) is None


async def test_stall_recovery_clears_the_import_retry_window(pool, movie):
    await pool.execute(
        "INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status, "
        "import_retry_started_at) VALUES ($1, 'movie', $2, 'Stalled', 'YTS', 'downloading', NOW())",
        movie,
        HASH_A,
    )
    client = FakeDownloadClient()
    automation = mergeAutomation({"auto_recovery_enabled": True})
    stalled = makeTorrent(HASH_A, "Stalled", progress=0.1, num_complete=0, download_speed=0)
    async with pool.acquire() as conn:
        actions = await _evaluate(
            conn, client, stalled, automation, {"stalled_since": datetime.now() - timedelta(days=1)}
        )
    assert actions["recovered"] == 1
    assert await _retryStartedAt(pool, HASH_A) is None


async def test_a_validation_failure_clears_the_import_retry_window(pool, movie):
    from app.services import torrent_validator
    from app.services.torrent_validator import ValidationReport, ValidationResult

    await pool.execute(
        "INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status, "
        "import_retry_started_at) VALUES ($1, 'movie', $2, 'Bad', 'YTS', 'downloading', NOW())",
        movie,
        HASH_C,
    )
    report = ValidationReport(ValidationResult.FAILED_FORBIDDEN, [], [], ["setup.exe"], 1, 0, 0, "Forbidden file")
    try:
        await torrent_validator._record_validation_failure(HASH_C, "delete", report, "movie")
        assert (
            await pool.fetchval("SELECT status FROM download_history WHERE torrent_hash = $1", HASH_C)
            == "validation_failed"
        )
        assert await _retryStartedAt(pool, HASH_C) is None
    finally:
        await pool.execute("DELETE FROM blocklist WHERE info_hash = $1", HASH_C)
