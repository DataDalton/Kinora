"""Celery tasks called directly, each on its own worker loop, against the session database.

The broker is memory:// and every send_task or delay the tasks make is recorded instead of queued.
qBittorrent is the in-memory fake and indexer feeds are replaced at the search engine, so nothing
leaves the process. Setup and cleanup use a plain psycopg connection, since these tests are sync.
"""

import time

import psycopg
import pytest
import redis

from app.services import release_vocab
from app.services.mesh import partitions
from app.services.download_clients.base import TorrentState
from app.services.indexers.base import TorrentRelease
from app.tasks import dispatcher, download_monitor, jobs, mesh_partitions, mesh_peers, mesh_verify, rss_monitor
from app.tasks.celery_app import celery_app
from tests.conftest import REDIS_URL, testDatabaseUrl
from tests.integration.apiSupport import fakeClient, makeTorrent, runTask  # noqa: F401

MAGNET_HASH = "d" * 40


@pytest.fixture
def db():
    """Autocommit connection to the session database for setup and cleanup."""
    with psycopg.connect(testDatabaseUrl(), autocommit=True) as connection:
        yield connection


@pytest.fixture
def cache():
    client = redis.Redis.from_url(REDIS_URL, decode_responses=True)
    yield client
    client.close()


@pytest.fixture
def sentTasks(monkeypatch):
    """Records every task name passed to celery_app.send_task."""
    sent = []
    monkeypatch.setattr(celery_app, "send_task", lambda name, *args, **kwargs: sent.append(name))
    return sent


def test_tasks_publish_to_the_in_memory_broker():
    assert celery_app.conf.broker_url == "memory://"
    assert celery_app.conf.result_backend == "cache+memory://"


@pytest.fixture
def cleanDispatch(cache, monkeypatch):
    monkeypatch.setattr(dispatcher, "_localLastDispatch", {})
    for key in cache.scan_iter("dispatch:last:*"):
        cache.delete(key)
    yield
    for key in cache.scan_iter("dispatch:last:*"):
        cache.delete(key)


def test_dispatcher_fires_every_task_once_then_waits_for_each_interval(sentTasks, cleanDispatch, cache):
    first = runTask(dispatcher.dispatch_interval_tasks)
    dispatched = [job for job in jobs.JOBS if job.dispatched]
    assert sorted(first["fired"]) == sorted(job.key for job in dispatched)
    assert sorted(sentTasks) == sorted(job.task for job in dispatched)
    second = runTask(dispatcher.dispatch_interval_tasks)
    assert second["fired"] == []
    cache.set("dispatch:last:rss_monitor", time.time() - 16 * 60)
    third = runTask(dispatcher.dispatch_interval_tasks)
    assert third["fired"] == ["rss_monitor"]
    assert third["intervals_minutes"]["rss_monitor"] == 15


def test_dispatcher_reads_the_interval_from_app_settings(sentTasks, cleanDispatch, cache, db):
    seeded = db.execute("SELECT value FROM app_settings WHERE key = 'rss_sync_interval'").fetchone()
    assert seeded is not None, "the migrations seed rss_sync_interval"
    db.execute("UPDATE app_settings SET value = '30' WHERE key = 'rss_sync_interval'")
    try:
        runTask(dispatcher.dispatch_interval_tasks)
        cache.set("dispatch:last:rss_monitor", time.time() - 16 * 60)
        result = runTask(dispatcher.dispatch_interval_tasks)
        assert result["intervals_minutes"]["rss_monitor"] == 30
        assert "rss_monitor" not in result["fired"]
    finally:
        db.execute("UPDATE app_settings SET value = %s WHERE key = 'rss_sync_interval'", (seeded[0],))


def test_download_monitor_skips_without_a_download_client():
    assert runTask(download_monitor.check_downloads) == {"status": "skipped", "reason": "qBittorrent not configured"}


@pytest.fixture
def monitoredDownloads(db):
    rows = {"1" * 40: "downloading", "2" * 40: "downloading", "3" * 40: "downloading", "4" * 40: "completed"}
    for infoHash, status in rows.items():
        db.execute(
            "INSERT INTO download_history (torrent_hash, media_type, media_id, torrent_title, indexer, status, progress) "
            "VALUES (%s, 'movie', 1, 'Monitored', 'YTS', %s, 0)",
            (infoHash, status),
        )
    yield rows
    db.execute("DELETE FROM download_history WHERE torrent_hash = ANY(%s)", (list(rows),))
    db.execute("DELETE FROM transfer_history")


