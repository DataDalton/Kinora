"""Release convergence: the release.confirm and release.speed records, the wrong content matcher, member
confirmations and speeds as a tiebreak that never overrides the profile score or the safety template, publishing
confirmations and speed facts, and the send boundary for them."""

import json

import pytest

import app.db as db
import app.services.automation.search_engine as engineModule
from app.services import release_matching
from app.services.indexers.base import TorrentRelease
from app.services.media_profile import MediaProfile, media_profile_service
from app.services.mesh import convergence, node as nodeModule, records
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.workSupport import addRelease, build, h, makeWorld, poolFor, refusal, store

WORD = "zqconvergeunit"


def profile(template="open"):
    return MediaProfile(id=0, name="unit", search_sort_preference="seeders", safety_template=template, min_seeds=0)


def rel(infoHash, title="Unit Title 2020 1080p WEB-DL x264-GRP", seeders=10, quality="1080p", trust=None):
    release = TorrentRelease(
        title=title, info_hash=infoHash, indexer="YTS", seeders=seeders, size=2_000_000_000, quality=quality
    )
    release.trust_category = trust
    return release


@pytest.fixture
async def world(txConn, allowPrivateAddresses):
    owner = makeIdentity("Alpha")
    members = [makeIdentity(n) for n in ("Bravo", "Charlie", "Delta", "Echo")]
    return await makeWorld(txConn, owner, members, "Convergence", ", share_releases = TRUE, use_releases = TRUE")


CONFIRM = {
    "info_hash": "a" * 40,
    "media": "movie:tmdb:603",
    "season": None,
    "episode": None,
    "outcome": "imported",
    "reason": None,
}


def test_release_confirm_records(world):
    owner, uid = world.owner, world.uid
    assert refusal(lambda: build(owner, uid, "release.confirm", CONFIRM)) is None
    episode = {**CONFIRM, "media": "show:tmdb:1396", "season": 1, "episode": 2}
    assert refusal(lambda: build(owner, uid, "release.confirm", episode)) is None
    failed = {**CONFIRM, "outcome": "failed", "reason": "no_media"}
    assert refusal(lambda: build(owner, uid, "release.confirm", failed)) is None


@pytest.mark.parametrize(
    "label, change",
    [
        ("a reason on an import", {"reason": "forbidden"}),
        ("a failure without a reason", {"outcome": "failed"}),
        ("an unknown reason", {"outcome": "failed", "reason": "file.exe"}),
        ("an episode of a movie", {"episode": 3}),
        ("a bad media key", {"media": "movie:imdb:tt0133093"}),
        ("a readable title", {"media": "The Matrix"}),
        ("an unknown outcome", {"outcome": "great"}),
    ],
)
def test_release_confirm_refuses(world, label, change):
    assert refusal(lambda: build(world.owner, world.uid, "release.confirm", {**CONFIRM, **change})) is not None, label


def test_release_speed_records(world):
    speed = {"info_hash": h(), "speed": 5_000_000, "seconds": 600}
    assert refusal(lambda: build(world.owner, world.uid, "release.speed", speed)) is None
    for label, change in (
        ("a zero speed", {"speed": 0}),
        ("a speed past the bound", {"speed": records.MAX_SPEED + 1}),
        ("a fractional time", {"seconds": 1.5}),
    ):
        body = {**speed, **change}
        assert refusal(lambda: build(world.owner, world.uid, "release.speed", body)) is not None, label
    assert {"release.confirm", "release.speed"} <= records.TORRENT_KINDS


@pytest.mark.parametrize(
    "name, flagged, kind",
    [
        ("The.Matrix.1999.1080p.BluRay.x264.mkv", False, "movie"),
        ("Movies/Some.Other.Film.2003.1080p.mkv", True, "movie"),
        ("abc123.mkv", False, "movie"),
        ("Matrix.Reloaded.2003.mkv", False, "movie"),
        ("Breaking.Bad.S01E02.720p.mkv", False, "show"),
        ("Better.Days.S01E02.720p.mkv", True, "show"),
        ("02.mkv", False, "show"),
    ],
)
def test_names_other_title(name, flagged, kind):
    targets = {
        "movie": release_matching.MatchTarget(kind="movie", titles=["The Matrix"], year=1999),
        "show": release_matching.MatchTarget(kind="show", titles=["Breaking Bad"]),
    }
    assert release_matching.namesOtherTitle(name, targets[kind]) is flagged


def test_media_keys_and_episode_scope():
    assert convergence.mediaKeyFor("movie", 603) == "movie:tmdb:603"
    assert convergence.mediaKeyFor("music", 302127) == "album:deezer:302127"
    assert convergence.mediaKeyFor("movie", None) is None
    assert convergence.episodeScope([(1, 2)]) == (1, 2)
    assert convergence.episodeScope([(1, 2), (1, 3)]) == (1, None)
    assert convergence.episodeScope([(1, 2), (2, 1)]) == (None, None)


