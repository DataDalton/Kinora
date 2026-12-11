"""
Quick picks and the picker of Watch mode.

A pick filter narrows movies, shows and anime by length, genre, mood, keywords, rating,
whether the profile has seen them and the collection they belong to. Length is a movie's runtime, or the episode length of a show
or anime. A mood stands for a set of genres. Unseen means a movie the profile never finished,
or a series it never played an episode of. Titles come in an order fixed for the day, and a
shuffle draws playable items from the same titles the way the random picks do.

Two quick pick rows sit on the Watch home. Something Under 90 Minutes holds unseen movies of
at most that length, and the second holds unseen titles of the genre the profile watches most.
"""

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.services.library_genres import libraryGenres
from app.services.watch import cards as watchCards
from app.services.watch.cards import Viewer
from app.services.watch.rules import TABLES, VIDEO_TYPES, bind

# Mood key, label and the lower case genre names it stands for.
MOODS: Dict[str, Tuple[str, Tuple[str, ...]]] = {
    "light": ("Light and fun", ("comedy", "family", "animation", "music", "musical", "kids")),
    "thrilling": ("Edge of the seat", ("thriller", "action", "adventure", "action & adventure", "war")),
    "dark": ("Dark and tense", ("horror", "crime", "mystery", "psychological", "suspense")),
    "thoughtful": ("Thoughtful", ("drama", "documentary", "history", "slice of life")),
    "romantic": ("Romantic", ("romance",)),
    "otherworldly": ("Otherworldly", ("science fiction", "fantasy", "sci-fi & fantasy", "sci-fi", "supernatural")),
}
SHORT_MINUTES = 90
MAX_KEYWORDS = 10
MAX_MINUTES = 600
MAX_SHUFFLE = 100
QUICK_SHORT = "quick:short"
QUICK_UNSEEN_PREFIX = "quick:unseen:"


class PickerError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@dataclass
class PickFilter:
    types: List[str] = field(default_factory=lambda: list(VIDEO_TYPES))
    maxMinutes: Optional[int] = None
    genre: Optional[str] = None
    mood: Optional[str] = None
    keywords: List[str] = field(default_factory=list)
    unseen: bool = False
    minRating: Optional[float] = None
    # Condition builder of a collection's items, set by the caller once the collection is loaded.
    collection: Optional[Callable[[str, str, List[Any]], str]] = None


def buildFilter(
    mediaType: Optional[str] = None,
    maxMinutes: Optional[int] = None,
    genre: Optional[str] = None,
    mood: Optional[str] = None,
    keywords: Optional[List[str]] = None,
    unseen: bool = False,
    minRating: Optional[float] = None,
) -> PickFilter:
    """
    A checked filter from request values. mediaType names one type or several separated by
    commas, such as "show,anime". Raises PickerError for values that cannot be used.
    """
    types = list(VIDEO_TYPES)
    if mediaType:
        names = [name.strip() for name in mediaType.split(",") if name.strip()]
        if not names or any(name not in VIDEO_TYPES for name in names):
            raise PickerError(f"mediaType is one or more of {', '.join(VIDEO_TYPES)}.")
        types = [name for name in VIDEO_TYPES if name in names]
    if maxMinutes is not None and not 1 <= maxMinutes <= MAX_MINUTES:
        raise PickerError(f"Length is between 1 and {MAX_MINUTES} minutes.")
    if mood and mood not in MOODS:
        raise PickerError(f"mood is one of {', '.join(MOODS)}.")
    words = []
    for keyword in keywords or []:
        text = (keyword or "").strip().lower()[:100]
        if text and text not in words:
            words.append(text)
    if len(words) > MAX_KEYWORDS:
        raise PickerError(f"Pick at most {MAX_KEYWORDS} keywords.")
    if minRating is not None and not 0 <= minRating <= 10:
        raise PickerError("Rating is between 0 and 10.")
    return PickFilter(
        types=types,
        maxMinutes=maxMinutes,
        genre=(genre or "").strip() or None,
        mood=mood or None,
        keywords=words,
        unseen=unseen,
        minRating=minRating,
    )


