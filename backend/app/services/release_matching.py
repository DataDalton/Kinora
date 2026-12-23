"""
Release matching.

Checks that a release is for the item being searched before any quality scoring. A
search for "Alien 1979" returns releases of Aliens, Alien Romulus and unrelated titles
that share a word, and without this check the best-scored one could be downloaded.

Movies need the title itself before the release's year, with only edition words beside it,
and a year within one of the item's year.
Shows and anime need the title itself before the episode, season or date marker, with only a
year, a country or a few packaging words beside it, so "House of the Dragon" is no release of
"House". They also need the wanted season, accepting single episodes of it, season packs,
season ranges that include it, and complete-series packs. Anime also accepts absolute episode
numbers, and daily shows the air date. An episode upgrade search sets singleEpisode, which
accepts only releases of that one episode, so a pack never replaces other episodes' files.
Albums need both the artist and the album words.
Every title an item is known by (main, original, and alternative titles) is tried.
"""

import re
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Callable, Iterable, List, Optional, Set, Tuple, Union

from app.services import release_vocab

_stopWords = {"the", "a", "an", "of", "and", "&"}
_yearPattern = re.compile(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)")
_episodePattern = re.compile(r"\bs(\d{1,2})[ ._-]?e(\d{1,4})(?:[ ._-]?e?(\d{1,4}))?\b", re.IGNORECASE)
_seasonRangePattern = re.compile(
    r"\bs(?:eason)?[ ._-]?(\d{1,2})[ ._]*(?:-|to|~)[ ._]*s?(?:eason)?[ ._-]?(\d{1,2})\b", re.IGNORECASE
)
_seasonPattern = re.compile(r"\b(?:s|season[ ._-]?)(\d{1,2})\b(?![ ._-]?e\d)", re.IGNORECASE)
_completePattern = re.compile(r"\b(complete|integrale|all[ ._-]seasons)\b", re.IGNORECASE)
_absoluteEpisodePattern = re.compile(
    r"(?:^|[\s_\-\]])(?:e|ep|episode)?[ ._]?(\d{1,4})(?:v\d)?(?=[\s_\[\(.]|$)", re.IGNORECASE
)
_absoluteRangePattern = re.compile(r"(?:^|[\s_\[\(])(\d{1,4})\s?[-~]\s?(\d{1,4})(?=[\s_\]\).]|$)")
# Other ways a release names one episode, 1x05, Season 1 Episode 5 and a bare E05 or Episode 5.
_crossEpisodePattern = re.compile(r"(?<![a-z0-9])(\d{1,2})x(\d{2,4})(?![a-z0-9])", re.IGNORECASE)
_spelledEpisodePattern = re.compile(
    r"\bs(?:eason)?[ ._-]*(\d{1,2})[ ._,-]*(?:ep(?:isode)?)[ ._-]*(\d{1,4})\b", re.IGNORECASE
)
_bareEpisodePattern = re.compile(r"(?<![a-z0-9])(?:e|ep|episode)[ ._-]?(\d{1,4})(?![a-z0-9])", re.IGNORECASE)
# The air date a daily show's release carries, such as 2026.05.06.
_datePattern = re.compile(
    r"(?<!\d)((?:19|20)\d{2})[ ._-](0[1-9]|1[0-2])[ ._-](0[1-9]|[12]\d|3[01])(?!\d)", re.IGNORECASE
)


@dataclass
class MatchTarget:
    """What a search is looking for, used to reject releases of something else."""

    kind: str  # movie, show, anime or album
    titles: List[str] = field(default_factory=list)
    year: Optional[int] = None
    season: Optional[int] = None
    episode: Optional[int] = None
    # Anime episode number counted from the first episode of the series, for releases
    # numbered absolutely. When None, episode is used.
    absoluteEpisode: Optional[int] = None
    # Accept only a release of the single episode, never a pack, range or batch.
    singleEpisode: bool = False
    # Further check on a whole release after the title match, such as the episode upgrade
    # check that every episode a pack would replace gets a better file. True keeps it.
    releaseCheck: Optional[Callable[[object], bool]] = None
    # Every library episode of the series (dicts with season, episode and absolute),
    # used to count the episodes a pack holds. None when not loaded.
    episodes: Optional[List[dict]] = None
    artist: Optional[str] = None
    # What AniList calls an anime, such as TV, OVA or MOVIE.
    animeFormat: Optional[str] = None
    # The item as the mesh names it, such as movie:tmdb:603, for release confirmations.
    mediaKey: Optional[str] = None


def normalize(text: Optional[str]) -> str:
    """
    Lowercase words separated by single spaces, with & read as and and apostrophes dropped.
    A comma between digits is a thousands separator, so "10,000" and "10000" read the same.
    """
    text = re.sub(r"(\d),(\d)", r"\1\2", (text or "").lower()).replace("&", " and ")
    text = re.sub(r"['’`]", "", text)
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


