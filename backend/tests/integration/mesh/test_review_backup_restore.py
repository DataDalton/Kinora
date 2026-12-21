"""The merged settings backup, the seed help scope, members_need_update and ending old keys.

A source instance and a fresh instance each get a database of their own for the module. The tests
run in file order and share that state, as a backup made on the source is imported and restored
on the fresh instance.
"""

import json

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

import app.api.v1.endpoints.mesh as meshApi
from app.services.mesh import backup, keys, membership, reports, versions
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.reviewSupport import connectTo, createDatabase, dropReviewDatabase

PASSWORD = "correct horse battery staple"


@pytest.fixture(scope="module")
def me():
    """This instance's identity, returned by every loadIdentity the mesh API calls, for the whole module."""
    import app.services.gluetun as gluetunModule
    from app.services.mesh import identity as identityModule

    identity = makeIdentity("Self")

    async def loadMe(create=False, conn=None):
        return identity

    async def noGluetun():
        return None

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(meshApi, "loadIdentity", loadMe)
        patch.setattr(identityModule, "loadIdentity", loadMe)
        patch.setattr(gluetunModule, "get_gluetun_client", noGluetun)
        yield identity


@pytest.fixture(scope="module")
async def instances(testDatabase, me):
    """Connections to the source and the fresh database, with the source seeded with a mesh, a friend and settings."""
    sourceName, freshName = createDatabase("fes"), createDatabase("fef")
    source, fresh = await connectTo(sourceName), await connectTo(freshName)
    try:
        await source.execute("UPDATE mesh_settings SET public_key = $1 WHERE id = 1", me.publicKey)
        meshId = await membership.createMesh(source, me, "Zq friends")
        friend = makeIdentity("Friend")
        await source.execute(
            "INSERT INTO mesh_members (mesh_id, public_key, display_name, host, port, last_seen_at) "
            "VALUES ($1, $2, 'Friend', '93.184.216.34', 41000, NOW())",
            meshId,
            friend.publicKey,
        )
        await source.execute(
            "INSERT INTO app_settings (key, value, value_type, is_encrypted, category) VALUES "
            "('zfe_plain', 'first', 'string', FALSE, 'system'), "
            "('zfe_token', 'zfe-secret-token', 'string', FALSE, 'system'), "
            "('zfe_hidden', 'zfe-encrypted-value', 'string', TRUE, 'system')"
        )
        await fresh.execute(
            "INSERT INTO app_settings (key, value, value_type, is_encrypted, category) "
            "VALUES ('zfe_token', 'fresh-token', 'string', FALSE, 'system')"
        )
        yield {"source": source, "fresh": fresh, "meshId": meshId, "friend": friend, "state": {}}
    finally:
        await source.close()
        await fresh.close()
        dropReviewDatabase(sourceName)
        dropReviewDatabase(freshName)


async def refused(coroutine):
    """The refusal text when coroutine raises a refusal, None when it succeeds."""
    try:
        await coroutine
    except (HTTPException, backup.BackupError, keys.MeshKeyError) as e:
        return str(getattr(e, "detail", e))
    return None


def routePaths():
    return {(sorted(r.methods)[0], r.path) for r in meshApi.router.routes}


async def createFile(conn):
    return await meshApi.create_backup(meshApi.BackupCreate(password=PASSWORD), None, conn)


def test_backup_endpoints_are_one_import_and_the_held_file():
    paths = routePaths()
    assert ("POST", "/identity/backup") not in paths and ("POST", "/identity/restore") not in paths
    assert ("GET", "/backup/file") not in paths
    assert ("POST", "/backup/import") in paths and ("GET", "/backup/held/{ownerKey}") in paths
    assert ("POST", "/identity/revoke-retired") in paths


def test_short_backup_password_is_refused():
    with pytest.raises(ValidationError):
        meshApi.BackupCreate(password="short")


async def test_backup_file_holds_key_meshes_and_settings_without_secrets(instances, me):
    source = instances["source"]
    await source.execute("UPDATE mesh_settings SET backup_store = TRUE, backup_include_key = FALSE WHERE id = 1")
    made = await createFile(source)
    envelope, payload = backup.decrypt(made["backup"], PASSWORD)
    identity = payload.get("identity") or {}
    assert identity.get("private_key") and envelope["owner"] == me.publicKey
    meshes = identity.get("meshes") or []
    assert len(meshes) == 1 and meshes[0]["peers"][0]["key"] == instances["friend"].publicKey, meshes
    plain = {r["key"]: r.get("value") for r in payload["tables"].get("app_settings", [])}
    assert plain.get("zfe_plain") == "first"
    text = json.dumps(payload)
    assert "zfe_token" not in plain and "zfe-secret-token" not in text and "zfe-encrypted-value" not in text
    assert made["filename"].startswith("kinora-backup-")
    own = await backup.ownBackup(source)
    ownEnvelope, ownPayload = backup.decrypt(own["blob"], PASSWORD)
    assert ownPayload["tables"]["app_settings"] == payload["tables"]["app_settings"]
    assert ownEnvelope["serial"] == envelope["serial"] == made["serial"]
    assert ownPayload["identity"] is None and made["includes_key"] is False


