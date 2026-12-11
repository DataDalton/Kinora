"""
One-time import of watch history from a Jellyfin server into Kinora profiles.

An administrator enters the address of a Jellyfin server and either an API key or a Jellyfin
username and password, then maps Jellyfin users to Kinora profiles. For each mapped user the
played and resumable movies, episodes and songs are read from Jellyfin's public HTTP API a page
at a time, and every item is matched to the Kinora library. Matching tries the TMDB, TVDB and
IMDb ids from Jellyfin's provider ids first, then the file path rewritten through the path
mappings, then the title and year.

A job runs in two background steps. The preview step reads Jellyfin, matches every item and
stores the plan with matched, ambiguous and unmatched counts and samples. Nothing is written to
watch_progress until the administrator starts the import step, which writes the plan per
profile and never lowers progress Kinora already holds.

Credentials stay in the memory of the request and of the preview task that uses them. They are
never written to Dragonfly, Postgres or the log, and a Jellyfin session opened with a password
is signed out when the read ends. Job state, the plan and the report live in Dragonfly for
JOB_TTL_SECONDS. Each running step refreshes an alive key, so a step whose API process stopped
is reported as interrupted.
"""

import asyncio
import json
import logging
import re
import secrets
import time
import unicodedata
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Callable, Dict, Iterable, List, Optional, Set, Tuple

from app.services import jellyfin
from app.services.watch_progress import isCompleted

logger = logging.getLogger(__name__)

# Items requested per Jellyfin page.
PAGE_SIZE = 500
# Series ids looked up per request.
SERIES_BATCH_SIZE = 100
# Seconds each Jellyfin request may take.
REQUEST_TIMEOUT_SECONDS = 30
# Samples kept per user for each match result and for the report.
SAMPLE_LIMIT = 25
# Candidate titles listed for an ambiguous item.
CANDIDATE_LIMIT = 5
# Plan entries written per transaction.
WRITE_BATCH_SIZE = 500
# Seconds a job, its plan and its report stay readable.
JOB_TTL_SECONDS = 7 * 24 * 3600
# A running step refreshes its alive key this often, and the key lapses after ALIVE_SECONDS.
HEARTBEAT_SECONDS = 10
ALIVE_SECONDS = 60

TICKS_PER_SECOND = 10_000_000
ITEM_TYPES = {"Movie": "movie", "Episode": "episode", "Audio": "track"}
KINDS = ("movie", "episode", "track")
RESULTS = ("matched", "ambiguous", "unmatched")

STATUS_PREVIEWING = "previewing"
STATUS_READY = "ready"
STATUS_IMPORTING = "importing"
STATUS_DONE = "done"
STATUS_FAILED = "failed"
STATUS_INTERRUPTED = "interrupted"
RUNNING_STATUSES = {STATUS_PREVIEWING, STATUS_IMPORTING}
FINISHED_STATUSES = {STATUS_DONE, STATUS_FAILED, STATUS_INTERRUPTED}

JOB_KEY_PREFIX = "jellyfinimport:job:"
PLAN_KEY_PREFIX = "jellyfinimport:plan:"
ALIVE_KEY_PREFIX = "jellyfinimport:alive:"
LATEST_KEY = "jellyfinimport:latest"
# Held by the one step that runs, set only when absent, so two steps never start at once. It
# lapses with the alive key of its step.
RUN_KEY = "jellyfinimport:running"

_CLIENT_HEADER = 'MediaBrowser Client="Kinora", Device="Kinora", DeviceId="kinora-history-import", Version="1.0.0"'

# Tasks of running steps, held so the event loop does not drop them.
_runningTasks: Set[asyncio.Task] = set()


class JellyfinImportError(Exception):
    """A failure shown to the administrator. The message never holds a credential."""


class JobBusyError(Exception):
    """Another import job is still running."""


class CacheUnavailableError(JellyfinImportError):
    """Dragonfly cannot be reached, so a job cannot be read, started or kept."""


@dataclass(repr=False)
class Credentials:
    """What the administrator typed. The repr leaves the secrets out of tracebacks."""

    url: str
    apiKey: str = ""
    username: str = ""
    password: str = ""

    def __repr__(self) -> str:
        return f"Credentials(url={self.url!r})"


@dataclass
class JellyfinConnection:
    baseUrl: str
    token: str = field(repr=False)
    serverName: Optional[str] = None
    version: Optional[str] = None
    # The Jellyfin user a password sign-in opened a session for. None with an API key.
    signedInUser: Optional[Dict[str, Any]] = None


# Jellyfin HTTP API


