"""Serving limits for strangers and the seed help upload cap, against the session database.

Covers automatic limits measured from qBittorrent's totals and the host load, the stale fallback,
custom caps where blank means no limit, the database bounds, and the null caps of a fresh row
reaching the enforcement code as no limit.
"""

import datetime
from types import SimpleNamespace

import asyncpg
import pytest

import app.api.v1.endpoints.mesh as meshApi
from app.services.mesh import globalpeers, globalserve, hostload, membership, reports, seedhelp
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.globalSupport import FakeTransferClient, h40

SERVE_BASE = dict(
    serve_mode="off",
    raise_upload_slots=False,
    seed_help_mode="off",
    seed_help_scope="library",
    seed_help_rare=False,
    seed_help_max_torrents=5,
    seed_help_stop_action="pause",
)


async def test_fresh_row_has_no_upload_caps(txConn):
    row = await txConn.fetchrow(
        "SELECT seed_help_upload_cap_gb, global_serve_upload_kib, global_serve_max_peers, global_serve_max_torrents, "
        "global_store_cap_mb, backup_copies, global_serve_limits, global_serve_measure FROM mesh_settings WHERE id = 1"
    )
    assert row["seed_help_upload_cap_gb"] is None
    assert row["global_serve_upload_kib"] is None
    assert (row["global_serve_max_peers"], row["global_serve_max_torrents"]) == (4, 3)
    assert row["global_store_cap_mb"] == 64
    assert row["backup_copies"] == 3
    assert row["global_serve_limits"] == "auto" and row["global_serve_measure"] is None


async def test_seed_help_cap_null_is_no_limit(txConn):
    await meshApi.update_serving(
        meshApi.ServeUpdate(**SERVE_BASE, seed_help_upload_cap_gb=None), current_user=None, conn=txConn
    )
    assert await txConn.fetchval("SELECT seed_help_upload_cap_gb FROM mesh_settings") is None
    await txConn.execute(
        "INSERT INTO mesh_seed_help (info_hash, reason, state, uploaded, seeding_at) "
        "VALUES (repeat('e', 40), 'request', 'seeding', 1000::bigint * 1024 * 1024 * 1024, NOW())"
    )
    uploaded = await seedhelp._uploadedInWindow(txConn)
    assert uploaded == 1000 * 1024**3
    row = dict(await txConn.fetchrow("SELECT seed_help_upload_cap_gb FROM mesh_settings WHERE id = 1"))
    assert not seedhelp.overUploadCap(uploaded, seedhelp._capBytes(row)), "a null cap limited the upload"

    await meshApi.update_serving(
        meshApi.ServeUpdate(**SERVE_BASE, seed_help_upload_cap_gb=500), current_user=None, conn=txConn
    )
    row = dict(await txConn.fetchrow("SELECT seed_help_upload_cap_gb FROM mesh_settings WHERE id = 1"))
    assert row["seed_help_upload_cap_gb"] == 500
    assert seedhelp.overUploadCap(uploaded, seedhelp._capBytes(row))


async def test_custom_stranger_caps_left_blank(txConn):
    update = meshApi.GlobalServeCapsUpdate(
        mode="custom", global_serve_max_peers=None, global_serve_max_torrents=None, global_serve_upload_kib=None
    )
    await meshApi.update_global_serving(update, current_user=None, conn=txConn)
    settings = dict(
        await txConn.fetchrow(f"SELECT {', '.join(reports.GLOBAL_SERVE_COLUMNS)} FROM mesh_settings WHERE id = 1")
    )
    caps = globalserve.capsFor(settings)
    assert caps["upload_kib"] is None
    assert (caps["max_peers"], caps["max_torrents"]) == (16, 20)
    serveCaps = (await meshApi.global_mesh_state(current_user=None, conn=txConn))["serve_caps"]
    assert serveCaps["global_serve_max_peers"]["value"] is None
    assert serveCaps["global_serve_max_peers"]["max"] == 16
    assert serveCaps["global_serve_max_torrents"]["max"] == 20
    assert serveCaps["global_serve_upload_kib"]["max"] == 102400


