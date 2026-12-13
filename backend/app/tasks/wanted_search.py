import asyncio
import time
from app.tasks.celery_app import celery_app, runAsync
from app.tasks.jobs import recordTaskRun
from app.db import get_pool
from app.services.automation.search_engine import search_engine
from app.services import media_types, series_search
from app.services.media_profile import MediaProfile
from app.services.media_status import ACTIVE_DOWNLOAD_SQL
from app.services.search_backoff import eligibilityClause, recordSearchAttempt
from app.core.clock import utcNowIso

# Series searched per run and indexer searches per series in one run, so one long series
# cannot use the whole run while the rest wait.
SERIES_PER_RUN = 20
SEARCHES_PER_SERIES = 4


async def searchWantedEpisodes(conn, mediaType: str) -> tuple:
    """
    Search for the missing episodes of monitored shows or anime. Only monitored, aired
    episodes whose backoff has run out are searched. Series with a never searched episode
    come first, then the least recently searched. Returns searches run and downloads started.
    """
    series = media_types.BY_KEY[mediaType]
    rows = await conn.fetch(
        f"""
        SELECT s.id
        FROM {series.table} s
        INNER JOIN media_profiles mp ON mp.id = s.media_profile_id
        INNER JOIN LATERAL (
            SELECT COUNT(*) AS due_count, BOOL_OR(e.last_search_at IS NULL) AS never_searched,
                   MIN(e.last_search_at) AS oldest_search
            FROM {series.episodeTable} e
            WHERE e.{series.episodeParentColumn} = s.id AND e.monitored = TRUE AND e.has_file = FALSE
              AND {series_search.AIRED_SQL}
              AND {eligibilityClause("e", "air_date")}
        ) due ON due.due_count > 0
        WHERE s.monitored = TRUE
        ORDER BY due.never_searched DESC, due.oldest_search ASC NULLS FIRST
        LIMIT $1
        """,
        SERIES_PER_RUN,
    )
    searched = downloaded = 0
    for row in rows:
        try:
            result = await series_search.searchMissingEpisodes(
                conn, mediaType, row["id"], monitoredOnly=True, dueOnly=True, searchLimit=SEARCHES_PER_SERIES
            )
            searched += result["searched"]
            downloaded += result["downloaded"]
        except Exception as e:
            print(f"Wanted episode search error for {mediaType} {row['id']}: {e}")
    return searched, downloaded


@celery_app.task(name="app.tasks.wanted_search.search_wanted_media")
def search_wanted_media():
    """
    Search for all wanted/missing media across indexers
    Automatically selects and downloads best matches
    """
    return runAsync(async_search_wanted_media())


async def async_search_wanted_media():
    """
    Async implementation of wanted search
    """
    taskName = "wanted_search"
    startTime = time.time()
    status = "success"

    try:
        downloaded_count = 0
        searched_count = 0

        pool = await get_pool()

        async with pool.acquire() as conn:
            # Wanted movies that are due for another search under the age-based
            # backoff. Never-searched items come first, then the least recently
            # searched, so every item cycles through fairly.
            wantedMoviesWithProfiles = await conn.fetch(f"""
                SELECT m.id, m.title, m.release_date, m.media_profile_id
                FROM movies m
                INNER JOIN media_profiles mp ON m.media_profile_id = mp.id
                WHERE m.monitored = TRUE AND m.has_file = FALSE
                  AND m.status NOT IN {ACTIVE_DOWNLOAD_SQL}
                  AND {eligibilityClause("m", "release_date")}
                ORDER BY m.last_search_at ASC NULLS FIRST, m.popularity DESC NULLS LAST
                LIMIT 50
                """)

            # Batch-load the referenced profiles in one query, then look them up per movie.
            profileIds = list({m["media_profile_id"] for m in wantedMoviesWithProfiles})
            profileRows = await conn.fetch("SELECT * FROM media_profiles WHERE id = ANY($1)", profileIds)
            profiles = {r["id"]: MediaProfile.from_row(dict(r)) for r in profileRows}

            for row in wantedMoviesWithProfiles:
                movie = dict(row)
                searched_count += 1

                # Build search query
                query = movie["title"]
                if movie["release_date"]:
                    query += f" {movie['release_date'].year}"

                profile = profiles.get(movie["media_profile_id"])
                if not profile:
                    continue

                # Search and download
                searchStats = {}
                try:
                    torrent_hash = await search_engine.search_and_download(
                        query=query,
                        profile=profile,
                        tags=["kinora", f"movie-{movie['id']}"],
                        media_type="movie",
                        history_conn=conn,
                        history_media_id=movie["id"],
                        search_stats=searchStats,
                    )

                    await recordSearchAttempt(
                        conn,
                        "movies",
                        movie["id"],
                        found=bool(torrent_hash),
                        indexer_outage=searchStats.get("all_indexers_failed", False),
                    )

                    if torrent_hash:
                        # The engine records download_history (with re-addable source).
                        # Update movie status here.
                        await conn.execute(
                            """
                            UPDATE movies
                            SET status = 'downloading', updated_at = NOW()
                            WHERE id = $1
                            """,
                            movie["id"],
                        )

                        downloaded_count += 1

                except Exception as e:
                    print(f"Error searching for {query}: {e}")
                    continue

                # Pause only when live indexer queries actually ran. Items answered
                # from the local index or the short-lived search cache cost nothing.
                if searchStats.get("live_queries"):
                    await asyncio.sleep(2)

            # Shows and anime are searched one series at a time for their missing episodes.
            for episodeMediaType in ("show", "anime"):
                try:
                    episodeSearches, episodeDownloads = await searchWantedEpisodes(conn, episodeMediaType)
                    searched_count += episodeSearches
                    downloaded_count += episodeDownloads
                except Exception as e:
                    print(f"Wanted episode search error for {episodeMediaType}: {e}")

        return {
            "status": "success",
            "items_searched": searched_count,
            "items_downloaded": downloaded_count,
            "timestamp": utcNowIso(),
        }

    except Exception as e:
        status = "failed"
        print(f"Wanted search error: {e}")
        return {"status": "error", "message": str(e)}

    finally:
        await recordTaskRun(taskName, status, startTime)
