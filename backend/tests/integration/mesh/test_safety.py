"""Mesh safety reports: malware, dead and indexer status records, their sharing rules, how received reports
change automatic and manual downloads, tracker scrapes, and the stall checks that feed dead reports."""

import asyncio
import contextlib
import datetime
import io
import json
import socket
import struct
import time
from types import SimpleNamespace

import pytest

from app.services.mesh import membership, privacy, publish, records, reports, scrape
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.privateSupport import FakePool, usePool

H_PUB, H_PRIV, H_FLAG, H_DEAD, H_REPORTED = "a1" * 20, "b2" * 20, "c3" * 20, "d4" * 20, "f6" * 20
SCRAPEABLE = ["udp://tracker.example.org:1337/announce", "https://tracker.example.net/announce"]


class FakeTorrent:
    def __init__(self, infoHash, stalled=True):
        from app.services.download_clients.base import TorrentState

        self.hash = infoHash
        self.state = TorrentState.DOWNLOADING
        self.progress = 0.1
        self.download_speed = 0 if stalled else 5000
        self.seeders = 0 if stalled else 3
        self.num_complete = 0 if stalled else 3


class FakeClient:
    async def get_torrent_trackers(self, infoHash):
        return [
            {"url": "** [DHT] **"},
            {"url": "** [PeX] **"},
            {"url": "udp://tracker.example.org:1337/announce"},
            {"url": "https://tracker.example.net/announce"},
            {"url": "wss://tracker.example.com"},
        ]


def _refused(payload, signature):
    try:
        records.parse(payload, signature)
    except records.RecordError:
        return True
    return False


def _signed(identity, value):
    payload = records.canonical(value)
    return payload, identity.sign(payload.encode()).hex()


GOOD_BODIES = {
    "malware": {"info_hash": "ab" * 20, "reason": "executable"},
    "dead": {"info_hash": "ab" * 20, "seeders": 0, "leechers": 4},
    "indexer.status": {"site": "YTS", "state": "blocked"},
}

BAD_BODIES = {
    "malware with unknown reason": ("malware", {"info_hash": "ab" * 20, "reason": "virus"}),
    "malware with uppercase hash": ("malware", {"info_hash": "AB" * 20, "reason": "fake"}),
    "malware with short hash": ("malware", {"info_hash": "ab" * 10, "reason": "fake"}),
    "malware without a reason": ("malware", {"info_hash": "ab" * 20}),
    "dead with negative seeders": ("dead", {"info_hash": "ab" * 20, "seeders": -1, "leechers": 0}),
    "dead with boolean seeders": ("dead", {"info_hash": "ab" * 20, "seeders": False, "leechers": 0}),
    "dead with text leechers": ("dead", {"info_hash": "ab" * 20, "seeders": 0, "leechers": "3"}),
    "dead with huge leechers": (
        "dead",
        {"info_hash": "ab" * 20, "seeders": 0, "leechers": records.MAX_PEER_COUNT + 1},
    ),
    "dead with a magnet field": ("dead", {"info_hash": "ab" * 20, "seeders": 0, "leechers": 0, "magnet": "m"}),
    "indexer.status with unknown state": ("indexer.status", {"site": "YTS", "state": "slow"}),
    "indexer.status with empty site": ("indexer.status", {"site": "", "state": "down"}),
    "indexer.status with long site": ("indexer.status", {"site": "x" * 51, "state": "down"}),
    "indexer.status with padded site": ("indexer.status", {"site": " YTS", "state": "down"}),
    "indexer.status with control character": ("indexer.status", {"site": "Y\nTS", "state": "down"}),
    "indexer.status with a url field": ("indexer.status", {"site": "YTS", "state": "up", "url": "https://x"}),
}


@pytest.mark.parametrize("kind", list(GOOD_BODIES))
def test_report_kind_builds_with_the_kind_lifetime(kind):
    owner = makeIdentity("Owner")
    record = records.build("a" * 32, kind, owner.publicKey, GOOD_BODIES[kind], owner.sign)
    assert records.parse(record.payload, record.signature).body == GOOD_BODIES[kind]
    assert record.expires - record.created == records.KINDS[kind].maxLifetimeDays * 86400


@pytest.mark.parametrize("kind", list(GOOD_BODIES))
def test_report_lifetime_over_the_maximum_is_refused(kind):
    owner = makeIdentity("Owner")
    base = json.loads(records.build("a" * 32, kind, owner.publicKey, GOOD_BODIES[kind], owner.sign).payload)
    base["expires"] = base["created"] + (records.KINDS[kind].maxLifetimeDays + 1) * 86400
    assert _refused(*_signed(owner, base))


