"""
The shared search cache.

When a member finishes a search on a built-in site, it publishes a search.cache entry with a
keyed digest of the normalized query and the media scope, the site, the time and the result
count. Before Kinora searches a built-in site for a query, it looks for an entry from another
member with the same digest and site within the cache age. On a hit it skips that site and
answers from the release index instead, which already holds that member's results through
its release bundles.

Privacy:
- the digest is an HMAC keyed by a value derived from the mesh id, so a digest means nothing
  outside the mesh, the same query gives different digests in different meshes, and nobody
  without the mesh id can test a guessed title against it. The readable query never leaves
- only built-in sites that share in the mesh are published, never a custom indexer, a
  private tracker or a passkey feed, and the mesh node checks the sites again before sending
- entries are published only where release facts are shared too, since a hit is answered
  from those facts

Using the cache needs the mesh on, the use switch on, and the release facts use switch on.
Interactive searches and searches started for one item always reach the sites unless the
search_cache_manual setting lets them use the cache too.
"""

import contextlib
import contextvars
import datetime
import hashlib
import hmac
import logging
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

import asyncpg

from app.services.mesh import privacy, records, reports
from app.services.mesh.records import Record
from app.core.clock import utcNowNaive

logger = logging.getLogger("kinora.mesh")


DIGEST_CONTEXT = b"kinora-mesh-search|v1|"

# The cache age a setting may choose, in hours. Entries live no longer than their record.
DEFAULT_HOURS = 12
MIN_HOURS = 1
MAX_HOURS = records.SEARCH_MAX_AGE_DAYS * 24

# Searches read from the log per publish step, and how far back a search may still be published.
PUBLISH_ROWS = 2000
PUBLISH_MAX_AGE_HOURS = 24

# Room left in a record for the envelope around the entries, in bytes.
ENVELOPE_ROOM = 1024

_manual: contextvars.ContextVar[bool] = contextvars.ContextVar("meshSearchManual", default=False)


@contextlib.contextmanager
def manualSearch() -> Iterator[None]:
    """Mark the searches inside a block as started by a person, so they bypass the cache by default."""
    token = _manual.set(True)
    try:
        yield
    finally:
        _manual.reset(token)


def isManual() -> bool:
    return _manual.get()


def digestKey(meshUid: str) -> bytes:
    return hashlib.sha256(DIGEST_CONTEXT + meshUid.encode("utf-8")).digest()


def digest(meshUid: str, queryKey: str, scope: str) -> str:
    """The keyed digest one mesh uses for a normalized query in a media scope."""
    message = f"{scope}\n{queryKey}".encode("utf-8")
    return hmac.new(digestKey(meshUid), message, hashlib.sha256).hexdigest()


def _utc(seconds: int) -> datetime.datetime:
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).replace(tzinfo=None)


def _epoch(moment: datetime.datetime) -> int:
    return int(moment.replace(tzinfo=datetime.timezone.utc).timestamp())


async def cacheSettings(conn: asyncpg.Connection) -> Dict[str, Any]:
    row = await conn.fetchrow("SELECT search_cache_hours, search_cache_manual FROM mesh_settings WHERE id = 1")
    hours = int(row["search_cache_hours"]) if row else DEFAULT_HOURS
    return {
        "hours": min(max(hours, MIN_HOURS), MAX_HOURS),
        "manual": bool(row and row["search_cache_manual"]),
    }


async def useOn(conn: asyncpg.Connection, manual: bool = False) -> bool:
    """Whether searches use the cache now. A manual search needs search_cache_manual as well."""
    settings = await reports.featureSettings(conn)
    if not reports.featureOn(settings, "search.cache", use=True):
        return False
    if not reports.featureOn(settings, "release.bundle", use=True):
        return False
    return not manual or (await cacheSettings(conn))["manual"]


