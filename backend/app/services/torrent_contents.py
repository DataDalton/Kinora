"""
Torrent contents for import.

Imports read the torrent's own file list from the download client rather than scanning
the save folder, because every download shares one save folder and a scan would pick up
files that belong to other torrents. Files are then sorted into the main media, extras,
subtitles, images and companion files, and anything on the never-import list is skipped.
"""

import os
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.services.file_types import (
    AUDIO_EXTENSIONS,
    DEFAULT_NEVER_IMPORT,
    DISGUISED_EXECUTABLES,
    EXECUTABLE_EXTENSIONS,
    IMAGE_EXTENSIONS,
    MUSIC_COMPANION_EXTENSIONS,
    SPLIT_ARCHIVE_PATTERN,
    SUBTITLE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    isSampleName,
)
from app.services.extras_detection import EXTRAS_FOLDER_NAMES, KIND_FOLDERS, folderNameFor, suffixKind

# Image names Kinora writes itself. A torrent image with one of these names is renamed so
# it never takes the place of, or gets written through by, Kinora's own artwork.
RESERVED_IMAGE_STEMS = {
    "poster",
    "folder",
    "cover",
    "fanart",
    "backdrop",
    "background",
    "banner",
    "logo",
    "clearart",
    "landscape",
    "thumb",
    "disc",
    "artist",
}

# Advert files that sites add to torrents. Only checked for images and companion files,
# because real videos often carry a site name at the start of the file name.
_adNamePattern = re.compile(
    r"(www\.|https?[:_]|torrents?\s*downloaded|downloaded\s+from|\bvisit\s|\b[\w-]+\.(com|net|xyz|info)\b)",
    re.IGNORECASE,
)


@dataclass
class TorrentFile:
    """One file in a torrent, with its path inside the torrent and on disk."""

    relativePath: str
    absolutePath: str
    size: int

    @property
    def extension(self) -> str:
        return PurePosixPath(self.relativePath).suffix.lower()

    @property
    def stem(self) -> str:
        return PurePosixPath(self.relativePath).stem

    @property
    def parentNames(self) -> List[str]:
        return [part.lower() for part in PurePosixPath(self.relativePath).parts[:-1]]


@dataclass
class SortedContents:
    """A torrent's files sorted by role for import."""

    videos: List[TorrentFile] = field(default_factory=list)
    audio: List[TorrentFile] = field(default_factory=list)
    subtitles: List[TorrentFile] = field(default_factory=list)
    images: List[TorrentFile] = field(default_factory=list)
    companions: List[TorrentFile] = field(default_factory=list)
    skipped: List[TorrentFile] = field(default_factory=list)


def normalizeExtensions(extensions: Optional[Iterable[str]]) -> List[str]:
    """Lowercase extensions and give each a leading dot."""
    normalized = []
    for ext in extensions or []:
        ext = (ext or "").strip().lower()
        if not ext:
            continue
        normalized.append(ext if ext.startswith(".") else f".{ext}")
    return normalized


def neverImportList(profileList: Optional[Iterable[str]]) -> set:
    """The profile's never-import extensions, or the defaults, always joined with the fixed list."""
    chosen = normalizeExtensions(profileList) if profileList is not None else DEFAULT_NEVER_IMPORT
    return set(chosen) | set(EXECUTABLE_EXTENSIONS)


def isNeverImport(torrentFile: TorrentFile, neverImport: set) -> bool:
    """True for files that are skipped regardless of their media role."""
    name = PurePosixPath(torrentFile.relativePath).name
    if torrentFile.extension in neverImport or SPLIT_ARCHIVE_PATTERN.search(name):
        return True
    return hasDisguisedExecutable(name)


def isAdvert(torrentFile: TorrentFile) -> bool:
    """Image or text files whose names are site adverts."""
    return bool(_adNamePattern.search(torrentFile.stem))


def isSample(torrentFile: TorrentFile) -> bool:
    """Sample clips, by file name or by a folder named sample."""
    return isSampleName(torrentFile.stem) or "sample" in torrentFile.parentNames


def hasDisguisedExecutable(name: str) -> bool:
    """Names such as movie.exe.mkv, where an executable extension sits just before the real one."""
    parts = name.lower().split(".")
    return len(parts) >= 3 and parts[-2] in DISGUISED_EXECUTABLES


class TorrentFilesNotReady(Exception):
    """Files the client lists for a torrent are not on disk yet, so the import is retried later."""

    def __init__(self, missing: List[str]):
        self.missing = list(missing)
        super().__init__(describeMissing(self.missing) + " not on disk yet")


def describeMissing(missing: List[str]) -> str:
    """The first missing file and how many more follow it."""
    if not missing:
        return ""
    more = f" and {len(missing) - 1} more" if len(missing) > 1 else ""
    return f"{missing[0]}{more}"


