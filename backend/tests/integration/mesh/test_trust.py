"""Mesh trust: malware report verification through a fake qBittorrent, invites, co-owners and succession, key
rotation and self-revoke, forget requests, per-mesh sharing choices, the sharing preview, notifications and the
identity backup, against the session database."""

import asyncio
import base64
import json
import time
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.services.mesh import keys, membership, notify, preview, privacy, publish, records, reports, verify
from app.services.mesh.identity import Identity, publicKeyHex
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.privateSupport import FakePool, usePool

pytestmark = pytest.mark.usefixtures("allowPrivateAddresses")


async def refusal(coroutine):
    """The refusal message of the awaited call, or None when it succeeds."""
    try:
        await coroutine
    except (records.RecordError, membership.MeshError, keys.MeshKeyError, ValueError) as e:
        return str(e)
    return None


async def storeAs(conn, meshId, identity, kind, body, events=None, created=None):
    """Build a record signed by identity, optionally backdated to created, and store it as received."""
    uid = await conn.fetchval("SELECT mesh_uid FROM meshes WHERE id = $1", meshId)
    record = records.build(uid, kind, identity.publicKey, body, identity.sign)
    if created is not None:
        value = json.loads(record.payload)
        value["created"] = created
        value["expires"] = created + records.KINDS[kind].maxLifetimeDays * 86400
        payload = records.canonical(value)
        record = records.parse(payload, identity.sign(payload.encode()).hex())
    async with conn.transaction():
        await membership.storeRecord(conn, meshId, record, events=events)
    return record


class FakeTorrent:
    def __init__(self, infoHash, tags, size=0, downloaded=0):
        from app.services.download_clients.base import TorrentState

        self.hash = infoHash
        self.tags = list(tags)
        self.size = size
        self.downloaded = downloaded
        self.state = TorrentState.DOWNLOADING
        self.progress = 0.0


class FakeQbit:
    """Records every call. Metadata arrives only when the test delivers it, and file data never does."""

    def __init__(self, files, version=(2, 11, 2), prefs=None, private=()):
        self.files = files
        self.version = version
        self.prefs = prefs or {"queueing_enabled": False}
        self.private = set(private)
        self.torrents = {}
        self.added = []
        self.deleted = []
        self.paused = []
        self.resumed = []

    def deliverMetadata(self, infoHash):
        from app.services.download_clients.base import TorrentState

        torrent = self.torrents[infoHash]
        torrent.size = sum(f["size"] for f in self.files[infoHash])
        # stopCondition MetadataReceived stops the torrent the moment its metadata arrives.
        torrent.state = TorrentState.PAUSED

    async def webapi_version(self):
        return self.version

    async def get_preferences(self):
        return self.prefs

    async def get_torrents(self, hashes=None, category=None, tag=None, filter=None):
        from app.services.download_clients.base import TorrentState

        wanted = {"downloading": TorrentState.DOWNLOADING}.get(filter)
        return [
            t
            for t in self.torrents.values()
            if (tag is None or tag in t.tags) and (wanted is None or t.state == wanted)
        ]

    async def get_torrent(self, infoHash):
        return self.torrents.get(infoHash)

    async def add_torrent(
        self,
        torrent,
        save_path=None,
        category=None,
        tags=None,
        paused=False,
        known_hash=None,
        stop_condition=None,
    ):
        self.added.append(
            {
                "torrent": torrent,
                "tags": tags,
                "paused": paused,
                "hash": known_hash,
                "stop": stop_condition,
                "save_path": save_path,
                "category": category,
            }
        )
        self.torrents[known_hash] = FakeTorrent(known_hash, tags or [])
        return known_hash

    async def get_torrent_files(self, infoHash):
        torrent = self.torrents.get(infoHash)
        return list(self.files.get(infoHash) or []) if torrent and torrent.size else []

    async def is_private_torrent(self, infoHash):
        return infoHash in self.private

    async def pause_torrent(self, infoHash):
        self.paused.append(infoHash)
        return True

    async def resume_torrent(self, infoHash):
        self.resumed.append(infoHash)
        return True

    async def delete_torrent(self, infoHash, delete_files=False):
        self.deleted.append((infoHash, delete_files))
        self.torrents.pop(infoHash, None)
        return True


@pytest.fixture
async def trust(txConn):
    """A mesh owned by this instance, with the mesh switched on and two plain members."""
    conn = txConn
    owner, bravo, charlie = makeIdentity("Alpha"), makeIdentity("Bravo"), makeIdentity("Charlie")
    await conn.execute("UPDATE mesh_settings SET enabled = TRUE, public_key = $1 WHERE id = 1", owner.publicKey)
    meshId = await membership.createMesh(conn, owner, "Trust test")
    for member in (bravo, charlie):
        await membership.writeRecord(
            conn, owner, meshId, "member.add", {"key": member.publicKey, "name": member.displayName, "admin": False}
        )
    return SimpleNamespace(conn=conn, owner=owner, bravo=bravo, charlie=charlie, meshId=meshId)


H = SimpleNamespace(
    conf="c1" * 20,
    clean="c2" * 20,
    noMeta="c3" * 20,
    priv="c4" * 20,
    flag="c5" * 20,
    unknown="c6" * 20,
    existing="c7" * 20,
    data="c8" * 20,
    own="c9" * 20,
)
STORED_MAGNET = (
    f"magnet:?xt=urn:btih:{H.conf.upper()}&dn=Some.Movie&tr=udp%3A%2F%2Ftracker.example.org%3A1337%2Fannounce"
    "&tr=wss%3A%2F%2Fsocket.example.org&xs=https%3A%2F%2Fsite.example.org%2Ffile.torrent"
)
VERIFY_FILES = {
    H.conf: [{"name": "Movie/movie.mkv", "size": 900}, {"name": "Movie/setup.exe", "size": 5}],
    H.clean: [{"name": "Movie/movie.mkv", "size": 900}, {"name": "Movie/info.nfo", "size": 1}],
    H.noMeta: [],
    H.existing: [{"name": "Show/show.mkv", "size": 800}],
    H.data: [{"name": "Movie/movie.mkv", "size": 900}],
}
REPORTED = [H.conf, H.clean, H.noMeta, H.priv, H.flag, H.unknown, H.existing, H.data]


