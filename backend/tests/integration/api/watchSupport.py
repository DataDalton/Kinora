"""A small library, an account with three viewer profiles and API clients for the Watch mode tests.

Every title starts with Wtst and every genre with "Wtst ", so assertions can pick this library's
items out of rows that also hold items other tests left in the session database.
"""

from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Iterable, Optional

import httpx
import pytest

from app.services import profiles
from app.services.watch import rows as watchRows
from tests.integration.api.librarySupport import insertRow

ACTION = "Wtst Action"
DRAMA = "Wtst Drama"
HORROR = "Wtst Horror"
ROCK = "Wtst Rock"
SAGA_ID = 990001

VIEW_ALL = ["movies.view", "shows.view", "anime.view", "music.view"]
PLAY_ALL = ["movies.play", "shows.play", "anime.play", "music.play"]


def daysAgo(days: float) -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)


async def addFile(pool, mediaType, mediaId, path, days, resolution=None, hdr=False):
    return await insertRow(
        pool,
        "media_files",
        media_type=mediaType,
        media_id=mediaId,
        file_path=path,
        file_name=path.rsplit("/", 1)[-1],
        resolution=resolution,
        hdr=hdr,
        created_at=daysAgo(days),
    )


@pytest.fixture(scope="module")
async def library(pool):
    """Movies, two shows, an anime and two albums with files, ratings, genres and keywords."""
    today = date.today()
    ids = {}
    common = {"status": "downloaded", "monitored": True}
    ids["movieNew"] = await insertRow(
        pool,
        "movies",
        title="Wtst Alpha Action",
        genres=[ACTION],
        keywords=["christmas", "heist"],
        studios=["Wtst Studio"],
        directors=[{"id": 1, "name": "Wtst Director"}],
        top_cast=[{"id": 2, "name": "Wtst Actor", "character": "Hero", "profilePath": "/actor.jpg"}],
        trailer_key="wtstTrailer",
        certifications={"US": "PG", "GB": "PG"},
        release_date=datetime(1995, 5, 1),
        collection_id=SAGA_ID,
        collection_name="Wtst Saga",
        has_file=True,
        runtime=101,
        rating=8.1,
        poster_path="/new.jpg",
        backdrop_path="/newb.jpg",
        **common,
    )
    ids["movieOld"] = await insertRow(
        pool,
        "movies",
        title="Wtst Beta Action",
        genres=[ACTION],
        certifications={"US": "R"},
        release_date=datetime(1999, 5, 1),
        collection_id=SAGA_ID,
        collection_name="Wtst Saga",
        has_file=True,
        rating=6.0,
        **common,
    )
    ids["movieWanted"] = await insertRow(
        pool,
        "movies",
        title="Wtst Gamma Wanted",
        genres=[ACTION],
        certifications={"US": "PG"},
        has_file=False,
        **common,
    )
    ids["movieHorror"] = await insertRow(
        pool,
        "movies",
        title="Wtst Delta Horror",
        genres=[HORROR],
        keywords=["halloween"],
        certifications={"US": "R"},
        release_date=datetime(2005, 10, 1),
        has_file=True,
        **common,
    )
    ids["movieThird"] = await insertRow(
        pool,
        "movies",
        title="Wtst Epsilon Action",
        genres=[ACTION],
        certifications={"US": "PG"},
        release_date=datetime(1991, 1, 1),
        has_file=True,
        **common,
    )
    ids["show"] = await insertRow(
        pool,
        "shows",
        title="Wtst Show One",
        genres=[DRAMA],
        certifications={"US": "TV-PG"},
        first_air_date=datetime(2010, 1, 1),
        episode_run_time=[42],
        **common,
    )
    ids["episodes"] = []
    for number, hasFile, airDate in (
        (1, True, today - timedelta(days=30)),
        (2, True, today - timedelta(days=23)),
        (3, True, today - timedelta(days=16)),
        (4, False, today + timedelta(days=2)),
    ):
        ids["episodes"].append(
            await insertRow(
                pool,
                "episodes",
                show_id=ids["show"],
                season_number=1,
                episode_number=number,
                title=f"Wtst Episode {number}",
                has_file=hasFile,
                monitored=True,
                air_date=airDate,
                still_path=f"/still{number}.jpg",
            )
        )
    ids["showMature"] = await insertRow(
        pool, "shows", title="Wtst Show Mature", genres=[DRAMA], certifications={"US": "TV-MA"}, **common
    )
    ids["matureEpisode"] = await insertRow(
        pool, "episodes", show_id=ids["showMature"], season_number=1, episode_number=1, has_file=True, monitored=True
    )
    ids["anime"] = await insertRow(
        pool,
        "anime",
        title="Wtst Anime",
        genres=[{"name": ACTION}],
        studios=[{"name": "Wtst Animation"}],
        certifications={"US": "TV-PG"},
        is_adult=False,
        season_year=2015,
        duration=24,
        has_file=True,
        **common,
    )
    ids["animeEpisodes"] = [
        await insertRow(
            pool, "anime_episodes", anime_id=ids["anime"], episode_number=number, has_file=True, monitored=True
        )
        for number in (1, 2)
    ]
    ids["artist"] = await insertRow(pool, "artists", name="Wtst Artist", monitored=True, has_files=True)
    ids["album"] = await insertRow(
        pool,
        "albums",
        title="Wtst Album Clean",
        genres=[{"name": ROCK}],
        artist_id=ids["artist"],
        artist_name="Wtst Artist",
        release_date=datetime(2020, 1, 1),
        cover_xl="https://cdn.example/clean.jpg",
        has_file=True,
        duration=600,
        **common,
    )
    ids["tracks"] = [
        await insertRow(
            pool,
            "tracks",
            title=f"Wtst Track {number}",
            album_id=ids["album"],
            artist_name="Wtst Artist",
            track_position=number,
            disk_number=1,
            duration=300,
            has_file=True,
        )
        for number in (1, 2)
    ]
    ids["albumExplicit"] = await insertRow(
        pool,
        "albums",
        title="Wtst Album Explicit",
        genres=[{"name": ROCK}],
        artist_id=ids["artist"],
        artist_name="Wtst Artist",
        has_file=True,
        **common,
    )
    ids["explicitTrack"] = await insertRow(
        pool,
        "tracks",
        title="Wtst Explicit Track",
        album_id=ids["albumExplicit"],
        artist_name="Wtst Artist",
        explicit_lyrics=True,
        has_file=True,
    )
    files = [
        await addFile(pool, "movie", ids["movieNew"], "/wtst/new.mkv", 1, "3840x1600", True),
        await addFile(pool, "movie", ids["movieOld"], "/wtst/old.mkv", 40, "1920x1080"),
        await addFile(pool, "movie", ids["movieHorror"], "/wtst/horror.mkv", 50, "1280x720"),
        await addFile(pool, "show", ids["show"], "/wtst/show-e1.mkv", 2, "1920x1080"),
        await addFile(pool, "anime", ids["anime"], "/wtst/anime-e1.mkv", 3, "1920x1080"),
        await addFile(pool, "album", ids["album"], "/wtst/track1.flac", 4),
    ]
    profiles.clearRatingTable()
    watchRows.clearLibraryGenreCache()
    yield ids
    await pool.execute("DELETE FROM media_files WHERE id = ANY($1::int[])", files)
    await pool.execute(
        "DELETE FROM collection_items WHERE (media_type = 'movie' AND media_id = ANY($1::int[])) "
        "OR (media_type = 'show' AND media_id = ANY($2::int[])) OR (media_type = 'anime' AND media_id = $3) "
        "OR (media_type = 'album' AND media_id = ANY($4::int[]))",
        [ids[key] for key in ("movieNew", "movieOld", "movieWanted", "movieHorror", "movieThird")],
        [ids["show"], ids["showMature"]],
        ids["anime"],
        [ids["album"], ids["albumExplicit"]],
    )
    await pool.execute("DELETE FROM tracks WHERE album_id = ANY($1::int[])", [ids["album"], ids["albumExplicit"]])
    await pool.execute("DELETE FROM albums WHERE id = ANY($1::int[])", [ids["album"], ids["albumExplicit"]])
    await pool.execute("DELETE FROM artists WHERE id = $1", ids["artist"])
    await pool.execute("DELETE FROM anime_episodes WHERE anime_id = $1", ids["anime"])
    await pool.execute("DELETE FROM anime WHERE id = $1", ids["anime"])
    await pool.execute("DELETE FROM episodes WHERE show_id = ANY($1::int[])", [ids["show"], ids["showMature"]])
    await pool.execute("DELETE FROM shows WHERE id = ANY($1::int[])", [ids["show"], ids["showMature"]])
    await pool.execute(
        "DELETE FROM movies WHERE id = ANY($1::int[])",
        [ids[key] for key in ("movieNew", "movieOld", "movieWanted", "movieHorror", "movieThird")],
    )
    profiles.clearRatingTable()
    watchRows.clearLibraryGenreCache()


