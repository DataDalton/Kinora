"""
Per profile choices for one show, anime or movie, stored in show_preferences.

autoplayNext overrides the profile's autoplay setting for the series. The audio language and
the subtitle choice are the last ones the viewer picked in the player or set on the Watch
detail page, and a session for an episode of the series, or for the movie, applies them when
its request names no track. A stored subtitle choice is either off, or a language with the
forced and hearing impaired flags of the picked track. Movies store track choices only. The
version columns hold the resolution, HDR format and edition of the version the viewer picked,
see app.services.playback.versions. player_settings holds the audio and picture settings the
viewer chose to remember for the title, see app.services.playback.player_settings.
"""

from typing import Any, Dict, List, Optional, Tuple

from app.services.languages import normalizeLanguage
from app.services.playback import player_settings

# Episode type to its series type, table and series column.
EPISODE_SERIES = {
    "episode": ("show", "episodes", "show_id"),
    "anime_episode": ("anime", "anime_episodes", "anime_id"),
}
SERIES_TABLES = {"show": "shows", "anime": "anime", "movie": "movies"}
SERIES_SCOPES = {"show": "shows", "anime": "anime", "movie": "movies"}
# Playable types whose sessions apply stored track choices: episodes through their series, movies directly.
CHOICE_TYPES = tuple(EPISODE_SERIES) + ("movie",)
# Owner types with autoplay, which a session reports back to the player.
SERIES_TYPES = ("show", "anime")

_COLUMNS = (
    "autoplay_next",
    "audio_language",
    "subtitle_enabled",
    "subtitle_language",
    "subtitle_forced",
    "subtitle_hearing_impaired",
    "version_resolution",
    "version_hdr",
    "version_edition",
    "player_settings",
)


async def seriesOf(conn, kind: str, itemId: int) -> Optional[Tuple[str, int]]:
    """The owner type and id of a show, an anime, one of their episodes or a movie. None when it does not exist."""
    if kind in EPISODE_SERIES:
        showType, table, column = EPISODE_SERIES[kind]
        showId = await conn.fetchval(f"SELECT {column} FROM {table} WHERE id = $1", itemId)
        return (showType, int(showId)) if showId is not None else None
    if kind in SERIES_TABLES:
        exists = await conn.fetchval(f"SELECT EXISTS(SELECT 1 FROM {SERIES_TABLES[kind]} WHERE id = $1)", itemId)
        return (kind, itemId) if exists else None
    return None


async def load(conn, profileId: int, showType: str, showId: int) -> Dict[str, Any]:
    """The stored row as a dict, or an empty dict when the profile stored nothing for the series."""
    row = await conn.fetchrow(
        f"SELECT {', '.join(_COLUMNS)} FROM show_preferences WHERE profile_id = $1 AND show_type = $2 AND show_id = $3",
        profileId,
        showType,
        showId,
    )
    return dict(row) if row else {}


async def save(conn, profileId: int, showType: str, showId: int, changes: Dict[str, Any]) -> Dict[str, Any]:
    """Store the given columns, keeping the others. A row left with nothing set is removed. Returns the stored row."""
    unknown = set(changes) - set(_COLUMNS)
    if unknown:
        raise ValueError(f"Unknown show preference columns: {sorted(unknown)}")
    stored = {**{column: None for column in _COLUMNS}, **await load(conn, profileId, showType, showId), **changes}
    if all(stored[column] is None for column in _COLUMNS):
        await conn.execute(
            "DELETE FROM show_preferences WHERE profile_id = $1 AND show_type = $2 AND show_id = $3",
            profileId,
            showType,
            showId,
        )
        return {}
    placeholders = ", ".join(f"${index + 4}" for index in range(len(_COLUMNS)))
    updates = ", ".join(f"{column} = EXCLUDED.{column}" for column in _COLUMNS)
    await conn.execute(
        f"""
        INSERT INTO show_preferences (profile_id, show_type, show_id, {', '.join(_COLUMNS)}, updated_at)
        VALUES ($1, $2, $3, {placeholders}, now())
        ON CONFLICT (profile_id, show_type, show_id) DO UPDATE SET {updates}, updated_at = now()
        """,
        profileId,
        showType,
        showId,
        *(stored[column] for column in _COLUMNS),
    )
    return stored


