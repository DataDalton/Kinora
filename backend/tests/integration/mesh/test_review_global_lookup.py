"""Global peers, the qBittorrent state filter and the seed help wind down on a database of their own.

The fake qBittorrent reports a torrent with no upload limit as minus one, the way some versions do.
Covers holding and restoring stranger upload limits, which hashes are announced, the cached private
flag, public provider addresses only, the state filter sent by the client and the seed help listing
when the mesh winds down.
"""

import pytest

from app.services.download_clients.base import TorrentInfo, TorrentState
from app.services.download_clients.qbittorrent import SEED_HELP_TAG, QBittorrentClient
from app.services.mesh import globalpeers, peers, privacy
from tests.integration.mesh.reviewSupport import connectTo, createDatabase, dropReviewDatabase, h40


@pytest.fixture(scope="module")
def reviewDb(testDatabase):
    name = createDatabase("gl")
    yield name
    dropReviewDatabase(name)


@pytest.fixture
async def dbConn(reviewDb):
    conn = await connectTo(reviewDb)
    transaction = conn.transaction()
    await transaction.start()
    try:
        yield conn
    finally:
        await transaction.rollback()
        await conn.close()


class FakeQb:
    """A qBittorrent stand-in that never leaves the process. A torrent with no limit reports minus one."""

    def __init__(self):
        self.torrents = {}
        self.limits = []
        self.propertyReads = 0
        self.listed = []
        self.added = []

    def torrent(self, infoHash, up_limit=-1, leechers=0, swarmLeechers=0, seeds=0, upload=0, tags=None):
        self.torrents[infoHash] = dict(
            up_limit=up_limit, leechers=leechers, swarm=swarmLeechers, seeds=seeds, upload=upload, tags=tags or []
        )

    def info(self, infoHash):
        t = self.torrents[infoHash]
        return TorrentInfo(
            hash=infoHash,
            name="t",
            state=TorrentState.SEEDING,
            progress=1.0,
            download_speed=0,
            upload_speed=t["upload"],
            downloaded=0,
            uploaded=0,
            size=1000,
            seeders=0,
            leechers=t["leechers"],
            ratio=0.0,
            tags=list(t["tags"]),
            save_path="/downloads",
            up_limit=t["up_limit"],
            num_incomplete=t["swarm"],
            num_complete=t["seeds"],
            raw_state="stalledUP",
        )

    async def get_torrents(self, *args, **kwargs):
        self.listed.append(kwargs)
        tag = kwargs.get("tag")
        return [self.info(h) for h in self.torrents if tag is None or tag in self.torrents[h]["tags"]]

    async def get_torrent_peers(self, infoHash):
        return {}

    async def get_torrent_properties(self, infoHash):
        self.propertyReads += 1
        return {"is_private": False}

    async def set_upload_limit(self, infoHash, limit):
        self.limits.append((infoHash, limit))
        self.torrents[infoHash]["up_limit"] = -1 if limit <= 0 else limit

    async def add_peers(self, infoHash, peerList):
        self.added.append((infoHash, list(peerList)))
        return True


async def addServing(conn, publicKey, infoHash):
    await conn.execute(
        "INSERT INTO mesh_global_serving (public_key, info_hash, host, port, expires_at) "
        "VALUES ($1, $2, '8.8.8.8', 6881, (NOW() AT TIME ZONE 'UTC') + INTERVAL '1 hour')",
        publicKey,
        infoHash,
    )


async def test_unlimited_torrent_is_held_at_the_cap_and_restored_as_zero(dbConn):
    qb = FakeQb()
    infoHash = h40()
    qb.torrent(infoHash, up_limit=-1)
    await addServing(dbConn, "a" * 64, infoHash)
    settings = {"global_serve_limits": "custom", "global_serve_upload_kib": 100}
    await globalpeers.serveStrangers(dbConn, qb, {infoHash: qb.info(infoHash)}, settings, True, set())
    row = await dbConn.fetchrow(
        "SELECT previous, applied FROM mesh_global_serve_limits WHERE info_hash = $1", infoHash
    )
    assert row is not None and int(row["applied"]) == 100 * 1024, row
    assert int(row["previous"]) == 0, "no limit is stored as zero"
    qb.limits.clear()
    await globalpeers.restoreLimits(dbConn, qb, {infoHash: qb.info(infoHash)})
    assert qb.limits == [(infoHash, 0)]