_plainLetters = {"ß": "ss", "æ": "ae", "œ": "oe", "ø": "o", "đ": "d", "ł": "l", "þ": "th", "ð": "d"}
_plainLetterTable = str.maketrans({**_plainLetters, **{k.upper(): v for k, v in _plainLetters.items() if k != "ß"}})


def foldAccents(text: Optional[str]) -> str:
    """Text with accented letters as their plain ones, since release names drop them, as in Pokemon for Pokémon."""
    if not text or text.isascii():
        return text or ""
    decomposed = unicodedata.normalize("NFKD", text.translate(_plainLetterTable))
    return "".join(letter for letter in decomposed if not unicodedata.combining(letter))


def significantWords(title: str) -> List[str]:
    """The words of a title that must all appear in a matching release."""
    return [word for word in normalize(foldAccents(title)).split() if word not in _stopWords]


def titleMatches(releaseTitle: str, title: str) -> bool:
    """
    True when every significant word of the title appears in the release title. Words
    may also appear joined, so "spider man" matches "Spiderman". A title with no
    significant words falls back to its full normalized form.
    """
    words = significantWords(title)
    normalizedRelease = normalize(foldAccents(releaseTitle))
    releaseWords = set(normalizedRelease.split())
    compactRelease = normalizedRelease.replace(" ", "")
    if not words:
        full = normalize(foldAccents(title))
        return bool(full) and full.replace(" ", "") in compactRelease
    return all(word in releaseWords or (len(word) > 2 and word in compactRelease) for word in words)


class TitleIndex:
    """
    Library rows grouped by one word of their title, which finds the rows a release can name
    without comparing it with every title. Each title is normalized once, when the index is built.
    title gives a row's title, or a list of every title the row is known by.
    """

    def __init__(
        self,
        rows: Iterable,
        title: Callable[[object], Union[str, List[str], None]] = lambda row: row["title"],
    ):
        self._byWord: dict = {}
        self._wordless: List[tuple] = []
        for position, row in enumerate(rows):
            known = title(row)
            for name in known if isinstance(known, (list, tuple)) else [known]:
                words = significantWords(name)
                if words:
                    # The longest word is the one the fewest releases hold.
                    self._byWord.setdefault(max(words, key=len), []).append((position, words, row))
                else:
                    compact = normalize(foldAccents(name)).replace(" ", "")
                    if compact:
                        self._wordless.append((position, compact, row))

    def matches(self, releaseTitle: str) -> list:
        """The rows with a title that passes titleMatches for the release, once each, in the order they were given."""
        normalized = normalize(foldAccents(releaseTitle))
        releaseWords = set(normalized.split())
        compact = normalized.replace(" ", "")

        def holds(word: str) -> bool:
            return word in releaseWords or (len(word) > 2 and word in compact)

        found = [(position, row) for position, title, row in self._wordless if title in compact]
        for word, entries in self._byWord.items():
            if holds(word):
                found.extend((position, row) for position, words, row in entries if all(map(holds, words)))
        byPosition = dict(found)
        return [byPosition[position] for position in sorted(byPosition)]


def anyTitleMatches(releaseTitle: str, titles: Iterable[str]) -> bool:
    return any(titleMatches(releaseTitle, title) for title in titles if title)


def namesOtherTitle(fileName: str, target: Optional[MatchTarget]) -> bool:
    """
    True when a file name clearly names a different movie or series than the target. The
    name needs at least two significant words before a year, or before an SxxEyy marker for
    a series, and none of those words may belong to any title the item is known by. A name
    without such a marker, such as a bare episode number or a scene abbreviation, never counts.
    """
    if target is None or not target.titles or target.kind not in ("movie", "show", "anime"):
        return False
    stem = re.sub(r"\.[A-Za-z0-9]{2,4}$", "", re.split(r"[\\/]", fileName or "")[-1])
    markers = [_yearPattern.search(stem)]
    if target.kind in ("show", "anime"):
        markers.append(_episodePattern.search(stem))
    starts = [m.start() for m in markers if m]
    if not starts:
        return False
    words = significantWords(stem[: min(starts)])
    if len(words) < 2 or anyTitleMatches(stem, target.titles):
        return False
    targetWords = {word for title in target.titles for word in significantWords(title)}
    return not set(words) & targetWords


# Words a release may carry between the title and the year without naming another film.
_editionPattern = re.compile("|".join(pattern.pattern for _, pattern in release_vocab.EDITIONS), re.IGNORECASE)
_qualifierWords = {"edition", "version", "uncut", "special", "collectors", "anniversary", "restored", "criterion"}
# Group tags and site names some uploaders put in front of the title.
_leadingTagPattern = re.compile(
    r"^\s*(?:[\[({][^\])}]*[\])}]\s*|(?:www\.)?[a-z0-9-]+\.[a-z]{2,4}\s*[-_]\s*)", re.IGNORECASE
)
_akaPattern = re.compile(r"\baka\b", re.IGNORECASE)


