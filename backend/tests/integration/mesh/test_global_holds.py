"""Automatic downloads held for a fresh global malware report, against the session database.

Covers the gate that takes an equally scored unreported release or holds the download, every way
a hold ends (released, blocked, expired, report gone), the holds API, the search engine's own
gate, and the short wait for a shard lookup before an automatic download.
"""

import asyncio
import time

import pytest

import app.db
from app.services.indexers.base import TorrentRelease
from app.services.media_profile import MediaProfile, media_profile_service
from app.services.mesh import convergence, globaluse, holds, reports, verify
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.globalSupport import MATURE, globalRecord, h40, insertRelease

TITLE = "Zqfourteen Readable Title 2025 1080p WEB-DL x264-GRP"


def rel(infoHash, title=TITLE, seeders=10, quality="1080p"):
    return TorrentRelease(
        title=title, info_hash=infoHash, indexer="YTS", seeders=seeders, size=2_000_000_000, quality=quality
    )


def profile():
    return MediaProfile(id=0, name="unit", search_sort_preference="seeders", safety_template="open", min_seeds=0)


def score(release):
    return media_profile_service.score_release(release, profile(), None, None, "movie")


@pytest.fixture
async def holdSetup(txConn, selfIdentity):
    """Global malware reports in use, a wanted movie, and a helper that stores a fetched report on a new release."""
    await txConn.execute(
        "UPDATE mesh_settings SET enabled = TRUE, public_key = $1, use_malware = TRUE, global_enabled = TRUE, "
        "global_status_at = NULL WHERE id = 1",
        selfIdentity.publicKey,
    )
    movieId = await txConn.fetchval(
        "INSERT INTO movies (title, status, monitored, has_file, last_search_at) "
        "VALUES ('Zq Hold Movie', 'wanted', TRUE, FALSE, NOW()) RETURNING id"
    )
    reporter = makeIdentity("reporter")
    prepared = []

    async def report(infoHash):
        await insertRelease(txConn, infoHash, title=TITLE)
        record = globalRecord(reporter, "malware", {"info_hash": infoHash, "reason": "executable"})
        await globaluse.storeFetched(txConn, [record], selfIdentity.publicKey, MATURE)

    async def prepare(release):
        prepared.append(release.info_hash)
        return True

    def gate(release, candidates, mediaId=movieId):
        return holds.gate(txConn, release, candidates, score, convergence.rankKey, "movie", mediaId, prepare)

    return {"movieId": movieId, "report": report, "prepare": prepare, "prepared": prepared, "gate": gate}


async def test_gate_takes_an_equal_release_or_holds(txConn, holdSetup):
    gate, report, movieId = holdSetup["gate"], holdSetup["report"], holdSetup["movieId"]
    assert await gate(rel(h40()), []) is not None, "a release nobody reported was held"

    z, w, low = h40(), h40(), h40()
    await report(z)
    chosen, alternative = rel(z), rel(w)
    lower = rel(low, title="Zqfourteen Readable Title 2025 720p WEB-DL x264-GRP", seeders=1, quality="720p")
    picked = await gate(chosen, [chosen, lower, alternative])
    assert picked is alternative and holdSetup["prepared"] == [w]
    took = await txConn.fetchval("SELECT COUNT(*) FROM mesh_activity WHERE detail LIKE '%took%instead%'")
    assert took == 1

    reportedToo = rel(h40())
    await report(reportedToo.info_hash)
    assert await gate(chosen, [chosen, reportedToo, lower]) is None, "the download went ahead with no equal release"
    hold = await txConn.fetchrow("SELECT * FROM mesh_download_holds WHERE info_hash = $1", z)
    assert hold["state"] == "held" and hold["media_id"] == movieId and "malware report" in hold["reason"]
    assert (hold["hold_until"] - hold["held_at"]).total_seconds() == holds.HOLD_MINUTES * 60
    check = await txConn.fetchrow(
        "SELECT state, next_attempt_at <= NOW() AS due FROM mesh_malware_checks WHERE info_hash = $1", z
    )
    assert check["state"] == "pending" and check["due"], "the held torrent's local check did not move to the front"
    assert await gate(chosen, [chosen]) is None
    assert await txConn.fetchval("SELECT COUNT(*) FROM mesh_download_holds") == 1, "a second hold row was written"
    assert await holds.resolve(txConn) == [], "a hold settled while its check was running"

    from app.api.v1.endpoints import mesh as meshApi

    listed = await meshApi.download_holds(current_user=None, conn=txConn)
    assert [h["state"] for h in listed["holds"]] == ["held"]
    assert listed["holds"][0]["title"] == TITLE and listed["hold_minutes"] == holds.HOLD_MINUTES

    await verify.recordResult(txConn, z, [{"name": "movie.mkv", "size": 9000}], False)
    settled = await holds.resolve(txConn)
    assert settled == [{"media_type": "movie", "media_id": movieId, "state": "released"}], settled
    assert await txConn.fetchval("SELECT last_search_at IS NULL FROM movies WHERE id = $1", movieId)
    assert await holds.searchableNow(txConn, settled[0])
    assert await gate(chosen, [chosen]) is chosen, "a checked release did not go ahead with the warning"


