"""Release fact bundles: validation and size limits, frame compression, what the publishing side may bundle per
mesh, how received facts become release rows, merge, refresh seeders, give way to local rows and leave with a member,
the per-member limits, hash ranges and the sharing preview, against the session database."""

import asyncio
import json
import secrets
import struct
import time
import zlib
from types import SimpleNamespace

import pytest

import app.services.release_index as releaseIndex
from app.services import release_trust
from app.services.indexers.base import TorrentRelease
from app.services.mesh import facts, membership, preview, privacy, protocol, records, reports
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.privateSupport import usePool

SITE = "UnitTestSite"
OTHER_SITE = "UnitOtherSite"
RELEASE_COLUMNS = "info_hash, title, size, mesh_source, seeders, leechers, last_seen_at"


def newHash():
    return secrets.token_hex(20)


def entry(infoHash, title, site=SITE, seen=None, size=1000, seeders=5, leechers=1):
    return {
        "hash": infoHash,
        "title": title,
        "size": size,
        "site": site,
        "seeders": seeders,
        "leechers": leechers,
        "seen": int(time.time()) - 60 if seen is None else seen,
    }


def refusalOf(fn):
    try:
        fn()
    except records.RecordError as e:
        return str(e)
    return None


def build(identity, uid, kind, body, created=None):
    record = records.build(uid, kind, identity.publicKey, body, identity.sign)
    if created is not None:
        value = json.loads(record.payload)
        value["created"] = created
        value["expires"] = created + records.KINDS[kind].maxLifetimeDays * 86400
        payload = records.canonical(value)
        record = records.parse(payload, identity.sign(payload.encode()).hex())
    return record


async def store(conn, meshId, record):
    async with conn.transaction():
        return await membership.storeRecord(conn, meshId, record, peerKey=record.author)


async def addLocal(conn, infoHash, title, indexer="YTS", meshSource="YTS", seeders=7, private=False):
    await conn.execute(
        "INSERT INTO releases (dedupe_key, info_hash, title, normalized_title, indexer, mesh_source, seeders, "
        "private_torrent, last_seen_at) VALUES ($1, $1, $2, $3, $4, $5, $6, $7, NOW())",
        infoHash,
        title,
        releaseIndex.normalizeTitle(title),
        indexer,
        meshSource,
        seeders,
        private,
    )


async def releaseRow(conn, infoHash):
    return await conn.fetchrow("SELECT * FROM releases WHERE info_hash = $1", infoHash)


@pytest.fixture
async def factsMesh(txConn, monkeypatch):
    """Two meshes owned by this instance with release facts on, three members in the first one, and the test sites shared."""
    conn = txConn
    owner, bravo, charlie, delta = (makeIdentity(n) for n in ("Alpha", "Bravo", "Charlie", "Delta"))
    await conn.execute(
        "UPDATE mesh_settings SET enabled = TRUE, public_key = $1, share_releases = TRUE, "
        "use_releases = TRUE, refresh_seeders = TRUE WHERE id = 1",
        owner.publicKey,
    )
    # The test sites are not built-in ones, so they share only through an explicit choice.
    for site in (SITE, OTHER_SITE):
        await conn.execute(
            "INSERT INTO indexer_sharing (indexer, share) VALUES ($1, TRUE) ON CONFLICT (indexer) DO UPDATE SET share = TRUE",
            site,
        )
    m1 = await membership.createMesh(conn, owner, "Release facts test")
    m2 = await membership.createMesh(conn, owner, "Release facts second")
    uid = await conn.fetchval("SELECT mesh_uid FROM meshes WHERE id = $1", m1)
    for member in (bravo, charlie, delta):
        await membership.writeRecord(
            conn, owner, m1, "member.add", {"key": member.publicKey, "name": member.displayName, "admin": False}
        )
    usePool(monkeypatch, conn, releaseIndex)
    return SimpleNamespace(conn=conn, owner=owner, bravo=bravo, charlie=charlie, delta=delta, m1=m1, m2=m2, uid=uid)


def test_a_valid_bundle_builds():
    owner = makeIdentity("Owner")
    good = build(owner, "a" * 32, "release.bundle", {"entries": [entry(newHash(), "Good Title 1080p")]})
    assert good.kind == "release.bundle" and good.known


