"""
Prepared starts, so Play starts at once on the items a profile is most likely to open next.

The background pass looks at every profile that played on a device in the last
RECENT_DAYS, reads its first Continue Watching and Next Up items, and decides each one the
way POST /playback/sessions would for the device that profile used last, from the
capabilities and address its sign-in session stored. A streamed item gets a play session
record marked warm, and the stream service writes the segments from the resume position on
into the item's rendition, see app.stream.service.StreamService.warm. The real session made
when Play is pressed has the same output, joins that rendition and finds its first segments
ready. An item the device plays as a file needs nothing here, the player fetches its first
bytes itself while the card has the focus, see prefetchItem.

The pass follows the rules of the other background jobs. It runs only while live playback
leaves room under the conversion limit, a prepared conversion counts toward the limit while it
runs like any other, and the items are prepared one at a time. Each finished item is noted for
PREPARED_SECONDS, so later passes skip it until its resume position moves.
"""

import asyncio
import hashlib
import json
import logging
import math
import time
import uuid
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

from app.core.permissions import getUserPermissions
from app.core.stream_tokens import signStreamToken
from app.services import media_files, profiles, show_preferences, watch_progress
from app.services.background import governor
from app.services.night_prep import plan as nightPrepPlan
from app.services.night_prep import store as nightPrepStore
from app.services.playback import decision as playbackDecision
from app.services.playback import limits, quality, records, segments
from app.services.subtitles import tracks as subtitle_tracks

logger = logging.getLogger(__name__)

# Profiles that played on a device within this many days get their starts prepared.
RECENT_DAYS = 7
# Items of each row prepared per profile.
ITEMS_PER_ROW = 3
# Items one pass prepares at most.
MAX_ITEMS_PER_PASS = 12
# Segments written from the resume position on, covering PREPARE_SECONDS.
PREPARE_SECONDS = 24
PREPARE_SEGMENTS = max(1, math.ceil(PREPARE_SECONDS / segments.SEGMENT_SECONDS))
# Seconds one prepared start may take before the pass ends its record and moves on.
WARM_TIMEOUT_SECONDS = 240
WARM_POLL_SECONDS = 1.0
# Seconds a prepared record lives, a stopgap when the stream service never takes it.
WARM_RECORD_SECONDS = 600
# Seconds a prepared item is skipped by later passes.
PREPARED_SECONDS = 6 * 3600
PREPARED_PREFIX = "playback:prepared:"
# Seconds a direct play first bytes link stays valid, and the record behind it.
PREFETCH_SECONDS = 120
# Seconds the same item is prefetched again for the same profile at most once.
PREFETCH_REPEAT_SECONDS = 600
PREFETCH_PREFIX = "playback:prefetched:"
# Bytes the player fetches from the start of a file played as it is.
PREFETCH_BYTES = 2 * 1024 * 1024
TRANSCODE_PERMISSION = "playback.transcode"
VIDEO_TYPES = ("movie", "episode", "anime_episode")
STREAM_REQUESTS_KEY = "stream:requests"


