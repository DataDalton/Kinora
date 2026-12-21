"""
What Kinora takes from the global mesh, and the spot checks that decide how far to believe it.

Every node of the global mesh may lie, so nothing here acts on a stranger's word alone.

Trust. Each key's spot checks are kept in mesh_global_trust. A key whose checked claims turned
out false loses weight by quota.trustFactor, and below quota.TRUST_USE its claims are not used.
The mesh node multiplies the factor into the key's weight for quotas, storage and providers.
A key's record counts for TRUST_DAYS after its last check, then it starts over.

Malware and dead reports live at the k nodes nearest the key position of the torrent they name.
When Kinora is about to download a torrent, it queues a record lookup of that position, see
requestReports, and the node keeps
what it found in mesh_global_reports, see storeFetched:
- each report keeps the author key's weight as the node saw it, its age times its trust. A
  report counts only from a key whose trust now is at least quota.TRUST_USE, and the reports
  on a torrent hold, rank or mark anything only once the weights of their keys add up to
  REPORT_MIN_WEIGHT, so a few new keys cannot
- any malware report from a trusted key warns and queues the same local check an invite
  member's report does, see verify. Only a check that finds forbidden files makes automatic
  downloads skip the torrent. Until then reports whose keys weigh enough together also rank
  the release below alternatives and may hold an automatic download, see holds
- a dead report counts once GLOBAL_DEAD_MIN keys that are trusted report it with weights
  adding up to REPORT_MIN_WEIGHT, and the same newer evidence that clears a member's report
  clears it

Search cache. Only titles on the TMDB, AniList and Deezer lists proactive indexing reads are
ever published or looked up, each by searchDigest, the SHA-256 of the media type and the
normalized query. A readable query never goes to the global mesh. Popular titles are what
everyone searches, so the digest says little about whoever asks. After a proactive search of
such a title, this instance publishes one search.hashed record per built-in site it searched,
with the result count and the hashes with the most seeders, and release.hashed facts for those
releases. Before a proactive search, cacheDecision looks at what trusted keys found:
- a site is skipped when the newest trusted entry for it is at most CACHE_DAYS old, every hash
  it lists is already in this instance's release index, so nothing new would be found, and the
  entry's author weighed at least FACT_MIN_WEIGHT when it arrived or other keys back it, see
  below. An entry from a new key alone never makes a site skipped
- a share SPOT_CHECK_SHARE of those sites is searched anyway, and every entry for a site this
  instance searched is compared with its own results by compareEntry. An entry that matches
  passes, one listing hashes the site does not have or hiding most of what it has fails, and
  the key that wrote it gains or loses trust
- an entry that release facts of several other aged keys back, see corroboration, is searched
  anyway at the lower CORROBORATED_CHECK_SHARE. For an entry no one backs yet, the release facts
  of a few of its hashes are fetched under a throwaway key for later runs

Release facts. The release.hashed records a record lookup returns are kept in
mesh_global_release_facts, see storeReleaseFacts, by hash with the title digest, the built-in
site and the author key's weight as the node saw it, which is the key's age times its trust from
spot checks, see quota.ReputationCache. A fact counts only from a key of at least
FACT_MIN_WEIGHT whose trust now is at least quota.TRUST_USE, and only once FACT_MIN_KEYS such
keys other than this instance agree with weights adding up to FACT_MIN_TOTAL:
- in spot checks, keys whose facts on a site name most of a search entry's hashes back it, see
  above. The entry's own author never backs itself
- in automatic selection, keys whose facts name a release's hash with the digest of its own
  title add one to its mesh tiebreak, see releaseFactKeys and convergence.rankKey. It only
  orders releases the profile scores the same, the same way confirmations do
Readable titles never come from them, since a fact carries only the digest.

Indexer status. Connected global nodes tell each other what they see of the built-in sites,
see globalnet. A site is noted only once GLOBAL_NOTICE_MIN keys of some age report the same
problem. It is a notice next to the indexer and never changes how searches run.

Nothing here runs while the mesh or the global switch is off, or while the feature's use
switch is off.
"""

import datetime
import hashlib
import json
import logging
import random
from typing import Any, Callable, Collection, Dict, Iterable, List, Optional, Set, Tuple

import asyncpg

from app.services.mesh import globalrecords, privacy, quota, records, reports
from app.services.mesh.records import Record
from app.core.clock import utcNowNaive

logger = logging.getLogger("kinora.mesh")

SEARCH_CONTEXT = "kinora-global-search|v1|"

# Reports and search facts are looked up again for one hash or digest at most this often.
REFETCH_SECONDS = 6 * 3600
# Lookups queued per call at most.
LOOKUPS_PER_CALL = 10

# Trusted keys whose newest dead report lists no seeders before it counts.
GLOBAL_DEAD_MIN = 2
# The weights of the keys reporting a torrent must add up to this before their malware or dead
# reports count, the weight of one key a full quota.KEY_MATURE_DAYS old.
REPORT_MIN_WEIGHT = 1.0