@pytest.fixture
async def serving(txConn, selfIdentity):
    """A private mesh, global on and serving strangers, with one stranger admitted on one torrent."""
    await txConn.execute("UPDATE mesh_settings SET public_key = $1 WHERE id = 1", selfIdentity.publicKey)
    await membership.createMesh(txConn, selfIdentity, "Zq serving")
    await meshApi.update_global_mesh(meshApi.GlobalMeshUpdate(enabled=True, store_cap_mb=64), None, txConn)
    await txConn.execute("UPDATE mesh_settings SET serve_mode = 'invite_global' WHERE id = 1")
    infoHash = h40()
    stranger = makeIdentity("Stranger").publicKey
    expires = datetime.datetime.now(datetime.UTC).replace(tzinfo=None) + datetime.timedelta(minutes=10)
    await txConn.execute(
        "INSERT INTO mesh_global_serving (public_key, info_hash, host, port, expires_at) VALUES ($1, $2, '10.1.1.1', 50000, $3)",
        stranger,
        infoHash,
        expires,
    )
    peerList = {
        "p": {"ip": "10.1.1.1", "port": 50000, "up_speed": 300 * 1024, "dl_speed": 0, "uploaded": 5, "downloaded": 0}
    }
    torrent = SimpleNamespace(hash=infoHash.upper(), up_limit=0)

    async def serve(client):
        settings = await reports.featureSettings(txConn)
        return await globalpeers.serveStrangers(txConn, client, {infoHash: torrent}, settings, True, set())

    return {"hash": infoHash, "peers": {infoHash: peerList}, "torrent": torrent, "serve": serve}


async def test_automatic_limits_follow_the_measurement(txConn, serving, monkeypatch):
    # The kernel counters move in ticks, and two passes can fall within one tick, so each pass gets a fixed sample.
    cpuSamples = iter([[100.0, 1000.0], [150.0, 1100.0]])
    monkeypatch.setattr(hostload, "cpuSample", lambda: next(cpuSamples))
    state = await meshApi.global_mesh_state(None, txConn)
    assert state["serve_limits"]["mode"] == "auto" and state["serve_limits"]["measure"] is None
    loaded = await globalserve.loadState(txConn, 60)
    stale = (globalserve.STALE_CAPS["max_peers"], globalserve.STALE_CAPS["max_torrents"])
    assert (loaded["caps"].maxPeers, loaded["caps"].maxTorrents) == stale, "no measurement did not fall back"

    client = FakeTransferClient(upBps=1024 * 1024, peerLists=serving["peers"])
    measure = (await serving["serve"](client))["measure"]
    stored = await txConn.fetchval("SELECT global_serve_measure FROM mesh_settings WHERE id = 1")
    assert isinstance(stored, dict) and stored["at"] == measure["at"]
    assert measure["stranger_up_bps"] == 300 * 1024
    expected = globalserve.automaticCaps(
        measure["capacity_bps"], 1024 * 1024, 300 * 1024, False, measure["cpu_busy"], measure["disk_busy"]
    )
    for key in ("max_peers", "max_torrents", "upload_kib", "budget_bps"):
        assert measure[key] == expected[key], key
    assert measure["capacity_bps"] == globalserve.ASSUMED_CAPACITY_BPS
    assert measure["cpu_sample"] is not None, "the host load sample was not kept for the next pass"
    assert client.limits == [(serving["hash"].upper(), measure["upload_kib"] * 1024)]
    loaded = await globalserve.loadState(txConn, 60)
    assert (loaded["caps"].maxPeers, loaded["caps"].maxTorrents) == (measure["max_peers"], measure["max_torrents"])

    busy = FakeTransferClient(upBps=0, downBps=2 * 1024 * 1024, peerLists=serving["peers"])
    second = (await serving["serve"](busy))["measure"]
    assert second["downloading"] and "downloading" in second["reasons"]
    assert second["cpu_busy"] == pytest.approx(0.5), "the CPU load was not measured between passes"
    assert second["capacity_bps"] == int(globalserve.nextCapacity(measure["capacity_bps"], 0, 0))
    calm = globalserve.automaticCaps(
        second["capacity_bps"], 0, 300 * 1024, False, second["cpu_busy"], second["disk_busy"]
    )
    assert abs(second["budget_bps"] - calm["budget_bps"] * globalserve.DOWNLOAD_SHARE) <= 1

    await txConn.execute(
        "UPDATE mesh_settings SET global_serve_measure = jsonb_set(global_serve_measure, '{at}', '0') WHERE id = 1"
    )
    loaded = await globalserve.loadState(txConn, 60)
    assert loaded["caps"].maxTorrents == globalserve.STALE_CAPS["max_torrents"], "a stale measurement was used"