def subtitleChanges(subtitle: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """
    The columns for a subtitle choice from the API. None clears the stored choice, enabled
    false stores subtitles off, and a track stores its language and flags.
    """
    if subtitle is None:
        return {
            "subtitle_enabled": None,
            "subtitle_language": None,
            "subtitle_forced": None,
            "subtitle_hearing_impaired": None,
        }
    if not subtitle.get("enabled"):
        return {
            "subtitle_enabled": False,
            "subtitle_language": None,
            "subtitle_forced": None,
            "subtitle_hearing_impaired": None,
        }
    return {
        "subtitle_enabled": True,
        "subtitle_language": normalizeLanguage(subtitle.get("language")),
        "subtitle_forced": bool(subtitle.get("forced")),
        "subtitle_hearing_impaired": bool(subtitle.get("hearingImpaired")),
    }


def describe(stored: Dict[str, Any], showType: str, showId: int, profileAutoplay: bool) -> Dict[str, Any]:
    """The API shape of a series' preferences, with the autoplay value in force."""
    override = stored.get("autoplay_next")
    subtitle = None
    if stored.get("subtitle_enabled") is False:
        subtitle = {"enabled": False, "language": None, "forced": False, "hearingImpaired": False}
    elif stored.get("subtitle_enabled"):
        subtitle = {
            "enabled": True,
            "language": stored.get("subtitle_language"),
            "forced": bool(stored.get("subtitle_forced")),
            "hearingImpaired": bool(stored.get("subtitle_hearing_impaired")),
        }
    return {
        "showType": showType,
        "showId": showId,
        "autoplayNext": override,
        "profileAutoplayNext": profileAutoplay,
        "effectiveAutoplayNext": profileAutoplay if override is None else bool(override),
        "audioLanguage": stored.get("audio_language"),
        "subtitle": subtitle,
        # The remembered audio and picture override of the title, or None.
        "playerSettings": player_settings.titleOverride(stored.get("player_settings")),
    }


def _sameLanguage(stream: Dict[str, Any], language: Optional[str]) -> bool:
    return language is not None and normalizeLanguage(stream.get("language")) == language


def audioLanguage(audioStreams: List[Dict[str, Any]], stored: Dict[str, Any]) -> Optional[str]:
    """The stored audio language when the file has a track in it, else None."""
    language = stored.get("audio_language")
    if language and any(_sameLanguage(stream, language) for stream in audioStreams):
        return language
    return None


def pickSubtitle(
    subtitles: List[Dict[str, Any]], stored: Dict[str, Any], isText
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """
    The subtitle the stored choice picks, as (decided, stream). Off decides on no subtitle. A
    stored track picks the track in its language whose forced and hearing impaired flags
    match best, text tracks before picture ones. Without a stored choice, or without a track
    in the language, nothing is decided and the profile's rules choose.
    """
    enabled = stored.get("subtitle_enabled")
    if enabled is None:
        return False, None
    if enabled is False:
        return True, None
    language = stored.get("subtitle_language")
    candidates = [stream for stream in subtitles if _sameLanguage(stream, language)]
    if not candidates:
        return False, None
    forced = bool(stored.get("subtitle_forced"))
    hearingImpaired = bool(stored.get("subtitle_hearing_impaired"))
    candidates.sort(
        key=lambda stream: (
            bool(stream.get("forced")) != forced,
            bool(stream.get("hearingImpaired")) != hearingImpaired,
            not isText(stream),
            not stream.get("default"),
        )
    )
    return True, candidates[0]