async def test_confirmed_report_blocks_the_release(txConn, holdSetup):
    gate, report = holdSetup["gate"], holdSetup["report"]
    z = h40()
    await report(z)
    assert await gate(rel(z), []) is None
    files = [{"name": "setup.exe", "size": 9000}, {"name": "movie.mkv", "size": 9000}]
    await verify.recordResult(txConn, z, files, False)
    settled = await holds.resolve(txConn)
    assert [s["state"] for s in settled] == ["blocked"] and await reports.isMalwareConfirmed(txConn, z)
    blocked = await txConn.fetchval(
        "SELECT detail FROM mesh_activity WHERE detail LIKE '%forbidden files in%blocked%'"
    )
    assert blocked is not None


async def test_hold_expires_after_its_bound(txConn, holdSetup):
    gate, report = holdSetup["gate"], holdSetup["report"]
    z = h40()
    await report(z)
    await gate(rel(z), [])
    await txConn.execute(
        "UPDATE mesh_download_holds SET hold_until = NOW() - INTERVAL '1 second' WHERE info_hash = $1", z
    )
    settled = await holds.resolve(txConn)
    assert [s["state"] for s in settled] == ["expired"], settled
    assert await gate(rel(z), []) is not None, "the download did not go ahead after the bound"
    assert await txConn.fetchval("SELECT state FROM mesh_download_holds WHERE info_hash = $1", z) == "expired"


async def test_hold_ends_when_its_report_is_gone(txConn, holdSetup):
    gate, report = holdSetup["gate"], holdSetup["report"]
    z = h40()
    await report(z)
    await gate(rel(z), [])
    await txConn.execute("DELETE FROM mesh_global_reports WHERE info_hash = $1", z)
    settled = await holds.resolve(txConn)
    assert [s["state"] for s in settled] == ["released"]
    gone = await txConn.fetchval("SELECT COUNT(*) FROM mesh_activity WHERE detail LIKE '%report on%is gone%'")
    assert gone == 1


async def test_nothing_is_held_without_reports_in_use_or_a_library_item(txConn, holdSetup):
    gate, report = holdSetup["gate"], holdSetup["report"]
    z = h40()
    await report(z)
    await txConn.execute("UPDATE mesh_settings SET use_malware = FALSE WHERE id = 1")
    assert await gate(rel(z), []) is not None
    assert not await txConn.fetchval("SELECT 1 FROM mesh_download_holds WHERE info_hash = $1", z)
    await txConn.execute("UPDATE mesh_settings SET use_malware = TRUE WHERE id = 1")
    assert await gate(rel(z), [], mediaId=None) is not None, "an item without a library id was held"


async def test_settled_holds_are_listed(txConn, holdSetup):
    gate, report = holdSetup["gate"], holdSetup["report"]
    released, blocked, expired = h40(), h40(), h40()
    for infoHash in (released, blocked, expired):
        await report(infoHash)
        await gate(rel(infoHash), [])
    await verify.recordResult(txConn, released, [{"name": "movie.mkv", "size": 9000}], False)
    await verify.recordResult(
        txConn, blocked, [{"name": "setup.exe", "size": 9000}, {"name": "movie.mkv", "size": 9000}], False
    )
    await txConn.execute(
        "UPDATE mesh_download_holds SET hold_until = NOW() - INTERVAL '1 second' WHERE info_hash = $1", expired
    )
    await holds.resolve(txConn)
    listed = await holds.listHolds(txConn)
    assert {h["state"] for h in listed} == {"released", "blocked", "expired"}