@pytest.mark.parametrize("name", list(BAD_BODIES))
def test_malformed_report_bodies_are_refused(name):
    owner = makeIdentity("Owner")
    kind, body = BAD_BODIES[name]
    base = json.loads(records.build("a" * 32, "malware", owner.publicKey, GOOD_BODIES["malware"], owner.sign).payload)
    assert _refused(*_signed(owner, {**base, "kind": kind, "body": body}))


def test_torrent_kinds():
    assert records.TORRENT_KINDS == {
        "malware",
        "dead",
        "release.confirm",
        "release.speed",
        "release.truth",
        "title.match",
        "subtitle.fact",
        "media.markers",
        "subtitle.offset",
    }


def test_validator_reports_only_builtin_executables():
    from app.services.torrent_validator import TorrentValidator, builtin_executable_files

    validator = TorrentValidator()
    exe = validator.validate_files(
        [{"name": "Movie/movie.mkv", "size": 900}, {"name": "Movie/setup.exe", "size": 5}], "movie"
    )
    assert builtin_executable_files(exe) == ["Movie/setup.exe"]
    disguised = validator.validate_files([{"name": "movie.exe.mkv", "size": 900}], "movie")
    assert builtin_executable_files(disguised) == ["movie.exe.mkv"]
    lnk = validator.validate_files([{"name": "movie.mkv", "size": 900}, {"name": "Play.lnk", "size": 1}], "movie")
    assert builtin_executable_files(lnk) == ["Play.lnk"]
    preference = validator.validate_files(
        [{"name": "movie.mkv", "size": 900}, {"name": "info.nfo", "size": 1}], "movie", forbidden_extensions=[".nfo"]
    )
    assert preference.result.value == "failed_forbidden" and builtin_executable_files(preference) == []
    noMedia = validator.validate_files([{"name": "readme.txt", "size": 1}], "movie")
    assert builtin_executable_files(noMedia) == []


SCRAPE_HASH = "0123456789abcdef0123456789abcdef01234567"
SCRAPE_RAW = bytes.fromhex(SCRAPE_HASH)
SCRAPE_BODY = b"d5:filesd20:" + SCRAPE_RAW + b"d8:completei7e10:downloadedi50e10:incompletei3eeee"


async def test_scrape_urls_and_responses():
    assert (
        scrape.scrapeUrl("http://t.example/x/announce.php?k=1", SCRAPE_RAW)
        == "http://t.example/x/scrape.php?k=1&info_hash=%01%23Eg%89%AB%CD%EF%01%23Eg%89%AB%CD%EF%01%23Eg"
    )
    with pytest.raises(scrape.ScrapeError):
        scrape.scrapeUrl("http://t.example/tracker", SCRAPE_RAW)
    assert scrape.parseHttpScrape(b"HTTP/1.1 200 OK\r\n\r\n" + SCRAPE_BODY, SCRAPE_RAW) == (7, 3)
    assert scrape.parseHttpScrape(b"HTTP/1.0 200 OK\r\n\r\nd5:filesdee", SCRAPE_RAW) == (0, 0)
    assert scrape.scrapeableTrackers(await FakeClient().get_torrent_trackers(SCRAPE_HASH)) == SCRAPEABLE


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1:8000/announce", "udp://10.0.0.1:1337/announce", "http://localhost/announce"]
)
async def test_scrape_refuses_non_public_trackers(url, monkeypatch):
    import ipaddress

    import tests.conftest as guard

    # Resolving an address literal stays on this machine, so it may pass the socket guard.
    def numericGetaddrinfo(host, *args, **kwargs):
        try:
            ipaddress.ip_address(host)
        except ValueError:
            return guard._guardedGetaddrinfo(host, *args, **kwargs)
        return guard._realGetaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", numericGetaddrinfo)
    with pytest.raises(scrape.ScrapeError, match="non-public"):
        await scrape.scrapeTracker(url, SCRAPE_HASH)