@pytest.fixture
async def account(pool):
    """An account with a sign-in session, its default profile, a second adult profile and a kids profile."""
    from app.core.sessions import createSession

    userId = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('watch-viewer', NULL, true) RETURNING id"
    )
    async with pool.acquire() as conn:
        sessionId = await createSession(conn, userId, "Mozilla/5.0 (Windows NT 10.0) Chrome/140.0", "127.0.0.1")
        profileId = await profiles.createDefaultProfile(conn, userId, "watch-viewer")
    otherId = await pool.fetchval(
        "INSERT INTO viewer_profiles (user_id, name) VALUES ($1, 'Other') RETURNING id", userId
    )
    kidsId = await pool.fetchval(
        "INSERT INTO viewer_profiles (user_id, name, is_kids, max_age) VALUES ($1, 'Kid', TRUE, 12) RETURNING id",
        userId,
    )
    yield {"id": userId, "sessionId": sessionId, "profileId": profileId, "otherId": otherId, "kidsId": kidsId}
    await pool.execute("DELETE FROM users WHERE id = $1", userId)


async def setProgress(pool, profileId, mediaType, mediaId, position, duration, watched=False, days=0.0):
    await pool.execute(
        """
        INSERT INTO watch_progress (profile_id, user_id, media_type, media_id, position_seconds, duration_seconds,
                                    watched, play_count, last_watched_at)
        SELECT $1, vp.user_id, $2, $3, $4, $5, $6, CASE WHEN $6 THEN 1 ELSE 0 END, $7
        FROM viewer_profiles vp WHERE vp.id = $1
        ON CONFLICT (profile_id, media_type, media_id) DO UPDATE SET
            position_seconds = EXCLUDED.position_seconds, duration_seconds = EXCLUDED.duration_seconds,
            watched = EXCLUDED.watched, last_watched_at = EXCLUDED.last_watched_at
        """,
        profileId,
        mediaType,
        mediaId,
        float(position),
        float(duration),
        watched,
        daysAgo(days),
    )