def _sharedHash():
    infoHash = newHash()
    return [entry(infoHash, "A"), entry(infoHash, "B")]


BAD_ENTRIES = {
    "an entry missing a field": lambda now: [{k: v for k, v in entry(newHash(), "T").items() if k != "site"}],
    "an uppercase hash": lambda now: [entry(newHash().upper(), "T")],
    "a non-printable title": lambda now: [entry(newHash(), "bad\x00title")],
    "a title over the limit": lambda now: [entry(newHash(), "x" * (records.MAX_TITLE_CHARS + 1))],
    "a negative size": lambda now: [entry(newHash(), "T", size=-1)],
    "a boolean seeder count": lambda now: [entry(newHash(), "T", seeders=True)],
    "a seen time in the future": lambda now: [entry(newHash(), "T", seen=now + 3600)],
    "a seen time too old": lambda now: [
        entry(newHash(), "T", seen=now - (records.BUNDLE_SEEN_MAX_AGE_DAYS + 1) * 86400)
    ],
    "a site with spaces around it": lambda now: [entry(newHash(), "T", site=" YTS ")],
    "a duplicate hash": lambda now: _sharedHash(),
    "an empty entry list": lambda now: [],
    "a non-object entry": lambda now: ["abc"],
}


@pytest.mark.parametrize("label", list(BAD_ENTRIES))
def test_malformed_bundles_are_refused(label):
    owner = makeIdentity("Owner")
    entries = BAD_ENTRIES[label](int(time.time()))
    assert refusalOf(lambda: build(owner, "a" * 32, "release.bundle", {"entries": entries})) is not None


def test_bundle_field_and_entry_limits():
    owner, uid = makeIdentity("Owner"), "a" * 32
    extra = {"entries": [entry(newHash(), "T")], "note": "x"}
    assert refusalOf(lambda: build(owner, uid, "release.bundle", extra)) is None, "an extra field is ignored"
    tooMany = [entry(newHash(), "T", size=None) for _ in range(records.BUNDLE_MAX_ENTRIES + 1)]
    assert refusalOf(lambda: build(owner, uid, "release.bundle", {"entries": tooMany})) is not None


def test_bundles_are_packed_under_their_byte_limit():
    owner, uid = makeIdentity("Owner"), "a" * 32
    bigEntries = [entry(newHash(), "B" * 400) for _ in range(200)]
    assert refusalOf(lambda: build(owner, uid, "release.bundle", {"entries": bigEntries})) == "record is too large"
    packed = facts.packEntries(bigEntries, records.BUNDLE_MAX_BYTES, records.BUNDLE_MAX_ENTRIES)
    sizes = [len(build(owner, uid, "release.bundle", {"entries": b}).payload.encode()) for b in packed]
    assert len(packed) > 1 and sum(len(b) for b in packed) == len(bigEntries)
    assert max(sizes) <= records.BUNDLE_MAX_BYTES
    assert max(sizes) > records.MAX_RECORD_BYTES, "a bundle may be larger than other kinds"


def test_other_kinds_keep_the_default_size_limit():
    owner, uid, now = makeIdentity("Owner"), "a" * 32, int(time.time())

    def unknownOfSize(size):
        value = {
            "v": 1,
            "mesh": uid,
            "kind": "future.kind",
            "author": owner.publicKey,
            "seq": 1,
            "created": now,
            "expires": now + 86400,
            "body": {"pad": "p" * size},
        }
        payload = records.canonical(value)
        return records.parse(payload, owner.sign(payload.encode()).hex())

    assert refusalOf(lambda: unknownOfSize(3000)) is None
    assert refusalOf(lambda: unknownOfSize(records.MAX_RECORD_BYTES)) == "record is too large"
    good = build(owner, uid, "release.bundle", {"entries": [entry(newHash(), "Good Title 1080p")]})

    def knownPadded():
        value = json.loads(good.payload)
        value["body"]["entries"][0]["title"] = "t" * 450
        value["kind"] = "address"
        payload = records.canonical(value)
        return records.parse(payload, owner.sign(payload.encode()).hex())

    assert refusalOf(knownPadded) is not None