def normalizeUrl(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if not url.lower().startswith(("http://", "https://")):
        raise JellyfinImportError("The server address must start with http:// or https://")
    return url


def _headers(token: Optional[str] = None) -> Dict[str, str]:
    header = _CLIENT_HEADER + (f', Token="{token}"' if token else "")
    return {"Authorization": header, "Accept": "application/json"}


async def _send(
    method: str,
    url: str,
    token: Optional[str] = None,
    params: Optional[Dict[str, Any]] = None,
    body: Optional[Dict[str, Any]] = None,
    refusedMessage: str = "Jellyfin refused the API key",
):
    """One Jellyfin call. Errors name the path and status only, never a header or body."""
    from app.core.http_client import http_request

    kwargs: Dict[str, Any] = {"headers": _headers(token), "timeout": REQUEST_TIMEOUT_SECONDS}
    if params is not None:
        kwargs["params"] = params
    if body is not None:
        kwargs["json"] = body
    path = url.split("?", 1)[0]
    try:
        response = await http_request(method, url, **kwargs)
    except Exception as error:
        raise JellyfinImportError(f"Could not reach Jellyfin at {path}. {type(error).__name__}")
    if response.status_code in (401, 403):
        raise JellyfinImportError(refusedMessage)
    if response.status_code == 404:
        raise JellyfinImportError(f"Jellyfin has no {path}. Check the server address.")
    if response.status_code >= 400:
        raise JellyfinImportError(f"Jellyfin answered HTTP {response.status_code} to {path}")
    return response


def _json(response) -> Any:
    try:
        return response.json() if response.content else None
    except Exception:
        raise JellyfinImportError("Jellyfin sent a response that is not JSON. Check the server address.")


async def openConnection(credentials: Credentials) -> JellyfinConnection:
    """Check the server and sign in. A password sign-in opens a Jellyfin session that closeConnection ends."""
    baseUrl = normalizeUrl(credentials.url)
    info = _json(await _send("GET", f"{baseUrl}/System/Info/Public")) or {}
    if not isinstance(info, dict) or not info.get("Id"):
        raise JellyfinImportError("The server did not answer like a Jellyfin server. Check the server address.")
    connection = JellyfinConnection(baseUrl, "", info.get("ServerName"), info.get("Version"))
    if credentials.apiKey.strip():
        connection.token = credentials.apiKey.strip()
        return connection
    if not credentials.username.strip():
        raise JellyfinImportError("Enter an API key, or a Jellyfin username and password")
    signedIn = _json(
        await _send(
            "POST",
            f"{baseUrl}/Users/AuthenticateByName",
            body={"Username": credentials.username.strip(), "Pw": credentials.password},
            refusedMessage="Jellyfin refused the username or password",
        )
    )
    if not isinstance(signedIn, dict) or not signedIn.get("AccessToken"):
        raise JellyfinImportError("Jellyfin did not return a session for that sign-in")
    connection.token = signedIn["AccessToken"]
    connection.signedInUser = signedIn.get("User") or {}
    return connection


async def closeConnection(connection: JellyfinConnection) -> None:
    """End the session a password sign-in opened. An API key has no session to end."""
    if connection.signedInUser is None or not connection.token:
        return
    try:
        await _send("POST", f"{connection.baseUrl}/Sessions/Logout", connection.token)
    except JellyfinImportError as error:
        logger.info("Could not sign out of Jellyfin after the history read. %s", error)


@asynccontextmanager
async def connect(credentials: Credentials) -> AsyncIterator[JellyfinConnection]:
    connection = await openConnection(credentials)
    try:
        yield connection
    finally:
        await closeConnection(connection)


def _userSummary(user: Dict[str, Any]) -> Dict[str, Any]:
    policy = user.get("Policy") or {}
    return {
        "id": user.get("Id"),
        "name": user.get("Name") or "",
        "isAdmin": bool(policy.get("IsAdministrator")),
        "isDisabled": bool(policy.get("IsDisabled")),
        "lastActivityDate": user.get("LastActivityDate"),
    }


async def listUsers(connection: JellyfinConnection) -> List[Dict[str, Any]]:
    """Jellyfin users the credentials can read. A non-administrator sign-in sees only itself."""
    signedIn = connection.signedInUser
    if signedIn is not None and not (signedIn.get("Policy") or {}).get("IsAdministrator"):
        return [_userSummary(signedIn)]
    users = _json(await _send("GET", f"{connection.baseUrl}/Users", connection.token)) or []
    return [_userSummary(user) for user in users if isinstance(user, dict) and user.get("Id")]


async def _pagedItems(
    connection: JellyfinConnection, params: Dict[str, Any], onPage: Optional[Callable[[int], Any]] = None
) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    start = 0
    while True:
        page = _json(
            await _send(
                "GET",
                f"{connection.baseUrl}/Items",
                connection.token,
                params={**params, "StartIndex": start, "Limit": PAGE_SIZE},
            )
        )
        pageItems = (page or {}).get("Items") or []
        items.extend(item for item in pageItems if isinstance(item, dict))
        start += len(pageItems)
        if onPage is not None:
            await onPage(len(items))
        total = (page or {}).get("TotalRecordCount")
        if not pageItems or len(pageItems) < PAGE_SIZE or (isinstance(total, int) and start >= total):
            return items


async def fetchHistory(
    connection: JellyfinConnection, userId: str, onPage: Optional[Callable[[int], Any]] = None
) -> List[Dict[str, Any]]:
    """The played and the resumable movies, episodes and songs of one Jellyfin user, each item once."""
    byId: Dict[str, Dict[str, Any]] = {}
    for itemFilter in ("IsPlayed", "IsResumable"):
        params = {
            "userId": userId,
            "Recursive": "true",
            "IncludeItemTypes": "Movie,Episode,Audio",
            "Filters": itemFilter,
            "Fields": "ProviderIds,Path",
            "EnableImages": "false",
            "EnableTotalRecordCount": "true",
            "SortBy": "SortName",
        }
        for item in await _pagedItems(connection, params, onPage):
            if item.get("Id"):
                byId[item["Id"]] = item
    return list(byId.values())


async def fetchSeries(connection: JellyfinConnection, userId: str, seriesIds: Iterable[str]) -> Dict[str, Dict]:
    """Series items by id, with their provider ids and paths."""
    wanted = sorted({seriesId for seriesId in seriesIds if seriesId})
    found: Dict[str, Dict[str, Any]] = {}
    for start in range(0, len(wanted), SERIES_BATCH_SIZE):
        batch = wanted[start : start + SERIES_BATCH_SIZE]
        page = _json(
            await _send(
                "GET",
                f"{connection.baseUrl}/Items",
                connection.token,
                params={
                    "userId": userId,
                    "Ids": ",".join(batch),
                    "Fields": "ProviderIds,Path",
                    "EnableImages": "false",
                },
            )
        )
        for item in (page or {}).get("Items") or []:
            if isinstance(item, dict) and item.get("Id"):
                found[item["Id"]] = item
    return found


# Source items


def _seconds(ticks: Any) -> Optional[float]:
    try:
        value = float(ticks)
    except TypeError, ValueError:
        return None
    return value / TICKS_PER_SECOND if value > 0 else None


def parseJellyfinDate(value: Any) -> Optional[float]:
    """Epoch seconds of a Jellyfin date such as 2026-11-26T05:17:24.9457314Z, or None."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    # Jellyfin writes seven fractional digits. Six are kept.
    text = re.sub(r"(\.\d{6})\d+", r"\1", text)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    if parsed.year < 1971:
        return None
    return parsed.timestamp()


def _providerIds(item: Optional[Dict[str, Any]]) -> Dict[str, str]:
    ids = (item or {}).get("ProviderIds") or {}
    result = {}
    for key, value in ids.items():
        if value not in (None, "") and str(key).lower() in ("tmdb", "imdb", "tvdb"):
            result[str(key).lower()] = str(value).strip()
    return result


def _intOrNone(value: Any) -> Optional[int]:
    try:
        return int(value) if value not in (None, "") else None
    except TypeError, ValueError:
        return None


def sourceItem(item: Dict[str, Any], seriesById: Dict[str, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The fields matching and writing need from one Jellyfin item, or None for another item type."""
    kind = ITEM_TYPES.get(item.get("Type"))
    if kind is None:
        return None
    userData = item.get("UserData") or {}
    series = seriesById.get(item.get("SeriesId") or "") or {}
    artists = item.get("Artists") or []
    return {
        "id": item.get("Id"),
        "kind": kind,
        "name": item.get("Name") or "",
        "year": _intOrNone(item.get("ProductionYear")),
        "path": item.get("Path"),
        "ids": _providerIds(item),
        "seriesName": item.get("SeriesName") or series.get("Name"),
        "seriesYear": _intOrNone(series.get("ProductionYear")),
        "seriesIds": _providerIds(series),
        "season": _intOrNone(item.get("ParentIndexNumber")),
        "episode": _intOrNone(item.get("IndexNumber")),
        "album": item.get("Album"),
        "artist": item.get("AlbumArtist") or (artists[0] if artists else None),
        "played": bool(userData.get("Played")),
        "playCount": max(_intOrNone(userData.get("PlayCount")) or 0, 0),
        "lastPlayed": parseJellyfinDate(userData.get("LastPlayedDate")),
        "position": _seconds(userData.get("PlaybackPositionTicks")) or 0.0,
        "runtime": _seconds(item.get("RunTimeTicks")),
    }


def displayName(source: Dict[str, Any]) -> str:
    if source["kind"] == "episode":
        code = ""
        if source.get("season") is not None and source.get("episode") is not None:
            code = f" S{source['season']}E{source['episode']}"
        title = f" {source['name']}" if source.get("name") else ""
        return f"{source.get('seriesName') or 'Unknown series'}{code}{title}".strip()
    if source["kind"] == "track" and source.get("artist"):
        return f"{source['name']} by {source['artist']}"
    if source.get("year"):
        return f"{source['name']} ({source['year']})"
    return source["name"]


def importedProgress(source: Dict[str, Any]) -> Dict[str, Any]:
    """Position, duration, watched state, play count and last played time of a source item."""
    duration = source.get("runtime")
    position = max(float(source.get("position") or 0.0), 0.0)
    if duration:
        position = min(position, duration)
    watched = bool(source.get("played")) or (position > 0 and isCompleted(position, duration))
    playCount = int(source.get("playCount") or 0)
    if watched:
        playCount = max(playCount, 1)
    return {
        "position": position,
        "duration": duration,
        "watched": watched,
        "playCount": playCount,
        "lastPlayed": source.get("lastPlayed"),
    }


def combineProgress(first: Dict[str, Any], second: Dict[str, Any]) -> Dict[str, Any]:
    """One plan entry from two Jellyfin items that match the same Kinora item, keeping the higher of each value."""
    lastPlayed = [value for value in (first.get("lastPlayed"), second.get("lastPlayed")) if value is not None]
    return {
        **first,
        "position": max(first["position"], second["position"]),
        "duration": first.get("duration") or second.get("duration"),
        "watched": first["watched"] or second["watched"],
        "playCount": max(first["playCount"], second["playCount"]),
        "lastPlayed": max(lastPlayed) if lastPlayed else None,
    }


# Library matching


def titleKey(title: Optional[str]) -> str:
    """A title folded to lowercase ASCII words, with an ampersand read as and."""
    text = unicodedata.normalize("NFKD", title or "")
    text = "".join(char for char in text if not unicodedata.combining(char)).lower().replace("&", " and ")
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def pathKey(path: Optional[str]) -> str:
    return (path or "").replace("\\", "/").rstrip("/")


def reversedMappings(mappings: List[Dict[str, str]]) -> List[Dict[str, str]]:
    """Kinora to Jellyfin path mappings turned around, for jellyfin.mapPath to rewrite Jellyfin paths."""
    return [
        {"kinora_path": mapping["jellyfin_path"], "jellyfin_path": mapping["kinora_path"]}
        for mapping in jellyfin.parsePathMappings(mappings)
    ]


def _yearOf(value: Any) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, int):
        return value
    return getattr(value, "year", None)


