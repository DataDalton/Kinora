"""
The Watch detail of a movie, show, anime or album.

One read of the item row, one of its episodes or tracks, one progress read for all of them and
one read of the collections it is stored in. Seasons list regular seasons in order and specials
last, the way the next episode is picked. Versions of a movie or of episodes come from one folder
listing per movie or season folder and the stored probes, and only titles with two or more files
list them.
"""

import asyncio
from typing import Any, Dict, List, Optional

from app.services import media_extras, media_files, profiles, watch_progress
from app.services.playback import versions as playbackVersions
from app.services.certifications import certificationRank
from app.services.library_genres import genreNamesOf
from app.services.watch import collections as watchCollections
from app.services.watch import media_info
from app.services.watch.cards import ALIASES, Viewer, attachCoverFrames, cardProgress, hasMediaSql
from app.services.watch.rules import TABLES, yearSql

# Cast members the detail lists at most.
MAX_CAST = 20


def certificationFor(certifications: Any, region: str) -> Optional[str]:
    """The rating shown for the release region. The region's own, then the US one, then the youngest known one."""
    if not isinstance(certifications, dict) or not certifications:
        return None
    for country in (region, profiles.FALLBACK_REGION, profiles.ANY_COUNTRY):
        rating = certifications.get(country)
        if isinstance(rating, str) and rating.strip():
            return rating.strip()
    ranked = [
        (certificationRank(country, rating), rating)
        for country, rating in certifications.items()
        if isinstance(rating, str) and rating.strip()
    ]
    known = sorted((age, rating) for age, rating in ranked if age is not None)
    if known:
        return known[0][1]
    return next((rating for _age, rating in ranked), None)


def _names(value: Any) -> List[str]:
    return genreNamesOf(value)


def _people(value: Any) -> List[Dict[str, Any]]:
    people = []
    for entry in value if isinstance(value, list) else []:
        if isinstance(entry, dict) and entry.get("name"):
            people.append(
                {
                    "id": entry.get("id"),
                    "name": entry["name"],
                    "character": entry.get("character"),
                    "profilePath": entry.get("profilePath") or entry.get("profile_path"),
                }
            )
    return people[:MAX_CAST]


def _taglineOf(row, mediaType: str) -> Optional[str]:
    """The movie's stored tagline, else one kept in the item's metadata object."""
    if mediaType == "album":
        return None
    tagline = row["tagline"] if mediaType == "movie" else None
    metadata = row["metadata"]
    if not tagline and isinstance(metadata, dict):
        tagline = metadata.get("tagline")
    return tagline.strip() or None if isinstance(tagline, str) else None


# Library scope of each detail type, for the manage permission that deleting needs.
_MANAGE_SCOPES = {"movie": "movies", "show": "shows", "anime": "anime", "album": "music"}


def itemActions(viewer: Viewer, mediaType: str) -> Dict[str, bool]:
    """
    What the viewer may do from the detail page's More menu. Kids profiles get none of these.
    canDelete needs the type's manage permission, canDownload playback.download_device and the
    play permission, canAnalyze system.settings, and canEditCollections the manage permission of the type.
    """
    if viewer.isKids:
        return {"canDelete": False, "canDownload": False, "canAnalyze": False, "canEditCollections": False}
    video = mediaType in ("movie", "show", "anime")
    return {
        "canDelete": viewer.can(f"{_MANAGE_SCOPES[mediaType]}.manage"),
        "canDownload": viewer.can("playback.download_device") and viewer.canPlay(mediaType),
        "canAnalyze": video and viewer.can("system.settings"),
        "canEditCollections": video and watchCollections.canEdit(viewer, [mediaType]),
    }


def _logoOf(row) -> Optional[str]:
    """The stored title logo, else a logo path kept in the item's metadata object."""
    if row["logo_path"]:
        return row["logo_path"]
    metadata = row["metadata"]
    if isinstance(metadata, dict):
        logo = metadata.get("logo_path") or metadata.get("logoPath")
        if isinstance(logo, str) and logo:
            return logo
    return None