def test_seeder_bundles():
    owner, uid, now = makeIdentity("Owner"), "a" * 32, int(time.time())
    infoHash = newHash()

    def seeders(**extra):
        body = {"entries": [{"hash": infoHash, "seeders": 3, "leechers": 1, **extra}]}
        return lambda: build(owner, uid, "release.seeders", body)

    assert seeders(at=now)().kind == "release.seeders"
    assert refusalOf(seeders(at=now - 8 * 86400)) is not None, "an old scrape time is refused"
    assert refusalOf(seeders(at=now, title="x")) is None, "a title field is ignored"
    assert records.KINDS["release.bundle"].dailyLimit * 100 >= 100_000
    assert records.KINDS["malware"].dailyLimit == 100


async def readFrom(data, allowCompressed=True):
    reader = asyncio.StreamReader()
    reader.feed_data(data)
    reader.feed_eof()
    return await protocol.readFrame(reader, protocol.MAX_FRAME_BYTES, allowCompressed=allowCompressed)


async def frameError(data, **kwargs):
    try:
        await readFrom(data, **kwargs)
    except protocol.ProtocolError as e:
        return str(e)
    return None


def compressedFrame(body):
    return struct.pack(">I", protocol.COMPRESSED_FLAG | len(body)) + body


async def test_frame_compression():
    owner, uid = makeIdentity("Owner"), "a" * 32
    small = protocol.encodeFrame({"t": "ping"}, compress=True)
    assert not (struct.unpack(">I", small[:4])[0] & protocol.COMPRESSED_FLAG), "a small frame is never compressed"
    entries = [entry(newHash(), f"Compression Test Release {i} 1080p WEB-DL") for i in range(200)]
    bundle = build(owner, uid, "release.bundle", {"entries": entries})
    message = {"t": "records", "items": [{"payload": bundle.payload, "signature": bundle.signature}]}
    plain = protocol.encodeFrame(message)
    packed = protocol.encodeFrame(message, compress=True)
    assert struct.unpack(">I", packed[:4])[0] & protocol.COMPRESSED_FLAG and len(packed) < len(plain)
    assert await readFrom(packed) == message
    assert await frameError(packed, allowCompressed=False) == "compressed frames are not allowed here"
    bomb = zlib.compress(b'{"t":"ping","x":"' + b"0" * (protocol.MAX_FRAME_BYTES * 8) + b'"}', 9)
    assert len(bomb) < protocol.MAX_FRAME_BYTES // 50
    assert await frameError(compressedFrame(bomb)) == "compressed frame inflates past the frame size limit"
    assert await frameError(compressedFrame(packed[4:-10])) == "compressed frame is not complete zlib data"
    assert await frameError(compressedFrame(packed[4:] + b"extra")) == "compressed frame is not complete zlib data"
    assert await frameError(compressedFrame(b"not zlib at all")) == "compressed frame is not valid zlib data"


def test_record_batches_fit_the_frame_limit():
    owner, uid = makeIdentity("Owner"), "a" * 32
    packed = facts.packEntries(
        [entry(newHash(), "R" * 300) for _ in range(1500)], records.BUNDLE_MAX_BYTES, records.BUNDLE_MAX_ENTRIES
    )
    big = [build(owner, uid, "release.bundle", {"entries": b}) for b in packed]
    items = [{"payload": r.payload, "signature": r.signature} for r in big] * 4
    batches = protocol.recordBatches(items)
    sizes = [len(protocol.encodeFrame({"t": "records", "items": b})) for b in batches]
    assert len(batches) > 1 and sum(len(b) for b in batches) == len(items)
    assert max(sizes) <= protocol.MAX_FRAME_BYTES + 4


def test_members_split_the_hash_space():
    memberKeys = [secrets.token_hex(32) for _ in range(3)]
    ranges = [facts.hashRange(k, memberKeys) for k in memberKeys]
    ordered = sorted(ranges)
    assert ordered[0][0] == "00000000" and ordered[0][1] == ordered[1][0]
    assert ordered[1][1] == ordered[2][0] and ordered[2][1] is None
    assert facts.hashRange(memberKeys[0], []) == ("00000000", None), "a member alone covers the whole space"
    for sample in (secrets.token_hex(20) for _ in range(3000)):
        assert sum(1 for low, high in ranges if sample >= low and (high is None or sample < high)) == 1


