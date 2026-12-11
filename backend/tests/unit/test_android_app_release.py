"""
The Android TV app release reader against recorded GitHub API answers. No test reaches GitHub.
"""

import pytest

from app.services import android_app

APK_HASH = "a" * 64
FILE_HASH = "b" * 64


class FakeResponse:
    def __init__(self, statusCode: int, payload=None, text: str = ""):
        self.status_code = statusCode
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("no JSON body")
        return self._payload


def releasePayload(assets):
    return {
        "tag_name": "v1.4.0",
        "name": "Kinora TV 1.4.0",
        "published_at": "2026-11-30T10:00:00Z",
        "html_url": "https://github.com/DataDalton/Kinora/releases/tag/v1.4.0",
        "body": "Faster start.\nFixes the remote.",
        "assets": assets,
    }


def apkAsset(name="kinora-tv-1.4.0.apk", digest=None):
    asset = {
        "name": name,
        "size": 23456789,
        "browser_download_url": f"https://github.com/DataDalton/Kinora/releases/download/v1.4.0/{name}",
    }
    if digest is not None:
        asset["digest"] = digest
    return asset


@pytest.fixture
def github(monkeypatch):
    """Routes http_get to a table of URL answers and records each requested URL."""
    answers = {}
    requested = []

    async def fakeGet(url, **kwargs):
        requested.append(url)
        answer = answers.get(url)
        if answer is None:
            raise AssertionError(f"unexpected request to {url}")
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(android_app, "http_get", fakeGet)
    return answers, requested


LATEST = "https://api.github.com/repos/DataDalton/Kinora/releases/latest"


@pytest.mark.parametrize(
    "value",
    [
        "DataDalton/Kinora",
        " DataDalton/Kinora ",
        "https://github.com/DataDalton/Kinora",
        "https://github.com/DataDalton/Kinora.git",
        "github.com/DataDalton/Kinora/",
    ],
)
def test_repository_accepts_owner_name_and_addresses(value):
    assert android_app.validateRepository(value) == "DataDalton/Kinora"


@pytest.mark.parametrize(
    "value", ["", "Kinora", "a/b/c", "-bad/name", "owner/..", "owner/na me", "https://evil.example/x/y"]
)
def test_repository_refuses_anything_else(value):
    with pytest.raises(ValueError):
        android_app.validateRepository(value)


def test_pick_apk_prefers_the_signed_release():
    assets = [
        {"name": "kinora-tv-debug.apk"},
        {"name": "kinora-tv-unsigned.apk"},
        {"name": "kinora-tv-1.4.0.apk"},
        {"name": "kinora-tv-1.4.0.apk.sha256"},
    ]
    assert android_app.pickApk(assets)["name"] == "kinora-tv-1.4.0.apk"
    assert android_app.pickApk([{"name": "notes.txt"}]) is None


async def test_release_with_asset_digest(github):
    answers, requested = github
    answers[LATEST] = FakeResponse(200, releasePayload([apkAsset(digest=f"sha256:{APK_HASH.upper()}")]))

    release = await android_app.fetchRelease("DataDalton/Kinora")

    assert requested == [LATEST]
    assert release["available"] is True
    assert release["version"] == "1.4.0"
    assert release["tagName"] == "v1.4.0"
    assert release["publishedAt"] == "2026-11-30T10:00:00Z"
    assert release["fileName"] == "kinora-tv-1.4.0.apk"
    assert release["downloadUrl"].endswith("/v1.4.0/kinora-tv-1.4.0.apk")
    assert release["size"] == 23456789
    assert release["sha256"] == APK_HASH
    assert release["notes"].startswith("Faster start.")
    assert release["qrCode"].startswith("data:image/png;base64,")
    assert release["shortPath"] == "/tv"


async def test_release_reads_the_checksum_file_without_a_digest(github):
    answers, requested = github
    checksum = {
        "name": "kinora-tv-1.4.0.apk.sha256",
        "browser_download_url": "https://github.com/DataDalton/Kinora/releases/download/v1.4.0/kinora-tv-1.4.0.apk.sha256",
    }
    answers[LATEST] = FakeResponse(200, releasePayload([apkAsset(), checksum]))
    answers[checksum["browser_download_url"]] = FakeResponse(200, text=f"{FILE_HASH}  kinora-tv-1.4.0.apk\n")

    release = await android_app.fetchRelease("DataDalton/Kinora")

    assert requested == [LATEST, checksum["browser_download_url"]]
    assert release["sha256"] == FILE_HASH


async def test_release_without_any_checksum(github):
    answers, _ = github
    answers[LATEST] = FakeResponse(200, releasePayload([apkAsset()]))
    release = await android_app.fetchRelease("DataDalton/Kinora")
    assert release["available"] is True
    assert release["sha256"] is None


async def test_no_release_yet_is_an_empty_state(github):
    answers, _ = github
    answers[LATEST] = FakeResponse(404, {"message": "Not Found"})
    release = await android_app.fetchRelease("DataDalton/Kinora")
    assert release["available"] is False
    assert release["version"] is None
    assert release["releasesUrl"] == "https://github.com/DataDalton/Kinora/releases"


async def test_release_without_an_apk_keeps_its_version(github):
    answers, _ = github
    answers[LATEST] = FakeResponse(200, releasePayload([{"name": "source.zip"}]))
    release = await android_app.fetchRelease("DataDalton/Kinora")
    assert release["available"] is False
    assert release["version"] == "1.4.0"
    assert release["downloadUrl"] is None


@pytest.mark.parametrize("answer", [FakeResponse(403, {"message": "rate limit"}), ConnectionError("offline")])
async def test_github_failures_raise(github, answer):
    answers, _ = github
    answers[LATEST] = answer
    with pytest.raises(android_app.ReleaseUnavailable):
        await android_app.fetchRelease("DataDalton/Kinora")


async def test_latest_release_uses_the_cache_and_remembers_failures(github, monkeypatch):
    answers, requested = github
    store = {}

    async def fakeCacheSet(key, value, expire=3600):
        store[key] = (value, expire)
        return True

    async def readStore(key):
        entry = store.get(key)
        return entry[0] if entry else None

    monkeypatch.setattr(android_app, "cacheGet", readStore)
    monkeypatch.setattr(android_app, "cacheSet", fakeCacheSet)

    answers[LATEST] = FakeResponse(200, releasePayload([apkAsset(digest=f"sha256:{APK_HASH}")]))
    first = await android_app.latestRelease("DataDalton/Kinora")
    second = await android_app.latestRelease("DataDalton/Kinora")
    assert first == second
    assert requested == [LATEST]
    assert store[android_app.cacheKey("DataDalton/Kinora")][1] == android_app.RELEASE_TTL_SECONDS

    other = "https://api.github.com/repos/Someone/Fork/releases/latest"
    answers[other] = FakeResponse(500, {"message": "down"})
    for _ in range(2):
        with pytest.raises(android_app.ReleaseUnavailable):
            await android_app.latestRelease("Someone/Fork")
    # The failure is remembered, so the second call does not ask GitHub again.
    assert requested.count(other) == 1
    assert store[android_app.cacheKey("Someone/Fork")][1] == android_app.FAILURE_TTL_SECONDS
