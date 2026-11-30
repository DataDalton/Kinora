"""Global mesh message validation, the capabilities each message needs, and the send boundary of GlobalPeer."""

import secrets
import time

import pytest

from app.services.mesh import globalnet, globalrecords, protocol, records
from app.services.mesh.protocol import ProtocolError
from app.services.mesh.records import RecordError
from tests.helpers.mesh import makeIdentity
from tests.unit.mesh.globalSim import FakeWriter, makeNet, makePeer, queryId, sentKinds

KEY = "a" * 64
NODE = {"key": KEY, "host": "8.8.4.4", "port": 4000, "coord": [1.0, 2.0, 3.0, 0.5]}
RANGE = {"lo": "1" + "0" * 127, "hi": "2" + "0" * 127, "fp": "0" * 32, "n": 0, "ids": None}
FIRST_VERSION_MESSAGES = {
    "ghi",
    "gping",
    "gpong",
    "gfind",
    "gfound",
    "gprov",
    "grec",
    "gack",
    "gbusy",
    "gsync",
    "gwant",
}


def valid(message):
    try:
        protocol.validateMessage(message)
        return True
    except ProtocolError:
        return False


HASH = secrets.token_hex(20)
STATUS_ENTRY = {"site": "YTS", "state": "down", "at": int(time.time())}

ACCEPTED = {
    "ghi with capabilities, port and coordinate": {
        "t": "ghi",
        "caps": ["find", "sync"],
        "port": 4000,
        "coord": [1, 2, 3, 0.5],
    },
    "gfind for nodes needs no hash": {"t": "gfind", "q": KEY, "target": KEY, "hash": None, "mode": "node", "want": 0},
    "gfound with node entries": {"t": "gfound", "q": KEY, "nodes": [NODE], "provs": [], "recs": [], "popular": False},
    "gprov announcing the sender": {"t": "gprov", "q": KEY, "hashes": ["c" * 40], "cache": False, "provs": []},
    "gbusy with a retry": {"t": "gbusy", "q": None, "retry": 5},
    "gsync with a range inside its interval": {
        "t": "gsync",
        "q": KEY,
        "lo": "0" * 128,
        "hi": "",
        "ok": True,
        "ranges": [RANGE],
    },
    "gask with a hash and a port": {"t": "gask", "q": KEY, "hash": HASH, "port": 6881},
    "gask without a port": {"t": "gask", "q": KEY, "hash": HASH, "port": None},
    "gserve that admits": {"t": "gserve", "q": KEY, "hash": HASH, "port": 6881, "retry": 0},
    "gserve that is busy": {"t": "gserve", "q": KEY, "hash": HASH, "port": None, "retry": 30},
    "gstat with built-in site states": {"t": "gstat", "items": [STATUS_ENTRY]},
}

