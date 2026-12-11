"""
GET /apps/android, its download redirect and the repository setting, with GitHub answered by a
fake. No test reaches GitHub.
"""

import pytest

from app.core.cache import cacheDelete
from app.services import android_app

APK_URL = "https://github.com/Owner/TvApp/releases/download/v2.0.0/kinora-tv-2.0.0.apk"


class FakeResponse:
    def __init__(self, statusCode: int, payload=None):
        self.status_code = statusCode
        self._payload = payload
        self.text = ""

    def json(self):
        return self._payload


@pytest.fixture
async def github(monkeypatch, pool):
    """GitHub answers from a table of repositories. The repository setting and the cache are cleared around each test."""
    releases = {}
    requested = []

    async def fakeGet(url, **kwargs):
        requested.append(url)
        for repository, answer in releases.items():
            if url == f"https://api.github.com/repos/{repository}/releases/latest":
                return answer
        return FakeResponse(404, {"message": "Not Found"})

    async def clear():
        await pool.execute("DELETE FROM app_settings WHERE key = $1", android_app.REPOSITORY_KEY)
        for repository in ("Owner/TvApp", "Owner/Empty", android_app.DEFAULT_REPOSITORY):
            await cacheDelete(android_app.cacheKey(repository))

    monkeypatch.setattr(android_app, "http_get", fakeGet)
    await clear()
    yield releases, requested
    await clear()


def release():
    return FakeResponse(
        200,
        {
            "tag_name": "v2.0.0",
            "name": "2.0.0",
            "published_at": "2026-12-01T08:00:00Z",
            "html_url": "https://github.com/Owner/TvApp/releases/tag/v2.0.0",
            "body": "First release.",
            "assets": [
                {
                    "name": "kinora-tv-2.0.0.apk",
                    "size": 1234,
                    "digest": "sha256:" + "c" * 64,
                    "browser_download_url": APK_URL,
                }
            ],
        },
    )


async def test_repository_setting_defaults_and_validates(apiClient, github):
    default = (await apiClient.get(f"/settings/{android_app.REPOSITORY_KEY}")).json()
    assert default["value"] == android_app.DEFAULT_REPOSITORY

    refused = await apiClient.put(f"/settings/{android_app.REPOSITORY_KEY}", json={"value": "not a repo"})
    assert refused.status_code == 400

    saved = await apiClient.put(
        f"/settings/{android_app.REPOSITORY_KEY}", json={"value": "https://github.com/Owner/TvApp.git"}
    )
    assert saved.status_code == 200
    stored = (await apiClient.get(f"/settings/{android_app.REPOSITORY_KEY}")).json()
    assert stored["value"] == "Owner/TvApp"


async def test_latest_release_from_the_configured_repository(apiClient, github):
    releases, requested = github
    releases["Owner/TvApp"] = release()
    await apiClient.put(f"/settings/{android_app.REPOSITORY_KEY}", json={"value": "Owner/TvApp"})

    body = (await apiClient.get("/apps/android")).json()
    assert body["available"] is True
    assert body["repository"] == "Owner/TvApp"
    assert body["version"] == "2.0.0"
    assert body["downloadUrl"] == APK_URL
    assert body["sha256"] == "c" * 64
    assert body["size"] == 1234
    assert body["qrCode"].startswith("data:image/png")

    # The second read comes from Dragonfly.
    assert (await apiClient.get("/apps/android")).json()["version"] == "2.0.0"
    assert len(requested) == 1


async def test_empty_state_before_the_first_release(apiClient, anonymousClient, github):
    await apiClient.put(f"/settings/{android_app.REPOSITORY_KEY}", json={"value": "Owner/Empty"})
    body = (await apiClient.get("/apps/android")).json()
    assert body["available"] is False
    assert body["releasesUrl"] == "https://github.com/Owner/Empty/releases"

    download = await anonymousClient.get("/apps/android/download")
    assert download.status_code == 404


async def test_download_redirects_without_signing_in(apiClient, anonymousClient, github):
    releases, _ = github
    releases["Owner/TvApp"] = release()
    await apiClient.put(f"/settings/{android_app.REPOSITORY_KEY}", json={"value": "Owner/TvApp"})

    download = await anonymousClient.get("/apps/android/download", follow_redirects=False)
    assert download.status_code == 302
    assert download.headers["location"] == APK_URL


async def test_release_details_need_a_session(anonymousClient, github):
    assert (await anonymousClient.get("/apps/android")).status_code == 401


async def test_github_failure_is_a_bad_gateway(apiClient, github):
    releases, _ = github
    releases[android_app.DEFAULT_REPOSITORY] = FakeResponse(503, {"message": "down"})
    response = await apiClient.get("/apps/android")
    assert response.status_code == 502
    assert response.json()["detail"] == android_app.UNAVAILABLE_DETAIL
