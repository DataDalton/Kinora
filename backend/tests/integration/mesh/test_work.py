"""Shared mesh work: the mesh.work and rss.poll records, proactive indexing and its split across members, and the
RSS split with rotation, staleness fallback, sharing rules and confirmation of mesh arrivals. Every indexer and
chart source is a fake, and no download client is reached."""

import datetime
import secrets
import time

import pytest

import app.services.automation.search_engine as engineModule
import app.services.release_index as releaseIndex
import app.services.search_log as searchLog
import app.tasks.rss_monitor as rssMonitor
from app.services import proactive
from app.services.mesh import membership, records, searchcache, work
from tests.helpers.mesh import makeIdentity
from tests.integration.mesh.workSupport import (
    FakeIndexer,
    build,
    dailyLimit,
    fakeRelease,
    makeWorld,
    newFakes,
    patchedSearch,
    rebuild,
    refusal,
    store,
    storeRefusal,
)

WORD = "zqworkunit"


def utcNaive(seconds):
    """A naive UTC timestamp, the form the mesh tables store."""
    return datetime.datetime.fromtimestamp(seconds, datetime.UTC).replace(tzinfo=None)


def zeros():
    return {kind: 0 for kind in records.PROACTIVE_TYPES}


@pytest.fixture
async def world(txConn, allowPrivateAddresses):
    owner, bravo, charlie = (makeIdentity(n) for n in ("Alpha", "Bravo", "Charlie"))
    return await makeWorld(
        txConn,
        owner,
        [bravo, charlie],
        "Shared work",
        ", share_releases = TRUE, use_releases = TRUE, rss_ran_at = NULL, rss_reported_at = NULL",
    )


# Records

GOOD_WORK = {
    "proactive": {**{t: 0 for t in records.PROACTIVE_TYPES}, "movie": 100},
    "rss": ["YTS", "1337x:tv"],
    "every": 15,
}


def test_mesh_work_record_builds(world):
    assert refusal(lambda: build(world.owner, world.uid, "mesh.work", GOOD_WORK)) is None


@pytest.mark.parametrize(
    "label, change",
    [
        ("a missing type", {"proactive": {"movie": 1}}),
        ("a count above the limit", {"proactive": {**zeros(), "movie": records.PROACTIVE_MAX_COUNT + 1}}),
        ("a negative count", {"proactive": {**zeros(), "show": -1}}),
        ("a custom or passkey feed", {"rss": ["Unit passkey feed"]}),
        ("the same feed twice", {"rss": ["YTS", "YTS"]}),
        ("an interval of zero", {"every": 0}),
        ("a boolean count", {"proactive": {**zeros(), "movie": True}}),
    ],
)
def test_mesh_work_record_refuses(world, label, change):
    body = {**GOOD_WORK, **change}
    assert refusal(lambda: build(world.owner, world.uid, "mesh.work", body)) is not None, label


def test_rss_poll_records(world):
    now = int(time.time())
    poll = {"ran": now - 10, "feeds": [{"feed": "YTS", "at": now - 20, "count": 50}]}
    assert refusal(lambda: build(world.owner, world.uid, "rss.poll", poll)) is None
    assert refusal(lambda: build(world.owner, world.uid, "rss.poll", {"ran": now, "feeds": []})) is None
    refused = {
        "a custom feed": {"ran": now, "feeds": [{"feed": "Unit private", "at": now, "count": 1}]},
        "a feed twice": {"ran": now, "feeds": [{"feed": "YTS", "at": now, "count": 1}] * 2},
        "a poll after the run": {"ran": now - 3600, "feeds": [{"feed": "YTS", "at": now, "count": 1}]},
        "a run two days old": {"ran": now - 2 * 86400, "feeds": []},
        "a run in the future": {"ran": now + 3600, "feeds": []},
        "too many items": {"ran": now, "feeds": [{"feed": "YTS", "at": now, "count": records.MAX_POLL_ITEMS + 1}]},
    }
    for label, body in refused.items():
        assert refusal(lambda: build(world.owner, world.uid, "rss.poll", body)) is not None, label
    record = build(world.owner, world.uid, "rss.poll", poll)
    payload, signature = rebuild(world.owner, record, expires=record.created + 2 * 86400)
    assert refusal(lambda: records.parse(payload, signature)) is not None, "an rss.poll lifetime past a day"