def lengthSql(mediaType: str, alias: str) -> str:
    """Minutes of a movie, or of one episode of a show or anime."""
    if mediaType == "movie":
        return f"{alias}.runtime"
    if mediaType == "anime":
        return f"{alias}.duration"
    return (
        f"(SELECT min(v::int) FROM jsonb_array_elements_text(CASE WHEN jsonb_typeof({alias}.episode_run_time) = "
        f"'array' THEN {alias}.episode_run_time ELSE '[]'::jsonb END) v WHERE v ~ '^[0-9]{{1,4}}$' AND v::int > 0)"
    )


def unseenSql(mediaType: str, alias: str, params: List[Any], profileId: int) -> str:
    """True for a movie the profile never finished, or a series it never played an episode of."""
    profile = bind(params, profileId)
    if mediaType == "movie":
        return (
            f"NOT EXISTS (SELECT 1 FROM watch_progress {alias}_seen WHERE {alias}_seen.profile_id = {profile}::int "
            f"AND {alias}_seen.media_type = 'movie' AND {alias}_seen.media_id = {alias}.id AND {alias}_seen.watched)"
        )
    episodes, episodeType, parent = (
        ("episodes", "episode", "show_id") if mediaType == "show" else ("anime_episodes", "anime_episode", "anime_id")
    )
    return (
        f"NOT EXISTS (SELECT 1 FROM {episodes} {alias}_ep JOIN watch_progress {alias}_seen "
        f"ON {alias}_seen.profile_id = {profile}::int AND {alias}_seen.media_type = '{episodeType}' "
        f"AND {alias}_seen.media_id = {alias}_ep.id WHERE {alias}_ep.{parent} = {alias}.id)"
    )


def filterCondition(pickFilter: PickFilter, profileId: int):
    """Condition builder of a filter for itemsUnion and the random picks."""

    def condition(mediaType: str, alias: str, params: List[Any]) -> str:
        if mediaType not in pickFilter.types:
            return "FALSE"
        parts = []
        if pickFilter.maxMinutes is not None:
            parts.append(
                f"COALESCE({lengthSql(mediaType, alias)} <= {bind(params, pickFilter.maxMinutes)}::int, FALSE)"
            )
        if pickFilter.genre:
            parts.append(f"name_keys({alias}.genres) @> {bind(params, [pickFilter.genre.lower()])}::text[]")
        if pickFilter.mood:
            parts.append(f"name_keys({alias}.genres) && {bind(params, list(MOODS[pickFilter.mood][1]))}::text[]")
        if pickFilter.keywords:
            parts.append(f"name_keys({alias}.keywords) && {bind(params, pickFilter.keywords)}::text[]")
        if pickFilter.minRating is not None:
            parts.append(f"COALESCE({alias}.rating >= {bind(params, pickFilter.minRating)}::float8, FALSE)")
        if pickFilter.unseen:
            parts.append(unseenSql(mediaType, alias, params, profileId))
        if pickFilter.collection is not None:
            parts.append(pickFilter.collection(mediaType, alias, params))
        return " AND ".join(f"({part})" for part in parts) or "TRUE"

    return condition


def daySeed(viewer: Viewer, salt: str) -> str:
    return f"{viewer.profileId}:{viewer.today.isoformat()}:{salt}"


async def pickTitles(
    conn, viewer: Viewer, pickFilter: PickFilter, offset: int = 0, limit: int = 20, salt: str = "picker"
) -> Tuple[List[Dict[str, Any]], bool]:
    """Titles with something to play that pass the filter, in the day's order."""
    return await watchCards.libraryCards(
        conn,
        viewer,
        pickFilter.types,
        filterCondition(pickFilter, viewer.profileId),
        order="daily",
        offset=offset,
        limit=limit,
        seed=daySeed(viewer, salt),
    )


async def shuffleTitles(
    conn, viewer: Viewer, pickFilter: PickFilter, count: int = MAX_SHUFFLE
) -> List[Dict[str, Any]]:
    """Playable cards drawn at random from the filter's titles, one item per title, as the random picks draw."""
    from app.services.watch import picks

    condition = filterCondition(pickFilter, viewer.profileId)
    params: List[Any] = []
    parts = []
    for titleType in pickFilter.types:
        if not viewer.canPlay(titleType):
            continue
        part = await picks._titlePart(conn, viewer, titleType, condition, params)
        if part:
            parts.append(part)
    if not parts:
        return []
    limit = bind(params, max(1, min(count, MAX_SHUFFLE)))
    rows = await conn.fetch(
        f"SELECT media_type, id FROM ({' UNION ALL '.join(parts)}) picks ORDER BY random() LIMIT {limit}", *params
    )
    refs = [(row["media_type"], row["id"]) for row in rows]
    cards = await watchCards.playableCards(conn, viewer, refs)
    return [cards[ref] for ref in refs if ref in cards and cards[ref]["playable"]]


