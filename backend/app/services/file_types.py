"""
File extension sets shared by import, validation, library scans, renaming and the
profile defaults. Every extension is lowercase with its leading dot.
"""

import os
import re
from typing import Dict, List

VIDEO_EXTENSIONS = frozenset(
    {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".wmv", ".flv", ".webm", ".ts", ".m2ts", ".mpg", ".mpeg"}
)

AUDIO_EXTENSIONS = frozenset(
    {".flac", ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".wma", ".alac", ".ape", ".wv", ".dsf", ".dff"}
)

SUBTITLE_EXTENSIONS = frozenset({".srt", ".ass", ".ssa", ".sub", ".idx", ".sup", ".vtt"})

IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"})

# Files that come with music releases and stay next to the tracks.
MUSIC_COMPANION_EXTENSIONS = frozenset({".lrc", ".cue", ".log", ".pdf", ".m3u", ".m3u8", ".accurip"})

# Checksums, notes and playlists that neither count as media nor fail a torrent.
INFO_EXTENSIONS = frozenset({".nfo", ".txt", ".sfv", ".md5", ".sha1", ".sha256", ".par2", ".pls"})

# Archives and disk images. A torrent whose largest archive is bigger than its largest
# media file is rejected, since the media is then likely a decoy for what is packed inside.
ARCHIVE_EXTENSIONS = frozenset({".rar", ".zip", ".7z", ".tar", ".gz", ".bz2", ".xz", ".iso", ".img", ".bin", ".cab"})

# Executables, scripts and shortcuts. These are never imported, fail validation in every
# mode, and cannot be removed from a profile's never-import list.
EXECUTABLE_EXTENSIONS = (
    ".exe",
    ".bat",
    ".cmd",
    ".sh",
    ".msi",
    ".dll",
    ".scr",
    ".com",
    ".ps1",
    ".vbs",
    ".vbe",
    ".js",
    ".jse",
    ".wsf",
    ".jar",
    ".pif",
    ".hta",
    ".lnk",
    ".url",
    ".reg",
    ".cpl",
    ".msc",
    ".appx",
    ".apk",
    ".app",
    ".dmg",
    ".pkg",
    ".deb",
    ".rpm",
)

# Executable extensions that, placed before the real extension, disguise a program as
# media, such as movie.exe.mkv. Only names that run when opened, so a dotted title such
# as Movie.App.2020.mkv is never mistaken for one.
DISGUISED_EXECUTABLES = frozenset(
    {"exe", "scr", "bat", "cmd", "com", "pif", "msi", "vbs", "js", "jar", "lnk", "hta", "ps1"}
)

# Skipped on import by default and editable per profile. .nfo is skipped because media
# servers read it as item metadata and a torrent's .nfo could replace the correct title.
DEFAULT_NEVER_IMPORT = (
    ".rar",
    ".zip",
    ".7z",
    ".tar",
    ".gz",
    ".bz2",
    ".xz",
    ".cab",
    ".iso",
    ".img",
    ".bin",
    ".torrent",
    ".nfo",
    ".txt",
    ".sfv",
    ".md5",
    ".sha1",
    ".sha256",
    ".par2",
    ".html",
    ".htm",
)

# Extensions a new profile allows for each media type, in the order the profile editor shows them.
VIDEO_ALLOWED_DEFAULT = (
    ".mkv",
    ".mp4",
    ".avi",
    ".m4v",
    ".mov",
    ".wmv",
    ".flv",
    ".webm",
    ".ts",
    ".m2ts",
    ".mpg",
    ".mpeg",
)
AUDIO_ALLOWED_DEFAULT = (
    ".flac",
    ".mp3",
    ".m4a",
    ".aac",
    ".ogg",
    ".opus",
    ".wav",
    ".wma",
    ".alac",
    ".ape",
    ".wv",
    ".dsf",
    ".dff",
)

DEFAULT_ALLOWED: Dict[str, List[str]] = {
    "movie": list(VIDEO_ALLOWED_DEFAULT),
    "show": list(VIDEO_ALLOWED_DEFAULT),
    "anime": list(VIDEO_ALLOWED_DEFAULT),
    "album": list(AUDIO_ALLOWED_DEFAULT),
    "music": list(AUDIO_ALLOWED_DEFAULT),
}

# Files that sit next to a video and leave its folder empty of media once the video is gone.
VIDEO_COMPANION_EXTENSIONS = SUBTITLE_EXTENSIONS | IMAGE_EXTENSIONS | frozenset({".nfo"})

# Files that neither count as media nor fail validation.
VALIDATION_IGNORED = SUBTITLE_EXTENSIONS | IMAGE_EXTENSIONS | MUSIC_COMPANION_EXTENSIONS | INFO_EXTENSIONS

SPLIT_ARCHIVE_PATTERN = re.compile(r"\.(r\d{2}|\d{3}|part\d+\.rar)$", re.IGNORECASE)

# "sample" as a whole word in a file or folder name, so names such as Samples.Of.Life never match.
SAMPLE_NAME_PATTERN = re.compile(r"(^|[\W_])sample([\W_]|$)", re.IGNORECASE)


def extensionOf(name: str) -> str:
    """Lowercase extension of a file name with its leading dot, or an empty string."""
    return os.path.splitext(name or "")[1].lower()


def isVideo(name: str) -> bool:
    return extensionOf(name) in VIDEO_EXTENSIONS


def isAudio(name: str) -> bool:
    return extensionOf(name) in AUDIO_EXTENSIONS


def isSubtitle(name: str) -> bool:
    return extensionOf(name) in SUBTITLE_EXTENSIONS


def isArchive(name: str) -> bool:
    """True for archives, disk images and split archive parts such as .r01 or .part2.rar."""
    return extensionOf(name) in ARCHIVE_EXTENSIONS or bool(SPLIT_ARCHIVE_PATTERN.search(name or ""))


def isSampleName(name: str) -> bool:
    """True when a file or folder name holds the word sample."""
    return bool(SAMPLE_NAME_PATTERN.search(name or ""))