async def _seedReports(s):
    conn = s.conn
    await conn.execute(
        "INSERT INTO custom_indexers (name, kind, base_url, is_private) VALUES ('TrustPriv', 'unit3d', 'https://p', TRUE)"
    )
    seeded = (
        (H.conf, "YTS", "YTS", STORED_MAGNET),
        (H.clean, "YTS", "YTS", None),
        (H.noMeta, "1337x", "1337x", None),
        (H.priv, "TrustPriv", None, None),
        (H.flag, "YTS", "YTS", None),
        (H.existing, "YTS", "YTS", None),
        (H.data, "YTS", "YTS", None),
    )
    for infoHash, indexer, source, magnet in seeded:
        await conn.execute(
            "INSERT INTO releases (dedupe_key, info_hash, title, normalized_title, indexer, mesh_source, magnet_link, torrent_url) "
            "VALUES ($1, $1, 'Trust test', 'trust test', $2, $3, $4, 'https://tracker.example.invalid/x.torrent')",
            infoHash,
            indexer,
            source,
            magnet,
        )
    await privacy.markPrivateTorrent(conn, H.flag)
    for infoHash in REPORTED:
        await storeAs(conn, s.meshId, s.bravo, "malware", {"info_hash": infoHash, "reason": "executable"})
    await storeAs(conn, s.meshId, s.charlie, "malware", {"info_hash": H.clean, "reason": "fake"})
    await conn.execute(
        "INSERT INTO releases (dedupe_key, info_hash, title, normalized_title, indexer, mesh_source) "
        "VALUES ($1, $1, 'Own', 'own', 'YTS', 'YTS')",
        H.own,
    )
    await storeAs(conn, s.meshId, s.owner, "malware", {"info_hash": H.own, "reason": "executable"})


async def _runVerification(s):
    """Run check passes until every check that can finish did. Returns the fake client and the most fetching at once."""
    conn = s.conn
    client = FakeQbit(VERIFY_FILES)
    client.torrents[H.existing] = FakeTorrent(H.existing, ["kinora"], size=800)
    maxFetching = 0
    for _ in range(12):
        await verify.runChecks(conn, client)
        fetching = await conn.fetchval("SELECT COUNT(*) FROM mesh_malware_checks WHERE state = 'fetching'")
        maxFetching = max(maxFetching, fetching)
        for torrent in list(client.torrents.values()):
            if VERIFY_FILES.get(torrent.hash) and not torrent.size and torrent.hash != H.data:
                client.deliverMetadata(torrent.hash)
        if H.data in client.torrents and not client.torrents[H.data].downloaded:
            client.torrents[H.data].downloaded = 16384
        await conn.execute(
            "UPDATE mesh_malware_checks SET next_attempt_at = NOW() - INTERVAL '1 second' WHERE state = 'pending'"
        )
    await conn.execute(
        "UPDATE mesh_malware_checks SET started_at = NOW() - make_interval(secs => $1) WHERE state = 'fetching'",
        verify.FETCH_TIMEOUT_SECONDS + 5,
    )
    await verify.runChecks(conn, client)
    return client, maxFetching


async def test_member_reports_queue_checks(trust):
    s, conn = trust, trust.conn
    await _seedReports(s)
    queued = {r["info_hash"]: r["state"] for r in await conn.fetch("SELECT info_hash, state FROM mesh_malware_checks")}
    assert all(queued.get(h) == "pending" for h in REPORTED), queued
    assert H.own not in queued, "the own report is not checked again"
    assert (await reports.malwareReports(conn, [H.conf]))[H.conf]["verification"] == "pending"


async def test_checks_wait_for_a_capable_client_with_room(trust):
    s, conn = trust, trust.conn
    await _seedReports(s)
    oldClient = FakeQbit(VERIFY_FILES, version=(2, 8, 3))
    await verify.runChecks(conn, oldClient)
    assert not oldClient.added, "no check runs on a WebUI API without stopCondition"
    fullClient = FakeQbit(VERIFY_FILES, prefs={"queueing_enabled": True, "max_active_downloads": 1})
    fullClient.torrents["d0" * 20] = FakeTorrent("d0" * 20, ["kinora"], size=10)
    result = await verify.runChecks(conn, fullClient)
    assert not fullClient.added and result.get("deferred"), result


async def test_verification_reads_file_lists(trust):
    from app.services.download_clients.qbittorrent import METADATA_CHECK_TAG

    s, conn = trust, trust.conn
    await _seedReports(s)
    client, maxFetching = await _runVerification(s)
    states = {r["info_hash"]: dict(r) for r in await conn.fetch("SELECT * FROM mesh_malware_checks")}

    assert 0 < maxFetching <= verify.MAX_CONCURRENT
    assert states[H.conf]["state"] == "confirmed"
    assert states[H.conf]["forbidden_files"] == ["Movie/setup.exe"]
    assert states[H.clean]["state"] == "unconfirmed"
    verdicts = {
        (r["author_key"], r["reason"]): r["verdict"]
        for r in await conn.fetch(
            "SELECT author_key, reason, verdict FROM mesh_malware_reports WHERE info_hash = $1", H.clean
        )
    }
    assert verdicts[(s.bravo.publicKey, "executable")] == "contradicted"
    assert verdicts[(s.charlie.publicKey, "fake")] == "unverifiable"
    assert await conn.fetchval("SELECT verdict FROM mesh_malware_reports WHERE info_hash = $1", H.conf) == "confirmed"
    noMeta = states[H.noMeta]
    assert noMeta["state"] == "unavailable" and noMeta["attempts"] == 1
    assert "Trying again in 30 minutes" in (noMeta["detail"] or "")
    assert await conn.fetchval(
        "SELECT next_attempt_at > NOW() + INTERVAL '25 minutes' FROM mesh_malware_checks WHERE info_hash = $1",
        H.noMeta,
    )
    addedHashes = {a["hash"] for a in client.added}
    for infoHash in (H.priv, H.flag, H.unknown):
        assert states[infoHash]["state"] == "pending" and infoHash not in addedHashes
    assert "never private" in (states[H.priv]["detail"] or "")
    assert states[H.existing]["state"] == "unconfirmed", "a torrent already in qBittorrent is read in place"
    assert H.existing in client.torrents and H.existing not in addedHashes
    dataCheck = states[H.data]
    assert dataCheck["state"] == "unavailable" and (H.data, False) in client.deleted
    assert "file data" in dataCheck["detail"]

    assert addedHashes <= {H.conf, H.clean, H.noMeta, H.data}
    for added in client.added:
        assert added["stop"] == "MetadataReceived"
        assert added["tags"] == [METADATA_CHECK_TAG]
        assert added["save_path"] is None and added["category"] is None
        assert added["torrent"].startswith("magnet:?xt=urn:btih:") and ".torrent" not in added["torrent"]
    confMagnet = next(a["torrent"] for a in client.added if a["hash"] == H.conf)
    assert "tracker.example.org" in confMagnet
    assert "wss" not in confMagnet and "dn=" not in confMagnet and "xs=" not in confMagnet
    assert not client.resumed
    assert client.deleted and all(not deleteFiles for _, deleteFiles in client.deleted)
    assert not [t for t in client.torrents.values() if METADATA_CHECK_TAG in t.tags]

    client.torrents["e1" * 20] = FakeTorrent("e1" * 20, [METADATA_CHECK_TAG])
    client.torrents["e2" * 20] = FakeTorrent("e2" * 20, [METADATA_CHECK_TAG, "kinora"])
    await verify.runChecks(conn, client)
    assert "e1" * 20 not in client.torrents, "an orphaned metadata-only torrent is removed"
    assert "e2" * 20 in client.torrents, "a check-tagged torrent with other tags is left alone"


