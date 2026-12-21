"""
Play sessions of watch party guests.

A guest gets an ordinary play session record, so the stream service serves it and it counts
toward the conversion limit and the shared upload budget like any other viewer. The record is
made for the party's item only, under the host's account, with the guest's member id in
guestMemberId and the party in partyId. Its stream token carries the guest id in g. The account progress and stop routes refuse records with a guest, and no
watch progress, watch time or profile is touched for a guest.

The quality cap is the quality the host's player plays, and the conversion permission is the host's. A
guest holds one session at a time. kinora:party:guestsessions:{memberId} indexes the guest's
sessions, so removing the guest or ending the party ends them at once.
"""

import logging
import time
import uuid
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, status

from app.core.cache import getCacheClient
from app.core.stream_tokens import signStreamTokenUntil
from app.services import media_files
from app.services.playback import decision as playbackDecision
from app.services.playback import fonts as playbackFonts
from app.services.playback import history as playbackHistory
from app.services.playback import activity as playbackActivity
from app.services.playback import limits, quality, records
from app.services.subtitles import style as subtitle_style
from app.services.subtitles import tracks as subtitle_tracks
from app.services.watch_party.state import KEY_PREFIX

logger = logging.getLogger(__name__)

TRANSCODE_PERMISSION = "playback.transcode"
GUEST_PROFILE_NAME = "Party guests"
END_REMOVED = "party_guest_removed"


def guestSessionsKey(memberId: int) -> str:
    return f"{KEY_PREFIX}:guestsessions:{memberId}"


def tokenExpiry(now: Optional[float] = None) -> int:
    """The stream token expiry of a guest session."""
    return int((now if now is not None else time.time()) + records.STREAM_TOKEN_TTL_SECONDS)


def guestQualityProfile(party: Dict[str, Any]) -> Dict[str, Any]:
    """A stand-in profile that caps a guest at the quality the host's player plays."""
    return {"name": GUEST_PROFILE_NAME, "max_quality": party.get("quality"), "remote_max_quality": None}


async def endGuestSessions(memberIds: List[int], reason: str = playbackHistory.END_VIEWER, conn=None) -> int:
    """End every play session of the guests, writing history through conn when given. Returns how many ended."""
    client = await getCacheClient()
    if client is None:
        return 0
    ended = 0
    for memberId in memberIds:
        key = guestSessionsKey(memberId)
        for playSessionId in await client.smembers(key) or ():
            record = await records.loadRecord(client, playSessionId)
            if record is not None:
                await records.endRecord(client, record)
                await playbackHistory.sessionEnded(client, playSessionId, None, reason, conn)
                ended += 1
        await client.delete(key)
    if ended:
        await playbackActivity.publishChanged()
    return ended