async def _publishable(s):
    """Five local releases, one for each sharing rule. Returns their hashes and rows."""
    conn = s.conn
    h = SimpleNamespace(pub=newHash(), privFlag=newHash(), privTracker=newHash(), custom=newHash(), other=newHash())
    await addLocal(conn, h.pub, "Publish Public One 1080p", indexer=SITE, meshSource=SITE)
    await addLocal(conn, h.privFlag, "Publish Private Flag 1080p", indexer=SITE, meshSource=SITE, private=True)
    await conn.execute(
        "INSERT INTO custom_indexers (name, kind, base_url, is_private) VALUES "
        "('Unit private tracker', 'unit3d', 'https://private.invalid', TRUE), "
        "('Unit custom public', 'unit3d', 'https://custom.invalid', FALSE)"
    )
    await addLocal(
        conn, h.privTracker, "Publish Private Tracker 1080p", indexer="Unit private tracker", meshSource=None
    )
    await addLocal(conn, h.custom, "Publish Custom 1080p", indexer="Unit custom public", meshSource=None)
    await addLocal(conn, h.other, "Publish Other Site 1080p", indexer=OTHER_SITE, meshSource=OTHER_SITE)
    rows = await conn.fetch(
        f"SELECT {RELEASE_COLUMNS} FROM releases WHERE info_hash = ANY($1::text[])",
        [h.pub, h.privFlag, h.privTracker, h.custom, h.other],
    )
    return h, rows


async def _latestBundle(conn, meshId, authorKey=None):
    query = "SELECT payload FROM mesh_records WHERE mesh_id = $1 AND kind = 'release.bundle'"
    args = [meshId]
    if authorKey:
        query += " AND author_key = $2"
        args.append(authorKey)
    return await conn.fetchval(query + " ORDER BY id DESC LIMIT 1", *args)


async def test_only_shareable_releases_are_bundled(factsMesh):
    s, conn = factsMesh, factsMesh.conn
    h, rows = await _publishable(s)
    sources = await privacy.shareableSources(conn, await privacy.sharingPolicy(conn), s.m1)
    assert SITE in sources and "Unit private tracker" not in sources
    written, sent, _last = await facts.publishReleases(conn, s.owner, s.m1, rows)
    bundle = await _latestBundle(conn, s.m1, s.owner.publicKey)
    names = set(facts.bundleHashes(bundle or ""))
    assert written == 1 and names == {h.pub, h.other}, (written, sent, names)
    entries = json.loads(bundle)["body"]["entries"]
    assert all(set(e) == {"hash", "title", "size", "site", "seeders", "leechers", "seen"} for e in entries)
    assert "magnet" not in bundle and "http" not in bundle and "uploader" not in bundle
    ownFacts = await conn.fetchval(
        "SELECT COUNT(*) FROM mesh_release_facts WHERE mesh_id = $1 AND author_key = $2", s.m1, s.owner.publicKey
    )
    assert ownFacts == 2, "this instance keeps its own published entries as facts"
    again = await facts.unpublishedByHash(conn, s.m1, s.owner.publicKey, [SITE, OTHER_SITE], "", 100)
    assert not {r["info_hash"] for r in again} & {h.pub, h.other}
    pending = await facts.unpublishedByHash(conn, s.m2, s.owner.publicKey, [SITE, OTHER_SITE], "", 100)
    assert {h.pub, h.other} <= {r["info_hash"] for r in pending}, "bundles are per mesh"


