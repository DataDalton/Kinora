"""
The year in review of a viewer profile.

A summary is computed from the profile's play sessions in playback_history and the play
counts of watch_progress: hours watched and listened, titles finished, the top shows, movies,
genres, songs and artists, the hours of each month, and the video hours by the hour of day
and by the day of the week the sessions started at. The time of a session is how far its
position moved, never more than the session lasted.
Sessions of extras are left out.

Play history is kept for a limited time, so the summary of a year that is over is stored in
year_reviews the first time it is read, and by the daily snapshot job early in the next year.
The current year is computed on each read. A summary is private to its profile, and its
profile may share a stored summary so other users of the server can open it.
"""

from collections import defaultdict
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Set, Tuple

from app.services.library_genres import genreNamesOf

TOP_COUNT = 5
# First year a summary may be asked for.
MIN_YEAR = 2000


class ReviewError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


SESSION_SECONDS = """
    GREATEST(0, CASE
        WHEN h.ended_at IS NOT NULL THEN LEAST(
            COALESCE(h.last_position, 0) - COALESCE(h.start_position, 0),
            EXTRACT(EPOCH FROM (h.ended_at - h.started_at))
        )
        ELSE LEAST(COALESCE(h.last_position, 0) - COALESCE(h.start_position, 0), COALESCE(h.duration, 0))
    END)
"""


def yearBounds(year: int):
    return datetime(year, 1, 1), datetime(year + 1, 1, 1)


async def _sessions(conn, profileId: int, year: int) -> List[Dict[str, Any]]:
    start, end = yearBounds(year)
    rows = await conn.fetch(
        f"""
        SELECT h.media_type, h.media_id, EXTRACT(MONTH FROM h.started_at)::int AS month,
               count(*) AS plays, sum({SESSION_SECONDS})::float8 AS seconds
        FROM playback_history h
        WHERE h.profile_id = $1 AND h.started_at >= $2::timestamp AND h.started_at < $3::timestamp
          AND h.media_type <> 'extra'
        GROUP BY h.media_type, h.media_id, month
        """,
        profileId,
        start,
        end,
    )
    return [dict(row) for row in rows]


async def _timesOfDay(conn, profileId: int, year: int) -> Tuple[List[float], List[float]]:
    """Seconds of video by the hour of day and by the day of the week, Monday first, that sessions started at."""
    start, end = yearBounds(year)
    rows = await conn.fetch(
        f"""
        SELECT EXTRACT(HOUR FROM h.started_at)::int AS hour, EXTRACT(ISODOW FROM h.started_at)::int AS weekday,
               sum({SESSION_SECONDS})::float8 AS seconds
        FROM playback_history h
        WHERE h.profile_id = $1 AND h.started_at >= $2::timestamp AND h.started_at < $3::timestamp
          AND h.media_type NOT IN ('track', 'extra')
        GROUP BY hour, weekday
        """,
        profileId,
        start,
        end,
    )
    hours = [0.0] * 24
    weekdays = [0.0] * 7
    for row in rows:
        amount = float(row["seconds"] or 0)
        hours[row["hour"]] += amount
        weekdays[row["weekday"] - 1] += amount
    return hours, weekdays


async def _finished(conn, profileId: int, year: int) -> Dict[str, int]:
    start, end = yearBounds(year)
    rows = await conn.fetch(
        "SELECT media_type, count(*) AS count FROM watch_progress WHERE profile_id = $1 AND watched "
        "AND last_watched_at >= $2::timestamp AND last_watched_at < $3::timestamp GROUP BY media_type",
        profileId,
        start,
        end,
    )
    return {row["media_type"]: int(row["count"]) for row in rows}


async def _trackPlayCounts(conn, profileId: int, year: int) -> Dict[int, int]:
    """Play counts of tracks last played in the year, for years without session history."""
    start, end = yearBounds(year)
    rows = await conn.fetch(
        "SELECT media_id, play_count FROM watch_progress WHERE profile_id = $1 AND media_type = 'track' "
        "AND play_count > 0 AND last_watched_at >= $2::timestamp AND last_watched_at < $3::timestamp",
        profileId,
        start,
        end,
    )
    return {row["media_id"]: int(row["play_count"]) for row in rows}


