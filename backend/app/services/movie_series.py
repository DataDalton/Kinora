"""
Movie series, the TMDB collections the library owns a movie of.

A series is to its movies what a show is to its episodes. Owning one movie of a collection
tracks the collection, and the sync adds the collection's other movies to the library without a
file, the ones already released and the ones TMDB lists later. Whether an added movie starts
monitored is the series' monitoring choice, read by show_sync.newRowMonitored, and choosing it
sets the movies the series already has through show_sync.existingRowsRule. A movie deleted from
the library is listed in movie_series_removed by a trigger and is not added again.
"""

import logging
from datetime import date
from typing import Any, Dict, List, Optional

from app.db.repositories import MovieRepository
from app.services.metadata.tmdb import tmdb_service
from app.services.show_sync import MONITOR_FUTURE, existingRowsRule, newRowMonitored
from app.db.connection import oneConnection

logger = logging.getLogger(__name__)

# The season number newRowMonitored reads a movie under, any season that is not the specials.
REGULAR_SEASON = 1

_COLUMNS = "id, tmdb_collection_id, name, poster_path, backdrop_path, monitored, monitoring, synced_at, created_at"


async def trackSeries(conn) -> None:
    """
    Keep one movie_series row per collection the library owns a movie of. A new row takes the
    name its movies carry and starts monitored when one of those movies is, watching for future
    movies. A series whose last movie left the library is dropped with its removed list.
    """
    await conn.execute(
        """
        INSERT INTO movie_series (tmdb_collection_id, name, monitored, monitoring)
        SELECT m.collection_id, max(m.collection_name), bool_or(m.monitored), $1
        FROM movies m
        WHERE m.collection_id IS NOT NULL
        GROUP BY m.collection_id
        ON CONFLICT (tmdb_collection_id) DO NOTHING
        """,
        MONITOR_FUTURE,
    )
    gone = "NOT EXISTS (SELECT 1 FROM movies m WHERE m.collection_id = {table}.tmdb_collection_id)"
    await conn.execute(f"DELETE FROM movie_series WHERE {gone.format(table='movie_series')}")
    await conn.execute(f"DELETE FROM movie_series_removed WHERE {gone.format(table='movie_series_removed')}")


async def listSeries(conn) -> List[Dict[str, Any]]:
    """Every tracked series with how many of its movies the library lists and how many have a file."""
    rows = await conn.fetch(f"""
        SELECT {", ".join("s." + column for column in _COLUMNS.split(", "))},
               count(m.id) AS movie_count, count(m.id) FILTER (WHERE m.has_file) AS movies_with_file
        FROM movie_series s
        LEFT JOIN movies m ON m.collection_id = s.tmdb_collection_id
        GROUP BY s.id
        ORDER BY lower(s.name)
        """)
    return [dict(row) for row in rows]


async def getSeries(conn, tmdbCollectionId: int) -> Optional[Dict[str, Any]]:
    row = await conn.fetchrow(f"SELECT {_COLUMNS} FROM movie_series WHERE tmdb_collection_id = $1", tmdbCollectionId)
    return dict(row) if row else None


async def setMonitoring(
    conn, tmdbCollectionId: int, monitored: Optional[bool], monitoring: Optional[str], today: Optional[date] = None
) -> Optional[Dict[str, Any]]:
    """
    Store a series' monitoring choice and set the monitored flag of the movies it already has
    from it. Future keeps the movies released today or later and those with no date yet, and
    existing keeps the ones released before today. Returns None for a collection the library
    owns no movie of.
    """
    await trackSeries(conn)
    series = await conn.fetchrow(
        f"""
        UPDATE movie_series
        SET monitored = COALESCE($2, monitored), monitoring = COALESCE($3, monitoring), updated_at = NOW()
        WHERE tmdb_collection_id = $1
        RETURNING {_COLUMNS}
        """,
        tmdbCollectionId,
        monitored,
        monitoring,
    )
    if series is None:
        return None
    every, wanted = existingRowsRule(series["monitored"], series["monitoring"], "release_date::date")
    if every is not None:
        await conn.execute(
            "UPDATE movies SET monitored = $2, updated_at = NOW() WHERE collection_id = $1", tmdbCollectionId, every
        )
    else:
        await conn.execute(
            f"UPDATE movies SET monitored = {wanted}, updated_at = NOW() WHERE collection_id = $1",
            tmdbCollectionId,
            today or date.today(),
        )
    return dict(series)


