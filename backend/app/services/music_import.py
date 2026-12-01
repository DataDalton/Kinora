"""
Scanning and matching for the music library import. A scan walks a folder for audio files,
reads each file's details, groups the files into albums and matches every album to a Deezer
album. app.services.music_import_apply imports the matched albums.

A file's details come from its tags first. A missing tag falls back to the folder and file
names, laid out as Artist/Album (Year)/NN - Title with optional CD or Disc folders.
"""

import asyncio
import hashlib
import os
import re
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import asyncpg
import mutagen

from app.services import file_types, library_paths
from app.services.metadata.deezer import deezer_service

# Tag names read for each detail, lowercased. Easy tags of MP3, MP4, FLAC and Ogg come first,
# then the raw names of ID3 frames, ASF (WMA) attributes and APEv2 items.
TAG_ALIASES: Dict[str, Tuple[str, ...]] = {
    "artist": ("artist", "tpe1", "author"),
    "albumArtist": ("albumartist", "album artist", "tpe2", "wm/albumartist"),
    "album": ("album", "talb", "wm/albumtitle"),
    "disc": ("discnumber", "disc", "tpos", "wm/partofset"),
    "track": ("tracknumber", "track", "trck", "wm/tracknumber"),
    "title": ("title", "tit2"),
    "year": ("date", "year", "originaldate", "tdrc", "tdor", "wm/year"),
}
DETAIL_KEYS = tuple(TAG_ALIASES)

# A disc folder inside an album folder, such as CD1, Disc 2 or Disk-3.
DISC_FOLDER = re.compile(r"^(?:cd|disc|disk)\s*[-_.]?\s*(\d{1,2})$", re.IGNORECASE)
# A track file name such as "01 - Title", "01. Title", "1-01 Title" or "01 Title".
TRACK_NAME = re.compile(r"^(?:(?P<disc>\d{1,2})[-.](?=\d{2}))?(?P<track>\d{1,3})(?:\s*[-._)]\s*|\s+)(?P<title>.+)$")
# An album folder name with its year after the title, such as "Album (2020)" or "Album [2020]".
YEAR_SUFFIX = re.compile(r"^(?P<name>.+?)\s*[\(\[](?P<year>\d{4})[\)\]]$")
# An album folder name with its year before the title, such as "2020 - Album".
YEAR_PREFIX = re.compile(r"^(?P<year>\d{4})\s*-\s*(?P<name>.+)$")
FIRST_NUMBER = re.compile(r"^\s*(\d+)")
FOUR_DIGIT_YEAR = re.compile(r"(?<!\d)(\d{4})(?!\d)")
# Bracketed parts of a title such as "(Deluxe Edition)" or "[Remastered]".
BRACKETED = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")
NON_WORD = re.compile(r"[\W_]+", re.UNICODE)

# Weights of the album title, the artist name and the track count in an album match score.
TITLE_WEIGHT = 0.55
ARTIST_WEIGHT = 0.3
TRACK_COUNT_WEIGHT = 0.15
# The part score used when the scan has nothing to compare, such as a file without an artist.
NEUTRAL_PART_SCORE = 0.5
# The lowest score accepted as an album match. Lower candidates are offered as alternatives.
ALBUM_MATCH_THRESHOLD = 0.6
# The lowest artist similarity a match accepts when the scan found an artist, so an album of
# the same title by someone else stays an alternative.
ARTIST_MATCH_FLOOR = 0.5
ALTERNATIVE_LIMIT = 5
SEARCH_LIMIT = 10
# A file matched by disc and track number keeps the match unless its title is this far off,
# which catches a disc numbering that differs from Deezer's.
NUMBER_TITLE_FLOOR = 0.5
# The lowest title similarity for a file matched to a track by title alone.
TITLE_MATCH_THRESHOLD = 0.9
# Deezer lookups that run at once during a scan.
LOOKUP_CONCURRENCY = 4
# Seconds the scan estimate counts per audio file for reading its tags.
SECONDS_PER_AUDIO_FILE = 0.02
# The artist name of an album whose files carry different track artists and no album artist.
# Deezer lists compilations under the same name.
VARIOUS_ARTISTS = "Various Artists"


# Reading a file's details