def test_retry_backoff_doubles_with_a_cap():
    assert [verify.retryDelayMinutes(n) for n in (1, 2, 3, 9)] == [30, 60, 120, 1440]


async def test_real_download_replaces_only_a_check_only_torrent():
    from app.services.download_clients.qbittorrent import METADATA_CHECK_TAG, QBittorrentClient

    real = QBittorrentClient.__new__(QBittorrentClient)
    deleted = []
    torrents = {
        "f1" * 20: FakeTorrent("f1" * 20, [METADATA_CHECK_TAG]),
        "f2" * 20: FakeTorrent("f2" * 20, [METADATA_CHECK_TAG, "kinora"]),
    }

    async def guardGet(infoHash):
        return torrents.get(infoHash)

    async def guardDelete(infoHash, delete_files=False):
        deleted.append((infoHash, delete_files))
        return True

    real.get_torrent, real.delete_torrent = guardGet, guardDelete
    await real._remove_metadata_check("f1" * 20)
    await real._remove_metadata_check("f2" * 20)
    assert deleted == [("f1" * 20, False)]


async def test_kill_switch_never_resumes_a_check_only_torrent():
    from app.services import seeding_rules
    from app.services.download_clients.qbittorrent import METADATA_CHECK_TAG

    engine = seeding_rules.SeedingRulesEngine()
    client = FakeQbit({})
    client.torrents["f3" * 20] = FakeTorrent("f3" * 20, [METADATA_CHECK_TAG])
    tagged = []

    async def setTags(infoHash, tags):
        tagged.append(infoHash)
        return True

    client.set_tags = setTags
    await engine._enforce_kill_switch(client, True)
    await engine._enforce_kill_switch(client, False)
    assert "f3" * 20 in client.paused and not tagged
    assert not client.resumed


async def test_lookups_and_downloads_follow_the_check_state(trust, monkeypatch):
    from app.api.v1.endpoints.search import _annotateMeshReports
    from app.services.automation import search_engine as engineModule
    from app.services.indexers.base import TorrentRelease

    s, conn = trust, trust.conn
    await _seedReports(s)
    await _runVerification(s)
    flags = await reports.malwareReports(conn, [H.conf, H.clean, H.noMeta])
    assert [flags[h]["verification"] for h in (H.conf, H.clean, H.noMeta)] == ["confirmed", "unconfirmed", "pending"]
    assert flags[H.clean]["contradicted"] == 1

    def release(infoHash):
        return TorrentRelease(title=infoHash[:4], indexer="YTS", info_hash=infoHash, seeders=5)

    assert await engineModule._isReleaseHashBlocked(conn, release(H.conf), "movie", 1)
    assert not await engineModule._isReleaseHashBlocked(conn, release(H.clean), "movie", 1)
    assert not await engineModule._isReleaseHashBlocked(conn, release(H.noMeta), "movie", 1)
    await conn.execute(
        "UPDATE mesh_malware_checks SET state = 'pending', next_attempt_at = NOW() + INTERVAL '1 hour' WHERE info_hash = $1",
        H.noMeta,
    )
    usePool(monkeypatch, conn)
    kept, later = await engineModule._meshScreen([release(H.conf), release(H.clean), release(H.noMeta)])
    assert [r.info_hash for r in kept] == [H.clean, H.noMeta]
    assert H.noMeta in later and H.clean not in later
    assert await conn.fetchval(
        "SELECT next_attempt_at <= NOW() FROM mesh_malware_checks WHERE info_hash = $1", H.noMeta
    ), "a pending release considered for download moves to the front of the queue"
    rows = [{"title": "Conf", "info_hash": H.conf, "seeders": 1, "magnet_link": ""}]
    await _annotateMeshReports(rows)
    assert rows[0]["mesh_malware"]["verification"] == "confirmed" and rows[0]["mesh_malware"]["reporters"] == 1


