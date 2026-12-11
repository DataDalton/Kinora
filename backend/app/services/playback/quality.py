"""
Quality limits and the adaptive ladder of a play session.

A profile caps the picture it plays with max_quality on the local network and
remote_max_quality for sessions from outside it. Each level is a height with a matching
bitrate cap, and a cap only forces a conversion when the source is above it. A session is
local when its client address is private, loopback, link local or the container's default
gateway, the address every client arrives from behind Docker's port forwarding.

The app setting playback_remote_bandwidth_mbps shares one bandwidth budget among all remote
sessions. A new remote session gets what the other remote sessions leave, and never less
than an even share of the budget, so the newest viewer is not starved by earlier ones. The
bitrate of every live remote session is kept in Dragonfly under REMOTE_BITRATES_KEY, and
records.endRecord removes it.

A converted session with a cap from the remote rules gets lower rungs beside its own output,
up to MAX_LOWER_RUNGS of the standard heights below it. Each rung is the same conversion at
a smaller size and bitrate, so the stream service encodes it as a rendition of its own that
every session asking for the same rung shares. The player picks a rung by measured
bandwidth unless the viewer pinned a quality.
"""

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from app.core.client_addresses import isLocalNetworkAddress
from app.services.ffmpeg_hardware import (
    CPU_TONE_MAPS,
    DOLBY_VISION_SOFTWARE,
    HardwareInfo,
    resolveToneMapMethod,
)
from app.services.playback import decision as playbackDecision
from app.services.playback import records
from app.services.playback.records import REMOTE_BITRATES_KEY

logger = logging.getLogger(__name__)

QUALITY_ORIGINAL = "original"
# Height of each quality level with its bitrate cap in bits per second, highest first.
QUALITY_LEVELS: Dict[str, Dict[str, int]] = {
    "2160": {"height": 2160, "bitrate": 40_000_000},
    "1440": {"height": 1440, "bitrate": 20_000_000},
    "1080": {"height": 1080, "bitrate": 12_000_000},
    "720": {"height": 720, "bitrate": 6_000_000},
    "480": {"height": 480, "bitrate": 3_000_000},
}
QUALITY_CHOICES = (QUALITY_ORIGINAL, *QUALITY_LEVELS)

REMOTE_BANDWIDTH_KEY = "playback_remote_bandwidth_mbps"
REMOTE_BANDWIDTH_SETTINGS: Dict[str, Dict[str, Any]] = {
    REMOTE_BANDWIDTH_KEY: {
        "value": "0",
        "value_type": "string",
        "category": "playback",
        "description": (
            "Megabits per second shared by every session playing from outside the local network. 0 for no limit."
        ),
    },
}
# Largest picture height Dolby Vision is applied to on a software Vulkan device.
SOFTWARE_DOLBY_VISION_HEIGHT = 1080
# Heights a lower rung may take, highest first.
RUNG_HEIGHTS = (1080, 720, 480)
MAX_LOWER_RUNGS = 2
# A lower rung's bitrate is at most this share of the rung above it.
RUNG_BITRATE_SHARE = 0.6
# Audio share assumed when a remote bandwidth budget is split.
AUDIO_ALLOWANCE = 256_000

SOURCE_PROFILE = "profile"
SOURCE_REMOTE = "remote"
SOURCE_BANDWIDTH = "bandwidth"
SOURCE_PLAYER = "player"


def dolbyVisionMaxHeight(hardware: Optional[HardwareInfo]) -> Optional[int]:
    """
    The largest picture Dolby Vision is applied to while playing. A software Vulkan device
    keeps up with playback at SOFTWARE_DOLBY_VISION_HEIGHT and falls behind at 4K, so
    conversions on it are scaled down first. A GPU has no such limit.
    """
    if hardware and hardware.dolbyVisionFilter == DOLBY_VISION_SOFTWARE:
        return SOFTWARE_DOLBY_VISION_HEIGHT
    return None


def validateRemoteBandwidth(value: str) -> str:
    """The stored form of a playback_remote_bandwidth_mbps value. Raises ValueError for anything else."""
    text = str(value).strip()
    try:
        number = float(text)
    except ValueError:
        raise ValueError("The limit is a number of megabits per second, 0 for no limit.")
    if number < 0 or number > 100_000:
        raise ValueError("The limit is a number of megabits per second from 0 to 100000.")
    return f"{number:g}"


async def remoteBandwidthBits(conn) -> int:
    """The shared remote budget in bits per second, 0 when there is none."""
    raw = await conn.fetchval("SELECT value FROM app_settings WHERE key = $1", REMOTE_BANDWIDTH_KEY)
    try:
        return max(0, int(float(raw or 0) * 1_000_000))
    except TypeError, ValueError:
        return 0


def isLocalAddress(address: Optional[str]) -> bool:
    """
    True for an address on the local network (see app.core.client_addresses). A Docker network
    gateway is not local, since every client arrives from it behind Docker's userland proxy. A
    missing address counts as local.
    """
    if not address:
        return True
    return isLocalNetworkAddress(address)


