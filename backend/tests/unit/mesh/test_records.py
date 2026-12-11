"""Mesh record signing and canonical JSON, and the rules a record must meet to enter the global mesh."""

import json
import random
import secrets
import time

import pytest
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from app.services.mesh import coords, globalrecords, globaluse, keyspace, records, titles, vivaldi
from app.services.mesh.identity import tlsFiles
from app.services.mesh.records import RecordError
from tests.helpers.mesh import makeIdentity

GLOBAL_UID = globalrecords.GLOBAL_MESH_UID

# One valid body for every record kind, used to show no private mesh kind passes the global check.
SAMPLE_BODIES = {
    "member.add": {"key": "a" * 64, "name": "Friend", "admin": False},
    "member.revoke": {"key": "a" * 64},
    "address": {"host": "8.8.8.8", "port": 4000},
    "mesh.coowner": {"key": "a" * 64, "active": True},
    "key.revoke": {},
    "forget": {},
    "indexer.status": {"site": "YTS", "state": "down"},
    "release.bundle": {
        "entries": [
            {
                "hash": "c" * 40,
                "title": "Readable Movie Title 2024 1080p",
                "size": 1,
                "site": "YTS",
                "seeders": 1,
                "leechers": 1,
                "seen": int(time.time()),
            }
        ]
    },
    "release.seeders": {"entries": [{"hash": "c" * 40, "seeders": 1, "leechers": 1, "at": int(time.time())}]},
    "mesh.work": {"proactive": {t: 0 for t in records.PROACTIVE_TYPES}, "rss": [], "every": 15},
    "search.cache": {"entries": [{"key": "d" * 64, "site": "YTS", "at": int(time.time()), "count": 3}]},
    "peer.address": {"host": "8.8.8.8", "port": 6881},
    "peer.serve": {"serving": True, "reseed": False},
    "have": {"snap": 1, "part": 0, "parts": 1, "seeding": ["c" * 40], "downloading": []},
    "release.confirm": {
        "info_hash": "c" * 40,
        "media": "movie:tmdb:603",
        "season": None,
        "episode": None,
        "outcome": "imported",
        "reason": None,
    },
    "release.truth": {
        "info_hash": "c" * 40,
        "media": "movie:tmdb:603",
        "season": None,
        "episode": None,
        "res": "1080p",
        "codec": "hevc",
        "hdr": None,
        "depth": None,
        "audio": [],
        "subs": [],
        "runtime": None,
        "matched": None,
    },
    "title.match": {
        "info_hash": "c" * 40,
        "name": "e" * 64,
        "media": "movie:tmdb:603",
        "season": None,
        "episode": None,
    },
    "subtitle.fact": {
        "info_hash": "c" * 40,
        "provider": "podnapisi",
        "sub": "abc",
        "digest": None,
        "lang": "en",
        "sync": "release",
        "season": None,
        "episode": None,
    },
    "media.markers": {"info_hash": "c" * 40, "size": 1000, "markers": [{"kind": "intro", "start": 0, "end": 5000}]},
    "subtitle.offset": {"info_hash": "c" * 40, "size": 1000, "track": "s:2", "lang": "en", "offset": 1200},
    "backup.hold": {"holding": True},
    "key.rotate": {"new": "f" * 64, "proof": "0" * 128},
    "rss.poll": {"ran": int(time.time()), "feeds": []},
    "node.coord": {"x": 1, "y": 2, "h": 3, "e": 4},
}


def refusal(fn):
    """The refusal message of fn, or None when it was accepted."""
    try:
        fn()
    except (RecordError, ValueError) as error:
        return str(error) or type(error).__name__
    return None


def envelope(record):
    return json.loads(record.payload)


@pytest.fixture
def owner():
    return makeIdentity("Owner")


@pytest.fixture
def addressRecord(owner):
    return records.build("a" * 32, "address", owner.publicKey, {"host": "1.2.3.4", "port": 5078}, owner.sign)


def globalRecord(identity, kind, body):
    return records.build(GLOBAL_UID, kind, identity.publicKey, body, identity.sign)


# Record format


def test_built_record_parses_back(addressRecord):
    assert records.parse(addressRecord.payload, addressRecord.signature).body["port"] == 5078


def test_payload_is_canonical_json(addressRecord):
    assert records.canonical(envelope(addressRecord)) == addressRecord.payload


@pytest.mark.parametrize(
    "mangle",
    [
        pytest.param(lambda r: r.payload.replace("5078", "5079"), id="tampered payload"),
        pytest.param(
            lambda r: records.canonical({**envelope(r), "body": {"host": "1.2.3.4", "port": 1, "url": "x"}}),
            id="extra body field",
        ),
        pytest.param(lambda r: r.payload.replace(",", ", ", 1), id="non-canonical spacing"),
        pytest.param(lambda r: records.canonical({**envelope(r), "kind": "magnet"}), id="unknown kind"),
        pytest.param(lambda r: "x" * (records.MAX_RECORD_BYTES + 1), id="oversized"),
    ],
)
def test_parse_refuses_a_changed_payload(addressRecord, mangle):
    with pytest.raises(RecordError):
        records.parse(mangle(addressRecord), addressRecord.signature)


