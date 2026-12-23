"""Covers the mesh settings API over HTTP, with the overview and read views, each settings update and its bounds, meshes and pause.

Every test puts mesh_settings back as it was and deletes the meshes it created. gluetun is replaced
with nothing, so the overview never reaches the VPN container.
"""

import pytest

import app.api.v1.endpoints.mesh as meshApi
from app.services.indexers.names import BUILTIN_INDEXERS
from tests.integration.apiSupport import restoredRow
from tests.integration.mesh.conftest import selfIdentity  # noqa: F401, the fixture is used by name

FEATURES_ALL_ON = {
    "share_malware": True,
    "use_malware": True,
    "share_dead": True,
    "use_dead": True,
    "share_indexer_status": True,
    "use_indexer_status": True,
    "share_releases": True,
    "use_releases": True,
    "refresh_seeders": True,
    "proactive_split": True,
    "rss_split": True,
    "share_search_cache": True,
    "use_search_cache": True,
}

SERVE_BASE = {
    "serve_mode": "off",
    "raise_upload_slots": False,
    "seed_help_mode": "off",
    "seed_help_scope": "library",
    "seed_help_rare": False,
    "seed_help_max_torrents": 5,
    "seed_help_stop_action": "pause",
}


@pytest.fixture(autouse=True)
async def meshState(pool, monkeypatch, selfIdentity):
    """Restore mesh_settings and drop created meshes and activity after each test, with gluetun absent."""
    from app.services import gluetun

    async def noGluetun():
        return None

    monkeypatch.setattr(gluetun, "get_gluetun_client", noGluetun)
    meshIds = set(row["id"] for row in await pool.fetch("SELECT id FROM meshes"))
    activityMark = await pool.fetchval("SELECT coalesce(max(id), 0) FROM mesh_activity")
    async with restoredRow(pool, "mesh_settings") as before:
        yield before
        created = [row["id"] for row in await pool.fetch("SELECT id FROM meshes") if row["id"] not in meshIds]
        if created:
            await pool.execute("DELETE FROM meshes WHERE id = ANY($1)", created)
        await pool.execute("DELETE FROM mesh_activity WHERE id > $1", activityMark)


async def settingsRow(pool):
    return await pool.fetchrow("SELECT * FROM mesh_settings WHERE id = 1")


async def test_overview_of_a_fresh_install_is_off_with_no_meshes(apiClient):
    response = await apiClient.get("/mesh")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["enabled"] is False
    assert body["global_enabled"] is False
    assert body["meshes"] == []
    assert body["node"]["running"] is False
    assert body["port"] == {"configured": None, "open": False, "state": None, "error": None, "mode": None}
    assert set(body["features"]) == set(meshApi.FEATURE_COLUMNS)
    assert set(body["serve"]) == set(meshApi.SERVE_COLUMNS)


async def test_feature_update_saves_every_switch_and_leaves_the_run_flag(apiClient, pool):
    before = await settingsRow(pool)
    body = {**FEATURES_ALL_ON, "share_malware": False, "use_indexer_status": False}
    response = await apiClient.put("/mesh/features", json=body)
    assert response.status_code == 200
    after = await settingsRow(pool)
    assert all(after[column] == value for column, value in body.items())
    assert after["enabled"] == before["enabled"]


async def test_feature_update_keeps_switches_a_page_leaves_out(apiClient, pool):
    await pool.execute("UPDATE mesh_settings SET share_truth = true, use_hints = false WHERE id = 1")
    response = await apiClient.put("/mesh/features", json=FEATURES_ALL_ON)
    assert response.status_code == 200
    after = await settingsRow(pool)
    assert after["share_truth"] is True
    assert after["use_hints"] is False


async def test_feature_update_treats_every_switch_alike(apiClient, pool):
    await pool.execute("UPDATE mesh_settings SET share_malware = false WHERE id = 1")
    body = dict(FEATURES_ALL_ON)
    body.pop("share_malware")
    assert (await apiClient.put("/mesh/features", json=body)).status_code == 200
    assert (await settingsRow(pool))["share_malware"] is False
    assert (await apiClient.put("/mesh/features", json={"share_malware": "sometimes"})).status_code == 422


async def test_indexer_sharing_lists_builtin_sites_with_a_mesh_status_field(apiClient):
    response = await apiClient.get("/mesh/indexers")
    assert response.status_code == 200
    entries = response.json()
    names = [entry["indexer"] for entry in entries]
    assert all(name in names for name in BUILTIN_INDEXERS)
    assert all("mesh_status" in entry for entry in entries)


