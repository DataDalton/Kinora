"""Show and anime file info, rescans and deletes act on the files recorded on their episode rows."""

import os

import pytest

from tests.integration.api.librarySupport import insertRow, rootFolders, writeFile  # noqa: F401
from tests.integration.apiSupport import systemAdminClient  # noqa: F401


@pytest.fixture
async def series(pool, rootFolders):
    """A show and an anime, each with one episode file on disk and one recorded file that is gone."""
    made = {}
    for mediaType, table, episodes, parent, scope in (
        ("show", "shows", "episodes", "show_id", "shows"),
        ("anime", "anime", "anime_episodes", "anime_id", "anime"),
    ):
        extra = {"has_file": True} if mediaType == "anime" else {}
        seriesId = await insertRow(
            pool, table, title=f"Series {mediaType}", status="completed", monitored=True, **extra
        )
        folder = os.path.join(rootFolders[scope]["root"], f"Series {mediaType}", "Season 01")
        present = writeFile(os.path.join(folder, "E01.mkv"))
        gone = os.path.join(folder, "E02.mkv")
        ids = []
        for number, path in ((1, present), (2, gone)):
            ids.append(
                await insertRow(
                    pool,
                    episodes,
                    **{parent: seriesId},
                    season_number=1,
                    episode_number=number,
                    monitored=True,
                    has_file=True,
                    file_path=path,
                )
            )
        made[mediaType] = {"id": seriesId, "table": table, "episodes": episodes, "ids": ids, "present": present}
    yield made
    for entry in made.values():
        await pool.execute(f"DELETE FROM {entry['table']} WHERE id = $1", entry["id"])


@pytest.mark.parametrize("mediaType", ["show", "anime"])
async def test_file_info_lists_the_episode_files(systemAdminClient, series, mediaType, monkeypatch):
    from app.services import media_files

    def probe(path, isAudio):
        return {**{column: None for column in media_files._COLUMNS}, "file_name": os.path.basename(path), "hdr": False}

    monkeypatch.setattr(media_files, "_probe", probe)
    entry = series[mediaType]
    response = await systemAdminClient.get(f"/files/{mediaType}/{entry['id']}")
    assert response.status_code == 200, response.text
    assert [f["file_path"] for f in response.json()["files"]] == [entry["present"]]


@pytest.mark.parametrize("mediaType", ["show", "anime"])
async def test_rescan_updates_each_episode(systemAdminClient, pool, series, mediaType):
    entry = series[mediaType]
    response = await systemAdminClient.post(f"/files/{mediaType}/{entry['id']}/rescan")
    assert response.status_code == 200, response.text
    flags = await pool.fetch(f"SELECT has_file FROM {entry['episodes']} WHERE id = ANY($1) ORDER BY id", entry["ids"])
    assert [row["has_file"] for row in flags] == [True, False]

    bulk = await systemAdminClient.post(f"/bulk/{mediaType}/rescan", json={"ids": [entry["id"]]})
    assert bulk.json()["processed"] == 1


async def test_anime_rescan_clears_the_series_flag_when_no_file_remains(systemAdminClient, pool, series):
    entry = series["anime"]
    os.remove(entry["present"])
    await systemAdminClient.post(f"/files/anime/{entry['id']}/rescan")
    assert await pool.fetchval("SELECT has_file FROM anime WHERE id = $1", entry["id"]) is False


@pytest.mark.parametrize("mediaType", ["show", "anime"])
async def test_delete_with_files_removes_the_episode_files(systemAdminClient, pool, series, mediaType):
    entry = series[mediaType]
    response = await systemAdminClient.request(
        "DELETE", f"/files/{mediaType}/{entry['id']}", json={"delete_files": True}
    )
    assert response.status_code == 200, response.text
    assert not os.path.exists(entry["present"])
    # The emptied season and series folders go too, and the root folder stays.
    assert not os.path.exists(os.path.dirname(os.path.dirname(entry["present"])))
    assert await pool.fetchval(f"SELECT count(*) FROM {entry['table']} WHERE id = $1", entry["id"]) == 0


async def test_delete_refuses_an_episode_file_outside_the_root_folders(systemAdminClient, pool, series, tmp_path):
    entry = series["show"]
    outside = tmp_path / "keep.mkv"
    outside.write_text("keep")
    await pool.execute("UPDATE episodes SET file_path = $1 WHERE id = $2", str(outside), entry["ids"][1])
    response = await systemAdminClient.request("DELETE", f"/files/show/{entry['id']}", json={"delete_files": True})
    assert response.status_code == 400
    assert outside.exists() and os.path.exists(entry["present"])

    bulk = await systemAdminClient.post("/bulk/show/delete", json={"ids": [entry["id"]], "delete_files": True})
    assert bulk.status_code == 200
    assert outside.exists() and not os.path.exists(entry["present"])
    assert any("outside" in error for error in bulk.json()["errors"])