def preparedKey(record: Dict[str, Any]) -> str:
    """The marker of a prepared item, which changes with the output and the start segment."""
    identity = {
        "profileId": record.get("profileId"),
        "fileId": record.get("fileId"),
        "decision": record.get("decision"),
        "audioIndex": record.get("audioIndex"),
        "start": segments.segmentAt(record.get("segmentStarts") or [0.0], record.get("startPosition") or 0),
    }
    digest = hashlib.sha256(json.dumps(identity, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:24]
    return f"{PREPARED_PREFIX}{digest}"


async def planSession(
    conn,
    client,
    *,
    userId: int,
    permissions: set,
    profile: Dict[str, Any],
    mediaType: str,
    mediaId: int,
    capabilities: Dict[str, Any],
    clientAddress: Optional[str],
    startPosition: Optional[float] = None,
) -> Optional[Tuple[Dict[str, Any], playbackDecision.PlaybackDecision]]:
    """
    The record and decision POST /playback/sessions would make for the item with the profile's
    own track choices, or None when the item can't play on that device. The record is not saved.
    """
    from app.api.v1.endpoints import playback as playbackRoutes

    files = await media_files.playableFiles(conn, mediaType, mediaId)
    if not files:
        return None
    row = files[0]
    streams = row.get("streams") or []
    series = (
        await show_preferences.seriesOf(conn, mediaType, mediaId)
        if mediaType in show_preferences.CHOICE_TYPES
        else None
    )
    showStored = await show_preferences.load(conn, profile["id"], *series) if series else {}
    audioLanguage = show_preferences.audioLanguage(playbackDecision.audioStreams(streams), showStored)
    audio = playbackRoutes.chooseAudio(streams, None, audioLanguage or profile.get("audio_language"))
    subtitles = playbackRoutes.numberedSubtitles(streams)
    decided, subtitle = show_preferences.pickSubtitle(subtitles, showStored, playbackDecision.isTextSubtitle)
    if not decided:
        subtitle = playbackRoutes.chooseSubtitle(subtitles, None, False, audio, profile.get("subtitle_language"))
    caps = playbackDecision.DeviceCapabilities.fromDict(capabilities)
    hardwareEncodes, toneMapAvailable, hardwareInfo = await limits.streamHardware(client)
    remote = not quality.isLocalAddress(clientAddress)
    budget = await quality.remoteBudget(client, conn) if remote else None
    limit = quality.sessionLimit(profile, remote, None, None, budget)
    toneMapping = profile.get("tone_mapping")
    drawnByPlayer = subtitle_tracks.subtitleFormat(subtitle) == subtitle_tracks.FORMAT_PGS
    try:
        chosen = playbackDecision.decidePlayback(
            row,
            audio,
            None if drawnByPlayer else subtitle,
            caps,
            maxHeight=limit.maxHeight,
            maxBitrate=limit.maxBitrate,
            canTranscode=TRANSCODE_PERMISSION in permissions or "system.admin" in permissions,
            hardwareEncodes=hardwareEncodes,
            toneMapAvailable=toneMapAvailable,
            hdrMode=profile.get("hdr_mode") or playbackDecision.HDR_MODE_AUTO,
            toneMapMethod=toneMapping if toneMapping and toneMapping != "auto" else None,
            dolbyVisionReshape=bool(hardwareInfo and hardwareInfo.dolbyVisionFilter),
            dolbyVisionMaxHeight=quality.dolbyVisionMaxHeight(hardwareInfo),
            contentFactor=await nightPrepStore.factorFor(conn, row["id"], row.get("file_size")),
        )
    except playbackDecision.PlaybackRefused:
        return None
    # An item with a night prep copy the device plays as it is starts from the copy, with nothing to prepare.
    if chosen.method == playbackDecision.METHOD_TRANSCODE:
        copy = await nightPrepStore.readyCopy(conn, row["id"], row.get("file_size"))
        if nightPrepPlan.decideCopy(
            chosen, copy, row, audio, caps, maxHeight=limit.maxHeight, maxBitrate=limit.maxBitrate
        ):
            return None
    starts = None
    if chosen.streamType == playbackDecision.STREAM_HLS:
        starts = await playbackRoutes.segmentStartsFor(conn, row, chosen)
        if starts is None:
            return None
    duration = float(row.get("duration_seconds") or 0)
    if startPosition is None:
        startPosition = await watch_progress.resumePosition(conn, profile["id"], mediaType, mediaId)
    if duration > 0:
        startPosition = min(max(0.0, startPosition), max(0.0, duration - 1))
    video = playbackDecision.mainVideo(streams)
    burn = None
    if chosen.burnSubtitle and subtitle is not None:
        burn = {
            "index": None if subtitle.get("external") else subtitle.get("index"),
            "path": subtitle.get("path") if subtitle.get("external") else None,
            "codec": subtitle.get("codec"),
        }
    record = {
        "playSessionId": str(uuid.uuid4()),
        "userId": userId,
        "userSessionId": None,
        "profileId": profile["id"],
        "profileLimits": None,
        "warm": True,
        "mediaType": mediaType,
        "mediaId": mediaId,
        "fileId": row["id"],
        "path": row["file_path"],
        "fileSize": row.get("file_size"),
        "duration": duration,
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
        "fonts": [],
        "fontVersion": None,
        "burnSubtitle": burn,
        "clientAddress": clientAddress,
        "ladder": [],
        "remote": remote,
    }
    return record, chosen


async def saveWarmRecord(client, record: Dict[str, Any], seconds: int) -> None:
    """Store a prepared record that expires on its own after seconds."""
    await records.saveRecord(client, record)
    await client.expire(records.sessionKey(record["playSessionId"]), seconds)


async def recentDevices(conn) -> List[Dict[str, Any]]:
    """The newest sign-in session with stored capabilities of each profile that played recently."""
    rows = await conn.fetch(
        """
        SELECT DISTINCT ON (COALESCE(us.profile_id, 0), us.user_id)
            us.user_id, us.profile_id, us.capabilities, us.ip_address
        FROM user_sessions us
        JOIN users u ON u.id = us.user_id AND u.is_active
        WHERE us.revoked_at IS NULL AND us.capabilities IS NOT NULL
          AND us.last_seen_at > NOW() - make_interval(days => $1)
        ORDER BY COALESCE(us.profile_id, 0), us.user_id, us.last_seen_at DESC
        """,
        RECENT_DAYS,
    )
    devices = []
    for row in rows:
        capabilities = row["capabilities"]
        if isinstance(capabilities, str):
            try:
                capabilities = json.loads(capabilities)
            except ValueError:
                continue
        if not isinstance(capabilities, dict):
            continue
        devices.append({**dict(row), "capabilities": capabilities})
    return devices


async def candidateItems(conn, userId: int, profile: Dict[str, Any], permissions: set) -> List[Tuple[str, int]]:
    """The first Continue Watching and Next Up videos of the profile, in that order, without repeats."""
    from app.services.watch import rows as watchRows
    from app.services.watch.cards import Viewer
    from app.core.clock import utcNowNaive
    from datetime import date

    viewer = Viewer(
        user=SimpleNamespace(id=userId, permissions=list(permissions)),
        profile=profile,
        permissions=set(permissions),
        now=utcNowNaive(),
        today=date.today(),
    )
    items: List[Tuple[str, int]] = []
    continuing, _more = await watchRows.continueRow(conn, viewer, 0, ITEMS_PER_ROW * 2)
    nextUp, _more = await watchRows.nextUpRow(conn, viewer, 0, ITEMS_PER_ROW)
    for card in [card for card in continuing if card["mediaType"] in VIDEO_TYPES][:ITEMS_PER_ROW] + nextUp:
        ref = (card["mediaType"], int(card["id"]))
        if card["mediaType"] in VIDEO_TYPES and ref not in items:
            items.append(ref)
    return items


async def waitForWarm(client, playSessionId: str, timeout: float = WARM_TIMEOUT_SECONDS) -> bool:
    """Wait until the stream service ended the prepared record. False when it took too long."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not await client.exists(records.sessionKey(playSessionId)):
            return True
        await asyncio.sleep(WARM_POLL_SECONDS)
    return False


async def warmItem(conn, client, record: Dict[str, Any], wait: bool = True) -> bool:
    """Queue one prepared start with the stream service and, with wait, wait for it to finish."""
    await saveWarmRecord(client, record, WARM_RECORD_SECONDS)
    await client.rpush(
        STREAM_REQUESTS_KEY,
        json.dumps({"type": "warm", "playSessionId": record["playSessionId"], "segments": PREPARE_SEGMENTS}),
    )
    if not wait:
        return True
    finished = await waitForWarm(client, record["playSessionId"])
    if not finished:
        await records.endRecord(client, record)
        return False
    await client.set(preparedKey(record), "1", ex=PREPARED_SECONDS)
    return True


async def runPass(pool, client) -> Dict[str, Any]:
    """One background pass, see the module docstring."""
    prepared = skipped = 0
    async with pool.acquire() as conn:
        devices = await recentDevices(conn)
        for device in devices:
            if prepared >= MAX_ITEMS_PER_PASS:
                break
            permissions = await getUserPermissions(conn, device["user_id"])
            if device["profile_id"]:
                profile = await profiles.profileOf(conn, device["user_id"], device["profile_id"])
            else:
                profile = await profiles.profileOf(
                    conn, device["user_id"], await profiles.defaultProfileId(conn, device["user_id"])
                )
            if profile is None or await profiles.playbackAllowed(conn, profile):
                continue
            for mediaType, mediaId in await candidateItems(conn, device["user_id"], profile, permissions):
                if prepared >= MAX_ITEMS_PER_PASS:
                    break
                room = await governor.playbackRoom(conn, client)
                if not room["room"]:
                    return {"prepared": prepared, "skipped": skipped, "room": False}
                planned = await planSession(
                    conn,
                    client,
                    userId=device["user_id"],
                    permissions=permissions,
                    profile=profile,
                    mediaType=mediaType,
                    mediaId=mediaId,
                    capabilities=device["capabilities"],
                    clientAddress=device["ip_address"],
                )
                if planned is None:
                    continue
                record, chosen = planned
                if chosen.streamType != playbackDecision.STREAM_HLS or await client.exists(preparedKey(record)):
                    skipped += 1
                    continue
                if chosen.method == playbackDecision.METHOD_TRANSCODE and not await limits.conversionAllowed(
                    conn, client, record["conversionKind"]
                ):
                    return {"prepared": prepared, "skipped": skipped, "room": False}
                if await warmItem(conn, client, record):
                    prepared += 1
    return {"prepared": prepared, "skipped": skipped, "room": True}


async def prefetchItem(
    conn,
    client,
    *,
    userId: int,
    permissions: set,
    profile: Dict[str, Any],
    mediaType: str,
    mediaId: int,
    capabilities: Dict[str, Any],
    clientAddress: Optional[str],
) -> Dict[str, Any]:
    """
    Get an item ready while its card has the focus. A file played as it is answers a short
    lived link the player reads the first PREFETCH_BYTES from, which opens the connection and
    brings the start of the file into the server's cache. A streamed item is queued for a
    prepared start when live playback leaves room. Repeats within PREFETCH_REPEAT_SECONDS do
    nothing.
    """
    repeatKey = f"{PREFETCH_PREFIX}{profile['id']}:{mediaType}:{mediaId}"
    if not await client.set(repeatKey, "1", ex=PREFETCH_REPEAT_SECONDS, nx=True):
        return {"method": None, "firstBytesUrl": None, "prepared": False}
    planned = await planSession(
        conn,
        client,
        userId=userId,
        permissions=permissions,
        profile=profile,
        mediaType=mediaType,
        mediaId=mediaId,
        capabilities=capabilities,
        clientAddress=clientAddress,
    )
    if planned is None:
        return {"method": None, "firstBytesUrl": None, "prepared": False}
    record, chosen = planned
    if chosen.streamType == playbackDecision.STREAM_FILE:
        await saveWarmRecord(client, record, PREFETCH_SECONDS)
        token = signStreamToken({"u": userId, "s": record["playSessionId"], "f": record["fileId"]}, PREFETCH_SECONDS)
        return {
            "method": chosen.method,
            "firstBytesUrl": f"/stream/{record['playSessionId']}/file?t={token}",
            "bytes": PREFETCH_BYTES,
            "prepared": False,
        }
    if await client.exists(preparedKey(record)):
        return {"method": chosen.method, "firstBytesUrl": None, "prepared": True}
    room = await governor.playbackRoom(conn, client)
    if not room["room"]:
        return {"method": chosen.method, "firstBytesUrl": None, "prepared": False}
    if chosen.method == playbackDecision.METHOD_TRANSCODE and not await limits.conversionAllowed(
        conn, client, record["conversionKind"]
    ):
        return {"method": chosen.method, "firstBytesUrl": None, "prepared": False}
    await warmItem(conn, client, record, wait=False)
    await client.set(preparedKey(record), "1", ex=PREPARED_SECONDS)
    return {"method": chosen.method, "firstBytesUrl": None, "prepared": True}
