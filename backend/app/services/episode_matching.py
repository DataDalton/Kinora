"""
Which episode rows an imported show file belongs to.

The season and episode numbers in the file name decide first. The title in the name only
breaks a tie when the numbers and TMDB disagree:

- A special some sources number as a regular episode, such as a premiere TMDB lists in
  season 0 released as S01E01, moves to the special when the name carries that special's
  title and not the regular episode's title. See specialForTitle.
- An episode TMDB lists once but a release splits in two, such as S02E19 "Twilight of the
  Apprentice 1" and S02E20 "Twilight of the Apprentice 2" for TMDB's single S02E19, becomes
  that episode's parts when the titles match and carry part numbers. See placeFile.

A file naming several episodes, such as S04E15-E16, is recorded on each of them. A file that
is one part of an episode, such as "Part 1", "pt2" or "cd1", is recorded on that episode, and
its library name carries the part suffix of withPart so the player plays the parts in order.
"""

import os
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any, Dict, Iterable, List, Optional

SPECIALS_SEASON = 0

# How a file found its episode, stored in episodes.file_match and listed by the health report.
MATCH_NUMBER = None
MATCH_TITLE = "title"
MATCH_PART = "part"

# A part marker in a file name, such as "Part 1", "pt2", "-part1" or "cd1".
PART_PATTERN = re.compile(r"(?<![a-z0-9])(?:part|pt|cd)[ ._-]?(\d{1,2})(?![0-9])", re.IGNORECASE)
# The suffix a part gets in a library file name, the stacking form media servers read.
PART_SUFFIX = " - pt{part}"
# The part suffix withPart wrote, at the end of a library file's name.
LIBRARY_PART_PATTERN = re.compile(r" - pt(\d{1,2})$")
# Season and episode codes, with any further episodes of a multi-episode file. S04E15-E16,
# S04E15E16 and S04E15-16 name episodes 15 and 16, and so does 4x15-16.
SEASON_EPISODE_PATTERN = re.compile(
    r"[Ss](\d{1,2})[ ._-]?[Ee](\d{1,4})((?:(?:\s*-\s*[Ee]?|[Ee])\d{1,4}(?![0-9A-Za-z]))*)"
)
SEASON_X_PATTERN = re.compile(r"(?<![0-9])(\d{1,2})x(\d{1,3})((?:-\d{1,3}(?![0-9A-Za-z]))*)")
FURTHER_EPISODE_PATTERN = re.compile(r"[Ee]?(\d{1,4})")
# Words that end the title part of a release name.
RELEASE_WORDS = re.compile(
    r"^(?:\d{3,4}p|web(?:-?dl|rip)?|bluray|blu-ray|bdrip|brrip|hdtv|dvdrip|x26[45]|h26[45]|hevc|avc|"
    r"aac|ac3|eac3|dts|ddp?\d?|atmos|10bit|8bit|hdr|hdr10|dv|remux|proper|repack|amzn|nf|dsnp|hmax)$",
    re.IGNORECASE,
)
# A trailing part number on a title, as in "Twilight of the Apprentice 1" or "Farewell (2)".
TRAILING_NUMBER_PATTERN = re.compile(r"(?:^|[\s._-])\(?([1-9])\)?\s*$")
# Least similarity between two normalized titles that still counts as the same title.
TITLE_SIMILARITY = 0.85
# A special title shorter than this many words is too generic to move a file onto.
MIN_TITLE_WORDS = 2


@dataclass
class FileRef:
    """What a show file name says about itself."""

    season: Optional[int]
    episodes: List[int]
    part: Optional[int] = None
    title: str = ""


@dataclass
class Placement:
    """The rows a file is recorded on, its part number and how it was matched."""

    season: int
    episodes: List[int]
    part: Optional[int] = None
    how: Optional[str] = MATCH_NUMBER
    extra: Dict[str, Any] = field(default_factory=dict)


def filePart(fileName: str) -> Optional[int]:
    """The part number an explicit marker in a file name gives, or None."""
    match = PART_PATTERN.search(os.path.basename(fileName or ""))
    return int(match.group(1)) if match else None


def libraryPart(path: Optional[str]) -> Optional[int]:
    """The part number of a library file named by withPart, or None for any other file."""
    match = LIBRARY_PART_PATTERN.search(os.path.splitext(os.path.basename(path or ""))[0])
    return int(match.group(1)) if match else None


def withPart(fileName: str, part: Optional[int]) -> str:
    """A library file name with the part suffix before its extension, unchanged without a part."""
    if not part:
        return fileName
    stem, extension = os.path.splitext(fileName)
    return f"{stem}{PART_SUFFIX.format(part=part)}{extension}"


def partBase(path: str) -> str:
    """A library file path without its part suffix, shared by every part of one episode."""
    stem, extension = os.path.splitext(path or "")
    return LIBRARY_PART_PATTERN.sub("", stem) + extension


