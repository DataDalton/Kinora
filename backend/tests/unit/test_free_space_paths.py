"""The free space check every automatic download path runs before adding a torrent."""

from collections import namedtuple

import pytest

from app.services import automation_settings, seeding_rules

Usage = namedtuple("Usage", "total used free")
GB = 1024**3


@pytest.fixture
def disk(monkeypatch):
    """A download folder with 100 GB of space and 20 GB free, and a 10 GB minimum."""

    async def loadAutomation(conn):
        return automation_settings.mergeAutomation(
            {"disk_pause_enabled": True, "disk_min_free_gb": 10, "disk_min_free_unit": "gb"}
        )

    monkeypatch.setattr(automation_settings, "loadAutomation", loadAutomation)
    monkeypatch.setattr(seeding_rules.shutil, "disk_usage", lambda path: Usage(100 * GB, 80 * GB, 20 * GB))


async def test_a_download_that_fits_is_allowed(disk):
    assert await seeding_rules.folderHasRoom(None, {"download_path": "/kinora/torrents"}, 5 * GB)


async def test_a_download_that_would_cross_the_minimum_is_refused(disk):
    assert not await seeding_rules.folderHasRoom(None, {"download_path": "/kinora/torrents"}, 15 * GB)


async def test_a_download_without_a_folder_or_size_is_not_checked(disk):
    assert await seeding_rules.folderHasRoom(None, None, 500 * GB)
    assert await seeding_rules.folderHasRoom(None, {"download_path": "/kinora/torrents"}, None)