async def test_limit_turned_off_while_held_is_left_alone(dbConn):
    qb = FakeQb()
    infoHash = h40()
    qb.torrent(infoHash, up_limit=-1)
    await dbConn.execute(
        "INSERT INTO mesh_global_serve_limits (info_hash, previous, applied) VALUES ($1, 5000, 102400)", infoHash
    )
    await globalpeers.restoreLimits(dbConn, qb, {infoHash: qb.info(infoHash)})
    assert qb.limits == []


async def test_held_limit_goes_back_to_no_limit_as_zero(dbConn):
    qb = FakeQb()
    infoHash = h40()
    qb.torrent(infoHash, up_limit=102400)
    await dbConn.execute(
        "INSERT INTO mesh_global_serve_limits (info_hash, previous, applied) VALUES ($1, -1, 102400)", infoHash
    )
    await globalpeers.restoreLimits(dbConn, qb, {infoHash: qb.info(infoHash)})
    assert qb.limits == [(infoHash, 0)]


async def test_announced_hashes_favour_wanted_torrents(dbConn, monkeypatch):
    qb = FakeQb()
    wanted = []
    for i in range(2300):
        infoHash = ("f" if i < 100 else "0") + h40()[1:]
        qb.torrent(infoHash, swarmLeechers=50 if i < 100 else 0)
        if i < 100:
            wanted.append(infoHash)
    served = "e" + h40()[1:]
    qb.torrent(served)
    await addServing(dbConn, "b" * 64, served)

    async def everything(conn, hashes, policy, names):
        return set(hashes)

    monkeypatch.setattr(privacy, "globalShareableHashes", everything)
    torrents = [qb.info(h) for h in qb.torrents]
    for _ in range(80):
        await globalpeers.refreshProvide(dbConn, qb, torrents, True, {}, 6881)
    listed = {r["info_hash"] for r in await dbConn.fetch("SELECT info_hash FROM mesh_global_provide")}
    assert len(listed) <= globalpeers.PROVIDE_MAX, len(listed)
    missing = [h for h in wanted if h not in listed]
    assert not missing, f"{len(missing)} torrents with leechers were not announced"
    assert served in listed, "a torrent strangers download is announced"


async def test_known_public_flag_is_not_asked_again(dbConn):
    qb = FakeQb()
    hashes = [h40() for _ in range(10)]
    await globalpeers._privateFlags(dbConn, qb, hashes, [100])
    first = qb.propertyReads
    flags = await globalpeers._privateFlags(dbConn, qb, hashes, [100])
    assert qb.propertyReads == first
    assert all(flags[h] is False for h in hashes)


async def test_only_public_provider_addresses_are_chosen(dbConn):
    providers = [
        {"host": "10.0.0.5", "port": 6881},
        {"host": "127.0.0.1", "port": 6881},
        {"host": "192.168.1.7", "port": 6881},
        {"host": "8.8.4.4", "port": 6881},
        {"host": "not-an-ip", "port": 6881},
    ]
    chosen = await globalpeers._choose(dbConn, h40(), providers, {}, 10, None)
    assert [p["host"] for p in chosen] == ["8.8.4.4"]


async def test_qbittorrent_client_sends_the_state_filter_only_when_asked():
    client = QBittorrentClient("qbittorrent.invalid", 8080, "u", "p")
    sent = []

    async def fakeRequest(method, endpoint, data=None, files=None, _reauth=True):
        sent.append((endpoint, dict(data or {})))
        return []

    client._request = fakeRequest
    await client.get_torrents(filter="downloading")
    assert sent[-1][1].get("filter") == "downloading", sent
    await client.get_torrents(tag=SEED_HELP_TAG)
    assert "filter" not in sent[-1][1]


async def test_winding_down_lists_only_seed_help_torrents(dbConn):
    qb = FakeQb()
    qb.torrent(h40(), tags=[SEED_HELP_TAG])
    qb.torrent(h40())
    await dbConn.execute(
        "INSERT INTO mesh_seed_help (info_hash, reason, state) VALUES ($1, 'request', 'queued')", h40()
    )
    await peers._windDown(dbConn, qb, {"enabled": False}, {})
    assert qb.listed and all(k.get("tag") == SEED_HELP_TAG for k in qb.listed), qb.listed
