"""
Player settings stored in app_settings, and what the stream service reports about its hardware.

playback_max_conversions caps how many sessions may convert video at once. A new converted
session past the cap is refused with 409 until one ends or pauses. It holds a whole number,
where zero turns the cap off, or "auto". Automatic takes the cap from the newest benchmark
the stream service ran: the number of 1080p H.264 conversions it sustained in real time,
with every HDR session counted as the share of the machine an HDR conversion takes, which
is the 1080p capacity over the HDR capacity. Before any benchmark has run, Automatic uses
DEFAULT_MAX_CONVERSIONS.

conversionAllowed with reserveAs checks the load and reserves the slot in one Dragonfly
script, so sessions starting at the same moment can't both take the last slot.
"""

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple

from app.services.ffmpeg_hardware import HARDWARE_ENCODERS, HardwareInfo

logger = logging.getLogger(__name__)

MAX_CONVERSIONS_KEY = "playback_max_conversions"
AUTOMATIC = "auto"
DEFAULT_MAX_CONVERSIONS = 2

PLAYBACK_SETTINGS: Dict[str, Dict[str, Any]] = {
    MAX_CONVERSIONS_KEY: {
        "value": AUTOMATIC,
        "value_type": "string",
        "category": "playback",
        "description": (
            "Most videos the server converts at once while playing. A whole number, 0 for no limit, "
            "or auto to size it from the newest benchmark."
        ),
    },
}

# Written by the stream service after it tests its hardware, read by the API to choose conversion codecs.
STREAM_HARDWARE_KEY = "playback:streamhardware"

KIND_VIDEO = "video"
KIND_HDR = "hdr"
CAPACITY_KINDS = {KIND_VIDEO: "video1080", KIND_HDR: "hdr4k"}


@dataclass
class ConversionLimit:
    """The cap in force. streams 0 means no cap. weights is the share each conversion kind takes."""

    setting: str
    automatic: bool
    streams: int
    weights: Dict[str, float] = field(default_factory=lambda: {KIND_VIDEO: 1.0, KIND_HDR: 1.0})
    benchmarkRunId: Optional[str] = None
    measuredAt: Optional[str] = None

    def toDict(self) -> Dict[str, Any]:
        return dict(self.__dict__)


def validateMaxConversions(value: str) -> str:
    """The stored form of a playback_max_conversions value. Raises ValueError for anything else."""
    text = str(value).strip().lower()
    if text == AUTOMATIC:
        return text
    if text.isdigit():
        return str(int(text))
    raise ValueError("The limit is a whole number from 0 up, or auto.")


def conversionKind(decision: Dict[str, Any]) -> str:
    return KIND_HDR if decision.get("toneMap") or decision.get("dolbyVisionReshape") else KIND_VIDEO


def capacityFromRun(run: Optional[Dict[str, Any]]) -> Dict[str, int]:
    """Viewers per conversion kind measured by a benchmark run."""
    measured = {entry.get("kind"): int(entry.get("streams") or 0) for entry in (run or {}).get("capacity") or []}
    return {kind: measured[name] for kind, name in CAPACITY_KINDS.items() if name in measured}


def automaticLimit(setting: str, run: Optional[Dict[str, Any]]) -> ConversionLimit:
    capacity = capacityFromRun(run)
    video = capacity.get(KIND_VIDEO)
    if not video:
        return ConversionLimit(setting, True, DEFAULT_MAX_CONVERSIONS)
    weights = {KIND_VIDEO: 1.0, KIND_HDR: 1.0}
    if capacity.get(KIND_HDR):
        weights[KIND_HDR] = max(1.0, video / capacity[KIND_HDR])
    return ConversionLimit(setting, True, video, weights, run.get("runId"), run.get("finishedAt"))


