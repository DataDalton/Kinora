"""The global mesh settings API and the settings backup of transcoding, against the session database.

Covers the global state and update endpoints with their space bounds, the caps and modes API,
the backup settings that leave backup_copies alone, and a backup of transcoding profiles and
rules whose restore matches by name, adds and changes rows, and deletes nothing.
"""

import asyncpg
import pytest

import app.api.v1.endpoints.mesh as meshApi
from app.services.mesh import backup, globalrecords
from tests.integration.mesh.globalSupport import enableMesh


async def test_global_state_and_update(txConn, selfIdentity):
    await enableMesh(txConn, selfIdentity, globalOn=True)
    state = await meshApi.global_mesh_state(current_user=None, conn=txConn)
    assert state["enabled"] and state["status"] is None, "a status was shown while the node is silent"
    assert {shared["kind"] for shared in state["shared"]} == set(globalrecords.GLOBAL_KINDS)

    await meshApi.update_global_mesh(
        meshApi.GlobalMeshUpdate(enabled=False, store_cap_mb=128), current_user=None, conn=txConn
    )
    row = await txConn.fetchrow("SELECT global_enabled, global_store_cap_mb FROM mesh_settings")
    assert row["global_enabled"] is False and row["global_store_cap_mb"] == 128

    await txConn.execute(
        "UPDATE mesh_settings SET global_status = $1::jsonb, global_status_at = NOW(), global_enabled = TRUE, enabled = TRUE WHERE id = 1",
        {"known": 3},
    )
    state = await meshApi.global_mesh_state(current_user=None, conn=txConn)
    assert state["status"] == {"known": 3}


def test_global_update_refuses_a_cap_below_the_minimum():
    with pytest.raises(Exception):
        meshApi.GlobalMeshUpdate(enabled=True, store_cap_mb=5)


async def test_global_space_up_to_ten_gigabytes(txConn):
    await meshApi.update_global_mesh(
        meshApi.GlobalMeshUpdate(enabled=False, store_cap_mb=10240), current_user=None, conn=txConn
    )
    value = await txConn.fetchval("SELECT global_store_cap_mb FROM mesh_settings")
    assert value == 10240
    assert globalrecords.storageLimits({"global_store_cap_mb": value}).totalBytes == 10 * 1024**3
    state = await meshApi.global_mesh_state(current_user=None, conn=txConn)
    assert (state["min_cap_mb"], state["max_cap_mb"]) == (16, 10240)
    assert await txConn.fetchval("SELECT global_enabled FROM mesh_settings") is False


@pytest.mark.parametrize("capMb", [15, 10241])
async def test_database_refuses_global_space_out_of_range(txConn, capMb):
    with pytest.raises(asyncpg.CheckViolationError):
        async with txConn.transaction():
            await txConn.execute("UPDATE mesh_settings SET global_store_cap_mb = $1", capMb)


async def test_global_caps_and_modes_api(txConn, selfIdentity):
    await enableMesh(txConn, selfIdentity, globalOn=True)
    state = await meshApi.global_mesh_state(current_user=None, conn=txConn)
    assert state["modes"]["serve_mode"] == "invite_global"
    assert state["serve_caps"]["global_serve_max_peers"]["value"] == 4
    assert "cache_hits" in state["features"]
    update = meshApi.GlobalServeCapsUpdate(
        global_serve_max_peers=2, global_serve_max_torrents=1, global_serve_upload_kib=256
    )
    await meshApi.update_global_serving(update, current_user=None, conn=txConn)
    caps = await txConn.fetchrow(
        "SELECT global_serve_max_peers, global_serve_max_torrents, global_serve_upload_kib FROM mesh_settings"
    )
    assert tuple(caps) == (2, 1, 256)


def test_peer_modes_refuse_a_global_have_list():
    with pytest.raises(Exception):
        meshApi.PeerModesUpdate(have_mode="invite_global", peers_mode="off")
    assert meshApi.PeerModesUpdate(have_mode="off", peers_mode="invite_global").peers_mode == "invite_global"


async def test_backup_settings_leave_backup_copies_alone(txConn):
    await txConn.execute("UPDATE mesh_settings SET backup_copies = 5")
    update = meshApi.BackupSettingsUpdate(
        backup_store=True, backup_hold=True, backup_hold_cap_kb=2048, backup_include_key=False, backup_copies=1
    )
    await meshApi.update_backup_settings(update, current_user=None, conn=txConn)
    row = await txConn.fetchrow(
        "SELECT backup_store, backup_hold, backup_hold_cap_kb, backup_copies FROM mesh_settings"
    )
    assert (row["backup_store"], row["backup_hold"], row["backup_hold_cap_kb"]) == (True, True, 2048)
    assert row["backup_copies"] == 5, "the backup API wrote backup_copies"
    view = await backup.view(txConn)
    assert "backup_copies" not in view["settings"]


PASSWORD = "a password only the owner knows"


@pytest.fixture
async def transcoding(txConn):
    """Two transcoding profiles with one rule each."""
    hevc = await txConn.fetchval(
        "INSERT INTO transcoding_profiles (name, container, video_codec, video_quality_value, custom_ffmpeg_args, is_system) "
        "VALUES ('Zq HEVC', 'mkv', 'hevc', 22, '[\"-x\"]'::jsonb, FALSE) RETURNING id"
    )
    avc = await txConn.fetchval(
        "INSERT INTO transcoding_profiles (name, container, video_codec, video_quality_value, is_system) "
        "VALUES ('Zq AVC', 'mp4', 'h264', 20, FALSE) RETURNING id"
    )
    await txConn.execute(
        "INSERT INTO transcoding_rules (name, enabled, priority, trigger_type, conditions, profile_id, media_types) "
        "VALUES ('Zq rule one', TRUE, 1, 'on_import', '{\"min_size_gb\": 5}'::jsonb, $1, ARRAY['movie'])",
        hevc,
    )
    await txConn.execute(
        "INSERT INTO transcoding_rules (name, enabled, priority, trigger_type, conditions, profile_id, media_types) "
        "VALUES ('Zq rule two', FALSE, 2, 'manual', '{}'::jsonb, $1, ARRAY['show', 'anime'])",
        avc,
    )
    return {"hevc": hevc, "avc": avc}


