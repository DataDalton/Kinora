"""
Detection of extras, the featurettes, trailers, deleted scenes and other bonus videos that sit
beside a movie or series.

Two layouts mark a video as an extra, the ones Plex and Jellyfin read:
- a folder named in EXTRAS_FOLDER_NAMES, case ignored, at the item's root or inside a season folder
- a Plex suffix at the end of the file name in the item or season folder, such as
  "Movie (2010)-trailer.mkv"

Each layout maps to a kind. Kinora's own folders named Extras, bonus and special features map
to other, matching Jellyfin, which files its extras folder under the unknown type, and Plex,
which has no generic extras folder and shows anything unsorted as other.

A folder inside an extras folder, such as "Featurettes/Animated Shorts", names a group, which the
Watch detail shows as its own row under the folder's name.

The importer, the library scanner, version discovery and the extras index all ask this module,
so a video counts as an extra in every place or in none. Samples are never extras.

The title matching at the end finds the special an extra really holds, such as a premiere TMDB
lists in season 0 that a release ships as "Featurettes/Spark of Rebellion - Part 1.mkv", and the
episode an extra is about, such as "Inside Droids in Distress" for the episode Droids in Distress.
"""

import os
import re
from difflib import SequenceMatcher
from pathlib import PurePath
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from app.services.file_types import isSampleName, isVideo

TRAILER = "trailer"
FEATURETTE = "featurette"
BEHIND_THE_SCENES = "behindTheScenes"
DELETED_SCENE = "deletedScene"
INTERVIEW = "interview"
SCENE = "scene"
SHORT = "short"
OTHER = "other"

# Every kind in display order, which the Watch detail groups follow.
KIND_ORDER = (TRAILER, FEATURETTE, BEHIND_THE_SCENES, DELETED_SCENE, INTERVIEW, SCENE, SHORT, OTHER)

# Folder names media servers treat as extras, lowercase, with the folder name an imported video
# keeps and its kind.
EXTRAS_FOLDERS = {
    "extras": ("Extras", OTHER),
    "extra": ("Extras", OTHER),
    "featurettes": ("Featurettes", FEATURETTE),
    "featurette": ("Featurettes", FEATURETTE),
    "behind the scenes": ("Behind The Scenes", BEHIND_THE_SCENES),
    "deleted scenes": ("Deleted Scenes", DELETED_SCENE),
    "interviews": ("Interviews", INTERVIEW),
    "scenes": ("Scenes", SCENE),
    "shorts": ("Shorts", SHORT),
    "trailers": ("Trailers", TRAILER),
    "other": ("Other", OTHER),
    "bonus": ("Extras", OTHER),
    "special features": ("Extras", OTHER),
}
EXTRAS_FOLDER_NAMES = {name: folder for name, (folder, _kind) in EXTRAS_FOLDERS.items()}

# Plex file name suffixes and their kinds.
SUFFIX_KINDS = {
    "behindthescenes": BEHIND_THE_SCENES,
    "deleted": DELETED_SCENE,
    "featurette": FEATURETTE,
    "interview": INTERVIEW,
    "scene": SCENE,
    "short": SHORT,
    "trailer": TRAILER,
    "other": OTHER,
}
_SUFFIX_PATTERN = re.compile(r"\s*-(" + "|".join(SUFFIX_KINDS) + r")$", re.IGNORECASE)

# The folder an imported extra of each kind goes to when the torrent gave it no extras folder.
KIND_FOLDERS = {
    TRAILER: "Trailers",
    FEATURETTE: "Featurettes",
    BEHIND_THE_SCENES: "Behind The Scenes",
    DELETED_SCENE: "Deleted Scenes",
    INTERVIEW: "Interviews",
    SCENE: "Scenes",
    SHORT: "Shorts",
    OTHER: "Other",
}

# Season folder names, "Season 1", "Season 01", "Series 2", "S03", and Specials for season 0.
_SEASON_FOLDER = re.compile(r"^(?:season|series|staffel|saison|temporada|s)[\s._-]*(\d{1,4})$", re.IGNORECASE)
_SPECIALS_FOLDER = re.compile(r"^specials?$", re.IGNORECASE)