async def test_per_mesh_choices_shape_bundles(factsMesh):
    s, conn = factsMesh, factsMesh.conn
    h, rows = await _publishable(s)
    await facts.publishReleases(conn, s.owner, s.m1, rows)
    await privacy.setMeshIndexerSharing(conn, s.m2, OTHER_SITE, False)
    assert OTHER_SITE not in await privacy.shareableSources(conn, await privacy.sharingPolicy(conn), s.m2)
    await facts.publishReleases(conn, s.owner, s.m2, rows)
    assert set(facts.bundleHashes(await _latestBundle(conn, s.m2) or "")) == {h.pub}

    await conn.execute(
        "INSERT INTO mesh_share_overrides (mesh_id, kind, share) VALUES ($1, 'release.bundle', FALSE)", s.m2
    )
    late = newHash()
    await addLocal(conn, late, "Publish Late 1080p", indexer=SITE, meshSource=SITE)
    lateRows = await conn.fetch(f"SELECT {RELEASE_COLUMNS} FROM releases WHERE info_hash = $1", late)
    assert (await facts.publishReleases(conn, s.owner, s.m2, lateRows))[0] == 0
    assert (await facts.publishReleases(conn, s.owner, s.m1, lateRows))[0] == 1


async def test_bundles_naming_a_release_found_private_are_kept_back(factsMesh):
    s, conn = factsMesh, factsMesh.conn
    h, rows = await _publishable(s)
    await facts.publishReleases(conn, s.owner, s.m1, rows)
    ownBundles = await conn.fetch(
        "SELECT record_id, kind, payload FROM mesh_records WHERE mesh_id = $1 AND author_key = $2 AND kind = 'release.bundle'",
        s.m1,
        s.owner.publicKey,
    )
    triples = [(r["record_id"], r["kind"], facts.bundleHashes(r["payload"])) for r in ownBundles]
    policy = await privacy.sharingPolicy(conn)
    assert not await facts.keptBackBundles(conn, s.m1, triples, policy, s.owner.publicKey)
    await privacy.markPrivateTorrent(conn, h.other)
    kept = await facts.keptBackBundles(conn, s.m1, triples, await privacy.sharingPolicy(conn), s.owner.publicKey)
    containing = {t[0] for t in triples if h.other in t[2]}
    assert kept == containing and len(containing) == 1


async def _received(s):
    """Bravo's bundle naming a torrent known only from the mesh and one this instance indexed itself."""
    conn = s.conn
    word = "zqmeshunit" + secrets.token_hex(3)
    r = SimpleNamespace(word=word, mesh=newHash(), local=newHash())
    await addLocal(conn, r.local, f"{word} Local Original 1080p", seeders=9)
    r.localBefore = dict(await releaseRow(conn, r.local))
    bundle = build(
        s.bravo,
        s.uid,
        "release.bundle",
        {
            "entries": [
                entry(r.mesh, f"{word} Mesh Only 1080p BluRay x264-GRP", site="1337x", size=5000, seeders=40),
                entry(r.local, f"{word} Renamed By Member", site="1337x", seeders=999),
            ]
        },
    )
    assert await store(conn, s.m1, bundle)
    return r


async def test_a_mesh_only_torrent_gets_a_mesh_row(factsMesh):
    s, conn = factsMesh, factsMesh.conn
    r = await _received(s)
    mesh = await releaseRow(conn, r.mesh)
    assert mesh["indexer"] == facts.MESH_INDEXER and mesh["mesh_origin_key"] == s.bravo.publicKey
    assert mesh["mesh_origin_site"] == "1337x" and mesh["mesh_origin_mesh"] == s.m1
    assert mesh["mesh_source"] is None and list(mesh["origin_sites"] or []) == [], "never shareable as its own"
    assert mesh["magnet_link"].startswith(f"magnet:?xt=urn:btih:{r.mesh}")
    assert all(facts.urllib.parse.quote(t, safe="") in mesh["magnet_link"] for t in facts.PUBLIC_TRACKERS)
    assert mesh["quality"] == "1080p" and mesh["source"] == "BLURAY"
    assert dict(await releaseRow(conn, r.local)) == r.localBefore, "a member's fact never changes an own row"
    assert await conn.fetchval("SELECT COUNT(*) FROM releases WHERE info_hash = $1", r.local) == 1


