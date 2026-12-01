"""The single automation settings loader, the shared free space rule, the secret helpers and the FlareSolverr health check."""

import json
from collections import namedtuple

import pytest

from app.core import security
from app.core.config import settings
from app.services import automation_settings, seeding_rules
from app.services.automation_settings import (
    BYTES_PER_GB,
    DISK_FREE_UNITS,
    AutomationSettings,
    automationLimits,
    mergeAutomation,
)

DiskUsage = namedtuple("DiskUsage", "total used free")

# What first-run setup stored on the bundled client before the loader merged defaults.
SETUP_STORED = {"gluetun_enabled": True, "gluetun_url": "http://gluetun:8000"}


class FakeConn:
    """Answers app_settings reads from a dict of key to (value, is_encrypted)."""

    def __init__(self, rows=None, fetchvalValue=None):
        self.rows = rows or {}
        self.fetchvalValue = fetchvalValue

    async def fetchrow(self, query, *args):
        key = args[0] if args else None
        if key in self.rows:
            value, encrypted = self.rows[key]
            return {"value": value, "is_encrypted": encrypted}
        return None

    async def fetchval(self, query, *args):
        return self.fetchvalValue


def test_partial_stored_settings_read_the_vpn_switches_as_on():
    merged = mergeAutomation(SETUP_STORED)
    assert merged["vpn_kill_switch_enabled"] is True
    assert merged["vpn_port_sync_enabled"] is True
    assert merged == {**AutomationSettings().model_dump(), **SETUP_STORED}


def test_a_json_string_row_is_decoded_once_in_the_loader():
    stored = {**SETUP_STORED, "vpn_kill_switch_enabled": False, "gluetun_api_key": "encrypted"}
    merged = mergeAutomation(json.dumps(stored))
    assert merged["vpn_kill_switch_enabled"] is False
    assert merged["gluetun_api_key"] == "encrypted"


def test_invalid_stored_values_fall_back_to_their_defaults():
    merged = mergeAutomation(
        {
            "mesh_forwarded_port": 70000,
            "vpn_forwarded_port": 51413,
            "disk_min_free_unit": "percent",
            "disk_min_free_gb": 90,
        }
    )
    assert merged["mesh_forwarded_port"] is None
    assert merged["vpn_forwarded_port"] == 51413
    assert merged["disk_min_free_unit"] == "percent"
    assert merged["disk_min_free_gb"] == AutomationSettings().disk_min_free_gb


def test_the_gluetun_url_default_is_the_configured_one():
    assert mergeAutomation(None)["gluetun_url"] == settings.GLUETUN_URL


def test_limits_are_served_from_the_model_bounds():
    limits = automationLimits()
    assert limits["fields"]["rare_seed_threshold"] == {"min": 1, "max": 30}
    assert limits["fields"]["mesh_forwarded_port"] == {"min": 1, "max": 65535}
    assert limits["disk_min_free_by_unit"] == automation_settings.DISK_FREE_UNITS


def test_the_model_rejects_values_outside_the_served_ranges():
    with pytest.raises(ValueError):
        AutomationSettings(rare_seed_threshold=31)
    with pytest.raises(ValueError):
        AutomationSettings(disk_min_free_unit="percent", disk_min_free_gb=60)
    with pytest.raises(ValueError):
        AutomationSettings(offpeak_days=[7])
    AutomationSettings(disk_min_free_unit="gb", disk_min_free_gb=60)


def _withDisk(monkeypatch, total, free):
    monkeypatch.setattr(seeding_rules.shutil, "disk_usage", lambda path: DiskUsage(total, total - free, free))


def test_free_space_honors_the_percent_unit(monkeypatch):
    _withDisk(monkeypatch, total=1000 * BYTES_PER_GB, free=50 * BYTES_PER_GB)
    automation = mergeAutomation({"disk_pause_enabled": True, "disk_min_free_unit": "percent", "disk_min_free_gb": 10})
    # Fifty GB is plenty in gigabytes but only five percent of this disk.
    assert seeding_rules.hasFreeSpace("/any", automation) is False
    assert seeding_rules.hasFreeSpace("/any", {**automation, "disk_min_free_unit": "gb"}) is True


def test_free_space_counts_the_release_size(monkeypatch):
    _withDisk(monkeypatch, total=1000 * BYTES_PER_GB, free=30 * BYTES_PER_GB)
    automation = mergeAutomation({"disk_pause_enabled": True, "disk_min_free_unit": "gb", "disk_min_free_gb": 10})
    assert seeding_rules.hasFreeSpace("/any", automation, 15 * BYTES_PER_GB) is True
    assert seeding_rules.hasFreeSpace("/any", automation, 25 * BYTES_PER_GB) is False
    assert seeding_rules.hasFreeSpace("/any", {**automation, "disk_pause_enabled": False}, 25 * BYTES_PER_GB)