async def test_invites_list_the_inviting_admin(trust):
    s, conn = trust, trust.conn
    for identity, host, port in (
        (s.owner, "5.6.7.8", 5000),
        (s.bravo, "5.6.7.9", 5001),
        (s.charlie, "5.6.7.10", 5002),
    ):
        await storeAs(conn, s.meshId, identity, "address", {"host": host, "port": port})
    invite = membership.decodeInvite(await membership.createInvite(conn, s.owner, s.meshId, 1, 1))
    assert invite["peers"] == [{"key": s.owner.publicKey, "host": "5.6.7.8", "port": 5000}]
    await conn.execute(
        "UPDATE mesh_members SET is_admin = TRUE WHERE mesh_id = $1 AND public_key = $2", s.meshId, s.bravo.publicKey
    )
    invite = membership.decodeInvite(await membership.createInvite(conn, s.bravo, s.meshId, 1, 1))
    assert [p["key"] for p in invite["peers"]] == [s.bravo.publicKey]
    assert invite["owner"] == s.owner.publicKey, "the invite names the trust anchor"
    older = dict(
        invite,
        peers=[
            {"key": s.bravo.publicKey, "host": "5.6.7.9", "port": 5001},
            {"key": s.owner.publicKey, "host": "5.6.7.8", "port": 5000},
            {"key": s.charlie.publicKey, "host": "5.6.7.10", "port": 5002},
        ],
    )
    encoded = base64.urlsafe_b64encode(json.dumps(older, separators=(",", ":")).encode()).decode().rstrip("=")
    assert len(membership.decodeInvite(membership.INVITE_PREFIX + encoded)["peers"]) == 3
    await conn.execute(
        "UPDATE mesh_members SET host = NULL, port = NULL WHERE mesh_id = $1 AND public_key = $2",
        s.meshId,
        s.owner.publicKey,
    )
    message = await refusal(membership.createInvite(conn, s.owner, s.meshId, 1, 1))
    assert "not published its mesh address" in (message or "")


async def replayMembers(conn, meshId, anchor):
    """Rebuild the mesh from its relayable records on an empty member list, as a new member would.

    Returns the members and roles before and after the rebuild."""
    from app.services.mesh.node import RELAYABLE_SQL

    def roles(rows):
        return {
            r["public_key"]: (r["is_admin"] or r["is_owner"] or r["is_coowner"], r["is_owner"], r["is_coowner"])
            for r in rows
        }

    query = "SELECT * FROM mesh_members WHERE mesh_id = $1 AND revoked_at IS NULL"
    before = roles(await conn.fetch(query, meshId))
    rows = await conn.fetch(
        f"SELECT r.payload, r.signature, r.kind FROM mesh_records r WHERE r.mesh_id = $1 AND {RELAYABLE_SQL}", meshId
    )
    uid = await conn.fetchval("SELECT mesh_uid FROM meshes WHERE id = $1", meshId)
    async with conn.transaction():
        await conn.execute("UPDATE meshes SET mesh_uid = $2 WHERE id = $1", meshId, "0" * 32)
        fresh = await conn.fetchval(
            "INSERT INTO meshes (mesh_uid, name, owner_key) VALUES ($1, 'Replay', $2) RETURNING id", uid, anchor
        )
        parsed = [records.parse(r["payload"], r["signature"]) for r in rows]
        pending = sorted((p for p in parsed if p.kind in records.MEMBERSHIP_KINDS), key=lambda p: (p.created, p.seq))
        pending += [p for p in parsed if p.kind not in records.MEMBERSHIP_KINDS]
        for _ in range(3):
            retry = []
            for record in pending:
                try:
                    async with conn.transaction():
                        await membership.storeRecord(conn, fresh, record)
                except records.RecordError:
                    retry.append(record)
            pending = retry
        after = roles(await conn.fetch(query, fresh))
        await conn.execute("DELETE FROM meshes WHERE id = $1", fresh)
        await conn.execute("UPDATE meshes SET mesh_uid = $2 WHERE id = $1", meshId, uid)
    return before, after


async def test_coowners_and_succession(txConn):
    conn = txConn
    owner, admin, c1, c2, x, y = (makeIdentity(n) for n in ("Owner", "Admin", "C1", "C2", "X", "Y"))
    meshId = await membership.createMesh(conn, owner, "Co-owner test")
    t = int(time.time()) - 3600
    await storeAs(
        conn, meshId, owner, "member.add", {"key": admin.publicKey, "name": "Admin", "admin": True}, created=t
    )
    for i, member in enumerate((c1, c2, x)):
        body = {"key": member.publicKey, "name": member.displayName, "admin": False}
        await storeAs(conn, meshId, owner, "member.add", body, created=t + 1 + i)
    await storeAs(conn, meshId, admin, "member.add", {"key": y.publicKey, "name": "Y", "admin": False}, created=t + 10)
    await storeAs(conn, meshId, owner, "mesh.coowner", {"key": c1.publicKey, "active": True}, created=t + 20)
    powers = await membership.ownerPowers(conn, meshId, c1.publicKey)
    assert powers["coowner"] and await membership._isAdmin(conn, meshId, c1.publicKey)

    async def refusedRecord(identity, kind, body):
        return await refusal(storeAs(conn, meshId, identity, kind, body)) or ""

    assert "only the owner" in await refusedRecord(admin, "mesh.coowner", {"key": x.publicKey, "active": True})
    assert "only the owner" in await refusedRecord(c1, "mesh.coowner", {"key": c2.publicKey, "active": True})
    stranger = makeIdentity("z").publicKey
    assert "current members" in await refusedRecord(owner, "mesh.coowner", {"key": stranger, "active": True})
    await storeAs(conn, meshId, owner, "mesh.coowner", {"key": c2.publicKey, "active": True}, created=t + 30)
    assert "only the owner can remove a co-owner" in await refusedRecord(c1, "member.revoke", {"key": c2.publicKey})
    assert "cannot be revoked" in await refusedRecord(c1, "member.revoke", {"key": owner.publicKey})
    assert "cannot be removed" in (await refusal(membership.revokeMember(conn, c1, meshId, owner.publicKey)) or "")
    assert "Only the mesh owner" in (await refusal(membership.revokeMember(conn, c1, meshId, c2.publicKey)) or "")
    demote = {"key": c1.publicKey, "name": "C1", "admin": False}
    assert "stay admins" in await refusedRecord(admin, "member.add", demote)
    admin2 = makeIdentity("Admin2")
    await storeAs(conn, meshId, owner, "member.add", {"key": admin2.publicKey, "name": "Admin2", "admin": True})
    assert "owner or a co-owner" in (
        await refusal(membership.revokeMember(conn, admin2, meshId, admin.publicKey)) or ""
    )
    await membership.revokeMember(conn, c1, meshId, admin.publicKey)
    assert await conn.fetchval(
        "SELECT revoked_at IS NOT NULL FROM mesh_members WHERE mesh_id = $1 AND public_key = $2",
        meshId,
        admin.publicKey,
    ), "a co-owner removes an admin"
    resigned = await conn.fetchval(
        "SELECT COUNT(*) FROM mesh_records WHERE mesh_id = $1 AND kind = 'member.add' AND author_key = $2 "
        "AND payload::jsonb -> 'body' ->> 'key' = $3",
        meshId,
        c1.publicKey,
        y.publicKey,
    )
    assert resigned == 1, "the co-owner signs again the memberships the removed admin made"
    await membership.setCoowner(conn, c2, meshId, c2.publicKey, False)
    assert not (await membership.ownerPowers(conn, meshId, c2.publicKey))["coowner"], "a co-owner steps down itself"
    assert "cannot also" in await refusedRecord(owner, "mesh.coowner", {"key": owner.publicKey, "active": True})
    before, after = await replayMembers(conn, meshId, owner.publicKey)
    assert after == before, "a new member rebuilds the same members and roles"

    # Succession when the owner ends its key
    await storeAs(conn, meshId, owner, "mesh.coowner", {"key": c2.publicKey, "active": True})
    events = []
    await storeAs(conn, meshId, owner, "key.revoke", {}, events=events)
    succession = [e for e in events if e["event"] == "succession"]
    assert succession and succession[0]["key"] == c1.publicKey, "the first named co-owner takes over"
    assert await conn.fetchval("SELECT owner_key FROM meshes WHERE id = $1", meshId) == c1.publicKey
    assert await membership.resignAfterRevocation(conn, c2, meshId, owner.publicKey, ownerChanged=True) == 0
    async with conn.transaction():
        written = await membership.resignAfterRevocation(conn, c1, meshId, owner.publicKey, ownerChanged=True)
    assert written >= 4, "the new owner signs every membership again"
    late = {"key": x.publicKey, "name": "X", "admin": True}
    assert "revoked" in await refusedRecord(owner, "member.add", late)
    before, after = await replayMembers(conn, meshId, c1.publicKey)
    assert after == before


