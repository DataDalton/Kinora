"""
The other titles a show or anime is known by, for telling its releases from another series'.

Release names use whichever title the uploader knows, such as the romaji title of an anime or a
show's name in another country. TMDB and AniList list those titles. They are stored under
alternative_titles in the item's metadata column, where release_matching.alternativeTitles
reads them, and read again once they are older than REFRESH_SECONDS.
"""

import json
import logging
import time
from typing import Any, Dict, Iterable, List, Optional

from app.services import media_types, release_matching

logger = logging.getLogger(__name__)

REFRESH_SECONDS = 60 * 24 * 3600
# Series whose titles one RSS run reads from the providers at most. The rest follow in later runs.
FETCHES_PER_RUN = 20


def metadataOf(row) -> Dict[str, Any]:
    """The metadata of a library row as a dict, empty when it has none."""
    value = row["metadata"]
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def knownTitles(row) -> List[str]:
    """Every title a library row is known by, its own first."""
    titles = [row["title"], row["original_title"], *release_matching.alternativeTitles(metadataOf(row))]
    return list(dict.fromkeys(title for title in titles if title))


def titlesDue(row) -> bool:
    """Whether a row's alternative titles were never read, or long ago."""
    metadata = metadataOf(row)
    readAt = metadata.get("alternative_titles_at")
    return "alternative_titles" not in metadata or (
        isinstance(readAt, (int, float)) and readAt < time.time() - REFRESH_SECONDS
    )


async def _fetchTitles(mediaType: str, externalId: int) -> List[str]:
    if mediaType == "show":
        from app.services.metadata.tmdb import tmdb_service

        return await tmdb_service.getTvTitles(externalId)
    from app.services.metadata.anilist import anilist_service

    return await anilist_service.getTitles(externalId)


async def ensureTitles(conn, mediaType: str, row) -> Dict[str, Any]:
    """
    The row with its alternative titles, read from the provider and stored first when they are due.
    row needs id, title, original_title, metadata and the provider's id column. A provider that
    does not answer leaves the row as it is, and the next search asks again.
    """
    row = dict(row)
    series = media_types.BY_KEY[mediaType]
    externalId = row.get(series.externalIdColumn)
    if mediaType not in ("show", "anime") or not externalId or not titlesDue(row):
        return row
    try:
        titles = await _fetchTitles(mediaType, externalId)
    except Exception as e:
        logger.warning("Could not read the other titles of %s %s. %s", mediaType, row["id"], e)
        return row
    found = {"alternative_titles": titles, "alternative_titles_at": int(time.time())}
    await conn.execute(
        f"UPDATE {series.table} SET metadata = COALESCE(metadata, '{{}}'::jsonb) || $2::jsonb WHERE id = $1",
        row["id"],
        found,
    )
    row["metadata"] = {**metadataOf(row), **found}
    return row


async def ensureTitlesOfAll(
    conn, mediaType: str, rows: Iterable, limit: Optional[int] = FETCHES_PER_RUN
) -> List[dict]:
    """The rows with their alternative titles, reading at most limit of them from the provider."""
    ready = []
    for row in rows:
        if titlesDue(row) and limit != 0:
            limit = limit - 1 if limit is not None else None
            row = await ensureTitles(conn, mediaType, row)
        ready.append(dict(row))
    return ready