def firstPart(files: List[Dict[str, Any]], chosen: Dict[str, Any]) -> Dict[str, Any]:
    """The first part among files when chosen is a later part of an episode in parts, else chosen. See app.services.episode_parts."""
    from app.services import episode_parts

    return episode_parts.firstPart(files, chosen)


def nextPartFileId(files: List[Dict[str, Any]], playing: Dict[str, Any]) -> Optional[int]:
    """The media_files id of the part after the playing file, or None when it is no part or the last one. See app.services.episode_parts."""
    from app.services import episode_parts

    return episode_parts.nextPartFileId(files, playing)


def _titleAfter(stem: str, end: int) -> str:
    """
    The episode title in a file stem after its episode code, up to the first release word. A
    square bracket opens the release tags, so the title ends there too.
    """
    words = re.split(r"[\s._]+", stem[end:].split("[", 1)[0].strip(" ._-"))
    title = []
    for word in words:
        if RELEASE_WORDS.match(word.strip("[]()")):
            break
        title.append(word)
    return " ".join(title).strip(" -")


def parseFile(fileName: str) -> Optional[FileRef]:
    """The season, episodes, part and title a show file name carries, or None without an episode number."""
    stem = os.path.splitext(os.path.basename(fileName or ""))[0]
    match = SEASON_EPISODE_PATTERN.search(stem)
    if match is None:
        match = SEASON_X_PATTERN.search(stem)
    if match is None:
        return None
    first = int(match.group(2))
    episodes = [first]
    for number in FURTHER_EPISODE_PATTERN.findall(match.group(3) or ""):
        value = int(number)
        if value > episodes[-1] and value - first < 10:
            episodes.extend(range(episodes[-1] + 1, value + 1))
    return FileRef(
        season=int(match.group(1)),
        episodes=episodes,
        part=filePart(stem),
        title=_titleAfter(stem, match.end()),
    )


def normalTitle(text: Optional[str]) -> str:
    """
    A title reduced for comparison. Case, punctuation and apostrophes go, and so do part
    markers and a trailing part number such as "1" or "(2)".
    """
    text = (text or "").lower().replace("'", "").replace("’", "")
    text = PART_PATTERN.sub(" ", text)
    text = TRAILING_NUMBER_PATTERN.sub(" ", text)
    return " ".join(re.findall(r"[a-z0-9]+", text))


def trailingNumber(title: Optional[str]) -> Optional[int]:
    """The part number a title ends with, as in "Twilight of the Apprentice 1", or None."""
    match = TRAILING_NUMBER_PATTERN.search(title or "")
    return int(match.group(1)) if match else None


def titlesMatch(first: Optional[str], second: Optional[str]) -> bool:
    """Whether two titles are the same after normalTitle, exactly or at least TITLE_SIMILARITY alike."""
    a, b = normalTitle(first), normalTitle(second)
    if not a or not b:
        return False
    return a == b or SequenceMatcher(None, a, b).ratio() >= TITLE_SIMILARITY


def _words(text: Optional[str]) -> List[str]:
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def titleInName(title: Optional[str], fileName: str) -> bool:
    """
    Whether an episode title appears in a file name. The title's words must appear in order,
    either exactly or as a run of the same length that is at least TITLE_SIMILARITY alike.
    """
    titleWords = _words(title)
    if not titleWords:
        return False
    nameWords = _words(os.path.splitext(os.path.basename(fileName))[0])
    target = " ".join(titleWords)
    width = len(titleWords)
    for start in range(0, max(0, len(nameWords) - width) + 1):
        window = " ".join(nameWords[start : start + width])
        if window == target or SequenceMatcher(None, window, target).ratio() >= TITLE_SIMILARITY:
            return True
    return False


async def specialForTitle(conn, showId: int, season, episode, fileName: str) -> Optional[int]:
    """
    The special a regular-numbered file really holds, or None. The file moves to the special
    only when the regular episode exists, the file name carries exactly one special's title
    and does not carry the regular episode's title.
    """
    if not season or episode is None or not fileName:
        return None
    regular = await conn.fetchrow(
        "SELECT title FROM episodes WHERE show_id = $1 AND season_number = $2 AND episode_number = $3",
        showId,
        int(season),
        int(episode),
    )
    if regular is None or titleInName(regular["title"], fileName):
        return None
    specials = await conn.fetch(
        "SELECT episode_number, title FROM episodes WHERE show_id = $1 AND season_number = $2 AND title IS NOT NULL",
        showId,
        SPECIALS_SEASON,
    )
    matches = [
        row["episode_number"]
        for row in specials
        if len(_words(row["title"])) >= MIN_TITLE_WORDS and titleInName(row["title"], fileName)
    ]
    return matches[0] if len(matches) == 1 else None