async def test_key_rotation_and_self_revoke(txConn):
    from app.services.mesh.node import MeshNode

    conn = txConn
    owner, rot, other = makeIdentity("Owner"), makeIdentity("Rot"), makeIdentity("Other")
    meshId = await membership.createMesh(conn, owner, "Rotation test")
    t = int(time.time()) - 3600
    await storeAs(conn, meshId, owner, "member.add", {"key": rot.publicKey, "name": "Rot", "admin": True}, created=t)
    await storeAs(
        conn, meshId, rot, "member.add", {"key": other.publicKey, "name": "Other", "admin": False}, created=t + 1
    )
    address = await storeAs(conn, meshId, rot, "address", {"host": "9.9.9.9", "port": 4000}, created=t + 2)
    newKey = Ed25519PrivateKey.generate()
    newPublic = publicKeyHex(newKey.public_key())
    badProof = Ed25519PrivateKey.generate().sign(records.rotationStatement(rot.publicKey, newPublic)).hex()
    message = await refusal(storeAs(conn, meshId, rot, "key.rotate", {"new": newPublic, "proof": badProof}))
    assert "proof does not verify" in (message or "")
    clash = newKey.sign(records.rotationStatement(rot.publicKey, other.publicKey)).hex()
    message = await refusal(storeAs(conn, meshId, rot, "key.rotate", {"new": other.publicKey, "proof": clash}))
    assert "already known" in (message or "")

    await conn.execute("UPDATE mesh_settings SET public_key = $1 WHERE id = 1", rot.publicKey)
    result = await keys.rotateKey(conn, rot, newKey)
    memberQuery = "SELECT * FROM mesh_members WHERE mesh_id = $1 AND public_key = $2"
    new = await conn.fetchrow(memberQuery, meshId, newPublic)
    old = await conn.fetchrow(memberQuery, meshId, rot.publicKey)
    assert result["meshes"] >= 1 and new and new["revoked_at"] is None
    assert new["is_admin"], "rotation keeps the admin role"
    assert old["revoked_at"] is not None and old["rotated_to"] == newPublic
    settingsQuery = "SELECT public_key, retired_public_key, retired_reason FROM mesh_settings WHERE id = 1"
    settingsRow = await conn.fetchrow(settingsQuery)
    assert settingsRow["public_key"] == newPublic
    assert settingsRow["retired_public_key"] == rot.publicKey and settingsRow["retired_reason"] == "rotated"
    newIdentity = Identity(newPublic, newKey, "Rot")
    node = MeshNode()
    node.identity = newIdentity
    ids = await node._authorIds(conn, meshId)
    assert address.recordId in ids.get(rot.publicKey, []), "records signed before the rotation are still relayed"
    message = await refusal(storeAs(conn, meshId, rot, "address", {"host": "9.9.9.8", "port": 4001}))
    assert "revoked" in (message or "")
    addedByNew = makeIdentity("n")
    await storeAs(conn, meshId, newIdentity, "member.add", {"key": addedByNew.publicKey, "name": "N", "admin": False})
    assert await membership._isMember(conn, meshId, addedByNew.publicKey), "the new key keeps admin powers"

    ownerNew = Ed25519PrivateKey.generate()
    ownerNewPublic = publicKeyHex(ownerNew.public_key())
    await conn.execute("UPDATE mesh_settings SET public_key = $1 WHERE id = 1", owner.publicKey)
    await keys.rotateKey(conn, owner, ownerNew)
    assert (await membership.ownerPowers(conn, meshId, ownerNewPublic))["owner"]
    assert await conn.fetchval("SELECT owner_key FROM meshes WHERE id = $1", meshId) == owner.publicKey
    before, after = await replayMembers(conn, meshId, owner.publicKey)
    assert after == before

    # Every instance shares one database here, and the owner's kept revocation belongs to the owner's
    # instance, so only the revoking instance's own kept revocations stay.
    await conn.execute("DELETE FROM mesh_key_revocations WHERE public_key = $1", owner.publicKey)
    await conn.execute("UPDATE mesh_settings SET public_key = $1 WHERE id = 1", newPublic)
    await keys.revokeKey(conn, newIdentity)
    row = await conn.fetchrow(
        "SELECT revoked_at, rotated_to FROM mesh_members WHERE mesh_id = $1 AND public_key = $2", meshId, newPublic
    )
    assert row["revoked_at"] is not None and row["rotated_to"] is None
    settingsRow = await conn.fetchrow(settingsQuery)
    assert settingsRow["public_key"] not in (newPublic, rot.publicKey) and settingsRow["retired_reason"] == "revoked"
    message = await refusal(storeAs(conn, meshId, newIdentity, "address", {"host": "9.9.9.7", "port": 4002}))
    assert "revoked" in (message or "")
    ids = await node._authorIds(conn, meshId)
    ownIds = await conn.fetch(
        "SELECT record_id, kind FROM mesh_records WHERE mesh_id = $1 AND author_key = $2", meshId, newPublic
    )
    assert set(ids.get(newPublic, [])) == {r["record_id"] for r in ownIds if r["kind"] == "key.revoke"}
    ownerIdentity = Identity(ownerNewPublic, ownerNew, "Owner")
    async with conn.transaction():
        written = await membership.resignAfterRevocation(conn, ownerIdentity, meshId, newPublic)
    assert written >= 1, "the owner signs again the memberships the ended admin key made"
    retiredRevoked = await conn.fetchval(
        "SELECT count(*) FROM mesh_records WHERE mesh_id = $1 AND author_key = $2 AND kind = 'key.revoke'",
        meshId,
        rot.publicKey,
    )
    assert retiredRevoked == 1, "the self-revoke also publishes the retired key's kept revocation"
    async with conn.transaction():
        await membership.resignAfterRevocation(conn, ownerIdentity, meshId, rot.publicKey)
    before, after = await replayMembers(conn, meshId, owner.publicKey)
    assert after == before