def firstText(value: Any) -> Optional[str]:
    """The first text of a tag value, which mutagen gives as a list, a frame or a plain value."""
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    if value is None:
        return None
    text = str(value).strip().strip("\x00")
    return text or None


def parseNumber(text: Optional[str]) -> Optional[int]:
    """The leading number of a value such as "3/12" or "03", or None when there is none."""
    match = FIRST_NUMBER.match(text or "")
    if not match:
        return None
    number = int(match.group(1))
    return number if number > 0 else None


def parseYear(text: Optional[str]) -> Optional[int]:
    """The four digit year in a value such as "2020-05-01", or None when there is none."""
    match = FOUR_DIGIT_YEAR.search(text or "")
    if not match:
        return None
    year = int(match.group(1))
    return year if 1000 <= year <= 2999 else None


def detailsFromTagMap(tags: Dict[str, Any]) -> Dict[str, Any]:
    """The file details held by a tag map whose keys are lowercased tag names."""
    texts = {}
    for detail, aliases in TAG_ALIASES.items():
        texts[detail] = next((text for text in (firstText(tags.get(alias)) for alias in aliases) if text), None)
    return {
        "artist": texts["artist"],
        "albumArtist": texts["albumArtist"],
        "album": texts["album"],
        "disc": parseNumber(texts["disc"]),
        "track": parseNumber(texts["track"]),
        "title": texts["title"],
        "year": parseYear(texts["year"]),
    }


def readTags(path: str) -> Dict[str, Any]:
    """The details held by an audio file's tags. A file mutagen cannot read gives no details."""
    try:
        audio = mutagen.File(path, easy=True)
    except Exception:
        return {}
    if audio is None or not audio.tags:
        return {}
    tags: Dict[str, Any] = {}
    for key, value in audio.tags.items():
        tags.setdefault(str(key).lower(), value)
    return detailsFromTagMap(tags)


def splitAlbumFolder(name: str) -> Dict[str, Any]:
    """
    The album title, year and artist held by an album folder name such as "Album (2020)",
    "2020 - Album", "Artist - Album (2020)" or "Artist - 2020 - Album".
    """
    album, year, artist = name.strip(), None, None
    leading = YEAR_PREFIX.match(album)
    if leading:
        album, year = leading.group("name").strip(), int(leading.group("year"))
    if " - " in album:
        artist, album = (part.strip() for part in album.split(" - ", 1))
    for pattern in (YEAR_SUFFIX, YEAR_PREFIX):
        match = pattern.match(album)
        if match and year is None:
            album, year = match.group("name").strip(), int(match.group("year"))
            break
    return {"album": album or None, "year": year, "artist": artist or None}


def parsePathDetails(path: str) -> Dict[str, Any]:
    """
    The details held by a file's folder and file names, read as Artist/Album (Year)/NN - Title.
    A CD or Disc folder between the album folder and the file gives the disc number.
    """
    filePath = Path(path)
    albumDir = filePath.parent
    disc = None
    discMatch = DISC_FOLDER.match(albumDir.name)
    if discMatch and albumDir.parent != albumDir:
        disc = int(discMatch.group(1))
        albumDir = albumDir.parent

    folder = splitAlbumFolder(albumDir.name)
    artist = folder["artist"]
    if not artist and albumDir.parent != albumDir and albumDir.parent.name:
        artist = albumDir.parent.name

    stem = filePath.stem.replace("_", " ").strip()
    track, title = None, stem
    nameMatch = TRACK_NAME.match(stem)
    if nameMatch:
        track = int(nameMatch.group("track")) or None
        title = nameMatch.group("title").strip()
        if nameMatch.group("disc") and disc is None:
            disc = int(nameMatch.group("disc"))
    if artist and title.lower().startswith(artist.lower() + " - "):
        title = title[len(artist) + 3 :].strip()

    return {
        "artist": artist,
        "albumArtist": None,
        "album": folder["album"],
        "disc": disc,
        "track": track,
        "title": title or None,
        "year": folder["year"],
    }


