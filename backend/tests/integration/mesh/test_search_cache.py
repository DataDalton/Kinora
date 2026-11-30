"""The shared search cache: the keyed digest, cache hits from members' recent searches, the search engine skipping a
cached site, publishing finished searches without the readable query, member removal and the share preview."""

import hashlib
import json
import secrets
import time

import pytest

import app.services.automation.search_engine as engineModule
import app.services.search_log as searchLog
from app.services.mesh import membership, preview, privacy, searchcache, work
from app.services.search_log import queryKey
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.workSupport import build, fakeRelease, makeWorld, newFakes, patchedSearch, store

WORD = "zqcacheunit"


def test_digest_is_keyed_per_mesh_and_scope():
    uidA, uidB = secrets.token_hex(16), secrets.token_hex(16)
    query = "Some Popular Movie 2026"
    key = queryKey(query)
    digestA = searchcache.digest(uidA, key, "movies")
    assert digestA == searchcache.digest(uidA, queryKey("some popular movie 2026"), "movies")
    assert digestA != searchcache.digest(uidB, key, "movies"), "different meshes give different digests"
    assert digestA != searchcache.digest(uidA, key, "shows"), "the media scope is part of the digest"
    plain = hashlib.sha256(f"movies\n{key}".encode()).hexdigest()
    assert digestA != plain, "the digest is keyed so an outsider cannot test guesses"
    assert "popular" not in digestA and key.encode().hex()[:16] not in digestA and len(digestA) == 64


@pytest.fixture
async def world(txConn, allowPrivateAddresses):
    owner, bravo = makeIdentity("Alpha"), makeIdentity("Bravo")
    built = await makeWorld(txConn, owner, [bravo], "Search cache", ", share_releases = TRUE, use_releases = TRUE")
    built.extra["query"] = f"{WORD} Cached Film 2026"
    built.extra["key"] = searchcache.digest(built.uid, queryKey(built.extra["query"]), "movies")
    await store(
        txConn,
        built.m1,
        build(
            bravo,
            built.uid,
            "search.cache",
            {"entries": [{"key": built.extra["key"], "site": "YTS", "at": int(time.time()) - 60, "count": 2}]},
        ),
    )
    return built


async def test_cache_hits(txConn, world):
    conn, query, bravo = txConn, world.extra["query"], world.members[0]
    hits = await searchcache.cachedSites(conn, query, "movies", ["YTS", "1337x", "Unit custom"])
    assert set(hits) == {"YTS"}, "a member's recent search of the same title and site is a hit"
    assert await searchcache.cachedSites(conn, query, "shows", ["YTS"]) == {}
    assert await searchcache.cachedSites(conn, query + " Other", "movies", ["YTS"]) == {}
    assert await searchcache.cachedSites(conn, query, "movies", ["YTS"], manual=True) == {}, "manual bypasses"
    with searchcache.manualSearch():
        assert await searchcache.cachedSites(conn, query, "movies", ["YTS"]) == {}
    await conn.execute("UPDATE mesh_settings SET search_cache_manual = TRUE WHERE id = 1")
    assert set(await searchcache.cachedSites(conn, query, "movies", ["YTS"], manual=True)) == {"YTS"}
    await conn.execute("UPDATE mesh_settings SET search_cache_manual = FALSE, search_cache_hours = 1 WHERE id = 1")
    await conn.execute(
        "UPDATE mesh_search_facts SET searched_at = NOW() - INTERVAL '2 hours' WHERE author_key = $1", bravo.publicKey
    )
    assert await searchcache.cachedSites(conn, query, "movies", ["YTS"]) == {}, "older than the cache age"
    await conn.execute("UPDATE mesh_settings SET search_cache_hours = 12 WHERE id = 1")
    assert set(await searchcache.cachedSites(conn, query, "movies", ["YTS"])) == {"YTS"}
    for column in ("use_search_cache", "use_releases"):
        await conn.execute(f"UPDATE mesh_settings SET {column} = FALSE WHERE id = 1")
        assert await searchcache.cachedSites(conn, query, "movies", ["YTS"]) == {}, column
        await conn.execute(f"UPDATE mesh_settings SET {column} = TRUE WHERE id = 1")
    wrong = searchcache.digest(world.uid2, queryKey(query), "movies")
    await conn.execute("UPDATE mesh_search_facts SET digest = $2 WHERE author_key = $1", bravo.publicKey, wrong)
    assert await searchcache.cachedSites(conn, query, "movies", ["YTS"]) == {}, "a digest keyed by another mesh"


