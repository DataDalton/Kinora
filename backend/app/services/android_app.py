"""
The newest release of the Android TV app, read from the GitHub releases of the repository the
android_app_repository setting names.

GitHub's public releases API answers without a token, so no secret is involved. The result is
kept in Dragonfly for an hour under a key that includes the repository, so a changed setting
reads its own releases at once. A failed request is kept for a few minutes so a GitHub outage
does not turn every page view into another request.
"""

import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import asyncpg

from app.core.cache import CACHE_TTL_SHORT, cacheGet, cacheSet
from app.core.http_client import http_get
from app.core.two_factor import generate_qr_code_data_url

logger = logging.getLogger(__name__)

REPOSITORY_KEY = "android_app_repository"
DEFAULT_REPOSITORY = "DataDalton/Kinora"

ANDROID_APP_SETTINGS: Dict[str, Dict[str, Any]] = {
    REPOSITORY_KEY: {
        "value": DEFAULT_REPOSITORY,
        "value_type": "string",
        "category": "system",
        "description": (
            "GitHub repository whose releases hold the Android TV app, written as owner/name. The TV app page "
            "and its download link use the newest release there."
        ),
    },
}

GITHUB_API = "https://api.github.com"
GITHUB_WEB = "https://github.com"
GITHUB_HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
GITHUB_TIMEOUT_SECONDS = 15

RELEASE_TTL_SECONDS = CACHE_TTL_SHORT
FAILURE_TTL_SECONDS = 300
CACHE_PREFIX = "android_app:release:"

# Path on the web app that redirects to the newest APK. It is short enough to type with a remote.
SHORT_PATH = "/tv"

# Owner names follow GitHub's account rules. Repository names allow letters, digits, dot, dash and underscore.
_REPOSITORY = re.compile(r"^([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/([A-Za-z0-9._-]{1,100})$")
_GITHUB_URL = re.compile(r"^(?:https?://)?(?:www\.)?github\.com/", re.IGNORECASE)
_SHA256 = re.compile(r"\b([0-9a-fA-F]{64})\b")

UNAVAILABLE_DETAIL = "GitHub could not be reached to read the newest TV app release. Try again in a few minutes."


class ReleaseUnavailable(Exception):
    """GitHub did not answer with a release or a clear absence of one."""


def validateRepository(value: str) -> str:
    """The stored owner/name form of a repository setting. Accepts a github.com address too. Raises ValueError otherwise."""
    text = _GITHUB_URL.sub("", (value or "").strip()).strip("/")
    if text.lower().endswith(".git"):
        text = text[: -len(".git")]
    match = _REPOSITORY.match(text)
    if not match or match.group(2) in {".", ".."}:
        raise ValueError("Write the repository as owner/name, such as DataDalton/Kinora.")
    return f"{match.group(1)}/{match.group(2)}"


async def readRepository(conn: asyncpg.Connection) -> str:
    """The repository from the setting, or the default when the setting is missing or unreadable."""
    raw = await conn.fetchval("SELECT value FROM app_settings WHERE key = $1", REPOSITORY_KEY)
    try:
        return validateRepository(raw) if raw else DEFAULT_REPOSITORY
    except ValueError:
        return DEFAULT_REPOSITORY


def cacheKey(repository: str) -> str:
    return f"{CACHE_PREFIX}{repository.lower()}"


def emptyRelease(repository: str) -> Dict[str, Any]:
    """The answer before the first release, or for a release without an APK."""
    return {
        "repository": repository,
        "releasesUrl": f"{GITHUB_WEB}/{repository}/releases",
        "available": False,
        "version": None,
        "tagName": None,
        "name": None,
        "publishedAt": None,
        "releaseUrl": None,
        "fileName": None,
        "downloadUrl": None,
        "size": None,
        "sha256": None,
        "notes": None,
        "qrCode": None,
        "shortPath": SHORT_PATH,
        "checkedAt": datetime.now(timezone.utc).isoformat(),
    }


