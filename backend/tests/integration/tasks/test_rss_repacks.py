"""The RSS monitor with repacks and propers of files already in the library, and episodes it already has.

A profile on download replaces a file with a REPACK or PROPER from the group that made it, at
the same resolution, and records the download as an upgrade so the replace policy applies. An
episode that has a file is never downloaded again by any other release.
"""

import pytest

from app.services import release_vocab
from app.services.indexers.base import TorrentRelease
from app.tasks import rss_monitor
from tests.integration.apiSupport import fakeClient, runTask  # noqa: F401
from tests.integration.tasks.test_tasks import MAGNET_HASH, db, installFeed  # noqa: F401

OWNED_TITLE = "Example.Movie.2021.1080p.WEB-DL.x264-GRP"
EPISODE_TITLE = "Example.Show.S01E02.1080p.WEB-DL.x264-GRP"


def feedRelease(title):
    return TorrentRelease(
        title=title,
        magnet=f"magnet:?xt=urn:btih:{MAGNET_HASH}",
        info_hash=MAGNET_HASH,
        seeders=80,
        size=2_000_000_000,
        indexer="YTS",
        is_proper=release_vocab.isProper(title),
        is_repack=release_vocab.isRepack(title),
        **release_vocab.parseVideoTitle(title),
    )


def makeProfile(db, policy):
    return db.execute(
        "INSERT INTO media_profiles (name, safety_template, movie_resolutions, movie_indexers, show_resolutions, "
        "show_indexers, repack_policy) VALUES (%s, 'open', '{1080p,720p}', '{}', '{1080p,720p}', '{}', %s) RETURNING id",
        (f"Repack {policy}", policy),
    ).fetchone()[0]


@pytest.fixture
def ownedMovie(db, request):
    """A monitored movie with a file, downloaded from OWNED_TITLE, on a profile with the given repack policy."""
    profileId = makeProfile(db, request.param)
    movieId = db.execute(
        "INSERT INTO movies (title, tmdb_id, media_profile_id, status, monitored, has_file, release_date) "
        "VALUES ('Example Movie', 555101, %s, 'downloaded', true, true, '2021-05-01') RETURNING id",
        (profileId,),
    ).fetchone()[0]
    db.execute(
        "INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status, completed_at) "
        "VALUES (%s, 'movie', %s, %s, 'YTS', 'completed', NOW() - INTERVAL '1 day')",
        (movieId, "a" * 40, OWNED_TITLE),
    )
    yield movieId
    db.execute("DELETE FROM download_history WHERE media_id = %s AND media_type = 'movie'", (movieId,))
    db.execute("DELETE FROM notifications")
    db.execute("DELETE FROM movies WHERE id = %s", (movieId,))
    db.execute("DELETE FROM media_profiles WHERE id = %s", (profileId,))


@pytest.mark.parametrize("ownedMovie", ["download"], indirect=True)
@pytest.mark.parametrize(
    "title",
    ["Example.Movie.2021.REPACK.1080p.WEB-DL.x264-GRP", "Example.Movie.2021.PROPER.1080p.WEB-DL.x264-grp"],
)
def test_a_repack_from_the_same_group_replaces_the_movie(fakeClient, ownedMovie, db, monkeypatch, title):
    installFeed(monkeypatch, [feedRelease(title)])
    result = runTask(rss_monitor.monitor_rss_feeds)
    assert result["downloaded"] == 1, result
    row = db.execute(
        "SELECT torrent_title, download_mode, was_upgrade, status FROM download_history "
        "WHERE media_id = %s AND media_type = 'movie' AND torrent_hash = %s",
        (ownedMovie, MAGNET_HASH),
    ).fetchone()
    assert row == (title, "upgrade", True, "downloading")
    assert db.execute("SELECT status FROM movies WHERE id = %s", (ownedMovie,)).fetchone()[0] == "downloading"


