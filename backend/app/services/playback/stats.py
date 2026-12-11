"""
What the player's stats overlay shows about a play session beyond the session answer.

The API reads the session record it wrote at the start, plus the encoder entry the stream
service writes once it knows where the session's conversion runs, see records.saveEncoder.
"""

from typing import Any, Dict, Optional

# Where a conversion runs, as the stream service names it.
ENCODE_GPU = "gpu"
ENCODE_CPU = "cpu"
ENCODE_REMOTE = "remote"

HARDWARE_NAMES = {
    "nvidia": "NVIDIA NVENC",
    "intel": "Intel Quick Sync",
    "amd": "AMD VAAPI",
    "cpu": "CPU",
}


def encoderEntry(encode: str, hardwareKind: Optional[str], workerName: Optional[str] = None) -> Dict[str, Any]:
    """The encoder entry the stream service stores for a session that joined a rendition."""
    return {
        "location": encode,
        "hardware": hardwareKind if encode != ENCODE_CPU else "cpu",
        "worker": (workerName or None) if encode == ENCODE_REMOTE else None,
    }


def encoderLabel(encoder: Optional[Dict[str, Any]]) -> Optional[str]:
    """A short name for where the conversion runs, such as "NVIDIA NVENC" or "CPU on den-pc"."""
    if not encoder:
        return None
    hardware = encoder.get("hardware")
    name = HARDWARE_NAMES.get(hardware or "", (hardware or "").upper() or None)
    if encoder.get("location") == ENCODE_REMOTE:
        worker = encoder.get("worker") or "a pool worker"
        return f"{name} on {worker}" if name else f"On {worker}"
    return name


def sessionStats(record: Dict[str, Any], encoder: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """
    The stats of one session record. encoder is the stream service's entry, None until the
    stream service has started the session's conversion. Only video conversions name one.
    """
    decision = record.get("decision") or {}
    video = record.get("video") or None
    converting = decision.get("videoAction") == "convert"
    return {
        "playSessionId": record.get("playSessionId"),
        "method": record.get("method"),
        "streamType": record.get("streamType"),
        "container": record.get("container"),
        "sourceBitrate": record.get("bitRate"),
        "video": (
            {
                "codec": video.get("codec"),
                "profile": video.get("profile"),
                "width": video.get("width"),
                "height": video.get("height"),
                "fps": video.get("fps"),
                "pixFmt": video.get("pixFmt"),
                "hdrType": video.get("hdrType"),
            }
            if video
            else None
        ),
        "output": {
            "videoAction": decision.get("videoAction"),
            "videoCodec": decision.get("videoCodec"),
            "height": decision.get("targetHeight"),
            "bitrate": decision.get("targetBitrate"),
            "toneMap": bool(decision.get("toneMap")),
            "burnSubtitle": bool(decision.get("burnSubtitle")),
            "audioAction": decision.get("audioAction"),
            "audioCodec": decision.get("audioCodec"),
            "audioChannels": decision.get("audioChannels"),
            "audioBitrate": decision.get("audioBitrate"),
        },
        "encoder": ({**encoder, "label": encoderLabel(encoder)} if converting and encoder else None),
    }
