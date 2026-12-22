"""
Moves a library item matched to the wrong title onto the right one.

candidates searches TMDB for movies and shows and AniList for anime, by title or by a pasted
IMDb, TMDB or AniList link. applyMatch replaces the item's provider ids and every detail read
from the provider, then lines a series' episodes up with the new title by season and episode
number.

The library row, its files, watch progress, tags, media profile and monitoring stay as they are,
because they belong to the row and its episodes. Every provider read finishes before the first
write, and the writes run in one transaction, so a provider that fails changes nothing. Files
keep their names, and the rename action moves them to the new title.
"""

import asyncio
import logging
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import asyncpg

from app.db.connection import oneConnection
from app.services import anime_sync, artwork, media_types, nfo, show_sync
from app.services.filename_parser import FilenameParser
from app.services.folder_selector import resolve_media_folder
from app.services.media_types import MediaType
from app.services.metadata.anilist import anilist_service
from app.services.metadata.extras import EXTRA_COLUMNS
from app.services.metadata.tmdb import tmdb_service

logger = logging.getLogger(__name__)

# Item kinds that can be matched again.
MATCHABLE = {kind.key: kind for kind in (media_types.MOVIE, media_types.SHOW, media_types.ANIME)}
MAX_CANDIDATES = 20

# Columns that describe the old title and that a provider's answer may leave out, so they are
# emptied unless the new title brings its own.
_OPTIONAL_COLUMNS = {
    "movie": ("imdb_id", "digital_release_date", "physical_release_date", "theatrical_release_date"),
    "show": ("imdb_id", "tvdb_id"),
    "anime": ("mal_id", "tmdb_id", "imdb_id"),
}

_IMDB_ID = re.compile(r"\btt\d{6,10}\b", re.IGNORECASE)
_TMDB_LINK = re.compile(r"themoviedb\.org/(movie|tv)/(\d{1,9})", re.IGNORECASE)
_ANILIST_LINK = re.compile(r"anilist\.co/anime/(\d{1,9})", re.IGNORECASE)


class MatchError(Exception):
    """A match that cannot be searched or made, with the message to show."""


class AlreadyInLibrary(MatchError):
    """The chosen title is another library item."""


@dataclass(frozen=True)
class Lookup:
    """What a typed query asks for. A provider id, an IMDb id, or a title to search."""

    externalId: Optional[int] = None
    imdbId: Optional[str] = None
    title: Optional[str] = None


def parseQuery(kind: MediaType, query: str) -> Lookup:
    """Read a pasted link or a typed title. Raises MatchError for a link that names another kind of title."""
    text = query.strip()
    tmdbLink = _TMDB_LINK.search(text)
    anilistLink = _ANILIST_LINK.search(text)
    imdbId = _IMDB_ID.search(text)
    if kind is media_types.ANIME:
        if anilistLink:
            return Lookup(externalId=int(anilistLink.group(1)))
        if tmdbLink or imdbId:
            raise MatchError("Anime details come from AniList. Search by name or paste an AniList link.")
        return Lookup(title=text)
    if anilistLink:
        raise MatchError("AniList links only work for anime. Search by name or paste an IMDb or TMDB link.")
    if tmdbLink:
        linkedKind = media_types.MOVIE if tmdbLink.group(1).lower() == "movie" else media_types.SHOW
        if linkedKind is not kind:
            raise MatchError(f"That link is for a {'movie' if linkedKind is media_types.MOVIE else 'TV show'}.")
        return Lookup(externalId=int(tmdbLink.group(2)))
    if imdbId:
        return Lookup(imdbId=imdbId.group(0).lower())
    return Lookup(title=text)


def _tmdbCandidate(kind: MediaType, entry: Dict[str, Any]) -> Dict[str, Any]:
    movie = kind is media_types.MOVIE
    released = entry.get("release_date" if movie else "first_air_date") or ""
    return {
        "externalId": entry["id"],
        "title": entry.get("title" if movie else "name"),
        "originalTitle": entry.get("original_title" if movie else "original_name"),
        "year": int(released[:4]) if released[:4].isdigit() else None,
        "overview": entry.get("overview") or None,
        "posterPath": entry.get("poster_path"),
    }