async def test_search_labels_mesh_rows_and_trusts_them_least(factsMesh):
    s, conn = factsMesh, factsMesh.conn
    r = await _received(s)
    byHash = {release.info_hash: release for release in await releaseIndex.searchLocal(r.word)}
    meshResult = byHash.get(r.mesh)
    assert meshResult is not None and meshResult.indexer == facts.MESH_INDEXER
    assert meshResult.raw_data.get("mesh", {}).get("site") == "1337x"
    assert meshResult.raw_data["mesh"].get("member") == "Bravo"
    assert byHash.get(r.local) and byHash[r.local].title == r.localBefore["title"]
    annotated = (await release_trust.annotate([meshResult]))[0]
    assert not release_trust.isAllowed(annotated, "balanced")[0]
    assert not release_trust.isAllowed(annotated, "trusted")[0]
    assert release_trust.isAllowed(annotated, "open")[0]

    await conn.execute("UPDATE mesh_settings SET use_releases = FALSE WHERE id = 1")
    hidden = {release.info_hash for release in await releaseIndex.searchLocal(r.word)}
    assert r.mesh not in hidden and r.local in hidden, "the use switch hides mesh rows"
    await conn.execute("UPDATE mesh_settings SET use_releases = TRUE, enabled = FALSE WHERE id = 1")
    hidden = {release.info_hash for release in await releaseIndex.searchLocal(r.word)}
    assert r.mesh not in hidden and r.local in hidden, "the mesh switch hides mesh rows"


async def test_mesh_rows_are_never_shared_again(factsMesh):
    s, conn = factsMesh, factsMesh.conn
    r = await _received(s)
    policy = await privacy.sharingPolicy(conn)
    assert await privacy.outgoingRelease(conn, r.mesh, policy, s.m1) is None
    assert r.mesh not in await privacy.shareableHashes(conn, [r.mesh], policy, s.m1)
    meshRows = await conn.fetch(f"SELECT {RELEASE_COLUMNS} FROM releases WHERE info_hash = $1", r.mesh)
    assert (await facts.publishReleases(conn, s.owner, s.m1, meshRows))[0] == 0
    await privacy.setIndexerSharing(conn, facts.MESH_INDEXER, True)
    assert (await releaseRow(conn, r.mesh))["mesh_source"] is None


async def _merged(s, word):
    conn, now = s.conn, int(time.time())
    merge = newHash()
    sightings = (
        (s.bravo, f"{word} Wrong Name", 300, 1, SITE),
        (s.charlie, f"{word} Right Name", 200, 2, "YTS"),
        (s.delta, f"{word} Right Name", 100, 3, "YTS"),
    )
    for member, title, age, seeders, site in sightings:
        body = {"entries": [entry(merge, title, seen=now - age, seeders=seeders, site=site)]}
        await store(conn, s.m1, build(member, s.uid, "release.bundle", body))
    return merge


async def test_facts_from_several_members_merge(factsMesh):
    s, conn = factsMesh, factsMesh.conn
    word = "zqmeshunit" + secrets.token_hex(3)
    merge = await _merged(s, word)
    merged = await releaseRow(conn, merge)
    assert merged["title"] == f"{word} Right Name", "the title most members agree on wins"
    assert merged["seeders"] == 3 and merged["mesh_origin_members"] == 3, "the newest fact gives the seeders"
    assert merged["mesh_origin_key"] == s.charlie.publicKey and merged["mesh_origin_site"] == "YTS"
    now = int(time.time())
    older = build(
        s.charlie,
        s.uid,
        "release.bundle",
        {"entries": [entry(merge, f"{word} Older", seen=now - 4000)]},
        created=now - 3600,
    )
    await store(conn, s.m1, older)
    fact = await conn.fetchval(
        "SELECT title FROM mesh_release_facts WHERE mesh_id = $1 AND author_key = $2 AND info_hash = $3",
        s.m1,
        s.charlie.publicKey,
        merge,
    )
    assert fact == f"{word} Right Name", "an older bundle never replaces a newer fact"