async def test_indexer_sharing_choice_is_stored(apiClient, pool):
    name = BUILTIN_INDEXERS[0]
    before = await pool.fetchrow("SELECT * FROM indexer_sharing WHERE indexer = $1", name)
    try:
        for share in (False, True):
            response = await apiClient.put(f"/mesh/indexers/{name}", json={"share": share})
            assert response.status_code == 200
            entry = next(e for e in (await apiClient.get("/mesh/indexers")).json() if e["indexer"] == name)
            assert entry["share"] is share
    finally:
        await pool.execute("DELETE FROM indexer_sharing WHERE indexer = $1", name)
        if before is not None:
            await pool.execute(
                "INSERT INTO indexer_sharing (indexer, share) VALUES ($1, $2)", before["indexer"], before["share"]
            )


async def test_a_private_tracker_is_never_shared(apiClient, pool):
    await pool.execute(
        "INSERT INTO custom_indexers (name, kind, base_url, is_private) VALUES ('Private site', 'torznab', 'https://private.invalid', true)"
    )
    try:
        response = await apiClient.put("/mesh/indexers/Private site", json={"share": True})
        assert response.status_code == 400
        assert await pool.fetchval("SELECT count(*) FROM indexer_sharing WHERE indexer = 'Private site'") == 0
    finally:
        await pool.execute("DELETE FROM custom_indexers WHERE name = 'Private site'")


@pytest.mark.parametrize(
    "path, body",
    [
        ("/mesh/peers", {"have_mode": "invite_global", "peers_mode": "off"}),
        ("/mesh/peers", {"have_mode": "off", "peers_mode": "everyone"}),
        ("/mesh/serve", {**SERVE_BASE, "serve_mode": "everyone"}),
        ("/mesh/serve", {**SERVE_BASE, "seed_help_max_torrents": 0}),
        ("/mesh/serve", {**SERVE_BASE, "seed_help_upload_cap_gb": 0}),
        ("/mesh/serve", {**SERVE_BASE, "seed_help_stop_action": "delete"}),
        ("/mesh/search-cache", {"hours": 0, "manual": True}),
        ("/mesh/global", {"enabled": False, "store_cap_mb": 10241}),
        ("/mesh/global", {"enabled": False, "store_cap_mb": 15}),
        ("/mesh/global/serving", {"mode": "custom", "global_serve_max_peers": 17}),
        ("/mesh/global/serving", {"mode": "custom", "global_serve_upload_kib": 15}),
        ("/mesh/global/serving", {"mode": "fast"}),
        (
            "/mesh/backup/settings",
            {"backup_store": True, "backup_hold": True, "backup_hold_cap_kb": 100, "backup_include_key": False},
        ),
        ("/mesh/settings", {"display_name": "x" * 65}),
        ("/mesh/settings", {"port": 70000}),
    ],
)
async def test_out_of_range_settings_are_refused_and_nothing_changes(apiClient, pool, path, body):
    before = dict(await settingsRow(pool))
    response = await apiClient.put(path, json=body)
    assert response.status_code == 422, response.text
    assert dict(await settingsRow(pool)) == before


async def test_peer_and_serve_modes_are_stored(apiClient, pool):
    assert (
        await apiClient.put("/mesh/peers", json={"have_mode": "invite", "peers_mode": "invite_global"})
    ).status_code == 200
    serve = {**SERVE_BASE, "serve_mode": "invite", "seed_help_upload_cap_gb": None, "seed_help_stop_hours": 48}
    assert (await apiClient.put("/mesh/serve", json=serve)).status_code == 200
    row = await settingsRow(pool)
    assert (row["have_mode"], row["peers_mode"], row["serve_mode"]) == ("invite", "invite_global", "invite")
    assert row["seed_help_upload_cap_gb"] is None
    assert row["seed_help_stop_hours"] == 48


async def test_search_cache_choice_is_stored_and_shown(apiClient, pool):
    assert (await apiClient.put("/mesh/search-cache", json={"hours": 12, "manual": False})).status_code == 200
    cache = (await apiClient.get("/mesh")).json()["search_cache"]
    assert (cache["hours"], cache["manual"]) == (12, False)


async def test_instance_name_is_trimmed_and_unprintable_names_are_refused(apiClient, pool):
    assert (await apiClient.put("/mesh/settings", json={"display_name": "  Living room  "})).status_code == 200
    assert (await settingsRow(pool))["display_name"] == "Living room"
    refused = await apiClient.put("/mesh/settings", json={"display_name": "bad\u0007name"})
    assert refused.status_code == 400
    assert (await settingsRow(pool))["display_name"] == "Living room"
    assert (await apiClient.put("/mesh/settings", json={"display_name": "   "})).status_code == 200
    assert (await settingsRow(pool))["display_name"] is None


