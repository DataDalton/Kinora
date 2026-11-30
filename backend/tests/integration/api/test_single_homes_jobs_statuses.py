"""Against the session database: download history stats count every active status, notifications store
the page a click opens, request counts include cancelled requests, the system status lists every job in
the registry, the {Air Date} token reads the episode row, a finished encode repoints the episode that
held the input file, and TOTP setup stores its backup codes as a jsonb array."""

import secrets
import time

import pytest

from tests.integration.apiSupport import systemAdminClient  # noqa: F401


@pytest.fixture
async def historyRows(pool):
    hashes = [secrets.token_hex(20) for _ in range(3)]
    for infoHash, status in zip(hashes, ("pending", "downloading", "processing")):
        await pool.execute(
            "INSERT INTO download_history (torrent_hash, media_type, media_id, torrent_title, indexer, status, progress) "
            "VALUES ($1, 'audit-wave', 1, 'Active', 'YTS', $2, 0)",
            infoHash,
            status,
        )
    yield hashes
    await pool.execute("DELETE FROM download_history WHERE torrent_hash = ANY($1)", hashes)


async def test_history_stats_count_an_importing_download_as_in_progress(systemAdminClient, historyRows):
    response = await systemAdminClient.get("/history/stats", params={"media_type": "audit-wave"})
    assert response.status_code == 200, response.text
    assert response.json()["in_progress"] == 3


async def test_history_serves_the_status_groups(systemAdminClient):
    from app.services import media_status

    response = await systemAdminClient.get("/history/statuses")
    assert response.status_code == 200, response.text
    assert response.json() == {
        "active": list(media_status.ACTIVE_DOWNLOAD_STATUSES),
        "completed": list(media_status.COMPLETED_STATUSES),
        "failed": list(media_status.FAILED_STATUSES),
    }


async def test_a_notification_stores_the_page_it_opens(pool, systemAdminClient):
    from app.services import notifications

    created = await notifications.create_notification(
        type=notifications.NEW_DOWNLOAD, title="Downloading something", data={"media_type": "show", "media_id": 42}
    )
    try:
        assert created["url"] == "/shows/42"
        assert created["toast"] == notifications.TOAST_POLICY[notifications.NEW_DOWNLOAD]
        listed = await systemAdminClient.get("/notifications", params={"limit": 200})
        stored = next(n for n in listed.json()["notifications"] if n["id"] == created["id"])
        assert stored["url"] == "/shows/42"
    finally:
        await pool.execute("DELETE FROM notifications WHERE id = $1", created["id"])


async def test_request_counts_include_cancelled_requests(systemAdminClient, adminUser, pool):
    requestId = await pool.fetchval(
        "INSERT INTO media_requests (user_id, media_type, external_id, title, status) "
        "VALUES ($1, 'movie', 987654321, 'Cancelled Request', 'cancelled') RETURNING id",
        adminUser.id,
    )
    try:
        response = await systemAdminClient.get("/requests/count")
        assert response.status_code == 200, response.text
        counts = response.json()
        assert counts["cancelled"] >= 1
        assert counts["total"] == counts["pending"] + counts["approved"] + counts["denied"] + counts["cancelled"]
        filtered = await systemAdminClient.get("/requests/", params={"status": "cancelled"})
        assert requestId in {r["id"] for r in filtered.json()}
        refused = await systemAdminClient.get("/requests/", params={"status": "made-up"})
        assert refused.status_code == 422
    finally:
        await pool.execute("DELETE FROM media_requests WHERE id = $1", requestId)


async def test_system_status_lists_every_registered_job_with_a_next_run(pool):
    from app.services.system_health import systemHealthMonitor
    from app.tasks import jobs

    await jobs.recordTaskRun("transcoding_scan", "success", time.time())
    statuses = await systemHealthMonitor.getCeleryTasksStatus()
    assert [s["taskName"] for s in statuses] == [job.key for job in jobs.JOBS]
    for entry in statuses:
        assert entry["nextRunTime"], entry["taskName"]
    scan = next(s for s in statuses if s["taskName"] == "transcoding_scan")
    assert scan["status"] == "idle"


