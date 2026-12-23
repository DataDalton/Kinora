"""
Music tagging service.

Writes standard tags and optionally embeds album artwork and lyrics into audio files
using mutagen. Lyrics are fetched from lrclib.net. Handles FLAC, MP3, MP4/M4A, and
OGG/Opus. All operations are best-effort and never raise to the caller.
"""

import base64
import logging
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import mutagen
from mutagen.flac import FLAC, Picture
from mutagen.mp4 import MP4, MP4Cover
from mutagen.id3 import ID3, ID3NoHeaderError, APIC, USLT, TIT2, TPE1, TPE2, TALB, TDRC, TRCK, TPOS, TCON
from mutagen.oggvorbis import OggVorbis
from mutagen.oggopus import OggOpus

from app.core.http_client import http_get

logger = logging.getLogger(__name__)

_FLAC = {".flac"}
_MP3 = {".mp3"}
_MP4 = {".m4a", ".mp4", ".aac"}
_OGG = {".ogg", ".opus"}


# The tag that holds each detail, by container.
_VORBIS_TAGS = {
    "title": "title",
    "artist": "artist",
    "album": "album",
    "albumartist": "albumartist",
    "date": "date",
    "track": "tracknumber",
    "disc": "discnumber",
    "genre": "genre",
}
_ID3_FRAMES = {
    "title": TIT2,
    "artist": TPE1,
    "album": TALB,
    "albumartist": TPE2,
    "date": TDRC,
    "track": TRCK,
    "disc": TPOS,
    "genre": TCON,
}
_MP4_TAGS = {
    "title": "\xa9nam",
    "artist": "\xa9ART",
    "album": "\xa9alb",
    "albumartist": "aART",
    "date": "\xa9day",
    "track": "trkn",
    "disc": "disk",
    "genre": "\xa9gen",
}
_NUMBER_DETAILS = ("track", "disc")
_LEADING_NUMBER = re.compile(r"\s*0*(\d+)")
# How far apart, in seconds, two copies of one lossy recording may measure.
_SAME_LENGTH_SECONDS = 0.05


def _picture(image_bytes: bytes) -> Picture:
    pic = Picture()
    pic.type = 3  # front cover
    pic.mime = "image/jpeg"
    pic.desc = "Cover"
    pic.data = image_bytes
    return pic


def _open(path: str, extension: str):
    """The tags of an audio file, opened by its extension, or None for a container without tags."""
    if extension in _FLAC:
        return FLAC(path)
    if extension == ".opus":
        return OggOpus(path)
    if extension in _OGG:
        return OggVorbis(path)
    if extension in _MP3:
        try:
            return ID3(path)
        except ID3NoHeaderError:
            return ID3()
    if extension in _MP4:
        return MP4(path)
    return None


def _firstText(value: Any) -> Optional[str]:
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    if isinstance(value, tuple):
        value = value[0]
    return None if value is None else str(value).strip()


def _current(audio, detail: str) -> Optional[str]:
    """The text a file already holds for a detail."""
    if isinstance(audio, ID3):
        frame = audio.get(_ID3_FRAMES[detail].__name__)
        return _firstText(list(frame.text)) if frame is not None else None
    key = _MP4_TAGS[detail] if isinstance(audio, MP4) else _VORBIS_TAGS[detail]
    return _firstText(audio.get(key))


def _says(current: Optional[str], detail: str, value: str) -> bool:
    """
    Whether a file already says the same. A track or disc number may carry its total, such as
    3/12, and a full date holds its year.
    """
    if not current:
        return False
    if detail in _NUMBER_DETAILS:
        number = _LEADING_NUMBER.match(current)
        return bool(number) and number.group(1) == str(int(value))
    if detail == "date":
        return current.startswith(value)
    return current == value


def _write(audio, detail: str, value: str) -> None:
    if isinstance(audio, ID3):
        frame = _ID3_FRAMES[detail]
        audio.setall(frame.__name__, [frame(encoding=3, text=value)])
    elif isinstance(audio, MP4):
        audio[_MP4_TAGS[detail]] = [(int(value), 0)] if detail in _NUMBER_DETAILS else value
    else:
        audio[_VORBIS_TAGS[detail]] = value


def _coverBytes(audio) -> Optional[bytes]:
    """The first picture a file holds."""
    if isinstance(audio, FLAC):
        return audio.pictures[0].data if audio.pictures else None
    if isinstance(audio, ID3):
        pictures = audio.getall("APIC")
        return pictures[0].data if pictures else None
    if isinstance(audio, MP4):
        covers = audio.get("covr")
        return bytes(covers[0]) if covers else None
    blocks = audio.get("metadata_block_picture")
    return Picture(base64.b64decode(blocks[0])).data if blocks else None