def _releaseName(releaseTitle: str) -> str:
    """The release title with leading group tags and site names removed."""
    name = releaseTitle
    while True:
        stripped = _leadingTagPattern.sub("", name, count=1)
        if stripped == name:
            return name
        name = stripped


def _nameIsTitle(name: str, title: str) -> bool:
    """
    True when the name before a release's year is the title itself. Edition words such as
    Extended or Director's Cut may sit beside it, and any other word means another film,
    so "Spring Breakaway" is no release of "Spring".
    """
    titleWords = set(significantWords(title))
    nameWords = set(significantWords(_editionPattern.sub(" ", name)))
    if not titleWords or not titleWords <= nameWords:
        return False
    return (nameWords - titleWords) <= _qualifierWords


def movieTitleMatches(releaseTitle: str, title: str) -> bool:
    """
    True when the release names this film. The words before one of the release's years
    must be the title, or one of the names joined by AKA. A title holding a year itself, such
    as Blade Runner 2049, is read up to the later year. A release with no year falls back to
    finding every title word in it.
    """
    if not titleMatches(releaseTitle, title):
        return False
    name = _releaseName(releaseTitle)
    marks = list(_yearPattern.finditer(name))
    if not marks:
        return True
    for mark in marks:
        before = name[: mark.start()]
        if any(_nameIsTitle(part, title) for part in _akaPattern.split(before) if part.strip()):
            return True
    return False


# A country beside a show's name tells apart the versions of a format, as in The Office US.
_countryWords = {"us": "us", "usa": "us", "uk": "uk", "gb": "uk", "au": "au", "ca": "ca", "nz": "nz", "ie": "ie"}
# Packaging words that may follow a series name without naming another series.
_seriesSuffixWords = {
    *("complete", "uncensored", "uncut", "remastered", "extended", "batch", "bd", "tv", "dubbed", "subbed"),
    *("proper", "repack", "miniseries", "mini", "integrale", "series", "seasons", "all", "collection", "boxset"),
    # Streaming services, which some releases name before the season.
    *("amzn", "nf", "dsnp", "hmax", "hulu", "atvp", "pcok", "pmtp"),
}
# Packaging words that may follow the name of a one episode anime, such as a film or an OVA.
_wholeAnimeSuffixWords = {"movie", "film", "ova", "ona", "oad", "special", "gekijouban"}
# Formats AniList lists apart from the TV series, whose releases may name the format.
_separateAnimeFormats = {"MOVIE", "SPECIAL", "OVA", "ONA"}
# Studio names some titles start with and others leave out, as in Marvel's Daredevil.
_brandWords = {"marvel", "marvels", "dc", "dcs", "disney", "disneys"}
_ordinalSeasonPattern = re.compile(r"\b\d{1,2}(?:st|nd|rd|th)[ ._-]+season\b", re.IGNORECASE)
# An episode number set off by a dash, the way fansub releases write it.
_dashEpisodePattern = re.compile(
    r"[ _][-–][ _]*(?:e|ep|episode)?[ ._]?\d{1,4}(?:v\d)?(?=[\s_\[\](.~-]|$)", re.IGNORECASE
)
# Words that only describe the file, which end the name when nothing else does.
_fileWordPattern = re.compile(
    r"(?<![a-z0-9])(?:(?:480|540|576|720|1080|1440|2160|4320)[pi]?|4k|uhd|web[ ._-]?(?:dl|rip)|blu[ ._-]?ray|"
    r"b[dr][ ._-]?rip|hdtv|pdtv|dvd[ ._-]?rip|[xh][ ._]?26[45]|hevc|xvid|av1)(?![a-z0-9])",
    re.IGNORECASE,
)


def _nameWords(name: str) -> List[str]:
    """The words of a series name for comparison, with U.S. read as us, and every word kept when all are stop words."""
    text = normalize(foldAccents(name))
    # Initials read as one word, so S.W.A.T. is SWAT and U.S. is US.
    words = re.sub(r"\b[a-z](?: [a-z])+\b", lambda match: match.group(0).replace(" ", ""), text).split()
    return [word for word in words if word not in _stopWords] or words


def _withoutBrand(words: List[str]) -> List[str]:
    return words[1:] if len(words) > 1 and words[0] in _brandWords else words


def _splitNameSuffix(words: List[str]) -> Tuple[List[str], Optional[int], Optional[str]]:
    """A title's words without a closing year and country, with the two that were there."""
    year = country = None
    while len(words) > 1:
        last = words[-1]
        if year is None and _yearPattern.fullmatch(last):
            year = int(last)
        elif country is None and last in _countryWords:
            country = _countryWords[last]
        else:
            break
        words = words[:-1]
    return words, year, country