def test_download_monitor_tracks_progress_claims_completed_and_fails_errors(
    fakeClient, monitoredDownloads, db, monkeypatch, cache
):
    dispatched = []
    monkeypatch.setattr(download_monitor.process_completed_download, "delay", lambda h: dispatched.append(h))
    fakeClient.torrents = {
        "1" * 40: makeTorrent("1" * 40, "Halfway", progress=0.7),
        "2" * 40: makeTorrent("2" * 40, "Done", state=TorrentState.SEEDING, progress=1.0),
        "3" * 40: makeTorrent("3" * 40, "Broken", state=TorrentState.ERROR, progress=0.2),
        "4" * 40: makeTorrent("4" * 40, "Old", state=TorrentState.SEEDING, progress=1.0),
    }
    result = runTask(download_monitor.check_downloads)
    assert result["status"] == "success"
    assert (result["active_downloads"], result["dispatched"]) == (3, 1)
    assert dispatched == ["2" * 40]
    states = dict(
        db.execute(
            "SELECT torrent_hash, status || ':' || progress FROM download_history WHERE torrent_hash = ANY(%s)",
            (list(monitoredDownloads),),
        ).fetchall()
    )
    assert states["1" * 40] == "downloading:0.7"
    assert states["2" * 40].startswith("processing:")
    assert states["3" * 40].startswith("failed:")
    assert states["4" * 40] == "completed:0"
    assert '"status": "success"' in cache.get("task:last_run:download_monitor")


def test_a_second_poll_does_not_claim_the_same_download_again(fakeClient, monitoredDownloads, monkeypatch):
    dispatched = []
    monkeypatch.setattr(download_monitor.process_completed_download, "delay", lambda h: dispatched.append(h))
    fakeClient.torrents = {"2" * 40: makeTorrent("2" * 40, "Done", state=TorrentState.SEEDING, progress=1.0)}
    runTask(download_monitor.check_downloads)
    runTask(download_monitor.check_downloads)
    assert dispatched == ["2" * 40]


@pytest.fixture
def wantedMovie(db):
    """A monitored movie without a file, on a profile that takes 1080p from any source."""
    profileId = db.execute(
        "INSERT INTO media_profiles (name, safety_template, movie_resolutions, movie_indexers) "
        "VALUES ('RSS profile', 'open', '{1080p}', '{}') RETURNING id"
    ).fetchone()[0]
    movieId = db.execute(
        "INSERT INTO movies (title, tmdb_id, media_profile_id, status, monitored, has_file, release_date) "
        "VALUES ('Example Movie', 555002, %s, 'wanted', true, false, '2021-05-01') RETURNING id",
        (profileId,),
    ).fetchone()[0]
    yield movieId
    db.execute("DELETE FROM download_history WHERE media_id = %s AND media_type = 'movie'", (movieId,))
    db.execute("DELETE FROM notifications")
    db.execute("DELETE FROM movies WHERE id = %s", (movieId,))
    db.execute("DELETE FROM media_profiles WHERE id = %s", (profileId,))


def feedRelease(title):
    parsed = release_vocab.parseVideoTitle(title)
    return TorrentRelease(
        title=title,
        magnet=f"magnet:?xt=urn:btih:{MAGNET_HASH}",
        info_hash=MAGNET_HASH,
        seeders=80,
        size=2_000_000_000,
        indexer="YTS",
        **parsed,
    )


def installFeed(monkeypatch, releases):
    async def feed(skip_feeds=None, feed_counts=None):
        return list(releases)

    monkeypatch.setattr(rss_monitor.search_engine, "get_rss_updates", feed)