# Keys of at least this weight reporting the same problem with a site before it is noted, and
# how old a report may be.
GLOBAL_NOTICE_MIN = 3
NOTICE_MIN_WEIGHT = 0.5
NOTICE_MAX_AGE_SECONDS = 2 * 86400

# A cache entry counts for this many days, and this share of the sites it covers is searched
# anyway to check it.
CACHE_DAYS = 7
SPOT_CHECK_SHARE = 0.25

# Release facts count from keys of at least this weight, once this many keys whose weights add up
# to FACT_MIN_TOTAL agree.
FACT_MIN_WEIGHT = 0.5
FACT_MIN_KEYS = 3
FACT_MIN_TOTAL = 2.0
# A key backs a search entry when its facts on the entry's site name at least this share of its hashes.
FACT_BACKING_SHARE = 0.5
# Share of the sites a backed search entry covers that are searched anyway to check it.
CORROBORATED_CHECK_SHARE = 0.1
# Hashes of an entry no one backs whose release facts are fetched per decision.
FACT_LOOKUPS_PER_ENTRY = 3
# The tiebreak release facts add at most, the same scale as one confirming member's.
FACT_RANK_CAP = 1

# compareEntry. Share of an entry's hashes the own results must hold to pass, and below which
# it fails, and how many more results than the entry claimed count as hiding them.
PASS_OVERLAP = 0.8
FAIL_OVERLAP = 0.5
HIDDEN_SLACK = 5
HIDDEN_FACTOR = 1.5


def _utc(seconds: float) -> datetime.datetime:
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).replace(tzinfo=None)


def useOn(settings: Dict[str, Any], kind: str) -> bool:
    """Whether Kinora uses what the global mesh holds of a kind, by the global switch and the kind's use switch."""
    return bool(settings.get("global_enabled")) and reports.featureOn(settings, kind, use=True)


# Trust

# A key's spot check record counts for this many days after its last check, so a key cut off
# by a mismatch is believed again once that long passed without another one.
TRUST_DAYS = 30

# The trust factor of a key in SQL, the same as quota.trustFactor, for a mesh_global_trust row aliased t.
TRUST_SQL = f"""
    CASE WHEN COALESCE(t.failed, 0) = 0 OR t.updated_at < (NOW() AT TIME ZONE 'UTC') - INTERVAL '{TRUST_DAYS} days' THEN 1.0
         ELSE GREATEST({quota.TRUST_FLOOR}, 1.0 - 3.0 * t.failed / (t.passed + 3.0 * t.failed)) END
"""


async def trustFactors(conn: asyncpg.Connection, keys: Optional[Iterable[str]] = None) -> Dict[str, float]:
    """The trust factor of every key with a failed check within TRUST_DAYS, or of the given keys."""
    rows = await conn.fetch(
        "SELECT public_key, passed, failed FROM mesh_global_trust WHERE failed > 0 "
        "AND updated_at > (NOW() AT TIME ZONE 'UTC') - make_interval(days => $2) AND ($1::text[] IS NULL OR public_key = ANY($1::text[]))",
        sorted(set(keys)) if keys is not None else None,
        TRUST_DAYS,
    )
    return {r["public_key"]: quota.trustFactor(r["passed"], r["failed"]) for r in rows}


async def recordCheck(conn: asyncpg.Connection, key: str, passed: bool) -> None:
    await conn.execute(
        """
        INSERT INTO mesh_global_trust (public_key, passed, failed, last_outcome, updated_at)
        VALUES ($1, $2, $3, $4, (NOW() AT TIME ZONE 'UTC'))
        ON CONFLICT (public_key) DO UPDATE SET
            passed = CASE WHEN mesh_global_trust.updated_at < (NOW() AT TIME ZONE 'UTC') - make_interval(days => $5)
                          THEN 0 ELSE mesh_global_trust.passed END + EXCLUDED.passed,
            failed = CASE WHEN mesh_global_trust.updated_at < (NOW() AT TIME ZONE 'UTC') - make_interval(days => $5)
                          THEN 0 ELSE mesh_global_trust.failed END + EXCLUDED.failed,
            last_outcome = EXCLUDED.last_outcome, updated_at = (NOW() AT TIME ZONE 'UTC')
        """,
        key,
        1 if passed else 0,
        0 if passed else 1,
        "passed" if passed else "failed",
        TRUST_DAYS,
    )


# Records fetched from the nodes nearest a key position, stored by the mesh node


def _weightFrom(weightOf: Optional[Callable[[str], float]], key: str) -> float:
    """A key's weight from the node's reputation cache, between 0 and 1, or the least weight without one."""
    return max(0.0, min(1.0, float(weightOf(key)))) if weightOf else quota.KEY_MIN_WEIGHT