@pytest.mark.parametrize("ownedMovie", ["download"], indirect=True)
@pytest.mark.parametrize(
    "title",
    [
        # Another group fixes its own release, not the one in the library.
        "Example.Movie.2021.REPACK.1080p.WEB-DL.x264-OTHER",
        # A different resolution is an upgrade or a downgrade, never a fix of this file.
        "Example.Movie.2021.REPACK.720p.WEB-DL.x264-GRP",
        # The same group without REPACK or PROPER.
        "Example.Movie.2021.1080p.BluRay.x264-GRP",
        # The file already in the library.
        OWNED_TITLE,
    ],
)
def test_other_releases_of_an_owned_movie_are_not_downloaded(fakeClient, ownedMovie, monkeypatch, title):
    installFeed(monkeypatch, [feedRelease(title)])
    assert runTask(rss_monitor.monitor_rss_feeds)["downloaded"] == 0
    assert fakeClient.called("add_torrent") == []


@pytest.mark.parametrize("ownedMovie", ["prefer", "ignore"], indirect=True)
def test_only_the_download_policy_replaces_files(fakeClient, ownedMovie, monkeypatch):
    installFeed(monkeypatch, [feedRelease("Example.Movie.2021.REPACK.1080p.WEB-DL.x264-GRP")])
    assert runTask(rss_monitor.monitor_rss_feeds)["downloaded"] == 0
    assert fakeClient.called("add_torrent") == []


@pytest.fixture
def ownedEpisode(db):
    """A monitored show whose S01E02 has a file from EPISODE_TITLE and whose S01E03 has none."""
    profileId = makeProfile(db, "download")
    showId = db.execute(
        "INSERT INTO shows (title, status, monitored, media_profile_id) VALUES ('Example Show', 'continuing', true, %s) "
        "RETURNING id",
        (profileId,),
    ).fetchone()[0]
    ownedId = db.execute(
        "INSERT INTO episodes (show_id, season_number, episode_number, monitored, has_file) "
        "VALUES (%s, 1, 2, true, true) RETURNING id",
        (showId,),
    ).fetchone()[0]
    db.execute(
        "INSERT INTO episodes (show_id, season_number, episode_number, monitored, has_file) VALUES (%s, 1, 3, true, false)",
        (showId,),
    )
    db.execute(
        "INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status, completed_at, "
        "episode_id, episode_ids) VALUES (%s, 'show', %s, %s, 'YTS', 'completed', NOW() - INTERVAL '1 day', %s, %s)",
        (showId, "b" * 40, EPISODE_TITLE, ownedId, [ownedId]),
    )
    yield showId
    db.execute("DELETE FROM download_history WHERE media_id = %s AND media_type = 'show'", (showId,))
    db.execute("DELETE FROM notifications")
    db.execute("DELETE FROM episodes WHERE show_id = %s", (showId,))
    db.execute("DELETE FROM shows WHERE id = %s", (showId,))
    db.execute("DELETE FROM media_profiles WHERE id = %s", (profileId,))


def test_an_episode_with_a_file_is_not_downloaded_again(fakeClient, ownedEpisode, monkeypatch):
    installFeed(monkeypatch, [feedRelease("Example.Show.S01E02.1080p.WEB-DL.x264-OTHER")])
    assert runTask(rss_monitor.monitor_rss_feeds)["downloaded"] == 0
    assert fakeClient.called("add_torrent") == []


def test_a_repack_of_an_owned_episode_replaces_it(fakeClient, ownedEpisode, db, monkeypatch):
    title = "Example.Show.S01E02.REPACK.1080p.WEB-DL.x264-GRP"
    installFeed(monkeypatch, [feedRelease(title)])
    assert runTask(rss_monitor.monitor_rss_feeds)["downloaded"] == 1
    row = db.execute(
        "SELECT download_mode, was_upgrade FROM download_history WHERE torrent_hash = %s", (MAGNET_HASH,)
    ).fetchone()
    assert row == ("upgrade", True)


def test_an_episode_without_a_file_is_downloaded_as_before(fakeClient, ownedEpisode, db, monkeypatch):
    installFeed(monkeypatch, [feedRelease("Example.Show.S01E03.1080p.WEB-DL.x264-OTHER")])
    assert runTask(rss_monitor.monitor_rss_feeds)["downloaded"] == 1
    row = db.execute(
        "SELECT download_mode, was_upgrade FROM download_history WHERE torrent_hash = %s", (MAGNET_HASH,)
    ).fetchone()
    assert row == ("auto", False)