async def test_seeder_bundles_refresh_tracker_counts(factsMesh):
    s, conn = factsMesh, factsMesh.conn
    r = await _received(s)
    meshBefore = dict(await releaseRow(conn, r.mesh))
    await conn.execute("UPDATE releases SET last_seen_at = NOW() - INTERVAL '10 days' WHERE info_hash = $1", r.mesh)
    assert r.mesh not in {x.info_hash for x in await releaseIndex.searchLocal(r.word, max_age_days=7)}
    at = int(time.time())
    newer = {"entries": [{"hash": r.mesh, "seeders": 55, "leechers": 4, "at": at}]}
    await store(conn, s.m1, build(s.charlie, s.uid, "release.seeders", newer))
    refreshed = await releaseRow(conn, r.mesh)
    assert refreshed["tracker_seeders"] == 55 and refreshed["seeders"] == meshBefore["seeders"]
    assert refreshed["title"] == meshBefore["title"]
    older = {"entries": [{"hash": r.mesh, "seeders": 1, "leechers": 0, "at": at - 600}]}
    await store(conn, s.m1, build(s.bravo, s.uid, "release.seeders", older))
    assert (await releaseRow(conn, r.mesh))["tracker_seeders"] == 55
    fresh = {x.info_hash: x for x in await releaseIndex.searchLocal(r.word, max_age_days=7)}
    assert r.mesh in fresh and fresh[r.mesh].seeders == 55 and fresh[r.mesh].raw_data.get("tracker_seen_at")


async def test_member_seeder_bundles_never_change_an_own_row(factsMesh):
    s, conn = factsMesh, factsMesh.conn
    r = await _received(s)
    body = {"entries": [{"hash": r.local, "seeders": 5000, "leechers": 1, "at": int(time.time())}]}
    await store(conn, s.m1, build(s.charlie, s.uid, "release.seeders", body))
    assert dict(await releaseRow(conn, r.local)) == r.localBefore


async def test_an_own_listing_replaces_the_mesh_row(factsMesh):
    s, conn = factsMesh, factsMesh.conn
    r = await _received(s)
    release = TorrentRelease(
        title=f"{r.word} Mesh Only 1080p BluRay x264-GRP",
        info_hash=r.mesh,
        indexer="1337x",
        seeders=12,
        origin_sites=["1337x"],
    )
    assert await releaseIndex.upsertReleases([release]) == 1
    taken = await releaseRow(conn, r.mesh)
    assert taken["mesh_origin_key"] is None and taken["indexer"] == "1337x" and taken["mesh_source"] == "1337x"
    assert await conn.fetchval("SELECT COUNT(*) FROM releases WHERE info_hash = $1", r.mesh) == 1
    localResult = [x for x in await releaseIndex.searchLocal(r.word) if x.info_hash == r.mesh][0]
    annotated = (await release_trust.annotate([localResult]))[0]
    assert release_trust.isAllowed(annotated, "balanced")[0] and "mesh" not in localResult.raw_data
    await store(conn, s.m1, build(s.delta, s.uid, "release.bundle", {"entries": [entry(r.mesh, f"{r.word} Rename")]}))
    assert (await releaseRow(conn, r.mesh))["indexer"] == "1337x", "later facts change nothing"


async def test_member_removal_and_expiry_take_facts_away(factsMesh):
    s, conn = factsMesh, factsMesh.conn
    word = "zqmeshunit" + secrets.token_hex(3)
    merge = await _merged(s, word)
    bravoOnly = newHash()
    await store(conn, s.m1, build(s.bravo, s.uid, "release.bundle", {"entries": [entry(bravoOnly, f"{word} Bravo")]}))
    assert await releaseRow(conn, bravoOnly) is not None
    await membership.writeRecord(conn, s.owner, s.m1, "member.revoke", {"key": s.bravo.publicKey})
    assert await releaseRow(conn, bravoOnly) is None, "the rows only the removed member listed go"
    assert await conn.fetchval("SELECT COUNT(*) FROM mesh_release_facts WHERE author_key = $1", s.bravo.publicKey) == 0
    merged = await releaseRow(conn, merge)
    assert merged is not None and merged["mesh_origin_members"] == 2
    await conn.execute(
        "UPDATE mesh_release_facts SET expires_at = NOW() - INTERVAL '1 second' WHERE info_hash = $1", merge
    )
    removed = await facts.removeExpired(conn)
    assert removed >= 2 and await releaseRow(conn, merge) is None