def test_search_cache_records(world):
    owner, uid = world.owner, world.uid
    now = int(time.time())
    key = searchcache.digest(uid, "some title", "movies")
    search = {"entries": [{"key": key, "site": "YTS", "at": now - 5, "count": 3}]}
    assert refusal(lambda: build(owner, uid, "search.cache", search)) is None
    refused = {
        "a custom site": {"entries": [{"key": key, "site": "Unit custom", "at": now, "count": 1}]},
        "a readable query as the key": {"entries": [{"key": "some title", "site": "YTS", "at": now, "count": 1}]},
        "the same key and site twice": {"entries": [{"key": key, "site": "YTS", "at": now, "count": 1}] * 2},
        "a search three days old": {"entries": [{"key": key, "site": "YTS", "at": now - 3 * 86400, "count": 1}]},
        "no entries": {"entries": []},
        "too many entries": {
            "entries": [{"key": secrets.token_hex(32), "site": "YTS", "at": now, "count": 1} for _ in range(501)]
        },
    }
    for label, body in refused.items():
        assert refusal(lambda: build(owner, uid, "search.cache", body)) is not None, label
    twoSites = {"entries": [{"key": key, "site": s, "at": now, "count": 1} for s in ("YTS", "1337x")]}
    assert refusal(lambda: build(owner, uid, "search.cache", twoSites)) is None
    record = build(owner, uid, "search.cache", search)
    payload, signature = rebuild(owner, record, expires=record.created + 3 * 86400)
    assert refusal(lambda: records.parse(payload, signature)) is not None, "a lifetime past two days"
    big = {
        "entries": [
            {"key": secrets.token_hex(32), "site": "YTS", "at": now, "count": 1}
            for _ in range(records.SEARCH_MAX_ENTRIES)
        ]
    }
    full = records.canonical(
        {
            "v": 1,
            "mesh": uid,
            "kind": "search.cache",
            "author": owner.publicKey,
            "seq": 1,
            "created": now,
            "expires": now + 86400,
            "body": big,
        }
    )
    assert len(full.encode()) <= records.SEARCH_MAX_BYTES


def test_work_kinds_have_limits():
    kinds = records.KINDS
    assert kinds["mesh.work"].dailyLimit == 50
    assert kinds["rss.poll"].dailyLimit == 400
    assert kinds["search.cache"].dailyLimit == 500
    assert kinds["search.cache"].maxBytes == records.SEARCH_MAX_BYTES
    assert kinds["mesh.work"].maxBytes == records.MAX_RECORD_BYTES
    assert kinds["mesh.work"].maxLifetimeDays == 3


async def test_mesh_work_daily_limit(txConn, world):
    charlie = world.members[1]
    have = await txConn.fetchval(
        "SELECT COUNT(*) FROM mesh_records WHERE author_key = $1 AND kind = 'mesh.work'", charlie.publicKey
    )
    body = {"proactive": zeros(), "rss": [], "every": 15}
    with dailyLimit("mesh.work", have + 2):
        for seq in (1, 2):
            await store(txConn, world.m1, build(charlie, world.uid, "mesh.work", body, seq=seq))
        over = build(charlie, world.uid, "mesh.work", body, seq=10_000)
        assert "daily limit" in (await storeRefusal(txConn, world.m1, over) or "")


# Proactive split