async def test_interval_minutes_reads_and_clamps_the_rss_setting(conn):
    from app.services.mesh import work
    from app.services.mesh.records import MAX_RSS_MINUTES

    seeded = await conn.fetchval("SELECT value FROM app_settings WHERE key = 'rss_sync_interval'")
    await conn.execute("UPDATE app_settings SET value = $1 WHERE key = 'rss_sync_interval'", str(MAX_RSS_MINUTES * 2))
    try:
        assert await work.rssMinutes(conn) == MAX_RSS_MINUTES
    finally:
        await conn.execute("UPDATE app_settings SET value = $1 WHERE key = 'rss_sync_interval'", seeded)


@pytest.fixture
async def episodeShow(pool):
    showId = await pool.fetchval(
        "INSERT INTO shows (title, status, monitored) VALUES ('Air Date Show', 'continuing', true) RETURNING id"
    )
    await pool.execute(
        "INSERT INTO episodes (show_id, season_number, episode_number, monitored, has_file, air_date, file_path, file_size) "
        "VALUES ($1, 1, 5, true, true, '2008-02-24', '/library/Air Date Show/S01E05.mp4', 10)",
        showId,
    )
    yield showId
    await pool.execute("DELETE FROM media_files WHERE media_type = 'show' AND media_id = $1", showId)
    await pool.execute("DELETE FROM episodes WHERE show_id = $1", showId)
    await pool.execute("DELETE FROM shows WHERE id = $1", showId)


async def test_the_air_date_token_reads_the_episode_row(conn, episodeShow):
    from app.services import naming_tokens

    assert await naming_tokens.episodeAirDate(conn, episodeShow, 1, 5) == "2008-02-24"
    assert await naming_tokens.episodeAirDate(conn, episodeShow, 1, 6) == ""


async def test_a_finished_show_encode_repoints_the_episode_that_held_the_input(conn, episodeShow, monkeypatch):
    from app.services import metadata_extractor
    from app.tasks import transcoding

    monkeypatch.setattr(metadata_extractor.metadata_extractor, "extract_metadata", lambda path: None)
    inputPath = "/library/Air Date Show/S01E05.mp4"
    finalPath = "/library/Air Date Show/S01E05.mkv"
    await conn.execute(
        "INSERT INTO media_files (media_type, media_id, file_path, file_name) VALUES ('show', $1, $2, 'S01E05.mp4')",
        episodeShow,
        inputPath,
    )
    await transcoding.repointLibraryFile(conn, "show", episodeShow, inputPath, finalPath, 5, replaced=True)
    episode = await conn.fetchrow("SELECT file_path, file_size FROM episodes WHERE show_id = $1", episodeShow)
    assert (episode["file_path"], episode["file_size"]) == (finalPath, 5)
    paths = await conn.fetch(
        "SELECT file_path FROM media_files WHERE media_type = 'show' AND media_id = $1", episodeShow
    )
    assert [row["file_path"] for row in paths] == [finalPath]


async def test_totp_setup_stores_backup_codes_as_an_array(pool):
    from app.core.two_factor import saveTotpSetup, storedBackupCodes

    userId = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('totp-array', NULL, true) RETURNING id"
    )
    try:
        await saveTotpSetup(pool, userId, "SECRET", ["AB12CD34", "EF56AB78"])
        await saveTotpSetup(pool, userId, "SECRET2", ["11112222"])
        row = await pool.fetchrow(
            "SELECT secret, jsonb_typeof(backup_codes) AS kind, backup_codes FROM user_totp WHERE user_id = $1", userId
        )
        assert row["kind"] == "array"
        assert row["secret"] == "SECRET2"
        assert storedBackupCodes(row["backup_codes"]) == ["11112222"]
    finally:
        await pool.execute("DELETE FROM users WHERE id = $1", userId)