async def pickerOptions(conn, viewer: Viewer) -> Dict[str, Any]:
    """Genres of the video libraries the viewer sees, the moods and the most used keywords."""
    from app.services.watch import collections as watchCollections

    tables = [TABLES[mediaType] for mediaType in VIDEO_TYPES if viewer.canView(mediaType)]
    genres = await libraryGenres(conn, tables) if tables else []
    keywords = await watchCollections.ruleValueSuggestions(conn, viewer, "keyword")
    return {
        "types": [mediaType for mediaType in VIDEO_TYPES if viewer.canView(mediaType)],
        "genres": [entry["name"] for entry in sorted(genres, key=lambda entry: -entry["count"])],
        "moods": [{"key": key, "label": label} for key, (label, _genres) in MOODS.items()],
        "keywords": [entry["name"] for entry in keywords[:40]],
    }


# Quick pick rows


def shortFilter() -> PickFilter:
    return PickFilter(types=["movie"], maxMinutes=SHORT_MINUTES, unseen=True)


def unseenGenreFilter(genre: str) -> PickFilter:
    return PickFilter(genre=genre, unseen=True)


def unseenGenreTitle(genre: str) -> str:
    article = "An" if genre[:1].lower() in "aeiou" else "A"
    return f"{article} {genre} Title You Have Not Seen"


async def favoriteVideoGenre(conn, viewer: Viewer) -> Optional[str]:
    """The genre the profile watched most among its movies, shows and anime, else the library's largest."""
    from app.services.watch import rows as watchRows

    names = await watchRows.profileGenres(conn, viewer, limit=3)
    if not names:
        tables = [TABLES[mediaType] for mediaType in VIDEO_TYPES if viewer.canView(mediaType)]
        names = (await watchRows.largestLibraryGenres(conn, tables))[:1] if tables else []
    return names[0] if names else None


def quickSource(pickFilter: PickFilter, salt: str):
    async def source(conn, viewer: Viewer, offset: int, limit: int):
        return await pickTitles(conn, viewer, pickFilter, offset, limit, salt=salt)

    return source


async def quickRows(conn, viewer: Viewer) -> List[Tuple[str, str, str, Any]]:
    """(row id, title, kind, source) of the home's quick pick rows."""
    rows = []
    if viewer.canView("movie"):
        rows.append(
            (QUICK_SHORT, f"Something Under {SHORT_MINUTES} Minutes", "pick", quickSource(shortFilter(), "short"))
        )
    genre = await favoriteVideoGenre(conn, viewer)
    if genre:
        rows.append(
            (
                f"{QUICK_UNSEEN_PREFIX}{genre}",
                unseenGenreTitle(genre),
                "pick",
                quickSource(unseenGenreFilter(genre), "unseen"),
            )
        )
    return rows


def resolveQuickRow(rowId: str) -> Optional[Tuple[Any, str]]:
    """The source and title of a quick pick row id, or None."""
    if rowId == QUICK_SHORT:
        return quickSource(shortFilter(), "short"), f"Something Under {SHORT_MINUTES} Minutes"
    if rowId.startswith(QUICK_UNSEEN_PREFIX):
        genre = rowId[len(QUICK_UNSEEN_PREFIX) :].strip()
        if genre:
            return quickSource(unseenGenreFilter(genre), "unseen"), unseenGenreTitle(genre)
    return None


def quickSaltOf(rowId: str) -> str:
    """The day order salt of a quick pick row, so the picker lists its titles in the row's order."""
    return "short" if rowId == QUICK_SHORT else "unseen"


def quickFilterOf(rowId: str) -> Optional[PickFilter]:
    if rowId == QUICK_SHORT:
        return shortFilter()
    if rowId.startswith(QUICK_UNSEEN_PREFIX) and rowId[len(QUICK_UNSEEN_PREFIX) :].strip():
        return unseenGenreFilter(rowId[len(QUICK_UNSEEN_PREFIX) :].strip())
    return None
