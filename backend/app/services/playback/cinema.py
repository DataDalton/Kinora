"""
Cinema mode, trailers of library titles the profile has not watched, played before a movie.

A profile sets how many trailers play, 0 for none. The trailers come from movies, shows and
anime with a stored trailer key that the profile may see and play, in random order. A movie
counts as watched once it is marked watched, a show or anime once any of its episodes has
progress. The movie about to play is never one of them.
"""

from typing import Any, Dict, List

from app.services import profiles

MAX_TRAILERS = 3
# Library of each title type, whose play permission the viewer needs.
SCOPES = {"movie": "movies", "show": "shows", "anime": "anime"}


def canSee(permissions: set, mediaType: str) -> bool:
    scope = SCOPES[mediaType]
    return "system.admin" in permissions or f"{scope}.play" in permissions or f"{scope}.manage" in permissions


async def trailersFor(conn, profile: Dict[str, Any], permissions: set, exceptMovieId: int) -> List[Dict[str, Any]]:
    """Up to the profile's cinema_trailers trailers, see the module docstring."""
    count = min(MAX_TRAILERS, int(profile.get("cinema_trailers") or 0))
    if count <= 0:
        return []
    parts = []
    params: List[Any] = [profile["id"], exceptMovieId]
    if canSee(permissions, "movie"):
        condition, extra = await profiles.profileContentFilter(conn, profile, "movie", "m", paramStart=len(params) + 1)
        params += extra
        parts.append(f"""
            SELECT 'movie' AS media_type, m.id, m.title, m.trailer_key, m.backdrop_path, m.poster_path
            FROM movies m
            WHERE m.trailer_key IS NOT NULL AND m.trailer_key <> '' AND m.has_file AND {condition}
              AND NOT EXISTS (
                  SELECT 1 FROM watch_progress wp
                  WHERE wp.profile_id = $1 AND wp.media_type = 'movie' AND wp.media_id = m.id AND wp.watched
              )
            """)
    for mediaType, table, alias, episodes, column, episodeType in (
        ("show", "shows", "s", "episodes", "show_id", "episode"),
        ("anime", "anime", "a", "anime_episodes", "anime_id", "anime_episode"),
    ):
        if not canSee(permissions, mediaType):
            continue
        condition, extra = await profiles.profileContentFilter(
            conn, profile, mediaType, alias, paramStart=len(params) + 1
        )
        params += extra
        parts.append(f"""
            SELECT '{mediaType}' AS media_type, {alias}.id, {alias}.title, {alias}.trailer_key,
                {alias}.backdrop_path, {alias}.poster_path
            FROM {table} {alias}
            WHERE {alias}.trailer_key IS NOT NULL AND {alias}.trailer_key <> '' AND {condition}
              AND EXISTS (SELECT 1 FROM {episodes} e WHERE e.{column} = {alias}.id AND e.has_file)
              AND NOT EXISTS (
                  SELECT 1 FROM watch_progress wp JOIN {episodes} e ON e.id = wp.media_id
                  WHERE wp.profile_id = $1 AND wp.media_type = '{episodeType}' AND e.{column} = {alias}.id
              )
            """)
    if not parts:
        return []
    params.append(count)
    rows = await conn.fetch(
        f"SELECT * FROM ({' UNION ALL '.join(parts)}) trailers "
        f"WHERE NOT (media_type = 'movie' AND id = $2::int) ORDER BY random() LIMIT ${len(params)}",
        *params,
    )
    return [
        {
            "mediaType": row["media_type"],
            "id": row["id"],
            "title": row["title"],
            "trailerKey": row["trailer_key"],
            "backdropPath": row["backdrop_path"],
            "posterPath": row["poster_path"],
        }
        for row in rows
    ]