async def confirmFrom(conn, world, member, infoHash, outcome="imported", media="movie:tmdb:603", reason=None):
    body = {
        "info_hash": infoHash,
        "media": media,
        "season": None,
        "episode": None,
        "outcome": outcome,
        "reason": reason,
    }
    return await store(conn, world.m1, build(member, world.uid, "release.confirm", body))


async def test_confirmations_and_speeds_break_ties(txConn, world):
    conn = txConn
    owner, (bravo, charlie, delta, echo) = world.owner, world.members
    tied, other, wrongHash, single, fast, slow, better = (h() for _ in range(7))
    for infoHash in (tied, other, wrongHash, single, fast, slow, better):
        await addRelease(conn, infoHash, word=WORD)
    for member in (bravo, charlie, delta):
        await confirmFrom(conn, world, member, tied)
    await confirmFrom(conn, world, bravo, single)
    await confirmFrom(conn, world, charlie, wrongHash, outcome="wrong")
    await confirmFrom(conn, world, echo, tied, media="movie:tmdb:604")
    await confirmFrom(conn, world, delta, other, outcome="failed", reason="no_media")
    found = await convergence.signals(conn, [tied, other, wrongHash, single], "movie:tmdb:603")
    assert found.get(tied, {}).get("confirmed") == 3, "three members confirming, one for another item left out"
    assert found.get(wrongHash, {}).get("wrong") == 1
    assert found.get(other, {}).get("failed") == 1
    await confirmFrom(conn, world, owner, other)
    again = await convergence.signals(conn, [other], "movie:tmdb:603")
    assert again.get(other, {}).get("confirmed", 0) == 0, "this instance's own confirmation is not counted"
    assert "confirmed" not in (await convergence.signals(conn, [tied], None)).get(tied, {})

    prof = profile()
    a, b = rel(tied), rel(h())
    convergence.annotate([a, b], found)
    assert media_profile_service.score_release(a, prof) == media_profile_service.score_release(b, prof)
    assert media_profile_service.select_best_release([b, a], prof) is a
    assert media_profile_service.select_best_release([a, b], prof) is a, "input order does not decide the tie"
    higher = rel(h(), seeders=500)
    convergence.annotate([higher], found)
    assert media_profile_service.select_best_release([a, higher], prof) is higher, "the profile score comes first"
    one, none = rel(single), rel(h())
    convergence.annotate([one, none], found)
    assert convergence.tiebreak(one) == (0, 0), "a single member's confirmation does not lift a release"
    wrong, plain = rel(wrongHash), rel(h())
    convergence.annotate([wrong, plain], found)
    assert media_profile_service.select_best_release([wrong, plain], prof) is plain
    assert media_profile_service.select_best_release([wrong], prof) is wrong, "wrong content never removes a release"
    assert convergence.searchHints(found.get(wrongHash))["mesh_confirm"]["wrong"] == 1
    assert convergence.searchHints(found.get(tied))["mesh_confirm"]["confirmed"] == 3

    await store(
        conn,
        world.m1,
        build(bravo, world.uid, "release.speed", {"info_hash": fast, "speed": 9_000_000, "seconds": 300}),
    )
    await store(
        conn,
        world.m1,
        build(charlie, world.uid, "release.speed", {"info_hash": fast, "speed": 7_000_000, "seconds": 400}),
    )
    await store(
        conn,
        world.m1,
        build(bravo, world.uid, "release.speed", {"info_hash": slow, "speed": 100_000, "seconds": 9000}),
    )
    speeds = await convergence.signals(conn, [fast, slow, tied], "movie:tmdb:603")
    assert speeds.get(fast, {}).get("speed") == 8_000_000, "members' speeds are averaged"
    rf, rs = rel(fast), rel(slow)
    convergence.annotate([rf, rs], speeds)
    assert media_profile_service.select_best_release([rs, rf], prof) is rf
    rt = rel(tied)
    convergence.annotate([rt, rf], speeds)
    assert media_profile_service.select_best_release([rf, rt], prof) is rt, "confirmations outrank speed"
    rb = rel(better, seeders=900)
    assert media_profile_service.select_best_release([rf, rb], prof) is rb, "a higher score beats a faster release"
    assert convergence.searchHints(speeds.get(fast))["mesh_speed"]["members"] == 2

    await conn.execute("UPDATE mesh_settings SET use_confirmations = FALSE, use_speed = FALSE")
    assert await convergence.signals(conn, [tied, fast], "movie:tmdb:603") == {}
    await conn.execute("UPDATE mesh_settings SET use_confirmations = TRUE, use_speed = TRUE")

    # The safety template and the title match are never bypassed.
    engine = engineModule.search_engine
    confirmedOpen, trustedOne = rel(tied), rel(h(), trust="trusted")
    convergence.annotate([confirmedOpen, trustedOne], found)
    trusted = profile("trusted")
    assert engine._filter_and_select([confirmedOpen, trustedOne], trusted, "movie", None, None, None) is trustedOne
    assert engine._filter_and_select([confirmedOpen], trusted, "movie", None, None, None) is None
    target = release_matching.MatchTarget(kind="movie", titles=["Other Title"], year=2020)
    assert engine._filter_and_select([confirmedOpen], prof, "movie", None, None, None, target) is None

    saved = db.get_pool
    db.get_pool = poolFor(conn)
    try:
        screened = [rel(tied), rel(h())]
        await engineModule._meshScreen(screened, "movie:tmdb:603")
        assert convergence.tiebreak(screened[0])[0] == 3, "the search screen attaches the tiebreak for the item"
        noKey = [rel(tied)]
        await engineModule._meshScreen(noKey, None)
        assert convergence.tiebreak(noKey[0])[0] == 0
    finally:
        db.get_pool = saved


