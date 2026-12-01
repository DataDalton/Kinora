"""Library import records series files on episode rows and reports a failed move per file."""

import os

import pytest

from tests.integration.api.librarySupport import rootFolders, writeFile  # noqa: F401
from tests.integration.apiSupport import systemAdminClient  # noqa: F401

TMDB_ID = 9800001


@pytest.fixture
async def cleanImports(pool):
    yield
    await pool.execute("DELETE FROM shows WHERE tmdb_id = $1", TMDB_ID)
    await pool.execute("DELETE FROM movies WHERE tmdb_id = $1", TMDB_ID)
    await pool.execute("DELETE FROM anime WHERE anilist_id = $1", TMDB_ID)


def scanned(path, **fields):
    return {
        "title": "Imported Title",
        "tmdb_id": TMDB_ID,
        "anilist_id": TMDB_ID,
        "scanned_file": {"file_path": path, "file_size": 5, **fields},
    }


async def test_a_show_import_records_the_file_on_its_episode_row(systemAdminClient, pool, rootFolders, cleanImports):
    source = writeFile(os.path.join(rootFolders["shows"]["downloads"], "Imported.S02E03.mkv"))
    response = await systemAdminClient.post(
        "/library-import/import",
        json={
            "scanned_files": [scanned(source, season=2, episode=3)],
            "media_type": "show",
            "root_folder_path": rootFolders["shows"]["root"],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["success_count"] == 1, body
    show = await pool.fetchrow("SELECT id, status, root_folder_id FROM shows WHERE tmdb_id = $1", TMDB_ID)
    assert show["status"] == "completed" and show["root_folder_id"] == rootFolders["shows"]["id"]
    episode = await pool.fetchrow(
        "SELECT has_file, file_path FROM episodes WHERE show_id = $1 AND season_number = 2 AND episode_number = 3",
        show["id"],
    )
    assert episode["has_file"] and os.path.exists(episode["file_path"])


async def test_an_anime_import_records_the_episode_and_flags_the_series(
    systemAdminClient, pool, rootFolders, cleanImports
):
    source = writeFile(os.path.join(rootFolders["anime"]["downloads"], "Imported - 07.mkv"))
    response = await systemAdminClient.post(
        "/library-import/import",
        json={
            "scanned_files": [scanned(source, episode=7)],
            "media_type": "anime",
            "root_folder_path": rootFolders["anime"]["root"],
        },
    )
    assert response.json()["success_count"] == 1, response.text
    anime = await pool.fetchrow("SELECT id, has_file FROM anime WHERE anilist_id = $1", TMDB_ID)
    assert anime["has_file"]
    assert await pool.fetchval(
        "SELECT has_file FROM anime_episodes WHERE anime_id = $1 AND episode_number = 7", anime["id"]
    )


async def test_a_file_that_fails_to_move_is_reported_and_leaves_no_row(
    systemAdminClient, pool, rootFolders, cleanImports
):
    missing = os.path.join(rootFolders["movies"]["downloads"], "missing.mkv")
    response = await systemAdminClient.post(
        "/library-import/import",
        json={
            "scanned_files": [scanned(missing)],
            "media_type": "movie",
            "root_folder_path": rootFolders["movies"]["root"],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["success_count"] == 0 and body["failed_count"] == 1
    assert body["failed_items"][0]["file"] == missing
    assert await pool.fetchval("SELECT count(*) FROM movies WHERE tmdb_id = $1", TMDB_ID) == 0


async def test_a_series_file_without_an_episode_number_is_reported(systemAdminClient, pool, rootFolders, cleanImports):
    source = writeFile(os.path.join(rootFolders["shows"]["downloads"], "Imported.mkv"))
    response = await systemAdminClient.post(
        "/library-import/import",
        json={
            "scanned_files": [scanned(source)],
            "media_type": "show",
            "root_folder_path": rootFolders["shows"]["root"],
        },
    )
    body = response.json()
    assert body["failed_count"] == 1
    assert os.path.exists(source)
    assert await pool.fetchval("SELECT count(*) FROM shows WHERE tmdb_id = $1", TMDB_ID) == 0