async def storeFetched(
    conn: asyncpg.Connection,
    found: Iterable[Record],
    ownKeys: Collection[str],
    weightOf: Optional[Callable[[str], float]] = None,
) -> Dict[str, int]:
    """
    Keep the reports and search facts a record lookup returned, each with its author's weight
    from weightOf, the node's reputation cache with trust included, or the least weight without
    one. A record already kept takes the new weight when it is higher. Records signed by ownKeys,
    this instance's mesh key and report keys, are left out. The node checked each record's
    signature and globalrecords.checkGlobal. A malware report whose torrent's reports now weigh
    enough also queues the local check of the torrent's file list. Returns how many of each kind
    were new.
    """
    from app.services.mesh import verify

    settings = await reports.featureSettings(conn)
    counts = {"malware": 0, "dead": 0, "search.hashed": 0}
    malwareHashes: Set[str] = set()
    for record in found:
        if record.author in ownKeys or record.kind not in counts:
            continue
        body = record.body
        weight = _weightFrom(weightOf, record.author)
        if record.kind in ("malware", "dead"):
            inserted = await conn.fetchval(
                """
                INSERT INTO mesh_global_reports
                    (record_id, kind, info_hash, author_key, reason, seeders, leechers, reported_at, expires_at, weight)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
                ON CONFLICT (record_id) DO UPDATE SET weight = EXCLUDED.weight
                WHERE mesh_global_reports.weight < EXCLUDED.weight
                RETURNING xmax = 0
                """,
                record.recordId,
                record.kind,
                body["info_hash"],
                record.author,
                body.get("reason"),
                body.get("seeders"),
                body.get("leechers"),
                _utc(record.created),
                _utc(record.expires),
                weight,
            )
            # A report fetched again keeps the higher of its weights, since its author may have aged meanwhile.
            if inserted is not None and record.kind == "malware":
                malwareHashes.add(body["info_hash"])
        else:
            inserted = await conn.fetchval(
                """
                INSERT INTO mesh_global_search
                    (record_id, digest, site, author_key, searched_at, results, hashes, expires_at, weight)
                VALUES ($1, $2, $3, $4, $5, $6, $7::text::jsonb, $8, $9)
                ON CONFLICT (record_id) DO UPDATE SET weight = EXCLUDED.weight
                WHERE mesh_global_search.weight < EXCLUDED.weight
                RETURNING xmax = 0
                """,
                record.recordId,
                body["key"],
                body["site"],
                record.author,
                _utc(body["at"]),
                body["count"],
                json.dumps(body["hashes"]),
                _utc(record.expires),
                weight,
            )
        if inserted:
            counts[record.kind] += 1
    if malwareHashes and useOn(settings, "malware"):
        trusted = await _weighty(conn, "malware", sorted(malwareHashes), settings.get("public_key"), 0.0)
        for infoHash in sorted(trusted):
            await verify.enqueue(conn, infoHash)
    return counts


async def storeReleaseFacts(
    conn: asyncpg.Connection,
    found: Iterable[Record],
    ownKeys: Collection[str],
    weightOf: Optional[Callable[[str], float]] = None,
) -> int:
    """
    Keep the entries of the release.hashed records a record lookup returned, with the author's
    weight from weightOf, the node's reputation cache with trust included, or the least weight
    without one, leaving out records signed by ownKeys. Kept only while release facts or the
    search cache are in use. Returns the entries that were new.
    """
    settings = await reports.featureSettings(conn)
    if not (useOn(settings, "release.bundle") or useOn(settings, "search.cache")):
        return 0
    stored = 0
    for record in found:
        if record.kind != "release.hashed" or record.author in ownKeys:
            continue
        entries = [e for e in record.body["entries"] if e["site"] in globalrecords.BUILTIN_SITES]
        if not entries:
            continue
        weight = max(0.0, min(1.0, float(weightOf(record.author)))) if weightOf else quota.KEY_MIN_WEIGHT
        rows = await conn.fetch(
            """
            INSERT INTO mesh_global_release_facts
                (record_id, info_hash, author_key, digest, site, weight, seen_at, expires_at)
            SELECT $1, h, $2, d, s, $3, se, $4
            FROM unnest($5::text[], $6::text[], $7::text[], $8::timestamp[]) AS e(h, d, s, se)
            ON CONFLICT (record_id, info_hash) DO NOTHING RETURNING 1
            """,
            record.recordId,
            record.author,
            weight,
            _utc(record.expires),
            [e["hash"].lower() for e in entries],
            [e["name"] for e in entries],
            [e["site"] for e in entries],
            [_utc(e["seen"]) if e["seen"] else None for e in entries],
        )
        stored += len(rows)
    return stored


# Release facts of one key per hash and site, the strongest, from keys that count.
_FACT_ROWS = f"""
    SELECT DISTINCT ON (f.info_hash, f.site, f.author_key) f.info_hash, f.site, f.digest, f.author_key,
           f.weight * {TRUST_SQL} AS weight
    FROM mesh_global_release_facts f LEFT JOIN mesh_global_trust t ON t.public_key = f.author_key
    WHERE f.info_hash = ANY($1::text[]) AND f.expires_at > (NOW() AT TIME ZONE 'UTC') AND f.author_key IS DISTINCT FROM $2
      AND f.weight >= {FACT_MIN_WEIGHT} AND {TRUST_SQL} >= {quota.TRUST_USE}
    ORDER BY f.info_hash, f.site, f.author_key, f.weight DESC
"""


