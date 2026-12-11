"""
Subtitle downloads without a player asking.

search_subtitles runs after an import for each new video file. It looks for the media
profile's subtitle languages, else the subtitle_languages setting, else English. When the
media profile or that setting lists any language, the preferred subtitle language of every
viewer profile on the server is looked for as well.

download_missing_subtitles runs nightly under the same switch. It visits movie and episode
files that lack a viewer profile's preferred subtitle language, a batch per run, and asks
the providers for each missing language at most once every RETRY_DAYS.
"""

import os

from babelfish import Language
from subliminal import download_best_subtitles, save_subtitles, scan_video

from app.services import file_types, media_types
from app.services.languages import languageFromFileName
from app.tasks.celery_app import celery_app, runAsync
from app.tasks.jobs import runRecorded
from app.db import get_pool
from app.core.config import settings

NIGHTLY_JOB_KEY = "subtitle_download"
# Files the nightly run visits at most, so one run stays gentle with the providers.
NIGHTLY_FILE_LIMIT = 50
# Days before the nightly run asks again for a language it did not find.
RETRY_DAYS = 7
# Media types whose files the automatic download covers, with the table owning their media profile.
AUTOMATIC_TYPES = {"movie": "movies", "show": "shows"}


@celery_app.task(name="app.tasks.subtitle_search.search_subtitles")
def search_subtitles(
    media_id: int,
    media_type: str,
    video_path: str,
    info_hash: str = None,
    season: int = None,
    episode: int = None,
    languages: list = None,
):
    """
    Search and download subtitles for a single movie or show video file. info_hash, season
    and episode name the download the video came from, for the mesh subtitle facts.
    languages, when given, are the only language codes looked for.
    """
    return runAsync(async_search_subtitles(media_id, media_type, video_path, info_hash, season, episode, languages))


def _to_language(code: str):
    """Convert an ISO 639-1 (or 639-3) code to a babelfish Language, or None."""
    code = (code or "").strip()
    if not code:
        return None
    try:
        return Language.fromalpha2(code)
    except Exception:
        try:
            return Language(code)
        except Exception:
            return None


async def _resolve_languages(conn, media_profile_id):
    """
    Language order: profile subtitle_languages, else the global app setting, else English.
    """
    codes = []
    if media_profile_id:
        profile_langs = await conn.fetchval(
            "SELECT subtitle_languages FROM media_profiles WHERE id = $1", media_profile_id
        )
        if profile_langs:
            codes = list(profile_langs)
    if not codes:
        setting = await conn.fetchval("SELECT value FROM app_settings WHERE key = 'subtitle_languages'")
        codes = [c.strip() for c in (setting or "en").split(",") if c.strip()]

    languages = set()
    for code in codes:
        lang = _to_language(code)
        if lang is not None:
            languages.add(lang)
    return languages or {Language("eng")}


async def automaticDownloadEnabled(conn, media_profile_id) -> bool:
    """Whether the media profile, or else the subtitle_languages setting, lists any subtitle language."""
    if media_profile_id:
        profile_langs = await conn.fetchval(
            "SELECT subtitle_languages FROM media_profiles WHERE id = $1", media_profile_id
        )
        if profile_langs:
            return True
    setting = await conn.fetchval("SELECT value FROM app_settings WHERE key = 'subtitle_languages'")
    return bool((setting or "").strip())


async def preferredProfileLanguages(conn) -> set:
    """The preferred subtitle language of every viewer profile on the server."""
    rows = await conn.fetch(
        "SELECT DISTINCT subtitle_language FROM viewer_profiles WHERE subtitle_language IS NOT NULL "
        "AND subtitle_language <> ''"
    )
    return {row["subtitle_language"] for row in rows}


def _languageSet(codes):
    languages = set()
    for code in codes or []:
        lang = _to_language(code)
        if lang is not None:
            languages.add(lang)
    return languages


async def _opensubtitles_key(conn):
    """The OpenSubtitles API key from app_settings, or from the environment when none is stored."""
    from app.core.security import getSecretSetting

    return await getSecretSetting(conn, "opensubtitles_api_key", settings.OPENSUBTITLES_API_KEY)


