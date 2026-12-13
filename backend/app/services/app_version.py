"""
The running Kinora version and whether a newer release exists.

The version is baked into the image at build time from the git tag, as 1.2.3 on a tagged
build and as 1.2.3+N.gSHA on a build N commits after the tag. Build metadata after the
plus is ignored when versions are compared, so a build after a tag counts as that tag
until the next release. The newest release is read from the GitHub releases the TV app
page already uses, and a newer one is announced once as a notification.
"""

import logging
import re
from typing import Any, Dict, Optional, Tuple

from app.core.config import settings
from app.services import android_app

logger = logging.getLogger(__name__)

ANNOUNCED_SETTING = "update_announced_version"

_pattern = re.compile(r"^[vV]?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")


def parse(text: Optional[str]) -> Optional[Tuple[int, int, int, Tuple[Any, ...]]]:
    """
    A comparable key for a semantic version, or None when the text is not one. A release
    sorts above its own pre-releases, and numeric pre-release parts sort below text parts.
    """
    match = _pattern.match((text or "").strip())
    if not match:
        return None
    major, minor, patch = (int(part) if part else 0 for part in match.group(1, 2, 3))
    preRelease = match.group(4)
    if not preRelease:
        return (major, minor, patch, (1,))
    parts = []
    for part in preRelease.split("."):
        if not part:
            return None
        parts.append((0, int(part), "") if part.isdigit() else (1, 0, part))
    return (major, minor, patch, (0, tuple(parts)))


def isNewer(candidate: Optional[str], current: Optional[str]) -> bool:
    """True when candidate is a later version than current. A current version that does not parse is never compared."""
    candidateKey = parse(candidate)
    currentKey = parse(current)
    if candidateKey is None or currentKey is None:
        return False
    return candidateKey > currentKey


def currentVersion() -> str:
    return settings.APP_VERSION


async def updateStatus(conn) -> Dict[str, Any]:
    """
    The running version, the newest release and whether it is newer. latest is None when
    GitHub could not be read, and updateAvailable is False for a build whose version is
    not a release number, such as a development build.
    """
    repository = await android_app.readRepository(conn)
    status = {
        "version": currentVersion(),
        "latest": None,
        "updateAvailable": False,
        "releaseUrl": None,
        "releasesUrl": f"{android_app.GITHUB_WEB}/{repository}/releases",
        "publishedAt": None,
        "notes": None,
        "checked": False,
    }
    try:
        release = await android_app.latestRelease(repository)
    except android_app.ReleaseUnavailable:
        return status
    status.update(
        {
            "latest": release.get("version"),
            "releaseUrl": release.get("releaseUrl"),
            "publishedAt": release.get("publishedAt"),
            "notes": release.get("notes"),
            "checked": True,
            "updateAvailable": isNewer(release.get("version"), currentVersion()),
        }
    )
    return status


async def announceUpdate(conn) -> Optional[str]:
    """
    Raise a notification the first time a newer release is seen. Returns the version
    announced, or None when there is nothing new to announce.
    """
    from app.services import notifications

    status = await updateStatus(conn)
    latest = status["latest"]
    if not status["updateAvailable"] or not latest:
        return None
    announced = await conn.fetchval("SELECT value FROM app_settings WHERE key = $1", ANNOUNCED_SETTING)
    if announced == latest:
        return None
    await notifications.create_notification(
        type=notifications.APP_UPDATE,
        title=f"Kinora {latest} is available",
        message=f"This server runs {status['version']}. Settings, System Status has the release notes.",
        severity=notifications.SEVERITY_INFO,
        data={"version": latest, "release_url": status["releaseUrl"]},
    )
    await conn.execute(
        """
        INSERT INTO app_settings (key, value, value_type, is_encrypted, category, description)
        VALUES ($1, $2, 'string', FALSE, 'system', 'Newest Kinora release already announced')
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()
        """,
        ANNOUNCED_SETTING,
        latest,
    )
    return latest
