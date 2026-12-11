"""A season download of an anime names the season's episodes with a file in play order, the way the
anime page's season buttons ask for it. An episode without a season number belongs to season 1."""

from app.api.v1.endpoints.offline_downloads import DownloadTarget, expandTarget
from tests.integration.api.librarySupport import insertRow


async def test_an_anime_season_names_its_episodes_with_files(pool):
    animeId = await insertRow(pool, "anime", title="Wtas Anime", status="downloaded", monitored=True, has_file=True)
    try:
        first = await insertRow(
            pool, "anime_episodes", anime_id=animeId, episode_number=1, monitored=True, has_file=True
        )
        second = await insertRow(
            pool,
            "anime_episodes",
            anime_id=animeId,
            episode_number=2,
            season_number=1,
            season_episode=2,
            monitored=True,
            has_file=True,
        )
        await insertRow(
            pool,
            "anime_episodes",
            anime_id=animeId,
            episode_number=3,
            season_number=1,
            season_episode=3,
            monitored=True,
            has_file=False,
        )
        later = await insertRow(
            pool,
            "anime_episodes",
            anime_id=animeId,
            episode_number=4,
            season_number=2,
            season_episode=1,
            monitored=True,
            has_file=True,
        )
        async with pool.acquire() as conn:
            seasonOne = await expandTarget(
                conn, DownloadTarget(kind="season", showType="anime", showId=animeId, seasonNumber=1)
            )
            seasonTwo = await expandTarget(
                conn, DownloadTarget(kind="season", showType="anime", showId=animeId, seasonNumber=2)
            )
        assert seasonOne == [("anime_episode", first), ("anime_episode", second)]
        assert seasonTwo == [("anime_episode", later)]
    finally:
        await pool.execute("DELETE FROM anime WHERE id = $1", animeId)