async def test_forget_request(txConn):
    conn = txConn
    owner, leaver, added = makeIdentity("Owner"), makeIdentity("Leaver"), makeIdentity("Added")
    meshId = await membership.createMesh(conn, owner, "Forget test")
    t = int(time.time()) - 600
    await storeAs(
        conn, meshId, owner, "member.add", {"key": leaver.publicKey, "name": "Leaver", "admin": True}, created=t
    )
    memberAdd = await storeAs(
        conn, meshId, leaver, "member.add", {"key": added.publicKey, "name": "Added", "admin": False}, created=t + 1
    )
    address = await storeAs(conn, meshId, leaver, "address", {"host": "8.8.4.4", "port": 4100}, created=t + 2)
    malware = await storeAs(conn, meshId, leaver, "malware", {"info_hash": "b7" * 20, "reason": "fake"}, created=t + 3)
    dead = await storeAs(
        conn, meshId, leaver, "dead", {"info_hash": "b8" * 20, "seeders": 0, "leechers": 0}, created=t + 4
    )
    events = []
    forget = await storeAs(conn, meshId, leaver, "forget", {}, events=events)
    remaining = {
        r["record_id"]
        for r in await conn.fetch(
            "SELECT record_id FROM mesh_records WHERE mesh_id = $1 AND author_key = $2", meshId, leaver.publicKey
        )
    }
    assert not {address.recordId, malware.recordId, dead.recordId} & remaining
    assert memberAdd.recordId in remaining and forget.recordId in remaining
    received = await conn.fetchval(
        "SELECT (SELECT COUNT(*) FROM mesh_malware_reports WHERE author_key = $1) "
        "+ (SELECT COUNT(*) FROM mesh_dead_reports WHERE author_key = $1)",
        leaver.publicKey,
    )
    assert received == 0
    row = await conn.fetchrow(
        "SELECT host, revoked_at, forgotten_at FROM mesh_members WHERE mesh_id = $1 AND public_key = $2",
        meshId,
        leaver.publicKey,
    )
    assert row["host"] is None and row["revoked_at"] is None and row["forgotten_at"] is not None
    assert await membership._isMember(conn, meshId, added.publicKey)
    with pytest.raises(records.RecordError) as offeredAgain:
        async with conn.transaction():
            await membership.storeRecord(conn, meshId, records.parse(malware.payload, malware.signature))
    assert str(offeredAgain.value) == membership.FORGOTTEN_ERROR
    later = await storeAs(
        conn, meshId, leaver, "address", {"host": "8.8.4.5", "port": 4101}, created=int(time.time()) + 2
    )
    assert later is not None, "a record written after the forget request is accepted"
    assert "forget" in records.MEMBERSHIP_KINDS and events and events[0]["event"] == "forgot"

    await conn.execute("UPDATE mesh_settings SET public_key = $1 WHERE id = 1", owner.publicKey)
    left = await membership.leaveMesh(conn, meshId, forget=True, identity=owner)
    mesh = await conn.fetchrow("SELECT leave_requested_at FROM meshes WHERE id = $1", meshId)
    assert left and mesh and mesh["leave_requested_at"] is not None
    ownForget = await conn.fetchval(
        "SELECT COUNT(*) FROM mesh_records WHERE mesh_id = $1 AND kind = 'forget' AND author_key = $2",
        meshId,
        owner.publicKey,
    )
    assert ownForget == 1
    assert meshId not in await publish._activeMeshes(conn, owner.publicKey), "a mesh being left gets no new reports"
    left = await membership.leaveMesh(conn, meshId)
    assert not left and not await conn.fetchval("SELECT 1 FROM meshes WHERE id = $1", meshId)


RECORD_COLUMNS = "mesh_id, record_id, kind, author_key, payload, signature"


async def _overrideMeshes(conn, owner, bravo):
    m1 = await membership.createMesh(conn, owner, "Override one")
    m2 = await membership.createMesh(conn, owner, "Override two")
    for meshId in (m1, m2):
        await membership.writeRecord(
            conn, owner, meshId, "member.add", {"key": bravo.publicKey, "name": "Bravo", "admin": False}
        )
    hPub = "a9" * 20
    await conn.execute(
        "INSERT INTO releases (dedupe_key, info_hash, title, normalized_title, indexer, mesh_source) "
        "VALUES ($1, $1, 'Override', 'override', 'YTS', 'YTS')",
        hPub,
    )
    return m1, m2, hPub