async def conversionLimit(conn, client=None) -> ConversionLimit:
    from app.benchmarks import store

    raw = await conn.fetchval("SELECT value FROM app_settings WHERE key = $1", MAX_CONVERSIONS_KEY)
    setting = str(raw).strip().lower() if raw is not None else AUTOMATIC
    if setting != AUTOMATIC:
        try:
            return ConversionLimit(setting, False, max(0, int(setting)))
        except ValueError:
            return ConversionLimit(setting, False, DEFAULT_MAX_CONVERSIONS)
    if client is not None:
        try:
            await store.collectFinished(conn, client)
        except Exception as error:
            logger.debug(f"Could not collect finished benchmarks. {error}")
    return automaticLimit(setting, store.latestCapacity(await store.loadHistory(conn)))


async def maxConversions(conn) -> int:
    return (await conversionLimit(conn)).streams


def conversionLoad(kinds, weights: Dict[str, float]) -> float:
    return sum(weights.get(kind, 1.0) for kind in kinds)


# Sums the weights of the conversions active since ARGV[1], leaving out ARGV[2] itself, and
# answers 0 when one more of kind ARGV[3] would pass the cap ARGV[4]. Otherwise it records
# ARGV[2] as active at ARGV[5] with its kind, unless ARGV[2] is empty, and answers 1. ARGV[6]
# and ARGV[7] are the video and HDR weights.
_RESERVE_SCRIPT = """
local weights = {video = tonumber(ARGV[6]), hdr = tonumber(ARGV[7])}
local load = weights[ARGV[3]] or 1
for _, member in ipairs(redis.call('zrangebyscore', KEYS[1], ARGV[1], '+inf')) do
    if member ~= ARGV[2] then
        local kind = redis.call('hget', KEYS[2], member)
        load = load + ((kind and weights[kind]) or 1)
    end
end
if load > tonumber(ARGV[4]) + 1e-9 then
    return 0
end
if ARGV[2] ~= '' then
    redis.call('zadd', KEYS[1], ARGV[5], ARGV[2])
    redis.call('hset', KEYS[2], ARGV[2], ARGV[3])
end
return 1
"""


async def conversionAllowed(conn, client, kind: str, reserveAs: Optional[str] = None) -> bool:
    """
    Whether one more conversion of kind fits under the cap. With reserveAs, a play session id,
    a slot that fits is also reserved for that session in the same step. A session that then
    fails to start frees it with records.releaseReservation.
    """
    from app.services.playback import records

    limit = await conversionLimit(conn, client)
    if not limit.streams:
        if reserveAs:
            await client.hset(records.CONVERSION_KINDS_KEY, reserveAs, kind)
            await records.markConversionActive(client, reserveAs)
        return True
    # Drops entries of sessions that ended, so the script counts only live ones.
    await records.activeConversionKinds(client)
    now = time.time()
    allowed = await client.eval(
        _RESERVE_SCRIPT,
        2,
        records.CONVERSIONS_KEY,
        records.CONVERSION_KINDS_KEY,
        now - records.CONVERSION_ACTIVE_SECONDS,
        reserveAs or "",
        kind,
        limit.streams,
        now,
        limit.weights.get(KIND_VIDEO, 1.0),
        limit.weights.get(KIND_HDR, 1.0),
    )
    return bool(allowed)


def gpuEncodedCodecs(info: HardwareInfo) -> set:
    """The target codecs a working GPU encoder produces."""
    encoders = HARDWARE_ENCODERS.get(info.kind, {})
    return {codec for codec, names in encoders.items() if any(name in info.encoders for name in names)}


async def streamHardware(client) -> Tuple[set, bool, Optional[HardwareInfo]]:
    """
    The codecs the stream service encodes on its GPU and whether it can tone map. Before the
    stream service has reported, no GPU codecs are assumed and tone mapping is assumed to work.
    """
    try:
        raw = await client.get(STREAM_HARDWARE_KEY) if client is not None else None
        if raw:
            info = HardwareInfo.fromDict(json.loads(raw))
            return gpuEncodedCodecs(info), info.toneMapFilter is not None, info
    except Exception as error:
        logger.debug(f"Could not read the stream service hardware. {error}")
    return set(), True, None
