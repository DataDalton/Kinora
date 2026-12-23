"""
Play session routes under /playback.

POST /sessions picks the file, the audio and subtitle tracks and the playback method, stores
the play session record the stream service serves from, and answers with signed stream
links. Progress and stop calls accept the bearer token or the stream token in the t query
parameter, so the player can send them with navigator.sendBeacon while the page closes.
Watch progress, watched flags, next episode and continue watching live in
playback_progress under the same prefix.

Sessions play for the active viewer profile. Its content filter and watch limits decide
whether an item may start, its language preferences pick the tracks when the request names
none, and a progress report past its daily watch time or inside its bedtime ends the session
with a 200 answer of {stop: true, reason}. Other progress reports answer 204.
"""

import asyncio
import json
import logging
import math
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Literal, Optional, Union

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

from app.api.v1.endpoints.auth import get_current_user, optionalCurrentUser
from app.core.cache import getCacheClient
from app.core.stream_tokens import StreamTokenError, signStreamToken, verifyStreamToken
from app.db import ConnectionLease, get_db, get_lease, get_pool
from app.schemas.user import UserWithPermissions
from app.services import (
    episode_matching,
    episode_parts,
    media_extras,
    media_files,
    profiles,
    show_preferences,
    watch_progress,
)
from app.services.languages import normalizeLanguage
from app.services.media_analysis import loudness as mediaLoudness
from app.services.media_analysis.session import sessionAnalysis
from app.services.night_prep import plan as nightPrepPlan
from app.services.night_prep import store as nightPrepStore
from app.services.pool import client as poolClient
from app.services.playback import decision as playbackDecision
from app.services.playback import fonts as playbackFonts
from app.services.playback import limits, player_settings, quality, records, segments, server_audio
from app.services.playback import versions as playbackVersions
from app.services.playback import activity as playbackActivity
from app.services.playback import history as playbackHistory
from app.services.playback import stats as playbackStats
from app.core.login_limits import clientAddress
from app.services.subtitles import offsets as subtitle_offsets
from app.services.subtitles import style as subtitle_style
from app.services.subtitles import tracks as subtitle_tracks

logger = logging.getLogger(__name__)

router = APIRouter()

PlayableMediaType = Literal["movie", "episode", "anime_episode", "track"]
# What a play session starts, the playable types and extras, see app.services.media_extras.
SessionMediaType = Literal["movie", "episode", "anime_episode", "track", "extra"]

# Sidecar subtitles have no stream index, so the API numbers them from this value up.
EXTERNAL_SUBTITLE_BASE = 10000
TMDB_POSTER_BASE = "https://image.tmdb.org/t/p/w500"
TMDB_BACKDROP_BASE = "https://image.tmdb.org/t/p/w1280"
SCOPE_NAMES = {"movies": "movies", "shows": "TV shows", "anime": "anime", "music": "music"}
TRANSCODE_PERMISSION = "playback.transcode"
# Seconds before the end at which the players offer the next item without a credits marker.
UP_NEXT_LEAD_SECONDS = 30.0
SERVER_BUSY = "Server busy. The server is converting as many videos as it is allowed to. Try again in a moment."


class HdrCapabilities(BaseModel):
    hdr10: bool = False
    hlg: bool = False
    dolbyVision: bool = False


class DeviceCapabilitiesBody(BaseModel):
    videoCodecs: List[str] = []
    audioCodecs: List[str] = []
    containers: List[str] = []
    nativeHls: bool = False
    mse: bool = False
    hdr: HdrCapabilities = HdrCapabilities()
    # What the browser decodes whatever the screen shows, for the preferHdr mode.
    hdrDecode: HdrCapabilities = HdrCapabilities()
    maxHeight: Optional[int] = None
    maxAudioChannels: int = 2
    # Whether a player outside a browser corrects FLAC for its decoder, see decision.DeviceCapabilities.
    flacStreams: bool = False


class SessionRequest(BaseModel):
    mediaType: SessionMediaType
    mediaId: int
    fileId: Optional[int] = None
    startPosition: Optional[float] = Field(None, ge=0, allow_inf_nan=False)
    audioStreamIndex: Optional[int] = None
    subtitleStreamIndex: Optional[int] = None
    maxHeight: Optional[int] = Field(None, ge=144)
    maxBitrate: Optional[int] = Field(None, ge=100_000)
    # HDR mode for this session in place of the profile's.
    hdrMode: Optional[Literal["auto", "alwaysSdr", "preferHdr"]] = None
    # Listen mode, the audio of a movie or episode without its picture.
    audioOnly: bool = False
    # Remember the version fileId names for the title, so later sessions without a fileId play it.
    rememberVersion: bool = False
    # Audio settings the server applies while converting the audio to Dolby Digital, for a TV that
    # keeps surround sound over ARC. Null plays the audio as the device decides.
    serverAudio: Optional[Dict[str, Any]] = None
    capabilities: DeviceCapabilitiesBody


class ProgressBody(BaseModel):
    position: float = Field(..., ge=0, allow_inf_nan=False)
    paused: bool = False
    ended: bool = False


class StopBody(BaseModel):
    position: Optional[float] = Field(None, ge=0, allow_inf_nan=False)


def imageUrl(path: Optional[str], base: str) -> Optional[str]:
    """A full artwork URL from a stored TMDB path or URL."""
    if not path:
        return None
    if path.startswith("http://") or path.startswith("https://"):
        return path
    return f"{base}{path if path.startswith('/') else '/' + path}"


def requirePlay(currentUser: UserWithPermissions, mediaType: str) -> None:
    scope = watch_progress.scopeOf(mediaType)
    if f"{scope}.play" not in (currentUser.permissions or []):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Your account is not allowed to play {SCOPE_NAMES.get(scope, scope)}.",
        )


