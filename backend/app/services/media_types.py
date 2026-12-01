"""
The media types Kinora stores, and every per-type value the rest of the app looks up.

Each library item kind has one entry holding its table, columns, labels, scope, download
category and detail page. A scope is the library a type belongs to. It names the root
folder type, the indexer media type and the permission prefix, which are the same four
values. Other names a route, request or indexer can use resolve through ALIASES.
"""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


@dataclass(frozen=True)
class MediaType:
    """One library item kind."""

    key: str
    table: str
    label: str
    pluralLabel: str
    # Library the type belongs to, used as root folder type, indexer scope and permission prefix.
    scope: str
    # Detail page template with an {id} placeholder.
    path: str
    # Collection endpoint under /api/v1 that adds and lists items of this type.
    apiPath: str
    titleColumn: str = "title"
    # Metadata source and the column holding the item's id there.
    externalSource: Optional[str] = None
    externalIdColumn: Optional[str] = None
    # The type a download for this item is recorded and searched as. None when it has no downloads.
    downloadAs: Optional[str] = None
    # Indexer search category and download client category, for types that download.
    category: Optional[str] = None
    # Per-episode table and its column naming the item, for series.
    episodeTable: Optional[str] = None
    episodeParentColumn: Optional[str] = None
    # Column holding the item's release date, for the year a search uses.
    dateColumn: Optional[str] = None
    # Whether the item has a library folder of its own that holds files and tags.
    hasFolder: bool = False

    def itemPath(self, itemId: Any) -> Optional[str]:
        """The detail page of one item, or None without an id."""
        return self.path.format(id=itemId) if itemId is not None else None


MOVIE = MediaType(
    key="movie",
    table="movies",
    label="Movie",
    pluralLabel="Movies",
    scope="movies",
    path="/movies/{id}",
    apiPath="/movies",
    externalSource="tmdb",
    externalIdColumn="tmdb_id",
    downloadAs="movie",
    category="movies",
    dateColumn="release_date",
    hasFolder=True,
)
SHOW = MediaType(
    key="show",
    table="shows",
    label="TV Show",
    pluralLabel="TV Shows",
    scope="shows",
    path="/shows/{id}",
    apiPath="/shows",
    externalSource="tmdb",
    externalIdColumn="tmdb_id",
    downloadAs="show",
    category="tv",
    episodeTable="episodes",
    episodeParentColumn="show_id",
    dateColumn="first_air_date",
    hasFolder=True,
)
ANIME = MediaType(
    key="anime",
    table="anime",
    label="Anime",
    pluralLabel="Anime",
    scope="anime",
    path="/anime/{id}",
    apiPath="/anime",
    externalSource="anilist",
    externalIdColumn="anilist_id",
    downloadAs="anime",
    category="anime",
    episodeTable="anime_episodes",
    episodeParentColumn="anime_id",
    dateColumn="season_year",
    hasFolder=True,
)
ARTIST = MediaType(
    key="artist",
    table="artists",
    label="Artist",
    pluralLabel="Artists",
    scope="music",
    path="/music/artist/{id}",
    apiPath="/music/artists",
    titleColumn="name",
    externalSource="deezer",
    externalIdColumn="deezer_id",
    hasFolder=True,
)
ALBUM = MediaType(
    key="album",
    table="albums",
    label="Album",
    pluralLabel="Albums",
    scope="music",
    path="/music/album/{id}",
    apiPath="/music/albums",
    externalSource="deezer",
    externalIdColumn="deezer_id",
    downloadAs="album",
    category="music",
    dateColumn="release_date",
    hasFolder=True,
)
# A track downloads as its album.
TRACK = MediaType(
    key="track",
    table="tracks",
    label="Track",
    pluralLabel="Tracks",
    scope="music",
    path="/music/track/{id}",
    apiPath="/music/tracks",
    externalSource="deezer",
    externalIdColumn="deezer_id",
    downloadAs="album",
)

MEDIA_TYPES: Tuple[MediaType, ...] = (MOVIE, SHOW, ANIME, ARTIST, ALBUM, TRACK)
BY_KEY: Dict[str, MediaType] = {mediaType.key: mediaType for mediaType in MEDIA_TYPES}

# Other names for a media type. Plurals and scope names, the TMDB name for shows, the child
# item an episode belongs to, and the music library name, which downloads as an album.
ALIASES: Dict[str, str] = {
    "movies": "movie",
    "shows": "show",
    "tv": "show",
    "episode": "show",
    "music": "album",
    "albums": "album",
    "artists": "artist",
    "tracks": "track",
}

# Media type recorded for a pasted link or torrent that is not mapped to a library item.
UNMAPPED_KEY = "manual"
UNMAPPED_LABEL = "Manual add"

# Libraries in display order, with their labels. Root folders, indexers and permissions use these names.
SCOPE_LABELS: Dict[str, str] = {"movies": "Movies", "shows": "TV Shows", "anime": "Anime", "music": "Music"}
SCOPES: Tuple[str, ...] = tuple(SCOPE_LABELS)
# Library page of each scope.
SCOPE_PATHS: Dict[str, str] = {"movies": "/movies", "shows": "/shows", "anime": "/anime", "music": "/music"}