def _anilistCandidate(entry: Dict[str, Any]) -> Dict[str, Any]:
    parsed = anilist_service.parse_anime_data(entry)
    released = parsed["release_date"]
    return {
        "externalId": parsed["anilist_id"],
        "title": parsed["title"],
        "originalTitle": parsed["original_title"],
        "year": parsed["season_year"] or (released.year if released else None),
        "overview": parsed["overview"],
        "posterPath": parsed["poster_path"],
    }


async def _found(kind: MediaType, lookup: Lookup) -> List[Dict[str, Any]]:
    """The provider's titles for a lookup, best first."""
    if kind is media_types.ANIME:
        if lookup.externalId is not None:
            return [_anilistCandidate(await anilist_service.get_anime(lookup.externalId))]
        return [_anilistCandidate(entry) for entry in await anilist_service.search_anime(lookup.title)]
    movie = kind is media_types.MOVIE
    if lookup.externalId is not None:
        entries = [await (tmdb_service.get_movie if movie else tmdb_service.get_tv)(lookup.externalId)]
    elif lookup.imdbId is not None:
        entries = await tmdb_service.findByImdbId(lookup.imdbId, "movie" if movie else "tv")
    else:
        entries = await (tmdb_service.search_movie if movie else tmdb_service.search_tv)(lookup.title)
    return [_tmdbCandidate(kind, entry) for entry in entries if entry.get("id")]


async def candidates(db, kind: MediaType, itemId: int, query: str) -> List[Dict[str, Any]]:
    """
    Titles the item could be matched to. current marks the one it has now, and libraryId names
    the other library item that already holds a title. db may be the pool, so no connection is
    held while the provider answers.
    """
    lookup = parseQuery(kind, query)
    try:
        found = (await _found(kind, lookup))[:MAX_CANDIDATES]
    except Exception as error:
        logger.warning("Titles for %s %s could not be searched. %s", kind.key, itemId, error)
        if lookup.externalId is not None:
            raise MatchError("No title was found for that link.") from error
        raise MatchError("The search did not get an answer. Try again in a moment.") from error
    rows = await db.fetch(
        f"SELECT id, {kind.externalIdColumn} AS external_id FROM {kind.table} "
        f"WHERE {kind.externalIdColumn} = ANY($1::int[])",
        [entry["externalId"] for entry in found],
    )
    owners = {row["external_id"]: row["id"] for row in rows}
    return [
        {
            **entry,
            "current": owners.get(entry["externalId"]) == itemId,
            "libraryId": owner if (owner := owners.get(entry["externalId"])) != itemId else None,
        }
        for entry in found
    ]


async def suggestedQuery(db, kind: MediaType, itemId: int) -> str:
    """The title read from the name of one of the item's files, or the item's title when it has none."""
    if kind is media_types.MOVIE:
        path = await db.fetchval("SELECT file_path FROM movies WHERE id = $1", itemId)
        parse = FilenameParser().parse_movie
    else:
        path = await db.fetchval(
            f"SELECT file_path FROM {kind.episodeTable} WHERE {kind.episodeParentColumn} = $1 "
            "AND file_path IS NOT NULL ORDER BY id LIMIT 1",
            itemId,
        )
        parse = FilenameParser().parse_show
    title = parse(os.path.basename(path)).get("title") if path else None
    return title or await db.fetchval(f"SELECT title FROM {kind.table} WHERE id = $1", itemId) or ""


async def _fetchTitle(kind: MediaType, externalId: int) -> Tuple[Dict[str, Any], Any]:
    """The columns of the chosen title and, for a series, its episodes. Raises when the provider's answer is incomplete."""
    if kind is media_types.MOVIE:
        return tmdb_service.parse_movie_data(await tmdb_service.get_movie(externalId)), None
    if kind is media_types.SHOW:
        fetched = await show_sync.fetchShowSeasons(externalId)
        if fetched["listed"] and not fetched["complete"]:
            raise ValueError("TMDB left out some seasons")
        return tmdb_service.parse_tv_data(fetched["show"]), fetched
    details = await anilist_service.get_anime(externalId)
    return anilist_service.parse_anime_data(details), await anilist_service.getEpisodeSchedule(externalId)