async def syncSeries(db, tmdbCollectionId: int) -> int:
    """
    Add the movies of a series TMDB lists and the library lacks, and return how many were added.
    An added movie has no file, takes the media profile and root folder of the series' newest
    library movie, and starts monitored by the series' choice. Movies deleted from the library
    are skipped. Raises when TMDB cannot be reached, and writes nothing in that case. Every TMDB
    read happens before the writes, which run in one transaction. db is a connection or the pool,
    and with the pool no connection is held while TMDB is read.
    """
    series = await getSeries(db, tmdbCollectionId)
    sibling = await db.fetchrow(
        "SELECT media_profile_id, root_folder_id FROM movies WHERE collection_id = $1 ORDER BY created_at DESC LIMIT 1",
        tmdbCollectionId,
    )
    if series is None or sibling is None:
        return 0
    collection = await tmdb_service.get_movie_collection(tmdbCollectionId)
    partIds = [part["id"] for part in collection.get("parts") or [] if part.get("id")]
    skip = {
        row["tmdb_id"]
        for row in await db.fetch(
            "SELECT tmdb_id FROM movies WHERE tmdb_id = ANY($1::int[]) "
            "UNION SELECT tmdb_id FROM movie_series_removed WHERE tmdb_collection_id = $2",
            partIds,
            tmdbCollectionId,
        )
    }
    addedOn = series["created_at"].date()
    parts = [
        (tmdbId, tmdb_service.parse_movie_data(await tmdb_service.get_movie(tmdbId)))
        for tmdbId in partIds
        if tmdbId not in skip
    ]
    added = 0
    async with oneConnection(db) as conn, conn.transaction():
        repo = MovieRepository(conn)
        for tmdbId, parsed in parts:
            if await repo.existsByTmdbId(tmdbId):
                continue
            await repo.create(
                {
                    **parsed,
                    "status": "wanted",
                    "monitored": newRowMonitored(
                        series["monitored"], series["monitoring"], addedOn, REGULAR_SEASON, parsed.get("release_date")
                    ),
                    "media_profile_id": sibling["media_profile_id"],
                    "root_folder_id": sibling["root_folder_id"],
                    "has_file": False,
                }
            )
            added += 1
        await conn.execute(
            """
            UPDATE movie_series
            SET name = COALESCE($2, name), poster_path = $3, backdrop_path = $4, synced_at = NOW(), updated_at = NOW()
            WHERE tmdb_collection_id = $1
            """,
            tmdbCollectionId,
            collection.get("name"),
            collection.get("poster_path"),
            collection.get("backdrop_path"),
        )
    if added:
        logger.info("Movie series %s gained %d movies", collection.get("name") or tmdbCollectionId, added)
    return added


async def markSynced(conn, tmdbCollectionId: int) -> None:
    """Stamp a series as read, so one TMDB cannot answer for does not hold up the ones behind it."""
    await conn.execute("UPDATE movie_series SET synced_at = NOW() WHERE tmdb_collection_id = $1", tmdbCollectionId)


async def dueSeries(conn, batchSize: int, resyncSeconds: int) -> List[int]:
    """The collection ids of up to batchSize series due a sync, never synced ones first, then the stalest."""
    rows = await conn.fetch(
        """
        SELECT tmdb_collection_id FROM movie_series
        WHERE synced_at IS NULL OR synced_at < NOW() - $2::int * INTERVAL '1 second'
        ORDER BY synced_at NULLS FIRST, id
        LIMIT $1
        """,
        batchSize,
        resyncSeconds,
    )
    return [row["tmdb_collection_id"] for row in rows]