async def test_scrape_udp_and_http_trackers_on_loopback(monkeypatch):
    class FakeUdpTracker(asyncio.DatagramProtocol):
        def connection_made(self, transport):
            self.transport = transport

        def datagram_received(self, data, addr):
            if len(data) == 16:
                _pid, _action, tx = struct.unpack(">QII", data)
                self.transport.sendto(struct.pack(">IIQ", 0, tx, 0x1234), addr)
            elif len(data) == 36:
                cid, action, tx = struct.unpack(">QII", data[:16])
                if cid == 0x1234 and action == 2 and data[16:] == SCRAPE_RAW:
                    self.transport.sendto(struct.pack(">IIIII", 2, tx, 0, 12, 5), addr)

    async def fakeHttp(reader, writer):
        request = await reader.read(4096)
        ok = b"info_hash=" in request and b"GET /scrape" in request
        writer.write(b"HTTP/1.0 200 OK\r\n\r\n" + (SCRAPE_BODY if ok else b"d14:failure reason3:bade"))
        await writer.drain()
        writer.close()

    async def localAddress(host, port):
        return socket.AF_INET, "127.0.0.1"

    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(FakeUdpTracker, local_addr=("127.0.0.1", 0))
    udpPort = transport.get_extra_info("sockname")[1]
    server = await asyncio.start_server(fakeHttp, "127.0.0.1", 0)
    httpPort = server.sockets[0].getsockname()[1]
    monkeypatch.setattr(scrape, "_publicAddress", localAddress)
    try:
        answers, errors = await scrape.scrapeAll(
            [f"udp://tracker.test:{udpPort}/announce", f"http://tracker.test:{httpPort}/announce"], SCRAPE_HASH
        )
        assert sorted(answers) == [(0, 5), (7, 3)], errors
        answers, errors = await scrape.scrapeAll(["udp://tracker.test:9/announce"], SCRAPE_HASH)
        assert not answers and len(errors) == 1, "a silent UDP tracker counts as not answering"
    finally:
        transport.close()
        server.close()


@pytest.fixture
async def safety(txConn):
    """A mesh owned by this instance with two members, two custom indexers and four indexed releases."""
    conn = txConn
    owner, bravo, charlie = makeIdentity("Alpha"), makeIdentity("Bravo"), makeIdentity("Charlie")
    await conn.execute("UPDATE mesh_settings SET enabled = TRUE, public_key = $1 WHERE id = 1", owner.publicKey)
    meshId = await membership.createMesh(conn, owner, "Safety test")
    uid = await conn.fetchval("SELECT mesh_uid FROM meshes WHERE id = $1", meshId)
    for member in (bravo, charlie):
        await membership.writeRecord(
            conn, owner, meshId, "member.add", {"key": member.publicKey, "name": member.displayName, "admin": False}
        )
    await conn.execute(
        "INSERT INTO custom_indexers (name, kind, base_url, is_private) VALUES "
        "('SafePriv', 'unit3d', 'https://p', TRUE), ('SafePub', 'torznab', 'https://q', FALSE)"
    )
    await privacy.setIndexerSharing(conn, "SafePub", True)
    seeded = ((H_PUB, "YTS", "YTS"), (H_PRIV, "SafePriv", None), (H_FLAG, "YTS", "YTS"), (H_DEAD, "1337x", "1337x"))
    for infoHash, indexer, source in seeded:
        await conn.execute(
            "INSERT INTO releases (dedupe_key, info_hash, title, normalized_title, indexer, mesh_source, seeders, last_seen_at) "
            "VALUES ($1, $1, 'Safety test', 'safety test', $2, $3, 0, NOW() - INTERVAL '2 days')",
            infoHash,
            indexer,
            source,
        )
    await privacy.markPrivateTorrent(conn, H_FLAG)
    return SimpleNamespace(conn=conn, owner=owner, bravo=bravo, charlie=charlie, meshId=meshId, uid=uid)


async def _receive(s, member, kind, body):
    record = records.build(s.uid, kind, member.publicKey, body, member.sign)
    await membership.storeRecord(s.conn, s.meshId, record, peerKey=member.publicKey)
    return record


async def _receiveMalware(s):
    for member, reason in ((s.bravo, "executable"), (s.charlie, "executable"), (s.bravo, "fake")):
        await _receive(s, member, "malware", {"info_hash": H_REPORTED, "reason": reason})


async def _confirmReported(s):
    await s.conn.execute(
        "UPDATE mesh_malware_checks SET state = 'confirmed', checked_at = NOW() WHERE info_hash = $1", H_REPORTED
    )