async def test_member_fact_cap(factsMesh, monkeypatch):
    s, conn = factsMesh, factsMesh.conn
    held = await conn.fetchval(
        "SELECT COUNT(*) FROM mesh_release_facts WHERE mesh_id = $1 AND author_key = $2", s.m1, s.delta.publicKey
    )
    monkeypatch.setattr(facts, "MAX_FACTS_PER_MEMBER", held + 3)
    hashes = [newHash() for _ in range(5)]
    body = {"entries": [entry(h, f"Cap Test {i}") for i, h in enumerate(hashes)]}
    await store(conn, s.m1, build(s.delta, s.uid, "release.bundle", body))
    stored = await conn.fetchval(
        "SELECT COUNT(*) FROM mesh_release_facts WHERE mesh_id = $1 AND author_key = $2 AND info_hash = ANY($3::text[])",
        s.m1,
        s.delta.publicKey,
        hashes,
    )
    rejectedQuery = "SELECT COUNT(*) FROM mesh_activity WHERE event = 'rejected' AND detail LIKE $1"
    assert stored == 3 and await conn.fetchval(rejectedQuery, "Dropped 2 release facts%") == 1
    await store(conn, s.m1, build(s.delta, s.uid, "release.bundle", {"entries": [entry(newHash(), "Cap Test more")]}))
    assert await conn.fetchval(rejectedQuery, "Dropped % release facts%") == 1, "a later bundle is not logged again"
    await store(
        conn, s.m1, build(s.delta, s.uid, "release.bundle", {"entries": [entry(hashes[0], "Cap Test renamed")]})
    )
    renamed = await conn.fetchval(
        "SELECT title FROM mesh_release_facts WHERE mesh_id = $1 AND author_key = $2 AND info_hash = $3",
        s.m1,
        s.delta.publicKey,
        hashes[0],
    )
    assert renamed == "Cap Test renamed", "at the cap a member can still update the facts it holds"


async def test_bundle_daily_limit_per_author(factsMesh, monkeypatch):
    s, conn = factsMesh, factsMesh.conn
    rule = records.KINDS["release.bundle"]
    monkeypatch.setitem(
        records.KINDS,
        "release.bundle",
        records.KindRule(rule.fields, rule.maxLifetimeDays, 2, rule.maxBytes, rule.bodyCheck),
    )
    outcomes = []
    for i in range(3):
        record = build(s.charlie, s.uid, "release.bundle", {"entries": [entry(newHash(), f"Daily {i}")]})
        try:
            await store(conn, s.m1, record)
            outcomes.append(None)
        except (records.RecordError, membership.MeshError) as e:
            outcomes.append(str(e))
    assert outcomes == [None, None, "author passed the daily limit for release.bundle"]


async def test_sharing_preview_counts_release_facts(factsMesh):
    s, conn = factsMesh, factsMesh.conn
    h, rows = await _publishable(s)
    await facts.publishReleases(conn, s.owner, s.m1, rows)
    late = newHash()
    await addLocal(conn, late, "Publish Late 1080p", indexer=SITE, meshSource=SITE)
    lateRows = await conn.fetch(f"SELECT {RELEASE_COLUMNS} FROM releases WHERE info_hash = $1", late)
    await facts.publishReleases(conn, s.owner, s.m1, lateRows)
    await privacy.markPrivateTorrent(conn, h.other)
    await conn.execute(
        "INSERT INTO mesh_share_overrides (mesh_id, kind, share) VALUES ($1, 'release.bundle', FALSE)", s.m2
    )
    await _received(s)

    result = await preview.sharePreview(conn, s.m1)
    releaseFacts = result["release_facts"]
    assert releaseFacts["bundles"] >= 2 and releaseFacts["entries"] >= 3 and releaseFacts["share"] is True
    assert releaseFacts["kept_bundles"] >= 1 and releaseFacts["kept_entries"] >= 1
    assert releaseFacts["received"] >= 1
    assert releaseFacts["sent"] >= 2
    assert (releaseFacts["pending"] == 0) == (releaseFacts["pending_bundles"] == 0)
    assert (await preview.sharePreview(conn, s.m2))["release_facts"]["share"] is False
    assert [k["kind"] for k in result["kinds"]] == list(reports.FEATURES)