async def getTorrentFiles(client, torrent) -> Tuple[List[TorrentFile], List[str]]:
    """
    The torrent's own files that are on disk, and the relative paths of the selected files
    that are not, such as while the client is still moving them or after one was deleted.
    Paths come from the download client's file list joined to the torrent's save path.
    Files deselected in the client are left out. An empty file list means the client
    returned nothing, and the import fails rather than falling back to scanning the shared
    save folder.
    """
    savePath = torrent.save_path or ""
    entries: List[Dict[str, Any]] = await client.get_torrent_files(torrent.hash)
    files = []
    missing = []
    for entry in entries or []:
        relativePath = (entry.get("name") or "").replace("\\", "/")
        if not relativePath or entry.get("priority", 1) == 0:
            continue
        absolutePath = os.path.normpath(os.path.join(savePath, relativePath))
        # A file list entry can never point outside the torrent's save path.
        if os.path.commonpath([os.path.normpath(savePath), absolutePath]) != os.path.normpath(savePath):
            continue
        if os.path.isfile(absolutePath):
            files.append(TorrentFile(relativePath, absolutePath, int(entry.get("size") or 0)))
        else:
            missing.append(relativePath)
    return files, missing


def sortContents(files: List[TorrentFile], neverImport: set) -> SortedContents:
    """Sort files by role. Never-import files and samples go to skipped."""
    contents = SortedContents()
    for torrentFile in files:
        ext = torrentFile.extension
        if isNeverImport(torrentFile, neverImport):
            contents.skipped.append(torrentFile)
        elif ext in VIDEO_EXTENSIONS:
            (contents.skipped if isSample(torrentFile) else contents.videos).append(torrentFile)
        elif ext in AUDIO_EXTENSIONS:
            contents.audio.append(torrentFile)
        elif ext in SUBTITLE_EXTENSIONS:
            contents.subtitles.append(torrentFile)
        elif ext in IMAGE_EXTENSIONS:
            (contents.skipped if isAdvert(torrentFile) else contents.images).append(torrentFile)
        elif ext in MUSIC_COMPANION_EXTENSIONS:
            (contents.skipped if isAdvert(torrentFile) else contents.companions).append(torrentFile)
        else:
            contents.skipped.append(torrentFile)
    return contents


def extrasFolderFor(torrentFile: TorrentFile) -> Optional[str]:
    """
    The extras folder a video goes to in the library, or None when it is no extra. A video inside
    an extras folder of the torrent keeps that folder's name, and one with a Plex extras suffix
    goes to the folder of its kind.
    """
    for name in reversed(torrentFile.parentNames):
        folder = folderNameFor(name)
        if folder is not None:
            return folder
    kind = suffixKind(PurePosixPath(torrentFile.relativePath).name)
    return KIND_FOLDERS[kind] if kind is not None else None


def extrasPathFor(torrentFile: TorrentFile) -> Optional[str]:
    """
    The path of an extra inside the item folder, its extras folder from extrasFolderFor and the
    folders below that one in the torrent, such as "Featurettes/Animated Shorts/Entanglement.mkv",
    or None when it is no extra.
    """
    folder = extrasFolderFor(torrentFile)
    if folder is None:
        return None
    parts = PurePosixPath(torrentFile.relativePath).parts
    folders, name = parts[:-1], parts[-1]
    below: tuple = ()
    for index in range(len(folders) - 1, -1, -1):
        if folderNameFor(folders[index]) is not None:
            below = folders[index + 1 :]
            break
    return "/".join((folder, *below, name))


def subtitleTag(subtitle: TorrentFile, videoStem: str) -> str:
    """
    The language or label part of a subtitle name, used as the suffix after the renamed
    video. 'Movie.2024.en.forced.srt' for video 'Movie.2024' gives 'en.forced', and
    'Subs/2_English.srt' gives 'English'.
    """
    stem = subtitle.stem
    if stem.lower().startswith(videoStem.lower()):
        tag = stem[len(videoStem) :].strip(" ._-")
    else:
        tag = re.sub(r"^\d+[\s._-]*", "", stem).strip(" ._-")
    tag = re.sub(r"[^\w.\- ]", "", tag).replace(" ", ".")
    return tag


def subtitlesForVideo(video: TorrentFile, subtitles: List[TorrentFile], onlyVideo: bool) -> List[TorrentFile]:
    """
    Subtitles that belong to a video. A subtitle matches when its name starts with the
    video's name, or when it sits in a folder named after the video. When the torrent has
    a single video, every subtitle belongs to it.
    """
    if onlyVideo:
        return list(subtitles)
    videoStem = video.stem.lower()
    matched = []
    for subtitle in subtitles:
        if subtitle.stem.lower().startswith(videoStem) or videoStem in subtitle.parentNames:
            matched.append(subtitle)
    return matched


def safeImageName(image: TorrentFile) -> str:
    """The image's file name, renamed when it collides with an artwork name Kinora writes."""
    stem = image.stem
    if stem.lower() in RESERVED_IMAGE_STEMS:
        stem = f"{stem}-torrent"
    return f"{stem}{image.extension}"


def uniquePath(path: str) -> str:
    """A path that does not exist yet, adding a counter before the extension when needed."""
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    counter = 2
    while os.path.exists(f"{base}.{counter}{ext}"):
        counter += 1
    return f"{base}.{counter}{ext}"


def isUnderPath(path: str, parent: str) -> bool:
    """True when path is parent itself or inside it, comparing resolved real paths."""
    if not path or not parent:
        return False
    realPath = os.path.realpath(path)
    realParent = os.path.realpath(parent)
    try:
        return os.path.commonpath([realPath, realParent]) == realParent
    except ValueError:
        return False