def test_signature_of_another_key_is_refused(addressRecord):
    other = makeIdentity("Other")
    forged = other.sign(addressRecord.payload.encode()).hex()
    with pytest.raises(RecordError):
        records.parse(addressRecord.payload, forged)


def test_tls_certificate_key_is_never_the_identity_key(tmp_path):
    _certPath, _keyPath, der = tlsFiles(str(tmp_path))
    certKey = x509.load_der_x509_certificate(der).public_key()
    assert not isinstance(certKey, Ed25519PublicKey)


# Global mesh records


def test_global_mesh_id_and_rendezvous_hash_have_their_forms():
    assert len(GLOBAL_UID) == 32 and records._MESH_UID.match(GLOBAL_UID)
    assert len(globalrecords.RENDEZVOUS_HASH) == 20


def test_every_private_mesh_kind_has_a_sample_body():
    privateKinds = set(records.KINDS) - globalrecords.GLOBAL_KINDS
    assert set(SAMPLE_BODIES) >= privateKinds, privateKinds - set(SAMPLE_BODIES)


@pytest.mark.parametrize("kind", sorted(set(SAMPLE_BODIES) - globalrecords.GLOBAL_KINDS))
def test_no_private_mesh_kind_passes_the_global_check(owner, kind):
    try:
        record = globalRecord(owner, kind, SAMPLE_BODIES[kind])
    except RecordError:
        return
    assert refusal(lambda: globalrecords.checkGlobal(record)) is not None


def test_global_kinds_name_torrents_only_by_hash():
    assert globalrecords.GLOBAL_KINDS == {"malware", "dead", "release.speed", "release.hashed", "search.hashed"}
    privateOnly = (
        records.MEMBERSHIP_KINDS
        | records.BACKUP_KINDS
        | records.COORD_KINDS
        | records.PEER_KINDS
        | records.SERVE_KINDS
        | records.WORK_KINDS
    )
    assert not globalrecords.GLOBAL_KINDS & privateOnly


def test_malware_record_passes_only_for_the_global_mesh_id(owner):
    body = {"info_hash": "c" * 40, "reason": "executable"}
    assert refusal(lambda: globalrecords.checkGlobal(globalRecord(owner, "malware", body))) is None
    privateRecord = records.build(secrets.token_hex(16), "malware", owner.publicKey, body, owner.sign)
    assert refusal(lambda: globalrecords.checkGlobal(privateRecord)) is not None


def test_title_digest_ignores_case_and_punctuation():
    digest = globalrecords.titleDigest("The Matrix (1999) 1080p")
    assert digest == globalrecords.titleDigest("the matrix 1999 1080p")
    assert len(digest) == 64
    assert digest != titles.nameDigest("The Matrix (1999) 1080p")


@pytest.fixture
def hashedEntry():
    return {
        "hash": "c" * 40,
        "name": globalrecords.titleDigest("The Matrix (1999) 1080p"),
        "size": 1000,
        "site": "YTS",
        "seeders": 3,
        "leechers": 1,
        "seen": int(time.time()),
    }


def test_release_hashed_record_carries_no_readable_title(owner, hashedEntry):
    record = globalRecord(owner, "release.hashed", {"entries": [hashedEntry]})
    assert refusal(lambda: globalrecords.checkGlobal(record)) is None
    assert "matrix" not in record.payload.lower()


@pytest.mark.parametrize(
    "change", [{"name": "The Matrix 1999"}, {"site": "MyPrivateTracker"}], ids=["readable title", "custom site"]
)
def test_release_hashed_entry_with_private_text_is_refused(owner, hashedEntry, change):
    with pytest.raises(RecordError):
        globalRecord(owner, "release.hashed", {"entries": [{**hashedEntry, **change}]})


def test_release_hashed_entry_keeps_only_known_fields(owner, hashedEntry):
    record = globalRecord(owner, "release.hashed", {"entries": [{**hashedEntry, "title": "x"}]})
    assert "title" not in record.body["entries"][0]


def test_record_naming_torrents_far_apart_in_the_keyspace_is_refused(owner, hashedEntry):
    rng = random.Random(9)
    block = keyspace.bundleGroup(keyspace.keyPosition("c" * 40))
    other = next(
        candidate
        for candidate in (format(rng.getrandbits(160), "040x") for _ in range(10000))
        if keyspace.bundleGroup(keyspace.keyPosition(candidate)) != block
    )
    split = globalRecord(owner, "release.hashed", {"entries": [hashedEntry, {**hashedEntry, "hash": other}]})
    assert "apart" in (refusal(lambda: globalrecords.checkGlobal(split)) or "")


