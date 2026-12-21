"""Automation settings read through one loader, so a fresh install enforces the VPN switches the page shows, plus setup status and the served ranges."""

import json

import pytest

from app.core.config import settings
from app.services.automation_settings import AutomationSettings, automationLimits
from app.services.download_clients.base import TorrentState
from tests.integration.apiSupport import fakeClient, makeTorrent, systemAdminClient  # noqa: F401

HASH = "d" * 40


class FakeGluetun:
    """A gluetun control server whose tunnel is down."""

    async def get_port_forwarding_mode(self):
        return "automatic"

    async def get_forwarded_port(self):
        return None

    async def get_vpn_status(self):
        return "stopped"

    async def get_public_ip(self):
        return None


@pytest.fixture
async def noClients(pool):
    """Start without a download client and remove the ones a test created."""
    assert await pool.fetchval("SELECT COUNT(*) FROM download_clients") == 0
    yield
    await pool.execute("DELETE FROM download_clients")
    await pool.execute("DELETE FROM notifications WHERE type LIKE 'vpn_%'")


async def _insertClient(pool, automation) -> int:
    return await pool.fetchval(
        "INSERT INTO download_clients (name, client_type, host, port, encrypted_password, use_ssl, is_enabled, "
        "is_default, test_status, automation_settings) VALUES ('test client', 'qbittorrent', 'h', 8080, 'pw', "
        "FALSE, TRUE, TRUE, 'untested', $1::jsonb) RETURNING id",
        automation,
    )


async def _killSwitchEngages(fakeClient, monkeypatch) -> bool:
    from app.services import gluetun
    from app.services.seeding import get_global_seed_defaults
    from app.services.seeding_rules import VPNKILL_TAG, SeedingRulesEngine

    async def fakeGluetunClient():
        return FakeGluetun()

    async def noPublicIp():
        return None

    monkeypatch.setattr(gluetun, "get_gluetun_client", fakeGluetunClient)
    monkeypatch.setattr(gluetun, "get_kinora_public_ip", noPublicIp)
    fakeClient.torrents = {HASH: makeTorrent(HASH, "Active", state=TorrentState.DOWNLOADING)}
    automation = (await get_global_seed_defaults())["automation"]
    await SeedingRulesEngine()._apply_vpn_safety(fakeClient, automation)
    return any(call[1] == (HASH, [VPNKILL_TAG]) for call in fakeClient.called("set_tags"))


async def test_the_bundled_client_enforces_the_kill_switch_without_a_save(pool, noClients, fakeClient, monkeypatch):
    from app.api.v1.endpoints.setup import ensure_bundled_download_client

    monkeypatch.setattr(settings, "QBITTORRENT_AUTOCONFIG", True)
    await ensure_bundled_download_client()
    assert await pool.fetchval("SELECT COUNT(*) FROM download_clients") == 1
    assert await _killSwitchEngages(fakeClient, monkeypatch)


async def test_a_row_stored_as_a_json_string_still_enforces_the_kill_switch(pool, noClients, fakeClient, monkeypatch):
    # First-run setup used to store the dict pre-encoded, which the jsonb codec kept as a JSON string.
    await _insertClient(pool, json.dumps({"gluetun_enabled": True, "gluetun_url": "http://gluetun:8000"}))
    assert await _killSwitchEngages(fakeClient, monkeypatch)


async def test_a_saved_off_switch_is_respected(pool, noClients, fakeClient, monkeypatch):
    await _insertClient(pool, {"vpn_kill_switch_enabled": False})
    assert not await _killSwitchEngages(fakeClient, monkeypatch)


async def test_settings_without_a_client_serve_defaults_limits_and_rule_defaults(noClients, systemAdminClient):
    body = (await systemAdminClient.get("/downloads/settings")).json()
    assert body["configured"] is False
    assert body["automation"] == AutomationSettings().model_dump()
    assert body["automation_limits"] == json.loads(json.dumps(automationLimits()))
    assert body["indexer_rule_defaults"] == {"min_ratio": 1.0, "min_seed_minutes": 4320, "enabled": True}


async def test_saving_a_value_outside_the_served_range_is_refused(pool, noClients, systemAdminClient):
    await _insertClient(pool, {})
    automation = {**AutomationSettings().model_dump(), "rare_seed_threshold": 31}
    response = await systemAdminClient.put("/downloads/settings", json={"automation": automation})
    assert response.status_code == 422


async def test_the_mesh_port_reader_drops_an_out_of_range_value(pool, noClients):
    from app.services.mesh.node import MeshNode

    await _insertClient(pool, {"mesh_forwarded_port": 70000})
    node = MeshNode.__new__(MeshNode)
    node.listenPortOverride = None
    async with pool.acquire() as conn:
        assert await node._meshPort(conn) is None


async def test_setup_status_counts_an_environment_tmdb_key(pool, systemAdminClient, monkeypatch):
    assert not await pool.fetchval("SELECT value FROM app_settings WHERE key = 'tmdb_api_key'")
    monkeypatch.setattr(settings, "TMDB_API_KEY", "k" * 32)
    assert (await systemAdminClient.get("/setup/status")).json()["has_tmdb_key"] is True
    monkeypatch.setattr(settings, "TMDB_API_KEY", "")
    assert (await systemAdminClient.get("/setup/status")).json()["has_tmdb_key"] is False


async def test_a_recovered_stalled_download_blocklists_its_release(pool, monkeypatch):
    import datetime

    from app.services import media_status, seeding_rules
    from app.services.seeding_rules import SeedingRulesEngine

    class Client:
        deleted = []

        async def delete_torrent(self, infoHash, delete_files=False):
            self.deleted.append(infoHash)

    async def nothing(*args, **kwargs):
        return None

    monkeypatch.setattr(media_status, "releaseDownloadingStatus", nothing)
    monkeypatch.setattr(seeding_rules, "create_notification", nothing)
    torrent = makeTorrent(HASH, "Stalled release", state=TorrentState.DOWNLOADING)
    torrent.num_complete, torrent.download_speed = 0, 0
    now = datetime.datetime.now()
    state = {"stalled_since": now - datetime.timedelta(hours=3)}
    automation = {"auto_recovery_enabled": True, "stall_timeout_minutes": 5}
    ctx = {"media_type": "movie", "media_id": 987654, "torrent_title": "Stalled release"}
    async with pool.acquire() as conn:
        for _ in range(2):
            assert await SeedingRulesEngine()._handle_stall(conn, Client(), torrent, ctx, automation, state, now)
        rows = await conn.fetch(
            "SELECT release_title, reason FROM blocklist WHERE media_type = 'movie' AND media_id = 987654"
        )
        await conn.execute("DELETE FROM blocklist WHERE media_type = 'movie' AND media_id = 987654")
    assert [(row["release_title"], row["reason"]) for row in rows] == [
        ("Stalled release", "Auto-recovery: download stalled")
    ]