async def _clearEpisodes(conn, kind: MediaType, itemId: int) -> None:
    """Empty what the episode rows hold of the old title, so nothing of it stays where the new one has no value."""
    if kind is media_types.SHOW:
        await conn.execute(
            "UPDATE seasons SET title = NULL, overview = NULL, poster_path = NULL, air_date = NULL WHERE show_id = $1",
            itemId,
        )
        await conn.execute(
            "UPDATE episodes SET title = NULL, overview = NULL, still_path = NULL, air_date = NULL, runtime = NULL "
            "WHERE show_id = $1",
            itemId,
        )
    elif kind is media_types.ANIME:
        await conn.execute("UPDATE anime_episodes SET title = NULL, air_date = NULL WHERE anime_id = $1", itemId)


async def applyMatch(db, kind: MediaType, itemId: int, externalId: int) -> Dict[str, Any]:
    """
    Match the item to externalId and return its new row. Raises MatchError when the title cannot
    be read, and AlreadyInLibrary when another item holds it. db may be the pool, so no
    connection is held while the provider answers.
    """
    try:
        details, episodes = await _fetchTitle(kind, externalId)
    except Exception as error:
        logger.warning("Title %s for %s %s could not be read. %s", externalId, kind.key, itemId, error)
        raise MatchError("The details of that title could not be read. Nothing was changed.") from error
    if not details.get("title") or details.get(kind.externalIdColumn) != externalId:
        raise MatchError("The details of that title could not be read. Nothing was changed.")

    # Extras missing from the answer are emptied, and an empty metadata_extras_at has the backfill job read them.
    cleared = (*_OPTIONAL_COLUMNS[kind.key], *EXTRA_COLUMNS, "metadata_extras_at", "metadata")
    values = {**dict.fromkeys(cleared), **details}
    assignments = ", ".join(f"{column} = ${index + 2}" for index, column in enumerate(values))
    try:
        async with oneConnection(db) as conn, conn.transaction():
            row = await conn.fetchrow(
                f"UPDATE {kind.table} SET {assignments}, updated_at = NOW() WHERE id = $1 RETURNING *",
                itemId,
                *values.values(),
            )
            if row is None:
                raise MatchError("That title is no longer in the library.")
            await _clearEpisodes(conn, kind, itemId)
            if kind is media_types.SHOW:
                await show_sync.syncShow(conn, itemId, episodes)
            elif kind is media_types.ANIME:
                await anime_sync.syncAnime(conn, itemId, episodes)
    except asyncpg.UniqueViolationError as error:
        raise AlreadyInLibrary(f"{details['title']} is already in the library as another item.") from error
    logger.info("Matched %s %s to %s %s", kind.key, itemId, kind.externalSource, externalId)
    return dict(row)


async def refreshFolderDetails(db, kind: MediaType, itemId: int) -> None:
    """
    Replace the artwork Kinora wrote in the item's folder at import, and its NFO file when the
    media profile writes them, so other media servers show the new title too. Never raises.
    """
    try:
        row = await db.fetchrow(f"SELECT * FROM {kind.table} WHERE id = $1", itemId)
        if row is None:
            return
        path = row["file_path"] if kind is media_types.MOVIE else None
        if kind is not media_types.MOVIE:
            path = await db.fetchval(
                f"SELECT file_path FROM {kind.episodeTable} WHERE {kind.episodeParentColumn} = $1 "
                "AND file_path IS NOT NULL ORDER BY id LIMIT 1",
                itemId,
            )
        rootPath = await db.fetchval("SELECT root_path FROM root_folders WHERE id = $1", row["root_folder_id"])
        folder = await resolve_media_folder(db, row["root_folder_id"], path)
        # Only a folder of the item's own is written to. A file loose in the root folder has none.
        if not folder or not rootPath or os.path.normpath(folder) == os.path.normpath(rootPath):
            return
        if not await asyncio.to_thread(os.path.isdir, folder):
            return
        await artwork.write_video_artwork(folder, row["poster_path"], row["backdrop_path"])
        mediaServer = await db.fetchval(
            "SELECT media_server FROM media_profiles WHERE id = $1", row["media_profile_id"]
        )
        if mediaServer == "jellyfin":
            write = nfo.write_movie_nfo if kind is media_types.MOVIE else nfo.write_tvshow_nfo
            await asyncio.to_thread(write, folder, dict(row))
    except Exception as error:
        logger.warning("The folder details of %s %s were not replaced. %s", kind.key, itemId, error)