def _agrees(weights: Dict[str, float]) -> bool:
    return len(weights) >= FACT_MIN_KEYS and sum(weights.values()) >= FACT_MIN_TOTAL


async def releaseFactKeys(
    conn: asyncpg.Connection, releases: Iterable[Tuple[Optional[str], Optional[str]]]
) -> Dict[str, int]:
    """
    Per hash, how many keys back a release by naming its hash with the digest of its own title,
    for (hash, title digest) pairs, once enough keys of some age agree. Empty while release
    facts are not in use.
    """
    settings = await reports.featureSettings(conn)
    if not useOn(settings, "release.bundle"):
        return {}
    wanted: Dict[str, Set[str]] = {}
    for infoHash, digest in releases:
        if isinstance(infoHash, str) and digest and records.isInfoHash(infoHash.lower()):
            wanted.setdefault(infoHash.lower(), set()).add(digest)
    if not wanted:
        return {}
    rows = await conn.fetch(_FACT_ROWS, sorted(wanted), settings.get("public_key"))
    byHash: Dict[str, Dict[str, float]] = {}
    for row in rows:
        if row["digest"] in wanted[row["info_hash"]]:
            keys = byHash.setdefault(row["info_hash"], {})
            keys[row["author_key"]] = max(keys.get(row["author_key"], 0.0), float(row["weight"]))
    return {h: len(keys) for h, keys in byHash.items() if _agrees(keys)}


async def corroboration(conn: asyncpg.Connection, entries: List[Dict[str, Any]]) -> Dict[str, Dict[str, float]]:
    """
    Per search entry, by record id, the keys whose release facts on the entry's site name at
    least FACT_BACKING_SHARE of its hashes, with their weights. The entry's author and this
    instance never count.
    """
    hashes = sorted({h for entry in entries for h in entry["hashes"]})
    if not hashes:
        return {}
    selfKey = await conn.fetchval("SELECT public_key FROM mesh_settings WHERE id = 1")
    named: Dict[Tuple[str, str], Dict[str, float]] = {}
    for row in await conn.fetch(_FACT_ROWS, hashes, selfKey):
        bySite = named.setdefault((row["site"], row["author_key"]), {})
        bySite[row["info_hash"]] = float(row["weight"])
    backing: Dict[str, Dict[str, float]] = {}
    for entry in entries:
        listed = set(entry["hashes"])
        keys: Dict[str, float] = {}
        for (site, key), facts in named.items():
            if site != entry["site"] or key == entry["author_key"] or not listed:
                continue
            if len(listed & set(facts)) / len(listed) >= FACT_BACKING_SHARE:
                keys[key] = max(facts[h] for h in listed & set(facts))
        backing[entry["record_id"]] = keys
    return backing


async def removeExpired(conn: asyncpg.Connection) -> None:
    for table in ("mesh_global_reports", "mesh_global_search", "mesh_global_release_facts"):
        await conn.execute(f"DELETE FROM {table} WHERE expires_at <= (NOW() AT TIME ZONE 'UTC')")


async def _queueLookups(conn: asyncpg.Connection, keys: List[str]) -> int:
    """Queue anonymous record lookups of these hashes or digests, skipping any asked within REFETCH_SECONDS."""
    keys = sorted({k.lower() for k in keys if records.isInfoHash((k or "").lower())})[:LOOKUPS_PER_CALL]
    if not keys:
        return 0
    rows = await conn.fetch(
        """
        INSERT INTO mesh_global_lookups (info_hash, mode, want, anonymous)
        SELECT h, 'rec', 0, TRUE FROM unnest($1::text[]) AS h
        WHERE NOT EXISTS (
            SELECT 1 FROM mesh_global_lookups l WHERE l.info_hash = h AND l.mode IN ('rec', 'peer')
              AND l.requested_at > (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $2)
        )
        RETURNING 1
        """,
        keys,
        float(REFETCH_SECONDS),
    )
    return len(rows)


# Reports at a torrent's key position


async def requestReports(conn: asyncpg.Connection, infoHashes: Iterable[Optional[str]]) -> int:
    """
    Ask the node to fetch the malware and dead reports held at the key positions of torrents
    about to be downloaded. Only torrents privacy allows in the global mesh are asked about, since the
    question names the hash. Returns the lookups queued.
    """
    settings = await reports.featureSettings(conn)
    if not settings.get("enabled") or not (useOn(settings, "malware") or useOn(settings, "dead")):
        return 0
    hashes = sorted({h.lower() for h in infoHashes if isinstance(h, str) and records.isInfoHash(h.lower())})
    if not hashes:
        return 0
    policy = await privacy.sharingPolicy(conn)
    allowed = await privacy.globalShareableHashes(conn, hashes, policy, globalrecords.BUILTIN_SITES)
    return await _queueLookups(conn, sorted(allowed))