async def test_publishing_confirmations_and_speeds(txConn, world):
    conn, owner = txConn, world.owner
    shareable, privateOne, unknown = h(), h(), h()
    await addRelease(conn, shareable, word=WORD)
    await addRelease(conn, privateOne, word=WORD, private=True)
    await conn.execute("UPDATE mesh_settings SET share_confirmations = FALSE")
    assert await convergence.publishConfirmation(conn, owner, shareable, "movie:tmdb:603", "imported") == 0
    await conn.execute("UPDATE mesh_settings SET share_confirmations = TRUE")
    assert await convergence.publishConfirmation(conn, owner, shareable, "movie:tmdb:603", "imported") == 2
    assert await convergence.publishConfirmation(conn, owner, shareable, "movie:tmdb:603", "imported") == 0
    assert await convergence.publishConfirmation(conn, owner, privateOne, "movie:tmdb:603", "imported") == 0
    assert await convergence.publishConfirmation(conn, owner, unknown, "movie:tmdb:603", "imported") == 0
    assert await convergence.publishConfirmation(conn, owner, shareable, "movie:tmdb:604", "failed", "archive") == 2
    payload = await conn.fetchval(
        "SELECT payload FROM mesh_records WHERE kind = 'release.confirm' AND author_key = $1 "
        "AND payload::jsonb -> 'body' ->> 'media' = 'movie:tmdb:604'",
        owner.publicKey,
    )
    body = json.loads(payload)["body"]
    assert body["reason"] == "archive" and set(body) == set(records.KINDS["release.confirm"].fields)
    assert convergence.validationReason("failed_forbidden") == "forbidden"
    await conn.execute("UPDATE mesh_settings SET share_speed = TRUE")
    assert await convergence.publishSpeed(conn, owner, shareable, 4_000_000.4, 120.6) == 2
    assert await convergence.publishSpeed(conn, owner, privateOne, 4_000_000, 120) == 0


async def test_confirmation_send_boundary(txConn, world):
    conn, owner, m2 = txConn, world.owner, world.m2
    infoHash = h()
    await addRelease(conn, infoHash, word=WORD)
    await conn.execute("UPDATE mesh_settings SET share_confirmations = FALSE")
    await conn.execute(
        "INSERT INTO mesh_share_overrides (mesh_id, kind, share) VALUES ($1, 'release.confirm', TRUE)", m2
    )
    written = await convergence.publishConfirmation(
        conn, owner, infoHash, "show:tmdb:1396", "imported", season=1, episode=2
    )
    assert written == 1, "a mesh's own choice shares confirmations while the global switch is off"
    row = await conn.fetchrow(
        "SELECT mesh_id, kind, author_key, payload, signature FROM mesh_records WHERE kind = 'release.confirm' "
        "AND author_key = $1 AND payload::jsonb -> 'body' ->> 'info_hash' = $2",
        owner.publicKey,
        infoHash,
    )
    assert row["mesh_id"] == m2
    node = nodeModule.MeshNode()
    node.identity = owner
    assert len(await node.outgoingItems(conn, m2, [row])) == 1
    await conn.execute(
        "UPDATE mesh_share_overrides SET share = FALSE WHERE mesh_id = $1 AND kind = 'release.confirm'", m2
    )
    assert await node.outgoingItems(conn, m2, [row]) == [], "turning the mesh's choice off keeps it back"
    await conn.execute(
        "UPDATE mesh_share_overrides SET share = TRUE WHERE mesh_id = $1 AND kind = 'release.confirm'", m2
    )
    await conn.execute("UPDATE releases SET private_torrent = TRUE WHERE info_hash = $1", infoHash)
    assert await node.outgoingItems(conn, m2, [row]) == [], "a confirmation whose torrent became private"
