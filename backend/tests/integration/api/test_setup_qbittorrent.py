"""The qBittorrent login from setup lands on the client already registered for that address, so the bundled qBittorrent never shows as two clients with different passwords."""

import pytest

from app.api.v1.endpoints.setup import QBittorrentSetupRequest, saveQbittorrentClient
from app.core.security import decrypt_value, encrypt_value


@pytest.fixture
async def noClients(pool):
    """Start without a download client and remove the ones a test created."""
    assert await pool.fetchval("SELECT COUNT(*) FROM download_clients") == 0
    yield
    await pool.execute("DELETE FROM download_clients")


def _request(host: str = "gluetun", password: str = "new password") -> QBittorrentSetupRequest:
    return QBittorrentSetupRequest(name="qBittorrent", host=host, port=8080, username="admin", password=password)


async def test_setup_updates_the_bundled_client(pool, noClients):
    bundledId = await pool.fetchval(
        "INSERT INTO download_clients (name, client_type, host, port, username, encrypted_password, use_ssl, "
        "is_enabled, is_default, test_status) VALUES ('qBittorrent (bundled)', 'qbittorrent', 'gluetun', 8080, "
        "'admin', $1, FALSE, TRUE, TRUE, 'untested') RETURNING id",
        encrypt_value("old password"),
    )
    async with pool.acquire() as conn:
        savedId = await saveQbittorrentClient(conn, _request(), encrypt_value("new password"))

    rows = await pool.fetch("SELECT id, name, is_default, encrypted_password, test_status FROM download_clients")
    assert savedId == bundledId
    assert len(rows) == 1
    assert rows[0]["name"] == "qBittorrent (bundled)"
    assert rows[0]["is_default"] is True
    assert rows[0]["test_status"] == "success"
    assert decrypt_value(rows[0]["encrypted_password"]) == "new password"


async def test_setup_adds_a_client_at_another_address_as_the_default(pool, noClients):
    bundledId = await pool.fetchval(
        "INSERT INTO download_clients (name, client_type, host, port, username, encrypted_password, use_ssl, "
        "is_enabled, is_default, test_status) VALUES ('qBittorrent (bundled)', 'qbittorrent', 'gluetun', 8080, "
        "'admin', $1, FALSE, TRUE, TRUE, 'untested') RETURNING id",
        encrypt_value("old password"),
    )
    async with pool.acquire() as conn:
        savedId = await saveQbittorrentClient(conn, _request(host="seedbox"), encrypt_value("new password"))

    defaults = {
        row["id"]: row["is_default"] for row in await pool.fetch("SELECT id, is_default FROM download_clients")
    }
    assert defaults == {bundledId: False, savedId: True}