def _seriesNameIs(name: str, title: str, target: MatchTarget) -> bool:
    """
    True when the name before a release's episode marker is this title. Words may be joined
    differently, as in Spiderman for Spider-Man. A year, a country and packaging words may
    follow the title. The year has to be within one of the item's, and a country may not
    differ from the one the title carries.
    """
    words = _nameWords(name)
    titleWords = _nameWords(title)
    if not words or not titleWords:
        return False
    full = {"".join(titleWords), "".join(_withoutBrand(titleWords))}
    base, titleYear, titleCountry = _splitNameSuffix(titleWords)
    bare = {"".join(base), "".join(_withoutBrand(base))}
    ownFormat = (target.animeFormat or "").upper() in _separateAnimeFormats
    suffixes = _seriesSuffixWords | (_wholeAnimeSuffixWords if ownFormat or isOneEpisodeAnime(target) else set())
    year = country = None
    while words:
        joined = {"".join(words), "".join(_withoutBrand(words))}
        yearOk = year is None or not (titleYear or target.year) or abs(year - (titleYear or target.year)) <= 1
        countryOk = not (country and titleCountry) or country == titleCountry
        if yearOk and countryOk and joined & (full | bare):
            return True
        last = words[-1]
        if _yearPattern.fullmatch(last):
            year = int(last)
        elif last in _countryWords:
            country = _countryWords[last]
        elif last not in suffixes:
            return False
        words = words[:-1]
    return False


def isOneEpisodeAnime(target: MatchTarget) -> bool:
    """Whether the target is an anime of a single episode, such as a film or an OVA, whose releases carry no number."""
    return target.kind == "anime" and target.episodes is not None and len(target.episodes) == 1


def _seriesNames(releaseTitle: str, target: MatchTarget) -> List[str]:
    """
    The texts of a release that can be the series name, each reaching from the start to a
    season, episode or date marker, or to an absolute number for anime. A release with none of
    those is read up to its first bracket or file word. Names joined by AKA, a slash or a bar,
    and one in parentheses beside another, are given separately as well.
    """
    names = []
    for text in dict.fromkeys((_releaseName(releaseTitle), releaseTitle)):
        patterns = [
            *(_episodePattern, _seasonRangePattern, _seasonPattern, _ordinalSeasonPattern, _datePattern),
            _bareEpisodePattern,
        ]
        ends = [match.start() for pattern in patterns for match in pattern.finditer(text)]
        fileEnds = [match.start() for match in (_fileWordPattern.search(text), re.search(r"[\[{]", text[1:])) if match]
        described = text[: min(fileEnds)] if fileEnds else text
        if target.kind == "anime":
            ends.extend(match.start() for match in _dashEpisodePattern.finditer(text))
            # A single digit before the dash is a sequel's number, as in Overlord 2 - 05.
            ends.extend(
                match.start() for match in _absoluteRangePattern.finditer(described) if len(match.group(1)) > 1
            )
            # Without a dash only the last number is the episode, so the 2 of a sequel stays in its name.
            numbers = list(_absoluteEpisodePattern.finditer(re.sub(r"\([^)]*\)?", _blank, described)))
            if numbers:
                ends.append(numbers[-1].start())
        if not ends or isOneEpisodeAnime(target):
            ends.append(len(described))
        names.extend(text[:end] for end in ends if end > 0)
    found = []
    for name in dict.fromkeys(names):
        found.append(name)
        # A film or an OVA has no episode number, so a dash in its name parts two titles.
        apart = r"\baka\b|\s[/|]\s" + (r"|\s[-–]\s" if isOneEpisodeAnime(target) else "")
        parts = [part for part in re.split(apart, name, flags=re.IGNORECASE) if part.strip()]
        for part in parts:
            found.append(part)
            inside = re.findall(r"\(([^)]*)\)", part)
            if inside:
                found.append(re.sub(r"\([^)]*\)", " ", part))
                found.extend(text for text in inside if not _yearPattern.fullmatch(text.strip()))
    return list(dict.fromkeys(found))


def _blank(match) -> str:
    """The matched text replaced by as many spaces, so positions after it stay the same."""
    return " " * len(match.group(0))


def seriesTitleMatches(releaseTitle: str, target: MatchTarget) -> bool:
    """True when a release names this show or anime by one of its titles, see _seriesNameIs."""
    releaseTitle, target = ownSeason(canonicalEpisodes(releaseTitle, target.kind), target)
    names = _seriesNames(releaseTitle, target)
    return any(_seriesNameIs(name, title, target) for title in target.titles if title for name in names)