def test_rss_monitor_downloads_a_feed_release_for_a_wanted_movie(fakeClient, wantedMovie, db, monkeypatch):
    installFeed(monkeypatch, [feedRelease("Example.Movie.2021.1080p.WEB-DL.x264-GRP")])
    result = runTask(rss_monitor.monitor_rss_feeds)
    assert (result["status"], result["releases_found"], result["downloaded"]) == ("success", 1, 1), result
    added = fakeClient.called("add_torrent")
    assert len(added) == 1
    assert added[0][2]["paused"] is True
    assert f"movie-{wantedMovie}" in added[0][2]["tags"]
    row = db.execute(
        "SELECT torrent_hash, status FROM download_history WHERE media_id = %s AND media_type = 'movie'",
        (wantedMovie,),
    ).fetchone()
    assert row == (MAGNET_HASH, "downloading")
    assert db.execute("SELECT status FROM movies WHERE id = %s", (wantedMovie,)).fetchone()[0] == "downloading"


@pytest.mark.parametrize(
    "title",
    [
        "Example.Movie.2021.720p.WEB-DL.x264-GRP",
        "Example.Movie.1999.1080p.WEB-DL.x264-GRP",
        "Another.Film.2021.1080p.WEB-DL.x264-GRP",
    ],
)
def test_rss_monitor_skips_releases_the_movie_or_profile_does_not_take(fakeClient, wantedMovie, monkeypatch, title):
    installFeed(monkeypatch, [feedRelease(title)])
    result = runTask(rss_monitor.monitor_rss_feeds)
    assert result["downloaded"] == 0, result
    assert fakeClient.called("add_torrent") == []


def test_rss_monitor_with_an_empty_feed_downloads_nothing(fakeClient, monkeypatch):
    installFeed(monkeypatch, [])
    assert runTask(rss_monitor.monitor_rss_feeds) == {"status": "success", "releases_found": 0, "downloaded": 0}


def test_partition_upkeep_keeps_weeks_ahead_for_both_record_tables(db):
    result = runTask(mesh_partitions.keep_mesh_partitions)
    tables = [entry["table"] for entry in result["tables"]]
    assert tables == ["mesh_records", "mesh_global_records"]
    assert not any("error" in entry for entry in result["tables"])
    for table in tables:
        count = db.execute("SELECT count(*) FROM pg_inherits WHERE inhparent = %s::regclass", (table,)).fetchone()[0]
        assert count > 1


def test_partition_upkeep_runs_on_a_direct_connection_and_leaves_no_lock_held(db, monkeypatch):
    from app.db import connection

    opened = []
    realConnect = connection.connectDirect

    async def recordingConnect(applicationName, statementTimeoutSeconds):
        conn = await realConnect(applicationName, statementTimeoutSeconds)
        opened.append(conn)
        return conn

    monkeypatch.setattr(mesh_partitions, "connectDirect", recordingConnect)
    first = runTask(mesh_partitions.keep_mesh_partitions)
    second = runTask(mesh_partitions.keep_mesh_partitions)
    assert len(opened) == 2 and all(conn.is_closed() for conn in opened)
    # A lock left held would make the next pass skip both tables.
    assert not any(entry.get("skipped") for entry in first["tables"] + second["tables"])
    # Only the upkeep locks of this database count. Other sessions on the server hold advisory locks of their own.
    upkeepLocks = [partitions._upkeepLock(table) for table in partitions.TABLES]
    held = db.execute(
        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND objsubid = 1 "
        "AND database = (SELECT oid FROM pg_database WHERE datname = current_database()) "
        "AND ((classid::bigint << 32) | objid::bigint) = ANY(%s)",
        (upkeepLocks,),
    ).fetchone()[0]
    assert held == 0


def test_mesh_peers_pass_does_nothing_while_the_mesh_is_off(fakeClient):
    assert runTask(mesh_peers.run_mesh_peers) == {"status": "off"}
    assert fakeClient.calls == []


def test_malware_checks_skip_while_reports_are_off_and_settle_no_holds(fakeClient):
    result = runTask(mesh_verify.verify_malware_reports)
    assert result["status"] == "skipped"
    assert result["holds"] == {"settled": 0, "searched": 0}
    assert fakeClient.calls == []


def test_malware_checks_skip_without_a_download_client():
    result = runTask(mesh_verify.verify_malware_reports)
    assert (result["status"], result["reason"]) == ("skipped", "qBittorrent not configured")
