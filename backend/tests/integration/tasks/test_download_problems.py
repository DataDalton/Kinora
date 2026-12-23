"""Failed, stalled and misnamed downloads, and full or broken folders, each told once and followed by another release."""

import errno
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app.services import failed_downloads, hash_blocklist, notifications, storage_notices
from app.services.automation_settings import mergeAutomation
from app.services.download_clients.base import TorrentState
from app.services.media_profile import MediaProfile, media_profile_service
from app.tasks import download_monitor, rss_monitor, validation_monitor
from tests.integration.api.librarySupport import insertRow
from tests.integration.apiSupport import FakeDownloadClient, fakeClient, makeTorrent, runTask  # noqa: F401
from tests.integration.tasks.test_download_pipeline import (  # noqa: F401
    HASH_A,
    HASH_B,
    HASH_C,
    _evaluate,
    _runImport,
    folders,
    importingMovie,
    movie,
    quietImport,
    releaseWithHash,
    rssShow,
    show,
)
from tests.integration.tasks.test_tasks import db, installFeed  # noqa: F401

RELEASE = "Copied.Movie.2021.1080p"


@pytest.fixture(autouse=True)
async def cleanProblems(pool):
    yield
    await pool.execute("DELETE FROM raised_conditions")
    await pool.execute("DELETE FROM notifications")
    await pool.execute("DELETE FROM blocklist")
    await pool.execute("DELETE FROM import_queue")


async def notices(pool, prefix):
    rows = await pool.fetch("SELECT title, message FROM notifications WHERE starts_with(type, $1) ORDER BY id", prefix)
    return [dict(row) for row in rows]


# Failed downloads and imports


async def test_a_failed_import_is_told_once_and_its_release_is_not_chosen_again(
    pool, importingMovie, quietImport, monkeypatch  # noqa: F811
):
    def broken(*args, **kwargs):
        raise ValueError("bad naming format")

    monkeypatch.setattr(download_monitor.naming_tokens, "render", broken)
    movieId = importingMovie["movie"]
    await pool.execute("UPDATE movies SET last_search_at = NULL, search_attempts = 0 WHERE id = $1", movieId)
    assert (await _runImport(pool, importingMovie))["status"] == "import_failed"
    told = await notices(pool, notifications.DOWNLOAD_FAILED_PREFIX)
    assert [entry["title"] for entry in told] == ["Could not import Copied Movie"]
    # The release is not to blame, so the movie waits instead of failing the same way at once.
    row = await pool.fetchrow("SELECT last_search_at, search_attempts FROM movies WHERE id = $1", movieId)
    assert row["last_search_at"] is not None and row["search_attempts"] == failed_downloads.BLAMELESS_ATTEMPTS

    # Another release that fails the same way is not told again until an import works.
    download = {
        "media_type": "movie",
        "media_id": movieId,
        "torrent_title": "Copied.Movie.720p",
        "torrent_hash": HASH_B,
    }
    await failed_downloads.downloadFailed(pool, download, "bad naming format", releaseAtFault=False)
    assert len(await notices(pool, notifications.DOWNLOAD_FAILED_PREFIX)) == 1
    monkeypatch.undo()


async def test_an_import_that_works_ends_the_problem_of_its_item(pool, importingMovie, quietImport):  # noqa: F811
    movieId = importingMovie["movie"]
    download = {"media_type": "movie", "media_id": movieId, "torrent_title": RELEASE, "torrent_hash": HASH_B}
    await failed_downloads.downloadFailed(pool, download, "the disk is full", releaseAtFault=False)
    assert await pool.fetchval("SELECT count(*) FROM raised_conditions") == 1
    assert (await _runImport(pool, importingMovie))["status"] == "completed"
    assert await pool.fetchval("SELECT count(*) FROM raised_conditions") == 0