async def createGuestSession(
    conn,
    party: Dict[str, Any],
    member: Dict[str, Any],
    hostPermissions: set,
    capabilities: Dict[str, Any],
    clientAddress: Optional[str],
    *,
    audioStreamIndex: Optional[int] = None,
    subtitleStreamIndex: Optional[int] = None,
    subtitleSent: bool = False,
    startPosition: Optional[float] = None,
    maxHeight: Optional[int] = None,
) -> Dict[str, Any]:
    """Start a play session of the party's item for a guest and answer like POST /playback/sessions."""
    from app.api.v1.endpoints import playback as playbackRoutes

    mediaType = party["media_type"]
    mediaId = party["media_id"]
    files = await media_files.playableFiles(conn, mediaType, mediaId)
    if not files:
        raise HTTPException(status_code=404, detail="There is no playable file for this title.")
    row = files[0]
    streams = row.get("streams") or []
    isTrack = mediaType == "track"
    audio = playbackRoutes.chooseAudio(streams, audioStreamIndex, None)
    subtitles = [] if isTrack else playbackRoutes.numberedSubtitles(streams)
    subtitle = playbackRoutes.chooseSubtitle(subtitles, subtitleStreamIndex, subtitleSent, audio, None)
    caps = playbackDecision.DeviceCapabilities.fromDict(capabilities)
    client = await getCacheClient()
    if client is None:
        raise HTTPException(status_code=503, detail="Playback needs the cache server, which can't be reached.")
    hardwareEncodes, toneMapAvailable, hardwareInfo = await limits.streamHardware(client)
    remote = not quality.isLocalAddress(clientAddress)
    budget = await quality.remoteBudget(client, conn) if remote else None
    limit = quality.sessionLimit(guestQualityProfile(party), remote, maxHeight, None, budget)
    drawnByPlayer = subtitle_tracks.subtitleFormat(subtitle) == subtitle_tracks.FORMAT_PGS
    try:
        chosen = playbackDecision.decidePlayback(
            row,
            audio,
            None if drawnByPlayer else subtitle,
            caps,
            maxHeight=limit.maxHeight,
            maxBitrate=limit.maxBitrate,
            canTranscode=TRANSCODE_PERMISSION in hostPermissions,
            hardwareEncodes=hardwareEncodes,
            toneMapAvailable=toneMapAvailable,
            isTrack=isTrack,
            hdrMode=playbackDecision.HDR_MODE_AUTO,
            dolbyVisionReshape=bool(hardwareInfo and hardwareInfo.dolbyVisionFilter),
            dolbyVisionMaxHeight=quality.dolbyVisionMaxHeight(hardwareInfo),
        )
    except playbackDecision.PlaybackRefused as refusal:
        raise HTTPException(status_code=refusal.status, detail=refusal.reason)
    playSessionId = str(uuid.uuid4())
    if chosen.method == playbackDecision.METHOD_TRANSCODE:
        if not await limits.conversionAllowed(
            conn, client, limits.conversionKind(chosen.toDict()), reserveAs=playSessionId
        ):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=playbackRoutes.SERVER_BUSY)

    starts = None
    if chosen.streamType == playbackDecision.STREAM_HLS:
        starts = await playbackRoutes.segmentStartsFor(conn, row, chosen)
        if starts is None:
            await records.releaseReservation(client, playSessionId)
            raise HTTPException(
                status_code=500, detail="The keyframes of this file could not be read, so it can't be streamed."
            )
    duration = float(row.get("duration_seconds") or 0)
    start = float(startPosition or 0.0)
    if duration > 0:
        start = min(max(0.0, start), max(0.0, duration - 1))

    # One session per guest. A new one replaces the last, as when the guest changes the audio track.
    await endGuestSessions([member["id"]], conn=conn)

    hostId = party["host_user_id"]
    token = signStreamTokenUntil({"u": hostId, "s": playSessionId, "f": row["id"], "g": member["id"]}, tokenExpiry())
    video = playbackDecision.mainVideo(streams) if not isTrack else None
    fonts = [] if isTrack else subtitle_tracks.fontAttachments(streams)
    fontVersion = None
    if fonts:
        import asyncio

        fontVersion = await asyncio.to_thread(playbackFonts.fileVersion, row["file_path"], row.get("file_size"))
        await playbackFonts.saveFontSource(client, row["id"], row["file_path"], fontVersion, fonts)
    burn = None
    if chosen.burnSubtitle and subtitle is not None:
        burn = {
            "index": None if subtitle.get("external") else subtitle.get("index"),
            "path": subtitle.get("path") if subtitle.get("external") else None,
            "codec": subtitle.get("codec"),
        }
    record = {
        "playSessionId": playSessionId,
        "userId": hostId,
        "userSessionId": None,
        "profileId": None,
        "profileLimits": None,
        "partyId": party["id"],
        "guestMemberId": member["id"],
        "guestName": member["display_name"],
        "mediaType": mediaType,
        "mediaId": mediaId,
        "fileId": row["id"],
        "path": row["file_path"],
        "fileSize": row.get("file_size"),
        "duration": duration,
        "startPosition": start,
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
            }
            if video
            else None
        ),
        "audioIndex": audio.get("index") if audio else None,
        "audioBitRate": audio.get("bitRate") if audio else None,
        "bitRate": row.get("bit_rate"),
        "segmentStarts": starts,
        "segmentKind": "keyframes" if chosen.videoAction == "copy" else "fixed",
        **playbackRoutes.subtitleRecords(subtitles),
        "fonts": fonts,
        "fontVersion": fontVersion,
        "burnSubtitle": burn,
        "clientAddress": clientAddress,
    }
    rungs = quality.ladderRungs(chosen, video, limit)
    qualityInfo = quality.qualitySummary(row, video, chosen, limit, remote, rungs, hardwareInfo)
    record.update({"ladder": rungs, "remote": remote, "quality": qualityInfo})
    await records.saveRecord(client, record)
    indexKey = guestSessionsKey(member["id"])
    await client.sadd(indexKey, playSessionId)
    await client.expire(indexKey, records.SESSION_TTL_SECONDS)
    if remote:
        await quality.registerRemote(client, playSessionId, quality.streamBitrate(chosen, row, audio))
    media = await playbackRoutes.mediaInfo(conn, mediaType, mediaId)
    await playbackHistory.startEntry(conn, record, media, clientAddress)
    try:
        await conn.execute(
            "UPDATE playback_history SET device_name = $2, profile_name = NULL WHERE play_session_id = $1::uuid",
            playSessionId,
            f"Party guest {member['display_name']}"[:255],
        )
    except Exception as error:
        logger.debug(f"Could not name the guest in the history of session {playSessionId}. {error}")
    await playbackActivity.publishChanged()

    if chosen.streamType == playbackDecision.STREAM_FILE:
        streamUrl = f"/stream/{playSessionId}/file?t={token}"
    else:
        streamUrl = f"/stream/{playSessionId}/master.m3u8?t={token}"
    from app.services.media_analysis.session import sessionAnalysis

    return {
        "playSessionId": playSessionId,
        "fileId": row["id"],
        "method": chosen.method,
        "reasons": chosen.reasons,
        "streamType": chosen.streamType,
        "streamUrl": streamUrl,
        "duration": duration,
        "startPosition": start,
        "media": media,
        "video": (
            {
                "codec": video.get("codec"),
                "width": video.get("width"),
                "height": video.get("height"),
                "hdrType": row.get("hdr_type"),
            }
            if video
            else None
        ),
        **playbackRoutes.trackLists(streams, subtitles, playSessionId, token, {}),
        "fontsUrl": f"/stream/{playSessionId}/fonts?t={token}" if fonts else None,
        "fonts": playbackFonts.fontLinks(hostId, row["id"], fontVersion, fonts) if fonts else [],
        "subtitleStyle": subtitle_style.profileStyle({}),
        "chapters": [],
        "selectedAudioIndex": audio.get("index") if audio else None,
        "selectedSubtitleIndex": subtitle["apiIndex"] if subtitle is not None else None,
        "next": None,
        "quality": qualityInfo,
        "autoplayNext": False,
        "showPreferences": None,
        **await sessionAnalysis(conn, row, playSessionId, token),
    }