async def test_backup_holds_transcoding_by_name(txConn, transcoding, selfIdentity):
    tables = await backup.collectSettings(txConn)
    rules = {row["name"]: row for row in tables.get("transcoding_rules", [])}
    profiles = {row["name"]: row for row in tables.get("transcoding_profiles", [])}
    assert set(profiles) == {"Zq HEVC", "Zq AVC"}
    assert all("id" not in row for row in profiles.values())
    assert rules["Zq rule one"]["profile_name"] == "Zq HEVC" and "profile_id" not in rules["Zq rule one"]
    made = await backup.createBackup(txConn, selfIdentity, PASSWORD)
    text = await txConn.fetchval("SELECT blob FROM mesh_backup_own WHERE id = 1")
    assert made["rows"] >= 4 and "Zq HEVC" not in text, "the backup is not encrypted"


async def test_restore_of_transcoding_adds_and_changes_and_deletes_nothing(txConn, transcoding, selfIdentity):
    hevc, avc = transcoding["hevc"], transcoding["avc"]
    await backup.createBackup(txConn, selfIdentity, PASSWORD)
    text = await txConn.fetchval("SELECT blob FROM mesh_backup_own WHERE id = 1")

    # Deleting a profile takes its rules along, as the database says.
    await txConn.execute("DELETE FROM transcoding_profiles WHERE id = $1", avc)
    await txConn.execute("UPDATE transcoding_profiles SET video_quality_value = 30 WHERE id = $1", hevc)
    await txConn.execute("UPDATE transcoding_rules SET priority = 9 WHERE name = 'Zq rule one'")
    await txConn.execute(
        "INSERT INTO transcoding_rules (name, trigger_type, profile_id) VALUES ('Zq local rule', 'manual', $1)", hevc
    )

    preview = await backup.preview(txConn, text, PASSWORD)
    plan = {table["table"]: table for table in preview["plan"]["tables"]}
    profilesPlan, rulesPlan = plan["transcoding_profiles"], plan["transcoding_rules"]
    assert profilesPlan["label"] == "Transcoding profiles" and rulesPlan["label"] == "Transcoding rules"
    assert [added["key"] for added in profilesPlan["added"]] == [["Zq AVC"]]
    assert any(
        change["key"] == ["Zq HEVC"] and change["values"] == {"video_quality_value": 22}
        for change in profilesPlan["changed"]
    )
    addedRules = {added["key"][0]: added["values"] for added in rulesPlan["added"]}
    assert addedRules["Zq rule two"]["profile_name"] == "Zq AVC"
    assert any(
        change["key"] == ["Zq rule one"] and change["values"] == {"priority": 1} for change in rulesPlan["changed"]
    )
    assert all("deleted" not in table for table in preview["plan"]["tables"]), "the preview listed a delete"

    done = await backup.restore(txConn, text, PASSWORD, preview["digest"])
    assert done["added"] >= 2 and done["changed"] >= 2 and not done["skipped"], done
    newAvc = await txConn.fetchval("SELECT id FROM transcoding_profiles WHERE name = 'Zq AVC'")
    ruleTwo = await txConn.fetchrow(
        "SELECT profile_id, media_types, enabled FROM transcoding_rules WHERE name = 'Zq rule two'"
    )
    assert ruleTwo["profile_id"] == newAvc != avc, "the restored rule does not point at the restored profile"
    assert list(ruleTwo["media_types"]) == ["show", "anime"] and ruleTwo["enabled"] is False
    assert await txConn.fetchval("SELECT video_quality_value FROM transcoding_profiles WHERE id = $1", hevc) == 22
    assert await txConn.fetchval("SELECT priority FROM transcoding_rules WHERE name = 'Zq rule one'") == 1
    assert await txConn.fetchval("SELECT COUNT(*) FROM transcoding_rules WHERE name = 'Zq local rule'") == 1

    again = await backup.preview(txConn, text, PASSWORD)
    pending = sum(
        len(table["added"]) + len(table["changed"])
        for table in again["plan"]["tables"]
        if table["table"].startswith("transcoding")
    )
    assert pending == 0, "a second preview still found transcoding changes"


async def test_restore_skips_a_rule_whose_profile_is_missing(txConn, selfIdentity):
    payload = {
        "tables": {
            "transcoding_rules": [
                {"name": "Zq orphan rule", "trigger_type": "manual", "profile_name": "Zq missing profile"}
            ]
        },
        "identity": None,
    }
    orphan = backup.encrypt(payload, selfIdentity.publicKey, PASSWORD)
    shown = await backup.preview(txConn, orphan, PASSWORD)
    done = await backup.restore(txConn, orphan, PASSWORD, shown["digest"])
    assert done["added"] == 0 and done["skipped"], done
    assert "Zq missing profile is missing here" in done["skipped"][0]
    assert not await txConn.fetchval("SELECT 1 FROM transcoding_rules WHERE name = 'Zq orphan rule'")