async def _itemRow(conn, viewer: Viewer, mediaType: str, itemId: int):
    alias = ALIASES[mediaType]
    filterSql, filterParams = await viewer.contentFilter(conn, mediaType, alias, 2)
    extra = ""
    if mediaType == "album":
        extra = (
            f", COALESCE({alias}.artist_name, (SELECT ar.name FROM artists ar WHERE ar.id = {alias}.artist_id)) "
            f"AS artist_display, (SELECT COALESCE(ar.picture_xl, ar.picture_big) FROM artists ar "
            f"WHERE ar.id = {alias}.artist_id) AS artist_picture"
        )
    return await conn.fetchrow(
        f"SELECT {alias}.*, {yearSql(mediaType, alias)} AS item_year, {hasMediaSql(mediaType, alias)} AS has_media"
        f"{extra} FROM {TABLES[mediaType]} {alias} WHERE {alias}.id = $1 AND {filterSql}",
        itemId,
        *filterParams,
    )


def _episodeSort(episode: Dict[str, Any]):
    season = episode["seasonNumber"] or 0
    return (season == 0, season, episode["episodeNumber"] or 0, episode["id"])


async def _seasons(conn, viewer: Viewer, mediaType: str, itemId: int) -> List[Dict[str, Any]]:
    if mediaType == "show":
        rows = await conn.fetch(
            """
            SELECT e.id, e.season_number AS season, e.episode_number AS number, e.title, e.overview, e.still_path,
                   e.runtime, e.air_date, COALESCE(e.has_file, FALSE) AS has_file, se.title AS season_title,
                   e.file_path
            FROM episodes e LEFT JOIN seasons se ON se.show_id = e.show_id AND se.season_number = e.season_number
            WHERE e.show_id = $1
            """,
            itemId,
        )
        episodeType = "episode"
    else:
        rows = await conn.fetch(
            """
            SELECT e.id, COALESCE(e.season_number, 1) AS season,
                   CASE WHEN COALESCE(a.absolute_numbering, FALSE) THEN e.episode_number
                        ELSE COALESCE(e.season_episode, e.episode_number) END AS number,
                   e.title, NULL::text AS overview, NULL::text AS still_path, a.duration AS runtime, e.air_date,
                   COALESCE(e.has_file, FALSE) AS has_file, NULL::text AS season_title, e.file_path
            FROM anime_episodes e JOIN anime a ON a.id = e.anime_id WHERE e.anime_id = $1
            """,
            itemId,
        )
        episodeType = "anime_episode"
    progress = await watch_progress.progressFor(conn, viewer.profileId, [(episodeType, row["id"]) for row in rows])
    canPlay = viewer.canPlay(episodeType)
    versions = await _episodeVersions(conn, mediaType, itemId, rows) if canPlay else {}
    seasons: Dict[int, Dict[str, Any]] = {}
    for row in rows:
        number = row["season"] or 0
        season = seasons.setdefault(
            number,
            {
                "seasonNumber": number,
                "title": row["season_title"] or ("Specials" if number == 0 else f"Season {number}"),
                "episodes": [],
            },
        )
        season["episodes"].append(
            {
                "id": row["id"],
                "mediaType": episodeType,
                "seasonNumber": number,
                "episodeNumber": row["number"],
                "title": row["title"] or f"Episode {row['number']}",
                "overview": row["overview"],
                "stillPath": row["still_path"],
                "frameUrl": None,
                "runtime": row["runtime"],
                "airDate": row["air_date"].isoformat() if row["air_date"] else None,
                "progress": cardProgress(progress.get(watch_progress.itemRef(episodeType, row["id"]))),
                "playable": bool(row["has_file"]) and canPlay,
                "versions": versions.get(row["file_path"], []) if row["has_file"] else [],
            }
        )
    ordered = sorted(seasons.values(), key=lambda season: (season["seasonNumber"] == 0, season["seasonNumber"]))
    for season in ordered:
        season["episodes"].sort(key=_episodeSort)
    await attachCoverFrames(conn, viewer, [episode for season in ordered for episode in season["episodes"]])
    return ordered


async def _episodeVersions(conn, seriesType: str, seriesId: int, rows) -> Dict[str, List[Dict[str, Any]]]:
    """
    The versions of every episode with a file, by recorded path, from one folder listing per
    season folder and the stored probes. Episodes with a single file get an empty list.
    """
    recorded = [row["file_path"] for row in rows if row["has_file"] and row["file_path"]]
    if not recorded:
        return {}
    paths = await asyncio.to_thread(media_files.episodeVersionPathsMany, recorded)
    multiple = {path: found for path, found in paths.items() if len(found) > 1}
    stored = await media_files.storedVersionRows(conn, seriesType, seriesId, multiple)
    return {path: playbackVersions.describeAll(found) for path, found in stored.items()}