# Each trusted key's reports of one kind per hash, with the key's strongest weight as stored
# times its trust now. $1 the hashes, $2 this instance's key, $3 the kind, $4 quota.TRUST_USE.
_REPORT_KEYS = f"""
    SELECT g.info_hash, g.author_key, MAX(g.weight * {TRUST_SQL}) AS weight
    FROM mesh_global_reports g LEFT JOIN mesh_global_trust t ON t.public_key = g.author_key
    WHERE g.kind = $3 AND g.info_hash = ANY($1::text[]) AND g.expires_at > (NOW() AT TIME ZONE 'UTC')
      AND g.author_key IS DISTINCT FROM $2 AND {TRUST_SQL} >= $4
    GROUP BY g.info_hash, g.author_key
"""


async def _weighty(
    conn: asyncpg.Connection,
    kind: str,
    infoHashes: List[str],
    selfKey: Optional[str],
    minWeight: float = REPORT_MIN_WEIGHT,
) -> Set[str]:
    """The hashes whose trusted reports of a kind come from keys weighing minWeight together."""
    rows = await conn.fetch(
        f"SELECT info_hash FROM ({_REPORT_KEYS}) k GROUP BY info_hash HAVING SUM(weight) >= $5",
        infoHashes,
        selfKey,
        kind,
        quota.TRUST_USE,
        minWeight,
    )
    return {r["info_hash"] for r in rows}


async def globalMalware(conn: asyncpg.Connection, infoHashes: List[str], settings: Dict[str, Any]) -> Dict[str, Any]:
    """
    Malware reports from trusted global keys per hash, with the reporters, reasons and report
    times, and weighty when the reporting keys weigh REPORT_MIN_WEIGHT together.
    """
    if not infoHashes or not useOn(settings, "malware"):
        return {}
    rows = await conn.fetch(
        f"""
        WITH keys AS ({_REPORT_KEYS}),
        counted AS (SELECT info_hash FROM keys GROUP BY info_hash HAVING SUM(weight) >= $5)
        SELECT g.info_hash, COUNT(DISTINCT g.author_key) AS reporters,
               ARRAY_AGG(DISTINCT g.reason ORDER BY g.reason) AS reasons,
               MIN(g.reported_at) AS first_reported_at, MAX(g.reported_at) AS last_reported_at,
               g.info_hash IN (SELECT info_hash FROM counted) AS weighty
        FROM mesh_global_reports g
        JOIN keys k ON k.info_hash = g.info_hash AND k.author_key = g.author_key
        WHERE g.kind = $3 AND g.expires_at > (NOW() AT TIME ZONE 'UTC')
        GROUP BY g.info_hash
        """,
        infoHashes,
        settings.get("public_key"),
        "malware",
        quota.TRUST_USE,
        REPORT_MIN_WEIGHT,
    )
    return {r["info_hash"]: dict(r) for r in rows}


async def globalDead(conn: asyncpg.Connection, infoHashes: List[str], settings: Dict[str, Any]) -> Set[str]:
    """
    The hashes at least GLOBAL_DEAD_MIN trusted global keys report dead, by each key's newest
    report, once the weights of those keys add up to REPORT_MIN_WEIGHT.
    """
    if not infoHashes or not useOn(settings, "dead"):
        return set()
    rows = await conn.fetch(
        f"""
        WITH latest AS (
            SELECT DISTINCT ON (g.info_hash, g.author_key) g.info_hash, g.author_key, g.seeders, g.reported_at,
                   g.weight * {TRUST_SQL} AS weight
            FROM mesh_global_reports g LEFT JOIN mesh_global_trust t ON t.public_key = g.author_key
            WHERE g.kind = 'dead' AND g.info_hash = ANY($1::text[]) AND g.expires_at > (NOW() AT TIME ZONE 'UTC')
              AND g.author_key IS DISTINCT FROM $2 AND {TRUST_SQL} >= $3
            ORDER BY g.info_hash, g.author_key, g.reported_at DESC
        )
        SELECT l.info_hash FROM latest l
        WHERE l.seeders = 0
          AND NOT EXISTS (
              SELECT 1 FROM releases rl
              WHERE rl.info_hash = l.info_hash
                AND (
                    rl.scrape_seeded_at > l.reported_at
                    OR EXISTS (
                        SELECT 1 FROM jsonb_each(COALESCE(rl.seed_sources, '{{}}'::jsonb)) s
                        WHERE jsonb_typeof(s.value) = 'number'
                          AND s.value::text::numeric > EXTRACT(EPOCH FROM l.reported_at)
                    )
                )
          )
        GROUP BY l.info_hash HAVING COUNT(*) >= $4 AND SUM(l.weight) >= $5
        """,
        infoHashes,
        settings.get("public_key"),
        quota.TRUST_USE,
        GLOBAL_DEAD_MIN,
        REPORT_MIN_WEIGHT,
    )
    return {r["info_hash"] for r in rows}


# Indexer status


