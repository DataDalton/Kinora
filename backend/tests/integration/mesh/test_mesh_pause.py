"""The mesh run flag and pause, against the session database.

The mesh runs while this instance is in a mesh, has a join pending or has the global switch on,
and stops when none of those holds. A pause stops it while keeping every mesh, and nothing but
resuming starts it again.
"""

import base64
import json
import secrets
import time

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import app.api.v1.endpoints.mesh as meshApi
from app.services.mesh import keys, membership, peers, reports
from app.services.mesh.identity import publicKeyHex
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.globalSupport import FakeTransferClient


async def runState(conn):
    return dict(await conn.fetchrow("SELECT enabled, paused, global_enabled FROM mesh_settings WHERE id = 1"))


async def running(conn):
    return (await runState(conn))["enabled"]


def inviteFrom(owner):
    body = {
        "v": membership.INVITE_VERSION,
        "mesh": secrets.token_hex(16),
        "name": "Zq invite mesh",
        "owner": owner.publicKey,
        "peers": [{"key": owner.publicKey, "host": "10.9.9.9", "port": 40000}],
        "token": secrets.token_urlsafe(16),
        "expires": int(time.time()) + 3600,
    }
    raw = base64.urlsafe_b64encode(json.dumps(body).encode()).decode().rstrip("=")
    return membership.INVITE_PREFIX + raw


async def setGlobal(conn, on):
    return await meshApi.update_global_mesh(meshApi.GlobalMeshUpdate(enabled=on, store_cap_mb=64), None, conn)


async def setPause(conn, paused):
    return await meshApi.pause_mesh(meshApi.MeshPause(paused=paused), None, conn)


@pytest.fixture
async def me(txConn, selfIdentity, allowPrivateAddresses):
    await txConn.execute("UPDATE mesh_settings SET public_key = $1 WHERE id = 1", selfIdentity.publicKey)
    return selfIdentity


async def test_fresh_instance_does_not_run_the_mesh(txConn, me):
    assert await runState(txConn) == {"enabled": False, "paused": False, "global_enabled": False}
    assert not await membership.runWanted(txConn)


async def test_creating_and_leaving_a_mesh_starts_and_stops_it(txConn, me):
    meshId = await membership.createMesh(txConn, me, "Zq own mesh")
    assert await running(txConn) and await membership.runWanted(txConn)
    await membership.leaveMesh(txConn, meshId)
    assert not await running(txConn), "leaving the last mesh with global off left the mesh running"


async def test_a_pending_join_runs_the_mesh(txConn, me):
    joined = await membership.joinMesh(txConn, me, inviteFrom(makeIdentity("Owner")))
    assert await running(txConn)
    await membership.leaveMesh(txConn, joined)
    assert not await running(txConn), "cancelling the only join left the mesh running"


async def test_global_switch_runs_the_mesh(txConn, me):
    result = await setGlobal(txConn, True)
    assert await running(txConn) and result["enabled"], result
    result = await setGlobal(txConn, False)
    assert not await running(txConn) and not result["enabled"], result


async def test_the_mesh_runs_while_anything_needs_it(txConn, me):
    first = await membership.createMesh(txConn, me, "Zq first")
    second = await membership.createMesh(txConn, me, "Zq second")
    await membership.leaveMesh(txConn, first)
    assert await running(txConn), "leaving one of two meshes stopped the mesh"
    await setGlobal(txConn, True)
    await membership.leaveMesh(txConn, second)
    assert await running(txConn), "leaving the last mesh with global on stopped the mesh"
    await setGlobal(txConn, False)
    assert not await running(txConn)


async def test_leave_with_forget_keeps_the_mesh_until_the_request_goes_out(txConn, me):
    meshId = await membership.createMesh(txConn, me, "Zq forget")
    sent = await membership.leaveMesh(txConn, meshId, forget=True, identity=me)
    assert sent and await running(txConn), sent
    await membership.leaveMesh(txConn, meshId)
    assert not await running(txConn)


async def test_key_backup_import_with_a_mesh_runs_the_mesh(txConn, me):
    restoredKey = Ed25519PrivateKey.generate()
    owner = makeIdentity("Owner")
    payload = {
        "private_key": restoredKey.private_bytes(
            serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
        ).hex(),
        "meshes": [
            {
                "mesh": secrets.token_hex(16),
                "name": "Zq restored",
                "owner": owner.publicKey,
                "peers": [{"key": owner.publicKey, "host": "10.9.9.8", "port": 40001}],
            }
        ],
    }
    queued = await keys.installIdentity(txConn, payload, publicKeyHex(restoredKey.public_key()))
    assert queued == 1 and await running(txConn), queued
    for row in await txConn.fetch("SELECT id FROM meshes"):
        await membership.leaveMesh(txConn, row["id"])
    assert not await running(txConn)


async def test_feature_settings_follow_the_run_flag(txConn, me):
    meshId = await membership.createMesh(txConn, me, "Zq readers")
    settings = await reports.featureSettings(txConn)
    assert settings["enabled"]
    assert reports.shareSwitchIn(settings, {}, "release.truth", meshId) == settings["share_truth"]


async def test_pause_stops_the_mesh_and_keeps_every_mesh(txConn, me):
    meshId = await membership.createMesh(txConn, me, "Zq paused")
    await setGlobal(txConn, True)
    result = await setPause(txConn, True)
    assert await runState(txConn) == {"enabled": False, "paused": True, "global_enabled": True}
    assert result == {"success": True, "enabled": False, "paused": True}, result
    assert await membership.runWanted(txConn)
    assert await txConn.fetchval("SELECT COUNT(*) FROM meshes") == 1
    settings = await reports.featureSettings(txConn)
    assert not settings["enabled"] and not reports.globalMode(settings, "serve")

    other = await membership.createMesh(txConn, me, "Zq while paused")
    assert not await running(txConn), "creating a mesh while paused resumed it"
    await setGlobal(txConn, False)
    await setGlobal(txConn, True)
    assert not await running(txConn), "turning global on while paused resumed it"
    assert await peers.runOnce(txConn, FakeTransferClient(), me) == {"status": "off"}

    result = await setPause(txConn, False)
    assert await running(txConn) and result["enabled"], result

    await setPause(txConn, True)
    for mesh in (meshId, other):
        await membership.leaveMesh(txConn, mesh)
    await setGlobal(txConn, False)
    state = await runState(txConn)
    assert state["paused"] and not state["enabled"], "leaving everything while paused dropped the pause"
    await setPause(txConn, False)
    assert await runState(txConn) == {"enabled": False, "paused": False, "global_enabled": False}


def test_settings_form_has_no_on_switch():
    body = meshApi.MeshSettingsUpdate(display_name="Zq name", port=None)
    assert "enabled" not in body.model_dump()