async def test_per_mesh_kind_choices(trust):
    from app.services.mesh.node import MeshNode

    s, conn = trust, trust.conn
    m1, m2, hPub = await _overrideMeshes(conn, s.owner, s.bravo)
    await conn.execute("INSERT INTO mesh_share_overrides (mesh_id, kind, share) VALUES ($1, 'malware', FALSE)", m1)
    await publish.publishRecord(conn, "malware", {"info_hash": hPub, "reason": "executable"}, s.owner)
    written = {
        r["mesh_id"]
        for r in await conn.fetch(
            "SELECT mesh_id FROM mesh_records WHERE kind = 'malware' AND mesh_id = ANY($1::int[])", [m1, m2]
        )
    }
    assert written == {m2}, "a mesh that turned a kind off gets no record when writing"
    forced = await membership.writeRecord(conn, s.owner, m1, "malware", {"info_hash": hPub, "reason": "fake"})
    node = MeshNode()
    node.identity = s.owner
    row = await conn.fetchrow(f"SELECT {RECORD_COLUMNS} FROM mesh_records WHERE record_id = $1", forced.recordId)
    assert await node.outgoingItems(conn, m1, [row]) == [], "the send boundary keeps back a kind turned off"
    assert await node.outgoingItems(conn, m2, [row]) == [], "a record is never sent to another mesh"
    assert forced.recordId not in (await node._authorIds(conn, m1)).get(s.owner.publicKey, [])
    m2Row = await conn.fetchrow(
        f"SELECT {RECORD_COLUMNS} FROM mesh_records WHERE mesh_id = $1 AND kind = 'malware'", m2
    )
    assert len(await node.outgoingItems(conn, m2, [m2Row])) == 1
    await conn.execute("UPDATE mesh_settings SET share_malware = FALSE WHERE id = 1")
    assert await node.outgoingItems(conn, m2, [m2Row]) == [], "the global switch holds back a mesh that follows it"
    await conn.execute("INSERT INTO mesh_share_overrides (mesh_id, kind, share) VALUES ($1, 'malware', TRUE)", m2)
    assert len(await node.outgoingItems(conn, m2, [m2Row])) == 1, "a mesh can share a kind turned off globally"


async def test_per_mesh_indexer_choices(trust):
    from app.services.mesh.node import MeshNode

    s, conn = trust, trust.conn
    m1, m2, hPub = await _overrideMeshes(conn, s.owner, s.bravo)
    await conn.execute(
        "INSERT INTO custom_indexers (name, kind, base_url, is_private) VALUES "
        "('OverPub', 'torznab', 'https://o', FALSE), ('OverPriv', 'unit3d', 'https://q', TRUE)"
    )
    hCustom = "a8" * 20
    await conn.execute(
        "INSERT INTO releases (dedupe_key, info_hash, title, normalized_title, indexer) "
        "VALUES ($1, $1, 'Custom', 'custom', 'OverPub')",
        hCustom,
    )
    await privacy.setMeshIndexerSharing(conn, m2, "OverPub", True)
    policy = await privacy.sharingPolicy(conn)
    assert privacy.indexerSharesIn(policy, "OverPub", m2) and not privacy.indexerSharesIn(policy, "OverPub", m1)
    assert await privacy.outgoingRelease(conn, hCustom, policy, m2)
    assert not await privacy.outgoingRelease(conn, hCustom, policy, m1)
    message = await refusal(privacy.setMeshIndexerSharing(conn, m1, "OverPriv", True))
    assert "never shared" in (message or "")

    node = MeshNode()
    node.identity = s.owner
    await privacy.setMeshIndexerSharing(conn, m1, "YTS", False)
    m2Record = await membership.writeRecord(conn, s.owner, m2, "malware", {"info_hash": hPub, "reason": "executable"})
    m1Record = await membership.writeRecord(conn, s.owner, m1, "malware", {"info_hash": hPub, "reason": "executable"})
    query = f"SELECT {RECORD_COLUMNS} FROM mesh_records WHERE record_id = $1"
    m1Row = await conn.fetchrow(query, m1Record.recordId)
    m2Row = await conn.fetchrow(query, m2Record.recordId)
    assert await node.outgoingItems(conn, m1, [m1Row]) == [], "a mesh that turned an indexer off keeps its releases"
    assert len(await node.outgoingItems(conn, m2, [m2Row])) == 1
    await privacy.setMeshIndexerSharing(conn, m1, "YTS", None)
    assert len(await node.outgoingItems(conn, m1, [m1Row])) == 1, "clearing the choice follows the global one"


async def test_sharing_preview(trust):
    s, conn = trust, trust.conn
    m1, m2, hPub = await _overrideMeshes(conn, s.owner, s.bravo)
    await publish.publishRecord(conn, "malware", {"info_hash": hPub, "reason": "executable"}, s.owner)
    await conn.execute("INSERT INTO mesh_share_overrides (mesh_id, kind, share) VALUES ($1, 'malware', FALSE)", m1)
    await membership.logActivity(conn, m2, "sent", "Shared a malware report", "malware")
    await membership.logActivity(conn, m2, "sent", "Shared a malware report", "malware")
    data = await preview.sharePreview(conn, m2)
    malware = next(k for k in data["kinds"] if k["kind"] == "malware")
    assert malware["would_share"] == 1 and malware["kept_private"] == 0, malware
    assert malware["sample"] == [{"kind": "malware", "hash": hPub[:8], "site": "YTS"}]
    assert malware["sent"] >= 2
    data1 = await preview.sharePreview(conn, m1)
    malware1 = next(k for k in data1["kinds"] if k["kind"] == "malware")
    assert malware1["would_share"] == 0 and malware1["kept_private"] == 1 and not malware1["share"], malware1
    assert data["releases"]["count"] >= 1 and any(site["site"] == "YTS" for site in data["releases"]["by_site"])
    assert all(len(sample["hash"]) == 8 for sample in data["releases"]["sample"])
    await conn.execute("UPDATE mesh_settings SET enabled = FALSE WHERE id = 1")
    off = await preview.sharePreview(conn)
    assert off["enabled"] is False and off["releases"]["count"] >= 1, "the preview works while the mesh is off"