async def test_malware_report_sharing_rules(safety):
    s, conn = safety, safety.conn
    assert await publish.publishRecord(conn, "malware", {"info_hash": H_PUB, "reason": "executable"}, s.owner) == 1
    assert (
        await conn.fetchval(
            "SELECT detail FROM mesh_activity WHERE mesh_id = $1 AND event = 'sent' AND kind = 'malware'", s.meshId
        )
        == f"Shared a malware report for torrent {H_PUB[:8]}, for executable files"
    )
    assert await publish.publishRecord(conn, "malware", {"info_hash": H_PUB, "reason": "executable"}, s.owner) == 0
    assert await publish.publishRecord(conn, "malware", {"info_hash": H_PRIV, "reason": "executable"}, s.owner) == 0
    keptPrivate = await conn.fetchval(
        "SELECT COUNT(*) FROM mesh_activity WHERE event = 'kept_private' AND detail LIKE $1", f"%{H_PRIV[:8]}%"
    )
    assert keptPrivate == 1
    assert await publish.publishRecord(conn, "malware", {"info_hash": H_FLAG, "reason": "executable"}, s.owner) == 0
    assert await publish.publishRecord(conn, "dead", {"info_hash": H_PRIV, "seeders": 0, "leechers": 0}, s.owner) == 0
    assert await publish.publishRecord(conn, "malware", {"info_hash": "e5" * 20, "reason": "fake"}, s.owner) == 0
    stored = await conn.fetchval(
        "SELECT 1 FROM mesh_records WHERE payload::jsonb -> 'body' ->> 'info_hash' = ANY($1::text[])",
        [H_PRIV, H_FLAG, "e5" * 20],
    )
    assert not stored, "no record is stored for a refused hash"


async def test_indexer_status_sharing_rules(safety):
    s, conn = safety, safety.conn
    for site in ("SafePub", "SafePriv"):
        assert await publish.publishRecord(conn, "indexer.status", {"site": site, "state": "down"}, s.owner) == 0
    assert await publish.publishRecord(conn, "indexer.status", {"site": "YTS", "state": "down"}, s.owner) == 1
    assert await publish.publishRecord(conn, "indexer.status", {"site": "YTS", "state": "down"}, s.owner) == 0
    counts = []
    for state in ("up", "blocked", "up", "down"):
        await asyncio.sleep(0.002)
        counts.append(await publish.publishRecord(conn, "indexer.status", {"site": "YTS", "state": state}, s.owner))
    assert counts == [1, 1, 1, 0], "indexer status is capped per site per day"


def test_indexer_state_from_error():
    assert publish.indexerStateFromError("Failed to bypass Cloudflare for https://x") == "blocked"
    assert publish.indexerStateFromError("Request timed out") == "down"


async def test_received_malware_reports_aggregate(safety):
    s, conn = safety, safety.conn
    await _receiveMalware(s)
    agg = (await reports.malwareReports(conn, [H_REPORTED])).get(H_REPORTED)
    assert agg and agg["reporters"] == 2 and agg["reasons"] == ["executable", "fake"]
    assert agg["first_reported_at"] <= agg["last_reported_at"]
    logged = await conn.fetchval(
        "SELECT COUNT(*) FROM mesh_activity WHERE event = 'received' AND detail = $1",
        f"A member reported torrent {H_REPORTED[:8]} as malware, for executable files",
    )
    assert logged == 2
    await publish.publishRecord(conn, "malware", {"info_hash": H_PUB, "reason": "executable"}, s.owner)
    assert not await reports.malwareReports(conn, [H_PUB]), "an own report is not another member's"


async def test_automatic_download_skips_confirmed_reports(safety, monkeypatch):
    from app.services.automation import search_engine as engineModule
    from app.services.indexers.base import TorrentRelease

    s, conn = safety, safety.conn
    await _receiveMalware(s)
    reported = TorrentRelease(title="Reported", indexer="YTS", info_hash=H_REPORTED, seeders=50)
    clean = TorrentRelease(title="Clean", indexer="YTS", info_hash="a7" * 20, seeders=2)
    assert not await engineModule._isReleaseHashBlocked(conn, reported, "movie", 1), "a pending check does not block"
    await _confirmReported(s)
    assert await engineModule._isReleaseHashBlocked(conn, reported, "movie", 1)
    assert not await engineModule._isReleaseHashBlocked(conn, clean, "movie", 1)
    usePool(monkeypatch, conn)
    kept, _dead = await engineModule._meshScreen([reported, clean])
    assert kept == [clean]