Ref = Tuple[str, int]


class LibraryIndex:
    """Lookups over the Kinora library for matching. Built once per preview."""

    def __init__(self) -> None:
        self.moviesByTmdb: Dict[str, Set[int]] = {}
        self.moviesByImdb: Dict[str, Set[int]] = {}
        self.moviesByTitle: Dict[str, Dict[Optional[int], Set[int]]] = {}
        self.seriesByTmdb: Dict[str, Set[Ref]] = {}
        self.seriesByTvdb: Dict[str, Set[Ref]] = {}
        self.seriesByImdb: Dict[str, Set[Ref]] = {}
        self.seriesByTitle: Dict[str, Dict[Optional[int], Set[Ref]]] = {}
        # Episode ids of a show by (season, number).
        self.showEpisodes: Dict[int, Dict[Tuple[int, int], int]] = {}
        # Episode ids of an anime by (season, season episode) and by absolute number.
        self.animeSeasonEpisodes: Dict[int, Dict[Tuple[int, int], int]] = {}
        self.animeAbsoluteEpisodes: Dict[int, Dict[int, int]] = {}
        # Season an anime row stands for when a series is split into one row per season.
        self.animeSeasonOrder: Dict[int, int] = {}
        self.tracksByTitleArtist: Dict[Tuple[str, str], Set[int]] = {}
        self.trackAlbums: Dict[int, str] = {}
        self.paths: Dict[str, Set[Ref]] = {}
        self.titles: Dict[Ref, str] = {}

    @staticmethod
    def _add(index: Dict, key: Any, value: Any) -> None:
        if key not in (None, ""):
            index.setdefault(key, set()).add(value)

    def _addTitle(self, index: Dict, title: Optional[str], year: Optional[int], value: Any) -> None:
        key = titleKey(title)
        if key:
            index.setdefault(key, {}).setdefault(year, set()).add(value)

    def addPath(self, path: Optional[str], ref: Ref) -> None:
        if path:
            self._add(self.paths, pathKey(path), ref)

    def addMovie(self, movieId: int, title: str, originalTitle=None, year=None, tmdbId=None, imdbId=None, path=None):
        self._add(self.moviesByTmdb, str(tmdbId) if tmdbId else None, movieId)
        self._add(self.moviesByImdb, (imdbId or "").lower() or None, movieId)
        for name in {title, originalTitle}:
            self._addTitle(self.moviesByTitle, name, year, movieId)
        self.addPath(path, ("movie", movieId))
        self.titles[("movie", movieId)] = f"{title} ({year})" if year else title

    def addSeries(self, kind: str, seriesId: int, title: str, originalTitle=None, year=None, tmdbId=None, **ids):
        ref = (kind, seriesId)
        self._add(self.seriesByTmdb, str(tmdbId) if tmdbId else None, ref)
        self._add(self.seriesByTvdb, str(ids["tvdbId"]) if ids.get("tvdbId") else None, ref)
        self._add(self.seriesByImdb, (ids.get("imdbId") or "").lower() or None, ref)
        if kind == "anime" and ids.get("seasonOrder"):
            self.animeSeasonOrder[seriesId] = ids["seasonOrder"]
        for name in {title, originalTitle}:
            self._addTitle(self.seriesByTitle, name, year, ref)
        self.titles[ref] = title

    def addShowEpisode(self, episodeId: int, showId: int, season: int, number: int, path=None) -> None:
        self.showEpisodes.setdefault(showId, {})[(season, number)] = episodeId
        self.addPath(path, ("episode", episodeId))
        self.titles[("episode", episodeId)] = f"{self.titles.get(('show', showId), 'Show')} S{season}E{number}"

    def addAnimeEpisode(self, episodeId: int, animeId: int, number: int, season=None, seasonEpisode=None, path=None):
        if season is not None and seasonEpisode is not None:
            self.animeSeasonEpisodes.setdefault(animeId, {})[(season, seasonEpisode)] = episodeId
        self.animeAbsoluteEpisodes.setdefault(animeId, {})[number] = episodeId
        self.addPath(path, ("anime_episode", episodeId))
        self.titles[("anime_episode", episodeId)] = f"{self.titles.get(('anime', animeId), 'Anime')} E{number}"

    def addTrack(self, trackId: int, title: str, artist=None, albumTitle=None, path=None) -> None:
        if titleKey(title) and titleKey(artist):
            self._add(self.tracksByTitleArtist, (titleKey(title), titleKey(artist)), trackId)
        self.trackAlbums[trackId] = titleKey(albumTitle)
        self.addPath(path, ("track", trackId))
        self.titles[("track", trackId)] = f"{title} by {artist}" if artist else title

    @classmethod
    async def load(cls, conn) -> "LibraryIndex":
        index = cls()
        for row in await conn.fetch(
            "SELECT id, title, original_title, release_date, tmdb_id, imdb_id, file_path FROM movies"
        ):
            index.addMovie(
                row["id"],
                row["title"],
                row["original_title"],
                _yearOf(row["release_date"]),
                row["tmdb_id"],
                row["imdb_id"],
                row["file_path"],
            )
        for row in await conn.fetch("SELECT media_id, file_path FROM media_files WHERE media_type = 'movie'"):
            index.addPath(row["file_path"], ("movie", row["media_id"]))
        for row in await conn.fetch(
            "SELECT id, title, original_title, COALESCE(first_air_date, release_date) AS aired, tmdb_id, tvdb_id, "
            "imdb_id FROM shows"
        ):
            index.addSeries(
                "show",
                row["id"],
                row["title"],
                row["original_title"],
                _yearOf(row["aired"]),
                row["tmdb_id"],
                tvdbId=row["tvdb_id"],
                imdbId=row["imdb_id"],
            )
        for row in await conn.fetch(
            "SELECT id, title, original_title, COALESCE(season_year, EXTRACT(YEAR FROM release_date)::int) AS year, "
            "tmdb_id, imdb_id, season_order FROM anime"
        ):
            index.addSeries(
                "anime",
                row["id"],
                row["title"],
                row["original_title"],
                row["year"],
                row["tmdb_id"],
                imdbId=row["imdb_id"],
                seasonOrder=row["season_order"],
            )
        for row in await conn.fetch("SELECT id, show_id, season_number, episode_number, file_path FROM episodes"):
            index.addShowEpisode(
                row["id"], row["show_id"], row["season_number"], row["episode_number"], row["file_path"]
            )
        for row in await conn.fetch(
            "SELECT id, anime_id, episode_number, season_number, season_episode, file_path FROM anime_episodes"
        ):
            index.addAnimeEpisode(
                row["id"],
                row["anime_id"],
                row["episode_number"],
                row["season_number"],
                row["season_episode"],
                row["file_path"],
            )
        for row in await conn.fetch(
            "SELECT t.id, t.title, t.artist_name, COALESCE(al.title, t.album_title) AS album_title, t.file_path "
            "FROM tracks t LEFT JOIN albums al ON al.id = t.album_id"
        ):
            index.addTrack(row["id"], row["title"], row["artist_name"], row["album_title"], row["file_path"])
        return index

    # Lookups

    def _byTitle(self, index: Dict, title: Optional[str], year: Optional[int]) -> Set:
        """Exact year first, then a year either side, then any year when Jellyfin has none."""
        years = index.get(titleKey(title)) or {}
        if not years:
            return set()
        if year is None:
            return set().union(*years.values())
        for candidates in ([year], [year - 1, year + 1]):
            found = set().union(*(years.get(value, set()) for value in candidates))
            if found:
                return found
        return set(years.get(None, set()))

    def episodeOf(self, series: Ref, season: Optional[int], number: Optional[int]) -> Optional[Ref]:
        kind, seriesId = series
        if number is None:
            return None
        if kind == "show":
            episodeId = self.showEpisodes.get(seriesId, {}).get((season if season is not None else 1, number))
            return ("episode", episodeId) if episodeId else None
        bySeason = self.animeSeasonEpisodes.get(seriesId, {})
        if season is not None and (season, number) in bySeason:
            return ("anime_episode", bySeason[(season, number)])
        # Episodes without season numbers count within the row, which stands for one season.
        if season is None or season == self.animeSeasonOrder.get(seriesId, 1):
            episodeId = self.animeAbsoluteEpisodes.get(seriesId, {}).get(number)
            return ("anime_episode", episodeId) if episodeId else None
        return None

    def _episodes(self, seriesRefs: Set[Ref], source: Dict[str, Any]) -> Set[Ref]:
        found = set()
        for series in seriesRefs:
            episode = self.episodeOf(series, source.get("season"), source.get("episode"))
            if episode:
                found.add(episode)
        return found

    def pathMatches(self, path: Optional[str], mappings: List[Dict[str, str]]) -> Set[Ref]:
        if not path:
            return set()
        return set(self.paths.get(pathKey(jellyfin.mapPath(path, mappings)), set()))

    def candidateSteps(self, source: Dict[str, Any], mappings: List[Dict[str, str]]) -> List[Tuple[str, Set[Ref]]]:
        """Candidates for a source item from each way of matching, in the order they are trusted."""
        kind = source["kind"]
        path = ("path", self.pathMatches(source.get("path"), mappings))
        if kind == "movie":
            ids = source["ids"]
            return [
                ("tmdb", {("movie", movieId) for movieId in self.moviesByTmdb.get(ids.get("tmdb", ""), set())}),
                (
                    "imdb",
                    {("movie", movieId) for movieId in self.moviesByImdb.get(ids.get("imdb", "").lower(), set())},
                ),
                path,
                (
                    "title",
                    {
                        ("movie", movieId)
                        for movieId in self._byTitle(self.moviesByTitle, source["name"], source["year"])
                    },
                ),
            ]
        if kind == "episode":
            ids = source["seriesIds"]
            year = source.get("seriesYear") or source.get("year")
            return [
                ("tmdb", self._episodes(self.seriesByTmdb.get(ids.get("tmdb", ""), set()), source)),
                ("tvdb", self._episodes(self.seriesByTvdb.get(ids.get("tvdb", ""), set()), source)),
                ("imdb", self._episodes(self.seriesByImdb.get(ids.get("imdb", "").lower(), set()), source)),
                path,
                ("title", self._episodes(self._byTitle(self.seriesByTitle, source.get("seriesName"), year), source)),
            ]
        byTitle = set(self.tracksByTitleArtist.get((titleKey(source["name"]), titleKey(source.get("artist"))), set()))
        album = titleKey(source.get("album"))
        if len(byTitle) > 1 and album:
            sameAlbum = {trackId for trackId in byTitle if self.trackAlbums.get(trackId) == album}
            byTitle = sameAlbum or byTitle
        return [path, ("title", {("track", trackId) for trackId in byTitle})]