def _top(values: Dict[Any, float], count: int = TOP_COUNT) -> List[Any]:
    return [key for key, _value in sorted(values.items(), key=lambda pair: (-pair[1], str(pair[0])))[:count]]


def _hours(seconds: float) -> float:
    return round(seconds / 3600, 1)


async def computeReview(conn, profileId: int, year: int) -> Dict[str, Any]:
    sessions = await _sessions(conn, profileId, year)
    finished = await _finished(conn, profileId, year)
    videoSeconds = 0.0
    musicSeconds = 0.0
    months = [0.0] * 12
    seconds: Dict[tuple, float] = defaultdict(float)
    plays: Dict[tuple, int] = defaultdict(int)
    for session in sessions:
        key = (session["media_type"], session["media_id"])
        amount = float(session["seconds"] or 0)
        seconds[key] += amount
        plays[key] += int(session["plays"])
        if session["media_type"] == "track":
            musicSeconds += amount
        else:
            videoSeconds += amount
            months[session["month"] - 1] += amount

    episodeIds = [mediaId for mediaType, mediaId in seconds if mediaType == "episode"]
    animeEpisodeIds = [mediaId for mediaType, mediaId in seconds if mediaType == "anime_episode"]
    seriesSeconds: Dict[tuple, float] = defaultdict(float)
    seriesEpisodes: Dict[tuple, int] = defaultdict(int)
    for table, parent, episodeType, seriesType, ids in (
        ("episodes", "show_id", "episode", "show", episodeIds),
        ("anime_episodes", "anime_id", "anime_episode", "anime", animeEpisodeIds),
    ):
        if not ids:
            continue
        for row in await conn.fetch(f"SELECT id, {parent} AS series FROM {table} WHERE id = ANY($1::int[])", ids):
            seriesSeconds[(seriesType, row["series"])] += seconds[(episodeType, row["id"])]
            seriesEpisodes[(seriesType, row["series"])] += 1

    titles: Dict[tuple, Dict[str, Any]] = {}
    genreSeconds: Dict[str, float] = defaultdict(float)
    genreNames: Dict[str, str] = {}
    titleSeconds = dict(seriesSeconds)
    for (mediaType, mediaId), amount in seconds.items():
        if mediaType == "movie":
            titleSeconds[("movie", mediaId)] = amount
    for mediaType, table in (("movie", "movies"), ("show", "shows"), ("anime", "anime")):
        ids = [mediaId for kind, mediaId in titleSeconds if kind == mediaType]
        if not ids:
            continue
        for row in await conn.fetch(
            f"SELECT id, title, poster_path, genres FROM {table} WHERE id = ANY($1::int[])", ids
        ):
            key = (mediaType, row["id"])
            titles[key] = {
                "mediaType": mediaType,
                "id": row["id"],
                "title": row["title"] or "",
                "posterPath": row["poster_path"],
            }
            for name in genreNamesOf(row["genres"]):
                genreSeconds[name.lower()] += titleSeconds[key]
                genreNames.setdefault(name.lower(), name)

    def titleEntry(key):
        entry = dict(titles[key])
        entry["hours"] = _hours(titleSeconds[key])
        if key in seriesEpisodes:
            entry["episodes"] = seriesEpisodes[key]
        return entry

    topShows = [titleEntry(key) for key in _top({k: v for k, v in seriesSeconds.items() if k in titles})]
    topMovies = [
        titleEntry(key) for key in _top({k: v for k, v in titleSeconds.items() if k[0] == "movie" and k in titles})
    ]
    totalGenre = sum(genreSeconds.values()) or 1.0
    topGenres = [
        {
            "name": genreNames[name],
            "hours": _hours(genreSeconds[name]),
            "share": round(genreSeconds[name] / totalGenre, 3),
        }
        for name in _top(genreSeconds)
    ]

    trackPlays = {mediaId: count for (mediaType, mediaId), count in plays.items() if mediaType == "track"}
    if not trackPlays:
        trackPlays = await _trackPlayCounts(conn, profileId, year)
    topSongs: List[Dict[str, Any]] = []
    topArtists: List[Dict[str, Any]] = []
    if trackPlays:
        rows = await conn.fetch(
            "SELECT t.id, t.title, t.album_id, COALESCE(t.artist_name, al.artist_name) AS artist, "
            "COALESCE(al.cover_medium, al.cover) AS cover FROM tracks t LEFT JOIN albums al ON al.id = t.album_id "
            "WHERE t.id = ANY($1::int[])",
            list(trackPlays),
        )
        tracks = {row["id"]: dict(row) for row in rows}
        for trackId in _top({key: value for key, value in trackPlays.items() if key in tracks}):
            track = tracks[trackId]
            topSongs.append(
                {
                    "id": trackId,
                    "title": track["title"] or "",
                    "artist": track["artist"],
                    "albumId": track["album_id"],
                    "coverUrl": track["cover"],
                    "plays": trackPlays[trackId],
                }
            )
        artistPlays: Dict[str, int] = defaultdict(int)
        for trackId, count in trackPlays.items():
            artist = (tracks.get(trackId) or {}).get("artist")
            if artist:
                artistPlays[artist] += count
        topArtists = [{"name": name, "plays": artistPlays[name]} for name in _top(artistPlays, 3)]

    busiest = max(range(12), key=lambda index: months[index]) if any(months) else None
    byHour, byWeekday = await _timesOfDay(conn, profileId, year)
    return {
        "year": year,
        "hoursWatched": _hours(videoSeconds),
        "hoursListened": _hours(musicSeconds),
        "moviesFinished": finished.get("movie", 0),
        "episodesFinished": finished.get("episode", 0) + finished.get("anime_episode", 0),
        "songsPlayed": sum(trackPlays.values()),
        "topShows": topShows,
        "topMovies": topMovies,
        "topGenres": topGenres,
        "topSongs": topSongs,
        "topArtists": topArtists,
        "months": [_hours(value) for value in months],
        "busiestMonth": busiest + 1 if busiest is not None else None,
        "hoursByHour": [_hours(value) for value in byHour],
        "hoursByWeekday": [_hours(value) for value in byWeekday],
        "empty": not sessions and not finished and not trackPlays,
    }