async def _movieVersions(conn, movieId: int) -> List[Dict[str, Any]]:
    """The versions of a movie from one folder listing and the stored probes, empty with a single file."""
    filePath = await conn.fetchval("SELECT file_path FROM movies WHERE id = $1", movieId)
    if not filePath:
        return []
    paths = await asyncio.to_thread(media_files.movieVersionPaths, filePath)
    if len(paths) < 2:
        return []
    stored = await media_files.storedVersionRows(conn, "movie", movieId, {paths[0]: paths})
    return playbackVersions.describeAll(stored.get(paths[0], []))


async def _tracks(conn, viewer: Viewer, albumId: int) -> List[Dict[str, Any]]:
    filterSql, filterParams = await viewer.contentFilter(conn, "track", "t", 2)
    rows = await conn.fetch(
        f"""
        SELECT t.id, t.title, t.track_position, t.disk_number, t.duration, t.artist_name,
               COALESCE(t.explicit, FALSE) AS explicit, COALESCE(t.has_file, FALSE) AS has_file
        FROM tracks t WHERE t.album_id = $1 AND {filterSql}
        ORDER BY t.disk_number NULLS LAST, t.track_position NULLS LAST, t.id
        """,
        albumId,
        *filterParams,
    )
    canPlay = viewer.canPlay("track")
    return [
        {
            "id": row["id"],
            "title": row["title"] or "",
            "trackNumber": row["track_position"],
            "discNumber": row["disk_number"],
            "duration": row["duration"],
            "artist": row["artist_name"],
            "explicit": bool(row["explicit"]),
            "playable": bool(row["has_file"]) and canPlay,
        }
        for row in rows
    ]


def _summaryOf(row, mediaType: str) -> Dict[str, Any]:
    isAlbum = mediaType == "album"
    return {
        "mediaType": mediaType,
        "id": row["id"],
        "title": row["title"] or "",
        "overview": None if isAlbum else row["overview"],
        "year": row["item_year"],
        "backdropPath": row["artist_picture"] if isAlbum else row["backdrop_path"],
        "posterPath": (
            (row["cover_xl"] or row["cover_big"] or row["cover_medium"] or row["cover"])
            if isAlbum
            else row["poster_path"]
        ),
        "logoPath": None if isAlbum else _logoOf(row),
    }


async def itemSummary(conn, viewer: Viewer, mediaType: str, itemId: int) -> Optional[Dict[str, Any]]:
    """The title, overview, year and images of an item, from the item row alone. Skips the episode,
    track, progress and collection reads of itemDetail, for views such as the Watch hero."""
    row = await _itemRow(conn, viewer, mediaType, itemId)
    return None if row is None else _summaryOf(row, mediaType)