def decideMatch(steps: List[Tuple[str, Set[Ref]]]) -> Dict[str, Any]:
    """
    The match of a source item from its candidate steps. The first step with candidates decides.
    Several candidates are narrowed by each later step that shares some of them, and an item
    left with more than one is ambiguous.
    """
    method: Optional[str] = None
    chosen: Set[Ref] = set()
    for stepMethod, candidates in steps:
        if not candidates:
            continue
        if method is None:
            method, chosen = stepMethod, set(candidates)
        else:
            narrowed = chosen & candidates
            if narrowed:
                chosen = narrowed
        if len(chosen) == 1:
            break
    if method is None:
        return {"status": "unmatched", "method": None, "ref": None, "candidates": []}
    if len(chosen) == 1:
        return {"status": "matched", "method": method, "ref": next(iter(chosen)), "candidates": []}
    return {"status": "ambiguous", "method": method, "ref": None, "candidates": sorted(chosen)}


def _emptyCounts() -> Dict[str, Dict[str, int]]:
    return {kind: {result: 0 for result in RESULTS} for kind in KINDS}


def _progressLabel(progress: Dict[str, Any]) -> str:
    if progress["watched"]:
        return "Watched" if progress["playCount"] <= 1 else f"Watched {progress['playCount']} times"
    seconds = int(progress["position"])
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    clock = f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"
    return f"Resume at {clock}"