async def test_dead_reports_rank_releases_last(safety, monkeypatch):
    from app.api.v1.endpoints.search import _annotateMeshReports
    from app.services.automation import search_engine as engineModule
    from app.services.indexers.base import TorrentRelease

    s, conn = safety, safety.conn
    await _receiveMalware(s)
    await _confirmReported(s)
    usePool(monkeypatch, conn)
    await _receive(s, s.bravo, "dead", {"info_hash": H_DEAD, "seeders": 0, "leechers": 1})
    assert H_DEAD in await reports.deadHashes(conn, [H_DEAD])

    dead = TorrentRelease(title="Dead", indexer="1337x", info_hash=H_DEAD, seeders=99)
    alive = TorrentRelease(title="Alive", indexer="YTS", info_hash="a8" * 20, seeders=3)
    engine = engineModule.search_engine

    async def pickMostSeeded(releases, *args):
        return max(releases, key=lambda r: r.seeders) if releases else None

    monkeypatch.setattr(engine, "_select_screened", pickMostSeeded, raising=False)
    assert await engine._select_with_site_check([dead, alive], None, "movie", None, None, None) is alive
    assert await engine._select_with_site_check([dead], None, "movie", None, None, None) is dead
    assert engineModule._preferAlive([dead, alive], {H_DEAD}) == [alive]
    assert engineModule._preferAlive([dead], {H_DEAD}) == [dead]

    rows = [
        {"title": "Dead", "info_hash": H_DEAD, "seeders": 99, "magnet_link": ""},
        {"title": "Alive", "info_hash": "", "seeders": 3, "magnet_link": f"magnet:?xt=urn:btih:{'A8' * 20}"},
        {"title": "Reported", "info_hash": H_REPORTED.upper(), "seeders": 1, "magnet_link": ""},
    ]
    await _annotateMeshReports(rows)
    assert [r["title"] for r in rows] == ["Alive", "Reported", "Dead"] and rows[2]["mesh_dead"]
    assert rows[1]["mesh_malware"] == {
        "reporters": 2,
        "reasons": ["executable", "fake"],
        "verification": "confirmed",
        "contradicted": 0,
    }
    assert rows[0]["mesh_malware"] is None


async def test_dead_report_clears_only_on_fresh_evidence(safety, monkeypatch):
    from app.services import release_index
    from app.services.indexers.base import TorrentRelease

    s, conn = safety, safety.conn
    await _receive(s, s.bravo, "dead", {"info_hash": H_DEAD, "seeders": 0, "leechers": 1})

    async def isDead():
        return H_DEAD in await reports.deadHashes(conn, [H_DEAD])

    async def listed(*sources):
        batch = [TorrentRelease(title="Safety test", indexer=i, info_hash=H_DEAD, seeders=n) for i, n in sources]
        return await release_index.upsertReleases(batch)

    async def seedSources():
        value = await conn.fetchval("SELECT seed_sources FROM releases WHERE info_hash = $1", H_DEAD)
        return json.loads(value) if isinstance(value, str) else (value or {})

    # The report is an hour old, and TPB was already listing seeders a day before it.
    await conn.execute(
        "UPDATE mesh_dead_reports SET reported_at = reported_at - INTERVAL '1 hour' WHERE info_hash = $1", H_DEAD
    )
    staleStart = int(time.time()) - 86400
    await conn.execute(
        "UPDATE releases SET seed_sources = jsonb_build_object('TPB', $2::bigint), seeders = 40 WHERE info_hash = $1",
        H_DEAD,
        staleStart,
    )
    assert await isDead(), "a source alive before the report does not clear it"

    usePool(monkeypatch, conn, release_index)
    assert await listed(("TPB", 40)) == 1
    assert await isDead(), "the stale source listing seeders after the report does not clear it"
    assert (await seedSources()).get("TPB") == staleStart, "the stale source keeps the start of its run"
    await listed(("1337x", 0), ("TPB", 40))
    sources = await seedSources()
    assert sources.get("TPB") == staleStart and "1337x" not in sources and await isDead()

    await listed(("TPB", 0))
    assert "TPB" not in await seedSources(), "a source listing no seeders leaves the map"
    assert await isDead()
    await listed(("TPB", 12))
    assert not await isDead(), "the same source seen dead then alive again clears it"

    await conn.execute(
        "UPDATE releases SET seed_sources = jsonb_build_object('TPB', $2::bigint) WHERE info_hash = $1",
        H_DEAD,
        staleStart,
    )
    assert await isDead()
    await listed(("YTS", 7))
    sources = await seedSources()
    assert not await isDead(), "a different source first listing seeders after the report clears it"
    assert sources.get("YTS", 0) > staleStart and sources.get("TPB") == staleStart

    await conn.execute(
        "UPDATE releases SET seed_sources = jsonb_build_object('TPB', $2::bigint), "
        "scrape_seeded_at = (SELECT reported_at - INTERVAL '1 minute' FROM mesh_dead_reports WHERE info_hash = $1 LIMIT 1) "
        "WHERE info_hash = $1",
        H_DEAD,
        staleStart,
    )
    assert await isDead(), "a scrape with seeders from before the report does not clear it"
    assert not await publish.finishDeadCheck(conn, s.owner, H_DEAD, [(2, 1)], [])
    assert not await isDead(), "an own scrape with seeders after the report clears it"
    ownDead = await conn.fetchval(
        "SELECT 1 FROM mesh_records WHERE kind = 'dead' AND author_key = $1 AND payload::jsonb -> 'body' ->> 'info_hash' = $2",
        s.owner.publicKey,
        H_DEAD,
    )
    assert not ownDead
    await conn.execute("UPDATE releases SET scrape_seeded_at = NULL, seeders = 0 WHERE info_hash = $1", H_DEAD)
    assert await isDead(), "dead again once the scrape evidence is gone"

    await _receive(s, s.charlie, "dead", {"info_hash": H_DEAD, "seeders": 6, "leechers": 2})
    assert not await isDead(), "a newer report with seeders clears the dead flag"