def pickApk(assets: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The release APK among the assets. Debug and unsigned builds are used only when nothing else is there."""
    apks = [asset for asset in assets if str(asset.get("name", "")).lower().endswith(".apk")]
    if not apks:
        return None

    def rank(asset: Dict[str, Any]) -> int:
        name = str(asset.get("name", "")).lower()
        return ("debug" in name) * 2 + ("unsigned" in name)

    return sorted(apks, key=rank)[0]


def digestSha256(asset: Dict[str, Any]) -> Optional[str]:
    """The SHA-256 GitHub records for an uploaded asset, given as sha256:<hex>."""
    digest = str(asset.get("digest") or "")
    if digest.lower().startswith("sha256:"):
        match = _SHA256.fullmatch(digest[len("sha256:") :])
        if match:
            return match.group(1).lower()
    return None


def checksumAsset(assets: List[Dict[str, Any]], apkName: str) -> Optional[Dict[str, Any]]:
    """The .sha256 file published next to the APK, named after it with or without the .apk ending."""
    names = {f"{apkName}.sha256".lower(), f"{apkName[: -len('.apk')]}.sha256".lower()}
    for asset in assets:
        if str(asset.get("name", "")).lower() in names:
            return asset
    return None


async def readChecksumFile(url: str) -> Optional[str]:
    """The first SHA-256 in a checksum file, in the sha256sum format or as the bare hash."""
    try:
        response = await http_get(url, headers={"Accept": "*/*"}, timeout=GITHUB_TIMEOUT_SECONDS)
    except Exception as error:
        logger.warning("Reading the TV app checksum file failed: %s", error)
        return None
    if response.status_code != 200:
        return None
    match = _SHA256.search(response.text or "")
    return match.group(1).lower() if match else None


async def fetchRelease(repository: str) -> Dict[str, Any]:
    """The newest published release of the repository from the GitHub API. Raises ReleaseUnavailable."""
    url = f"{GITHUB_API}/repos/{repository}/releases/latest"
    try:
        response = await http_get(url, headers=GITHUB_HEADERS, timeout=GITHUB_TIMEOUT_SECONDS)
    except Exception as error:
        raise ReleaseUnavailable(str(error)) from error

    # GitHub answers 404 when the repository has no published release yet.
    if response.status_code == 404:
        return emptyRelease(repository)
    if response.status_code != 200:
        raise ReleaseUnavailable(f"GitHub answered {response.status_code}")
    try:
        data = response.json()
    except Exception as error:
        raise ReleaseUnavailable("GitHub sent a release that is not JSON") from error

    result = emptyRelease(repository)
    tagName = str(data.get("tag_name") or "")
    result.update(
        {
            "version": tagName[1:] if tagName[:1] in {"v", "V"} else tagName or None,
            "tagName": tagName or None,
            "name": data.get("name") or tagName or None,
            "publishedAt": data.get("published_at"),
            "releaseUrl": data.get("html_url"),
            "notes": data.get("body") or None,
        }
    )

    assets = [asset for asset in data.get("assets") or [] if isinstance(asset, dict)]
    apk = pickApk(assets)
    downloadUrl = str(apk.get("browser_download_url") or "") if apk else ""
    if not apk or not downloadUrl.startswith("https://"):
        return result

    sha256 = digestSha256(apk)
    if sha256 is None:
        checksum = checksumAsset(assets, str(apk["name"]))
        if checksum and str(checksum.get("browser_download_url") or "").startswith("https://"):
            sha256 = await readChecksumFile(checksum["browser_download_url"])

    result.update(
        {
            "available": True,
            "fileName": apk["name"],
            "downloadUrl": downloadUrl,
            "size": apk.get("size"),
            "sha256": sha256,
            "qrCode": generate_qr_code_data_url(downloadUrl),
        }
    )
    return result


async def latestRelease(repository: str) -> Dict[str, Any]:
    """The newest release from the cache, or from GitHub when the cache has none. Raises ReleaseUnavailable."""
    key = cacheKey(repository)
    cached = await cacheGet(key)
    if isinstance(cached, dict):
        if cached.get("failed"):
            raise ReleaseUnavailable("GitHub failed a moment ago")
        return cached

    try:
        release = await fetchRelease(repository)
    except ReleaseUnavailable as error:
        logger.warning("Reading the newest TV app release of %s failed: %s", repository, error)
        await cacheSet(key, {"failed": True}, expire=FAILURE_TTL_SECONDS)
        raise

    await cacheSet(key, release, expire=RELEASE_TTL_SECONDS)
    return release