async def test_global_space_and_stranger_caps_are_stored_with_their_bounds(apiClient, pool):
    assert (await apiClient.put("/mesh/global", json={"enabled": False, "store_cap_mb": 10240})).status_code == 200
    caps = {
        "mode": "custom",
        "global_serve_max_peers": None,
        "global_serve_max_torrents": 3,
        "global_serve_upload_kib": None,
    }
    assert (await apiClient.put("/mesh/global/serving", json=caps)).status_code == 200
    state = (await apiClient.get("/mesh/global")).json()
    assert state["enabled"] is False
    assert state["store_cap_mb"] == 10240
    assert (state["min_cap_mb"], state["max_cap_mb"]) == (16, 10240)
    assert state["serve_caps"]["global_serve_max_peers"] == {"value": None, "min": 1, "max": 16}
    assert state["serve_caps"]["global_serve_max_torrents"]["value"] == 3
    assert state["serve_caps"]["global_serve_upload_kib"]["max"] == 102400
    assert state["serve_limits"]["mode"] == "custom"
    assert state["status"] is None


async def test_pause_and_resume_keep_the_mesh_off_without_meshes(apiClient, pool):
    paused = await apiClient.put("/mesh/pause", json={"paused": True})
    assert paused.status_code == 200
    assert paused.json() == {"success": True, "enabled": False, "paused": True}
    resumed = await apiClient.put("/mesh/pause", json={"paused": False})
    assert resumed.json()["paused"] is False
    assert resumed.json()["enabled"] is False
    assert (await settingsRow(pool))["paused"] is False


async def test_a_created_mesh_appears_with_this_instance_as_owner(apiClient, pool, selfIdentity):
    await pool.execute("UPDATE mesh_settings SET public_key = $1 WHERE id = 1", selfIdentity.publicKey)
    created = await apiClient.post("/mesh/meshes", json={"name": "Family"})
    assert created.status_code == 200, created.text
    meshId = created.json()["id"]
    overview = (await apiClient.get("/mesh")).json()
    mesh = next(m for m in overview["meshes"] if m["id"] == meshId)
    assert mesh["name"] == "Family"
    assert mesh["is_owner"] is True
    assert mesh["key_ended"] is False
    assert mesh["member_count"] == 1
    assert overview["enabled"] is True
    detail = await apiClient.get(f"/mesh/meshes/{meshId}")
    assert detail.status_code == 200
    assert selfIdentity.publicKey in [member["public_key"] for member in detail.json()["members"]]


async def test_a_mesh_name_must_not_be_empty(apiClient):
    assert (await apiClient.post("/mesh/meshes", json={"name": ""})).status_code == 422


async def test_a_join_code_that_does_not_parse_is_refused(apiClient, pool):
    before = await pool.fetchval("SELECT count(*) FROM meshes")
    response = await apiClient.post("/mesh/join", json={"code": "not-an-invite"})
    assert response.status_code == 400
    assert await pool.fetchval("SELECT count(*) FROM meshes") == before


@pytest.mark.parametrize(
    "path", ["/mesh/meshes/999999", "/mesh/meshes/999999/sharing", "/mesh/preview?mesh_id=999999"]
)
async def test_a_missing_mesh_answers_not_found(apiClient, path):
    assert (await apiClient.get(path)).status_code == 404


@pytest.mark.parametrize(
    "path",
    [
        "/mesh/serving",
        "/mesh/preview",
        "/mesh/reputation",
        "/mesh/hints",
        "/mesh/backup",
        "/mesh/health",
        "/mesh/activity",
        "/mesh/holds",
    ],
)
async def test_read_views_answer_on_an_empty_mesh(apiClient, path):
    response = await apiClient.get(path)
    assert response.status_code == 200, response.text


async def test_hints_need_both_the_media_type_and_id_or_neither(apiClient):
    assert (await apiClient.get("/mesh/hints?media_type=movie")).status_code == 400
    assert (await apiClient.get("/mesh/hints?media_id=3")).status_code == 400
    assert (await apiClient.get("/mesh/hints?media_type=movie&media_id=3")).status_code == 200


async def test_backup_settings_are_stored(apiClient, pool):
    body = {"backup_store": True, "backup_hold": False, "backup_hold_cap_kb": 2048, "backup_include_key": True}
    assert (await apiClient.put("/mesh/backup/settings", json=body)).status_code == 200
    row = await settingsRow(pool)
    assert all(row[column] == value for column, value in body.items())


async def test_key_actions_without_a_key_are_refused(apiClient, monkeypatch):
    async def noIdentity(create=True):
        return None

    monkeypatch.setattr(meshApi, "loadIdentity", noIdentity)
    assert (await apiClient.post("/mesh/identity/rotate")).status_code == 400
    assert (await apiClient.post("/mesh/identity/revoke", json={"confirm": True})).status_code == 400
    assert (await apiClient.post("/mesh/identity/revoke", json={"confirm": False})).status_code == 400


async def test_a_restore_without_a_backup_or_confirmation_is_refused(apiClient):
    body = {"source": "members", "password": "whatever password"}
    assert (await apiClient.post("/mesh/backup/restore/preview", json=body)).status_code == 400
    assert (await apiClient.post("/mesh/backup/restore", json=body)).status_code == 400
    assert (await apiClient.get("/mesh/backup/held/" + "a" * 64)).status_code == 404
