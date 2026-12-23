"""Read endpoints across the API answer on an empty library, and a few report the empty state they should."""

import pytest

from tests.conftest import TEST_DATABASE
from tests.integration.apiSupport import systemAdminClient  # noqa: F401

EMPTY_READS = [
    "/auth/registration-status",
    "/auth/me/preferences",
    "/auth/oidc/providers",
    "/2fa/status",
    "/users/",
    "/setup/status",
    "/movies/",
    "/shows/",
    "/anime/",
    "/music/artists",
    "/music/albums",
    "/music/tracks",
    "/trusted-uploaders/",
    "/trusted-uploaders/templates",
    "/settings/",
    "/settings/download-clients",
    "/settings/jellyfin/config",
    "/settings/release-region/config",
    "/transcoding/profiles",
    "/transcoding/jobs",
    "/transcoding/jobs/page",
    "/transcoding/rules",
    "/tags/",
    "/history/",
    "/blocklist/",
    "/blocklist/count",
    "/root-folders/",
    "/root-folders/health",
    "/permissions/",
    "/permissions/groups",
    "/requests/",
    "/requests/count",
    "/system/status/",
    "/system/status/celery/tasks",
    "/downloads/history-stats",
    "/downloads/indexer-rules",
    "/downloads/import",
    "/downloads/sources",
    "/downloads/connection-safety",
    "/downloads/gluetun",
    "/notifications",
    "/notifications/unread-count",
    "/push/vapid-public-key",
    "/push/subscriptions",
    "/push/preferences",
    "/calendar/",
    "/proactive-indexing",
]


@pytest.mark.parametrize("path", EMPTY_READS)
async def test_read_endpoint_answers_on_an_empty_library(systemAdminClient, path):
    response = await systemAdminClient.get(path)
    assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    "path, expected",
    [
        ("/movies/", {"movies": [], "total": 0, "movie_total": 0}),
        ("/blocklist/count", {"count": 0}),
        ("/requests/count", {"pending": 0, "approved": 0, "denied": 0, "cancelled": 0, "total": 0}),
        ("/notifications/unread-count", {"count": 0}),
        ("/tags/", []),
        ("/media-profiles/", []),
    ],
)
async def test_empty_library_reads_report_nothing(systemAdminClient, path, expected):
    assert (await systemAdminClient.get(path)).json() == expected


async def test_setup_status_reports_nothing_configured(systemAdminClient):
    body = (await systemAdminClient.get("/setup/status")).json()
    assert body["is_setup_complete"] is False
    assert body["has_download_client"] is False


async def test_the_database_view_shows_the_throwaway_database(systemAdminClient):
    body = (await systemAdminClient.get("/admin/database/info")).json()
    assert body["database"] == TEST_DATABASE


async def test_discover_lists_are_empty_when_tmdb_cannot_be_reached(systemAdminClient):
    for path in ("/discover/trending", "/discover/popular", "/discover/upcoming", "/discover/top-rated"):
        response = await systemAdminClient.get(path)
        assert response.status_code == 200
        assert response.json() == {"results": []}


@pytest.mark.parametrize(
    "path", ["/search/", "/library-search/", "/music/search/artists", "/discover/genre", "/transcoding/media-info"]
)
async def test_searches_need_their_query_parameter(systemAdminClient, path):
    assert (await systemAdminClient.get(path)).status_code == 422


async def test_settings_never_return_a_stored_secret_in_clear(systemAdminClient, pool):
    secret = "plain-secret-value-1234"
    before = await pool.fetchrow("SELECT value, is_encrypted FROM app_settings WHERE key = 'opensubtitles_api_key'")
    assert before is not None, "the migrations seed the opensubtitles_api_key row"
    try:
        from app.core.security import encrypt_value

        await pool.execute(
            "UPDATE app_settings SET value = $1, is_encrypted = true WHERE key = 'opensubtitles_api_key'",
            encrypt_value(secret),
        )
        assert secret not in (await systemAdminClient.get("/settings/")).text
    finally:
        await pool.execute(
            "UPDATE app_settings SET value = $1, is_encrypted = $2 WHERE key = 'opensubtitles_api_key'",
            before["value"],
            before["is_encrypted"],
        )