def levelOf(value: Optional[str]) -> Optional[Dict[str, int]]:
    return QUALITY_LEVELS.get(str(value)) if value else None


@dataclass
class QualityLimit:
    """
    The quality cap a session plays under. maxHeight and maxBitrate are None without a cap.
    reasons explain each cap in force, the strictest first.
    """

    maxHeight: Optional[int] = None
    maxBitrate: Optional[int] = None
    source: Optional[str] = None
    reasons: List[str] = field(default_factory=list)

    def tighten(self, height: Optional[int], bitrate: Optional[int], source: str, reason: str) -> None:
        stricter = False
        if height and (self.maxHeight is None or height < self.maxHeight):
            self.maxHeight = height
            stricter = True
        if bitrate and (self.maxBitrate is None or bitrate < self.maxBitrate):
            self.maxBitrate = bitrate
            stricter = True
        if stricter:
            self.source = source
            self.reasons.insert(0, reason)
        elif height or bitrate:
            self.reasons.append(reason)


def heightName(height: int) -> str:
    return playbackDecision.heightLabel(height)


def sessionLimit(
    profile: Dict[str, Any],
    remote: bool,
    requestedHeight: Optional[int] = None,
    requestedBitrate: Optional[int] = None,
    remoteBudget: Optional[int] = None,
) -> QualityLimit:
    """
    The caps of a new session from the profile, the remote rules, the shared remote budget
    left for it in bits per second, and what the viewer picked in the player.
    """
    limit = QualityLimit()
    name = profile.get("name") or "This profile"
    level = levelOf(profile.get("max_quality"))
    if level:
        limit.tighten(
            level["height"],
            level["bitrate"],
            SOURCE_PROFILE,
            f"{name} plays at most {heightName(level['height'])}.",
        )
    if remote:
        remoteLevel = levelOf(profile.get("remote_max_quality"))
        if remoteLevel:
            limit.tighten(
                remoteLevel["height"],
                remoteLevel["bitrate"],
                SOURCE_REMOTE,
                f"{name} plays at most {heightName(remoteLevel['height'])} away from home.",
            )
        if remoteBudget:
            limit.tighten(
                None,
                remoteBudget,
                SOURCE_BANDWIDTH,
                f"The server shares its upload among viewers away from home, leaving "
                f"{remoteBudget / 1_000_000:.1f} Mbps for this one.",
            )
    if requestedHeight or requestedBitrate:
        label = heightName(requestedHeight) if requestedHeight else f"{(requestedBitrate or 0) / 1_000_000:.1f} Mbps"
        limit.tighten(requestedHeight, requestedBitrate, SOURCE_PLAYER, f"{label} was picked in the player.")
    return limit


async def remoteBudget(client, conn, playSessionId: Optional[str] = None) -> Optional[int]:
    """
    Bits per second a new remote session may use under the shared budget, None without one.
    It is what the live remote sessions leave, at least an even share among them all.
    """
    total = await remoteBandwidthBits(conn)
    if not total:
        return None
    bitrates = await liveRemoteBitrates(client)
    bitrates.pop(playSessionId or "", None)
    used = sum(bitrates.values())
    share = total // (len(bitrates) + 1)
    return max(share, total - used)


async def liveRemoteBitrates(client) -> Dict[str, int]:
    """Bitrates of the remote sessions whose records still exist. Ended ones are dropped."""
    if client is None:
        return {}
    try:
        entries = await client.hgetall(REMOTE_BITRATES_KEY)
    except Exception as error:
        logger.debug(f"Could not read the remote session bitrates. {error}")
        return {}
    if not entries:
        return {}
    ids = list(entries)
    pipe = client.pipeline()
    for playSessionId in ids:
        pipe.exists(records.sessionKey(playSessionId))
    alive = await pipe.execute()
    gone = [playSessionId for playSessionId, exists in zip(ids, alive) if not exists]
    if gone:
        await client.hdel(REMOTE_BITRATES_KEY, *gone)
    return {playSessionId: int(entries[playSessionId] or 0) for playSessionId, exists in zip(ids, alive) if exists}


async def registerRemote(client, playSessionId: str, bitrate: int) -> None:
    await client.hset(REMOTE_BITRATES_KEY, playSessionId, int(bitrate))


async def unregisterRemote(client, playSessionId: str) -> None:
    await client.hdel(REMOTE_BITRATES_KEY, playSessionId)


def streamBitrate(chosen: playbackDecision.PlaybackDecision, row: Dict[str, Any], audio: Optional[Dict]) -> int:
    """Bits per second a session sends, its converted bitrate or the file's own."""
    audioBits = chosen.audioBitrate or (audio or {}).get("bitRate") or 0
    if chosen.videoAction == "convert":
        return int(chosen.targetBitrate or 0) + int(audioBits or AUDIO_ALLOWANCE)
    return int(row.get("bit_rate") or 0)


