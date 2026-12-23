"""A manual download of a hash whose history row is completed, failed or removed restarts tracking of that row."""

import pytest

from tests.integration.api.librarySupport import rootFolders  # noqa: F401
from tests.integration.apiSupport import fakeClient, insertMovie, systemAdminClient  # noqa: F401

INFO_HASH = "d" * 40
MAGNET = f"magnet:?xt=urn:btih:{INFO_HASH}&dn=Restart.Movie.2021.1080p.WEB-DL.x264-GRP"


@pytest.fixture
async def movie(pool):
    movieId = await insertMovie(pool, "Restart Movie", 555077)
    yield movieId
    await pool.execute("DELETE FROM download_history WHERE torrent_hash = $1", INFO_HASH)
    await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


async def _finishedHistory(pool, movieId: int, status: str) -> None:
    await pool.execute(
        "INSERT INTO download_history (torrent_hash, media_type, media_id, torrent_title, indexer, status, "
        "progress, error_message, completed_at) VALUES ($1, 'movie', $2, 'Old', 'YTS', $3, 1.0, 'Old error', NOW())",
        INFO_HASH,
        movieId,
        status,
    )


async def _assertRestarted(pool) -> None:
    row = await pool.fetchrow(
        "SELECT status, progress, error_message, completed_at FROM download_history WHERE torrent_hash = $1",
        INFO_HASH,
    )
    assert row["status"] == "downloading"
    assert row["progress"] == 0
    assert row["error_message"] is None
    assert row["completed_at"] is None


@pytest.mark.parametrize("previous", ["completed", "failed", "removed"])
async def test_manual_add_of_a_known_hash_restarts_tracking(
    systemAdminClient, fakeClient, pool, movie, rootFolders, previous
):
    await _finishedHistory(pool, movie, previous)
    response = await systemAdminClient.post(
        "/downloads/add", json={"url": MAGNET, "media_type": "movie", "media_id": movie}
    )
    assert response.status_code == 200, response.text
    await _assertRestarted(pool)


@pytest.mark.parametrize("previous", ["completed", "failed", "removed"])
async def test_search_download_of_a_known_hash_restarts_tracking(
    systemAdminClient, fakeClient, pool, movie, rootFolders, previous
):
    await _finishedHistory(pool, movie, previous)
    response = await systemAdminClient.post(
        "/search/download-release",
        json={
            "magnet_link": MAGNET,
            "media_type": "movie",
            "media_id": movie,
            "title": "Restart.Movie.2021.1080p.WEB-DL.x264-GRP",
            "indexer": "YTS",
            "root_folder_id": rootFolders["movies"]["id"],
        },
    )
    assert response.status_code == 200, response.text
    await _assertRestarted(pool)


async def test_a_download_still_active_keeps_its_state(systemAdminClient, fakeClient, pool, movie, rootFolders):
    await pool.execute(
        "INSERT INTO download_history (torrent_hash, media_type, media_id, torrent_title, indexer, status, progress) "
        "VALUES ($1, 'movie', $2, 'Active', 'YTS', 'processing', 1.0)",
        INFO_HASH,
        movie,
    )
    response = await systemAdminClient.post(
        "/downloads/add", json={"url": MAGNET, "media_type": "movie", "media_id": movie}
    )
    assert response.status_code == 200, response.text
    assert (
        await pool.fetchval("SELECT status FROM download_history WHERE torrent_hash = $1", INFO_HASH) == "processing"
    )