async def _splitEpisodeTarget(conn, showId: int, season: int, ref: FileRef, batchNames: Iterable[str], fileName: str):
    """
    The TMDB episode and part a file belongs to when a release splits one episode over two
    numbers, or None. The file's title must carry a part number, a marker or a trailing number,
    and match the title of its own episode or of the one before it.

    A file whose own episode has its title keeps that episode. It is a part of it only with a
    part marker, or when another file of the batch has the same title under a number that moves
    onto this episode. So "Twilight of the Apprentice 1" at S02E19 is part 1 when "Twilight of
    the Apprentice 2" sits at S02E20, which TMDB does not list, and a stray suffix such as
    "Empire Day 1" keeps its episode with no part.
    """
    if len(ref.episodes) != 1 or not ref.title:
        return None
    part = ref.part or trailingNumber(ref.title)
    if not part:
        return None
    number = ref.episodes[0]
    rows = {
        row["episode_number"]: row["title"]
        for row in await conn.fetch(
            "SELECT episode_number, title FROM episodes WHERE show_id = $1 AND season_number = $2", showId, season
        )
    }

    def movesOnto(target: int, otherNumber: int, title: str) -> bool:
        """Whether a file numbered otherNumber with this title belongs to target."""
        if otherNumber == target:
            return True
        own = rows.get(otherNumber)
        return (
            otherNumber == target + 1
            and (own is None or not titlesMatch(own, title))
            and titlesMatch(rows.get(target), title)
        )

    if number in rows and titlesMatch(rows[number], ref.title):
        if ref.part:
            return number, ref.part
        for name in batchNames:
            if not name or os.path.basename(name) == os.path.basename(fileName):
                continue
            other = parseFile(name)
            if (
                other is not None
                and len(other.episodes) == 1
                and (other.season if other.season is not None else 1) == season
                and other.episodes[0] != number
                and normalTitle(other.title) == normalTitle(ref.title)
                and (other.part or trailingNumber(other.title)) not in (None, part)
                and movesOnto(number, other.episodes[0], other.title)
            ):
                return number, part
        return None
    if movesOnto(number - 1, number, ref.title):
        return number - 1, part
    return None


async def placeFile(conn, showId: int, fileName: str, batchNames: Iterable[str] = (), season=None, episode=None):
    """
    Where a show file is recorded, as a Placement, or None when its name holds no episode
    number. season and episode override the numbers read from the name, for importers that
    already parsed them. batchNames are the other files imported with it, which tell a split
    episode from a stray number at the end of a title.
    """
    ref = parseFile(fileName)
    if ref is None:
        if episode is None:
            return None
        ref = FileRef(season=season, episodes=[int(episode)], part=filePart(fileName))
    if season is not None and episode is not None and int(episode) != ref.episodes[0]:
        ref = FileRef(season=season, episodes=[int(episode)], part=ref.part, title=ref.title)
    if season is not None:
        ref.season = season
    seasonNumber = ref.season if ref.season is not None else 1

    if len(ref.episodes) == 1:
        special = await specialForTitle(conn, showId, seasonNumber, ref.episodes[0], fileName)
        if special is not None:
            return Placement(SPECIALS_SEASON, [special], ref.part, MATCH_TITLE)
        split = await _splitEpisodeTarget(conn, showId, seasonNumber, ref, batchNames, fileName)
        if split is not None:
            return Placement(seasonNumber, [split[0]], split[1], MATCH_PART)
    return Placement(seasonNumber, ref.episodes, ref.part, MATCH_PART if ref.part else MATCH_NUMBER)


async def noteMatch(conn, showId: int, placement: Placement) -> None:
    """Store how the episodes of a placement took their file, for the health report."""
    await conn.execute(
        "UPDATE episodes SET file_match = $4 WHERE show_id = $1 AND season_number = $2 AND episode_number = ANY($3::int[])",
        showId,
        placement.season,
        placement.episodes,
        placement.how,
    )


def sharedFileStart(chapters: List[Dict[str, Any]], duration: float, index: int, count: int) -> float:
    """
    Where episode index of count episodes sharing one file starts, from the chapter starting
    nearest its share of the duration. Without chapters, or for the first episode, it is 0.
    """
    if index <= 0 or count <= 1 or duration <= 0:
        return 0.0
    starts = [float(chapter["start"]) for chapter in chapters or [] if chapter.get("start") is not None]
    starts = [start for start in starts if 0 < start < duration]
    if not starts:
        return 0.0
    target = duration * index / count
    return min(starts, key=lambda start: abs(start - target))


async def sharedFilePosition(conn, episodeId: int, chapters: List[Dict[str, Any]], duration: float) -> float:
    """The start of an episode inside a file it shares with other episodes, 0 when it has the file alone."""
    rows = await conn.fetch(
        """
        SELECT other.id FROM episodes e
        JOIN episodes other ON other.show_id = e.show_id AND other.file_path = e.file_path
        WHERE e.id = $1 AND e.file_path IS NOT NULL
        ORDER BY other.season_number, other.episode_number
        """,
        episodeId,
    )
    ids = [row["id"] for row in rows]
    if len(ids) <= 1 or episodeId not in ids:
        return 0.0
    return sharedFileStart(chapters, duration, ids.index(episodeId), len(ids))