REFUSED = {
    "ghi with a capability in the wrong form": {"t": "ghi", "caps": ["Find!"], "port": 4000, "coord": None},
    "ghi with an out of range coordinate": {"t": "ghi", "caps": [], "port": None, "coord": [1, 2, 3, 9]},
    "gfind for providers without a hash": {
        "t": "gfind",
        "q": KEY,
        "target": KEY,
        "hash": None,
        "mode": "prov",
        "want": 5,
    },
    "gfind asking for too many providers": {
        "t": "gfind",
        "q": KEY,
        "target": KEY,
        "hash": "c" * 40,
        "mode": "prov",
        "want": 1000,
    },
    "gfound with a host name in place of an address": {
        "t": "gfound",
        "q": KEY,
        "nodes": [{**NODE, "host": "evil.example"}],
        "provs": [],
        "recs": [],
        "popular": False,
    },
    "gfound with too many nodes": {
        "t": "gfound",
        "q": KEY,
        "nodes": [NODE] * 33,
        "provs": [],
        "recs": [],
        "popular": False,
    },
    "gprov naming other providers without cache": {
        "t": "gprov",
        "q": KEY,
        "hashes": ["c" * 40],
        "cache": False,
        "provs": [{"key": KEY, "host": "8.8.8.8", "port": 1}],
    },
    "cached gprov for two hashes": {
        "t": "gprov",
        "q": KEY,
        "hashes": ["c" * 40, "d" * 40],
        "cache": True,
        "provs": [{"key": KEY, "host": "8.8.8.8", "port": 1}],
    },
    "gbusy with no retry": {"t": "gbusy", "q": None, "retry": 0},
    "gsync with a range outside its interval": {
        "t": "gsync",
        "q": KEY,
        "lo": "3" + "0" * 127,
        "hi": "4" + "0" * 127,
        "ok": True,
        "ranges": [RANGE],
    },
    "gwant with no ids": {"t": "gwant", "q": KEY, "ids": []},
    "gask with a bad hash": {"t": "gask", "q": KEY, "hash": "xyz", "port": 6881},
    "gserve naming a port and a retry": {"t": "gserve", "q": KEY, "hash": HASH, "port": 6881, "retry": 30},
    "gstat naming a site twice": {"t": "gstat", "items": [STATUS_ENTRY, dict(STATUS_ENTRY)]},
    "gstat with an unknown state": {"t": "gstat", "items": [{**STATUS_ENTRY, "state": "slow"}]},
    "gstat with more sites than allowed": {
        "t": "gstat",
        "items": [{"site": f"S{i}", "state": "up", "at": 1} for i in range(protocol.GLOBAL_MAX_STATUS + 1)],
    },
}


@pytest.mark.parametrize("message", ACCEPTED.values(), ids=ACCEPTED.keys())
def test_valid_message_is_accepted(message):
    assert valid(message)


@pytest.mark.parametrize("message", REFUSED.values(), ids=REFUSED.keys())
def test_invalid_message_is_refused(message):
    assert not valid(message)


def test_unknown_message_field_is_dropped():
    assert "relay" not in protocol.validateMessage({"t": "gstat", "items": [STATUS_ENTRY], "relay": True})


def test_message_sets_and_capabilities():
    assert protocol.GLOBAL_MESSAGES == FIRST_VERSION_MESSAGES
    privateMessages = {"summary", "ids", "want", "records", "status", "probe", "whohas", "has", "fetch"}
    privateMessages |= {"bput", "bget", "bblob", "bdrop", "bheld"}
    assert not protocol.GLOBAL_MESSAGES & privateMessages
    assert {"gask": "serve", "gserve": "serve", "gstat": "istat"}.items() <= protocol.MESSAGE_CAPABILITY.items()
    assert {"gask", "gserve", "gstat"} <= protocol.GLOBAL_ALL_MESSAGES
    assert {"serve", "istat", "search"} <= set(globalnet.CAPABILITIES)
    assert set(globalnet.ANONYMOUS_CAPABILITIES) == {"find", "serve", "search", "pow"}


def test_full_gfound_fits_one_frame():
    full = {
        "t": "gfound",
        "q": KEY,
        "nodes": [NODE] * 32,
        "provs": [{"key": KEY, "host": "8.8.8.8", "port": 1}] * 64,
        "recs": [],
        "popular": True,
    }
    assert len(protocol.encodeFrame(full)) < protocol.MAX_FRAME_BYTES


def test_answer_never_holds_more_ranges_than_a_message_allows():
    from app.services.mesh import rangesync

    items = rangesync.ItemSet([format(i, "0128x") for i in range(2000)])
    ranges = [rangesync.Range("0" * 128, "", "0" * 32, 1) for _ in range(10)]
    reply, _sent, _wanted = rangesync.respond(items, ranges, maxRanges=protocol.GLOBAL_MAX_RANGES)
    assert len(reply) <= protocol.GLOBAL_MAX_RANGES


# The send boundary


def item(record):
    return {"payload": record.payload, "signature": record.signature}


def globalRecord(identity, kind, body):
    return records.build(globalrecords.GLOBAL_MESH_UID, kind, identity.publicKey, body, identity.sign)