# Types a download is recorded as in download history, the blocklist and holds.
DOWNLOAD_TYPES: Tuple[MediaType, ...] = tuple(t for t in MEDIA_TYPES if t.downloadAs == t.key)
# Types with a library folder of their own, which files, renames and tags act on.
DOWNLOAD_KEYS: Tuple[str, ...] = tuple(t.key for t in DOWNLOAD_TYPES)
FOLDER_TYPES: Tuple[MediaType, ...] = tuple(t for t in MEDIA_TYPES if t.hasFolder)
FOLDER_TYPE_KEYS: Tuple[str, ...] = tuple(t.key for t in FOLDER_TYPES)
# Types whose rows record a library file or folder path, which file info, rescans, deletes and
# monitoring act on. A track keeps its own file inside its album folder.
FILE_TYPE_KEYS: Tuple[str, ...] = FOLDER_TYPE_KEYS + (TRACK.key,)


def get(name: Optional[str]) -> Optional[MediaType]:
    """The media type a name or alias stands for, or None when it names none."""
    key = (name or "").strip().lower()
    key = ALIASES.get(key, key)
    return BY_KEY.get(key)


def profilePrefix(name: Optional[str]) -> Optional[str]:
    """
    The prefix of a profile's settings for a media type or library, such as music for an
    album and show for tv. Searches run for the same names, so this is also the search type.
    """
    mediaType = get(name)
    if mediaType is None:
        return None
    return "music" if mediaType.scope == "music" else mediaType.key


def profileColumn(name: Optional[str], field: str) -> Optional[str]:
    """The profile column holding one setting for a media type, such as music_indexers."""
    prefix = profilePrefix(name)
    return f"{prefix}_{field}" if prefix else None


def downloadItemType(name: Optional[str]) -> Optional[MediaType]:
    """
    The media type a name stands for when downloads are recorded against it directly, or None.
    A track is rejected because its downloads are recorded against its album's id.
    """
    mediaType = get(name)
    return mediaType if mediaType is not None and mediaType.key in DOWNLOAD_KEYS else None


def downloadType(name: Optional[str]) -> Optional[MediaType]:
    """The media type a download for this name is recorded as, or None when it has no downloads."""
    mediaType = get(name)
    if mediaType is None or mediaType.downloadAs is None:
        return None
    return BY_KEY[mediaType.downloadAs]


def downloadKey(name: Optional[str]) -> Optional[str]:
    """The download media type key for a name, such as album for music or a track."""
    mediaType = downloadType(name)
    return mediaType.key if mediaType else None


def itemTable(name: Optional[str]) -> Optional[str]:
    """The table of the item a download for this name belongs to."""
    mediaType = downloadType(name)
    return mediaType.table if mediaType else None


def folderTable(name: Optional[str]) -> Optional[str]:
    """The table of an item with its own library folder, or None for any other name."""
    mediaType = get(name)
    return mediaType.table if mediaType and mediaType.hasFolder else None


def episodeRow(name: Optional[str]) -> Optional[Tuple[str, str]]:
    """The episode table of a series type and its column naming the series, or None for other types."""
    mediaType = get(name)
    if mediaType is None or not mediaType.episodeTable:
        return None
    return mediaType.episodeTable, mediaType.episodeParentColumn


def fileRow(name: Optional[str]) -> Optional[Tuple[str, str]]:
    """
    The table holding a library file's path for a downloadable type, and its column naming
    the item. Series keep files per episode. Every other type keeps the path on its own row.
    """
    mediaType = downloadType(name)
    if mediaType is None:
        return None
    if mediaType.episodeTable:
        return mediaType.episodeTable, mediaType.episodeParentColumn
    return mediaType.table, "id"


def scopeOf(name: Optional[str]) -> Optional[str]:
    """The library a name belongs to, such as music for an album. A scope name maps to itself."""
    if name in SCOPE_LABELS:
        return name
    mediaType = get(name)
    return mediaType.scope if mediaType else None


def categoryOf(name: Optional[str]) -> Optional[str]:
    """The indexer and download client category for a name, or None when it has no downloads."""
    mediaType = downloadType(name)
    return mediaType.category if mediaType else None


def itemPath(name: Optional[str], itemId: Any) -> Optional[str]:
    """The detail page of a library item, or None for an unknown type or a missing id."""
    mediaType = get(name)
    return mediaType.itemPath(itemId) if mediaType else None


def labelOf(name: Optional[str]) -> Optional[str]:
    """The display name of a media type, or None for an unknown name."""
    if name == UNMAPPED_KEY:
        return UNMAPPED_LABEL
    mediaType = get(name)
    return mediaType.label if mediaType else None


def catalog() -> List[Dict[str, Any]]:
    """Every media type as clients read it, in display order."""
    return [
        {
            "key": t.key,
            "label": t.label,
            "plural_label": t.pluralLabel,
            "scope": t.scope,
            "scope_label": SCOPE_LABELS[t.scope],
            "path": t.path,
            "api_path": t.apiPath,
            "download_as": t.downloadAs,
            "category": categoryOf(t.key),
            "has_folder": t.hasFolder,
        }
        for t in MEDIA_TYPES
    ]