def test_proactive_split_shares_titles():
    keys = [secrets.token_hex(32) for _ in range(3)]
    counts = {t: 300 for t in records.PROACTIVE_TYPES}
    titles = [(f"movie|title {i}", "movie", i + 1) for i in range(300)]

    def owned(selfKey, others):
        split = work.ProactiveSplit(selfKey, counts, {1: {k: counts for k in others}})
        return {t for t in titles if split.isMine(t[0], t[1], t[2])}

    shares = [owned(k, [o for o in keys if o != k]) for k in keys]
    assert set().union(*shares) == set(titles) and sum(len(s) for s in shares) == len(titles)
    assert all(60 < len(s) < 140 for s in shares), [len(s) for s in shares]
    remaining = [owned(k, [o for o in keys[:2] if o != k]) for k in keys[:2]]
    assert set().union(*remaining) == set(titles), "after a member leaves, the other two cover everything"
    assert shares[0] <= remaining[0] and shares[1] <= remaining[1], "the remaining members keep their own titles"
    short = {**counts, "movie": 10}
    split = work.ProactiveSplit(keys[0], counts, {1: {keys[1]: short, keys[2]: short}})
    assert all(split.isMine(t[0], t[1], t[2]) for t in titles if t[2] > 10), "a title past a member's list size"
    assert work.ProactiveSplit(keys[0], counts, {}).isMine("movie|x", "movie", 5)


async def test_proactive_split_reads_member_records(txConn, world):
    bravo, charlie = world.members
    await txConn.execute("UPDATE mesh_settings SET proactive_split = TRUE WHERE id = 1")
    counts = {t: 10 for t in records.PROACTIVE_TYPES}
    await proactive.saveSettings(txConn, True, counts)
    for member in (bravo, charlie):
        await store(
            txConn, world.m1, build(member, world.uid, "mesh.work", {"proactive": counts, "rss": [], "every": 15})
        )
    split = await work.proactiveSplit(txConn)
    assert split is not None and split.members() == 3, str(split)
    await store(
        txConn,
        world.m1,
        records.build(
            world.uid,
            "mesh.work",
            charlie.publicKey,
            {"proactive": zeros(), "rss": [], "every": 15},
            charlie.sign,
        ),
    )
    assert (await work.proactiveSplit(txConn)).members() == 2, "a member that turns it off is left out at once"
    await txConn.execute(
        "INSERT INTO mesh_share_overrides (mesh_id, kind, share) VALUES ($1, 'proactive', FALSE)", world.m1
    )
    split = await work.proactiveSplit(txConn)
    assert split is None or world.m1 not in split.meshes
    await txConn.execute("DELETE FROM mesh_share_overrides WHERE mesh_id = $1", world.m1)
    await proactive.saveSettings(txConn, False, counts)
    assert await work.proactiveSplit(txConn) is None
    context = await work.loadContext(txConn)
    assert work.rolesBody(context, world.m1)["proactive"] == zeros()


# Proactive indexing


class FakeSources:
    """Chart lists for each media type, counting every fetch."""

    def __init__(self, lists):
        self.lists = lists
        self.calls = []

    async def top(self, kind, count):
        self.calls.append((kind, count))
        if isinstance(self.lists.get(kind), Exception):
            raise self.lists[kind]
        return list(self.lists.get(kind, []))[: count + 2]