def canonicalEpisodes(releaseTitle: str, kind: str) -> str:
    """
    A release title with 1x05 and Season 1 Episode 5 written as S01E05, so every check reads one
    form. A show's bare E05 is an episode of its only season. An anime name written with dots
    has spaces instead, since an absolute number is only told apart from audio channels and
    codecs by the spaces around it.
    """

    def marker(match) -> str:
        return f"S{int(match.group(1)):02d}E{int(match.group(2)):02d}"

    title = releaseTitle
    if not _episodePattern.search(title):
        for pattern in (_crossEpisodePattern, _spelledEpisodePattern):
            title = pattern.sub(marker, title)
    if kind == "show" and not _episodePattern.search(title) and not _seasonPattern.search(title):
        title = _bareEpisodePattern.sub(lambda match: f"S01E{int(match.group(1)):02d}", title, count=1)
    if kind == "anime" and " " not in title:
        title = re.sub(r"\b(ddp?|aac|e?ac3|flac|dts|opus)[ ._]?\d[ ._]\d\b", r"\1", title, flags=re.IGNORECASE)
        title = re.sub(r"\b([xh])\.(26[45])\b", r"\1\2", title, flags=re.IGNORECASE)
        title = re.sub(r"[._]", " ", title)
    return title


# The season a title ends with, as in Season 2, 2nd Season, S2 or a bare 2.
_titleSeasonPattern = re.compile(
    r"[\s:,-]*\b(?:season[ ._-]?(\d{1,2})|(\d{1,2})(?:st|nd|rd|th)[ ._-]season|s(\d{1,2})|([2-9]))\s*$", re.IGNORECASE
)


def ownSeason(releaseTitle: str, target: MatchTarget) -> Tuple[str, MatchTarget]:
    """
    A release and target with the anime's own season taken out of both. AniList lists every
    season as an anime of its own, numbered from episode 1, so for the title Overlord Season 2 the
    releases Overlord S2 - 05 and Overlord S02E05 are its episode 5. A release without that
    season's marker is returned unchanged.
    """
    if target.kind != "anime":
        return releaseTitle, target
    seasons = {}
    for title in target.titles:
        match = _titleSeasonPattern.search(title or "")
        if match and title[: match.start()].strip():
            seasons[title] = (int(next(group for group in match.groups() if group)), title[: match.start()].strip())
    for season in sorted({number for number, _base in seasons.values() if number > 1}):
        found = []

        def drop(match) -> str:
            found.append(match)
            return " "

        text = re.sub(
            rf"\bs0?{season}[ ._-]?e(\d{{1,4}})\b",
            lambda m: found.append(m) or f"S01E{m.group(1)}",
            releaseTitle,
            flags=re.I,
        )
        text = re.sub(
            rf"\b(?:s|season[ ._-]?)0?{season}\b(?![ ._-]?e\d)|\b{season}(?:st|nd|rd|th)[ ._-]season\b",
            drop,
            text,
            flags=re.I,
        )
        if found:
            # The episode dash may directly follow the marker that was taken out.
            text = re.sub(r" {2,}", " ", text)
            return text, replace(target, titles=[base for number, base in seasons.values() if number == season])
    return releaseTitle, target


def releaseDate(releaseTitle: str) -> Optional[date]:
    """The air date in a daily show's release or file name, or None. A name with a season and episode has none."""
    if _episodePattern.search(canonicalEpisodes(releaseTitle, "show")):
        return None
    match = _datePattern.search(releaseTitle or "")
    if match is None:
        return None
    try:
        return date(*(int(part) for part in match.groups()))
    except ValueError:
        return None


def episodesOn(episodes: Optional[List[dict]], airDate: Optional[date]) -> List[dict]:
    """The library episodes that aired on a date."""
    return [e for e in episodes or [] if airDate is not None and e.get("air_date") == airDate]


def fileNamesOtherTitle(fileName: str, releaseTitle: Optional[str], target: Optional[MatchTarget]) -> bool:
    """
    True when a downloaded video belongs to another title than the item it was downloaded for,
    so it goes to the manual import queue. A file that carries the title is accepted. One whose
    name holds the title among other words, as House of the Dragon does for House, or shares no
    word with it, is another title. A short name such as got.s01e01 says too little on its own,
    so the release it came from decides. That release also decides for a file that holds the title
    among other words, since those can be a group tag or an episode title.
    """
    if target is None or not target.titles or target.kind not in ("movie", "show", "anime"):
        return False
    if target.kind == "movie":
        return namesOtherTitle(fileName, target)
    releaseIsTarget = bool(releaseTitle) and seriesTitleMatches(releaseTitle, target)

    def verdict(text: str) -> Optional[bool]:
        """Whether a name is another title, or None when it does not say."""
        stem = re.sub(r"\.[A-Za-z][A-Za-z0-9]{1,3}$", "", re.split(r"[\\/]", text or "")[-1])
        if seriesTitleMatches(stem, target):
            return False
        names = [name for name in _seriesNames(canonicalEpisodes(stem, target.kind), target) if _nameWords(name)]
        if not names or names == [stem]:
            return None
        # An episode title may stand between the series name and its number.
        if any(
            _seriesNameIs(name.split(" - ")[0], title, target) for name in names for title in target.titles if title
        ):
            return False
        if namesOtherTitle(stem, target):
            return True
        if releaseIsTarget:
            return None
        nameWords = set(_nameWords(min(names, key=len)))
        return any(set(_nameWords(title)) < nameWords for title in target.titles if title) or None

    decided = verdict(fileName)
    if decided is None:
        decided = verdict(releaseTitle) if releaseTitle else False
    return bool(decided)