async def test_indexer_notices_count_other_members(safety):
    s, conn = safety, safety.conn
    await publish.publishRecord(conn, "indexer.status", {"site": "YTS", "state": "down"}, s.owner)
    await _receive(s, s.bravo, "indexer.status", {"site": "Nyaa", "state": "down"})
    await _receive(s, s.charlie, "indexer.status", {"site": "Nyaa", "state": "blocked"})
    notices = await reports.indexerNotices(conn)
    assert notices.get("Nyaa") == {"down": 1, "blocked": 1}
    assert "YTS" not in notices, "the own status is left out"
    await _receive(s, s.bravo, "indexer.status", {"site": "Nyaa", "state": "up"})
    assert (await reports.indexerNotices(conn)).get("Nyaa") == {"down": 0, "blocked": 1}


async def test_stalled_torrents_lead_to_dead_reports(safety):
    s, conn = safety, safety.conn
    torrents = [FakeTorrent(H_PUB), FakeTorrent(H_PRIV), FakeTorrent("a9" * 20, stalled=False)]
    assert await publish.noteStalledTorrents(conn, FakeClient(), torrents) == 0, "a fresh stall asks for no scrape"
    await conn.execute("UPDATE mesh_dead_checks SET stalled_since = NOW() - INTERVAL '31 minutes'")
    requested = await publish.noteStalledTorrents(conn, FakeClient(), torrents)
    rows = {r["info_hash"]: r for r in await conn.fetch("SELECT * FROM mesh_dead_checks")}
    assert requested == 1 and rows[H_PUB]["trackers"] is not None
    assert rows[H_PRIV]["trackers"] is None and rows[H_PRIV]["scraped_at"] is not None
    assert "may not be shared" in rows[H_PRIV]["error"]
    assert "a9" * 20 not in rows, "a torrent that is downloading is not tracked"

    assert await publish.finishDeadCheck(conn, s.owner, H_PUB, [(0, 2), (0, 5)], ["x timeout"])
    assert H_PUB in await reports.deadHashes(conn, [H_PUB]), "the own dead report counts locally"
    assert not await publish.finishDeadCheck(conn, s.owner, H_PUB, [(3, 2)], [])
    assert not await publish.finishDeadCheck(conn, s.owner, H_PUB, [], ["a down", "b down"])
    await publish.noteStalledTorrents(conn, FakeClient(), [FakeTorrent(H_PUB, stalled=False)])
    assert await conn.fetchval("SELECT 1 FROM mesh_dead_checks WHERE info_hash = $1", H_PUB)


