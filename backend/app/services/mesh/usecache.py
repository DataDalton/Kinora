"""
Short lived copies of read only mesh views, such as the better-release hints and the uploader
reputation, so a settings card that polls does not recompute them on every request.

A copy is used again while no table the view names changed and it is at most MAX_SECONDS old.
Changes are read from PostgreSQL's per table counters of inserted, updated and deleted rows,
the committed ones in pg_stat_user_tables and those of the caller's own open transaction in
pg_stat_xact_user_tables, in one query for all of a view's tables. Another connection's commit
reaches the counters within a moment, and MAX_SECONDS bounds what the counters cannot see, such
as a row passing its expiry time or a change in a table the view leaves out on purpose because
it changes all the time.

Copies live in the memory of each backend process and are never shared or written anywhere.
"""

import time
from typing import Any, Awaitable, Callable, Dict, Iterable, Tuple

import asyncpg

# Seconds a copy is used at most, whatever the counters say.
MAX_SECONDS = 120.0

# Views kept at most, the oldest dropped first.
MAX_ENTRIES = 64

_COUNTERS_SQL = """
    SELECT COALESCE(SUM(n_tup_ins + n_tup_upd + n_tup_del), 0)::bigint AS changes
    FROM (
        SELECT n_tup_ins, n_tup_upd, n_tup_del FROM pg_stat_user_tables WHERE relname = ANY($1::text[])
        UNION ALL
        SELECT n_tup_ins, n_tup_upd, n_tup_del FROM pg_stat_xact_user_tables WHERE relname = ANY($1::text[])
    ) counters
"""

_copies: Dict[Tuple[Any, ...], Tuple[int, float, Any]] = {}


async def tableChanges(conn: asyncpg.Connection, tables: Iterable[str]) -> int:
    """The rows inserted, updated and deleted in these tables so far, as one number that only grows."""
    return int(await conn.fetchval(_COUNTERS_SQL, sorted(set(tables))))


async def cached(
    conn: asyncpg.Connection,
    key: Tuple[Any, ...],
    tables: Iterable[str],
    compute: Callable[[], Awaitable[Any]],
    maxSeconds: float = MAX_SECONDS,
) -> Any:
    """The view under key, from the copy while its tables are unchanged and it is young enough, else computed again."""
    tables = sorted(set(tables))
    changes = await tableChanges(conn, tables)
    entry = _copies.get(key)
    now = time.monotonic()
    if entry is not None and entry[0] == changes and now - entry[1] < maxSeconds:
        return entry[2]
    value = await compute()
    # Counted again after computing, so a change made while computing is never hidden by the copy.
    after = await tableChanges(conn, tables)
    _copies.pop(key, None)
    if after == changes:
        _copies[key] = (changes, now, value)
        while len(_copies) > MAX_ENTRIES:
            _copies.pop(next(iter(_copies)))
    return value


def clear() -> None:
    """Forget every copy."""
    _copies.clear()