# Release tags that end the readable part of a name. Everything from the first of them on is dropped.
_RELEASE_JUNK = re.compile(
    r"[\s._\-\[(](?:2160p|1080p|1080i|720p|576p|480p|4k|uhd|bluray|blu-ray|bdrip|brrip|bdremux|remux|web-?dl|"
    r"webrip|web|hdtv|dvdrip|dvd|hdrip|x264|x265|h[\s.]?264|h[\s.]?265|hevc|avc|xvid|aac|ac3|eac3|dts|truehd|"
    r"atmos|hdr10?|dv|10bit|8bit)(?=$|[\s._\-\])])",
    re.IGNORECASE,
)
_BRACKETS = re.compile(r"\[[^\]]*\]|\{[^}]*\}")
_LEADING_NUMBER = re.compile(r"^(\d{1,3})(?:[\s._]*[-.)][\s._]*|[\s_]+)(?=\S)")


def folderKind(name: str) -> Optional[str]:
    """The kind of an extras folder name, case ignored, or None for any other folder."""
    entry = EXTRAS_FOLDERS.get((name or "").strip().lower())
    return entry[1] if entry else None


def folderNameFor(name: str) -> Optional[str]:
    """The folder name an imported video keeps for an extras folder name, or None."""
    return EXTRAS_FOLDER_NAMES.get((name or "").strip().lower())


def suffixKind(fileName: str) -> Optional[str]:
    """The kind a Plex suffix at the end of a video's file name gives, or None without one."""
    stem = PurePath(fileName or "").stem
    match = _SUFFIX_PATTERN.search(stem)
    return SUFFIX_KINDS[match.group(1).lower()] if match else None


def seasonOfFolder(name: str) -> Optional[int]:
    """The season number a season folder name holds, 0 for Specials, or None for any other folder."""
    name = (name or "").strip()
    if _SPECIALS_FOLDER.match(name):
        return 0
    match = _SEASON_FOLDER.match(name)
    return int(match.group(1)) if match else None


def isSample(fileName: str, folders: Iterable[str] = ()) -> bool:
    """True for a sample clip, by its name or by a folder named sample."""
    return isSampleName(PurePath(fileName or "").stem) or any(
        (folder or "").strip().lower() == "sample" for folder in folders
    )


def kindOf(folders: Iterable[str], fileName: str) -> Optional[str]:
    """
    The kind of a video given the folders between the item's root and the file, outermost
    first, or None when it is no extra. The nearest extras folder wins over a suffix. Samples
    are never extras.
    """
    folders = list(folders)
    if isSample(fileName, folders):
        return None
    for folder in reversed(folders):
        kind = folderKind(folder)
        if kind is not None:
            return kind
    return suffixKind(fileName)


def isExtraName(fileName: str) -> bool:
    """True for a video whose file name carries a Plex extras suffix."""
    return suffixKind(fileName) is not None


def isExtraUnder(path: str, root: str) -> bool:
    """True when a file under root sits in an extras folder below root or carries an extras suffix."""
    try:
        relative = os.path.relpath(path, root)
    except ValueError:
        return isExtraName(os.path.basename(path))
    parts = PurePath(relative).parts
    if not parts or parts[0] == "..":
        return isExtraName(os.path.basename(path))
    return kindOf(parts[:-1], parts[-1]) is not None


def countVideos(folder: str) -> int:
    """How many videos a title's folder holds, extras left out. Walks the disk, so handlers run it in a thread."""
    return sum(
        1
        for root, _, files in os.walk(folder)
        for name in files
        if isVideo(name) and not isExtraUnder(os.path.join(root, name), folder)
    )


def isExcludedVersion(fileName: str) -> bool:
    """True for a video in an item or season folder that is never a version of the main file, an extra or a sample."""
    return isExtraName(fileName) or isSample(fileName)


def sortOrderOf(fileName: str) -> Optional[int]:
    """The number a file name starts with, such as 2 for "02 - Opening.mkv", or None."""
    match = _LEADING_NUMBER.match(PurePath(fileName or "").stem)
    return int(match.group(1)) if match else None


