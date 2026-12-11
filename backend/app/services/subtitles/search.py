"""
Subtitle search and download on demand through Subliminal.

A search lists the subtitles the providers hold for one file in one language. Podnapisi
needs no account, and OpenSubtitles joins when the opensubtitles_api_key setting holds a
key. Each result gets a random id that names it in Dragonfly for RESULT_TTL_SECONDS, with
the provider and the provider's own id of the subtitle. A download lists that provider
again, picks the same subtitle and saves it as a SubRip sidecar next to the file, so
nothing from a provider is ever unpickled or trusted beyond its text.

listSubtitles and downloadContent are the only calls that reach the providers.
"""

import asyncio
import json
import logging
import os
import secrets
import uuid
from typing import Any, Dict, List, Optional, Tuple

from app.services.languages import normalizeLanguage
from app.services.subtitles import tracks

logger = logging.getLogger(__name__)

RESULT_TTL_SECONDS = 3600
RESULT_KEY_PREFIX = "subtitles:result:"
FREE_PROVIDERS = ("podnapisi",)
OPENSUBTITLES_PROVIDER = "opensubtitlescom"
# Subtitle formats saved as they come when converting them to SubRip fails.
KEPT_FORMATS = {"ass": ".ass", "ssa": ".ssa", "vtt": ".vtt", "webvtt": ".vtt", "srt": ".srt", "subrip": ".srt"}


class SubtitleSearchError(Exception):
    """A search or download that can't go on, with a message for the player."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def resultKey(resultId: str) -> str:
    return f"{RESULT_KEY_PREFIX}{resultId}"


def babelfishLanguage(code: Optional[str]):
    """A babelfish Language for a two or three letter code, or None."""
    from babelfish import Language

    normalized = normalizeLanguage(code)
    if not normalized:
        return None
    try:
        return Language.fromalpha2(normalized) if len(normalized) == 2 else Language(normalized)
    except Exception:
        try:
            return Language.fromietf(normalized)
        except Exception:
            return None


def languageCode(language) -> Optional[str]:
    """A babelfish Language as its two letter code, or its three letter code when it has none."""
    try:
        return str(language.alpha2)
    except Exception:
        code = getattr(language, "alpha3", None)
        return str(code) if code else None


async def providerSetup(conn) -> Tuple[List[str], Dict[str, Dict[str, Any]]]:
    """The provider names and their settings for this server."""
    from app.tasks.subtitle_search import _opensubtitles_key

    providers = list(FREE_PROVIDERS)
    configs: Dict[str, Dict[str, Any]] = {}
    apiKey = await _opensubtitles_key(conn)
    if apiKey:
        providers.append(OPENSUBTITLES_PROVIDER)
        configs[OPENSUBTITLES_PROVIDER] = {"apikey": apiKey}
    return providers, configs


async def itemDetails(conn, mediaType: str, mediaId: int) -> Dict[str, Any]:
    """Title, year, season and episode of a playable item, which refine what the file name says."""
    if mediaType == "movie":
        row = await conn.fetchrow(
            "SELECT title, EXTRACT(YEAR FROM release_date)::int AS year, imdb_id FROM movies WHERE id = $1", mediaId
        )
        return {"kind": "movie", **dict(row)} if row else {}
    if mediaType == "episode":
        row = await conn.fetchrow(
            """
            SELECT s.title AS series, EXTRACT(YEAR FROM s.first_air_date)::int AS year, s.imdb_id,
                   e.season_number AS season, e.episode_number AS episode, e.title
            FROM episodes e JOIN shows s ON s.id = e.show_id WHERE e.id = $1
            """,
            mediaId,
        )
        return {"kind": "episode", **dict(row)} if row else {}
    if mediaType == "anime_episode":
        row = await conn.fetchrow(
            """
            SELECT a.title AS series, EXTRACT(YEAR FROM a.release_date)::int AS year, a.imdb_id,
                   COALESCE(e.season_number, 1) AS season, COALESCE(e.season_episode, e.episode_number) AS episode,
                   e.title
            FROM anime_episodes e JOIN anime a ON a.id = e.anime_id WHERE e.id = $1
            """,
            mediaId,
        )
        return {"kind": "episode", **dict(row)} if row else {}
    return {}


# Release fields of a scanned video kept when the library says it is the other kind of video.
_RELEASE_FIELDS = (
    "source",
    "release_group",
    "streaming_service",
    "resolution",
    "video_codec",
    "audio_codec",
    "frame_rate",
    "duration",
    "hashes",
    "size",
)


def scanVideo(path: str, details: Dict[str, Any]):
    """
    The Subliminal video of a file, with the library's title, year, season and episode over
    what the file name suggests. A file name guessed as the wrong kind of video becomes the
    kind the library knows, keeping the release fields read from the name.
    """
    from subliminal import Episode, Movie, scan_video

    try:
        scanned = scan_video(path)
    except Exception as error:
        logger.info(f"Subliminal could not read {path} by its name. {error}")
        scanned = None
    name = scanned.name if scanned is not None else os.path.basename(path)
    kind = details.get("kind")
    if kind == "episode" and details.get("series"):
        video = scanned if isinstance(scanned, Episode) else Episode(name, details["series"], 1, [1])
        video.series = details["series"]
        if details.get("season") is not None:
            video.season = details["season"]
        if details.get("episode") is not None:
            video.episodes = [details["episode"]]
        video.year = video.year or details.get("year")
        if details.get("imdb_id"):
            video.series_imdb_id = details["imdb_id"]
    elif kind == "movie" and details.get("title"):
        video = scanned if isinstance(scanned, Movie) else Movie(name, details["title"])
        video.title = details["title"]
        video.year = details.get("year") or video.year
        if details.get("imdb_id"):
            video.imdb_id = details["imdb_id"]
    elif scanned is not None:
        video = scanned
    else:
        raise SubtitleSearchError("The file name does not say what this is, so subtitles can't be searched.")
    if scanned is not None and video is not scanned:
        for field in _RELEASE_FIELDS:
            if hasattr(scanned, field):
                setattr(video, field, getattr(scanned, field))
    # Subtitles already next to the file must not hide results for their language.
    video.subtitles = []
    return video


def listSubtitles(video, language, providers: List[str], configs: Dict[str, Dict[str, Any]]) -> list:
    """Every subtitle the providers list for a video in one language. Blocking, reaches the providers."""
    from subliminal import list_subtitles

    return list(list_subtitles({video}, {language}, providers=providers, provider_configs=configs).get(video, []))


def downloadContent(subtitle, providers: List[str], configs: Dict[str, Dict[str, Any]]) -> None:
    """Fill a listed subtitle's content from its provider. Blocking, reaches the provider."""
    from subliminal import download_subtitles

    download_subtitles([subtitle], providers=providers, provider_configs=configs)