async def test_copy_for_friends_is_the_file_when_the_key_is_included(instances):
    source = instances["source"]
    await source.execute("UPDATE mesh_settings SET backup_include_key = TRUE WHERE id = 1")
    try:
        withKey = await createFile(source)
        own = await backup.ownBackup(source)
        assert own["blob"] == withKey["backup"]
    finally:
        await source.execute("UPDATE mesh_settings SET backup_include_key = FALSE WHERE id = 1")


async def test_friends_switch_controls_keeping_settings_with_friends(instances):
    source, meshId = instances["source"], instances["meshId"]
    off = meshApi.BackupSettingsUpdate(
        backup_store=False, backup_hold=False, backup_hold_cap_kb=2048, backup_include_key=False
    )
    await meshApi.update_backup_settings(off, None, source)
    view = await meshApi.backup_state(None, source)
    settings = await reports.featureSettings(source)
    assert view["settings"]["backup_store"] is False
    assert not reports.backupSwitchIn({**settings, "enabled": True}, {}, "backup", meshId)
    fileOff = await createFile(source)
    assert backup.decrypt(fileOff["backup"], PASSWORD)[1][
        "identity"
    ], "a backup file is still made with the switch off"
    on = meshApi.BackupSettingsUpdate(
        backup_store=True, backup_hold=False, backup_hold_cap_kb=2048, backup_include_key=False
    )
    await meshApi.update_backup_settings(on, None, source)
    settings = await reports.featureSettings(source)
    assert reports.backupSwitchIn({**settings, "enabled": True}, {}, "backup", meshId)


async def test_import_installs_the_key_and_queues_rejoins_without_settings(instances, me):
    source, fresh, state = instances["source"], instances["fresh"], instances["state"]
    fileText = (await createFile(source))["backup"]
    state["fileText"] = fileText
    state["fileSerial"] = json.loads(fileText)["serial"]
    wrong = await refused(
        meshApi.import_backup(meshApi.BackupImport(backup=fileText, password="not the password at all"), None, fresh)
    )
    assert wrong is not None and "password" in wrong.lower(), wrong
    assert await fresh.fetchval("SELECT public_key FROM mesh_settings WHERE id = 1") != me.publicKey
    imported = await meshApi.import_backup(meshApi.BackupImport(backup=fileText, password=PASSWORD), None, fresh)
    assert await fresh.fetchval("SELECT public_key FROM mesh_settings WHERE id = 1") == me.publicKey, imported
    assert imported["installed"] == 1 and await fresh.fetchval("SELECT COUNT(*) FROM mesh_join_requests") == 1
    assert imported["fetch_requested"] and await backup.fetchRequested(fresh)
    assert await fresh.fetchval("SELECT COUNT(*) FROM app_settings WHERE key = 'zfe_plain'") == 0
    assert imported["serial"] == state["fileSerial"]


async def test_restore_previews_and_applies_the_newer_copy_from_friends(instances, me):
    source, fresh, state = instances["source"], instances["fresh"], instances["state"]
    restoreFile = meshApi.BackupRestore(source="file", backup=state["fileText"], password=PASSWORD)
    shownFile = await meshApi.preview_restore(restoreFile, None, fresh)
    assert "identity" not in shownFile["plan"]
    added = {
        tuple(a["key"]): a["values"]
        for t in shownFile["plan"]["tables"]
        if t["table"] == "app_settings"
        for a in t["added"]
    }
    assert added.get(("zfe_plain",), {}).get("value") == "first", added

    await source.execute("UPDATE app_settings SET value = 'second' WHERE key = 'zfe_plain'")
    await createFile(source)
    newer = await backup.ownBackup(source)
    holder = makeIdentity("Holder")
    stored = await backup.storeFetched(fresh, me.publicKey, holder.publicKey, newer["serial"], newer["blob"])
    view = await meshApi.backup_state(None, fresh)
    assert stored and view["fetch"]["serial"] > state["fileSerial"]
    restoreMembers = meshApi.BackupRestore(source="members", password=PASSWORD)
    shown = await meshApi.preview_restore(restoreMembers, None, fresh)
    added = {
        tuple(a["key"]): a["values"]
        for t in shown["plan"]["tables"]
        if t["table"] == "app_settings"
        for a in t["added"]
    }
    assert added.get(("zfe_plain",), {}).get("value") == "second", added
    assert await refused(meshApi.apply_restore(restoreMembers, None, fresh)) is not None, "an unconfirmed restore ran"
    done = await meshApi.apply_restore(
        meshApi.BackupRestore(source="members", password=PASSWORD, digest=shown["digest"], confirm=True), None, fresh
    )
    assert done["added"] >= 1 and "identity" not in done, done
    assert await fresh.fetchval("SELECT value FROM app_settings WHERE key = 'zfe_plain'") == "second"
    assert await fresh.fetchval("SELECT value FROM app_settings WHERE key = 'zfe_token'") == "fresh-token"