async def storeIndexerStatus(conn: asyncpg.Connection, entries: List[Tuple[str, str, str, float, float]]) -> None:
    """Replace what connected global nodes said about the built-in sites, as (key, site, state, changed, weight)."""
    async with conn.transaction():
        await conn.execute("DELETE FROM mesh_global_indexer_status")
        if entries:
            await conn.execute(
                """
                INSERT INTO mesh_global_indexer_status (public_key, site, state, changed_at, weight, received_at)
                SELECT k, s, st, c, w, (NOW() AT TIME ZONE 'UTC') FROM unnest($1::text[], $2::text[], $3::text[], $4::timestamp[], $5::float8[])
                    AS e(k, s, st, c, w)
                ON CONFLICT DO NOTHING
                """,
                [e[0] for e in entries],
                [e[1] for e in entries],
                [e[2] for e in entries],
                [_utc(e[3]) for e in entries],
                [e[4] for e in entries],
            )


async def globalIndexerNotices(conn: asyncpg.Connection, settings: Dict[str, Any]) -> Dict[str, Dict[str, int]]:
    """Per built-in site, how many global keys of some age report it down or blocked, once enough agree."""
    if not useOn(settings, "indexer.status"):
        return {}
    rows = await conn.fetch(
        f"""
        SELECT s.site,
               COUNT(*) FILTER (WHERE s.state = 'down') AS down,
               COUNT(*) FILTER (WHERE s.state = 'blocked') AS blocked
        FROM mesh_global_indexer_status s LEFT JOIN mesh_global_trust t ON t.public_key = s.public_key
        WHERE s.weight >= $1 AND s.changed_at > (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $2)
          AND s.site = ANY($3::text[]) AND {TRUST_SQL} >= $4
        GROUP BY s.site
        """,
        NOTICE_MIN_WEIGHT,
        float(NOTICE_MAX_AGE_SECONDS),
        list(globalrecords.BUILTIN_SITES),
        quota.TRUST_USE,
    )
    notices = {}
    for row in rows:
        down = row["down"] if row["down"] >= GLOBAL_NOTICE_MIN else 0
        blocked = row["blocked"] if row["blocked"] >= GLOBAL_NOTICE_MIN else 0
        if down or blocked:
            notices[row["site"]] = {"down": down, "blocked": blocked}
    return notices


async def ownIndexerStatus(conn: asyncpg.Connection) -> List[Dict[str, Any]]:
    """
    This instance's view of the built-in sites it may tell global nodes about, as gstat items.
    Empty unless the global switch and indexer status sharing are on. Only built-in sites whose
    global sharing choice is on, never a custom indexer.
    """
    settings = await reports.featureSettings(conn)
    if not settings.get("enabled") or not settings.get("global_enabled") or not settings.get("share_indexer_status"):
        return []
    policy = await privacy.sharingPolicy(conn)
    rows = await conn.fetch("SELECT site, state, changed_at FROM mesh_indexer_state ORDER BY site")
    items = []
    for row in rows:
        site = row["site"]
        if site not in globalrecords.BUILTIN_SITES or not privacy.globalIndexerShares(
            policy, site, globalrecords.BUILTIN_SITES
        ):
            continue
        if row["state"] not in records.INDEXER_STATES:
            continue
        changed = row["changed_at"]
        items.append(
            {"site": site, "state": row["state"], "at": int(changed.replace(tzinfo=datetime.timezone.utc).timestamp())}
        )
    return items


# Search cache


def searchDigest(mediaType: str, query: str) -> Optional[str]:
    """The digest of a popular list title a global search fact carries, or None when the query normalizes to nothing."""
    from app.services.release_index import normalizeTitle

    normalized = normalizeTitle(query or "")
    if not normalized:
        return None
    return hashlib.sha256(f"{SEARCH_CONTEXT}{mediaType}\n{normalized}".encode("utf-8")).hexdigest()


async def cacheOn(conn: asyncpg.Connection) -> Dict[str, bool]:
    """Whether proactive indexing uses and shares global search facts now."""
    settings = await reports.featureSettings(conn)
    return {
        "use": bool(settings.get("enabled")) and useOn(settings, "search.cache"),
        "share": globalrecords.kindShared(settings, "search.hashed"),
    }


async def requestSearches(conn: asyncpg.Connection, digests: Iterable[Optional[str]]) -> int:
    """Ask the node to fetch the search facts held at the key positions of these popular title digests. Returns the lookups queued."""
    return await _queueLookups(conn, [d for d in digests if d])


async def searchEntries(conn: asyncpg.Connection, digest: str, sites: Iterable[str]) -> List[Dict[str, Any]]:
    """Unexpired search facts about one digest on these sites from trusted keys, newest first."""
    selfKey = await conn.fetchval("SELECT public_key FROM mesh_settings WHERE id = 1")
    rows = await conn.fetch(
        f"""
        SELECT g.record_id, g.site, g.author_key, g.searched_at, g.results, g.hashes, g.checked,
               g.weight * {TRUST_SQL} AS weight
        FROM mesh_global_search g LEFT JOIN mesh_global_trust t ON t.public_key = g.author_key
        WHERE g.digest = $1 AND g.site = ANY($2::text[]) AND g.expires_at > (NOW() AT TIME ZONE 'UTC')
          AND g.searched_at > (NOW() AT TIME ZONE 'UTC') - make_interval(days => $3)
          AND g.author_key IS DISTINCT FROM $4 AND {TRUST_SQL} >= $5
        ORDER BY g.searched_at DESC
        """,
        digest,
        sorted(set(sites)),
        CACHE_DAYS,
        selfKey,
        quota.TRUST_USE,
    )
    entries = []
    for row in rows:
        entry = dict(row)
        hashes = entry["hashes"]
        entry["hashes"] = json.loads(hashes) if isinstance(hashes, str) else list(hashes)
        entries.append(entry)
    return entries