def numberedSubtitles(streams: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Subtitle streams with the index the API names them by. Sidecars count up from EXTERNAL_SUBTITLE_BASE."""
    numbered = []
    externalCount = 0
    for stream in streams:
        if stream.get("type") != "subtitle":
            continue
        entry = dict(stream)
        if stream.get("external"):
            entry["apiIndex"] = EXTERNAL_SUBTITLE_BASE + externalCount
            externalCount += 1
        elif stream.get("index") is not None:
            entry["apiIndex"] = int(stream["index"])
        else:
            continue
        numbered.append(entry)
    return numbered


def sameLanguage(stream: Dict[str, Any], language: Optional[str]) -> bool:
    """True when the stream's language is the given one, comparing two and three letter codes alike."""
    wanted = normalizeLanguage(language)
    return wanted is not None and normalizeLanguage(stream.get("language")) == wanted


def chooseAudio(
    streams: List[Dict[str, Any]], requested: Optional[int], preferredLanguage: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """
    The requested audio track. Without a request it is the first track in the profile's
    preferred language, else the file's default track, else the first one.
    """
    audio = playbackDecision.audioStreams(streams)
    if requested is not None:
        chosen = next((stream for stream in audio if stream.get("index") == requested), None)
        if chosen is None:
            raise HTTPException(status_code=400, detail="That audio track is not in the file.")
        return chosen
    preferred = next((stream for stream in audio if sameLanguage(stream, preferredLanguage)), None)
    if preferred is not None:
        return preferred
    return next((stream for stream in audio if stream.get("default")), audio[0] if audio else None)


def chooseSubtitle(
    subtitles: List[Dict[str, Any]],
    requested: Optional[int],
    wasSent: bool,
    audio: Optional[Dict[str, Any]],
    preferredLanguage: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    The requested subtitle, or None when null was sent. Without a request a text subtitle in
    the profile's preferred subtitle language is shown, full ones before forced ones, unless
    the audio is already in that language. Otherwise a forced text subtitle in the audio
    language is shown, since it translates parts of the dialogue.
    """
    if wasSent:
        if requested is None:
            return None
        chosen = next((stream for stream in subtitles if stream["apiIndex"] == requested), None)
        if chosen is None:
            raise HTTPException(status_code=400, detail="That subtitle track is not in the file.")
        return chosen
    if preferredLanguage and not sameLanguage(audio or {}, preferredLanguage):
        candidates = [
            stream
            for stream in subtitles
            if playbackDecision.isTextSubtitle(stream) and sameLanguage(stream, preferredLanguage)
        ]
        candidates.sort(key=lambda stream: bool(stream.get("forced")))
        if candidates:
            return candidates[0]
    language = (audio or {}).get("language")
    return next(
        (
            stream
            for stream in subtitles
            if stream.get("forced")
            and playbackDecision.isTextSubtitle(stream)
            and (language is None or stream.get("language") in (None, language))
        ),
        None,
    )


async def mediaInfo(conn: asyncpg.Connection, mediaType: str, mediaId: int) -> Dict[str, Any]:
    """Title, subtitle line and artwork of a playable item."""
    details = (await watch_progress._itemDetails(conn, [(mediaType, mediaId)])).get((mediaType, mediaId)) or {}
    title = details.get("title") or "Untitled"
    subtitle = None
    show = details.get("show")
    album = details.get("album")
    if mediaType == "movie":
        year = await conn.fetchval("SELECT EXTRACT(YEAR FROM release_date)::int FROM movies WHERE id = $1", mediaId)
        subtitle = str(year) if year else None
    elif show:
        code = f"S{show.get('seasonNumber')}E{show.get('episodeNumber')}"
        subtitle = f"{show.get('title') or ''} {code}".strip()
    elif album:
        subtitle = ", ".join(part for part in (album.get("artistName"), album.get("title")) if part) or None
    elif mediaType == media_extras.MEDIA_TYPE:
        subtitle = details.get("ownerName")
    backdrop = details.get("stillPath") or details.get("backdropPath")
    info = {
        "mediaType": mediaType,
        "mediaId": mediaId,
        "title": title,
        "subtitle": subtitle,
        "posterUrl": imageUrl(details.get("posterPath"), TMDB_POSTER_BASE),
        "backdropUrl": imageUrl(backdrop, TMDB_BACKDROP_BASE),
    }
    if mediaType == media_extras.MEDIA_TYPE:
        # The movie, show or anime the extra belongs to, as {type, id, title}.
        info["owner"] = details.get("owner")
    return info


async def nextItem(conn: asyncpg.Connection, mediaType: str, mediaId: int) -> Optional[Dict[str, Any]]:
    """
    What plays after this item. For an episode it is the following episode with a file in play
    order, whatever the profile watched before. Its show page and Next Up suggest from watch
    progress instead. For a track it is the following track of its album with a file. For an extra it is the next
    extra of the same title. The parts of an episode in parts play within its own session.
    """
    if mediaType == media_extras.MEDIA_TYPE:
        return await media_extras.nextExtra(conn, mediaId)
    if mediaType in ("episode", "anime_episode"):
        showType, table, column = (
            ("show", "episodes", "show_id") if mediaType == "episode" else ("anime", "anime_episodes", "anime_id")
        )
        showId = await conn.fetchval(f"SELECT {column} FROM {table} WHERE id = $1", mediaId)
        if showId is None:
            return None
        episodes = await watch_progress._seriesEpisodes(conn, showType, showId)
        following = watch_progress.followingEpisode(episodes, mediaId)
        if following is None:
            return None
        code = watch_progress.episodeCode(following)
        return {
            "mediaType": mediaType,
            "mediaId": following["id"],
            "title": " ".join(part for part in (code, following["title"]) if part),
        }
    if mediaType == "track":
        row = await conn.fetchrow(
            """
            SELECT n.id, n.title FROM tracks t
            JOIN tracks n ON n.album_id = t.album_id AND n.has_file AND n.id <> t.id
            WHERE t.id = $1 AND t.album_id IS NOT NULL
              AND (COALESCE(n.disk_number, 1), COALESCE(n.track_position, 0), n.id)
                > (COALESCE(t.disk_number, 1), COALESCE(t.track_position, 0), t.id)
            ORDER BY COALESCE(n.disk_number, 1), COALESCE(n.track_position, 0), n.id
            LIMIT 1
            """,
            mediaId,
        )
        if row is None:
            return None
        return {"mediaType": "track", "mediaId": row["id"], "title": row["title"]}
    return None


async def withImage(conn: asyncpg.Connection, item: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """
    The next item with imageUrl. An episode shows its still, else its show's backdrop, since the
    next item card is wide. A track shows its album cover, and anything without a backdrop its poster.
    """
    if item is None:
        return None
    key = (item["mediaType"], item["mediaId"])
    details = (await watch_progress._itemDetails(conn, [key])).get(key) or {}
    still = details.get("stillPath")
    backdrop = details.get("backdropPath")
    poster = details.get("posterPath") or backdrop
    if still:
        image = imageUrl(still, TMDB_BACKDROP_BASE)
    elif backdrop and item["mediaType"] != "track":
        image = imageUrl(backdrop, TMDB_BACKDROP_BASE)
    else:
        image = imageUrl(poster, TMDB_POSTER_BASE)
    return {**item, "imageUrl": image}


async def segmentStartsFor(
    db: Union[asyncpg.Connection, asyncpg.Pool], row: Dict[str, Any], chosen: playbackDecision.PlaybackDecision
) -> Optional[List[float]]:
    """
    Segment start times of an HLS session. Copied video follows the file's keyframes, which
    are read now when the background probe has not stored them yet. db is a pool in requests, so
    no connection is held while ffprobe reads the file. Converted video uses fixed
    segments with short ones first, audio-only files fixed segments throughout. None when a copied video's keyframes can't be read.
    """
    duration = row.get("duration_seconds")
    if chosen.videoAction == "convert":
        return segments.convertedSegmentStarts(duration)
    if chosen.videoAction != "copy":
        return segments.fixedSegmentStarts(duration)
    keyframes = await media_files.keyframesFor(db, row["id"])
    if keyframes is None:
        await media_files.probeStoredFile(db, row["file_path"])
        keyframes = await media_files.keyframesFor(db, row["id"])
    if not keyframes:
        return None
    return segments.keyframeSegmentStarts(keyframes, duration)


def subtitleTrack(
    stream: Dict[str, Any],
    playSessionId: Optional[str] = None,
    token: Optional[str] = None,
    offsets: Optional[Dict[str, int]] = None,
) -> Dict[str, Any]:
    """
    One numbered subtitle stream as the player lists it. url and vttUrl are the WebVTT link of
    a text track, assUrl serves an ASS or SSA track untouched and supUrl a PGS track as a .sup
    stream. Links are None without a play session.
    """
    apiIndex = stream["apiIndex"]
    kind = subtitle_tracks.subtitleFormat(stream)
    key = subtitle_tracks.trackKey(stream)
    base = f"/stream/{playSessionId}/subs/{apiIndex}" if playSessionId and token else None
    vttUrl = f"{base}.vtt?t={token}" if base and playbackDecision.isTextSubtitle(stream) else None
    return {
        "index": apiIndex,
        "language": stream.get("language"),
        "title": stream.get("title"),
        "codec": stream.get("codec"),
        "forced": bool(stream.get("forced")),
        "hearingImpaired": bool(stream.get("hearingImpaired")),
        "default": bool(stream.get("default")),
        "external": bool(stream.get("external")),
        "format": kind,
        "trackKey": key,
        "url": vttUrl,
        "vttUrl": vttUrl,
        "assUrl": f"{base}.ass?t={token}" if base and kind == subtitle_tracks.FORMAT_ASS else None,
        "supUrl": f"{base}.sup?t={token}" if base and kind == subtitle_tracks.FORMAT_PGS else None,
        "offsetMs": (offsets or {}).get(key, 0) if key else 0,
    }


def trackLists(
    streams: List[Dict[str, Any]],
    subtitles: List[Dict[str, Any]],
    playSessionId: str,
    token: str,
    offsets: Optional[Dict[str, int]] = None,
) -> Dict[str, Any]:
    audioTracks = [
        {
            "index": stream.get("index"),
            "language": stream.get("language"),
            "title": stream.get("title"),
            "codec": stream.get("codec"),
            "channels": stream.get("channels"),
            "default": bool(stream.get("default")),
        }
        for stream in playbackDecision.audioStreams(streams)
    ]
    subtitleTracks = [subtitleTrack(stream, playSessionId, token, offsets) for stream in subtitles]
    return {"audioTracks": audioTracks, "subtitleTracks": subtitleTracks}


def subtitleRecordEntry(stream: Dict[str, Any]) -> Dict[str, Any]:
    """Where the stream service reads one subtitle track from."""
    return {
        "index": None if stream.get("external") else stream.get("index"),
        "path": stream.get("path") if stream.get("external") else None,
        "codec": stream.get("codec"),
    }


def subtitleRecords(subtitles: List[Dict[str, Any]]) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """The text and PGS subtitle entries of a play session record, by API index."""
    return {
        "subtitles": {
            str(stream["apiIndex"]): subtitleRecordEntry(stream)
            for stream in subtitles
            if playbackDecision.isTextSubtitle(stream)
        },
        "imageSubtitles": {
            str(stream["apiIndex"]): subtitleRecordEntry(stream)
            for stream in subtitles
            if subtitle_tracks.subtitleFormat(stream) == subtitle_tracks.FORMAT_PGS
        },
    }


@dataclass
class ChoiceContext:
    """What picking a file and deciding how it plays needs, read once per request."""

    profile: Dict[str, Any]
    # The movie, show or anime the track and version choices are stored for, or None.
    owner: Optional[tuple]
    stored: Dict[str, Any]
    caps: playbackDecision.DeviceCapabilities
    client: Any
    hardwareEncodes: Any
    toneMapAvailable: bool
    hardwareInfo: Any
    remote: bool
    limit: Any
    canTranscode: bool
    hdrMode: str
    toneMapMethod: Optional[str]


async def choiceContext(
    conn: asyncpg.Connection,
    request: Request,
    currentUser: UserWithPermissions,
    profile: Dict[str, Any],
    mediaType: str,
    mediaId: int,
    capabilities: DeviceCapabilitiesBody,
    options: Any,
) -> ChoiceContext:
    """
    The stored choices, device, quality limits and server hardware a session decides with. options
    carries the request's maxHeight, maxBitrate and hdrMode.
    """
    # The track choices stored for the series or the movie come before the profile's languages.
    owner = (
        await show_preferences.seriesOf(conn, mediaType, mediaId)
        if mediaType in show_preferences.CHOICE_TYPES
        else None
    )
    stored = await show_preferences.load(conn, profile["id"], *owner) if owner else {}
    client = await getCacheClient()
    hardwareEncodes, toneMapAvailable, hardwareInfo = await limits.streamHardware(client)
    remote = not quality.isLocalAddress(clientAddress(request))
    budget = await quality.remoteBudget(client, conn) if remote else None
    limit = quality.sessionLimit(profile, remote, options.maxHeight, options.maxBitrate, budget)
    toneMapping = profile.get("tone_mapping")
    return ChoiceContext(
        profile=profile,
        owner=owner,
        stored=stored,
        caps=playbackDecision.DeviceCapabilities.fromDict(capabilities.model_dump()),
        client=client,
        hardwareEncodes=hardwareEncodes,
        toneMapAvailable=toneMapAvailable,
        hardwareInfo=hardwareInfo,
        remote=remote,
        limit=limit,
        canTranscode=TRANSCODE_PERMISSION in (currentUser.permissions or []),
        hdrMode=options.hdrMode or profile.get("hdr_mode") or playbackDecision.HDR_MODE_AUTO,
        toneMapMethod=toneMapping if toneMapping and toneMapping != "auto" else None,
    )


def tracksFor(context: ChoiceContext, row: Dict[str, Any], body: Any, isTrack: bool) -> tuple:
    """
    The streams of a file with the audio and subtitle a session plays, as (streams, audio,
    subtitles, subtitle). body carries the requested audioStreamIndex and subtitleStreamIndex.
    """
    streams = row.get("streams") or []
    audioLanguage = show_preferences.audioLanguage(playbackDecision.audioStreams(streams), context.stored)
    audio = chooseAudio(
        streams, getattr(body, "audioStreamIndex", None), audioLanguage or context.profile.get("audio_language")
    )
    subtitles = [] if isTrack else numberedSubtitles(streams)
    subtitleSent = "subtitleStreamIndex" in body.model_fields_set
    decided, subtitle = (
        (False, None)
        if subtitleSent
        else show_preferences.pickSubtitle(subtitles, context.stored, playbackDecision.isTextSubtitle)
    )
    if not decided:
        subtitle = chooseSubtitle(
            subtitles,
            getattr(body, "subtitleStreamIndex", None),
            subtitleSent,
            audio,
            context.profile.get("subtitle_language"),
        )
    return streams, audio, subtitles, subtitle


def decideFor(
    context: ChoiceContext,
    row: Dict[str, Any],
    audio: Optional[Dict[str, Any]],
    subtitle: Optional[Dict[str, Any]],
    isTrack: bool,
    contentFactor: Optional[float] = None,
    serverAudio: Optional[server_audio.AudioPlan] = None,
) -> playbackDecision.PlaybackDecision:
    """How a file plays on the device. Raises PlaybackRefused when it can't."""
    # The player draws PGS subtitles itself from the .sup stream, so only other image formats are burned in.
    drawnByPlayer = subtitle_tracks.subtitleFormat(subtitle) == subtitle_tracks.FORMAT_PGS
    return playbackDecision.decidePlayback(
        row,
        audio,
        None if drawnByPlayer else subtitle,
        context.caps,
        maxHeight=context.limit.maxHeight,
        maxBitrate=context.limit.maxBitrate,
        canTranscode=context.canTranscode,
        hardwareEncodes=context.hardwareEncodes,
        toneMapAvailable=context.toneMapAvailable,
        isTrack=isTrack,
        hdrMode=context.hdrMode,
        toneMapMethod=context.toneMapMethod,
        dolbyVisionReshape=bool(context.hardwareInfo and context.hardwareInfo.dolbyVisionFilter),
        dolbyVisionMaxHeight=quality.dolbyVisionMaxHeight(context.hardwareInfo),
        contentFactor=contentFactor,
        serverAudio=serverAudio,
    )


def serverAudioSettings(body: "SessionRequest", isTrack: bool, listen: bool) -> Optional[Dict[str, Any]]:
    """The full audio settings of a request's serverAudio, or None without it. 422 when they are not valid."""
    if body.serverAudio is None or isTrack or listen:
        return None
    try:
        return player_settings.audioSettings(body.serverAudio)
    except player_settings.PlayerSettingsError as error:
        raise HTTPException(status_code=422, detail=str(error))


def pickVersion(context: ChoiceContext, files: List[Dict[str, Any]], body: Any, listen: bool) -> Dict[str, Any]:
    """
    The version a session without a fileId plays. The versions matching the profile's remembered
    choice come first. Among them, or among all versions without a match, the one the device plays
    best wins, see app.services.playback.versions.chooseAutomatic. Listen mode plays the first.
    """
    candidates = playbackVersions.chooseRemembered(files, context.stored) or files
    if len(candidates) == 1 or listen:
        return candidates[0]

    def decide(row: Dict[str, Any]) -> Optional[playbackDecision.PlaybackDecision]:
        try:
            _streams, audio, _subtitles, subtitle = tracksFor(context, row, body, False)
            return decideFor(context, row, audio, subtitle, False)
        except HTTPException, playbackDecision.PlaybackRefused:
            return None

    heights = [value for value in (context.limit.maxHeight, context.caps.maxHeight) if value]
    return playbackVersions.chooseAutomatic(candidates, decide, min(heights) if heights else None)


@router.post("/sessions")
async def createSession(
    body: SessionRequest,
    request: Request,
    currentUser: UserWithPermissions = Depends(get_current_user),
    lease: ConnectionLease = Depends(get_lease),
) -> Dict[str, Any]:
    """Start a play session. See the module docstring and the player contract for the answer's shape."""
    conn = lease.conn
    if body.mediaType == media_extras.MEDIA_TYPE:
        # An extra follows its movie, show or anime for permissions and the content filter.
        profile = await profiles.activeProfile(conn, currentUser)
        problem = await media_extras.accessProblem(conn, currentUser.permissions, profile, body.mediaId)
        if problem:
            raise HTTPException(status_code=problem[0], detail=problem[1])
    else:
        requirePlay(currentUser, body.mediaType)
        profile = await profiles.activeProfile(conn, currentUser)
        if not await profiles.itemVisible(conn, profile, body.mediaType, body.mediaId):
            raise HTTPException(status_code=404, detail="This item is not available on this profile.")
    blocked = await profiles.playbackAllowed(conn, profile)
    if blocked:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=blocked)
    # Listing folders and probing files can be slow, so neither holds a connection.
    async with lease.released() as pool:
        allFiles = await media_files.playableFiles(pool, body.mediaType, body.mediaId)
    conn = lease.conn
    files = [row for row in allFiles if row["id"] == body.fileId] if body.fileId is not None else allFiles
    if not files:
        raise HTTPException(status_code=404, detail="There is no playable file for this item.")
    isTrack = body.mediaType == "track"
    listen = body.audioOnly and not isTrack
    context = await choiceContext(
        conn, request, currentUser, profile, body.mediaType, body.mediaId, body.capabilities, body
    )
    if body.fileId is None and len(files) > 1:
        # An episode in parts starts from its first part, whichever version suits the device.
        row = episode_matching.firstPart(files, pickVersion(context, files, body, listen))
    else:
        row = files[0]
    # An episode in parts resumes in the part its stored position falls in, see app.services.episode_parts.
    partStart = None
    if body.fileId is None and body.startPosition is None:
        parts = episode_parts.partsOf(allFiles, row)
        if parts:
            resume = await watch_progress.resumePosition(conn, profile["id"], body.mediaType, body.mediaId)
            row, partStart = episode_parts.locate(parts, resume)
    if body.rememberVersion and body.fileId is not None and context.owner:
        context.stored = await playbackVersions.remember(conn, profile["id"], context.owner, row)
    series, showStored, caps, client = context.owner, context.stored, context.caps, context.client
    limit, remote, hardwareInfo = context.limit, context.remote, context.hardwareInfo
    streams, audio, subtitles, subtitle = tracksFor(context, row, body, isTrack)
    contentFactor = await nightPrepStore.factorFor(conn, row["id"], row.get("file_size"))
    serverAudioWanted = serverAudioSettings(body, isTrack, listen)
    loudness = await mediaLoudness.loudnessFor(conn, row["id"], audio.get("index") if audio else None)
    audioPlan = None
    if serverAudioWanted is not None and audio is not None:
        audioPlan = server_audio.buildAudioPlan(
            serverAudioWanted,
            audio.get("channels"),
            audio.get("channelLayout"),
            loudness["integrated"] if loudness else None,
        )
    try:
        if listen:
            subtitle = None
            chosen = playbackDecision.decideListen(audio, caps, canTranscode=context.canTranscode)
        else:
            chosen = decideFor(context, row, audio, subtitle, isTrack, contentFactor, audioPlan)
    except playbackDecision.PlaybackRefused as refusal:
        raise HTTPException(status_code=refusal.status, detail=refusal.reason)

    # A night prep copy this device plays as it is replaces a conversion. Its audio is not the one
    # the viewer's server audio settings ask for.
    playPath = None
    if not listen and audioPlan is None and chosen.method == playbackDecision.METHOD_TRANSCODE:
        copy = await nightPrepStore.readyCopy(conn, row["id"], row.get("file_size"))
        copyDecision = nightPrepPlan.decideCopy(
            chosen, copy, row, audio, caps, maxHeight=limit.maxHeight, maxBitrate=limit.maxBitrate
        )
        if copyDecision is not None:
            chosen, playPath = copyDecision, copy["path"]
            await nightPrepStore.markUsed(conn, row["id"])

    if client is None:
        raise HTTPException(status_code=503, detail="Playback needs the cache server, which can't be reached.")
    playSessionId = str(uuid.uuid4())
    if chosen.method == playbackDecision.METHOD_TRANSCODE:
        if not await limits.conversionAllowed(
            conn, client, limits.conversionKind(chosen.toDict()), reserveAs=playSessionId
        ) and not await poolClient.hasRoom(client):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=SERVER_BUSY)

    starts = None
    if chosen.streamType == playbackDecision.STREAM_HLS:
        async with lease.released() as pool:
            starts = await segmentStartsFor(pool, row, chosen)
        conn = lease.conn
        if starts is None:
            await records.releaseReservation(client, playSessionId)
            raise HTTPException(
                status_code=500, detail="The keyframes of this file could not be read, so it can't be streamed."
            )

    duration = float(row.get("duration_seconds") or 0)
    if body.startPosition is not None:
        startPosition = float(body.startPosition)
    elif partStart is not None:
        startPosition = partStart
    else:
        startPosition = await watch_progress.resumePosition(conn, profile["id"], body.mediaType, body.mediaId)
        if not startPosition and body.mediaType == "episode":
            # An episode sharing a file with others, such as S04E15-E16, starts at its own half.
            startPosition = await episode_matching.sharedFilePosition(
                conn, body.mediaId, row.get("chapters") or [], duration
            )
    if duration > 0:
        startPosition = min(max(0.0, startPosition), max(0.0, duration - 1))

    token = signStreamToken(
        {"u": currentUser.id, "s": playSessionId, "f": row["id"]}, records.STREAM_TOKEN_TTL_SECONDS
    )
    video = playbackDecision.mainVideo(streams) if not (isTrack or listen) else None
    fonts = [] if isTrack or listen else subtitle_tracks.fontAttachments(streams)
    fontVersion = None
    if fonts:
        fontVersion = await asyncio.to_thread(playbackFonts.fileVersion, row["file_path"], row.get("file_size"))
        await playbackFonts.saveFontSource(client, row["id"], row["file_path"], fontVersion, fonts)
    burn = None
    if chosen.burnSubtitle and subtitle is not None:
        burn = {
            "index": None if subtitle.get("external") else subtitle.get("index"),
            "path": subtitle.get("path") if subtitle.get("external") else None,
            "codec": subtitle.get("codec"),
        }
    analysis = await sessionAnalysis(conn, row, playSessionId, token)
    record = {
        "playSessionId": playSessionId,
        "userId": currentUser.id,
        "userSessionId": currentUser.sessionId,
        "profileId": profile["id"],
        "profileLimits": profiles.limitSnapshot(profile),
        "mediaType": body.mediaType,
        "mediaId": body.mediaId,
        "fileId": row["id"],
        # partOffset, partsDuration and lastPart of an episode in parts, which progress reports add up.
        **(episode_parts.span(episode_parts.partsOf(allFiles, row), row) or {}),
        "path": row["file_path"],
        "playPath": playPath,
        "fileSize": row.get("file_size"),
        "duration": duration,
        # Stopping from here on finishes the item, see finishPoint.
        "finishPoint": finishPoint(analysis["markers"], duration) if not isTrack else None,
        "startPosition": startPosition,
        "method": chosen.method,
        "streamType": chosen.streamType,
        "decision": chosen.toDict(),
        "conversionKind": limits.conversionKind(chosen.toDict()),
        "video": (
            {
                "index": video.get("index"),
                "codec": video.get("codec"),
                "width": video.get("width"),
                "height": video.get("height"),
                "pixFmt": video.get("pixFmt"),
                "hdrType": row.get("hdr_type"),
                "fps": video.get("fps"),
                "profile": video.get("profile"),
            }
            if video
            else None
        ),
        "container": row.get("container"),
        "audioIndex": audio.get("index") if audio else None,
        "audioBitRate": audio.get("bitRate") if audio else None,
        "bitRate": row.get("bit_rate"),
        "segmentStarts": starts,
        "segmentKind": "keyframes" if chosen.videoAction == "copy" else "fixed",
        **subtitleRecords(subtitles),
        "fonts": fonts,
        "fontVersion": fontVersion,
        "burnSubtitle": burn,
        # The subtitle selected when the session started, which a screenshot draws by default.
        "activeSubtitle": (
            {**subtitleRecordEntry(subtitle), "apiIndex": subtitle["apiIndex"]} if subtitle is not None else None
        ),
        "listen": listen,
    }
    record["clientAddress"] = clientAddress(request)
    rungs = quality.ladderRungs(chosen, video, limit)
    qualityInfo = quality.qualitySummary(row, video, chosen, limit, remote, rungs, hardwareInfo)
    record.update({"ladder": rungs, "remote": remote, "quality": qualityInfo})
    await records.saveRecord(client, record)
    if remote:
        await quality.registerRemote(client, playSessionId, quality.streamBitrate(chosen, row, audio))
    await profiles.countWatchTime(profile["id"], playSessionId, paused=False)
    media = await mediaInfo(conn, body.mediaType, body.mediaId)
    await playbackHistory.startEntry(conn, record, media, record["clientAddress"])
    await playbackActivity.publishChanged()

    if currentUser.sessionId:
        try:
            await conn.execute(
                "UPDATE user_sessions SET capabilities = $2::text::jsonb WHERE id = $1",
                currentUser.sessionId,
                json.dumps(body.capabilities.model_dump()),
            )
        except Exception as error:
            logger.warning(f"Could not store the device capabilities of session {currentUser.sessionId}. {error}")

    if chosen.streamType == playbackDecision.STREAM_FILE:
        streamUrl = f"/stream/{playSessionId}/file?t={token}"
    else:
        streamUrl = f"/stream/{playSessionId}/master.m3u8?t={token}"
    selectedSubtitle = subtitle["apiIndex"] if subtitle is not None else None
    offsets = await subtitle_offsets.offsetsFor(conn, profile["id"], row["id"]) if subtitles else {}
    profileAutoplay = bool(profile.get("autoplay_next", True))
    showPreferences = (
        show_preferences.describe(showStored, *series, profileAutoplay)
        if series and series[0] in show_preferences.SERIES_TYPES
        else None
    )
    titleSettings = showStored.get("player_settings") if series else None
    spoilerFree = False
    if profile.get("spoiler_free") and body.mediaType in ("episode", "anime_episode"):
        progress = await watch_progress.progressFor(conn, profile["id"], [(body.mediaType, body.mediaId)])
        spoilerFree = not (progress.get(watch_progress.itemRef(body.mediaType, body.mediaId)) or {}).get("watched")
    return {
        "playSessionId": playSessionId,
        "fileId": row["id"],
        # Every version of the title when it has two or more, else empty.
        "versions": playbackVersions.describeAll(episode_parts.withoutLaterParts(allFiles)),
        # The next part of an episode split over several files, which the player plays at this one's end.
        "nextPartFileId": episode_matching.nextPartFileId(allFiles, row),
        "method": chosen.method,
        "reasons": chosen.reasons,
        "streamType": chosen.streamType,
        "streamUrl": streamUrl,
        "duration": duration,
        "startPosition": startPosition,
        "media": media,
        "video": (
            {
                "codec": video.get("codec"),
                "width": video.get("width"),
                "height": video.get("height"),
                "hdrType": row.get("hdr_type"),
                # Frames per second, which frame stepping moves by.
                "frameRate": video.get("fps") or row.get("video_fps"),
            }
            if video
            else None
        ),
        **trackLists(streams, subtitles, playSessionId, token, offsets),
        "fontsUrl": f"/stream/{playSessionId}/fonts?t={token}" if fonts else None,
        "fonts": playbackFonts.fontLinks(currentUser.id, row["id"], fontVersion, fonts) if fonts else [],
        "subtitleStyle": subtitle_style.profileStyle(profile),
        # The profile's player settings with the title's remembered override on top.
        "playerSettings": player_settings.effectiveSettings(profile.get("player_settings"), titleSettings),
        "playerSettingsRemembered": player_settings.titleOverride(titleSettings) is not None,
        # The measured loudness of the selected audio track, or null before it is measured.
        "loudness": loudness,
        "eqPresets": player_settings.storedPresets(profile.get("eq_presets")),
        "chapters": [
            {"start": chapter.get("start"), "end": chapter.get("end"), "title": chapter.get("title")}
            for chapter in row.get("chapters") or []
            if chapter.get("start") is not None and math.isfinite(chapter.get("start"))
        ],
        "selectedAudioIndex": audio.get("index") if audio else None,
        "selectedSubtitleIndex": selectedSubtitle,
        "next": await withImage(conn, await nextItem(conn, body.mediaType, body.mediaId)),
        "quality": qualityInfo,
        "autoplayNext": showPreferences["effectiveAutoplayNext"] if showPreferences else profileAutoplay,
        "showPreferences": showPreferences,
        "listen": listen,
        # The profile's ambient light, and whether seek previews of this unwatched episode stay hidden.
        "ambientMode": bool(profile.get("ambient_mode")),
        "spoilerFree": spoilerFree,
        **analysis,
    }


def finishPoint(markers: List[Dict[str, Any]], duration: float) -> Optional[float]:
    """
    The position where the players offer what comes next. The credits when their marker lies in the
    second half, otherwise UP_NEXT_LEAD_SECONDS before the end. Moving on or leaving from there on
    counts as having watched the item. None while the duration is unknown.
    """
    if duration <= 0:
        return None
    credits = next(
        (
            marker["start"]
            for marker in markers
            if marker["kind"] == "credits" and duration / 2 < marker["start"] < duration
        ),
        None,
    )
    return credits if credits is not None else max(duration / 2, duration - UP_NEXT_LEAD_SECONDS)


async def readJsonBody(request: Request, model):
    """The request body parsed as JSON whatever its content type, since beacons send text/plain."""
    raw = await request.body()
    try:
        data = json.loads(raw or b"{}")
        return model.model_validate(data)
    except (ValueError, ValidationError) as error:
        raise HTTPException(status_code=422, detail=f"The request body is not valid. {error}")


async def authorizedRecord(
    request: Request, playSessionId: str, currentUser: Optional[UserWithPermissions]
) -> Optional[Dict[str, Any]]:
    """
    The record of a play session the caller owns, or None when it has ended. The stream
    token in t proves the user and session, and a bearer token proves the user.
    """
    token = request.query_params.get("t")
    if token:
        try:
            claims = verifyStreamToken(token)
        except StreamTokenError:
            raise HTTPException(status_code=401, detail="The stream link is not valid.")
        if claims.get("s") != playSessionId:
            raise HTTPException(status_code=403, detail="The stream link belongs to another session.")
        userId = claims.get("u")
    elif currentUser is not None:
        userId = currentUser.id
    else:
        raise HTTPException(
            status_code=401, detail="Could not validate credentials", headers={"WWW-Authenticate": "Bearer"}
        )
    client = await getCacheClient()
    if client is None:
        raise HTTPException(status_code=503, detail="Playback needs the cache server, which can't be reached.")
    record = await records.loadRecord(client, playSessionId)
    if record is None:
        return None
    if record.get("userId") != userId:
        raise HTTPException(status_code=403, detail="This play session belongs to another user.")
    # A watch party guest's session reports through the guest routes, never to an account.
    if record.get("guestMemberId") is not None:
        raise HTTPException(status_code=403, detail="This play session belongs to a watch party guest.")
    return record


async def recordProfileId(record: Dict[str, Any]) -> int:
    """The profile a play session reports for. Records without one belong to the account's default profile."""
    if record.get("profileId"):
        return int(record["profileId"])
    pool = await get_pool()
    async with pool.acquire() as conn:
        return await profiles.profileForRecord(conn, record)


@router.post("/sessions/{playSessionId}/progress", status_code=204)
async def reportProgress(
    playSessionId: str,
    request: Request,
    currentUser: Optional[UserWithPermissions] = Depends(optionalCurrentUser),
) -> Response:
    """
    Save the position of a session and keep it alive. 410 when the session has ended. When
    the profile reached its daily watch time or its bedtime the session ends and the answer
    is 200 with {stop: true, reason}.
    """
    body = await readJsonBody(request, ProgressBody)
    record = await authorizedRecord(request, playSessionId, currentUser)
    if record is None:
        stopped = await playbackActivity.stoppedMessage(await getCacheClient(), playSessionId)
        if stopped:
            return JSONResponse({"stop": True, "reason": stopped, "stoppedByAdmin": True})
        raise HTTPException(status_code=410, detail="This playback session has ended.")
    client = await getCacheClient()
    if not await records.touchRecord(client, record):
        raise HTTPException(status_code=410, detail="This playback session has ended.")
    profileId = await recordProfileId(record)
    position, duration, ended = episode_parts.combinedReport(
        record, body.position, record.get("duration") or None, body.ended
    )
    # The writes below touch separate keys, so they go out together and the report waits for
    # one round trip to Dragonfly instead of one per write.
    writes = [
        playbackActivity.notePosition(client, playSessionId, body.position, body.paused or body.ended),
        watch_progress.recordProgress(
            profileId,
            record["mediaType"],
            record["mediaId"],
            position,
            duration,
            fileId=record.get("fileId"),
            ended=ended,
        ),
    ]
    if record.get("method") == playbackDecision.METHOD_TRANSCODE:
        if body.paused or body.ended:
            writes.append(records.releaseConversion(client, playSessionId))
        else:
            writes.append(records.markConversionActive(client, playSessionId))
    secondsToday, *_written = await asyncio.gather(
        profiles.countWatchTime(profileId, playSessionId, paused=body.paused or body.ended), *writes
    )
    profileLimits = record.get("profileLimits")
    if profileLimits:
        reason = profiles.limitReason(profileLimits, secondsToday or 0.0)
        if reason:
            await records.endRecord(client, record)
            await playbackHistory.sessionEnded(client, playSessionId, body.position, playbackHistory.END_LIMIT)
            return JSONResponse({"stop": True, "reason": reason})
    return Response(status_code=204)


@router.get("/sessions/{playSessionId}/stats")
async def sessionStatsRoute(
    playSessionId: str,
    request: Request,
    currentUser: Optional[UserWithPermissions] = Depends(optionalCurrentUser),
) -> Dict[str, Any]:
    """The source, output and encoder details of a live session, for the player's stats overlay."""
    record = await authorizedRecord(request, playSessionId, currentUser)
    if record is None:
        raise HTTPException(status_code=410, detail="This playback session has ended.")
    encoder = await records.loadEncoder(await getCacheClient(), playSessionId)
    return playbackStats.sessionStats(record, encoder)


@router.post("/sessions/{playSessionId}/stop", status_code=204)
async def stopSession(
    playSessionId: str,
    request: Request,
    currentUser: Optional[UserWithPermissions] = Depends(optionalCurrentUser),
) -> Response:
    """
    End a session, saving its last position. A session that ends at the credits or later finished
    its item, so moving on to the next episode there marks this one watched. One whose item goes
    on in a new session of the same device finished nothing yet. The stream service stops its
    ffmpeg when the record is gone.
    """
    body = await readJsonBody(request, StopBody)
    record = await authorizedRecord(request, playSessionId, currentUser)
    if record is None:
        return Response(status_code=204)
    client = await getCacheClient()
    await records.endRecord(client, record)
    await playbackHistory.sessionEnded(client, playSessionId, body.position, playbackHistory.END_VIEWER)
    profileId = await recordProfileId(record)
    await profiles.countWatchTime(profileId, playSessionId, paused=True)
    if body.position is not None:
        point = record.get("finishPoint")
        finished = (
            point is not None and body.position >= point and not await records.continuesInAnother(client, record)
        )
        position, duration, ended = episode_parts.combinedReport(
            record, body.position, record.get("duration") or None, finished
        )
        await watch_progress.recordProgress(
            profileId,
            record["mediaType"],
            record["mediaId"],
            position,
            duration,
            fileId=record.get("fileId"),
            ended=ended,
        )
    return Response(status_code=204)


class ShowSubtitleChoice(BaseModel):
    enabled: bool
    language: Optional[str] = Field(None, max_length=16)
    forced: bool = False
    hearingImpaired: bool = False


class ShowPreferencesBody(BaseModel):
    # Null follows the profile's autoplay setting.
    autoplayNext: Optional[bool] = None
    audioLanguage: Optional[str] = Field(None, max_length=16)
    # Null forgets the stored subtitle choice.
    subtitle: Optional[ShowSubtitleChoice] = None
    # A partial {audio, picture} override of the profile's player settings for the title. A leaf
    # sent as null goes back to the profile's value, and null forgets the whole override.
    playerSettings: Optional[Dict[str, Any]] = None


ShowPreferenceKind = Literal["show", "anime", "episode", "anime_episode", "movie"]


async def _showPreferenceTarget(
    conn: asyncpg.Connection, currentUser: UserWithPermissions, kind: str, itemId: int
) -> tuple:
    """The active profile and the series of a show preferences route, after the permission and visibility checks."""
    series = await show_preferences.seriesOf(conn, kind, itemId)
    if series is None:
        raise HTTPException(status_code=404, detail="This title is not in the library.")
    showType, showId = series
    scope = show_preferences.SERIES_SCOPES[showType]
    if f"{scope}.play" not in (currentUser.permissions or []):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Your account is not allowed to play {SCOPE_NAMES.get(scope, scope)}.",
        )
    profile = await profiles.activeProfile(conn, currentUser)
    if kind in show_preferences.CHOICE_TYPES and not await profiles.itemVisible(conn, profile, kind, itemId):
        raise HTTPException(status_code=404, detail="This item is not available on this profile.")
    return profile, showType, showId