def _existing_languages(video_path):
    """ISO 639-1 codes of the subtitle files next to the video that share its name."""
    directory = os.path.dirname(video_path)
    stem = os.path.splitext(os.path.basename(video_path))[0]
    existing = set()
    try:
        for name in os.listdir(directory):
            if name.startswith(f"{stem}.") and file_types.isSubtitle(name):
                code = languageFromFileName(name)
                if code:
                    existing.add(code)
    except OSError:
        pass
    return existing


def _languageCode(language):
    """A babelfish Language as its two-letter code, or its three-letter code when it has none."""
    try:
        return str(language.alpha2)
    except Exception:
        return str(getattr(language, "alpha3", "") or "")


def _subtitleFacts(video, saved, info_hash, season, episode):
    """The mesh subtitle facts for the subtitles Subliminal saved, with no subtitle text in them."""
    if not info_hash:
        return []
    from app.services.mesh import subtitles as mesh_subtitles

    facts = []
    for subtitle in saved:
        try:
            matches = subtitle.get_matches(video)
        except Exception:
            matches = set()
        facts.append(
            mesh_subtitles.providerBody(
                info_hash,
                getattr(subtitle, "provider_name", None),
                getattr(subtitle, "id", None),
                _languageCode(getattr(subtitle, "language", None)),
                matches,
                getattr(subtitle, "content", None),
                season,
                episode,
            )
        )
    return facts


async def async_search_subtitles(
    media_id: int,
    media_type: str,
    video_path: str,
    info_hash: str = None,
    season: int = None,
    episode: int = None,
    languages: list = None,
):
    """
    Download subtitles for one video file using Subliminal.
    Providers: Podnapisi (no auth) plus OpenSubtitles when an API key is configured.
    Each subtitle saved for a video from a known download is shared with the mesh as a
    fact while that is switched on.
    """
    if media_type == "anime":
        return {"status": "skipped", "reason": "Anime uses embedded subtitles", "subtitles_downloaded": 0}
    if media_type not in ("movie", "show"):
        return {"status": "error", "reason": f"Unknown media type: {media_type}", "subtitles_downloaded": 0}
    if not video_path or not os.path.exists(video_path):
        return {"status": "error", "reason": "Video file does not exist", "subtitles_downloaded": 0}

    requested = languages
    pool = await get_pool()
    async with pool.acquire() as conn:
        table = media_types.BY_KEY[media_type].table
        media_profile_id = await conn.fetchval(f"SELECT media_profile_id FROM {table} WHERE id = $1", media_id)
        if requested:
            languages = _languageSet(requested)
        else:
            languages = await _resolve_languages(conn, media_profile_id)
            if await automaticDownloadEnabled(conn, media_profile_id):
                languages |= _languageSet(await preferredProfileLanguages(conn))
        api_key = await _opensubtitles_key(conn)

    # Skip languages that already have a subtitle file next to the video.
    already = _existing_languages(video_path)

    def _alpha2(lang):
        try:
            return str(lang.alpha2)
        except Exception:
            return None

    languages = {lang for lang in languages if _alpha2(lang) not in already}
    if not languages:
        return {"status": "success", "subtitles_downloaded": 0, "reason": "All languages already present"}

    providers = ["podnapisi"]
    provider_configs = {}
    if api_key:
        providers.append("opensubtitlescom")
        provider_configs["opensubtitlescom"] = {"apikey": api_key}

    try:
        video = scan_video(video_path)
        subtitles = download_best_subtitles({video}, languages, providers=providers, provider_configs=provider_configs)
        if video in subtitles and subtitles[video]:
            saved = save_subtitles(video, subtitles[video])
            try:
                from app.services.mesh import subtitles as mesh_subtitles

                await mesh_subtitles.noteDownloaded(
                    info_hash, _subtitleFacts(video, saved, info_hash, season, episode)
                )
            except Exception as e:
                print(f"Could not share subtitle facts with the mesh: {e}")
            return {
                "status": "success",
                "subtitles_downloaded": len(saved),
                "languages": [str(sub.language) for sub in subtitles[video]],
            }
        return {"status": "success", "subtitles_downloaded": 0, "reason": "No subtitles found"}
    except Exception as e:
        return {"status": "error", "reason": str(e), "subtitles_downloaded": 0}