@asynccontextmanager
async def watchApi(pool, account, permissions: Iterable[str], profileId: Optional[int] = None, today=None):
    """A client signed in to the account's session, watching as profileId, on the given local date."""
    from app.api.v1.endpoints.auth import get_current_user
    from app.api.v1.endpoints.watch import WatchClock, watchClock
    from app.core.clock import utcNowNaive
    from app.core.permissions import expandPermissions
    from app.main import app
    from app.schemas.user import UserWithPermissions

    await pool.execute(
        "UPDATE user_sessions SET profile_id = $2 WHERE id = $1::uuid",
        account["sessionId"],
        profileId or account["profileId"],
    )
    now = datetime.now(timezone.utc)
    current = UserWithPermissions(
        id=account["id"],
        username="watch-viewer",
        is_active=True,
        permissions=sorted(expandPermissions(set(permissions))),
        created_at=now,
        updated_at=now,
    )
    current.sessionId = account["sessionId"]

    async def currentUser():
        return current

    app.dependency_overrides[get_current_user] = currentUser
    app.dependency_overrides[watchClock] = lambda: WatchClock(now=utcNowNaive(), today=today or date.today())
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://kinora.test/api/v1"
        ) as client:
            yield client
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(watchClock, None)


def ours(cards):
    """The cards of this library, in order, as (mediaType, title)."""
    return [(card["mediaType"], card["title"]) for card in cards if card["title"].startswith("Wtst")]