@router.get("/show-preferences/{kind}/{itemId}")
async def getShowPreferences(
    kind: ShowPreferenceKind,
    itemId: int,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """The active profile's autoplay and track choices for a show or anime, found from the series or one episode,
    or its track choices for a movie."""
    profile, showType, showId = await _showPreferenceTarget(conn, currentUser, kind, itemId)
    stored = await show_preferences.load(conn, profile["id"], showType, showId)
    return show_preferences.describe(stored, showType, showId, bool(profile.get("autoplay_next", True)))


@router.put("/show-preferences/{kind}/{itemId}")
async def saveShowPreferences(
    kind: ShowPreferenceKind,
    itemId: int,
    body: ShowPreferencesBody,
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> Dict[str, Any]:
    """Store the fields the body names for the active profile, keeping the others."""
    profile, showType, showId = await _showPreferenceTarget(conn, currentUser, kind, itemId)
    changes: Dict[str, Any] = {}
    if "autoplayNext" in body.model_fields_set:
        if showType not in show_preferences.SERIES_TYPES and body.autoplayNext is not None:
            raise HTTPException(status_code=400, detail="Autoplay is set for shows and anime only.")
        changes["autoplay_next"] = body.autoplayNext
    if "audioLanguage" in body.model_fields_set:
        changes["audio_language"] = normalizeLanguage(body.audioLanguage)
    if "subtitle" in body.model_fields_set:
        changes.update(
            show_preferences.subtitleChanges(body.subtitle.model_dump() if body.subtitle is not None else None)
        )
    if "playerSettings" in body.model_fields_set:
        if body.playerSettings is None:
            changes["player_settings"] = None
        else:
            try:
                checked = player_settings.checkChanges(body.playerSettings, player_settings.TITLE_SECTIONS)
            except player_settings.PlayerSettingsError as error:
                raise HTTPException(status_code=422, detail=str(error))
            current = (await show_preferences.load(conn, profile["id"], showType, showId)).get("player_settings")
            changes["player_settings"] = player_settings.mergeStored(current, checked, player_settings.TITLE_SECTIONS)
    stored = await show_preferences.save(conn, profile["id"], showType, showId, changes)
    return show_preferences.describe(stored, showType, showId, bool(profile.get("autoplay_next", True)))


class VersionsRequest(BaseModel):
    mediaType: Literal["movie", "episode", "anime_episode"]
    mediaId: int
    maxHeight: Optional[int] = Field(None, ge=144)
    maxBitrate: Optional[int] = Field(None, ge=100_000)
    hdrMode: Optional[Literal["auto", "alwaysSdr", "preferHdr"]] = None
    capabilities: DeviceCapabilitiesBody


class VersionChoiceBody(BaseModel):
    # Null forgets the remembered version, so sessions pick one for the device again.
    fileId: Optional[int] = None


async def _versionTarget(
    lease: ConnectionLease, currentUser: UserWithPermissions, mediaType: str, mediaId: int
) -> tuple:
    """The active profile and the item's versions, after the permission and visibility checks."""
    requirePlay(currentUser, mediaType)
    profile = await profiles.activeProfile(lease.conn, currentUser)
    if not await profiles.itemVisible(lease.conn, profile, mediaType, mediaId):
        raise HTTPException(status_code=404, detail="This item is not available on this profile.")
    async with lease.released() as pool:
        files = await media_files.playableFiles(pool, mediaType, mediaId)
    if not files:
        raise HTTPException(status_code=404, detail="There is no playable file for this item.")
    return profile, files


@router.post("/versions")
async def listVersions(
    body: VersionsRequest,
    request: Request,
    currentUser: UserWithPermissions = Depends(get_current_user),
    lease: ConnectionLease = Depends(get_lease),
) -> Dict[str, Any]:
    """
    The versions of a movie or episode with the one a session started from this device without a
    fileId plays, as defaultFileId. rememberedFileId names the version matching the profile's
    remembered choice, or is null when nothing is remembered or no version matches it.
    """
    profile, files = await _versionTarget(lease, currentUser, body.mediaType, body.mediaId)
    conn = lease.conn
    context = await choiceContext(
        conn, request, currentUser, profile, body.mediaType, body.mediaId, body.capabilities, body
    )
    chosen = pickVersion(context, files, body, False) if len(files) > 1 else files[0]
    remembered = playbackVersions.chooseRemembered(files, context.stored)
    return {
        "mediaType": body.mediaType,
        "mediaId": body.mediaId,
        "versions": playbackVersions.describeAll(files),
        "defaultFileId": chosen["id"],
        "rememberedFileId": remembered[0]["id"] if remembered else None,
        "remembered": playbackVersions.describeRemembered(context.stored),
    }


@router.put("/versions/{mediaType}/{mediaId}/choice")
async def saveVersionChoice(
    mediaType: Literal["movie", "episode", "anime_episode"],
    mediaId: int,
    body: VersionChoiceBody,
    currentUser: UserWithPermissions = Depends(get_current_user),
    lease: ConnectionLease = Depends(get_lease),
) -> Dict[str, Any]:
    """
    Remember the version fileId names for the active profile, for the movie or for the episode's
    show or anime. A null fileId forgets the remembered version.
    """
    profile, files = await _versionTarget(lease, currentUser, mediaType, mediaId)
    conn = lease.conn
    owner = await playbackVersions.ownerOf(conn, mediaType, mediaId)
    if owner is None:
        raise HTTPException(status_code=404, detail="This title is not in the library.")
    row = None
    if body.fileId is not None:
        row = next((file for file in files if file["id"] == body.fileId), None)
        if row is None:
            raise HTTPException(status_code=400, detail="That version is not a file of this item.")
    stored = await playbackVersions.remember(conn, profile["id"], owner, row)
    return {
        "mediaType": mediaType,
        "mediaId": mediaId,
        "rememberedFileId": row["id"] if row is not None else None,
        "remembered": playbackVersions.describeRemembered(stored),
    }