def _writeCover(audio, image: bytes) -> None:
    if isinstance(audio, FLAC):
        audio.clear_pictures()
        audio.add_picture(_picture(image))
    elif isinstance(audio, ID3):
        audio.delall("APIC")
        audio.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=image))
    elif isinstance(audio, MP4):
        audio["covr"] = [MP4Cover(image, imageformat=MP4Cover.FORMAT_JPEG)]
    else:
        audio["metadata_block_picture"] = [base64.b64encode(_picture(image).write()).decode("ascii")]


def _currentLyrics(audio) -> Optional[str]:
    if isinstance(audio, ID3):
        frames = audio.getall("USLT")
        return str(frames[0].text).strip() if frames else None
    return _firstText(audio.get("\xa9lyr" if isinstance(audio, MP4) else "lyrics"))


def _writeLyrics(audio, lyrics: str) -> None:
    if isinstance(audio, ID3):
        audio.delall("USLT")
        audio.add(USLT(encoding=3, lang="eng", desc="", text=lyrics))
    else:
        audio["\xa9lyr" if isinstance(audio, MP4) else "lyrics"] = lyrics


def _apply(audio, tags: Dict[str, Any], cover: Optional[bytes], lyrics: Optional[str]) -> bool:
    """Set what a file does not say yet on its opened tags. Returns whether anything changed."""
    changed = False
    for detail in _VORBIS_TAGS:
        value = tags.get(detail)
        if not value or _says(_current(audio, detail), detail, str(value)):
            continue
        _write(audio, detail, str(value))
        changed = True
    if cover and _coverBytes(audio) != cover:
        _writeCover(audio, cover)
        changed = True
    if lyrics and _currentLyrics(audio) != lyrics.strip():
        _writeLyrics(audio, lyrics)
        changed = True
    return changed


def writeTags(path: str, tags: Dict[str, Any], cover: Optional[bytes] = None, lyrics: Optional[str] = None) -> bool:
    """
    Write tags, and optionally cover art as JPEG bytes and plain lyrics, into an audio file. A
    library file can be a hardlink of the file a torrent still seeds, so the change goes to a
    copy that then takes the file's name, and the other link keeps its bytes. A file that already
    says all of it is left as it is, and so stays a hardlink. Returns whether the file was
    replaced. Never raises, and a failure leaves the file untouched.
    """
    extension = Path(path).suffix.lower()
    tags = {**tags, "albumartist": tags.get("albumartist") or tags.get("artist")}
    copy = Path(path).with_name(f".{Path(path).name}.{uuid.uuid4().hex}.partial")
    try:
        audio = _open(path, extension)
        if audio is None or not _apply(audio, tags, cover, lyrics):
            return False
        shutil.copy2(path, copy)
        audio = _open(str(copy), extension)
        _apply(audio, tags, cover, lyrics)
        audio.save(str(copy))
        os.replace(copy, path)
        return True
    except Exception as e:
        logger.warning("Could not tag the audio file %s. %s", path, e)
        return False
    finally:
        try:
            copy.unlink(missing_ok=True)
        except OSError as e:
            logger.warning("Could not remove the partial file %s. %s", copy, e)


def sameAudio(first: str, second: str) -> bool:
    """
    Whether two files hold the same recording under different tags, such as a library file an
    earlier import attempt already tagged. FLAC files compare the checksum of their audio, and
    other formats their length, bit rate and sample rate.
    """
    if Path(first).suffix.lower() != Path(second).suffix.lower():
        return False
    try:
        one, other = mutagen.File(first), mutagen.File(second)
        if one is None or other is None:
            return False
        if isinstance(one, FLAC) and isinstance(other, FLAC):
            return bool(one.info.md5_signature) and one.info.md5_signature == other.info.md5_signature
        return (
            abs(one.info.length - other.info.length) < _SAME_LENGTH_SECONDS
            and getattr(one.info, "bitrate", None) == getattr(other.info, "bitrate", None)
            and getattr(one.info, "sample_rate", None) == getattr(other.info, "sample_rate", None)
        )
    except Exception:
        return False


async def fetch_lyrics(
    artist: str, title: str, album: Optional[str] = None, duration: Optional[int] = None
) -> Tuple[Optional[str], Optional[str]]:
    """
    Fetch lyrics from lrclib.net. Returns (plain_lyrics, synced_lyrics), either may be None.
    """
    if not artist or not title:
        return None, None
    params = {"artist_name": artist, "track_name": title}
    if album:
        params["album_name"] = album
    if duration:
        params["duration"] = int(duration)
    try:
        response = await http_get("https://lrclib.net/api/get", params=params)
        if response.status_code == 200:
            data = response.json()
            return data.get("plainLyrics"), data.get("syncedLyrics")
    except Exception:
        pass
    return None, None