def buildUserPlan(
    sources: List[Dict[str, Any]], index: LibraryIndex, mappings: List[Dict[str, str]]
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Plan entries and the preview summary of one Jellyfin user. mappings are Jellyfin to Kinora
    path prefixes. Entries hold one row per Kinora item, combined when several Jellyfin items
    match the same one.
    """
    counts = _emptyCounts()
    methods: Dict[str, int] = {}
    samples: Dict[str, List[Dict[str, Any]]] = {result: [] for result in RESULTS}
    entries: Dict[Ref, Dict[str, Any]] = {}
    for source in sources:
        match = decideMatch(index.candidateSteps(source, mappings))
        result = match["status"]
        counts[source["kind"]][result] += 1
        progress = importedProgress(source)
        if result == "matched":
            methods[match["method"]] = methods.get(match["method"], 0) + 1
            ref = match["ref"]
            entry = {"mediaType": ref[0], "mediaId": ref[1], "name": displayName(source), **progress}
            entries[ref] = combineProgress(entries[ref], entry) if ref in entries else entry
        if len(samples[result]) < SAMPLE_LIMIT:
            samples[result].append(
                {
                    "name": displayName(source),
                    "kind": source["kind"],
                    "method": match["method"],
                    "match": index.titles.get(match["ref"]) if match["ref"] else None,
                    "candidates": [index.titles.get(ref, f"{ref[0]} {ref[1]}") for ref in match["candidates"]][
                        :CANDIDATE_LIMIT
                    ],
                    "progress": _progressLabel(progress),
                }
            )
    totals = {result: sum(counts[kind][result] for kind in KINDS) for result in RESULTS}
    summary = {"counts": counts, "totals": totals, "methods": methods, "samples": samples}
    return list(entries.values()), summary


# Writing


def mergeWithStored(stored: Optional[Dict[str, Any]], entry: Dict[str, Any], now: float) -> Optional[Dict[str, Any]]:
    """
    Column values after importing one entry over the stored row, or None when the row already
    holds as much. Watched stays watched, the play count and last watched time keep the higher
    value, and an unwatched position only moves forward. An entry without a last played time
    keeps the stored time, or takes now for a new row.
    """
    lastPlayed = entry.get("lastPlayed")
    if stored is None:
        return {
            "position": entry["position"],
            "duration": entry.get("duration"),
            "watched": entry["watched"],
            "playCount": entry["playCount"],
            "lastWatchedAt": lastPlayed if lastPlayed is not None else now,
        }
    storedAt = stored["lastWatchedAt"]
    storedPosition = float(stored["position"] or 0.0)
    position = storedPosition if stored["watched"] or entry["watched"] else max(storedPosition, entry["position"])
    duration = stored["duration"] or entry.get("duration")
    watched = bool(stored["watched"]) or entry["watched"] or (position > 0 and isCompleted(position, duration))
    playCount = max(int(stored["playCount"] or 0), entry["playCount"], 1 if watched else 0)
    # Stored times round to the microsecond, so a time within a millisecond counts as the same.
    lastWatchedAt = lastPlayed if lastPlayed is not None and lastPlayed > storedAt + 0.001 else storedAt
    merged = {
        "position": position,
        "duration": duration,
        "watched": watched,
        "playCount": playCount,
        "lastWatchedAt": lastWatchedAt,
    }
    unchanged = (
        position == storedPosition
        and duration == stored["duration"]
        and watched == bool(stored["watched"])
        and playCount == int(stored["playCount"] or 0)
        and lastWatchedAt == storedAt
    )
    return None if unchanged else merged


_TABLES = {"movie": "movies", "episode": "episodes", "anime_episode": "anime_episodes", "track": "tracks"}

_WRITE_SQL = """
INSERT INTO watch_progress AS wp (
    profile_id, user_id, media_type, media_id, position_seconds, duration_seconds, watched, play_count,
    last_watched_at
)
SELECT $1, vp.user_id, u.media_type, u.media_id, u.pos, u.dur, u.watched, u.plays, u.at
FROM unnest($2::text[], $3::int[], $4::float8[], $5::float8[], $6::bool[], $7::int[], $8::timestamp[])
    AS u(media_type, media_id, pos, dur, watched, plays, at)
JOIN viewer_profiles vp ON vp.id = $1
ON CONFLICT (profile_id, media_type, media_id) DO UPDATE SET
    position_seconds = GREATEST(wp.position_seconds, EXCLUDED.position_seconds),
    duration_seconds = COALESCE(wp.duration_seconds, EXCLUDED.duration_seconds),
    watched = wp.watched OR EXCLUDED.watched,
    play_count = GREATEST(wp.play_count, EXCLUDED.play_count),
    last_watched_at = GREATEST(wp.last_watched_at, EXCLUDED.last_watched_at),
    updated_at = now()
"""


def _naive(epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, timezone.utc).replace(tzinfo=None)


def _epoch(value: datetime) -> float:
    return value.replace(tzinfo=timezone.utc).timestamp()


async def existingItems(conn, entries: List[Dict[str, Any]]) -> Set[Ref]:
    """The entries whose Kinora item still exists, one query per media type."""
    byType: Dict[str, List[int]] = {}
    for entry in entries:
        byType.setdefault(entry["mediaType"], []).append(entry["mediaId"])
    found: Set[Ref] = set()
    for mediaType, ids in byType.items():
        table = _TABLES.get(mediaType)
        if table is None:
            continue
        for row in await conn.fetch(f"SELECT id FROM {table} WHERE id = ANY($1::int[])", ids):
            found.add((mediaType, row["id"]))
    return found


async def applyEntries(conn, profileId: int, entries: List[Dict[str, Any]], now: Optional[float] = None) -> Dict:
    """
    Write one batch of plan entries for a profile in one transaction and return the entries
    written and the ones left as they were, each as a list. The stored rows of the batch are
    locked while the new values are worked out.
    """
    now = time.time() if now is None else now
    written: List[Dict[str, Any]] = []
    unchanged: List[Dict[str, Any]] = []
    if not entries:
        return {"written": written, "unchanged": unchanged}
    async with conn.transaction():
        rows = await conn.fetch(
            """
            SELECT wp.media_type, wp.media_id, wp.position_seconds, wp.duration_seconds, wp.watched,
                   wp.play_count, wp.last_watched_at
            FROM watch_progress wp
            JOIN unnest($2::text[], $3::int[]) AS i(media_type, media_id)
              ON i.media_type = wp.media_type AND i.media_id = wp.media_id
            WHERE wp.profile_id = $1
            FOR UPDATE OF wp
            """,
            profileId,
            [entry["mediaType"] for entry in entries],
            [entry["mediaId"] for entry in entries],
        )
        stored = {
            (row["media_type"], row["media_id"]): {
                "position": row["position_seconds"],
                "duration": row["duration_seconds"],
                "watched": row["watched"],
                "playCount": row["play_count"],
                "lastWatchedAt": _epoch(row["last_watched_at"]),
            }
            for row in rows
        }
        values = []
        for entry in entries:
            merged = mergeWithStored(stored.get((entry["mediaType"], entry["mediaId"])), entry, now)
            if merged is None:
                unchanged.append(entry)
                continue
            written.append({**entry, **merged})
            values.append((entry["mediaType"], entry["mediaId"], merged))
        if values:
            await conn.execute(
                _WRITE_SQL,
                profileId,
                [mediaType for mediaType, _id, _merged in values],
                [mediaId for _type, mediaId, _merged in values],
                [float(merged["position"]) for _type, _id, merged in values],
                [merged["duration"] for _type, _id, merged in values],
                [merged["watched"] for _type, _id, merged in values],
                [merged["playCount"] for _type, _id, merged in values],
                [_naive(merged["lastWatchedAt"]) for _type, _id, merged in values],
            )
    return {"written": written, "unchanged": unchanged}


# Jobs


def _jobKey(jobId: str) -> str:
    return f"{JOB_KEY_PREFIX}{jobId}"


async def _cache():
    from app.core.cache import getCacheClient

    client = await getCacheClient()
    if client is None:
        raise CacheUnavailableError("The cache is not reachable, so the import cannot keep its progress")
    return client


async def _saveJob(job: Dict[str, Any]) -> None:
    job["updatedAt"] = time.time()
    client = await _cache()
    await client.set(_jobKey(job["id"]), json.dumps(job), ex=JOB_TTL_SECONDS)


async def _loadJob(jobId: str) -> Optional[Dict[str, Any]]:
    client = await _cache()
    raw = await client.get(_jobKey(jobId))
    return json.loads(raw) if raw else None


async def readJob(jobId: str) -> Optional[Dict[str, Any]]:
    """A job as the page shows it. A running job whose alive key lapsed is reported as interrupted."""
    job = await _loadJob(jobId)
    if job is None:
        return None
    if job["status"] in RUNNING_STATUSES:
        client = await _cache()
        if not await client.exists(f"{ALIVE_KEY_PREFIX}{jobId}"):
            job["status"] = STATUS_INTERRUPTED
            job["error"] = "The import stopped when Kinora restarted. Start it again."
    return job


async def latestJob() -> Optional[Dict[str, Any]]:
    client = await _cache()
    jobId = await client.get(LATEST_KEY)
    return await readJob(jobId) if jobId else None


async def discardJob(jobId: str) -> bool:
    """Remove a job that is not running, with its plan. Returns False for a running job."""
    job = await readJob(jobId)
    if job is None:
        return True
    if job["status"] in RUNNING_STATUSES:
        return False
    client = await _cache()
    await client.delete(_jobKey(jobId), f"{PLAN_KEY_PREFIX}{jobId}")
    if await client.get(LATEST_KEY) == jobId:
        await client.delete(LATEST_KEY)
    return True


# Deletes the run key only while it still names the given job.
_RELEASE_RUN_SCRIPT = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) end return 0"
# Renews the run key only while it still names the given job.
_RENEW_RUN_SCRIPT = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('expire', KEYS[1], ARGV[2]) end return 0"
)


async def _claimRun(jobId: str) -> None:
    """
    Take the run key for jobId, or raise JobBusyError while another step holds it or the latest
    job still runs under another id. A key left by a step whose job already finished is taken
    over, since the key is given back only after the step saved its last status. A holder whose
    job is ready counts as busy, since an import claims the key while its job still reads ready.
    """
    client = await _cache()
    for _attempt in range(2):
        if await client.set(RUN_KEY, jobId, nx=True, ex=ALIVE_SECONDS):
            break
        holder = await client.get(RUN_KEY)
        if holder:
            held = await readJob(holder)
            if held is None or held["status"] not in FINISHED_STATUSES:
                raise JobBusyError("An import is already running")
            await client.eval(_RELEASE_RUN_SCRIPT, 1, RUN_KEY, holder)
    else:
        raise JobBusyError("An import is already running")
    try:
        latest = await latestJob()
    except BaseException:
        await _releaseRun(jobId)
        raise
    if latest is not None and latest["id"] != jobId and latest["status"] in RUNNING_STATUSES:
        await _releaseRun(jobId)
        raise JobBusyError("An import is already running")


async def _releaseRun(jobId: str) -> None:
    """Give the run key back when jobId still holds it. A failure leaves the key to lapse."""
    try:
        client = await _cache()
        await client.eval(_RELEASE_RUN_SCRIPT, 1, RUN_KEY, jobId)
    except Exception as error:
        logger.warning(f"Could not release the Jellyfin import run key of job {jobId}. {error}")


async def _keepAlive(jobId: str) -> None:
    client = await _cache()
    key = f"{ALIVE_KEY_PREFIX}{jobId}"
    while True:
        await client.set(key, "1", ex=ALIVE_SECONDS)
        await client.eval(_RENEW_RUN_SCRIPT, 1, RUN_KEY, jobId, ALIVE_SECONDS)
        await asyncio.sleep(HEARTBEAT_SECONDS)


def _launch(jobId: str, coroutine) -> asyncio.Task:
    async def run():
        alive = asyncio.create_task(_keepAlive(jobId))
        try:
            await coroutine
        finally:
            alive.cancel()
            try:
                client = await _cache()
                await client.delete(f"{ALIVE_KEY_PREFIX}{jobId}")
                await _releaseRun(jobId)
            except Exception:
                pass

    task = asyncio.create_task(run())
    _runningTasks.add(task)
    task.add_done_callback(_runningTasks.discard)
    return task


def _newJob(createdBy: int, mappings: List[Dict[str, Any]]) -> Dict[str, Any]:
    now = time.time()
    return {
        "id": secrets.token_hex(8),
        "status": STATUS_PREVIEWING,
        "stage": "Connecting to Jellyfin",
        "progress": {"done": 0, "total": len(mappings)},
        "createdBy": createdBy,
        "createdAt": now,
        "updatedAt": now,
        "serverName": None,
        "mappings": mappings,
        "preview": None,
        "report": None,
        "error": None,
    }


async def startPreview(
    credentials: Credentials,
    mappings: List[Dict[str, Any]],
    pathMappings: List[Dict[str, str]],
    createdBy: int,
) -> Dict[str, Any]:
    """
    Start the preview step and return the new job. mappings hold jellyfinUserId,
    jellyfinUserName, profileId, profileName and accountName for each mapped user.
    pathMappings are Kinora to Jellyfin prefixes, as the Jellyfin settings store them.
    """
    job = _newJob(createdBy, mappings)
    await _claimRun(job["id"])
    try:
        await _saveJob(job)
        client = await _cache()
        await client.set(LATEST_KEY, job["id"], ex=JOB_TTL_SECONDS)
        await client.set(f"{ALIVE_KEY_PREFIX}{job['id']}", "1", ex=ALIVE_SECONDS)
    except BaseException:
        await _releaseRun(job["id"])
        raise
    _launch(job["id"], _runPreview(job, credentials, reversedMappings(pathMappings)))
    return job


async def _runPreview(job: Dict[str, Any], credentials: Credentials, mappings: List[Dict[str, str]]) -> None:
    from app.db import get_pool

    try:
        async with connect(credentials) as connection:
            job["serverName"] = connection.serverName
            known = {user["id"] for user in await listUsers(connection)}
            missing = [
                mapping["jellyfinUserName"] for mapping in job["mappings"] if mapping["jellyfinUserId"] not in known
            ]
            if missing:
                raise JellyfinImportError(
                    f"These Jellyfin users cannot be read with this sign-in: {', '.join(missing)}"
                )
            job["stage"] = "Reading the Kinora library"
            await _saveJob(job)
            pool = await get_pool()
            async with pool.acquire() as conn:
                index = await LibraryIndex.load(conn)
            plan: List[Dict[str, Any]] = []
            users: List[Dict[str, Any]] = []
            for position, mapping in enumerate(job["mappings"]):
                name = mapping["jellyfinUserName"]
                job["stage"] = f"Reading the history of {name}"
                await _saveJob(job)

                async def onPage(count: int, name=name) -> None:
                    job["stage"] = f"Reading the history of {name}, {count} items so far"
                    await _saveJob(job)

                items = await fetchHistory(connection, mapping["jellyfinUserId"], onPage)
                seriesIds = [item.get("SeriesId") for item in items if item.get("Type") == "Episode"]
                series = await fetchSeries(connection, mapping["jellyfinUserId"], seriesIds)
                sources = [source for source in (sourceItem(item, series) for item in items) if source]
                job["stage"] = f"Matching the history of {name}"
                await _saveJob(job)
                entries, summary = buildUserPlan(sources, index, mappings)
                plan.append(
                    {
                        "profileId": mapping["profileId"],
                        "entries": entries,
                        "samples": summary["samples"],
                        "skippedCounts": {result: summary["totals"][result] for result in ("ambiguous", "unmatched")},
                    }
                )
                users.append({**mapping, **summary})
                job["progress"] = {"done": position + 1, "total": len(job["mappings"])}
        client = await _cache()
        await client.set(f"{PLAN_KEY_PREFIX}{job['id']}", json.dumps(plan), ex=JOB_TTL_SECONDS)
        job.update(status=STATUS_READY, stage="Preview ready", preview={"users": users})
    except JellyfinImportError as error:
        job.update(status=STATUS_FAILED, stage="Preview failed", error=str(error))
    except Exception as error:
        logger.exception("Jellyfin history preview failed")
        job.update(status=STATUS_FAILED, stage="Preview failed", error=f"The preview stopped. {type(error).__name__}")
    await _saveJob(job)


async def startImport(jobId: str) -> Dict[str, Any]:
    """
    Start writing a ready preview's plan. Raises LookupError for an unknown job, ValueError for
    one not ready and JobBusyError while another step runs. The job's status is read after the
    run key is taken, so two requests for the same preview never both write it.
    """
    await _claimRun(jobId)
    try:
        job = await readJob(jobId)
        if job is None:
            raise LookupError("No import with that id")
        if job["status"] != STATUS_READY:
            raise ValueError("Only a finished preview can be imported")
        client = await _cache()
        raw = await client.get(f"{PLAN_KEY_PREFIX}{jobId}")
        if not raw:
            raise ValueError("The preview has expired. Run the preview again.")
        total = sum(len(user["entries"]) for user in json.loads(raw))
        job.update(status=STATUS_IMPORTING, stage="Writing watch history", progress={"done": 0, "total": total})
        await client.set(f"{ALIVE_KEY_PREFIX}{jobId}", "1", ex=ALIVE_SECONDS)
        await _saveJob(job)
    except BaseException:
        await _releaseRun(jobId)
        raise
    _launch(jobId, _runImport(job, json.loads(raw)))
    return job


def _reportSample(entry: Dict[str, Any]) -> Dict[str, Any]:
    return {"name": entry["name"], "progress": _progressLabel(entry)}


async def _runImport(job: Dict[str, Any], plan: List[Dict[str, Any]]) -> None:
    from app.db import get_pool

    reports = []
    done = 0
    try:
        pool = await get_pool()
        for mapping, userPlan in zip(job["mappings"], plan):
            report = {
                **{key: mapping[key] for key in mapping},
                "imported": {kind: 0 for kind in _TABLES},
                "unchanged": 0,
                "removed": 0,
                "profileMissing": False,
                "samples": {"imported": [], "unchanged": []},
                "skippedCounts": userPlan.get("skippedCounts", {"ambiguous": 0, "unmatched": 0}),
                "skipped": {
                    "ambiguous": userPlan["samples"].get("ambiguous", []),
                    "unmatched": userPlan["samples"].get("unmatched", []),
                },
            }
            entries = userPlan["entries"]
            async with pool.acquire() as conn:
                profileExists = await conn.fetchval(
                    "SELECT EXISTS(SELECT 1 FROM viewer_profiles WHERE id = $1)", userPlan["profileId"]
                )
                if not profileExists:
                    report["profileMissing"] = True
                    done += len(entries)
                    reports.append(report)
                    continue
                for start in range(0, len(entries), WRITE_BATCH_SIZE):
                    batch = entries[start : start + WRITE_BATCH_SIZE]
                    present = await existingItems(conn, batch)
                    kept = [entry for entry in batch if (entry["mediaType"], entry["mediaId"]) in present]
                    report["removed"] += len(batch) - len(kept)
                    result = await applyEntries(conn, userPlan["profileId"], kept)
                    for entry in result["written"]:
                        report["imported"][entry["mediaType"]] += 1
                        if len(report["samples"]["imported"]) < SAMPLE_LIMIT:
                            report["samples"]["imported"].append(_reportSample(entry))
                    report["unchanged"] += len(result["unchanged"])
                    for entry in result["unchanged"]:
                        if len(report["samples"]["unchanged"]) < SAMPLE_LIMIT:
                            report["samples"]["unchanged"].append({"name": entry["name"]})
                    done += len(batch)
                    job["progress"] = {"done": done, "total": job["progress"]["total"]}
                    await _saveJob(job)
            reports.append(report)
        job.update(status=STATUS_DONE, stage="Import finished", report={"users": reports, "finishedAt": time.time()})
        client = await _cache()
        await client.delete(f"{PLAN_KEY_PREFIX}{job['id']}")
    except Exception as error:
        logger.exception("Jellyfin history import failed")
        job.update(
            status=STATUS_FAILED,
            stage="Import failed",
            error=f"The import stopped. {type(error).__name__}",
            report={"users": reports, "finishedAt": time.time()},
        )
    await _saveJob(job)