async def cacheDecision(
    conn: asyncpg.Connection, digest: str, sites: Iterable[str], rng: Optional[random.Random] = None
) -> Dict[str, Any]:
    """
    Which of a title's built-in sites the global search facts let proactive indexing skip, which
    it searches to check them, and the entries per site. A site no trusted entry covers is
    searched as usual and is in neither set. A site whose newest entry other aged keys back with
    release facts is checked at CORROBORATED_CHECK_SHARE and listed in corroborated, and for an
    entry no one backs the release facts of a few of its hashes are fetched for later decisions.
    An entry no one backs whose author weighed less than FACT_MIN_WEIGHT never skips its site,
    which is then searched and the entry compared like a spot check.
    """
    rng = rng or random.Random()
    wanted = sorted(set(sites) & set(globalrecords.BUILTIN_SITES))
    entries = await searchEntries(conn, digest, wanted)
    bySite: Dict[str, List[Dict[str, Any]]] = {}
    for entry in entries:
        bySite.setdefault(entry["site"], []).append(entry)
    listed = sorted({h for e in entries for h in e["hashes"]})
    known = {
        r["info_hash"]
        for r in await conn.fetch("SELECT DISTINCT info_hash FROM releases WHERE info_hash = ANY($1::text[])", listed)
    }
    skip: Set[str] = set()
    check: Set[str] = set()
    corroborated: Set[str] = set()
    backing = await corroboration(conn, [siteEntries[0] for siteEntries in bySite.values()])
    unbacked: List[str] = []
    for site, siteEntries in bySite.items():
        newest = siteEntries[0]
        if _agrees(backing.get(newest["record_id"], {})):
            corroborated.add(site)
        else:
            unbacked.extend(newest["hashes"][:FACT_LOOKUPS_PER_ENTRY])
        complete = len(newest["hashes"]) >= min(newest["results"], records.SEARCHED_MAX_HASHES)
        if newest["hashes"] and complete and all(h in known for h in newest["hashes"]):
            if site not in corroborated and float(newest.get("weight") or 0.0) < FACT_MIN_WEIGHT:
                check.add(site)
                continue
            share = CORROBORATED_CHECK_SHARE if site in corroborated else SPOT_CHECK_SHARE
            if rng.random() < share:
                check.add(site)
            else:
                skip.add(site)
    if unbacked:
        await _queueLookups(conn, unbacked)
    return {"skip": skip, "check": check, "entries": bySite, "corroborated": corroborated}


def compareEntry(entryHashes: List[str], entryCount: int, ownHashes: Iterable[str], ownCount: int) -> Optional[bool]:
    """
    Whether a search fact matches what this instance's own search of the same site found. True
    passes, False fails, None when the difference could be timing and says nothing.
    """
    own = set(ownHashes)
    if ownCount > max(entryCount * HIDDEN_FACTOR, entryCount + HIDDEN_SLACK):
        return False
    if not entryHashes:
        return True if ownCount <= HIDDEN_SLACK else None
    overlap = len(set(entryHashes) & own) / len(entryHashes)
    if overlap >= PASS_OVERLAP:
        return True
    if overlap < FAIL_OVERLAP:
        return False
    return None


async def spotCheck(
    conn: asyncpg.Connection,
    entries: Dict[str, List[Dict[str, Any]]],
    collected: Dict[str, Dict[str, Any]],
) -> Dict[str, int]:
    """
    Compare every unchecked entry for a site this instance searched with its own results there,
    and record the outcome against the key that wrote it. collected maps a site to the hashes
    and the count this instance's own search found there.
    """
    outcome = {"passed": 0, "failed": 0, "undecided": 0}
    for site, siteEntries in entries.items():
        own = collected.get(site)
        if own is None:
            continue
        for entry in siteEntries:
            # Each entry counts once, however many searches compare it.
            claimed = await conn.fetchval(
                "UPDATE mesh_global_search SET checked = TRUE WHERE record_id = $1 AND NOT checked RETURNING 1",
                entry["record_id"],
            )
            if not claimed:
                continue
            verdict = compareEntry(entry["hashes"], entry["results"], own["hashes"], own["count"])
            if verdict is None:
                outcome["undecided"] += 1
                continue
            await recordCheck(conn, entry["author_key"], verdict)
            outcome["passed" if verdict else "failed"] += 1
            if not verdict:
                from app.services.mesh import membership

                await membership.logActivity(
                    conn,
                    None,
                    "system",
                    f"A global node's search fact for a popular title on {site} did not match this "
                    "instance's own search, so that node counts for less",
                    "search.hashed",
                )
    return outcome