async def test_mesh_notifications_raise_once(trust, monkeypatch):
    from app.core import webtransport
    from app.services import notifications, web_push

    s, conn = trust, trust.conn
    pushed = []

    async def fakeGetPool():
        raise AssertionError("a second connection was taken")

    async def fakeQueue(notification, conn=None):
        pushed.append(notification["type"])

    monkeypatch.setattr(notifications, "get_pool", fakeGetPool)
    monkeypatch.setattr(notifications, "_queueWebPush", fakeQueue)

    async def noBroadcast(notification):
        return None

    monkeypatch.setattr(webtransport.webtransport_manager, "broadcast_notification", noBroadcast)

    async def count(where, *args):
        return await conn.fetchval(f"SELECT COUNT(*) FROM notifications WHERE {where}", *args)

    newcomer = makeIdentity("Newcomer")
    events = []
    body = {"key": newcomer.publicKey, "name": "Newcomer", "admin": False}
    await storeAs(conn, s.meshId, s.owner, "member.add", body, events=events)
    await notify.memberEvents(conn, s.meshId, s.owner.publicKey, events)
    await notify.memberEvents(conn, s.meshId, s.owner.publicKey, events)
    assert await count("type = $1", f"mesh_joined_{s.meshId}_{newcomer.publicKey[:12]}") == 1
    old = []
    oldBody = {"key": makeIdentity("Old").publicKey, "name": "Old", "admin": False}
    await storeAs(conn, s.meshId, s.owner, "member.add", oldBody, events=old, created=int(time.time()) - 86400 * 400)
    await notify.memberEvents(conn, s.meshId, s.owner.publicKey, old)
    assert await count("title LIKE 'Old joined%'") == 0, "a member that joined before this instance raises nothing"
    removed = []
    await storeAs(conn, s.meshId, s.owner, "member.revoke", {"key": newcomer.publicKey}, events=removed)
    for _ in range(2):
        await notify.memberEvents(conn, s.meshId, s.owner.publicKey, removed)
    assert await count("type = $1", f"mesh_removed_{s.meshId}_{newcomer.publicKey[:12]}") == 1
    selfRemoved = [{"event": "removed", "key": s.bravo.publicKey, "name": "Bravo"}]
    for _ in range(2):
        await notify.memberEvents(conn, s.meshId, s.bravo.publicKey, selfRemoved)
    assert await count("type = $1", f"mesh_self_removed_{s.meshId}") == 1
    for _ in range(3):
        await notify.joinFailed(conn, s.meshId, "invite is unknown, used up, expired or revoked")
    assert await count("type = $1", f"mesh_join_failed_{s.meshId}") == 1
    for _ in range(2):
        await notify.inviteUsedUp(conn, s.meshId, 987654)
    assert await count("type = 'mesh_invite_used_987654'") == 1
    assert sorted(pushed) == sorted(set(pushed)) and len(pushed) == 5, pushed
    assert web_push.categoryForType(f"mesh_joined_{s.meshId}_x").key == "mesh"
    assert web_push.resolvePushTypes({"pushTypes": {"mesh": False}})["mesh"] is False
    assert web_push.resolvePushTypes({})["mesh"] is True
    assert web_push.categoryForType("vpn_killswitch").key == "vpn"


async def test_identity_backup(trust):
    from app.core.security import decrypt_value
    from app.services.mesh import backup

    s, conn = trust, trust.conn
    for identity, host, port in (
        (s.owner, "5.6.7.8", 5000),
        (s.bravo, "5.6.7.9", 5001),
        (s.charlie, "5.6.7.10", 5002),
    ):
        await storeAs(conn, s.meshId, identity, "address", {"host": host, "port": port})
    passphrase = "correct horse battery staple"
    await conn.execute("UPDATE mesh_settings SET backup_include_key = TRUE WHERE id = 1")
    await backup.createBackup(conn, s.owner, passphrase)
    text = (await backup.ownBackup(conn))["blob"]
    envelope = json.loads(text)
    assert envelope["kdf"]["name"] == "argon2id" and envelope["cipher"]["name"] == "aes-256-gcm"
    privateHex = s.owner.privateKey.private_bytes_raw().hex()
    assert privateHex not in text, "the backup file carries no key in the clear"
    _header, full = backup.decrypt(text, passphrase)
    payload = full["identity"]
    assert payload["private_key"] == privateHex
    assert isinstance(payload["meshes"], list) and payload["meshes"] and payload["meshes"][0]["peers"]

    async def decryptRefusal(value, password):
        return await refusal(asyncio.to_thread(backup.decrypt, value, password)) or ""

    assert "password is wrong" in await decryptRefusal(text, "wrong horse battery staple")
    tampered = json.loads(text)
    tampered["owner"] = makeIdentity("x").publicKey
    assert "password is wrong" in await decryptRefusal(json.dumps(tampered), passphrase)
    huge = json.loads(text)
    huge["kdf"]["memory_kib"] = keys.ARGON2_MAX_MEMORY_KIB * 4
    assert "outside the allowed range" in await decryptRefusal(json.dumps(huge), passphrase)
    short = await refusal(asyncio.to_thread(backup.encrypt, full, s.owner.publicKey, "short"))
    assert "at least" in (short or "")
    unknown = json.loads(text)
    unknown["kdf"]["name"] = "scrypt"
    assert "does not know" in await decryptRefusal(json.dumps(unknown), passphrase)
    kept = await backup.importBackup(conn, text, passphrase)
    assert kept["installed"] is None and kept["identity"]["applies"] is False and kept["identity"]["reason"], kept

    await conn.execute("DELETE FROM meshes")
    result = await backup.importBackup(conn, text, passphrase)
    row = await conn.fetchrow("SELECT public_key, private_key FROM mesh_settings WHERE id = 1")
    assert row["public_key"] == s.owner.publicKey and decrypt_value(row["private_key"]) == payload["private_key"]
    joins = await conn.fetch(
        "SELECT m.mesh_uid, j.token, j.peers FROM mesh_join_requests j JOIN meshes m ON m.id = j.mesh_id"
    )
    assert result["installed"] == len(payload["meshes"]) == len(joins)
    assert all(j["token"] == "" and j["peers"] for j in joins), "a reconnect to each mesh needs no invite"
