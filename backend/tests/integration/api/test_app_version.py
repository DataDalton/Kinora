"""Version comparison for the update notice."""

import pytest

from app.services import app_version


@pytest.mark.parametrize(
    "candidate, current, expected",
    [
        ("0.2.0", "0.1.0", True),
        ("v0.1.1", "0.1.0", True),
        ("0.1.0", "0.1.0", False),
        # A build after a tag counts as that tag until the next release.
        ("0.1.0", "0.1.0+5.g34150fc", False),
        ("0.2.0", "0.1.0+5.g34150fc", True),
        ("1.0.0", "1.0.0-beta.2", True),
        ("1.0.0-beta.10", "1.0.0-beta.2", True),
        ("1.0.0-beta", "1.0.0-alpha", True),
        ("0.9.0", "0.10.0", False),
        # A development build or an unreadable release is never compared.
        ("0.2.0", "dev", False),
        ("latest", "0.1.0", False),
        (None, "0.1.0", False),
    ],
)
def test_is_newer(candidate, current, expected):
    assert app_version.isNewer(candidate, current) is expected


async def test_an_update_is_announced_once(pool, monkeypatch):
    from app.services import notifications

    announced = []

    async def recordNotification(**fields):
        announced.append(fields)

    async def release(repository):
        return {"version": "9.0.0", "releaseUrl": "https://example.invalid/r", "publishedAt": None, "notes": "Notes"}

    monkeypatch.setattr(notifications, "create_notification", recordNotification)
    monkeypatch.setattr(app_version.android_app, "latestRelease", release)
    monkeypatch.setattr(app_version.settings, "APP_VERSION", "1.0.0")
    try:
        async with pool.acquire() as conn:
            assert await app_version.announceUpdate(conn) == "9.0.0"
            assert await app_version.announceUpdate(conn) is None
        assert len(announced) == 1 and announced[0]["type"] == notifications.APP_UPDATE
        assert announced[0]["title"] == "Kinora 9.0.0 is available"
        assert notifications.notificationUrl(notifications.APP_UPDATE, {}) == notifications.SYSTEM_STATUS_PATH
    finally:
        await pool.execute("DELETE FROM app_settings WHERE key = $1", app_version.ANNOUNCED_SETTING)