async def publishSearch(
    conn: asyncpg.Connection, identity: Any, digest: str, collected: Dict[str, Dict[str, Any]]
) -> Dict[str, int]:
    """
    Publish what this instance's own search of a popular title found on each built-in site, as
    search.hashed, and release facts for those releases, as release.hashed. Only hashes privacy
    allows in the global mesh are listed, the ones with the most seeders first.
    """
    written = {"searches": 0, "releases": 0}
    if identity is None:
        from app.services.mesh.identity import loadIdentity

        identity = await loadIdentity(create=False, conn=conn)
    if identity is None:
        return written
    policy = await privacy.sharingPolicy(conn)
    now = int(utcNowNaive().replace(tzinfo=datetime.timezone.utc).timestamp())
    allHashes: List[str] = []
    for site, own in sorted(collected.items()):
        if site not in globalrecords.BUILTIN_SITES:
            continue
        ranked = [h for h, _s in sorted(own["seeded"], key=lambda e: -e[1])]
        allowed = await privacy.globalShareableHashes(conn, ranked, policy, globalrecords.BUILTIN_SITES)
        hashes = [h for h in dict.fromkeys(ranked) if h in allowed][: records.SEARCHED_MAX_HASHES]
        if not hashes:
            continue
        body = {
            "key": digest,
            "site": site,
            "at": now,
            "count": max(int(own["count"]), len(hashes)),
            "hashes": hashes,
        }
        written["searches"] += await globalrecords.queueOwn(conn, identity, "search.hashed", body)
        allHashes.extend(hashes)
    if allHashes:
        written["releases"] = await globalrecords.queueReleases(conn, identity, allHashes)
    return written


# Status for the settings page


async def featureStatus(conn: asyncpg.Connection) -> Dict[str, Any]:
    """Per feature, what this instance did with the global mesh, from the tables the node and the tasks fill."""
    month = utcNowNaive().strftime("%Y-%m")
    row = await conn.fetchrow(
        f"""
        SELECT
            (SELECT COUNT(*) FROM mesh_global_provide) AS provided,
            (SELECT COUNT(*) FROM mesh_global_provide WHERE announced_at IS NOT NULL) AS announced,
            (SELECT COUNT(*) FROM mesh_global_serving WHERE expires_at > (NOW() AT TIME ZONE 'UTC')) AS serving,
            (SELECT COUNT(*) FROM mesh_global_serve_limits) AS limited,
            (SELECT COUNT(*) FROM mesh_global_lookups WHERE mode = 'peer' AND done_at IS NOT NULL
               AND requested_at > (NOW() AT TIME ZONE 'UTC') - INTERVAL '1 day') AS peer_lookups,
            (SELECT COUNT(*) FROM mesh_global_lookups WHERE mode = 'rec' AND done_at IS NOT NULL
               AND requested_at > (NOW() AT TIME ZONE 'UTC') - INTERVAL '1 day') AS record_lookups,
            (SELECT COUNT(*) FROM mesh_global_intros WHERE added_at > (NOW() AT TIME ZONE 'UTC') - INTERVAL '1 day') AS peers_added,
            (SELECT COUNT(*) FROM mesh_global_intros WHERE data_at IS NOT NULL
               AND added_at > (NOW() AT TIME ZONE 'UTC') - INTERVAL '1 day') AS peers_sending,
            (SELECT COALESCE(SUM(passed), 0) FROM mesh_global_trust) AS checks_passed,
            (SELECT COALESCE(SUM(failed), 0) FROM mesh_global_trust) AS checks_failed,
            (SELECT COUNT(*) FROM mesh_global_trust t WHERE {TRUST_SQL} < {quota.TRUST_USE}) AS keys_distrusted,
            (SELECT COUNT(*) FROM mesh_global_search WHERE expires_at > (NOW() AT TIME ZONE 'UTC')) AS search_facts,
            (SELECT COUNT(*) FROM mesh_global_records WHERE own AND kind = 'search.hashed' AND expires_at > (NOW() AT TIME ZONE 'UTC'))
                AS searches_shared,
            (SELECT COUNT(*) FROM mesh_global_records WHERE own AND kind = 'release.hashed' AND expires_at > (NOW() AT TIME ZONE 'UTC'))
                AS release_records_shared,
            (SELECT COUNT(*) FROM proactive_titles WHERE month = $1 AND outcome = 'global') AS cache_hits,
            (SELECT COUNT(*) FROM mesh_global_reports WHERE kind = 'malware' AND expires_at > (NOW() AT TIME ZONE 'UTC')) AS malware_reports,
            (SELECT COUNT(*) FROM mesh_global_reports WHERE kind = 'dead' AND expires_at > (NOW() AT TIME ZONE 'UTC')) AS dead_reports,
            (SELECT COUNT(DISTINCT public_key) FROM mesh_global_indexer_status) AS status_keys,
            (SELECT COUNT(*) FROM mesh_global_release_facts WHERE expires_at > (NOW() AT TIME ZONE 'UTC')) AS release_facts,
            (SELECT COUNT(*) FROM mesh_download_holds WHERE state = 'held') AS downloads_held
        """,
        month,
    )
    return {k: int(v or 0) for k, v in dict(row).items()}