async def test_friend_copy_saved_as_a_file_installs_nothing(instances):
    source, fresh, meshId, friend = instances["source"], instances["fresh"], instances["meshId"], instances["friend"]
    copyText = (await backup.ownBackup(source))["blob"]
    await source.execute(
        "INSERT INTO mesh_backup_held (owner_key, mesh_id, serial, blob, size, stored_at, expires_at) "
        "VALUES ($1, $2, $3, $4, $5, NOW(), NOW() + INTERVAL '1 day')",
        friend.publicKey,
        meshId,
        7,
        copyText,
        len(copyText),
    )
    held = await meshApi.held_backup_file(friend.publicKey, None, source)
    assert held["backup"] == copyText and held["filename"].endswith(".json")
    opened = await meshApi.import_backup(meshApi.BackupImport(backup=copyText, password=PASSWORD), None, fresh)
    assert opened["identity"] is None and opened["installed"] is None


async def test_instance_in_a_mesh_keeps_its_key_on_import(instances, me):
    source = instances["source"]
    other = makeIdentity("Other")
    otherText = backup.encrypt(
        {"tables": {}, "identity": await keys.backupPayload(source, other)}, other.publicKey, PASSWORD
    )
    result = await meshApi.import_backup(meshApi.BackupImport(backup=otherText, password=PASSWORD), None, source)
    assert result["installed"] is None and "belongs to a mesh" in (result["identity"] or {}).get("reason", ""), result
    assert await source.fetchval("SELECT public_key FROM mesh_settings WHERE id = 1") == me.publicKey


def serveBody(**changes):
    body = dict(
        serve_mode="invite",
        raise_upload_slots=True,
        seed_help_mode="invite",
        seed_help_scope="present",
        seed_help_rare=False,
        seed_help_max_torrents=5,
        seed_help_upload_cap_gb=None,
        seed_help_stop_hours=None,
        seed_help_stop_ratio=None,
        seed_help_stop_action="pause",
    )
    body.update(changes)
    return body


@pytest.mark.parametrize(
    "body",
    [
        {k: v for k, v in serveBody().items() if k != "seed_help_scope"},
        serveBody(seed_help_scope="everything"),
    ],
    ids=["missing scope", "unknown scope"],
)
def test_serve_update_needs_a_known_scope(body):
    with pytest.raises(ValidationError):
        meshApi.ServeUpdate(**body)


async def test_seed_help_scope_saves_and_shows_in_the_overview(instances):
    source = instances["source"]
    await meshApi.update_serving(meshApi.ServeUpdate(**serveBody(seed_help_scope="present")), None, source)
    overview = await meshApi.mesh_overview(None, source)
    serving = await meshApi.serving_state(None, source)
    assert overview["serve"].get("seed_help_scope") == "present", overview["serve"]
    assert serving["seed_help_scope"] == "present" and [o["value"] for o in serving["seed_help_scopes"]] == [
        "present",
        "library",
    ]
    await meshApi.update_serving(meshApi.ServeUpdate(**serveBody(seed_help_scope="library")), None, source)
    assert (await meshApi.serving_state(None, source))["seed_help_scope"] == "library"


async def test_mesh_detail_reports_members_needing_an_update(instances, monkeypatch):
    source, meshId = instances["source"], instances["meshId"]
    detail = await meshApi.mesh_detail(meshId, None, source)
    assert detail.get("members_need_update") == 0, detail.get("members_need_update")

    async def two(conn, mesh):
        return 2 if mesh == meshId else 0

    monkeypatch.setattr(versions, "membersNeedingUpdate", two)
    detail = await meshApi.mesh_detail(meshId, None, source)
    assert detail.get("members_need_update") == 2


async def test_rotation_leaves_one_old_key_to_end(instances):
    source = instances["source"]
    overview = await meshApi.mesh_overview(None, source)
    assert overview.get("pending_revocations") == 0
    rotated = await meshApi.rotate_identity(None, source)
    assert "resigned" in rotated, rotated
    assert (await meshApi.mesh_overview(None, source))["pending_revocations"] == 1
    ended = await meshApi.revoke_retired_keys(None, source)
    assert ended.get("keys") == 1 and ended.get("meshes") == 1, ended
    assert (await meshApi.mesh_overview(None, source))["pending_revocations"] == 0
    assert (await meshApi.revoke_retired_keys(None, source)).get("keys") == 0
