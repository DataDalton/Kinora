"""History list, stats, indexer and entry routes cover only rows of media types the user may view."""

import pytest

from tests.integration.api.librarySupport import clientWith


@pytest.fixture
async def historyRows(pool):
    ids = {}
    for mediaType in ("movie", "album", "manual"):
        ids[mediaType] = await pool.fetchval(
            "INSERT INTO download_history (torrent_hash, media_type, media_id, torrent_title, indexer, status) "
            "VALUES ($1, $2, 424242, 'History Permission Test', $3, 'completed') RETURNING id",
            f"historyperm{mediaType}",
            mediaType,
            f"historyperm-{mediaType}",
        )
    yield ids
    await pool.execute("DELETE FROM download_history WHERE id = ANY($1)", list(ids.values()))


async def test_the_list_holds_only_viewable_media_types(adminUser, historyRows):
    async with clientWith(adminUser, ["movies.view"]) as client:
        response = await client.get("/history/", params={"media_id": 424242})
        assert response.status_code == 200
        assert {row["media_type"] for row in response.json()} == {"movie"}

        refused = await client.get("/history/", params={"media_type": "album", "media_id": 424242})
        assert refused.status_code == 403


async def test_a_downloads_holder_sees_manual_rows(adminUser, historyRows):
    async with clientWith(adminUser, ["system.downloads", "music.view"]) as client:
        response = await client.get("/history/", params={"media_id": 424242})
        assert {row["media_type"] for row in response.json()} == {"album", "manual"}


async def test_a_single_entry_needs_view_permission_for_its_type(adminUser, historyRows):
    async with clientWith(adminUser, ["movies.view"]) as client:
        assert (await client.get(f"/history/{historyRows['movie']}")).status_code == 200
        assert (await client.get(f"/history/{historyRows['album']}")).status_code == 403
        assert (await client.get(f"/history/{historyRows['manual']}")).status_code == 403


async def test_stats_count_only_viewable_media_types(adminUser, historyRows, pool):
    movieCount = await pool.fetchval("SELECT COUNT(*) FROM download_history WHERE media_type = 'movie'")
    async with clientWith(adminUser, ["movies.view"]) as client:
        stats = (await client.get("/history/stats")).json()
        assert stats["total_downloads"] == movieCount
        assert (await client.get("/history/stats", params={"media_type": "album"})).status_code == 403


async def test_indexers_list_only_viewable_media_types(adminUser, historyRows):
    async with clientWith(adminUser, ["movies.view"]) as client:
        indexers = (await client.get("/history/indexers")).json()
    assert "historyperm-movie" in indexers
    assert "historyperm-album" not in indexers
    assert "historyperm-manual" not in indexers


async def test_a_status_change_clears_the_import_retry_window(adminUser, historyRows, pool):
    await pool.execute(
        "UPDATE download_history SET import_retry_started_at = NOW() WHERE id = $1", historyRows["movie"]
    )
    async with clientWith(adminUser, ["system.downloads", "movies.view"]) as client:
        response = await client.put(f"/history/{historyRows['movie']}", json={"status": "failed"})
    assert response.status_code == 200, response.text
    assert (
        await pool.fetchval("SELECT import_retry_started_at FROM download_history WHERE id = $1", historyRows["movie"])
        is None
    )
