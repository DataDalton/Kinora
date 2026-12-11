"""
Which files night prep copies, what the copy is, and when playback uses it.

A file needs a copy when it is at least MIN_SOURCE_BYTES and most of the common device
capability sets in DEVICE_PROFILES would need a live video conversion for it, as decided by
the same decidePlayback a play session uses, with only H.264 to convert to. The copy is 8-bit
H.264 in standard dynamic range at most COPY_MAX_HEIGHT, with the file's first audio track as
stereo AAC, in an MP4 with the index first. Its video bitrate is what playback would use for
that height, times the title's bitrate factor when one was measured, and never above the
source's own bitrate.

A play session uses a ready copy when the session's own decision converts the video, the
session plays the track the copy holds, and the same decision for the copy plays it as it is
with the session's device and quality limits. The session then plays the copy directly, and
subtitles, fonts and thumbnails still come from the file.
"""

import hashlib
from typing import Any, Dict, List, Optional

from app.services.offline import plan as offlinePlan
from app.services.playback import decision as playbackDecision
from app.services.playback.decision import DeviceCapabilities

# Smallest source worth a copy.
MIN_SOURCE_BYTES = 2 * 1024**3
COPY_MAX_HEIGHT = 1080
COPY_AUDIO_BITRATE = offlinePlan.VIDEO_AUDIO_BITRATE
# Share of the profiles that must need a conversion before a file gets a copy.
NEEDED_SHARE = 0.5
FOLDER = "prepared"
# A copy is FOLDER/{key}{COPY_EXTENSION} in the stream cache.
COPY_EXTENSION = ".mp4"
QUEUE_KEY = "stream:nightprep:queue"
RESULTS_KEY = "stream:nightprep:results"
PRESENT_KEY = "stream:nightprep:present"
PROGRESS_KEY = "stream:nightprep:progress"
REQUEST_PREPARE = "prepare"
REQUEST_REMOVE = "remove"
# Part of a copy's key, raised when copies made before a change must not be used.
COPY_VERSION = 1

# Common device capability sets, as their players report them.
DEVICE_PROFILES: Dict[str, DeviceCapabilities] = {
    "Web browser": DeviceCapabilities(
        videoCodecs=frozenset({"h264", "vp9", "av1"}),
        audioCodecs=frozenset({"aac", "mp3", "opus", "flac", "vorbis"}),
        containers=frozenset({"mp4", "webm"}),
        mse=True,
    ),
    "Android TV": DeviceCapabilities(
        videoCodecs=frozenset({"h264", "hevc", "vp9"}),
        audioCodecs=frozenset({"aac", "ac3", "eac3", "mp3", "opus", "flac", "vorbis"}),
        containers=frozenset({"mp4", "mkv", "webm"}),
        nativeHls=True,
        hdr10=True,
        hlg=True,
        maxAudioChannels=6,
    ),
    "Chromecast": DeviceCapabilities(
        videoCodecs=frozenset({"h264", "vp8"}),
        audioCodecs=frozenset({"aac", "mp3", "opus", "vorbis", "flac"}),
        containers=frozenset({"mp4", "webm"}),
        nativeHls=True,
        maxHeight=1080,
    ),
    "Phone": DeviceCapabilities(
        videoCodecs=frozenset({"h264", "hevc"}),
        audioCodecs=frozenset({"aac", "mp3", "opus", "flac"}),
        containers=frozenset({"mp4"}),
        mse=True,
        nativeHls=True,
        maxHeight=1080,
    ),
}


def firstAudio(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    audio = playbackDecision.audioStreams(row.get("streams") or [])
    return audio[0] if audio else None


def convertingProfiles(row: Dict[str, Any]) -> List[str]:
    """The device profiles that would convert the file's video while playing it."""
    names = []
    audio = firstAudio(row)
    for name, caps in DEVICE_PROFILES.items():
        try:
            chosen = playbackDecision.decidePlayback(row, audio, None, caps, hardwareEncodes=())
        except playbackDecision.PlaybackRefused:
            names.append(name)
            continue
        if chosen.method == playbackDecision.METHOD_TRANSCODE:
            names.append(name)
    return names


def needsCopy(row: Dict[str, Any]) -> bool:
    if playbackDecision.mainVideo(row.get("streams") or []) is None:
        return False
    if int(row.get("file_size") or 0) < MIN_SOURCE_BYTES or not row.get("duration_seconds"):
        return False
    return len(convertingProfiles(row)) > len(DEVICE_PROFILES) * NEEDED_SHARE


def copyKey(row: Dict[str, Any], sourceMtimeNs: int) -> str:
    identity = f"{COPY_VERSION}|{row['id']}|{row.get('file_size')}|{sourceMtimeNs}"
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]