@dataclass
class EpisodeNumbers:
    """The episode a release or file name says it is. season is None when the name gives none."""

    season: Optional[int] = None
    episode: Optional[int] = None
    airDate: Optional[date] = None


_namedEpisodePattern = re.compile(r"(?<![0-9])s(\d{1,2})[ ._-]?e(\d{1,4})", re.IGNORECASE)
# An absolute number behind a dash, and one that starts the name, as in 05 - Title.
_dashNumberPattern = re.compile(
    r"(?:^|\s)[-–]\s*(?:e|ep|episode)?[ .]?(\d{1,4})(?:v\d)?(?!\.\d(?!\d))(?=[\s_\[(.~–-]|$)", re.IGNORECASE
)
_leadingNumberPattern = re.compile(r"^\s*(\d{1,4})(?:v\d)?\s*(?:[-–]|$)")
_halfEpisodePattern = re.compile(r"(?:^|\s)[-–]\s*(?:e|ep|episode)?[ .]?\d{1,4}\.5(?=[\s_\[(]|$)", re.IGNORECASE)
_batchRangePattern = re.compile(r"(?<!\d)(\d{1,4})[-~](\d{1,4})(?!\d)")


def readEpisode(name: str, target: Optional[MatchTarget] = None) -> EpisodeNumbers:
    """
    The one episode a release or a file without its extension names, from SxxEyy, 1x05, an air
    date or an absolute number of up to four digits. With a target, a number inside one of its
    titles is left out, and an anime's own season counts as its only one. A batch of episodes, a
    half episode such as the recap 13.5 and a name without a number give none.
    """
    kind = target.kind if target is not None else "anime"
    text = canonicalEpisodes(re.sub(r"_+", " ", name or ""), kind)
    titles: List[str] = []
    if target is not None:
        text, target = ownSeason(text, target)
        titles = target.titles
    marker = _namedEpisodePattern.search(text)
    if marker:
        return EpisodeNumbers(season=int(marker.group(1)), episode=int(marker.group(2)))
    airDate = releaseDate(text)
    if airDate is not None:
        return EpisodeNumbers(airDate=airDate)

    season = _seasonPattern.search(text)
    seasonNumber = int(season.group(1)) if season else None
    title = _stripAnimeTags(text, titles)
    if _halfEpisodePattern.search(re.sub(r"_+", " ", name or "")):
        return EpisodeNumbers(season=seasonNumber)
    batch = _batchRangePattern.search(title)
    if batch and int(batch.group(1)) < int(batch.group(2)):
        return EpisodeNumbers(season=seasonNumber)
    for pattern in (_bareEpisodePattern, _dashNumberPattern, _leadingNumberPattern):
        for match in pattern.finditer(title):
            if pattern is _bareEpisodePattern or not _yearPattern.fullmatch(match.group(1)):
                return EpisodeNumbers(season=seasonNumber, episode=int(match.group(1)))
    # A single digit without a dash is more often a sequel or a part than an episode.
    numbers = [n for n in _absoluteEpisodePattern.findall(title) if len(n) > 1 and not _yearPattern.fullmatch(n)]
    return EpisodeNumbers(season=seasonNumber, episode=int(numbers[-1]) if numbers else None)


def _yearsIn(releaseTitle: str) -> List[int]:
    return [int(year) for year in _yearPattern.findall(releaseTitle)]


def _movieYearMatches(releaseTitle: str, target: MatchTarget) -> bool:
    """A release without a year is accepted. A release with years needs one within one of the item's year."""
    if not target.year:
        return True
    years = _yearsIn(releaseTitle)
    if not years:
        return True
    return any(abs(year - target.year) <= 1 for year in years)


def _seasonMatches(releaseTitle: str, target: MatchTarget) -> bool:
    """Single episodes of the wanted season, packs and ranges that include it, and complete packs."""
    if target.season is None:
        return True
    for match in _episodePattern.finditer(releaseTitle):
        if int(match.group(1)) == target.season:
            if target.episode is None:
                return True
            first = int(match.group(2))
            last = int(match.group(3)) if match.group(3) else first
            if first <= target.episode <= last:
                return True
    if _episodePattern.search(releaseTitle):
        # Episodes of some other season, or another episode of this one.
        return False
    airDate = releaseDate(releaseTitle) if target.kind == "show" else None
    if airDate is not None:
        return any(
            e.get("season") == target.season and target.episode in (None, e.get("episode"))
            for e in episodesOn(target.episodes, airDate)
        )
    for match in _seasonRangePattern.finditer(releaseTitle):
        if int(match.group(1)) <= target.season <= int(match.group(2)):
            return True
    seasons = [int(s) for s in _seasonPattern.findall(releaseTitle)]
    if seasons:
        return target.season in seasons
    if _seasonRangePattern.search(releaseTitle):
        return False
    if _completePattern.search(releaseTitle):
        return True
    # No season marker at all. Anime batches often carry none, and a show's single
    # season (a miniseries) is usually named without one.
    return target.kind == "anime" or target.season == 1