def releaseName(subtitle) -> Optional[str]:
    try:
        info = subtitle.info
    except Exception:
        info = None
    return str(info) if info else None


def resultEntry(subtitle, video, resultId: str) -> Dict[str, Any]:
    """One search result for the player."""
    from subliminal import compute_score

    try:
        matches = subtitle.get_matches(video)
    except Exception:
        matches = set()
    try:
        score = int(compute_score(subtitle, video))
    except Exception:
        score = 0
    return {
        "id": resultId,
        "provider": getattr(subtitle, "provider_name", None) or "unknown",
        "language": languageCode(subtitle.language),
        "releaseName": releaseName(subtitle),
        "hearingImpaired": bool(getattr(subtitle, "hearing_impaired", False)),
        "forced": bool(getattr(subtitle, "foreign_only", False)),
        "score": score,
        "matchesRelease": "hash" in matches or "release_group" in matches,
    }


async def search(
    conn, client, userId: int, row: Dict[str, Any], mediaType: str, mediaId: int, language: str
) -> List[Dict[str, Any]]:
    """
    Search the providers for subtitles of one file in one language, best score first. Every
    result is remembered in Dragonfly for the download that may follow.
    """
    wanted = babelfishLanguage(language)
    if wanted is None:
        raise SubtitleSearchError("Use a language code such as en or eng.", 422)
    providers, configs = await providerSetup(conn)
    details = await itemDetails(conn, mediaType, mediaId)
    video = await asyncio.to_thread(scanVideo, row["file_path"], details)
    try:
        listed = await asyncio.to_thread(listSubtitles, video, wanted, providers, configs)
    except Exception as error:
        logger.warning(f"Subtitle search failed for {row['file_path']}. {error}")
        raise SubtitleSearchError("The subtitle providers could not be reached. Try again later.", 502)
    results = []
    pipe = client.pipeline()
    for subtitle in listed:
        resultId = secrets.token_urlsafe(12)
        entry = resultEntry(subtitle, video, resultId)
        results.append(entry)
        pipe.set(
            resultKey(resultId),
            json.dumps(
                {
                    "userId": userId,
                    "mediaType": mediaType,
                    "mediaId": mediaId,
                    "fileId": row["id"],
                    "provider": getattr(subtitle, "provider_name", None),
                    "subtitleId": str(subtitle.id),
                    "language": entry["language"],
                    "hearingImpaired": entry["hearingImpaired"],
                    "forced": entry["forced"],
                }
            ),
            ex=RESULT_TTL_SECONDS,
        )
    if results:
        await pipe.execute()
    results.sort(key=lambda entry: (-entry["score"], not entry["matchesRelease"], entry["provider"]))
    return results


