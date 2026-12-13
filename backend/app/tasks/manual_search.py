"""
Per-item automated search.

Runs the profile-driven cascading search for a single media item and downloads the best
release, honoring that item's blocklist. Used when an item is added with its search on,
by the search button of a detail page, by an approved request and by "Blocklist and
search again", so none of them wait for the next scheduled search cycle. A show or anime
is searched for its missing episodes.
"""

import logging


from app.tasks.celery_app import celery_app, runAsync
from app.db import get_pool
from app.services.automation.search_engine import search_engine
from app.services.media_profile import MediaProfile
from app.services import media_types, series_search

logger = logging.getLogger(__name__)

# Video types, searched by title. Albums are searched by artist and title.
VIDEO_TYPES = ("movie", "show", "anime")


@celery_app.task(name="app.tasks.manual_search.search_media_item")
def search_media_item(media_type: str, media_id: int):
    """Search indexers for a single item and download the best allowed release."""
    return runAsync(_searchAsManual(media_type, media_id))


async def _searchAsManual(media_type: str, media_id: int):
    """A person asked for this search, so the mesh search cache is used only when its manual setting allows."""
    from app.services.mesh.searchcache import manualSearch

    with manualSearch():
        return await async_search_media_item(media_type, media_id)


def queueItemSearch(media_type: str, media_id: int) -> bool:
    """
    Queue the search for one item. Returns False when the task queue cannot be reached,
    so adding an item never fails because its search could not be queued. The scheduled
    search still finds the item.
    """
    try:
        search_media_item.delay(media_type, media_id)
        return True
    except Exception as e:
        logger.warning("Could not queue the search for %s %s. %s", media_type, media_id, e)
        return False


async def _searchSeries(conn, mediaType: str, seriesId: int):
    """
    Search a show or anime for its missing episodes. A monitored series is searched for
    its monitored episodes. An unmonitored one was asked for by hand, so every missing
    episode that has aired is searched. Returns None for a series with no episode rows yet.
    """
    table = media_types.BY_KEY[mediaType].table
    monitored = await conn.fetchval(f"SELECT monitored FROM {table} WHERE id = $1", seriesId)
    result = await series_search.searchMissingEpisodes(conn, mediaType, seriesId, monitoredOnly=bool(monitored))
    if result.get("reason") == "no_episodes":
        return None
    if result.get("reason"):
        return {"status": "skipped", **result}
    return {"status": "success", **result}


def _year_of(value):
    if not value:
        return None
    return value.year if hasattr(value, "year") else value


async def async_search_media_item(media_type: str, media_id: int):
    normalized = media_types.downloadKey(media_type)

    pool = await get_pool()
    async with pool.acquire() as conn:
        if normalized in ("show", "anime"):
            # A series whose episodes are not listed yet falls through to the title search below.
            seriesResult = await _searchSeries(conn, normalized, media_id)
            if seriesResult is not None:
                return seriesResult

        if normalized in VIDEO_TYPES:
            table = media_types.BY_KEY[normalized].table
            year_col = media_types.BY_KEY[normalized].dateColumn
            row = await conn.fetchrow(
                f"SELECT id, title, {year_col} AS year_src, media_profile_id FROM {table} WHERE id = $1",
                media_id,
            )
            if not row or not row["media_profile_id"]:
                return {"status": "skipped", "reason": "Item or profile not found"}

            profile_row = await conn.fetchrow("SELECT * FROM media_profiles WHERE id = $1", row["media_profile_id"])
            if not profile_row:
                return {"status": "skipped", "reason": "Profile not found"}
            profile = MediaProfile.from_row(dict(profile_row))

            query = row["title"]
            year = _year_of(row["year_src"])
            if normalized == "movie" and year:
                query += f" {year}"

            torrent_hash = await search_engine.search_and_download(
                query=query,
                profile=profile,
                tags=["kinora", f"{normalized}-{media_id}"],
                media_type=normalized,
                history_conn=conn,
                history_media_id=media_id,
            )
            if torrent_hash:
                await conn.execute(
                    f"UPDATE {table} SET status = 'downloading', updated_at = NOW() WHERE id = $1",
                    media_id,
                )
                return {"status": "success", "torrent_hash": torrent_hash}
            return {"status": "success", "reason": "No acceptable release found"}

        if normalized == "album":
            album = await conn.fetchrow(
                """
                SELECT a.id, a.title, a.media_profile_id,
                       ar.name AS artist_name
                FROM albums a
                LEFT JOIN artists ar ON a.artist_id = ar.id
                WHERE a.id = $1
                """,
                media_id,
            )
            if not album or not album["media_profile_id"]:
                return {"status": "skipped", "reason": "Album or profile not found"}

            profile_row = await conn.fetchrow("SELECT * FROM media_profiles WHERE id = $1", album["media_profile_id"])
            if not profile_row:
                return {"status": "skipped", "reason": "Profile not found"}
            profile = MediaProfile.from_row(dict(profile_row))

            artist_name = album["artist_name"] or ""
            query = f"{artist_name} {album['title']}".strip()

            torrent_hash = await search_engine.search_music_and_download(
                query=query,
                profile=profile,
                tags=["kinora", f"album-{media_id}"],
                history_conn=conn,
                history_media_id=media_id,
            )
            if torrent_hash:
                await conn.execute(
                    "UPDATE albums SET status = 'downloading', updated_at = NOW() WHERE id = $1",
                    media_id,
                )
                return {"status": "success", "torrent_hash": torrent_hash}
            return {"status": "success", "reason": "No acceptable release found"}

        return {"status": "skipped", "reason": f"Unsupported media type: {media_type}"}