def test_the_seeding_rule_measures_each_download_filesystem_once(monkeypatch, tmp_path):
    from types import SimpleNamespace

    first, second = tmp_path / "movies", tmp_path / "shows"
    first.mkdir()
    second.mkdir()
    seen = []
    monkeypatch.setattr(seeding_rules.shutil, "disk_usage", lambda path: seen.append(path) or DiskUsage(100, 100, 0))
    torrents = [
        SimpleNamespace(hash="a", progress=0.5, save_path=str(first)),
        SimpleNamespace(hash="b", progress=0.2, save_path=str(second)),
        # Finished torrents and save paths the backend cannot see are never paused for space.
        SimpleNamespace(hash="c", progress=1.0, save_path=str(first)),
        SimpleNamespace(hash="d", progress=0.1, save_path=str(tmp_path / "not-mounted")),
    ]
    automation = mergeAutomation({"disk_pause_enabled": True})
    assert seeding_rules.SeedingRulesEngine()._check_disk_low(torrents, automation) == {"a", "b"}
    # Both folders sit on one filesystem, which is measured once per cycle.
    assert seen == [str(first)]
    assert (
        seeding_rules.SeedingRulesEngine()._check_disk_low(torrents, {**automation, "disk_pause_enabled": False})
        == set()
    )


def test_min_free_label_names_the_unit():
    assert seeding_rules.minFreeLabel(mergeAutomation({"disk_min_free_unit": "gb", "disk_min_free_gb": 20})) == "20 GB"
    assert seeding_rules.minFreeLabel(mergeAutomation({"disk_min_free_unit": "percent"})) == "10%"


def test_low_disk_pausing_is_on_at_ten_percent_until_an_administrator_changes_it():
    defaults = mergeAutomation(None)
    assert defaults["disk_pause_enabled"] is True
    assert defaults["disk_min_free_unit"] == "percent"
    assert defaults["disk_min_free_gb"] == DISK_FREE_UNITS["percent"]["default"] == 10
    assert seeding_rules.minFreeLabel(defaults) == "10%"
    # A choice an administrator saved is kept.
    assert mergeAutomation({"disk_pause_enabled": False})["disk_pause_enabled"] is False


def test_one_cipher_serves_every_secret_reader():
    from app.services import web_push
    from app.services.indexers.custom import privatelink

    encrypted = security.encrypt_value("secret")
    assert privatelink.decryptText(encrypted) == "secret"
    assert security.decrypt_value(privatelink.encryptText("other")) == "other"
    assert web_push.secretCipher is security.secretCipher


async def test_secret_setting_prefers_the_stored_value_then_the_environment():
    stored = FakeConn({"key": (security.encrypt_value("from-db"), True)})
    assert await security.getSecretSetting(stored, "key", "from-env") == "from-db"
    assert await security.getSecretSetting(FakeConn(), "key", "from-env") == "from-env"
    assert await security.getSecretSetting(FakeConn({"key": ("", False)}), "key", None) is None
    unreadable = FakeConn({"key": ("not-a-token", True)})
    assert await security.getSecretSetting(unreadable, "key", "from-env") == "from-env"


async def test_the_tmdb_key_reader_falls_back_to_the_environment(monkeypatch):
    from app.services.metadata.tmdb import tmdbApiKey

    monkeypatch.setattr(settings, "TMDB_API_KEY", "env-key")
    assert await tmdbApiKey(FakeConn()) == "env-key"


async def test_flaresolverr_health_follows_the_url_the_client_uses(monkeypatch):
    from app.services.cloudflare.flaresolverr import flaresolverr
    from app.services.system_health import SystemHealthMonitor

    # A flaresolverr_url row in app_settings is not read by the client, so it does not count.
    conn = FakeConn(fetchvalValue="http://flaresolverr:8191")
    monkeypatch.setattr(flaresolverr, "api_url", None)
    assert (await SystemHealthMonitor().checkExternalApis(conn))["flaresolverr"]["status"] == "not_configured"
    monkeypatch.setattr(flaresolverr, "api_url", "http://flaresolverr:8191")

    async def answers():
        return True

    monkeypatch.setattr(flaresolverr, "test_connection", answers)
    assert (await SystemHealthMonitor().checkExternalApis(conn))["flaresolverr"]["status"] == "healthy"


async def test_flaresolverr_health_reports_a_configured_service_that_does_not_answer(monkeypatch):
    from app.services.cloudflare.flaresolverr import flaresolverr
    from app.services.system_health import SystemHealthMonitor

    async def silent():
        return False

    monkeypatch.setattr(flaresolverr, "api_url", "http://flaresolverr:8191")
    monkeypatch.setattr(flaresolverr, "test_connection", silent)
    result = (await SystemHealthMonitor().checkExternalApis(FakeConn()))["flaresolverr"]
    assert result["status"] == "error"
    assert result["message"] == "Not responding"