async def test_a_release_at_fault_is_blocklisted_for_its_item_alone(pool, movie):  # noqa: F811
    download = {"media_type": "movie", "media_id": movie, "torrent_title": RELEASE, "torrent_hash": HASH_A}
    await pool.execute("UPDATE movies SET last_search_at = NOW() WHERE id = $1", movie)
    for _attempt in range(2):
        await failed_downloads.downloadFailed(pool, download, "the download client reported an error")
    assert await pool.fetchval("SELECT last_search_at FROM movies WHERE id = $1", movie) is None
    assert await pool.fetchval("SELECT count(*) FROM blocklist") == 1
    assert len(await notices(pool, notifications.DOWNLOAD_FAILED_PREFIX)) == 1
    assert await hash_blocklist.isTitleBlocked(pool, RELEASE.lower(), "movie", movie)
    assert not await hash_blocklist.isTitleBlocked(pool, RELEASE, "movie", movie + 1)
    assert await hash_blocklist.isHashBlocked(pool, HASH_A, "movie", movie)


async def test_a_full_disk_is_not_blamed_on_the_release(pool, importingMovie, quietImport, monkeypatch):  # noqa: F811
    def diskFull(self, *args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(download_monitor.FileManager, "link_into_library", diskFull)
    for _attempt in range(download_monitor.MAX_IMPORT_ATTEMPTS):
        row = await _runImport(pool, importingMovie)
    assert row["status"] == "import_failed"
    assert await pool.fetchval("SELECT count(*) FROM blocklist") == 0
    assert len(await notices(pool, notifications.DOWNLOAD_FAILED_PREFIX)) == 1


async def test_a_file_of_another_title_waits_in_the_import_queue(
    pool, importingMovie, folders, quietImport  # noqa: F811
):
    """The torrent of one movie held another, which would have taken the wanted movie's place."""
    name = "Other.Film.1994.1080p.WEB"
    client = importingMovie["client"]
    source = folders["downloads"] / name / f"{name}.mkv"
    source.parent.mkdir()
    source.write_bytes(b"video")
    client.torrents[HASH_A] = makeTorrent(HASH_A, name, save_path=str(folders["downloads"]))
    client.files[HASH_A] = [{"index": 0, "name": f"{name}/{name}.mkv", "size": 5}]
    row = await _runImport(pool, importingMovie)
    assert row["status"] == "import_failed", row["error_message"]
    queued = await pool.fetchrow("SELECT * FROM import_queue WHERE torrent_hash = $1", HASH_A)
    assert queued["file_path"] == str(source) and queued["status"] == "pending" and queued["error_message"]
    assert await pool.fetchval("SELECT has_file FROM movies WHERE id = $1", importingMovie["movie"]) is False
    assert source.exists()


async def test_a_release_picked_by_hand_imports_under_any_name(
    pool, importingMovie, folders, quietImport  # noqa: F811
):
    name = "Other.Film.1994.1080p.WEB"
    client = importingMovie["client"]
    source = folders["downloads"] / name / f"{name}.mkv"
    source.parent.mkdir()
    source.write_bytes(b"video")
    client.torrents[HASH_A] = makeTorrent(HASH_A, name, save_path=str(folders["downloads"]))
    client.files[HASH_A] = [{"index": 0, "name": f"{name}/{name}.mkv", "size": 5}]
    await pool.execute("UPDATE download_history SET download_mode = 'manual' WHERE torrent_hash = $1", HASH_A)
    assert (await _runImport(pool, importingMovie))["status"] == "completed"
    assert await pool.fetchval("SELECT has_file FROM movies WHERE id = $1", importingMovie["movie"]) is True


# Stalls and magnets without a file list


async def test_a_stall_is_told_once_until_it_moves_again(pool, movie):  # noqa: F811
    await insertRow(
        pool, "download_history", media_id=movie, media_type="movie", torrent_hash=HASH_A, torrent_title=RELEASE,
        indexer="YTS", status="downloading",
    )  # fmt: skip
    client = FakeDownloadClient()
    automation = mergeAutomation({"auto_recovery_enabled": False})
    stuck = makeTorrent(HASH_A, RELEASE, progress=0.4, num_complete=0, download_speed=0)
    moving = makeTorrent(HASH_A, RELEASE, progress=0.5, num_complete=2, download_speed=5000)
    since = {"stalled_since": datetime.now() - timedelta(days=2)}
    async with pool.acquire() as conn:
        for _cycle in range(3):
            await _evaluate(conn, client, stuck, automation, since)
        assert len(await notices(pool, notifications.DOWNLOAD_STALLED_PREFIX)) == 1
        await _evaluate(conn, client, moving, automation, since)
        await pool.execute("DELETE FROM notifications")
        await _evaluate(conn, client, stuck, automation, since)
    assert len(await notices(pool, notifications.DOWNLOAD_STALLED_PREFIX)) == 1
    assert client.called("delete_torrent") == []


@pytest.mark.parametrize("waited, tracked, status", [(3, True, "failed"), (1, True, "downloading"), (3, False, None)])
async def test_a_magnet_without_a_file_list_is_given_up_after_a_while(
    pool, movie, fakeClient, waited, tracked, status  # noqa: F811
):
    if tracked:
        await insertRow(
            pool, "download_history", media_id=movie, media_type="movie", torrent_hash=HASH_A, torrent_title=RELEASE,
            indexer="YTS", status="downloading",
        )  # fmt: skip
    fakeClient.torrents = {
        HASH_A: makeTorrent(
            HASH_A,
            RELEASE,
            progress=0.0,
            size=0,
            tags=["kinora", "validating"],
            added_on=int(time.time()) - waited * 3600,
        )
    }
    await validation_monitor.async_check_validating_torrents()
    assert await pool.fetchval("SELECT status FROM download_history WHERE torrent_hash = $1", HASH_A) == status
    failed = status == "failed"
    assert len(await notices(pool, notifications.DOWNLOAD_FAILED_PREFIX)) == int(failed)
    assert await hash_blocklist.isTitleBlocked(pool, RELEASE, "movie", movie) is failed
    assert fakeClient.called("delete_torrent") == []


# Folders and disks


async def test_folder_and_disk_problems_are_told_once_and_again_when_they_return(
    pool, folders, monkeypatch
):  # noqa: F811
    row = {"id": folders["movie"], "name": "Movies", "root_path": str(folders["library"]),
           "download_path": str(folders["downloads"])}  # fmt: skip
    healthy = [{**row, "health_status": "healthy"}]
    broken = [{**row, "health_status": "error", "health_message": "The folder is missing"}]
    low = SimpleNamespace(value=False)
    monkeypatch.setattr(storage_notices, "diskIsLow", lambda path, automation: low.value)

    async def told():
        found = [len(await notices(pool, prefix)) for prefix in
                 (notifications.FOLDER_PROBLEM_PREFIX, notifications.DISK_LOW_PREFIX)]  # fmt: skip
        return tuple(found)

    await storage_notices.checkFolders(pool, broken)
    await storage_notices.checkFolders(pool, broken)
    assert await told() == (1, 0)
    low.value = True
    await storage_notices.checkFolders(pool, healthy)
    await storage_notices.checkFolders(pool, healthy)
    assert await told() == (1, 1), "the library and download paths share one disk"
    low.value = False
    await storage_notices.checkFolders(pool, healthy)
    low.value = True
    await storage_notices.checkFolders(pool, broken)
    assert await told() == (2, 2)


async def test_a_release_that_does_not_fit_is_told_once_until_there_is_room(pool, folders, monkeypatch):  # noqa: F811
    folder = {"id": folders["movie"], "name": "Movies", "root_path": str(folders["library"]),
              "download_path": str(folders["downloads"]), "health_status": "healthy"}  # fmt: skip
    monkeypatch.setattr(storage_notices, "hasFreeSpace", lambda path, automation, size=0: size < 10**9)
    monkeypatch.setattr(storage_notices, "diskIsLow", lambda path, automation: False)
    for _attempt in range(2):
        await storage_notices.noteNoRoom(pool, folder, 5 * 10**9, RELEASE)
        await storage_notices.checkFolders(pool, [folder])
    assert len(await notices(pool, notifications.DISK_ROOM_PREFIX)) == 1
    monkeypatch.setattr(storage_notices, "hasFreeSpace", lambda path, automation, size=0: True)
    await storage_notices.checkFolders(pool, [folder])
    await storage_notices.noteNoRoom(pool, folder, 5 * 10**9, RELEASE)
    assert len(await notices(pool, notifications.DISK_ROOM_PREFIX)) == 2


# Searches that should wait, and the season pack rule


async def test_a_title_not_out_yet_is_not_searched_every_few_hours(pool):
    from app.services.search_backoff import eligibilityClause

    ids = {}
    for name, releaseDate in (("future", "CURRENT_DATE + 60"), ("recent", "CURRENT_DATE - 5")):
        ids[name] = await pool.fetchval(
            "INSERT INTO movies (title, status, monitored, has_file, release_date, last_search_at, search_attempts) "
            f"VALUES ('Backoff', 'wanted', true, false, {releaseDate}, NOW() - INTERVAL '12 hours', 1) RETURNING id"
        )
    try:
        due = await pool.fetch(
            f"SELECT id FROM movies m WHERE title = 'Backoff' AND {eligibilityClause('m', 'release_date')}"
        )
        assert [row["id"] for row in due] == [ids["recent"]]
    finally:
        await pool.execute("DELETE FROM movies WHERE title = 'Backoff'")


def test_the_season_pack_rule_never_touches_movies():
    """Season packs only would otherwise refuse every movie, which is never a pack."""

    def score(title, preference, mediaType):
        profile = MediaProfile(id=0, name="Pack rule", season_pack_preference=preference)
        return media_profile_service.score_release(releaseWithHash(title, HASH_A), profile, media_type=mediaType)

    film, pack = "Example.Movie.2021.1080p.WEB-DL.x264-GRP", "Example.Show.S01.1080p.WEB-DL.x264-GRP"
    assert score(film, "only", "movie") == score(film, "avoid", "movie") >= 0
    assert score("Example.Show.S01E01.1080p.WEB-DL.x264-GRP", "only", "show") < 0
    assert score(pack, "only", "show") >= 0
    assert score(pack, "avoid", "show") < 0


# The RSS monitor


def rssDownloads(monkeypatch, titles):
    installFeed(
        monkeypatch, [releaseWithHash(title, infoHash) for title, infoHash in zip(titles, (HASH_A, HASH_B, HASH_C))]
    )
    return runTask(rss_monitor.monitor_rss_feeds)["downloaded"]


def test_rss_leaves_a_show_whose_name_only_starts_the_same(fakeClient, rssShow, db, monkeypatch):  # noqa: F811
    assert rssDownloads(
        monkeypatch, ["Example.Show.Lone.Star.S01E03.1080p.WEB-DL.x264-GRP", "The.Example.Show.After.S01E04.1080p.WEB"]
    ) == 0  # fmt: skip
    assert fakeClient.called("add_torrent") == []


def test_rss_finds_a_show_by_its_other_title_and_a_daily_episode_by_date(
    fakeClient, rssShow, db, monkeypatch  # noqa: F811
):
    showId, episodeIds = rssShow
    db.execute("UPDATE shows SET original_title = 'Beispiel Serie' WHERE id = %s", (showId,))
    db.execute("UPDATE episodes SET air_date = '2026-05-06' WHERE id = %s", (episodeIds[4],))
    assert rssDownloads(
        monkeypatch,
        ["Beispiel.Serie.S01E03.1080p.WEB-DL.x264-GRP", "Example.Show.2026.05.06.Guest.1080p.WEB-DL.x264-GRP"],
    ) == 2  # fmt: skip
    covered = db.execute(
        "SELECT episode_ids FROM download_history WHERE media_id = %s AND media_type = 'show' ORDER BY torrent_hash",
        (showId,),
    ).fetchall()
    assert [row[0] for row in covered] == [[episodeIds[3]], [episodeIds[4]]]


def test_rss_skips_a_release_that_failed_for_this_show(fakeClient, rssShow, db, monkeypatch):  # noqa: F811
    showId, _episodeIds = rssShow
    title = "Example.Show.S01E03.1080p.WEB-DL.x264-GRP"
    db.execute(
        "INSERT INTO blocklist (media_type, media_id, release_title, reason, scope) VALUES ('show', %s, %s, 'Failed', 'item')",
        (showId, title),
    )
    assert rssDownloads(monkeypatch, [title]) == 0


def test_a_client_error_stops_the_release_and_leaves_its_torrent(fakeClient, rssShow, db, monkeypatch):  # noqa: F811
    showId, episodeIds = rssShow
    title = "Example.Show.S01E03.1080p.WEB-DL.x264-GRP"
    assert rssDownloads(monkeypatch, [title]) == 1
    fakeClient.torrents = {HASH_A: makeTorrent(HASH_A, title, state=TorrentState.ERROR, progress=0.2)}
    runTask(download_monitor.check_downloads)
    assert (
        db.execute("SELECT status FROM download_history WHERE torrent_hash = %s", (HASH_A,)).fetchone()[0] == "failed"
    )
    assert db.execute("SELECT release_title FROM blocklist WHERE media_id = %s", (showId,)).fetchall() == [(title,)]
    assert db.execute("SELECT last_search_at FROM episodes WHERE id = %s", (episodeIds[3],)).fetchone()[0] is None
    assert fakeClient.called("delete_torrent") == []


def test_a_missing_drive_is_not_blamed_on_the_release(tmp_path):
    automation = mergeAutomation({"disk_pause_enabled": False})
    configured = [str(tmp_path / "gone"), None]
    assert storage_notices.folderCanTake(str(tmp_path), automation, configured)
    assert not storage_notices.folderCanTake(str(tmp_path / "gone" / "movies"), automation, configured)
    # A folder only the download client can see says nothing.
    assert storage_notices.folderCanTake("/elsewhere/movies", automation, configured)


# Albums


@pytest.mark.parametrize("missing", [True, False])
async def test_only_an_album_that_lacks_tracks_is_wanted_again(pool, missing):
    albumId = await insertRow(pool, "albums", title="Whole Album", status="downloading", monitored=True, has_file=True)
    for number in (1, 2):
        await insertRow(pool, "tracks", title=f"Song {number}", album_id=albumId, has_file=number == 1 or not missing)
    await insertRow(
        pool, "download_history", media_id=albumId, media_type="album", torrent_hash=HASH_A, torrent_title="Whole Album",
        indexer="YTS", status="processing",
    )  # fmt: skip
    try:
        await download_monitor._finishWithoutNewTracks(
            pool, {"torrent_title": "Whole Album"}, HASH_A, albumId, "Whole Album"
        )
        status = await pool.fetchval("SELECT status FROM albums WHERE id = $1", albumId)
        assert status == ("wanted" if missing else "completed")
        assert await pool.fetchval("SELECT count(*) FROM blocklist") == int(missing)
    finally:
        await pool.execute("DELETE FROM download_history WHERE torrent_hash = $1", HASH_A)
        await pool.execute("DELETE FROM tracks WHERE album_id = $1", albumId)
        await pool.execute("DELETE FROM albums WHERE id = $1", albumId)


# Releases that are not for the series


async def test_a_number_past_an_ended_anime_is_of_another_one(pool):
    animeId = await insertRow(pool, "anime", title="Ended Anime", status="wanted", monitored=True, has_file=False)
    for number in range(1, 13):
        await insertRow(
            pool, "anime_episodes", anime_id=animeId, episode_number=number, monitored=True, has_file=False
        )
    item = {"id": animeId, "title": "Ended Anime", "metadata": None, "original_title": None, "format": "TV"}
    try:
        later = releaseWithHash("[Group] Ended Anime - 13 [1080p]", HASH_A)
        last = releaseWithHash("[Group] Ended Anime - 12 [1080p]", HASH_B)
        for status, expected in (("FINISHED", None), ("RELEASING", (None, 13))):
            found = await rss_monitor._releaseEpisode(pool, later, "anime", {**item, "metadata_status": status})
            assert found == expected, status
        found = await rss_monitor._releaseEpisode(pool, last, "anime", {**item, "metadata_status": "FINISHED"})
        assert found == (None, 12)
    finally:
        await pool.execute("DELETE FROM anime_episodes WHERE anime_id = $1", animeId)
        await pool.execute("DELETE FROM anime WHERE id = $1", animeId)