def _stripAnimeTags(releaseTitle: str, titles: Iterable[str] = ()) -> str:
    """
    An anime title without bracketed tags, resolutions, codecs and the series name, leaving
    the episode numbers. Removing the series name keeps a number inside it, such as the 8
    in Kaiju No. 8, from being read as an episode or as the start of a range.
    """
    title = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", releaseTitle)
    title = re.sub(r"\b(?:1080|720|540|480|2160|1440)[pi]\b|\b[xh][. ]?26[45]\b", " ", title, flags=re.IGNORECASE)
    title = re.sub(
        r"\b(?:ddp?|aac|e?ac3|flac|dts|opus)[ .]?\d[ .]\d\b|\b10[ -]?bit\b", " ", title, flags=re.IGNORECASE
    )
    # A resolution without its letter is dropped unless a dash marks it as the episode, as in One Piece - 1080.
    title = re.sub(r"(?<![-–] )(?<![eE])\b(?:1080|720|480|2160|1440)\b", " ", title)
    for name in sorted({t for t in titles if t}, key=len, reverse=True):
        words = normalize(name).split()
        if words:
            title = re.sub(r"\b" + r"[\W_]+".join(map(re.escape, words)) + r"\b", " ", title, flags=re.IGNORECASE)
    return title


def _animeEpisodeMatches(releaseTitle: str, target: MatchTarget) -> bool:
    """Absolute numbering for anime, such as 'Frieren - 12' or a batch '01-28'."""
    episode = target.absoluteEpisode or target.episode
    if episode is None:
        return True
    title = _stripAnimeTags(releaseTitle, target.titles)
    for match in _absoluteRangePattern.finditer(title):
        if int(match.group(1)) <= episode <= int(match.group(2)):
            return True
    numbers = [int(n) for n in _absoluteEpisodePattern.findall(title) if not _yearPattern.fullmatch(n)]
    return not numbers or episode in numbers


def _absoluteNumbers(releaseTitle: str, titles: Iterable[str]) -> List[int]:
    """Absolute episode numbers in an anime title, ignoring tags, resolutions, codecs, the series name and years."""
    title = _stripAnimeTags(releaseTitle, titles)
    if _absoluteRangePattern.search(title):
        return []
    return [int(n) for n in _absoluteEpisodePattern.findall(title) if not _yearPattern.fullmatch(n)]


def absoluteNumbers(releaseTitle: str, titles: Iterable[str]) -> List[int]:
    """Absolute episode numbers in an anime release name, such as 12 in 'Frieren - 12'."""
    return _absoluteNumbers(releaseTitle, titles)


def isSingleEpisode(releaseTitle: str, target: MatchTarget) -> bool:
    """
    True when the release holds only the target episode. A release must name the episode
    itself, as one SxxEyy marker with no second episode, or for anime as one absolute
    number. Season packs, ranges, batches and complete packs are rejected.
    """
    if target.episode is None:
        return False
    releaseTitle, target = ownSeason(canonicalEpisodes(releaseTitle, target.kind), target)
    if _completePattern.search(releaseTitle) or _seasonRangePattern.search(releaseTitle):
        return False
    markers = list(_episodePattern.finditer(releaseTitle))
    if markers:
        if len(markers) != 1 or markers[0].group(3):
            return False
        season, episode = int(markers[0].group(1)), int(markers[0].group(2))
        return (target.season is None or season == target.season) and episode == target.episode
    if target.kind != "anime":
        aired = episodesOn(target.episodes, releaseDate(releaseTitle))
        return len(aired) == 1 and (aired[0].get("season"), aired[0].get("episode")) == (target.season, target.episode)
    numbers = set(_absoluteNumbers(releaseTitle, target.titles))
    if not numbers and isOneEpisodeAnime(target):
        return True
    return len(numbers) == 1 and numbers == {target.absoluteEpisode or target.episode}