async def refusedSend(peer, message):
    """True when send raised and wrote nothing."""
    before = len(peer.writer.frames)
    try:
        await peer.send(message)
    except RecordError:
        return len(peer.writer.frames) == before
    return False


async def test_send_refuses_private_mesh_records_in_grec_and_gfound():
    identity = makeIdentity()

    class Net:
        selfKey = identity.publicKey

    writer = FakeWriter()
    peer = globalnet.GlobalPeer(Net(), None, writer, "b" * 64, True, "8.8.8.8", 1)
    uid = globalrecords.GLOBAL_MESH_UID
    bundleBody = {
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
    }
    refusedRecords = [
        records.build(uid, "release.bundle", identity.publicKey, bundleBody, identity.sign),
        records.build(uid, "backup.hold", identity.publicKey, {"holding": True}, identity.sign),
        records.build(
            secrets.token_hex(16),
            "malware",
            identity.publicKey,
            {"info_hash": "c" * 40, "reason": "executable"},
            identity.sign,
        ),
    ]
    refusedCount = 0
    for record in refusedRecords:
        for message in (
            {"t": "grec", "q": None, "items": [item(record)]},
            {"t": "gfound", "q": "a" * 64, "nodes": [], "provs": [], "recs": [item(record)], "popular": False},
        ):
            try:
                await peer.send(message)
            except RecordError:
                refusedCount += 1
    assert refusedCount == 6 and writer.frames == []
    good = globalRecord(identity, "malware", {"info_hash": "c" * 40, "reason": "executable"})
    await peer.send({"t": "grec", "q": None, "items": [item(good)]})
    assert writer.frames


async def test_send_checks_the_capabilities_of_the_other_side():
    net = makeNet()
    old = makePeer(net, caps=("find", "provide", "records", "sync"))
    new = makePeer(net, caps=globalnet.CAPABILITIES)
    infoHash = secrets.token_hex(20)
    assert await refusedSend(old, {"t": "gask", "q": queryId(), "hash": infoHash, "port": 1})
    assert await refusedSend(old, {"t": "gstat", "items": []})
    await new.send({"t": "gask", "q": queryId(), "hash": infoHash, "port": 1})
    assert sentKinds(new) == ["gask"]


async def test_search_facts_never_go_to_a_first_version_node():
    net = makeNet()
    old = makePeer(net, caps=("find", "provide", "records", "sync"))
    fact = globalRecord(
        makeIdentity(),
        "search.hashed",
        {"key": "a" * 64, "site": "YTS", "at": int(time.time()), "count": 1, "hashes": [secrets.token_hex(20)]},
    )
    assert await refusedSend(old, {"t": "grec", "q": None, "items": [item(fact)]})
    gfound = {"t": "gfound", "q": queryId(), "nodes": [], "provs": [], "recs": [item(fact)], "popular": False}
    assert await refusedSend(old, gfound)


async def test_gprov_leaves_only_with_allowed_hashes():
    net = makeNet()
    allowed, other = secrets.token_hex(20), secrets.token_hex(20)
    net.provideAllowed = {allowed}
    peer = makePeer(net, caps=globalnet.CAPABILITIES)

    def gprov(hashes):
        return {"t": "gprov", "q": queryId(), "hashes": hashes, "cache": False, "provs": []}

    assert await refusedSend(peer, gprov([other]))
    assert await refusedSend(peer, gprov([allowed, other]))
    await peer.send(gprov([allowed]))
    assert sentKinds(peer)[-1] == "gprov"
    net.provideAllowed = set()
    assert await refusedSend(peer, gprov([allowed]))


async def test_gstat_naming_a_custom_site_never_leaves():
    net = makeNet()
    peer = makePeer(net, caps=globalnet.CAPABILITIES)
    assert await refusedSend(peer, {"t": "gstat", "items": [{"site": "ZqTracker", "state": "down", "at": 1}]})