async def test_proactive_indexing_month(txConn, world):
    conn = txConn
    await conn.execute("DELETE FROM proactive_titles")
    await conn.execute("UPDATE mesh_settings SET enabled = FALSE WHERE id = 1")
    assert (await proactive.loadSettings(conn))["enabled"] is False, "off by default"
    assert await proactive.runOnce(conn, sources=FakeSources({}), searcher=None) == {"status": "off"}

    counts = {"movie": 10, "show": 4, "anime": 4, "artist": 2, "album": 2, "track": 2}
    await proactive.saveSettings(conn, True, counts)
    movies = [f"{WORD} Movie {i:02d} 2026" for i in range(12)]
    sources = FakeSources(
        {
            "movie": movies[:3] + [movies[0].upper()] + movies[3:],
            "show": [f"{WORD} Show {i}" for i in range(6)],
            "anime": [f"{WORD} Anime {i}" for i in range(6)],
            "artist": [f"{WORD} Artist {i}" for i in range(4)],
            "album": [f"{WORD} Artist {i} Album" for i in range(4)],
            "track": RuntimeError("chart unavailable"),
        }
    )
    searched = []

    async def searcher(query, mediaType):
        searched.append((query, mediaType))
        return 5

    first = await proactive.runOnce(
        conn, now=datetime.datetime(2026, 11, 1, 0, 0, 1), sources=sources, searcher=searcher, spacingSeconds=0
    )
    stored = await conn.fetch("SELECT * FROM proactive_titles WHERE month = '2026-11' ORDER BY media_type, rank")
    byType = {}
    for row in stored:
        byType.setdefault(row["media_type"], []).append(row)
    assert {k: len(v) for k, v in byType.items() if k in counts} == {
        "movie": 10,
        "show": 4,
        "anime": 4,
        "artist": 2,
        "album": 2,
    }, "the month's list holds the top of each type"
    assert [r["rank"] for r in byType["movie"]] == list(range(1, 11))
    assert len({r["title_key"] for r in byType["movie"]}) == 10, "duplicates merged"
    assert "track" not in byType and "track" in (await proactive.loadSettings(conn))["list_error"]
    assert first["searched"] == 1 and first["due"] == 1, "the first second of the month searches only the first title"

    total = first["mine"]
    second = await proactive.runOnce(
        conn,
        now=datetime.datetime(2026, 11, 16),
        sources=sources,
        searcher=searcher,
        maxSearches=1000,
        spacingSeconds=0,
    )
    assert second["done"] + second["searched"] == -(-total // 2), "halfway through the month about half are searched"
    assert len(searched) == first["searched"] + second["searched"]
    end = datetime.datetime(2026, 11, 30, 23, 59, 59)
    capped = await proactive.runOnce(conn, now=end, sources=sources, searcher=searcher, spacingSeconds=0)
    assert capped["searched"] == proactive.SEARCHES_PER_RUN

    async def notMovies(mediaType):
        return mediaType != "movie"

    started = time.monotonic()
    before = len(searched)
    spaced = await proactive.runOnce(
        conn, now=end, sources=sources, searcher=searcher, maxSearches=3, spacingSeconds=0.05, ready=notMovies
    )
    elapsed = time.monotonic() - started
    assert spaced["searched"] < 2 or elapsed >= 0.05 * (spaced["searched"] - 1), "searches in one run are spaced"
    assert "movie" in spaced["waiting_types"], "a media type whose indexers back off waits"
    assert all(m != "movie" for _q, m in searched[before:])
    assert sum(1 for k, _c in sources.calls if k == "movie") == 1, "the list is fetched once a month"

    await conn.execute("UPDATE proactive_titles SET searched_at = NULL, outcome = NULL")
    recentQuery = byType["movie"][0]["query"]
    await searchLog.record(conn, recentQuery, "movies", {"1337x": 4})
    searched.clear()
    recent = await proactive.runOnce(
        conn, now=end, sources=sources, searcher=searcher, maxSearches=1000, spacingSeconds=0
    )
    outcome = await conn.fetchval("SELECT outcome FROM proactive_titles WHERE query = $1", recentQuery)
    assert outcome == "recent" and recentQuery not in [q for q, _m in searched] and recent["recent"] >= 1
    assert recent["done"] + recent["searched"] + recent["recent"] == recent["mine"], "every title done by month end"
    await proactive.saveSettings(conn, True, {**counts, "movie": 3})
    shrunk = await proactive.runOnce(conn, now=end, sources=sources, searcher=searcher, spacingSeconds=0)
    assert shrunk["titles"] == 3 + 4 + 4 + 2 + 2, "lowering a list size leaves the titles past it out"
    await proactive.saveSettings(conn, True, counts)

    # The real search path with fake indexers. Results land in the index and nothing is downloaded.
    fakes = newFakes()
    target = byType["movie"][1]["query"]
    hit = fakeRelease(f"{target} 1080p WEB-DL x264-UNIT")
    fakes["1337x"].releases[target] = [hit]
    fakes["YTS"].releases[target] = [fakeRelease(f"{target} 720p BluRay x264-UNIT")]
    await conn.execute("UPDATE proactive_titles SET searched_at = NULL, outcome = NULL")
    await conn.execute("DELETE FROM search_log WHERE query_key LIKE $1", f"{WORD}%")
    history = await conn.fetchval("SELECT COUNT(*) FROM download_history")
    with patchedSearch(conn, fakes):
        count = await proactive.searchTitle(target, "movie")
    indexed = await conn.fetchrow("SELECT indexer, mesh_source FROM releases WHERE info_hash = $1", hit["info_hash"])
    assert count == 2 and indexed is not None, "a proactive search goes through the normal search path"
    assert fakes["1337x"].calls == [target] and fakes["YTS"].calls == [target] and not fakes["Nyaa"].calls
    logged = await conn.fetch("SELECT site, results FROM search_log WHERE query_key = $1", searchLog.queryKey(target))
    assert sorted((r["site"], r["results"]) for r in logged) == [("1337x", 1), ("YTS", 1)]
    with patchedSearch(conn, fakes):
        full = await proactive.runOnce(conn, now=end, sources=sources, maxSearches=1000, spacingSeconds=0)
    assert full["searched"] > 0
    assert await conn.fetchval("SELECT COUNT(*) FROM download_history") == history, "no download history written"


# RSS split


async def test_rss_split(txConn, world):
    conn = txConn
    owner, (bravo, charlie), m1, uid = world.owner, world.members, world.m1, world.uid
    await conn.execute("UPDATE app_settings SET value = '15' WHERE key = 'rss_sync_interval'")
    feeds = list(work.FEED_SITES)
    plan = await work.rssPlan(conn, now=time.time())
    assert plan.poll == feeds and not plan.skipped, "with no member covering a feed every feed is polled"
    written = await work.publishRoles(conn, owner)
    own = await conn.fetchrow(
        "SELECT * FROM mesh_work_roles WHERE mesh_id = $1 AND author_key = $2", m1, owner.publicKey
    )
    assert written == 2 and own is not None and list(own["rss_feeds"]) == feeds
    assert await work.publishRoles(conn, owner) == 0, "an unchanged choice is not published again"

    now = time.time()
    for member in (bravo, charlie):
        await store(conn, m1, build(member, uid, "mesh.work", {"proactive": zeros(), "rss": feeds, "every": 15}))
        await store(conn, m1, build(member, uid, "rss.poll", {"ran": int(now) - 30, "feeds": []}))
    keys = sorted([owner.publicKey, bravo.publicKey, charlie.publicKey])
    slot = int(now // work.SLOT_SECONDS)
    owners = [work.assignedMember("YTS", s, keys) for s in range(slot, slot + 3)]
    assert sorted(owners) == keys, "a feed's owner rotates through every member over three slots"

    early = slot * work.SLOT_SECONDS + 60
    plan = await work.rssPlan(conn, now=early)
    mine = [f for f in feeds if work.assignedMember(f, slot, keys) == owner.publicKey]
    assert sorted(plan.poll) == sorted(mine) and set(plan.skipped) == set(feeds) - set(mine)
    assert all(plan.skipped[f] == work.assignedMember(f, slot, keys) for f in plan.skipped)

    stale = next(
        work.assignedMember(f, slot, keys) for f in feeds if work.assignedMember(f, slot, keys) != owner.publicKey
    )
    await conn.execute(
        "UPDATE mesh_rss_runs SET ran_at = NOW() - INTERVAL '1 hour' WHERE mesh_id = $1 AND author_key = $2",
        m1,
        stale,
    )
    plan = await work.rssPlan(conn, now=early)
    staleFeeds = [f for f in feeds if work.assignedMember(f, slot, keys) == stale]
    assert staleFeeds and all(f in plan.poll and f in plan.fallback for f in staleFeeds), "stale owner's feeds"

    late = slot * work.SLOT_SECONDS + 15 * 60 + work.STALE_GRACE_SECONDS + 30
    await conn.execute("UPDATE mesh_rss_runs SET ran_at = $2 WHERE mesh_id = $1", m1, utcNaive(late - 10))
    plan = await work.rssPlan(conn, now=late)
    others = [f for f in feeds if work.assignedMember(f, slot, keys) != owner.publicKey]
    assert all(f in plan.poll for f in others), "late in a slot, a feed not polled since the slot began"
    for feed in others:
        await conn.execute(
            "INSERT INTO mesh_feed_polls (mesh_id, author_key, feed, polled_at, items, expires_at) "
            "VALUES ($1, $2, $3, $4, 5, NOW() + INTERVAL '1 day')",
            m1,
            work.assignedMember(feed, slot, keys),
            feed,
            utcNaive(slot * work.SLOT_SECONDS + 120),
        )
    plan = await work.rssPlan(conn, now=late)
    assert set(plan.skipped) == set(others), "once the owner reports polling it, it is left to the owner"

    # Sharing rules and per mesh choices.
    await conn.execute("INSERT INTO mesh_indexer_overrides (mesh_id, indexer, share) VALUES ($1, '1337x', FALSE)", m1)
    assert work.rssFeedsIn(await work.loadContext(conn), m1) == ["YTS", "Nyaa"]
    plan = await work.rssPlan(conn, now=early)
    assert all(f in plan.poll for f in feeds if f.startswith("1337x"))
    await conn.execute("DELETE FROM mesh_indexer_overrides WHERE mesh_id = $1", m1)
    await conn.execute("INSERT INTO mesh_share_overrides (mesh_id, kind, share) VALUES ($1, 'rss.poll', FALSE)", m1)
    plan = await work.rssPlan(conn, now=early)
    assert plan.poll == feeds and not plan.skipped, "a mesh whose own choice turns the split off"
    await conn.execute("DELETE FROM mesh_share_overrides WHERE mesh_id = $1", m1)
    for settings in (
        "rss_split = FALSE",
        "rss_split = TRUE, use_releases = FALSE",
        "use_releases = TRUE, enabled = FALSE",
    ):
        await conn.execute(f"UPDATE mesh_settings SET {settings} WHERE id = 1")
        assert (await work.rssPlan(conn, now=early)).poll == feeds, settings
    await conn.execute("UPDATE mesh_settings SET enabled = TRUE WHERE id = 1")
    await conn.execute("UPDATE app_settings SET value = '45' WHERE key = 'rss_sync_interval'")
    assert work.rssFeedsIn(await work.loadContext(conn), m1) == [], "an RSS interval longer than a slot"
    await conn.execute("UPDATE app_settings SET value = '15' WHERE key = 'rss_sync_interval'")


async def test_rss_polling_and_reports(txConn, world):
    conn = txConn
    owner, bravo, m1 = world.owner, world.members[0], world.m1
    await conn.execute("UPDATE app_settings SET value = '15' WHERE key = 'rss_sync_interval'")
    feeds = list(work.FEED_SITES)
    fakes = newFakes()
    private = FakeIndexer("Unit passkey feed", feed=[fakeRelease("zqunit private feed release")])
    private.custom = True
    fakes[private.name] = private
    fakes["YTS"].feed = [fakeRelease("zqunit yts feed release")]
    counts = {}
    with patchedSearch(conn, fakes):
        releases = await engineModule.search_engine.get_rss_updates(skip_feeds=set(feeds), feed_counts=counts)
    assert private.rssCalls == [None] and not fakes["YTS"].rssCalls, "a custom feed is always polled"
    assert any(r.indexer == private.name for r in releases)
    assert private.name not in counts, "a custom feed's count is never recorded for the mesh"
    with patchedSearch(conn, fakes):
        await engineModule.search_engine.get_rss_updates(skip_feeds={"Nyaa"}, feed_counts=counts)
    assert counts.get("YTS") == 1 and "Nyaa" not in counts, str(counts)

    await work.noteRssRun(conn, {**counts, private.name: 3}, {"Nyaa": bravo.publicKey})
    noted = {r["feed"] for r in await conn.fetch("SELECT feed FROM rss_feed_polls")}
    assert private.name not in noted and "YTS" in noted
    await conn.execute("UPDATE mesh_settings SET rss_reported_at = NULL WHERE id = 1")
    reported = await work.publishRssPolls(conn, owner, minGapSeconds=0)
    payloads = [
        r["payload"]
        for r in await conn.fetch(
            "SELECT payload FROM mesh_records WHERE author_key = $1 AND kind = 'rss.poll'", owner.publicKey
        )
    ]
    assert reported == 2 and payloads and all("passkey" not in p and "Unit" not in p for p in payloads)
    assert await work.publishRssPolls(conn, owner, minGapSeconds=0) == 0, "not repeated before the next run"
    roles = [r["payload"] for r in await conn.fetch("SELECT payload FROM mesh_records WHERE kind = 'mesh.work'")]
    assert all("Unit" not in p for p in roles)
    body = {"ran": int(time.time()), "feeds": [{"feed": "YTS", "at": int(time.time()), "count": 1}]}
    assert not work.ownRecordAllowed(
        {"custom": {}, "choices": {"YTS": False}, "meshChoices": {}}, m1, "rss.poll", body
    )
    assert work.ownRecordAllowed({"custom": {}, "choices": {}, "meshChoices": {}}, m1, "rss.poll", body)


async def test_mesh_arrivals_are_confirmed_on_the_site(txConn, world):
    conn = txConn
    bravo, m1, uid = world.members[0], world.m1, world.uid
    fakes = newFakes()
    arrivalHash = secrets.token_hex(20)
    since = await conn.fetchval("SELECT LOCALTIMESTAMP - INTERVAL '1 second'")
    entry = {
        "hash": arrivalHash,
        "title": "zqunit Arrival Movie 2026 1080p WEB-DL",
        "size": 1,
        "site": "YTS",
        "seeders": 9,
        "leechers": 1,
        "seen": int(time.time()) - 5,
    }
    await store(conn, m1, build(bravo, uid, "release.bundle", {"entries": [entry]}))
    with patchedSearch(conn, fakes):
        arrivals = await releaseIndex.meshArrivals(["YTS"], since)
        other = await releaseIndex.meshArrivals(["Nyaa"], since)
    assert [r.info_hash for r in arrivals] == [arrivalHash] and not other
    arrival = arrivals[0]
    with patchedSearch(conn, fakes):
        missing = await rssMonitor._confirmMeshArrival(arrival)
        fakes["YTS"].releases[arrival.title] = [fakeRelease(arrival.title, arrivalHash)]
        confirmed = await rssMonitor._confirmMeshArrival(arrival)
    assert missing is None, "a mesh arrival the named site does not list is never downloaded"
    own = await conn.fetchrow("SELECT indexer, mesh_origin_key FROM releases WHERE info_hash = $1", arrivalHash)
    assert confirmed is not None and confirmed.indexer == "YTS"
    assert own["mesh_origin_key"] is None and own["indexer"] == "YTS", "judged by this instance's own listing"


async def test_nothing_runs_while_the_mesh_is_off(txConn, world):
    conn = txConn
    await conn.execute("UPDATE mesh_settings SET enabled = FALSE, rss_ran_at = NULL WHERE id = 1")
    assert await work.publishRoles(conn, world.owner) == 0
    assert await searchcache.publishSearches(conn, world.owner, 0) == (0, 0)
    assert await searchcache.cachedSites(conn, "anything", "movies", ["YTS"]) == {}
    assert await work.proactiveSplit(conn) is None
    await work.noteRssRun(conn, {"YTS": 1}, {})
    assert await conn.fetchval("SELECT rss_ran_at FROM mesh_settings WHERE id = 1") is None


async def test_removed_member_work_roles_are_deleted(txConn, world):
    bravo = world.members[0]
    feeds = list(work.FEED_SITES)
    await store(
        txConn, world.m1, build(bravo, world.uid, "mesh.work", {"proactive": zeros(), "rss": feeds, "every": 15})
    )
    assert await txConn.fetchval("SELECT COUNT(*) FROM mesh_work_roles WHERE author_key = $1", bravo.publicKey) == 1
    await membership.writeRecord(txConn, world.owner, world.m1, "member.revoke", {"key": bravo.publicKey})
    assert await txConn.fetchval("SELECT COUNT(*) FROM mesh_work_roles WHERE author_key = $1", bravo.publicKey) == 0