async def test_summary_ids_leave_out_kept_private_own_records(safety):
    from app.services.mesh.node import MeshNode

    s, conn = safety, safety.conn
    await _receiveMalware(s)
    await publish.publishRecord(conn, "malware", {"info_hash": H_PUB, "reason": "executable"}, s.owner)
    await membership.writeRecord(conn, s.owner, s.meshId, "malware", {"info_hash": H_PRIV, "reason": "fake"})
    privateId = await conn.fetchval(
        "SELECT record_id FROM mesh_records WHERE payload::jsonb -> 'body' ->> 'info_hash' = $1", H_PRIV
    )
    publicId = await conn.fetchval(
        "SELECT record_id FROM mesh_records WHERE kind = 'malware' AND author_key = $1 "
        "AND payload::jsonb -> 'body' ->> 'info_hash' = $2",
        s.owner.publicKey,
        H_PUB,
    )
    node = MeshNode()
    node.identity = s.owner
    ids = await node._authorIds(conn, s.meshId)
    ownIds = set(ids.get(s.owner.publicKey, []))
    assert privateId not in ownIds
    assert publicId in ownIds
    for member in (s.bravo, s.charlie):
        authored = {
            r["record_id"]
            for r in await conn.fetch(
                "SELECT record_id FROM mesh_records WHERE mesh_id = $1 AND author_key = $2", s.meshId, member.publicKey
            )
        }
        assert authored and authored <= set(ids.get(member.publicKey, []))


async def test_pasted_links_of_reported_torrents_need_confirmation(safety, monkeypatch):
    from fastapi import HTTPException

    from app.api.v1.endpoints import downloads

    s, conn = safety, safety.conn
    await _receiveMalware(s)
    added = []

    class FakeAddClient:
        async def add_torrent(self, torrent, **kwargs):
            added.append(torrent)
            return "e9" * 20

    async def fakeClient():
        return FakeAddClient()

    async def fakeValidate(**kwargs):
        return SimpleNamespace(message="ok")

    async def fakeProfile(*args):
        return None

    async def noop():
        return None

    monkeypatch.setattr(downloads, "_get_client_or_503", fakeClient)
    monkeypatch.setattr(downloads, "validate_and_resume_torrent", fakeValidate)
    monkeypatch.setattr(downloads, "profile_for_item", fakeProfile)
    monkeypatch.setattr(downloads, "_invalidateSnapshots", noop)
    torrentUrl = "https://tracker.example.invalid/download/safety.torrent"
    await conn.execute(
        "INSERT INTO releases (dedupe_key, info_hash, title, normalized_title, indexer, torrent_url) "
        "VALUES ($1, $1, 'Reported', 'reported', 'YTS', $2)",
        H_REPORTED,
        torrentUrl,
    )
    user = SimpleNamespace(username="safetytester")

    async def add(url, confirmed=False):
        body = downloads.AddTorrentRequest(url=url, confirmed_mesh_warning=confirmed)
        output = io.StringIO()
        try:
            with contextlib.redirect_stdout(output):
                await downloads.add_torrent(body=body, current_user=user, conn=conn)
            return 200, output.getvalue()
        except HTTPException as e:
            return e.status_code, e.detail

    magnet = f"magnet:?xt=urn:btih:{H_REPORTED.upper()}&dn=Reported"
    status, detail = await add(magnet)
    assert status == 409 and detail["code"] == reports.MALWARE_CONFIRM_CODE and not added
    status, log = await add(magnet, confirmed=True)
    assert status == 200 and added == [magnet]
    assert "confirmed by safetytester" in log and H_REPORTED in log
    added.clear()
    status, _detail = await add(torrentUrl)
    assert status == 409 and not added, "a pasted .torrent URL Kinora indexed is checked too"
    status, _detail = await add(f"magnet:?xt=urn:btih:{'a7' * 20}")
    assert status == 200 and len(added) == 1