async def _stored(conn, profileId: int, year: int) -> Optional[Dict[str, Any]]:
    row = await conn.fetchrow(
        "SELECT summary, shared, computed_at FROM year_reviews WHERE profile_id = $1 AND year = $2", profileId, year
    )
    if row is None:
        return None
    summary = row["summary"]
    if isinstance(summary, str):
        import json

        summary = json.loads(summary)
    return {"summary": summary, "shared": bool(row["shared"]), "computedAt": row["computed_at"]}


async def storeReview(conn, profileId: int, year: int, summary: Dict[str, Any], shared: Optional[bool] = None) -> None:
    import json

    await conn.execute(
        """
        INSERT INTO year_reviews (profile_id, year, summary, shared, computed_at)
        VALUES ($1, $2, $3::text::jsonb, COALESCE($4, FALSE), NOW())
        ON CONFLICT (profile_id, year) DO UPDATE SET summary = EXCLUDED.summary, computed_at = NOW(),
            shared = COALESCE($4, year_reviews.shared)
        """,
        profileId,
        year,
        json.dumps(summary),
        shared,
    )


def checkYear(year: int, today: date) -> None:
    if year < MIN_YEAR or year > today.year:
        raise ReviewError(f"Pick a year from {MIN_YEAR} to {today.year}.", 404)


async def reviewFor(conn, profile: Dict[str, Any], year: int, today: date) -> Dict[str, Any]:
    """The profile's summary of a year. A year that is over is stored the first time it is read."""
    checkYear(year, today)
    stored = await _stored(conn, profile["id"], year)
    if year < today.year:
        if stored is None:
            summary = await computeReview(conn, profile["id"], year)
            await storeReview(conn, profile["id"], year, summary)
            stored = {"summary": summary, "shared": False}
        summary = stored["summary"]
    else:
        summary = await computeReview(conn, profile["id"], year)
        if stored is not None and stored["shared"]:
            await storeReview(conn, profile["id"], year, summary)
    return {
        **summary,
        "profileId": profile["id"],
        "profileName": profile.get("name"),
        "shared": bool(stored and stored["shared"]),
        "final": year < today.year,
    }


