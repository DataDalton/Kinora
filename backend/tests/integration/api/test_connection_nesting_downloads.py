"""
The download, indexer, backup, status and party paths hold no pool connection while they take a second
one, talk to the download client or an indexer, or run pg_dump.
"""

import pytest

from app.api.v1.endpoints import downloads
from app.core.cache import cacheDelete
from app.services.download_clients.base import TorrentState
from app.services.indexers.custom import registry
from tests.helpers.connectionNesting import recordConnectionNesting
from tests.integration.api.test_indexers_api import (  # noqa: F401
    cleanIndexers,
    createIndexer,
    fakeTorznab,
    torznabBody,
)
from tests.integration.apiSupport import fakeClient, makeTorrent, systemAdminClient  # noqa: F401

HASH_A = "d" * 40
MAGNET = "magnet:?xt=urn:btih:" + "e" * 40 + "&dn=Nesting.Movie.2021.1080p.WEB-DL.x264-GRP"


@pytest.fixture(autouse=True)
async def freshDownloads(pool):
    await cacheDelete(downloads.SNAPSHOT_TORRENTS_KEY)
    yield
    await cacheDelete(downloads.SNAPSHOT_TORRENTS_KEY)
    await pool.execute("DELETE FROM download_history WHERE torrent_hash IN ($1, $2)", HASH_A, "e" * 40)


def assertNothingHeld(recorder) -> None:
    assert not recorder.findings, recorder.describe()


async def test_download_routes_hold_no_connection_while_they_reach_the_client(
    systemAdminClient, fakeClient, pool  # noqa: F811
):
    fakeClient.torrents = {HASH_A: makeTorrent(HASH_A, "Nesting", state=TorrentState.SEEDING, progress=1.0)}
    historyId = await pool.fetchval(
        "INSERT INTO download_history (torrent_hash, media_type, media_id, torrent_title, indexer, status, "
        "magnet_link) VALUES ($1, 'movie', 7, 'Nesting', 'YTS', 'import_failed', $2) RETURNING id",
        HASH_A,
        MAGNET,
    )
    with recordConnectionNesting() as recorder:
        assert (await systemAdminClient.get("/downloads/torrents?fresh=true")).status_code == 200
        assert (await systemAdminClient.get(f"/downloads/torrents/{HASH_A}")).status_code == 200
        assert (await systemAdminClient.post(f"/downloads/sources/{historyId}/re-add")).status_code == 200
        added = await systemAdminClient.post("/downloads/add", json={"url": MAGNET, "media_type": "movie"})
        assert added.status_code == 200, added.text
        assert (await systemAdminClient.get("/downloads/connection-safety")).status_code == 200
        assert (await systemAdminClient.delete(f"/downloads/torrents/{HASH_A}")).status_code == 200
    assertNothingHeld(recorder)


async def test_indexer_routes_reload_and_test_without_a_second_connection(
    apiClient, cleanIndexers, fakeTorznab  # noqa: F811
):
    with recordConnectionNesting() as recorder:
        originalRequest = fakeTorznab.request

        async def request(method, url, params=None, **kwargs):
            recorder.note("httpWhileHeld", url)
            return await originalRequest(method, url, params=params, **kwargs)

        fakeTorznab.request = request
        created = await createIndexer(apiClient)
        indexerId = created["id"]
        updated = await apiClient.put(f"/indexers/{indexerId}", json=torznabBody(name="Test Renamed"))
        assert updated.status_code == 200, updated.text
        assert (
            await apiClient.patch(f"/indexers/{indexerId}/toggles", json={"enable_search": False})
        ).status_code == 200
        tested = await apiClient.post(f"/indexers/{indexerId}/test", json={"query": "Example Movie"})
        assert tested.status_code == 200, tested.text
        assert tested.json()["ok"] is True
        unsaved = await apiClient.post("/indexers/test", json=torznabBody(name="Test Unsaved", id=indexerId))
        assert unsaved.status_code == 200
        assert (await apiClient.delete(f"/indexers/{indexerId}")).status_code == 200
    assertNothingHeld(recorder)


async def test_the_backup_download_and_status_hold_no_connection_during_outside_work(systemAdminClient):  # noqa: F811
    with recordConnectionNesting() as recorder:
        exported = await systemAdminClient.post("/admin/backups/download", json={"password": "a password"})
        assert exported.status_code == 200, exported.text
        await cacheDelete("health:system_status")
        assert (await systemAdminClient.get("/system/status/")).status_code == 200
    assertNothingHeld(recorder)


async def test_services_reached_with_a_held_connection_read_through_it(pool):
    from app.core.webtransport import accountPermissionsMany
    from app.services import notifications
    from app.services.download_clients.qbittorrent import get_qbittorrent_client
    from app.services.gluetun import get_gluetun_client
    from app.services.playback import history
    from app.services.watch_party.guest_playback import endGuestSessions

    with recordConnectionNesting() as recorder:
        async with pool.acquire() as conn:
            stored = await notifications.create_notification(
                "connection_nesting_test", "Nesting check", None, notifications.SEVERITY_INFO, conn=conn
            )
            await accountPermissionsMany([1], conn)
            await history.sessionEnded(None, "00000000-0000-0000-0000-000000000000", None, history.END_VIEWER, conn)
            await endGuestSessions([], history.END_ADMIN, conn)
            await registry.notifyChanged(conn)
            await get_qbittorrent_client(conn)
            await get_gluetun_client(conn)
    await pool.execute("DELETE FROM notifications WHERE type = 'connection_nesting_test'")
    assert stored is not None
    assertNothingHeld(recorder)