@pytest.mark.parametrize("mediaType", ["show", "anime"])
async def test_deleting_an_episode_version_clears_only_that_episode(systemAdminClient, pool, series, mediaType):
    entry = series[mediaType]
    presentId, goneId = entry["ids"]
    await pool.execute(
        f"UPDATE {entry['episodes']} SET file_size = 5, quality_detected = '1080p', codec = 'h264', "
        "resolution = '1080p' WHERE id = $1",
        presentId,
    )
    # With the second episode cleared, the deleted file is the last one the anime records.
    await pool.execute(
        f"UPDATE {entry['episodes']} SET has_file = FALSE, file_path = NULL WHERE id = $1",
        goneId,
    )
    response = await systemAdminClient.delete(
        f"/files/{mediaType}/{entry['id']}/version", params={"file_path": entry["present"]}
    )
    assert response.status_code == 200, response.text
    assert not os.path.exists(entry["present"])
    row = await pool.fetchrow(
        f"SELECT has_file, file_path, file_size, quality_detected, codec, resolution FROM {entry['episodes']} "
        "WHERE id = $1",
        presentId,
    )
    assert dict(row) == {
        "has_file": False,
        "file_path": None,
        "file_size": None,
        "quality_detected": None,
        "codec": None,
        "resolution": None,
    }
    if mediaType == "anime":
        assert await pool.fetchval("SELECT has_file FROM anime WHERE id = $1", entry["id"]) is False


async def test_deleting_an_episode_version_keeps_the_anime_flag_while_another_episode_has_a_file(
    systemAdminClient, pool, series
):
    entry = series["anime"]
    response = await systemAdminClient.delete(
        f"/files/anime/{entry['id']}/version", params={"file_path": entry["present"]}
    )
    assert response.status_code == 200, response.text
    assert await pool.fetchval("SELECT has_file FROM anime_episodes WHERE id = $1", entry["ids"][1]) is True
    assert await pool.fetchval("SELECT has_file FROM anime WHERE id = $1", entry["id"]) is True


@pytest.mark.parametrize("mediaType", ["show", "anime"])
async def test_deleting_a_version_no_episode_records_is_refused(systemAdminClient, series, mediaType, rootFolders):
    entry = series[mediaType]
    stray = writeFile(os.path.join(os.path.dirname(entry["present"]), "stray.mkv"))
    response = await systemAdminClient.delete(f"/files/{mediaType}/{entry['id']}/version", params={"file_path": stray})
    assert response.status_code == 404
    assert os.path.exists(stray)


@pytest.mark.parametrize("mediaType", ["show", "anime"])
async def test_renaming_an_episode_file_updates_its_episode_row(systemAdminClient, pool, series, mediaType):
    entry = series[mediaType]
    response = await systemAdminClient.post(
        f"/files/{mediaType}/{entry['id']}/rename", json={"file_path": entry["present"], "new_name": "Renamed E01"}
    )
    assert response.status_code == 200, response.text
    renamed = os.path.join(os.path.dirname(entry["present"]), "Renamed E01.mkv")
    assert os.path.isfile(renamed)
    assert await pool.fetchval(f"SELECT file_path FROM {entry['episodes']} WHERE id = $1", entry["ids"][0]) == renamed


@pytest.mark.parametrize("mediaType", ["show", "anime"])
async def test_renaming_an_episode_file_moves_its_stored_file_row(systemAdminClient, pool, series, mediaType):
    entry = series[mediaType]
    await pool.execute(
        "INSERT INTO media_files (media_type, media_id, file_path, file_name, file_size) VALUES ($1, $2, $3, $4, 5)",
        mediaType,
        entry["id"],
        entry["present"],
        os.path.basename(entry["present"]),
    )
    try:
        response = await systemAdminClient.post(
            f"/files/{mediaType}/{entry['id']}/rename",
            json={"file_path": entry["present"], "new_name": "Renamed E01"},
        )
        assert response.status_code == 200, response.text
        renamed = os.path.join(os.path.dirname(entry["present"]), "Renamed E01.mkv")
        rows = await pool.fetch(
            "SELECT file_path, file_name, file_size FROM media_files WHERE media_type = $1 AND media_id = $2",
            mediaType,
            entry["id"],
        )
        assert [dict(row) for row in rows] == [{"file_path": renamed, "file_name": "Renamed E01.mkv", "file_size": 5}]
    finally:
        await pool.execute("DELETE FROM media_files WHERE media_type = $1 AND media_id = $2", mediaType, entry["id"])
