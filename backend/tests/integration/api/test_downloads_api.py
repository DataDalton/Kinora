"""Covers the download client endpoints against a fake qBittorrent, with the listing, stats, snapshots, controls and manual add."""

import pytest
from fastapi import HTTPException

from app.core.cache import cacheDelete
from app.api.v1.endpoints import downloads
from app.services import hash_blocklist
from app.services.download_clients.base import TorrentState
from tests.integration.api.librarySupport import insertRow, rootFolders  # noqa: F401
from tests.integration.apiSupport import fakeClient, insertMovie, makeTorrent, systemAdminClient  # noqa: F401

HASH_A = "a" * 40
HASH_B = "b" * 40
MAGNET = "magnet:?xt=urn:btih:" + "c" * 40 + "&dn=Example.Movie.2021.1080p.WEB-DL.x264-GRP"


@pytest.fixture(autouse=True)
async def freshSnapshots(pool):
    """Clear the torrent snapshots and remove the download history rows a test wrote."""
    await cacheDelete(downloads.SNAPSHOT_TORRENTS_KEY)
    await cacheDelete(downloads.SNAPSHOT_STATS_KEY)
    yield
    await cacheDelete(downloads.SNAPSHOT_TORRENTS_KEY)
    await cacheDelete(downloads.SNAPSHOT_STATS_KEY)
    await pool.execute("DELETE FROM download_history")
    await pool.execute("DELETE FROM blocklist")


async def test_without_a_client_the_listing_and_stats_say_not_configured(systemAdminClient):
    assert (await systemAdminClient.get("/downloads/torrents")).json() == {"configured": False, "torrents": []}
    assert (await systemAdminClient.get("/downloads/stats")).json() == {"configured": False}
    assert (await systemAdminClient.post(f"/downloads/torrents/{HASH_A}/pause")).status_code == 503
    assert (await systemAdminClient.post("/downloads/add", json={"url": MAGNET})).status_code == 503
    settings = (await systemAdminClient.get("/downloads/settings")).json()
    assert settings["configured"] is False
    assert settings["automation"]["gluetun_enabled"] is True


async def test_listing_merges_download_history_and_groups_states(systemAdminClient, fakeClient, pool):
    fakeClient.torrents = {
        HASH_A: makeTorrent(HASH_A, "Tracked", state=TorrentState.SEEDING, progress=1.0),
        HASH_B: makeTorrent(HASH_B, "Untracked", state=TorrentState.ERROR),
    }
    await pool.execute(
        "INSERT INTO download_history (torrent_hash, media_type, media_id, torrent_title, indexer, status, quality) "
        "VALUES ($1, 'movie', 7, 'Tracked title', 'YTS', 'completed', '1080p')",
        HASH_A,
    )
    body = (await systemAdminClient.get("/downloads/torrents")).json()
    assert body["configured"] is True
    byHash = {entry["hash"]: entry for entry in body["torrents"]}
    assert byHash[HASH_A]["group"] == "seeding"
    assert (byHash[HASH_A]["media_title"], byHash[HASH_A]["indexer"], byHash[HASH_A]["media_id"]) == (
        "Tracked title",
        "YTS",
        7,
    )
    assert byHash[HASH_B]["group"] == "paused"
    assert byHash[HASH_B]["media_id"] is None


async def test_listing_is_served_from_the_snapshot_until_a_fresh_read(systemAdminClient, fakeClient):
    fakeClient.torrents = {HASH_A: makeTorrent(HASH_A, "First")}
    assert len((await systemAdminClient.get("/downloads/torrents")).json()["torrents"]) == 1
    fakeClient.torrents[HASH_B] = makeTorrent(HASH_B, "Second")
    assert len((await systemAdminClient.get("/downloads/torrents")).json()["torrents"]) == 1
    assert len((await systemAdminClient.get("/downloads/torrents?fresh=true")).json()["torrents"]) == 2