async def test_search_engine_gate(txConn, holdSetup, monkeypatch):
    from app.services.automation import search_engine

    report, prepare, movieId = holdSetup["report"], holdSetup["prepare"], holdSetup["movieId"]
    z, w = h40(), h40()
    await report(z)
    out = await search_engine._malwareGate(txConn, rel(z), [rel(z), rel(w)], score, "movie", movieId, prepare)
    assert out is not None and out.info_hash == w

    async def unreachable(*args, **kwargs):
        raise RuntimeError("the database cannot be reached")

    monkeypatch.setattr(app.db, "get_pool", unreachable)
    out = await search_engine._malwareGate(None, rel(z), [], score, "movie", movieId, prepare)
    assert out is not None, "a gate that cannot reach the database held the download"


@pytest.fixture
async def committedLookups(conn, selfIdentity, monkeypatch):
    """Committed settings and releases for the shard lookup wait, which a second connection must see. Removed afterwards."""
    previous = await conn.fetchrow(
        "SELECT enabled, public_key, use_malware, global_enabled, global_status_at FROM mesh_settings WHERE id = 1"
    )
    await conn.execute(
        "UPDATE mesh_settings SET enabled = TRUE, public_key = $1, use_malware = TRUE, global_enabled = TRUE, "
        "global_status_at = NOW() WHERE id = 1",
        selfIdentity.publicKey,
    )
    monkeypatch.setattr(holds, "LOOKUP_WAIT_SECONDS", 3.0)
    hashes = []

    async def newRelease():
        infoHash = h40()
        hashes.append(infoHash)
        await insertRelease(conn, infoHash, title=TITLE)
        return infoHash

    try:
        yield newRelease
    finally:
        await conn.execute("DELETE FROM mesh_global_lookups WHERE info_hash = ANY($1::text[])", hashes)
        await conn.execute("DELETE FROM releases WHERE info_hash = ANY($1::text[])", hashes)
        await conn.execute(
            "UPDATE mesh_settings SET enabled = $1, public_key = $2, use_malware = $3, global_enabled = $4, "
            "global_status_at = $5 WHERE id = 1",
            *previous,
        )


async def test_shard_lookup_wait_ends_when_the_lookup_is_done(conn, pool, committedLookups):
    target = await committedLookups()
    settings = await reports.featureSettings(conn)

    async def finish():
        await asyncio.sleep(0.5)
        async with pool.acquire() as other:
            await other.execute(
                "UPDATE mesh_global_lookups SET done_at = (NOW() AT TIME ZONE 'UTC'), result = '{}'::jsonb "
                "WHERE info_hash = $1",
                target,
            )

    started = time.monotonic()
    task = asyncio.create_task(finish())
    await holds._waitForShardLookup(conn, target, settings)
    waited = time.monotonic() - started
    await task
    row = await conn.fetchrow("SELECT anonymous, mode FROM mesh_global_lookups WHERE info_hash = $1", target)
    assert row["anonymous"] and row["mode"] == "rec", "the shard was not looked up under a throwaway key"
    assert 0.4 <= waited < holds.LOOKUP_WAIT_SECONDS, waited


async def test_shard_lookup_wait_is_bounded(conn, committedLookups):
    stuck = await committedLookups()
    settings = await reports.featureSettings(conn)
    started = time.monotonic()
    await holds._waitForShardLookup(conn, stuck, settings)
    waited = time.monotonic() - started
    assert holds.LOOKUP_WAIT_SECONDS - 0.1 <= waited < holds.LOOKUP_WAIT_SECONDS + 1.5, waited


async def test_no_shard_lookup_while_the_node_is_not_running(conn, committedLookups):
    idle = await committedLookups()
    await conn.execute("UPDATE mesh_settings SET global_status_at = NOW() - INTERVAL '10 minutes' WHERE id = 1")
    settings = await reports.featureSettings(conn)
    started = time.monotonic()
    await holds._waitForShardLookup(conn, idle, settings)
    assert time.monotonic() - started < 0.5
    assert not await conn.fetchval("SELECT 1 FROM mesh_global_lookups WHERE info_hash = $1", idle)