async def cachedSites(
    conn: asyncpg.Connection,
    query: str,
    scope: str,
    sites: Iterable[str],
    manual: Optional[bool] = None,
) -> Dict[str, Dict[str, Any]]:
    """
    The built-in sites among sites that another current member searched for the same query
    and scope within the cache age, with the newest time and its result count. Empty while
    the cache is not in use, so every site is searched.
    """
    from app.services.mesh import publish
    from app.services.search_log import queryKey

    wanted = sorted({s for s in sites if s in records.SEARCH_SITES})
    key = queryKey(query)
    manual = isManual() if manual is None else manual
    if not wanted or not key or not await useOn(conn, manual):
        return {}
    settings = await reports.featureSettings(conn)
    selfKey = settings.get("public_key")
    meshIds = await publish._activeMeshes(conn, selfKey)
    if not meshIds:
        return {}
    uids = await conn.fetch("SELECT id, mesh_uid FROM meshes WHERE id = ANY($1::int[])", meshIds)
    hours = (await cacheSettings(conn))["hours"]
    rows = await conn.fetch(
        """
        SELECT DISTINCT ON (f.site) f.site, f.searched_at, f.results
        FROM mesh_search_facts f
        JOIN unnest($1::int[], $2::text[]) AS d(mesh_id, digest) ON d.mesh_id = f.mesh_id AND d.digest = f.digest
        JOIN mesh_members mm ON mm.mesh_id = f.mesh_id AND mm.public_key = f.author_key AND mm.revoked_at IS NULL
        WHERE f.site = ANY($3::text[]) AND f.author_key <> $4 AND f.expires_at > (NOW() AT TIME ZONE 'UTC')
          AND f.searched_at > (NOW() AT TIME ZONE 'UTC') - make_interval(hours => $5)
        ORDER BY f.site, f.searched_at DESC
        """,
        [r["id"] for r in uids],
        [digest(r["mesh_uid"], key, scope) for r in uids],
        wanted,
        selfKey or "",
        hours,
    )
    return {r["site"]: {"searched_at": r["searched_at"], "results": r["results"]} for r in rows}


async def memberSearchedWithin(conn: asyncpg.Connection, query: str, scope: str, days: float) -> bool:
    """Whether another member published a search of the query in the scope within the last days, in any mesh."""
    from app.services.mesh import publish
    from app.services.search_log import queryKey

    settings = await reports.featureSettings(conn)
    if not settings.get("enabled"):
        return False
    meshIds = await publish._activeMeshes(conn, settings.get("public_key"))
    if not meshIds:
        return False
    uids = await conn.fetch("SELECT id, mesh_uid FROM meshes WHERE id = ANY($1::int[])", meshIds)
    key = queryKey(query)
    return bool(
        await conn.fetchval(
            """
            SELECT 1 FROM mesh_search_facts f
            JOIN unnest($1::int[], $2::text[]) AS d(mesh_id, digest) ON d.mesh_id = f.mesh_id AND d.digest = f.digest
            WHERE f.author_key <> $3 AND f.expires_at > (NOW() AT TIME ZONE 'UTC') AND f.searched_at > (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $4)
            LIMIT 1
            """,
            [r["id"] for r in uids],
            [digest(r["mesh_uid"], key, scope) for r in uids],
            settings.get("public_key") or "",
            float(days) * 86400,
        )
    )


# Publishing