def copyTarget(row: Dict[str, Any], factor: Optional[float] = None) -> Dict[str, Any]:
    """Height, bitrates and track of a file's copy."""
    video = playbackDecision.mainVideo(row.get("streams") or []) or {}
    width, height = video.get("width"), video.get("height")
    nominal = playbackDecision.nominalHeight(width, height)
    targetHeight = None
    outputNominal = nominal or COPY_MAX_HEIGHT
    if nominal > COPY_MAX_HEIGHT:
        outputNominal = COPY_MAX_HEIGHT
        targetHeight = max(2, int(round((height or COPY_MAX_HEIGHT) * COPY_MAX_HEIGHT / nominal / 2)) * 2)
    bitrate = playbackDecision.videoBitrateFor("h264", outputNominal)
    if factor:
        bitrate = int(bitrate * factor)
    sourceBitrate = row.get("bit_rate") or video.get("bitRate")
    if sourceBitrate:
        bitrate = min(bitrate, max(playbackDecision.MIN_VIDEO_BITRATE, int(sourceBitrate)))
    audio = firstAudio(row)
    outputHeight = targetHeight or height
    outputWidth = (
        int(round((width or 0) * outputHeight / height / 2)) * 2 if width and height and outputHeight else width
    )
    return {
        "targetHeight": targetHeight,
        "targetBitrate": max(playbackDecision.MIN_VIDEO_BITRATE, bitrate),
        "audioIndex": audio.get("index") if audio else None,
        "audioBitrate": COPY_AUDIO_BITRATE if audio else None,
        "width": outputWidth,
        "height": outputHeight,
    }


def prepareRequest(
    row: Dict[str, Any], key: str, target: Dict[str, Any], sourceMtimeNs: int, estimateBytes: int = 0
) -> Dict[str, Any]:
    """
    The stream service request that makes a copy, in the shape offline.plan.buildConvertCommand
    reads. estimateBytes is the size the pass reserved for it under the disk cap.
    """
    video = playbackDecision.mainVideo(row.get("streams") or []) or {}
    return {
        "type": REQUEST_PREPARE,
        "key": key,
        "fileId": row["id"],
        "path": row["file_path"],
        "size": row.get("file_size"),
        "mtimeNs": sourceMtimeNs,
        "kind": offlinePlan.KIND_VIDEO,
        "duration": row.get("duration_seconds"),
        "video": {
            "index": video.get("index"),
            "codec": video.get("codec"),
            "pixFmt": video.get("pixFmt"),
            "hdrType": row.get("hdr_type") or "SDR",
            "dvProfile": row.get("dv_profile"),
            "dvCompatId": row.get("dv_bl_compat_id"),
        },
        "audioIndex": target["audioIndex"],
        "targetHeight": target["targetHeight"],
        "targetBitrate": target["targetBitrate"],
        "audioBitrate": target["audioBitrate"],
        "width": target.get("width"),
        "height": target.get("height"),
        "estimateBytes": int(estimateBytes),
    }


def copyRow(copy: Dict[str, Any], source: Dict[str, Any]) -> Dict[str, Any]:
    """A probed row for a ready copy, for the playback decision."""
    streams = [
        {
            "index": 0,
            "type": "video",
            "codec": "h264",
            "width": copy.get("width"),
            "height": copy.get("height"),
            "pixFmt": "yuv420p",
            "bitRate": copy.get("video_bitrate"),
        }
    ]
    if copy.get("audio_index") is not None:
        streams.append(
            {
                "index": 1,
                "type": "audio",
                "codec": "aac",
                "channels": copy.get("audio_channels") or 2,
                "bitRate": copy.get("audio_bitrate"),
            }
        )
    return {
        "id": source.get("id"),
        "file_path": copy["path"],
        "file_size": copy.get("size_bytes"),
        "duration_seconds": copy.get("duration_seconds") or source.get("duration_seconds"),
        "bit_rate": (copy.get("video_bitrate") or 0) + (copy.get("audio_bitrate") or 0) or None,
        "hdr_type": "SDR",
        "streams": streams,
    }


def decideCopy(
    chosen: playbackDecision.PlaybackDecision,
    copy: Optional[Dict[str, Any]],
    source: Dict[str, Any],
    audio: Optional[Dict[str, Any]],
    caps: DeviceCapabilities,
    *,
    maxHeight: Optional[int] = None,
    maxBitrate: Optional[int] = None,
) -> Optional[playbackDecision.PlaybackDecision]:
    """
    The decision that plays a ready copy in place of a conversion, or None when the session
    keeps its own decision, see the module docstring.
    """
    if copy is None or chosen.method != playbackDecision.METHOD_TRANSCODE or chosen.burnSubtitle:
        return None
    if (audio or {}).get("index") != copy.get("audio_index"):
        return None
    row = copyRow(copy, source)
    copyAudio = playbackDecision.audioStreams(row["streams"])
    try:
        decided = playbackDecision.decidePlayback(
            row,
            copyAudio[0] if copyAudio else None,
            None,
            caps,
            maxHeight=maxHeight,
            maxBitrate=maxBitrate,
            canTranscode=False,
        )
    except playbackDecision.PlaybackRefused:
        return None
    if decided.method != playbackDecision.METHOD_DIRECT:
        return None
    decided.reasons = ["A smaller prepared copy of this file plays on this device as it is, so nothing is converted."]
    return decided