async def test_recovery_asks_for_a_scrape_before_removal(safety, monkeypatch):
    from app.services import seeding_rules
    from app.services.mesh.node import MeshNode

    s, conn = safety, safety.conn
    hSoon, hLater = "e1" * 20, "e2" * 20
    for infoHash in (hSoon, hLater):
        await conn.execute(
            "INSERT INTO releases (dedupe_key, info_hash, title, normalized_title, indexer, mesh_source) "
            "VALUES ($1, $1, 'Stall test', 'stall test', 'YTS', 'YTS')",
            infoHash,
        )
    engine = seeding_rules.SeedingRulesEngine()
    now = datetime.datetime.now()
    torrents = [FakeTorrent(hSoon), FakeTorrent(hLater)]
    states = {hSoon: {"stalled_since": now - datetime.timedelta(minutes=10)}, hLater: {"stalled_since": None}}

    def rules(enabled, minutes):
        return {"auto_recovery_enabled": enabled, "stall_timeout_minutes": minutes}

    # Recovery only removes torrents Kinora added, which have a download history row.
    history = {infoHash: {"media_type": None, "media_id": None} for infoHash in (hSoon, hLater)}
    assert await engine._recovery_due(conn, torrents, {}, states, rules(True, 5), now) == []
    assert await engine._recovery_due(conn, torrents, history, states, rules(True, 5), now) == [hSoon]
    assert await engine._recovery_due(conn, torrents, history, states, rules(True, 60), now) == []
    assert await engine._recovery_due(conn, torrents, history, states, rules(False, 5), now) == []

    async def profileOn(*args):
        return (False, True)

    engine._get_media_flags = profileOn
    assert await engine._recovery_due(conn, torrents, history, states, rules(False, 5), now) == [hSoon]
    assert publish.DEAD_AFTER_MINUTES > 5

    requested = await publish.noteStalledTorrents(conn, FakeClient(), torrents, [hSoon.upper()])
    rows = {
        r["info_hash"]: r
        for r in await conn.fetch("SELECT * FROM mesh_dead_checks WHERE info_hash = ANY($1::text[])", [hSoon, hLater])
    }
    assert requested == 1 and rows[hSoon]["trackers"] is not None and rows[hSoon]["requested_at"] is not None
    assert rows[hLater]["requested_at"] is None

    # Auto-recovery removed hSoon, so the next cycle no longer lists it.
    await publish.noteStalledTorrents(conn, FakeClient(), [FakeTorrent(hLater)], [])
    row = await conn.fetchrow("SELECT * FROM mesh_dead_checks WHERE info_hash = $1", hSoon)
    trackers = json.loads(row["trackers"]) if isinstance(row["trackers"], str) else row["trackers"]
    assert row["scraped_at"] is None and trackers == SCRAPEABLE

    scraped = []

    async def fakeScrapeAll(urls, infoHash):
        scraped.append((infoHash, list(urls)))
        return [(0, 3)], []

    monkeypatch.setattr(scrape, "scrapeAll", fakeScrapeAll)
    node = MeshNode()
    node.identity = s.owner
    node.pool = FakePool(conn)
    node.active = True
    await node.scrapeTick()
    row = await conn.fetchrow("SELECT * FROM mesh_dead_checks WHERE info_hash = $1", hSoon)
    assert any(h == hSoon and len(urls) == 2 for h, urls in scraped)
    assert row["scraped_at"] is not None and row["reported_at"] is not None


async def test_switches_and_mesh_off(safety):
    from app.services.automation import search_engine as engineModule
    from app.services.indexers.base import TorrentRelease

    s, conn = safety, safety.conn
    await _receiveMalware(s)
    await _confirmReported(s)
    await publish.finishDeadCheck(conn, s.owner, H_PUB, [(0, 2)], [])
    await _receive(s, s.bravo, "indexer.status", {"site": "Nyaa", "state": "down"})
    reported = TorrentRelease(title="Reported", indexer="YTS", info_hash=H_REPORTED, seeders=50)

    await conn.execute("UPDATE mesh_settings SET use_malware = FALSE, use_dead = FALSE WHERE id = 1")
    assert not await reports.malwareReports(conn, [H_REPORTED])
    assert not await engineModule._isReleaseHashBlocked(conn, reported, "movie", 1)
    await conn.execute("UPDATE mesh_settings SET share_malware = FALSE WHERE id = 1")
    assert await publish.publishRecord(conn, "malware", {"info_hash": H_PUB, "reason": "fake"}, s.owner) == 0

    await conn.execute(
        "UPDATE mesh_settings SET enabled = FALSE, share_malware = TRUE, use_malware = TRUE, use_dead = TRUE WHERE id = 1"
    )
    assert not await reports.malwareReports(conn, [H_REPORTED])
    assert not await reports.deadHashes(conn, [H_PUB])
    assert not await reports.indexerNotices(conn)
    assert await publish.publishRecord(conn, "malware", {"info_hash": H_PUB, "reason": "fake"}, s.owner) == 0
    assert await publish.noteStalledTorrents(conn, FakeClient(), [FakeTorrent(H_DEAD)]) == 0


async def test_revoked_member_reports_stop_counting(safety):
    s, conn = safety, safety.conn
    await _receiveMalware(s)
    await membership.revokeMember(conn, s.owner, s.meshId, s.charlie.publicKey)
    agg = (await reports.malwareReports(conn, [H_REPORTED])).get(H_REPORTED)
    assert agg and agg["reporters"] == 1