def outputHeight(sourceWidth: Optional[int], sourceHeight: Optional[int], nominal: int) -> int:
    """The picture height of a conversion to a nominal height, as decidePlayback scales it."""
    sourceNominal = playbackDecision.nominalHeight(sourceWidth, sourceHeight)
    if not sourceNominal or nominal >= sourceNominal:
        return sourceHeight or nominal
    return max(2, int(round((sourceHeight or nominal) * nominal / sourceNominal / 2)) * 2)


def ladderRungs(
    chosen: playbackDecision.PlaybackDecision, video: Optional[Dict[str, Any]], limit: QualityLimit
) -> List[Dict[str, Any]]:
    """
    The lower rungs of a converted session, each {name, targetHeight, targetBitrate,
    nominalHeight}. Only sessions under a remote cap get them, since the player only needs
    to adapt where bandwidth is scarce, and never a session whose quality the viewer picked.
    """
    if chosen.videoAction != "convert" or not video:
        return []
    if limit.source not in (SOURCE_REMOTE, SOURCE_BANDWIDTH):
        return []
    width, height = video.get("width"), video.get("height")
    sourceNominal = playbackDecision.nominalHeight(width, height)
    if not sourceNominal:
        return []
    topNominal = sourceNominal
    if chosen.targetHeight and height:
        topNominal = sourceNominal * chosen.targetHeight / height
    bitrate = int(chosen.targetBitrate or 0)
    rungs: List[Dict[str, Any]] = []
    for rungHeight in RUNG_HEIGHTS:
        if len(rungs) >= MAX_LOWER_RUNGS:
            break
        if rungHeight >= topNominal * 0.9:
            continue
        rate = playbackDecision.videoBitrateFor(chosen.videoCodec or "h264", rungHeight)
        rate = int(min(rate, bitrate * RUNG_BITRATE_SHARE)) if bitrate else rate
        rate = max(playbackDecision.MIN_VIDEO_BITRATE, rate)
        if bitrate and rate >= bitrate:
            continue
        rungs.append(
            {
                "name": f"r{len(rungs) + 1}",
                "nominalHeight": rungHeight,
                "targetHeight": outputHeight(width, height, rungHeight),
                "targetBitrate": rate,
            }
        )
        bitrate = rate
    return rungs


def rungRecord(record: Dict[str, Any], rung: Dict[str, Any]) -> Dict[str, Any]:
    """The play session record a rung is encoded from, the session's own with a smaller output."""
    decision = dict(record.get("decision") or {})
    decision["targetHeight"] = rung["targetHeight"]
    decision["targetBitrate"] = rung["targetBitrate"]
    rungRecordData = {key: value for key, value in record.items() if key != "ladder"}
    rungRecordData["decision"] = decision
    rungRecordData["rung"] = rung["name"]
    return rungRecordData


def qualitySummary(
    row: Dict[str, Any],
    video: Optional[Dict[str, Any]],
    chosen: playbackDecision.PlaybackDecision,
    limit: QualityLimit,
    remote: bool,
    rungs: List[Dict[str, Any]],
    hardware: Optional[HardwareInfo] = None,
) -> Dict[str, Any]:
    """
    What the player's quality menu shows: the source, the cap in force with its reasons,
    the rungs from the top one down and how HDR is converted. toneMapMethod is the curve
    the stream service applies.
    """
    toneMapFilter = hardware.toneMapFilter if hardware else None
    if hardware and chosen.dolbyVisionReshape and hardware.dolbyVisionFilter == DOLBY_VISION_SOFTWARE:
        if toneMapFilter not in CPU_TONE_MAPS:
            toneMapFilter = "lut3d"
    width = (video or {}).get("width")
    height = (video or {}).get("height")
    sourceBitrate = row.get("bit_rate") or (video or {}).get("bitRate")
    top = None
    if video:
        topHeight = chosen.targetHeight or height
        top = {
            "name": "v",
            "height": topHeight,
            "bitrate": streamBitrate(chosen, row, None) or sourceBitrate,
        }
    return {
        "source": {
            "width": width,
            "height": height,
            "bitrate": sourceBitrate,
            "hdrType": row.get("hdr_type"),
            "dolbyVisionProfile": row.get("dv_profile"),
        },
        "cap": (
            {
                "maxHeight": limit.maxHeight,
                "maxBitrate": limit.maxBitrate,
                "source": limit.source,
                "reasons": limit.reasons,
            }
            if limit.source
            else None
        ),
        "remote": remote,
        "rungs": ([top] if top else [])
        + [{"name": rung["name"], "height": rung["targetHeight"], "bitrate": rung["targetBitrate"]} for rung in rungs],
        "toneMap": chosen.toneMap,
        "toneMapMethod": resolveToneMapMethod(toneMapFilter, chosen.toneMapMethod) if chosen.toneMap else None,
        "dolbyVisionReshape": chosen.dolbyVisionReshape,
    }