def scanFile(path: str) -> Dict[str, Any]:
    """One audio file's details, each taken from its tags and from its names when the tag is missing."""
    tags = readTags(path)
    names = parsePathDetails(path)
    details = {key: tags.get(key) or names.get(key) for key in DETAIL_KEYS}
    try:
        size = os.path.getsize(path)
    except OSError:
        size = None
    return {
        "file_path": path,
        "file_name": os.path.basename(path),
        "file_size": size,
        "artist": details["artist"],
        "album_artist": details["albumArtist"],
        "album": details["album"],
        "disc": details["disc"],
        "track": details["track"],
        "title": details["title"],
        "year": details["year"],
    }


def listAudioFiles(directory: str, recursive: bool) -> List[str]:
    """Every audio file under the directory, or only those directly in it when not recursive."""
    found = []
    for root, dirs, files in os.walk(directory):
        dirs.sort()
        for name in sorted(files):
            if file_types.isAudio(name) and not name.startswith("."):
                found.append(os.path.join(root, name))
        if not recursive:
            break
    return found


def scanFiles(paths: List[str], trackedPaths: Set[str]) -> Tuple[List[Dict[str, Any]], int]:
    """The details of each given file not tracked yet, and how many tracked files were skipped."""
    scanned, skipped = [], 0
    for path in paths:
        if library_paths.resolvePath(path) in trackedPaths:
            skipped += 1
            continue
        scanned.append(scanFile(path))
    return scanned, skipped


async def trackedAudioPaths(conn: asyncpg.Connection) -> Set[str]:
    """The resolved paths of every audio file the music library tracks. Paths resolve in a thread."""
    rows = await conn.fetch(
        "SELECT file_path FROM tracks WHERE file_path IS NOT NULL "
        "UNION SELECT file_path FROM media_files WHERE media_type IN ('artist', 'album', 'track')"
    )
    paths = [row["file_path"] for row in rows]
    return await asyncio.to_thread(lambda: {library_paths.resolvePath(path) for path in paths})


# Grouping files into albums


def normalizeText(text: Optional[str]) -> str:
    """Text reduced for comparison, lowercased with punctuation and a leading "the" removed."""
    value = (text or "").casefold().replace("&", " and ")
    value = NON_WORD.sub(" ", value).strip()
    if value.startswith("the "):
        value = value[4:]
    return " ".join(value.split())


def similarity(first: Optional[str], second: Optional[str]) -> float:
    """How alike two texts are, from 0 to 1, after normalizeText."""
    left, right = normalizeText(first), normalizeText(second)
    if not left or not right:
        return 0.0
    return SequenceMatcher(None, left, right).ratio()


def titleSimilarity(first: Optional[str], second: Optional[str]) -> float:
    """
    How alike two titles are, the higher of the full titles and the titles without bracketed
    parts or a " - " suffix, so "Song (Remastered)" still matches "Song".
    """

    def core(title: Optional[str]) -> str:
        return BRACKETED.sub("", (title or "").split(" - ")[0]).strip() or (title or "")

    return max(similarity(first, second), similarity(core(first), core(second)))


def mostCommon(values: List[Any]) -> Any:
    """The value given most often, ignoring empty ones, or None when all are empty."""
    present = [value for value in values if value]
    return Counter(present).most_common(1)[0][0] if present else None


def isCompilation(files: List[Dict[str, Any]]) -> bool:
    """Whether the files carry no album artist and more than one track artist."""
    if any(f.get("album_artist") for f in files):
        return False
    return len({normalizeText(f.get("artist")) for f in files if f.get("artist")}) > 1


def albumFromFiles(files: List[Dict[str, Any]], key: Optional[str] = None) -> Dict[str, Any]:
    """
    One album holding the given files in disc and track order, with the artist, title and year
    most of its files carry. Files of several track artists without an album artist form a
    compilation, named Various Artists.
    """
    members = sorted(
        files, key=lambda f: (f.get("disc") or 1, f.get("track") or 0, (f.get("file_name") or f["file_path"]).lower())
    )
    folders = [os.path.dirname(member["file_path"]) for member in members]
    paths = "\0".join(member["file_path"] for member in members)
    compilation = isCompilation(members)
    artist = VARIOUS_ARTISTS if compilation else None
    return {
        "key": key or hashlib.sha1(paths.encode()).hexdigest()[:16],
        "artist": artist
        or mostCommon([m.get("album_artist") for m in members])
        or mostCommon([m.get("artist") for m in members]),
        "album": mostCommon([m.get("album") for m in members]),
        "year": mostCommon([m.get("year") for m in members]),
        "folder": os.path.commonpath(folders) if len(set(folders)) > 1 else folders[0],
        "compilation": compilation,
        "files": members,
    }


