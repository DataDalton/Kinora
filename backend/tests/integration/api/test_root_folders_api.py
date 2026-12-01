"""Root folder endpoints on a fresh install, the media type filter, the default flag and clearing thresholds."""

import pytest

from tests.integration.apiSupport import systemAdminClient  # noqa: F401


@pytest.fixture
async def folderRows(pool):
    """One default movie folder with both thresholds set and one show folder, removed after the test."""
    movieId = await pool.fetchval("""
        INSERT INTO root_folders (media_type, name, root_path, download_path, priority,
                                  fill_threshold_percent, fill_threshold_gb, is_default)
        VALUES ('movies', 'Movies test', '/tmp/kinora-test/movies', '/tmp/kinora-test/movies-dl', 3, 80, 50, true)
        RETURNING id
        """)
    showId = await pool.fetchval("""
        INSERT INTO root_folders (media_type, name, root_path, download_path)
        VALUES ('shows', 'Shows test', '/tmp/kinora-test/shows', '/tmp/kinora-test/shows-dl')
        RETURNING id
        """)
    yield {"movies": movieId, "shows": showId}
    await pool.execute("DELETE FROM root_folders WHERE id = ANY($1::int[])", [movieId, showId])


async def test_selection_settings_return_the_default_mode_with_no_saved_row(systemAdminClient, pool):
    await pool.execute("DELETE FROM folder_selection_settings WHERE media_type = 'anime'")
    response = await systemAdminClient.get("/root-folders/selection-settings/anime")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["selection_mode"] == "most_free_space"
    assert body["created_at"] is None and body["updated_at"] is None


async def test_the_list_filters_by_the_media_type_parameter(systemAdminClient, folderRows):
    response = await systemAdminClient.get("/root-folders/", params={"media_type": "shows"})
    assert response.status_code == 200, response.text
    ids = {folder["id"] for folder in response.json()}
    assert folderRows["shows"] in ids
    assert folderRows["movies"] not in ids


async def test_folders_report_whether_they_are_the_default(systemAdminClient, folderRows):
    folders = {folder["id"]: folder for folder in (await systemAdminClient.get("/root-folders/")).json()}
    assert folders[folderRows["movies"]]["is_default"] is True
    assert folders[folderRows["shows"]]["is_default"] is False


async def test_thresholds_sent_as_null_are_cleared(systemAdminClient, folderRows):
    folderId = folderRows["movies"]
    response = await systemAdminClient.put(
        f"/root-folders/{folderId}", json={"fill_threshold_percent": None, "fill_threshold_gb": None}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["fill_threshold_percent"] is None
    assert body["fill_threshold_gb"] is None
    assert body["priority"] == 3


async def test_fields_left_out_of_an_update_keep_their_values(systemAdminClient, folderRows):
    folderId = folderRows["movies"]
    response = await systemAdminClient.put(f"/root-folders/{folderId}", json={"priority": 7})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["priority"] == 7
    assert body["fill_threshold_percent"] == 80
    assert body["fill_threshold_gb"] == 50
    assert body["name"] == "Movies test"