async def test_search_engine_answers_a_cached_site_from_the_index(txConn, world):
    conn, query, bravo = txConn, world.extra["query"], world.members[0]
    cachedHash = secrets.token_hex(20)
    entry = {
        "hash": cachedHash,
        "title": f"{query} 1080p BluRay x264-MESH",
        "size": 5,
        "site": "YTS",
        "seeders": 30,
        "leechers": 2,
        "seen": int(time.time()) - 30,
    }
    await store(conn, world.m1, build(bravo, world.uid, "release.bundle", {"entries": [entry]}))
    fakes = newFakes()
    live = fakeRelease(f"{query} 720p WEB x264-LIVE")
    fakes["1337x"].releases[query] = [live]
    fakes["YTS"].releases[query] = [fakeRelease(f"{query} 2160p never")]
    engine = engineModule.search_engine
    with patchedSearch(conn, fakes):
        found = await engine.search_all_indexers(query, media_type="movie", selected_indexers=["YTS", "1337x"])
    assert fakes["YTS"].calls == [] and fakes["1337x"].calls == [query], "a cache hit skips the indexer"
    assert {r.info_hash for r in found} == {cachedHash, live["info_hash"]}
    meshRow = await conn.fetchrow("SELECT mesh_origin_key, mesh_source FROM releases WHERE info_hash = $1", cachedHash)
    assert meshRow["mesh_origin_key"] == bravo.publicKey and meshRow["mesh_source"] is None
    logged = await conn.fetch("SELECT site FROM search_log WHERE query_key = $1", queryKey(query))
    assert [r["site"] for r in logged] == ["1337x"], "only the sites actually searched are logged"
    with patchedSearch(conn, fakes):
        await engine.search_all_indexers(query + " Miss", media_type="movie", selected_indexers=["YTS", "1337x"])
    assert fakes["YTS"].calls == [query + " Miss"], "a miss searches every site"
    with patchedSearch(conn, fakes), searchcache.manualSearch():
        await engine.search_all_indexers(query, media_type="movie", selected_indexers=["YTS", "1337x"])
    assert fakes["YTS"].calls[-1] == query, "a search for one item reaches every site"
    fakes["YTS"].calls.clear()
    stats = {}
    with patchedSearch(conn, fakes):
        await engine.search_all_indexers(query, media_type="movie", selected_indexers=["YTS"], search_stats=stats)
    assert not fakes["YTS"].calls and not stats.get("live_queries") and not stats.get("all_indexers_failed")


async def test_publishing_finished_searches(txConn, world):
    conn, query, owner, m1, m2 = txConn, world.extra["query"], world.owner, world.m1, world.m2
    await conn.execute("DELETE FROM search_log")
    await searchLog.record(conn, query, "movies", {"YTS": 4, "1337x": 1, "Unit custom": 9})
    await conn.execute(
        "INSERT INTO custom_indexers (name, kind, base_url, is_private) "
        "VALUES ('Unit custom', 'unit3d', 'https://u.invalid', FALSE)"
    )
    await conn.execute("INSERT INTO indexer_sharing (indexer, share) VALUES ('Unit custom', TRUE)")
    await conn.execute("INSERT INTO mesh_indexer_overrides (mesh_id, indexer, share) VALUES ($1, '1337x', FALSE)", m2)
    await conn.execute(
        "INSERT INTO mesh_share_overrides (mesh_id, kind, share) VALUES ($1, 'search.cache', FALSE)", m2
    )
    written, _sent = await searchcache.publishSearches(conn, owner, delaySeconds=0)
    rows = await conn.fetch(
        "SELECT mesh_id, payload FROM mesh_records WHERE author_key = $1 AND kind = 'search.cache'", owner.publicKey
    )
    assert written == 1 and [r["mesh_id"] for r in rows] == [m1], "published once per mesh that shares them"
    body = json.loads(rows[0]["payload"])["body"]
    assert sorted(e["site"] for e in body["entries"]) == ["1337x", "YTS"], "never a custom indexer"
    text = rows[0]["payload"].lower()
    assert WORD not in text and "cached film" not in text and queryKey(query) not in text
    assert all(e["key"] == world.extra["key"] for e in body["entries"])
    assert await searchcache.publishSearches(conn, owner, delaySeconds=0) == (0, 0)

    await conn.execute("DELETE FROM mesh_share_overrides WHERE mesh_id = $1", m2)
    await searchLog.record(conn, query, "movies", {"YTS": 4, "1337x": 1})
    await searchcache.publishSearches(conn, owner, delaySeconds=0)
    second = await conn.fetchrow(
        "SELECT payload FROM mesh_records WHERE author_key = $1 AND kind = 'search.cache' AND mesh_id = $2",
        owner.publicKey,
        m2,
    )
    secondBody = json.loads(second["payload"])["body"]
    assert [e["site"] for e in secondBody["entries"]] == ["YTS"], "a site turned off in a mesh is left out"
    assert secondBody["entries"][0]["key"] != world.extra["key"], "the digest differs per mesh"
    policy = await privacy.sharingPolicy(conn)
    assert not work.ownRecordAllowed(policy, m2, "search.cache", body), "the send boundary refuses the turned off site"
    await conn.execute("UPDATE mesh_settings SET share_releases = FALSE WHERE id = 1")
    await searchLog.record(conn, query, "movies", {"YTS": 4})
    assert (await searchcache.publishSearches(conn, owner, delaySeconds=0))[0] == 0


async def test_removed_member_searches_stop_counting(txConn, world):
    conn, query, bravo = txConn, world.extra["query"], world.members[0]
    assert set(await searchcache.cachedSites(conn, query, "movies", ["YTS"])) == {"YTS"}
    await membership.writeRecord(conn, world.owner, world.m1, "member.revoke", {"key": bravo.publicKey})
    assert await conn.fetchval("SELECT COUNT(*) FROM mesh_search_facts WHERE author_key = $1", bravo.publicKey) == 0
    assert await searchcache.cachedSites(conn, query, "movies", ["YTS"]) == {}


async def test_preview_counts_work_without_the_query(txConn, world):
    await searchLog.record(txConn, world.extra["query"], "movies", {"YTS": 4})
    assert (await searchcache.publishSearches(txConn, world.owner, delaySeconds=0))[0] >= 1
    result = await preview.sharePreview(txConn, None)
    workPreview = result.get("work") or {}
    assert workPreview.get("search", {}).get("records", 0) >= 1, str(workPreview)[:300]
    assert "rss" in workPreview and "proactive" in workPreview
    dumped = json.dumps(result, default=str).lower()
    assert WORD not in dumped and "cached film" not in dumped