async def setShared(conn, profile: Dict[str, Any], year: int, shared: bool, today: date) -> Dict[str, Any]:
    checkYear(year, today)
    current = await reviewFor(conn, profile, year, today)
    summary = {
        key: value for key, value in current.items() if key not in ("profileId", "profileName", "shared", "final")
    }
    await storeReview(conn, profile["id"], year, summary, shared)
    return {**current, "shared": shared}


async def sharedReview(conn, profileId: int, year: int) -> Optional[Dict[str, Any]]:
    """A summary its profile shared, with the profile's name, or None."""
    stored = await _stored(conn, profileId, year)
    if stored is None or not stored["shared"]:
        return None
    name = await conn.fetchval("SELECT name FROM viewer_profiles WHERE id = $1", profileId)
    return {**stored["summary"], "profileId": profileId, "profileName": name, "shared": True, "final": True}


# Table of each media type a summary lists.
SUMMARY_TABLES = {"movie": "movies", "show": "shows", "anime": "anime", "track": "tracks"}


async def _visibleIds(conn, viewer, mediaType: str, ids: List[int]) -> Set[int]:
    """The ids the viewer may view and its profile's content filter lets through."""
    if not ids or not viewer.canView(mediaType):
        return set()
    condition, params = await viewer.contentFilter(conn, mediaType, "item", 2)
    rows = await conn.fetch(
        f"SELECT item.id FROM {SUMMARY_TABLES[mediaType]} item WHERE item.id = ANY($1::int[]) AND {condition}",
        ids,
        *params,
    )
    return {row["id"] for row in rows}


async def visibleTo(conn, viewer, summary: Dict[str, Any]) -> Dict[str, Any]:
    """
    A summary another profile shared, without the titles and songs the viewer may not see. A
    kids profile reading it gets only what its content filter allows, as anywhere else in
    Watch mode. Artists are left out when the viewer may not view music.
    """
    titles = [*summary.get("topShows", []), *summary.get("topMovies", [])]
    visible: Set[Tuple[str, int]] = set()
    for mediaType in ("movie", "show", "anime"):
        ids = [entry["id"] for entry in titles if entry.get("mediaType") == mediaType]
        visible |= {(mediaType, mediaId) for mediaId in await _visibleIds(conn, viewer, mediaType, ids)}
    songs = await _visibleIds(conn, viewer, "track", [entry["id"] for entry in summary.get("topSongs", [])])
    return {
        **summary,
        "topShows": [entry for entry in summary.get("topShows", []) if (entry["mediaType"], entry["id"]) in visible],
        "topMovies": [entry for entry in summary.get("topMovies", []) if (entry["mediaType"], entry["id"]) in visible],
        "topSongs": [entry for entry in summary.get("topSongs", []) if entry["id"] in songs],
        "topArtists": summary.get("topArtists", []) if viewer.canView("track") else [],
    }


async def availableYears(conn, profileId: int, today: date) -> List[int]:
    """Years with play history or a stored summary, newest first, always including this year."""
    rows = await conn.fetch(
        """
        SELECT DISTINCT EXTRACT(YEAR FROM started_at)::int AS year FROM playback_history WHERE profile_id = $1
        UNION SELECT year FROM year_reviews WHERE profile_id = $1
        """,
        profileId,
    )
    years = {row["year"] for row in rows if row["year"] and MIN_YEAR <= row["year"] <= today.year}
    years.add(today.year)
    return sorted(years, reverse=True)


async def snapshotPreviousYear(conn, today: date) -> int:
    """Store last year's summary of every profile that played something then and has none stored."""
    year = today.year - 1
    start, end = yearBounds(year)
    rows = await conn.fetch(
        """
        SELECT DISTINCT h.profile_id FROM playback_history h
        WHERE h.profile_id IS NOT NULL AND h.started_at >= $1::timestamp AND h.started_at < $2::timestamp
          AND NOT EXISTS (SELECT 1 FROM year_reviews r WHERE r.profile_id = h.profile_id AND r.year = $3)
        """,
        start,
        end,
        year,
    )
    stored = 0
    for row in rows:
        await storeReview(conn, row["profile_id"], year, await computeReview(conn, row["profile_id"], year))
        stored += 1
    return stored