async def test_a_control_action_reaches_the_client_and_drops_the_snapshot(systemAdminClient, fakeClient):
    fakeClient.torrents = {HASH_A: makeTorrent(HASH_A, "First")}
    await systemAdminClient.get("/downloads/torrents")
    response = await systemAdminClient.post(f"/downloads/torrents/{HASH_A}/pause")
    assert response.json() == {"success": True}
    assert fakeClient.called("pause_torrent") == [("pause_torrent", (HASH_A,), {})]
    fakeClient.torrents[HASH_B] = makeTorrent(HASH_B, "Second")
    assert len((await systemAdminClient.get("/downloads/torrents")).json()["torrents"]) == 2


async def test_queue_action_must_be_a_known_direction(systemAdminClient, fakeClient):
    assert (
        await systemAdminClient.post(f"/downloads/torrents/{HASH_A}/queue", json={"action": "sideways"})
    ).status_code == 422
    assert (
        await systemAdminClient.post(f"/downloads/torrents/{HASH_A}/queue", json={"action": "top"})
    ).status_code == 200
    assert fakeClient.called("set_queue_priority")


async def test_stats_count_each_group_and_report_speeds(systemAdminClient, fakeClient):
    fakeClient.torrents = {
        HASH_A: makeTorrent(HASH_A, "Down"),
        HASH_B: makeTorrent(HASH_B, "Up", state=TorrentState.SEEDING),
    }
    body = (await systemAdminClient.get("/downloads/stats")).json()
    assert body["counts"] == {"downloading": 1, "seeding": 1, "paused": 0, "queued": 0, "total": 2}
    assert (body["download_speed"], body["upload_speed"]) == (2048, 512)


async def test_delete_marks_the_history_row_removed(systemAdminClient, fakeClient, pool):
    await pool.execute(
        "INSERT INTO download_history (torrent_hash, media_type, media_id, torrent_title, indexer, status, "
        "import_retry_started_at) VALUES ($1, 'movie', 7, 'Gone', 'YTS', 'downloading', NOW())",
        HASH_A,
    )
    response = await systemAdminClient.delete(f"/downloads/torrents/{HASH_A}?delete_files=true")
    assert response.status_code == 200
    assert fakeClient.called("delete_torrent") == [("delete_torrent", (HASH_A,), {"delete_files": True})]
    row = await pool.fetchrow(
        "SELECT status, import_retry_started_at FROM download_history WHERE torrent_hash = $1", HASH_A
    )
    assert row["status"] == "removed"
    assert row["import_retry_started_at"] is None


async def test_re_adding_a_source_restarts_the_history_row(systemAdminClient, fakeClient, pool):
    historyId = await pool.fetchval(
        "INSERT INTO download_history (torrent_hash, media_type, media_id, torrent_title, indexer, status, progress, "
        "error_message, completed_at, import_retry_started_at, validation_step, magnet_link) "
        "VALUES ($1, 'movie', 7, 'Old', 'YTS', 'import_failed', 1.0, 'Import failed', NOW(), NOW(), 'old step', $2) "
        "RETURNING id",
        "c" * 40,
        MAGNET,
    )
    response = await systemAdminClient.post(f"/downloads/sources/{historyId}/re-add")
    assert response.status_code == 200, response.text
    row = await pool.fetchrow("SELECT * FROM download_history WHERE id = $1", historyId)
    assert row["status"] == "downloading"
    assert row["progress"] == 0
    assert row["error_message"] is None
    assert row["completed_at"] is None
    assert row["import_retry_started_at"] is None
    assert row["validation_step"] != "old step"


async def test_validate_preview_uses_the_defaults_without_a_profile(systemAdminClient):
    files = [{"name": "Movie/movie.mkv", "size": 5_000_000_000}, {"name": "Movie/setup.exe", "size": 50_000}]
    body = (
        await systemAdminClient.post("/downloads/validate-preview", json={"media_type": "movie", "files": files})
    ).json()
    assert body["validation_enabled"] is True
    assert ".exe" in body["forbidden_extensions"]
    assert body["report"]["result"] != "passed"