async def loadResult(client, resultId: str) -> Optional[Dict[str, Any]]:
    raw = await client.get(resultKey(resultId))
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def subtitleBytes(subtitle) -> Tuple[bytes, str]:
    """The text of a downloaded subtitle as UTF-8 SubRip, or in its own text format when it does not convert."""
    try:
        subtitle.convert(output_format="srt", output_encoding="utf-8")
        if subtitle.content:
            return subtitle.content, ".srt"
    except Exception as error:
        logger.info(f"A downloaded subtitle did not convert to SubRip. {error}")
    extension = KEPT_FORMATS.get((getattr(subtitle, "subtitle_format", None) or "").lower())
    if extension and subtitle.content:
        return subtitle.content, extension
    raise SubtitleSearchError("The downloaded subtitle is not in a text format the player reads.", 502)


def writeSidecar(
    videoPath: str, content: bytes, language: Optional[str], forced: bool, hearingImpaired: bool, extension: str
) -> str:
    """Write a subtitle next to the video through a temporary file. Returns its path."""
    target = tracks.sidecarPath(
        videoPath, language, forced=forced, hearingImpaired=hearingImpaired, extension=extension
    )
    temporary = os.path.join(os.path.dirname(target), f".{uuid.uuid4().hex}.tmp")
    with open(temporary, "wb") as output:
        output.write(content)
    os.replace(temporary, target)
    return target


async def download(conn, context: Dict[str, Any], videoPath: str) -> str:
    """Download a remembered search result and save it next to the file. Returns the sidecar path."""
    wanted = babelfishLanguage(context.get("language"))
    if wanted is None:
        raise SubtitleSearchError("This search result names no language.", 400)
    providers, configs = await providerSetup(conn)
    provider = context.get("provider")
    if provider not in providers:
        raise SubtitleSearchError("The provider of this result is no longer set up.", 409)
    details = await itemDetails(conn, context["mediaType"], context["mediaId"])
    video = await asyncio.to_thread(scanVideo, videoPath, details)
    try:
        listed = await asyncio.to_thread(listSubtitles, video, wanted, [provider], configs)
        chosen = next((subtitle for subtitle in listed if str(subtitle.id) == context.get("subtitleId")), None)
        if chosen is None:
            raise SubtitleSearchError("The provider no longer lists this subtitle. Search again.", 404)
        await asyncio.to_thread(downloadContent, chosen, [provider], configs)
    except SubtitleSearchError:
        raise
    except Exception as error:
        logger.warning(f"Subtitle download failed for {videoPath}. {error}")
        raise SubtitleSearchError("The subtitle provider could not be reached. Try again later.", 502)
    if not chosen.content:
        raise SubtitleSearchError("The provider sent an empty subtitle.", 502)
    content, extension = await asyncio.to_thread(subtitleBytes, chosen)
    return await asyncio.to_thread(
        writeSidecar,
        videoPath,
        content,
        context.get("language"),
        bool(context.get("forced")),
        bool(context.get("hearingImpaired")),
        extension,
    )