def _pack(entries: List[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
    budget = records.SEARCH_MAX_BYTES - ENVELOPE_ROOM
    groups: List[List[Dict[str, Any]]] = []
    current: List[Dict[str, Any]] = []
    used = 0
    for entry in entries:
        cost = len(records.canonical(entry).encode("utf-8")) + 1
        if current and (used + cost > budget or len(current) >= records.SEARCH_MAX_ENTRIES):
            groups.append(current)
            current, used = [], 0
        current.append(entry)
        used += cost
    if current:
        groups.append(current)
    return groups


async def publishSearches(conn: asyncpg.Connection, identity: Any, delaySeconds: float = 30) -> Tuple[int, int]:
    """
    Publish the searches this instance logged on built-in sites as search.cache records, in
    each mesh that shares them and its release facts, and mark the rows done. Rows younger
    than delaySeconds wait, so the release push sends their results first. A row whose entry
    a mesh refused, at the daily limit for instance, stays unpublished and is tried again on a
    later run until it is PUBLISH_MAX_AGE_HOURS old. Returns the records and entries written.
    """
    from app.services.mesh import membership, publish

    settings = await reports.featureSettings(conn)
    selfKey = settings.get("public_key")
    if not settings.get("enabled") or identity is None or identity.publicKey != selfKey:
        return 0, 0
    rows = await conn.fetch(
        """
        SELECT id, query_key, scope, site, searched_at, results FROM search_log
        WHERE published_at IS NULL AND searched_at <= (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $1)
        ORDER BY id LIMIT $2
        """,
        float(delaySeconds),
        PUBLISH_ROWS,
    )
    if not rows:
        return 0, 0
    overrides = await reports.kindOverrides(conn)
    policy = await privacy.sharingPolicy(conn)
    cutoff = utcNowNaive() - datetime.timedelta(hours=PUBLISH_MAX_AGE_HOURS)
    written = sent = 0
    # Rows an entry that was not written came from, in any mesh.
    unsent: set = set()
    for meshId in await publish._activeMeshes(conn, selfKey):
        if not reports.shareSwitchIn(settings, overrides, "search.cache", meshId):
            continue
        if not reports.shareSwitchIn(settings, overrides, "release.bundle", meshId):
            continue
        meshUid = await conn.fetchval("SELECT mesh_uid FROM meshes WHERE id = $1", meshId)
        newest: Dict[Tuple[str, str], Dict[str, Any]] = {}
        sources: Dict[Tuple[str, str], List[int]] = {}
        for row in rows:
            site = row["site"]
            if site not in records.SEARCH_SITES or not privacy.indexerStatusShares(policy, site, meshId):
                continue
            if row["searched_at"] < cutoff or not row["query_key"]:
                continue
            entry = {
                "key": digest(meshUid, row["query_key"], row["scope"]),
                "site": site,
                "at": _epoch(row["searched_at"]),
                "count": min(max(int(row["results"]), 0), records.MAX_POLL_ITEMS),
            }
            current = newest.get((entry["key"], site))
            sources.setdefault((entry["key"], site), []).append(row["id"])
            if current is None or current["at"] <= entry["at"]:
                newest[(entry["key"], site)] = entry
        groups = _pack(sorted(newest.values(), key=lambda e: (e["at"], e["key"], e["site"])))
        for index, group in enumerate(groups):
            try:
                async with conn.transaction():
                    await membership.writeRecord(conn, identity, meshId, "search.cache", {"entries": group})
                    await membership.logActivity(
                        conn, meshId, "sent", f"Shared {len(group)} finished search(es)", "search.cache"
                    )
            except records.RecordError as e:
                logger.warning(f"Could not share finished searches in mesh {meshId}. {e}")
                for left in groups[index:]:
                    for entry in left:
                        unsent.update(sources[(entry["key"], entry["site"])])
                break
            written += 1
            sent += len(group)
    done = [r["id"] for r in rows if r["id"] not in unsent or r["searched_at"] < cutoff]
    if done:
        await conn.execute(
            "UPDATE search_log SET published_at = (NOW() AT TIME ZONE 'UTC') WHERE id = ANY($1::bigint[])", done
        )
    return written, sent


def recordSites(body: Dict[str, Any]) -> List[str]:
    return [e.get("site") for e in body.get("entries") or [] if isinstance(e, dict)]


# Receiving


async def applyRecord(conn: asyncpg.Connection, meshId: int, record: Record) -> int:
    """Store the entries of a search.cache record that membership.storeRecord accepted, inside its transaction."""
    entries = record.body["entries"]
    await conn.execute(
        """
        INSERT INTO mesh_search_facts (mesh_id, author_key, digest, site, searched_at, results, expires_at)
        SELECT $1, $2, e.k, e.s, e.at, e.n, $3
        FROM unnest($4::text[], $5::text[], $6::timestamp[], $7::int[]) AS e(k, s, at, n)
        ON CONFLICT (mesh_id, author_key, digest, site) DO UPDATE SET
            searched_at = EXCLUDED.searched_at, results = EXCLUDED.results, expires_at = EXCLUDED.expires_at
        WHERE mesh_search_facts.searched_at <= EXCLUDED.searched_at
        """,
        meshId,
        record.author,
        _utc(record.expires),
        [e["key"] for e in entries],
        [e["site"] for e in entries],
        [_utc(e["at"]) for e in entries],
        [e["count"] for e in entries],
    )
    return len(entries)


async def removeAuthor(conn: asyncpg.Connection, meshId: int, authorKey: str) -> None:
    await conn.execute("DELETE FROM mesh_search_facts WHERE mesh_id = $1 AND author_key = $2", meshId, authorKey)


async def removeExpired(conn: asyncpg.Connection) -> int:
    result = await conn.execute("DELETE FROM mesh_search_facts WHERE expires_at <= (NOW() AT TIME ZONE 'UTC')")
    return int(result.split()[-1]) if result else 0


def describe(record: Record, received: bool) -> Optional[str]:
    if record.kind != "search.cache":
        return None
    count = len(record.body.get("entries") or [])
    if received:
        return f"Received {count} finished search(es) from a member"
    return f"Shared {count} finished search(es)"