def coveredEpisodes(releaseTitle: str, target: MatchTarget, episodes: List[dict]) -> Optional[List[dict]]:
    """
    The episodes of a series a release holds, picked from episodes (dicts with season,
    episode and, for anime, absolute). Reads episode markers and ranges, season packs,
    season ranges, anime batches and complete packs. A release with no marker at all is
    taken to hold the whole series. Returns None when the release names episodes in a way
    that cannot be read, so the caller can reject it rather than guess.
    """
    releaseTitle, target = ownSeason(canonicalEpisodes(releaseTitle, target.kind), target)
    if isSingleEpisode(releaseTitle, target):
        return [
            e
            for e in episodes
            if (e.get("season") == target.season and e.get("episode") == target.episode)
            or (target.absoluteEpisode is not None and e.get("absolute") == target.absoluteEpisode)
        ]
    if _completePattern.search(releaseTitle):
        return list(episodes)
    markers = list(_episodePattern.finditer(releaseTitle))
    if markers:
        covered = []
        for marker in markers:
            season, first = int(marker.group(1)), int(marker.group(2))
            last = int(marker.group(3)) if marker.group(3) else first
            covered.extend(e for e in episodes if e.get("season") == season and first <= e.get("episode", -1) <= last)
        return covered
    if target.kind == "show" and releaseDate(releaseTitle) is not None:
        aired = episodesOn(target.episodes or episodes, releaseDate(releaseTitle))
        # Two episodes on one day leave open which of them the release is.
        if len(aired) != 1:
            return None
        pair = (aired[0].get("season"), aired[0].get("episode"))
        return [e for e in episodes if (e.get("season"), e.get("episode")) == pair]
    seasonRange = _seasonRangePattern.search(releaseTitle)
    if seasonRange:
        low, high = int(seasonRange.group(1)), int(seasonRange.group(2))
        return [e for e in episodes if low <= (e.get("season") or 0) <= high]
    seasons = {int(s) for s in _seasonPattern.findall(releaseTitle)}
    if seasons:
        return [e for e in episodes if e.get("season") in seasons]
    if target.kind == "anime":
        # Batches often put their range in parentheses, such as (01-12), so parentheses
        # are opened up rather than dropped like other tags.
        title = _stripAnimeTags(re.sub(r"\(([^)]*)\)", r" \1 ", releaseTitle), target.titles)
        batch = _absoluteRangePattern.search(title)
        if batch:
            low, high = int(batch.group(1)), int(batch.group(2))
            return [e for e in episodes if e.get("absolute") is not None and low <= e["absolute"] <= high]
        if _absoluteNumbers(releaseTitle, target.titles):
            return None
    return list(episodes)


def episodeCount(releaseTitle: str, target: Optional[MatchTarget]) -> Optional[int]:
    """
    How many library episodes a show or anime release holds, read from its name. Returns
    None when the series episodes are not loaded or the name cannot be read, so the
    caller treats the release as one episode.
    """
    if target is None or target.kind not in ("show", "anime") or not target.episodes or not releaseTitle:
        return None
    covered = coveredEpisodes(releaseTitle, target, target.episodes)
    return len(covered) if covered else None


def releaseMatches(releaseTitle: str, target: Optional[MatchTarget]) -> bool:
    """True when the release is for the target item. A missing target accepts everything."""
    if target is None or not releaseTitle:
        return True
    if target.kind == "album":
        artistOk = not target.artist or titleMatches(releaseTitle, target.artist)
        return artistOk and (not target.titles or anyTitleMatches(releaseTitle, target.titles))
    if target.kind == "movie":
        if target.titles and not any(movieTitleMatches(releaseTitle, title) for title in target.titles if title):
            return False
        return _movieYearMatches(releaseTitle, target)
    if target.kind in ("show", "anime"):
        if target.titles and not seriesTitleMatches(releaseTitle, target):
            return False
        releaseTitle, target = ownSeason(canonicalEpisodes(releaseTitle, target.kind), target)
        seasonOk = _seasonMatches(releaseTitle, target)
        # Anime releases without SxxEyy are numbered absolutely, so the episode number
        # (or batch range) decides, alongside any season marker they carry.
        if target.singleEpisode and not isSingleEpisode(releaseTitle, target):
            return False
        if target.kind == "anime" and not _episodePattern.search(releaseTitle):
            return seasonOk and _animeEpisodeMatches(releaseTitle, target)
        return seasonOk
    return not target.titles or anyTitleMatches(releaseTitle, target.titles)


def seasonEpisodeFromQuery(query: str):
    """The season and episode a search query asks for, from SxxEyy, 1x05 or Sxx tokens."""
    query = canonicalEpisodes(query or "", "query")
    match = _episodePattern.search(query)
    if match:
        return int(match.group(1)), int(match.group(2))
    match = re.search(r"\bs(\d{1,2})\b|\bseason\s*(\d{1,2})\b", query or "", re.IGNORECASE)
    if match:
        return int(match.group(1) or match.group(2)), None
    return None, None


def alternativeTitles(metadata) -> List[str]:
    """Alternative titles stored in an item's metadata, under the keys the metadata providers use."""
    if not isinstance(metadata, dict):
        return []
    titles = []
    for key in ("alternative_titles", "alt_titles", "synonyms", "aliases", "also_known_as"):
        value = metadata.get(key)
        if isinstance(value, list):
            titles.extend(v if isinstance(v, str) else (v or {}).get("title", "") for v in value)
    for key in ("title_romaji", "title_english", "title_native", "romaji", "english", "original_title"):
        value = metadata.get(key)
        if isinstance(value, str):
            titles.append(value)
    nested = metadata.get("title")
    if isinstance(nested, dict):
        titles.extend(v for v in nested.values() if isinstance(v, str))
    return [t for t in titles if t]