async def itemDetail(conn, viewer: Viewer, mediaType: str, itemId: int) -> Optional[Dict[str, Any]]:
    """The detail of a movie, show, anime or album, or None when it is gone or the profile may not see it."""
    row = await _itemRow(conn, viewer, mediaType, itemId)
    if row is None:
        return None
    region = viewer.ruleContext.region if viewer.ruleContext else await profiles.releaseRegion(conn)
    isAlbum = mediaType == "album"
    runtime = None
    if mediaType == "movie":
        runtime = row["runtime"]
    elif mediaType == "show":
        runTimes = row["episode_run_time"] if isinstance(row["episode_run_time"], list) else []
        runtime = next((value for value in runTimes if isinstance(value, (int, float)) and value > 0), None)
    elif mediaType == "anime":
        runtime = row["duration"]
    elif row["duration"]:
        runtime = round(row["duration"] / 60)
    detail: Dict[str, Any] = {
        **_summaryOf(row, mediaType),
        "runtime": runtime,
        "genres": _names(row["genres"]),
        "keywords": [] if isAlbum else _names(row["keywords"]),
        "certification": None if isAlbum else certificationFor(row["certifications"], region),
        "rating": None if isAlbum else row["rating"],
        "trailerKey": None if isAlbum else row["trailer_key"],
        "topCast": [] if isAlbum else _people(row["top_cast"]),
        "directors": [] if isAlbum else _people(row["directors"]),
        "writers": [] if isAlbum else _people(row.get("writers")),
        "studios": ([row["label"]] if row["label"] else []) if isAlbum else _names(row["studios"]),
        "seasons": [],
        "tracks": [],
        "artist": row["artist_display"] if isAlbum else None,
        "progress": None,
        "next": None,
        # The first episode of a show or anime with nothing left to watch, for playing it again.
        "again": None,
        "collections": await watchCollections.collectionsOfItem(conn, viewer, mediaType, itemId),
        "playable": bool(row["has_media"]) and viewer.canPlay(mediaType),
        "inLibrary": True,
        "tagline": _taglineOf(row, mediaType),
        "badges": [],
        "duration": None,
        "actions": itemActions(viewer, mediaType),
        # The movie's versions when it has two or more, else empty. Episodes carry their own.
        "versions": [],
    }
    if mediaType == "movie":
        progress = await watch_progress.progressFor(conn, viewer.profileId, [("movie", itemId)])
        detail["progress"] = cardProgress(progress.get(watch_progress.itemRef("movie", itemId)))
        fileRow = await media_info.storedFileRow(conn, "movie", itemId)
        detail["badges"] = media_info.badgesOf(fileRow)
        detail["duration"] = fileRow["duration_seconds"] if fileRow else None
        if detail["playable"]:
            detail["versions"] = await _movieVersions(conn, itemId)
    elif mediaType in ("show", "anime"):
        detail["seasons"] = await _seasons(conn, viewer, mediaType, itemId)
        episodes = await watch_progress._seriesEpisodes(conn, mediaType, itemId)
        upcoming = await watch_progress.nextEpisode(conn, viewer.profileId, mediaType, itemId, episodes)
        first = watch_progress.firstEpisode(episodes)
        if upcoming is None and first is not None:
            detail["again"] = {
                "mediaType": watch_progress.SERIES_TYPES[mediaType][1],
                "id": first["id"],
                "title": " ".join(part for part in (watch_progress.episodeCode(first), first["title"]) if part),
                "resumePosition": 0.0,
            }
            fileRow = await media_info.storedFileRow(conn, detail["again"]["mediaType"], first["id"])
            detail["badges"] = media_info.badgesOf(fileRow)
            detail["duration"] = fileRow["duration_seconds"] if fileRow else None
        if upcoming is not None:
            name = upcoming.get("episodeTitle")
            detail["next"] = {
                "mediaType": upcoming["mediaType"],
                "id": upcoming["mediaId"],
                "title": f"{upcoming['title']} {name}" if name else upcoming["title"],
                "resumePosition": upcoming["resumePosition"],
            }
            fileRow = await media_info.storedFileRow(conn, upcoming["mediaType"], upcoming["mediaId"])
            detail["badges"] = media_info.badgesOf(fileRow)
            detail["duration"] = fileRow["duration_seconds"] if fileRow else None
    else:
        detail["tracks"] = await _tracks(conn, viewer, itemId)
    await _attachExtras(conn, viewer, mediaType, itemId, detail)
    return detail


async def _attachExtras(conn, viewer: Viewer, mediaType: str, itemId: int, detail: Dict[str, Any]) -> None:
    """
    Fill extras with the title's own extras and then those of each season, trailerExtraId with the
    first trailer among its own, each season's extras with that season's, and each episode's
    extras with the extras about it. Viewers who may not play the title get none.
    """
    detail["extras"] = []
    detail["trailerExtraId"] = None
    for season in detail.get("seasons") or []:
        for episode in season.get("episodes") or []:
            episode["extras"] = []
    if mediaType not in media_extras.OWNERS or not viewer.canPlay(media_extras.playTypeOf(mediaType)):
        return
    grouped = await media_extras.detailExtras(conn, viewer.user.id, mediaType, itemId)
    byEpisode = {}
    for extra in (extra for extras in grouped.values() for extra in extras):
        if extra["episodeId"] is not None:
            byEpisode.setdefault(extra["episodeId"], []).append(extra)
    for season in detail.get("seasons") or []:
        for episode in season.get("episodes") or []:
            episode["extras"] = byEpisode.get(episode["id"], [])
    own = grouped.get(None, [])
    detail["extras"] = own + [
        extra for season in sorted(number for number in grouped if number is not None) for extra in grouped[season]
    ]
    detail["trailerExtraId"] = media_extras.localTrailerId(own)
    for season in detail["seasons"]:
        season["extras"] = grouped.get(season["seasonNumber"], [])