async def test_custom_limits_blank_and_set(txConn, serving):
    torrent, infoHash = serving["torrent"], serving["hash"]
    measure = (await serving["serve"](FakeTransferClient(upBps=1024 * 1024, peerLists=serving["peers"])))["measure"]
    await meshApi.update_global_serving(meshApi.GlobalServeCapsUpdate(mode="custom"), None, txConn)
    row = await txConn.fetchrow(
        "SELECT global_serve_limits, global_serve_max_peers, global_serve_max_torrents, global_serve_upload_kib "
        "FROM mesh_settings WHERE id = 1"
    )
    assert dict(row) == {
        "global_serve_limits": "custom",
        "global_serve_max_peers": None,
        "global_serve_max_torrents": None,
        "global_serve_upload_kib": None,
    }
    loaded = await globalserve.loadState(txConn, 60)
    assert (loaded["caps"].maxPeers, loaded["caps"].maxTorrents) == (
        globalserve.PEER_CEILING,
        globalserve.TORRENT_CEILING,
    )

    torrent.up_limit = measure["upload_kib"] * 1024
    blank = FakeTransferClient(peerLists=serving["peers"])
    done = await serving["serve"](blank)
    assert blank.limits == [(infoHash.upper(), 0)] and done["restored"] == [
        infoHash
    ], "a blank cap kept the held limit"
    assert not await txConn.fetchval("SELECT 1 FROM mesh_global_serve_limits")
    assert done["measure"] is None, "custom mode took a measurement"
    caps = await meshApi._globalServeCaps(txConn)
    assert all(caps[column]["value"] is None and caps[column]["min"] >= 1 for column in caps), caps

    update = meshApi.GlobalServeCapsUpdate(
        mode="custom", global_serve_max_peers=3, global_serve_max_torrents=2, global_serve_upload_kib=128
    )
    await meshApi.update_global_serving(update, None, txConn)
    torrent.up_limit = 0
    capped = FakeTransferClient(peerLists=serving["peers"])
    await serving["serve"](capped)
    assert capped.limits == [(infoHash.upper(), 128 * 1024)]
    loaded = await globalserve.loadState(txConn, 60)
    assert (loaded["caps"].maxPeers, loaded["caps"].maxTorrents) == (3, 2)

    back = meshApi.GlobalServeCapsUpdate(
        mode="auto", global_serve_max_peers=3, global_serve_max_torrents=2, global_serve_upload_kib=128
    )
    await meshApi.update_global_serving(back, None, txConn)
    assert await txConn.fetchval("SELECT global_serve_max_peers FROM mesh_settings WHERE id = 1") == 3


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE mesh_settings SET global_serve_limits = 'sometimes' WHERE id = 1",
        "UPDATE mesh_settings SET global_serve_upload_kib = 1 WHERE id = 1",
        "UPDATE mesh_settings SET seed_help_upload_cap_gb = 0 WHERE id = 1",
    ],
)
async def test_database_refuses_out_of_range_serving_values(txConn, statement):
    with pytest.raises(asyncpg.CheckViolationError):
        async with txConn.transaction():
            await txConn.execute(statement)