def cleanTitle(fileName: str, kind: Optional[str] = None) -> str:
    """
    A readable title from an extra's file name, without the extension, the Plex suffix, a leading
    sort number, bracketed tags or release details such as resolution and codecs. Dots and
    underscores between words become spaces. A name with nothing left gives the kind's label.
    """
    stem = PurePath(fileName or "").stem
    stem = _SUFFIX_PATTERN.sub("", stem)
    stem = _BRACKETS.sub(" ", stem)
    stem = _LEADING_NUMBER.sub("", stem)
    junk = _RELEASE_JUNK.search(stem)
    if junk:
        stem = stem[: junk.start()]
    stem = re.sub(r"(?<!\d)\.(?!\d)|_", " ", stem)
    title = re.sub(r"\s+", " ", stem).strip(" -_.")
    if title:
        return title
    return kindLabel(kind or OTHER, plural=False)


_KIND_LABELS = {
    TRAILER: ("Trailer", "Trailers"),
    FEATURETTE: ("Featurette", "Featurettes"),
    BEHIND_THE_SCENES: ("Behind the scenes", "Behind the scenes"),
    DELETED_SCENE: ("Deleted scene", "Deleted scenes"),
    INTERVIEW: ("Interview", "Interviews"),
    SCENE: ("Scene", "Scenes"),
    SHORT: ("Short", "Shorts"),
    OTHER: ("Extra", "Other extras"),
}


def kindLabel(kind: str, plural: bool = True) -> str:
    singular, many = _KIND_LABELS.get(kind, _KIND_LABELS[OTHER])
    return many if plural else singular


def kindRank(kind: str) -> int:
    """Position of a kind in KIND_ORDER, unknown kinds last."""
    return KIND_ORDER.index(kind) if kind in KIND_ORDER else len(KIND_ORDER)


# A found extra, with its path, kind, season number (None outside a season folder), title, sort order
# and group, the first folder below its extras folder or None for a file directly in it.
FoundExtra = Tuple[str, str, Optional[int], str, Optional[int], Optional[str]]


def _walkExtrasFolder(folder: str, kind: str, season: Optional[int], found: List[FoundExtra]) -> None:
    """Every video under an extras folder, samples left out."""
    for current, dirNames, fileNames in os.walk(folder):
        dirNames[:] = sorted(name for name in dirNames if name.strip().lower() != "sample")
        relative = os.path.relpath(current, folder)
        group = None if relative == os.curdir else PurePath(relative).parts[0].strip() or None
        for name in sorted(fileNames):
            if not isVideo(name) or isSample(name):
                continue
            path = os.path.join(current, name)
            found.append((path, kind, season, cleanTitle(name, kind), sortOrderOf(name), group))


def _scanFolder(folder: str, season: Optional[int], skip: set, found: List[FoundExtra], seasons: bool) -> None:
    """The extras of one item or season folder. seasons also visits the season folders below it."""
    try:
        entries = sorted(os.scandir(folder), key=lambda entry: entry.name)
    except OSError:
        return
    for entry in entries:
        try:
            isDir = entry.is_dir()
            isFile = entry.is_file()
        except OSError:
            continue
        if isDir:
            kind = folderKind(entry.name)
            if kind is not None:
                _walkExtrasFolder(entry.path, kind, season, found)
                continue
            seasonNumber = seasonOfFolder(entry.name) if seasons else None
            if seasonNumber is not None:
                _scanFolder(entry.path, seasonNumber, skip, found, False)
        elif isFile and isVideo(entry.name) and os.path.normpath(entry.path) not in skip and not isSample(entry.name):
            kind = suffixKind(entry.name)
            if kind is not None:
                found.append((entry.path, kind, season, cleanTitle(entry.name, kind), sortOrderOf(entry.name), None))


def findExtras(itemFolder: str, mainFiles: Iterable[str], series: bool) -> List[FoundExtra]:
    """
    Every extra of one movie or series folder, read from disk. mainFiles are the recorded movie
    or episode files, never counted as extras even when their names carry a suffix. A series also
    has its season folders read, and an extra inside one carries that season's number.
    """
    if not itemFolder or not os.path.isdir(itemFolder):
        return []
    found: List[FoundExtra] = []
    _scanFolder(itemFolder, None, {os.path.normpath(path) for path in mainFiles if path}, found, series)
    return found


