"""
The log of searches Kinora finished on each site.

Every search that reached a site and got an answer is one row with the normalized query, the
media scope (movies, shows, anime or music), the site and the result count. Searches that
failed are left out, since they say nothing about what the site lists.

Two readers use it:
- proactive indexing skips a title some search covered within its recent window
- the mesh node publishes the rows for built-in sites as search.cache records, see
  mesh.searchcache, while the mesh and that feature are on

Writes are best effort and never raise. Rows older than KEEP_DAYS are deleted every few
hundred writes.
"""

import random
from typing import Dict, Optional

from app.db import get_pool
from app.services.indexers import search_context
from app.services.release_index import normalizeTitle

# Rows are kept this long, a little past the longest window any reader looks back.
KEEP_DAYS = 8

# About one write in this many also deletes the rows past KEEP_DAYS.
CLEANUP_ONE_IN = 200

MAX_QUERY_CHARS = 500


def queryKey(query: Optional[str]) -> str:
    """The normalized form a search is logged and matched under."""
    return normalizeTitle(query or "")[:MAX_QUERY_CHARS]


def scopeOf(mediaType: Optional[str], category: Optional[str] = None) -> str:
    return search_context.scopeFor(mediaType, category)


async def record(conn, query: str, scope: str, counts: Dict[str, int]) -> int:
    """Log one search on each site that answered, with its result count. Returns the rows written."""
    key = queryKey(query)
    sites = {site[:50]: max(int(n or 0), 0) for site, n in counts.items() if site}
    if not key or not sites:
        return 0
    await conn.execute(
        "INSERT INTO search_log (query_key, scope, site, results) SELECT $1, $2, s, n "
        "FROM unnest($3::text[], $4::int[]) AS t(s, n)",
        key,
        scope,
        list(sites),
        list(sites.values()),
    )
    if random.randrange(CLEANUP_ONE_IN) == 0:
        await conn.execute("DELETE FROM search_log WHERE searched_at < NOW() - make_interval(days => $1)", KEEP_DAYS)
    return len(sites)


async def recordSearch(query: str, scope: str, counts: Dict[str, int]) -> int:
    """record with a connection of its own. Never raises."""
    try:
        pool = await get_pool()
        async with pool.acquire() as conn:
            return await record(conn, query, scope, counts)
    except Exception as e:
        print(f"Could not log the search for '{query}': {e}")
        return 0


async def searchedWithin(conn, query: str, scope: str, days: float) -> bool:
    """Whether any search of the query in the scope answered on some site within the last days."""
    return bool(
        await conn.fetchval(
            "SELECT 1 FROM search_log WHERE query_key = $1 AND scope = $2 "
            "AND searched_at > NOW() - make_interval(secs => $3) LIMIT 1",
            queryKey(query),
            scope,
            float(days) * 86400,
        )
    )
