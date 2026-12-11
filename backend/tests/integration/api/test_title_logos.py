"""
Title logos are stored by the details backfill and by a metadata refresh from recorded TMDB
payloads with images, and the Watch detail returns the stored logo. No test reaches TMDB.
"""

import json
from pathlib import Path

import pytest

from tests.integration.api.librarySupport import insertRow
from tests.integration.api.watchSupport import PLAY_ALL, VIEW_ALL, account, library, watchApi
from tests.integration.apiSupport import systemAdminClient  # noqa: F401

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "metadata"
MOVIE_LOGO = "/zAyA6wq5bqeGfJ3B5fdkdtYCB8G.png"
SHOW_LOGO = "/ggFHVNu6YYI5L9pCfOacjizRGt.png"

__all__ = ["account", "library"]


def loadFixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture
def recordedTmdb(monkeypatch):
    """TMDB answers from the recorded detail payloads with their images blocks, in the US region."""
    from app.services.metadata.anilist import anilist_service
    from app.services.metadata.tmdb import tmdb_service

    movie = {**loadFixture("tmdb_movie.json"), "images": loadFixture("tmdb_movie_images.json")}
    show = {**loadFixture("tmdb_tv.json"), "images": loadFixture("tmdb_tv_images.json")}
    anime = loadFixture("anilist_anime.json")

    async def getMovie(tmdbId):
        return {**movie, "id": tmdbId}

    async def getTv(tmdbId):
        return {**show, "id": tmdbId}

    async def getAnime(anilistId):
        return {**anime, "id": anilistId}

    monkeypatch.setattr(tmdb_service, "releaseRegion", "US")
    monkeypatch.setattr(tmdb_service, "get_movie", getMovie)
    monkeypatch.setattr(tmdb_service, "get_tv", getTv)
    monkeypatch.setattr(anilist_service, "get_anime", getAnime)


async def test_backfill_stores_the_best_logo(pool, recordedTmdb):
    from app.core.cache import cacheSet
    from app.tasks import metadata_extras

    for table in metadata_extras.CANDIDATE_QUERIES:
        await pool.execute(f"UPDATE {table} SET metadata_extras_at = NOW() WHERE metadata_extras_at IS NULL")
        await cacheSet(metadata_extras.failedKey(table), [], expire=60)
    movieId = await insertRow(
        pool, "movies", title="Logo Movie", tmdb_id=94603, status="wanted", monitored=True, has_file=False
    )
    showId = await insertRow(pool, "shows", title="Logo Show", tmdb_id=94396, status="wanted", monitored=True)
    animeId = await insertRow(
        pool,
        "anime",
        title="Logo Anime",
        anilist_id=94498,
        tmdb_id=94397,
        status="wanted",
        monitored=True,
        has_file=False,
    )
    try:
        result = await metadata_extras.backfillMetadataExtras(batchSize=10, pauseSeconds=0)
        assert result["stored"] == 3
        assert await pool.fetchval("SELECT logo_path FROM movies WHERE id = $1", movieId) == MOVIE_LOGO
        assert await pool.fetchval("SELECT logo_path FROM shows WHERE id = $1", showId) == SHOW_LOGO
        assert await pool.fetchval("SELECT logo_path FROM anime WHERE id = $1", animeId) == SHOW_LOGO
    finally:
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)
        await pool.execute("DELETE FROM shows WHERE id = $1", showId)
        await pool.execute("DELETE FROM anime WHERE id = $1", animeId)


async def test_refreshing_a_movie_stores_its_logo(systemAdminClient, pool, recordedTmdb):
    movieId = await insertRow(
        pool, "movies", title="Logo Refresh", tmdb_id=93603, status="wanted", monitored=True, has_file=False
    )
    try:
        assert (await systemAdminClient.post(f"/movies/{movieId}/refresh-metadata")).status_code == 200
        assert await pool.fetchval("SELECT logo_path FROM movies WHERE id = $1", movieId) == MOVIE_LOGO
        detail = (await systemAdminClient.get(f"/movies/{movieId}")).json()
        assert detail["logoPath"] == MOVIE_LOGO
    finally:
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


async def test_watch_detail_returns_the_stored_logo(pool, library, account):
    await pool.execute("UPDATE movies SET logo_path = $2 WHERE id = $1", library["movieNew"], MOVIE_LOGO)
    async with watchApi(pool, account, VIEW_ALL + PLAY_ALL) as api:
        movie = (await api.get(f"/watch/item/movie/{library['movieNew']}")).json()
        show = (await api.get(f"/watch/item/show/{library['show']}")).json()
    assert movie["logoPath"] == MOVIE_LOGO
    assert show["logoPath"] is None