async def test_manual_add_starts_paused_validates_and_resumes(systemAdminClient, fakeClient):
    response = await systemAdminClient.post("/downloads/add", json={"url": MAGNET, "media_type": "movie"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["hash"] == "c" * 40
    added = fakeClient.called("add_torrent")[0]
    assert added[2]["paused"] is True
    assert added[2]["tags"][:3] == ["kinora", "manual", "validating"]
    assert fakeClient.called("resume_torrent")


async def test_manual_add_mapped_to_a_movie_records_download_history(
    systemAdminClient, fakeClient, pool, rootFolders  # noqa: F811
):
    movieId = await insertMovie(pool, "Example Movie", 555001)
    try:
        response = await systemAdminClient.post(
            "/downloads/add", json={"url": MAGNET, "media_type": "movie", "media_id": movieId}
        )
        assert response.status_code == 200
        row = await pool.fetchrow("SELECT * FROM download_history WHERE torrent_hash = $1", "c" * 40)
        assert (row["media_type"], row["media_id"], row["source"], row["magnet_link"]) == (
            "movie",
            movieId,
            "manual",
            MAGNET,
        )
        # The import reads the folder from the history row, and the client saves beside it.
        folder = rootFolders["movies"]
        assert row["root_folder_id"] == folder["id"]
        added = fakeClient.called("add_torrent")[0][2]
        assert added["save_path"] == folder["downloads"]
        assert f"folder:{folder['id']}" in added["tags"]
        assert await pool.fetchval("SELECT status FROM movies WHERE id = $1", movieId) == "downloading"
    finally:
        await pool.execute("DELETE FROM download_history WHERE media_id = $1", movieId)
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


async def test_manual_add_refuses_a_blocklisted_torrent(systemAdminClient, fakeClient, pool):
    await hash_blocklist.blockHash(pool, "c" * 40, "Bad release", "test", "movie", None)
    response = await systemAdminClient.post("/downloads/add", json={"url": MAGNET})
    assert response.status_code == 409
    assert fakeClient.called("add_torrent") == []


async def test_manual_add_of_a_mesh_malware_report_needs_confirmation(systemAdminClient, fakeClient, monkeypatch):
    from app.services.mesh import reports

    async def reported(conn, infoHash):
        return True

    monkeypatch.setattr(reports, "isMalwareReported", reported)
    refused = await systemAdminClient.post("/downloads/add", json={"url": MAGNET})
    assert refused.status_code == 409
    assert fakeClient.called("add_torrent") == []
    confirmed = await systemAdminClient.post("/downloads/add", json={"url": MAGNET, "confirmed_mesh_warning": True})
    assert confirmed.status_code == 200
    assert len(fakeClient.called("add_torrent")) == 1


async def test_manual_add_to_a_title_needs_a_usable_folder(
    systemAdminClient, fakeClient, pool, rootFolders  # noqa: F811
):
    """Nothing is sent to the client when the finished files would have nowhere to go."""
    movieId = await insertMovie(pool, "Example Movie", 555002)
    body = {"url": MAGNET, "media_type": "movie", "media_id": movieId}
    try:
        await pool.execute(
            "UPDATE root_folders SET health_status = 'error', health_message = 'Missing' WHERE id = $1",
            rootFolders["movies"]["id"],
        )
        assert (await systemAdminClient.post("/downloads/add", json=body)).status_code == 503
        await pool.execute("UPDATE root_folders SET is_active = FALSE WHERE id = $1", rootFolders["movies"]["id"])
        assert (await systemAdminClient.post("/downloads/add", json=body)).status_code == 400
        assert (await systemAdminClient.post("/downloads/add", json={**body, "media_id": 987654})).status_code == 404
        assert fakeClient.called("add_torrent") == []
    finally:
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


async def insertDownload(pool, movieId, torrentHash=HASH_A, status="downloading"):
    return await insertRow(
        pool,
        "download_history",
        torrent_hash=torrentHash,
        media_type="movie",
        media_id=movieId,
        torrent_title="Stuck.Movie.2021.1080p.WEB-DL.x264-GRP",
        indexer="YTS",
        status=status,
    )


async def test_the_listing_marks_a_download_stalled_past_the_timeout(systemAdminClient, fakeClient, pool):
    fakeClient.torrents = {
        HASH_A: makeTorrent(HASH_A, "Stuck", progress=0.4),
        HASH_B: makeTorrent(HASH_B, "Just stopped", progress=0.4),
    }
    await insertDownload(pool, 7)
    await insertDownload(pool, 8, HASH_B)
    await pool.execute(
        "INSERT INTO torrent_rule_state (torrent_hash, stalled_since) "
        "VALUES ($1, NOW() - INTERVAL '30 days'), ($2, NOW())",
        HASH_A,
        HASH_B,
    )
    try:
        listed = (await systemAdminClient.get("/downloads/torrents")).json()["torrents"]
        assert {entry["hash"]: entry["stalled"] for entry in listed} == {HASH_A: True, HASH_B: False}
        assert (await systemAdminClient.get(f"/downloads/torrents/{HASH_A}")).json()["stalled"] is True
    finally:
        await pool.execute("DELETE FROM torrent_rule_state")


async def test_trying_the_next_release_blocklists_this_one_and_searches_again(
    systemAdminClient, fakeClient, pool, monkeypatch
):
    from app.tasks import manual_search

    queued = []
    monkeypatch.setattr(manual_search.search_replacement, "delay", lambda *args: queued.append(args))
    movieId = await insertMovie(pool, "Stuck Movie", 555003, status="downloading", last_search_at=None)
    fakeClient.torrents = {HASH_A: makeTorrent(HASH_A, "Stuck", progress=0.4)}
    await insertDownload(pool, movieId)
    try:
        response = await systemAdminClient.post(f"/downloads/torrents/{HASH_A}/try-next")
        assert response.status_code == 200, response.text
        assert response.json() == {"success": True, "searching": True}
        assert queued == [("movie", movieId, [], False)]
        assert fakeClient.called("delete_torrent") == [("delete_torrent", (HASH_A,), {"delete_files": True})]
        blocked = await pool.fetchrow("SELECT * FROM blocklist WHERE media_type = 'movie' AND media_id = $1", movieId)
        assert (blocked["release_title"], blocked["info_hash"]) == ("Stuck.Movie.2021.1080p.WEB-DL.x264-GRP", HASH_A)
        assert await pool.fetchval("SELECT status FROM download_history WHERE torrent_hash = $1", HASH_A) == "failed"
        assert await pool.fetchval("SELECT status FROM movies WHERE id = $1", movieId) == "wanted"
        with pytest.raises(HTTPException) as refused:
            await hash_blocklist.requireUnblocked(pool, HASH_A, "movie", movieId)
        assert (refused.value.status_code, refused.value.detail) == (
            409,
            "This torrent is on the blocklist. Download stalled",
        )
    finally:
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


async def test_only_an_unfinished_tracked_download_can_be_replaced(systemAdminClient, fakeClient, pool):
    fakeClient.torrents = {
        HASH_A: makeTorrent(HASH_A, "Finished", progress=1.0),
        HASH_B: makeTorrent(HASH_B, "Untracked", progress=0.4),
    }
    await insertDownload(pool, 7)
    assert (await systemAdminClient.post(f"/downloads/torrents/{HASH_A}/try-next")).status_code == 409
    assert (await systemAdminClient.post(f"/downloads/torrents/{HASH_B}/try-next")).status_code == 404
    assert fakeClient.called("delete_torrent") == []