def fileSubtitleLanguages(path: str, streams) -> set:
    """Languages of the full (not forced) subtitle tracks a file has, embedded or next to it."""
    from app.services import media_files

    present = set()
    embedded = [stream for stream in streams or [] if not stream.get("external")]
    for stream in embedded + media_files.sidecarSubtitles(path):
        if stream.get("type") == "subtitle" and stream.get("language") and not stream.get("forced"):
            present.add(stream["language"])
    return present


async def nightlyCandidates(conn):
    """Movie and episode files whose item's media profile, or the subtitle_languages setting, switches automatic downloads on."""
    settingOn = await automaticDownloadEnabled(conn, None)
    rows = await conn.fetch(
        """
        SELECT mf.id, mf.media_type, mf.media_id, mf.file_path, mf.streams
        FROM media_files mf
        LEFT JOIN movies m ON mf.media_type = 'movie' AND m.id = mf.media_id
        LEFT JOIN shows s ON mf.media_type = 'show' AND s.id = mf.media_id
        LEFT JOIN media_profiles mp ON mp.id = COALESCE(m.media_profile_id, s.media_profile_id)
        WHERE mf.media_type = ANY($1::text[])
          AND (m.id IS NOT NULL OR s.id IS NOT NULL)
          AND ($2 OR cardinality(COALESCE(mp.subtitle_languages, '{}')) > 0)
        ORDER BY mf.id
        """,
        list(AUTOMATIC_TYPES),
        settingOn,
    )
    return rows


@celery_app.task(name="app.tasks.subtitle_search.download_missing_subtitles")
def download_missing_subtitles():
    """Download the preferred subtitle languages of the viewer profiles that library files lack."""
    return runAsync(runRecorded(NIGHTLY_JOB_KEY, downloadMissingSubtitles()))


async def downloadMissingSubtitles(limit: int = NIGHTLY_FILE_LIMIT):
    import asyncio
    import json

    pool = await get_pool()
    async with pool.acquire() as conn:
        preferred = await preferredProfileLanguages(conn)
        if not preferred:
            return {"status": "skipped", "reason": "No profile prefers a subtitle language", "files": 0}
        rows = await nightlyCandidates(conn)
        recent = await conn.fetch(
            "SELECT media_file_id, language FROM subtitle_download_attempts "
            "WHERE attempted_at > now() - make_interval(days => $1)",
            RETRY_DAYS,
        )
    triedRecently = {(row["media_file_id"], row["language"]) for row in recent}
    visited = 0
    downloaded = 0
    for row in rows:
        if visited >= limit:
            break
        path = row["file_path"]
        if not await asyncio.to_thread(os.path.isfile, path):
            continue
        streams = row["streams"]
        if isinstance(streams, str):
            streams = json.loads(streams)
        present = await asyncio.to_thread(fileSubtitleLanguages, path, streams)
        missing = sorted(code for code in preferred - present if (row["id"], code) not in triedRecently)
        if not missing:
            continue
        visited += 1
        result = await async_search_subtitles(row["media_id"], row["media_type"], path, languages=missing)
        downloaded += int(result.get("subtitles_downloaded") or 0)
        found = await asyncio.to_thread(fileSubtitleLanguages, path, streams)
        async with pool.acquire() as conn:
            await conn.executemany(
                """
                INSERT INTO subtitle_download_attempts (media_file_id, language, attempted_at, found)
                VALUES ($1, $2, now(), $3)
                ON CONFLICT (media_file_id, language) DO UPDATE SET attempted_at = now(), found = EXCLUDED.found
                """,
                [(row["id"], code, code in found) for code in missing],
            )
    return {"status": "success", "files": visited, "subtitles_downloaded": downloaded}