def test_hashed_bundles_sign_one_bundle_block_per_record(owner, hashedEntry):
    rng = random.Random(10)
    entries = [{**hashedEntry, "hash": format(rng.getrandbits(160), "040x")} for _ in range(600)]
    bundles = globalrecords.hashedBundles(owner, entries)
    assert all(refusal(lambda b=b: globalrecords.checkGlobal(b)) is None for b in bundles)
    assert sum(len(b.body["entries"]) for b in bundles) == 600


def test_hand_built_record_with_free_text_never_passes(owner):
    now = int(time.time())
    forged = records.Record(
        GLOBAL_UID,
        "malware",
        owner.publicKey,
        1,
        now,
        now + 60,
        {"info_hash": "c" * 40, "reason": "Readable Movie Title"},
        "{}",
        "0" * 128,
    )
    assert "text" in (refusal(lambda: globalrecords.checkGlobal(forged)) or "")


def test_node_coord_record_round_trips_and_stays_private(owner):
    body = coords.toRecordBody(vivaldi.Coordinate([12.345, -6.789], 3.21, 0.42))
    record = records.build(secrets.token_hex(16), "node.coord", owner.publicKey, body, owner.sign)
    back = coords.fromRecordBody(record.body)
    assert abs(back.vec[0] - 12.345) < 0.01 and abs(back.height - 3.21) < 0.01 and abs(back.error - 0.42) < 0.001
    assert "node.coord" in records.QUIET_KINDS and "node.coord" not in globalrecords.GLOBAL_KINDS
    assert "release.hashed" in records.GLOBAL_ONLY_KINDS


def test_interval_bounds_and_interval_of_agree():
    assert globalrecords.intervalOf(*globalrecords.intervalBounds(5, 2**200)) == (5, 2**200)
    end = keyspace.SPACE_END
    assert globalrecords.intervalOf(*globalrecords.intervalBounds(7, end)) == (7, end)
    assert globalrecords.intervalBounds(0, end) == ("0" * 128, "")


def test_item_key_starts_with_the_key_position(owner):
    record = globalRecord(owner, "malware", {"info_hash": "c" * 40, "reason": "executable"})
    position = keyspace.keyPosition("c" * 40)
    assert int(globalrecords.itemKeyFor(record)[:64], 16) == position == globalrecords.checkGlobal(record)


# Search facts


def test_search_digest_normalizes_text_and_depends_on_media_type():
    digest = globaluse.searchDigest("movie", "Some Popular Movie 2025")
    assert digest == globaluse.searchDigest("movie", "some popular movie: 2025!")
    assert digest != globaluse.searchDigest("show", "Some Popular Movie 2025")
    assert globaluse.searchDigest("movie", "   ") is None


@pytest.fixture
def searchBody():
    return {
        "key": globaluse.searchDigest("movie", "Some Popular Movie 2025"),
        "site": "YTS",
        "at": int(time.time()),
        "count": 5,
        "hashes": [secrets.token_hex(20) for _ in range(3)],
    }


def test_search_fact_is_placed_by_its_digest_and_checked_by_its_torrents(owner, searchBody):
    record = globalRecord(owner, "search.hashed", searchBody)
    assert globalrecords.checkGlobal(record) == keyspace.keyPosition(searchBody["key"])
    assert globalrecords.recordHashes(record) == [searchBody["key"]]
    assert globalrecords.privacyHashes(record) == searchBody["hashes"]
    assert "popular" not in record.payload.lower()


@pytest.mark.parametrize(
    "change",
    [
        {"count": 2},
        {"count": 999, "hashes": [secrets.token_hex(20) for _ in range(records.SEARCHED_MAX_HASHES + 1)]},
        {"site": "ZqTracker"},
        {"key": "Some Popular Movie"},
        {"at": int(time.time()) - 30 * 86400},
    ],
    ids=["more hashes than results", "too many hashes", "custom site", "readable key", "dated too far back"],
)
def test_bad_search_fact_is_refused(owner, searchBody, change):
    with pytest.raises(RecordError):
        globalRecord(owner, "search.hashed", {**searchBody, **change})


def test_search_facts_are_global_only_and_follow_the_search_switch():
    assert "search.hashed" in records.GLOBAL_ONLY_KINDS
    assert globalrecords.GLOBAL_SWITCHES["search.hashed"] == "share_search_cache"
    assert globalrecords.CAPABILITY_KINDS == {"search.hashed": "search"}


def test_search_facts_go_only_to_nodes_listing_search(owner, searchBody):
    fact = globalRecord(owner, "search.hashed", searchBody)
    malware = globalRecord(owner, "malware", {"info_hash": searchBody["hashes"][0], "reason": "executable"})
    items = [{"payload": r.payload, "signature": r.signature} for r in (fact, malware)]
    assert [i["payload"] for i in globalrecords.itemsForCaps(items, ["find"])] == [malware.payload]
    assert len(globalrecords.itemsForCaps(items, ["search"])) == 2
    assert globalrecords.excludedKinds(["find", "sync"]) == ["search.hashed"]