def albumFolderOf(path: str) -> str:
    """The album folder holding a file, above a CD or Disc folder when there is one."""
    folder = os.path.dirname(path)
    if DISC_FOLDER.match(os.path.basename(folder)):
        return os.path.dirname(folder)
    return folder


def groupAlbums(files: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Files grouped into albums. A file with an album artist groups by that artist and the album
    title. Files without one group by album folder and title first, and a group whose track
    artists all agree then joins the files of that artist and title from other folders. A
    group with several track artists stays one compilation. A file without an album title
    groups by its folder. Each album lists its files in disc and track order.
    """
    groups: Dict[Tuple[str, ...], List[Dict[str, Any]]] = {}
    byFolder: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for scanned in files:
        if not scanned.get("album"):
            groups.setdefault(("folder", os.path.dirname(scanned["file_path"])), []).append(scanned)
        elif scanned.get("album_artist"):
            key = ("artist", normalizeText(scanned["album_artist"]), normalizeText(scanned["album"]))
            groups.setdefault(key, []).append(scanned)
        else:
            byFolder.setdefault((albumFolderOf(scanned["file_path"]), normalizeText(scanned["album"])), []).append(
                scanned
            )

    for (folder, albumKey), members in byFolder.items():
        if isCompilation(members):
            groups.setdefault(("compilation", folder, albumKey), []).extend(members)
        else:
            artistKey = normalizeText(mostCommon([m.get("artist") for m in members]))
            groups.setdefault(("artist", artistKey, albumKey), []).extend(members)

    albums = [
        albumFromFiles(members, hashlib.sha1("\0".join(key).encode()).hexdigest()[:16])
        for key, members in groups.items()
    ]
    albums.sort(key=lambda album: ((album["artist"] or "").lower(), (album["album"] or "").lower()))
    return albums


# Matching albums and tracks to Deezer


def candidateFromDeezer(entry: Dict[str, Any], score: Optional[float] = None) -> Dict[str, Any]:
    """A Deezer album from a search result or an album lookup, in the shape the review lists."""
    artist = entry.get("artist") or {}
    release = entry.get("release_date") or ""
    tracks = (entry.get("tracks") or {}).get("data")
    return {
        "deezer_id": entry.get("id"),
        "title": entry.get("title"),
        "artist_name": artist.get("name"),
        "artist_deezer_id": artist.get("id"),
        "cover": entry.get("cover_medium") or entry.get("cover"),
        "year": parseYear(release),
        "nb_tracks": entry.get("nb_tracks") or (len(tracks) if tracks else None),
        "record_type": entry.get("record_type"),
        "score": round(score, 3) if score is not None else None,
    }


def scoreCandidate(album: Dict[str, Any], entry: Dict[str, Any]) -> float:
    """How well a Deezer album fits a scanned album, weighted over title, artist and track count."""
    titleScore = titleSimilarity(album.get("album"), entry.get("title"))
    artistName = (entry.get("artist") or {}).get("name")
    artistScore = similarity(album.get("artist"), artistName) if album.get("artist") else NEUTRAL_PART_SCORE
    fileCount = len(album.get("files") or [])
    trackCount = entry.get("nb_tracks")
    if trackCount and fileCount:
        trackScore = 1 - abs(trackCount - fileCount) / max(trackCount, fileCount)
    else:
        trackScore = NEUTRAL_PART_SCORE
    return TITLE_WEIGHT * titleScore + ARTIST_WEIGHT * artistScore + TRACK_COUNT_WEIGHT * trackScore


def isConfidentMatch(album: Dict[str, Any], entry: Dict[str, Any], score: float) -> bool:
    """Whether a scored candidate is good enough to be the album's match without the admin choosing it."""
    if score < ALBUM_MATCH_THRESHOLD:
        return False
    if album.get("artist"):
        return similarity(album["artist"], (entry.get("artist") or {}).get("name")) >= ARTIST_MATCH_FLOOR
    return True


async def rankCandidates(album: Dict[str, Any]) -> List[Tuple[float, Dict[str, Any]]]:
    """
    Deezer albums found for a scanned album, best first. The search uses the artist and album
    title, then the album title alone when that finds nothing. A compilation is searched by its
    title alone. An album without a title finds none.
    """
    title = album.get("album")
    if not title:
        return []
    byArtist = album.get("artist") and not album.get("compilation")
    queries = [f"{album['artist']} {title}", title] if byArtist else [title]
    results: List[Dict[str, Any]] = []
    for query in queries:
        results = await deezer_service.search_album(query, limit=SEARCH_LIMIT)
        if results:
            break
    ranked = [(scoreCandidate(album, entry), entry) for entry in results if entry.get("id")]
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return ranked


def deezerTracks(trackEntries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    The tracks of a Deezer album, from its album/{id}/tracks list, with their disc and position.
    A track without a position takes its place in the list, counted per disc.
    """
    tracks = []
    counts: Dict[int, int] = {}
    for entry in trackEntries:
        if not entry.get("id"):
            continue
        disc = entry.get("disk_number") or 1
        counts[disc] = counts.get(disc, 0) + 1
        tracks.append(
            {
                "deezer_id": entry["id"],
                "title": entry.get("title") or "",
                "disc": disc,
                "position": entry.get("track_position") or counts[disc],
                "entry": entry,
            }
        )
    return tracks


def matchFilesToTracks(
    files: List[Dict[str, Any]], tracks: List[Dict[str, Any]]
) -> Tuple[List[Tuple[Dict[str, Any], Dict[str, Any]]], List[Dict[str, Any]]]:
    """
    Pair each file with one track of an album, and return the pairs and the files left over.
    A file takes the track at its disc and track number unless its title is far off that
    track's. The files left then take the unused track their title fits best.
    """
    byNumber = {(track["disc"], track["position"]): track for track in tracks}
    assigned: Dict[int, Dict[str, Any]] = {}
    used: Set[int] = set()

    for index, scanned in enumerate(files):
        number = scanned.get("track")
        track = byNumber.get((scanned.get("disc") or 1, number)) if number else None
        if not track or track["deezer_id"] in used:
            continue
        if scanned.get("title") and titleSimilarity(scanned["title"], track["title"]) < NUMBER_TITLE_FLOOR:
            continue
        assigned[index] = track
        used.add(track["deezer_id"])

    pairs = []
    for index, scanned in enumerate(files):
        if index in assigned or not scanned.get("title"):
            continue
        for track in tracks:
            if track["deezer_id"] in used:
                continue
            score = titleSimilarity(scanned["title"], track["title"])
            if score >= TITLE_MATCH_THRESHOLD:
                pairs.append((score, index, track))
    pairs.sort(key=lambda pair: pair[0], reverse=True)
    for _score, index, track in pairs:
        if index in assigned or track["deezer_id"] in used:
            continue
        assigned[index] = track
        used.add(track["deezer_id"])

    matched = [(files[index], assigned[index]) for index in sorted(assigned)]
    leftover = [scanned for index, scanned in enumerate(files) if index not in assigned]
    return matched, leftover


def applyAlbumMatch(
    album: Dict[str, Any],
    deezerAlbum: Dict[str, Any],
    trackEntries: List[Dict[str, Any]],
    score: Optional[float],
    alternatives: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """A scanned album with its Deezer match, the file of each matched track and the files left over."""
    tracks = deezerTracks(trackEntries)
    matched, leftover = matchFilesToTracks(album["files"], tracks)
    candidate = candidateFromDeezer(deezerAlbum, score)
    candidate["nb_tracks"] = candidate["nb_tracks"] or len(tracks)
    return {
        **album,
        "match": candidate,
        "alternatives": alternatives,
        "tracks": [
            {
                "file_path": scanned["file_path"],
                "deezer_track_id": track["deezer_id"],
                "disc": track["disc"],
                "position": track["position"],
                "title": track["title"],
            }
            for scanned, track in matched
        ],
        "unmatched_files": [scanned["file_path"] for scanned in leftover],
        "matched_track_count": len(matched),
        "total_track_count": len(tracks),
        "match_error": None,
    }


def unmatchedAlbum(album: Dict[str, Any], alternatives: List[Dict[str, Any]], error: Optional[str]) -> Dict[str, Any]:
    """A scanned album without a Deezer match, listing every file as unmatched."""
    return {
        **album,
        "match": None,
        "alternatives": alternatives,
        "tracks": [],
        "unmatched_files": [scanned["file_path"] for scanned in album["files"]],
        "matched_track_count": 0,
        "total_track_count": 0,
        "match_error": error,
    }


async def matchToDeezerAlbum(
    album: Dict[str, Any], deezerAlbumId: int, score: Optional[float] = None, alternatives=None
) -> Dict[str, Any]:
    """A scanned album matched to the given Deezer album. Raises ValueError when Deezer does not know it."""
    deezerAlbum, trackEntries = await fetchDeezerAlbum(deezerAlbumId)
    return applyAlbumMatch(album, deezerAlbum, trackEntries, score, alternatives or [])


async def fetchDeezerAlbum(deezerAlbumId: int) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """
    A Deezer album and its full track list. The track list comes from album/{id}/tracks, the
    list that carries each track's disc, position and ISRC. Raises ValueError when Deezer does
    not know the album.
    """
    deezerAlbum = await deezer_service.get_album(deezerAlbumId)
    if not deezerAlbum or not deezerAlbum.get("id"):
        raise ValueError("Deezer has no album with this id")
    return deezerAlbum, await deezer_service.get_album_tracks(deezerAlbumId)


async def matchAlbum(album: Dict[str, Any]) -> Dict[str, Any]:
    """
    A scanned album with its best confident Deezer match and the other candidates as
    alternatives. An album without a confident candidate has no match and keeps every candidate.
    """
    try:
        ranked = await rankCandidates(album)
        best = next(((score, entry) for score, entry in ranked if isConfidentMatch(album, entry, score)), None)
        bestId = best[1]["id"] if best else None
        alternatives = [candidateFromDeezer(entry, score) for score, entry in ranked if entry["id"] != bestId]
        alternatives = alternatives[:ALTERNATIVE_LIMIT]
        if not best:
            return unmatchedAlbum(album, alternatives, None)
        return await matchToDeezerAlbum(album, bestId, best[0], alternatives)
    except Exception as e:
        return unmatchedAlbum(album, [], f"The Deezer lookup failed because of {e}")


async def matchAlbums(
    albums: List[Dict[str, Any]], onMatched: Optional[Callable[[], Any]] = None
) -> List[Dict[str, Any]]:
    """
    Every scanned album matched to Deezer, with a few lookups running at once. onMatched is
    awaited after each album's lookup, for progress reporting.
    """
    gate = asyncio.Semaphore(LOOKUP_CONCURRENCY)

    async def matchOne(album):
        async with gate:
            matched = await matchAlbum(album)
        if onMatched:
            await onMatched()
        return matched

    return list(await asyncio.gather(*(matchOne(album) for album in albums)))


async def markLibraryAlbums(conn: asyncpg.Connection, albums: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Set in_library on each album whose every matched track already has a file in the library.
    An import of such an album skips all of its files, which happens when a folder imported by
    copy is scanned again.
    """
    trackIds = {track["deezer_track_id"] for album in albums for track in album.get("tracks", [])}
    rows = await conn.fetch(
        "SELECT deezer_id FROM tracks WHERE has_file AND deezer_id = ANY($1::bigint[])", list(trackIds)
    )
    present = {row["deezer_id"] for row in rows}
    for album in albums:
        tracks = album.get("tracks", [])
        album["in_library"] = bool(tracks) and all(track["deezer_track_id"] in present for track in tracks)
    return albums


async def searchAlbums(query: str) -> List[Dict[str, Any]]:
    """Deezer albums for a typed search, for changing an album's match."""
    results = await deezer_service.search_album(query, limit=SEARCH_LIMIT)
    return [candidateFromDeezer(entry) for entry in results if entry.get("id")]


def estimateScan(directory: str) -> Dict[str, Any]:
    """How many audio files a scan of the folder reads and roughly how long it takes."""
    count = len(listAudioFiles(directory, True))
    seconds = count * SECONDS_PER_AUDIO_FILE
    return {
        "audio_file_count": count,
        "estimated_seconds": seconds,
        "estimated_minutes": round(seconds / 60, 1),
    }