def libraryPlacement(path: str, sourceFolder: str) -> Optional[Tuple[Optional[int], str]]:
    """
    Where an extra found under a download folder goes inside the item's library folder, as its
    season number (None for the item's own) and its path relative to the item or season folder.
    A file in an extras folder keeps that folder, under the name the library uses, and every
    folder below it. A file with a Plex suffix goes to the folder of its kind. None for a file
    that is no extra.
    """
    parts = PurePath(os.path.relpath(path, sourceFolder)).parts
    if not parts or parts[0] == os.pardir:
        return None
    folders, fileName = parts[:-1], parts[-1]
    if kindOf(folders, fileName) is None:
        return None
    season = None
    for index in range(len(folders) - 1, -1, -1):
        folderName = folderNameFor(folders[index])
        if folderName is not None:
            season = next((seasonOfFolder(name) for name in folders[:index] if seasonOfFolder(name) is not None), None)
            return season, os.path.join(folderName, *folders[index + 1 :], fileName)
    season = next((seasonOfFolder(name) for name in folders if seasonOfFolder(name) is not None), None)
    return season, os.path.join(KIND_FOLDERS[suffixKind(fileName)], fileName)


# Title matching

# A part marker in a title, such as "Part 1", "Pt 2" or "Part.3", with the separator before it.
_PART = re.compile(r"[\s._,:-]*\(?\b(?:part|pt)[\s._-]?(\d{1,2})\b\)?", re.IGNORECASE)
# Least similarity of two titles of the same word count to count as the same title.
TITLE_SIMILARITY = 0.85


def _words(text: Optional[str]) -> List[str]:
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def partOf(title: str) -> Tuple[str, Optional[int]]:
    """A title without its part marker, and the part number, None without one."""
    match = _PART.search(title or "")
    if match is None:
        return title, None
    rest = (title[: match.start()] + " " + title[match.end() :]).strip(" -_.,:")
    return re.sub(r"\s+", " ", rest), int(match.group(1))


def _sameWords(left: List[str], right: List[str]) -> bool:
    """
    Two titles of the same word count that read alike. One word titles must match exactly, and
    so must numbers, so "Episode 2" never reads as "Episode 1".
    """
    if not left or len(left) != len(right):
        return False
    if left == right:
        return True
    if len(left) < 2:
        return False
    if any((a.isdigit() or b.isdigit()) and a != b for a, b in zip(left, right)):
        return False
    return SequenceMatcher(None, " ".join(left), " ".join(right)).ratio() >= TITLE_SIMILARITY


def matchSpecial(title: str, specials: Sequence[Tuple[int, Optional[str]]]) -> Optional[Tuple[int, Optional[int]]]:
    """
    The special an extra holds and its part number, or None. specials are (episode id, title)
    of the season 0 episodes. The extra's title without a part marker must read as one special's
    whole title, so "Inside Spark of Rebellion" never takes the special Spark of Rebellion.
    """
    base, part = partOf(title)
    words = _words(base)
    matches = [episodeId for episodeId, specialTitle in specials if _sameWords(words, _words(specialTitle))]
    return (matches[0], part) if len(matches) == 1 else None


def _windowMatch(words: List[str], titleWords: List[str]) -> bool:
    """Whether titleWords appear in words as one run, exactly or reading alike."""
    width = len(titleWords)
    for start in range(0, len(words) - width + 1):
        if _sameWords(words[start : start + width], titleWords):
            return True
    return False


def matchEpisode(title: str, episodes: Sequence[Tuple[int, Optional[str]]]) -> Optional[int]:
    """
    The episode an extra is about, or None. episodes are (episode id, title). An episode matches
    when its whole title appears in the extra's title, such as Droids in Distress in "Inside Droids
    in Distress". A one word episode title needs the extra's title to be that word and one more,
    so a generic title never links. Among several matches the longest title wins, a tie links none.
    """
    words = _words(partOf(title)[0])
    matches: Dict[int, int] = {}
    for episodeId, episodeTitle in episodes:
        titleWords = _words(episodeTitle)
        if not titleWords or len(titleWords) > len(words):
            continue
        if len(titleWords) == 1 and len(words) > 2:
            continue
        if _windowMatch(words, titleWords):
            matches[episodeId] = len(titleWords)
    if not matches:
        return None
    longest = max(matches.values())
    best = [episodeId for episodeId, width in matches.items() if width == longest]
    return best[0] if len(best) == 1 else None
