"""Uploader and release group reputation from members' confirmations, wrong content reports, false resolution
claims and confirmed malware, with private sources left out and the trusted uploader list never changed."""

import pytest

from app.services.mesh import reputation
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.workSupport import addRelease, build, h, makeWorld, store


def truthBody(infoHash, matched=None):
    return {
        "info_hash": infoHash,
        "media": None,
        "season": None,
        "episode": None,
        "res": "1080p",
        "codec": "hevc",
        "hdr": "sdr",
        "depth": 10,
        "audio": [{"codec": "eac3", "ch": 6, "lang": "en"}],
        "subs": ["en"],
        "runtime": 7200,
        "matched": matched,
    }


def confirmBody(infoHash, outcome="imported"):
    return {
        "info_hash": infoHash,
        "media": "movie:tmdb:603",
        "season": None,
        "episode": None,
        "outcome": outcome,
        "reason": None,
    }


@pytest.fixture
async def rated(txConn, allowPrivateAddresses):
    """Releases from good, bad, malware and private uploaders with members' reports about them."""
    conn = txConn
    owner = makeIdentity("Alpha")
    members = [makeIdentity(n) for n in ("Bravo", "Charlie", "Delta", "Echo")]
    world = await makeWorld(conn, owner, members, "Reputation")
    bravo, charlie, delta, echo = members
    goodHashes = [h() for _ in range(3)]
    badHashes = [h() for _ in range(2)]
    privateHashes = [h() for _ in range(3)]
    for infoHash in goodHashes:
        await addRelease(conn, infoHash, indexer="1337x", source="1337x", uploader="ZqGoodUploader", group="ZQGOOD")
    for infoHash in badHashes:
        await addRelease(conn, infoHash, indexer="1337x", source="1337x", uploader="ZqBadUploader")
    await conn.execute(
        "INSERT INTO custom_indexers (name, base_url, kind, is_private) "
        "VALUES ('Unit Private Site', 'https://site.invalid', 'torznab', TRUE)"
    )
    for infoHash in privateHashes:
        await addRelease(conn, infoHash, indexer="Unit Private Site", source=None, uploader="ZqPrivateUploader")
    confirmed = h()
    await addRelease(conn, confirmed, indexer="ext.to", source="ext.to", uploader="ZqMalwareUploader")
    for member in (bravo, charlie):
        for infoHash in goodHashes + privateHashes:
            await store(conn, world.m1, build(member, world.uid, "release.confirm", confirmBody(infoHash)))
        await store(conn, world.m1, build(member, world.uid, "release.confirm", confirmBody(badHashes[0], "wrong")))
    await store(conn, world.m1, build(bravo, world.uid, "release.truth", truthBody(badHashes[1], matched=False)))
    for member in (delta, echo):
        await store(
            conn, world.m1, build(member, world.uid, "malware", {"info_hash": confirmed, "reason": "executable"})
        )
    await conn.execute(
        "INSERT INTO mesh_malware_checks (info_hash, state) VALUES ($1, 'confirmed') "
        "ON CONFLICT (info_hash) DO UPDATE SET state = 'confirmed'",
        confirmed,
    )
    return world


async def test_reputation_levels(txConn, rated):
    trustedBefore = await txConn.fetchval("SELECT COUNT(*) FROM trusted_uploaders")
    entries = await reputation.compute(txConn)
    byName = {(e["kind"], e["name"]): e for e in entries}
    good = byName.get(("uploader", "ZqGoodUploader"))
    assert good and good["level"] == "good" and good["members"] == 2, str(good)
    assert good["can_add"] and not good["trusted"], "a good uploader can be offered for the trusted list"
    assert byName.get(("group", "ZQGOOD"), {}).get("level") == "good"
    bad = byName.get(("uploader", "ZqBadUploader"))
    assert bad and bad["level"] == "bad", "wrong content and a false resolution claim"
    severe = byName.get(("uploader", "ZqMalwareUploader"))
    assert severe and severe["level"] == "bad" and severe["malware_confirmed"], "a confirmed malware report"
    assert not bad["can_add"] and not severe["can_add"]
    assert ("uploader", "ZqPrivateUploader") not in byName, "uploaders of private sources get no reputation"
    assert await txConn.fetchval("SELECT COUNT(*) FROM trusted_uploaders") == trustedBefore

    index = reputation.index(entries)
    found = reputation.forRelease(index, "1337x", "ZqGoodUploader", "zqgood")
    assert found and found["uploader"]["level"] == "good" and found["group"]["level"] == "good"
    assert reputation.forRelease(index, "Nyaa", "ZqGoodUploader", None) is None, "another site is another uploader"


async def test_trusted_uploader_is_not_offered_again(txConn, rated):
    await txConn.execute(
        "INSERT INTO trusted_uploaders (display_name, leetx_name, enabled) VALUES ('ZqGoodUploader', 'ZqGoodUploader', TRUE)"
    )
    again = {(e["kind"], e["name"]): e for e in await reputation.compute(txConn)}
    entry = again[("uploader", "ZqGoodUploader")]
    assert entry["trusted"] and not entry["can_add"]


async def test_reputation_follows_use_choices(txConn, rated):
    await txConn.execute(
        "INSERT INTO mesh_share_overrides (mesh_id, kind, share) VALUES ($1, 'reputation', FALSE)", rated.m1
    )
    assert await reputation.compute(txConn) == [], "a mesh whose own choice is off is left out"
    await txConn.execute("DELETE FROM mesh_share_overrides WHERE kind = 'reputation'")
    await txConn.execute("UPDATE mesh_settings SET use_reputation = FALSE")
    assert await reputation.compute(txConn) == []
