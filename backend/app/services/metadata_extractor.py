"""
File metadata extractor using ffprobe.
Extracts technical metadata and embedded tags from media files.

One ffprobe run reads the format, every stream with its disposition and side data, and
the chapters. Beside the summary fields (video, audio, subtitles) the result carries:
- streams, one entry per video, audio, subtitle and attachment stream in the shape the
  player reads (see streamEntry)
- chapters, as start, end and title in seconds
- hdr_type (SDR, HDR10, HDR10+, HLG or DV), dv_profile and dv_bl_compat_id from the Dolby
  Vision configuration record, and fps of the main video stream
HDR10+ metadata travels in the frames rather than the stream header, so a PQ video
without Dolby Vision gets a second ffprobe of its first frame. The same frame read fills
the color tags of a video of 10 bits or more whose stream header leaves them unknown,
since some muxers write the tags only into the coded frames.
"""

import json
import re
import subprocess
from typing import Optional, Dict, Any, List
from pathlib import Path

from app.services import file_types, languages, release_vocab

# Values of hdr_type.
HDR_SDR = "SDR"
HDR_HDR10 = "HDR10"
HDR_HDR10_PLUS = "HDR10+"
HDR_HLG = "HLG"
HDR_DV = "DV"

_PQ_TRANSFERS = ("smpte2084", "smpte st 2084")
_HLG_TRANSFERS = ("arib-std-b67", "arib_std_b67")

# Words in a stream title that mark forced or hearing impaired subtitles.
_FORCED_TITLE = re.compile(r"\bforced\b", re.IGNORECASE)
_HEARING_IMPAIRED_TITLE = re.compile(r"\b(sdh|cc|hearing[ _-]?impaired)\b", re.IGNORECASE)


def _toInt(value) -> Optional[int]:
    try:
        number = int(value)
    except TypeError, ValueError:
        return None
    return number


def _toFloat(value) -> Optional[float]:
    try:
        number = float(value)
    except TypeError, ValueError:
        return None
    return number


def parseRate(rate: Optional[str]) -> Optional[float]:
    """A frame rate such as 24000/1001 as a float, None when absent or zero."""
    if not rate:
        return None
    try:
        if "/" in rate:
            num, denom = rate.split("/")
            value = float(num) / float(denom)
        else:
            value = float(rate)
    except ValueError, ZeroDivisionError:
        return None
    return value or None


def isAttachedPicture(stream: Dict[str, Any]) -> bool:
    """True for a video stream that is cover art, such as the picture in a FLAC or MP3 file."""
    return bool((stream.get("disposition") or {}).get("attached_pic"))


def mainVideoStream(streams: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The first video stream that is not cover art."""
    return next((s for s in streams if s.get("codec_type") == "video" and not isAttachedPicture(s)), None)


def _lowerTags(stream: Dict[str, Any]) -> Dict[str, Any]:
    return {str(k).lower(): v for k, v in (stream.get("tags") or {}).items()}


def _streamBitRate(stream: Dict[str, Any], tags: Dict[str, Any]) -> Optional[int]:
    """Stream bit rate from ffprobe, or the BPS statistics tag Matroska muxers write."""
    rate = _toInt(stream.get("bit_rate"))
    if not rate:
        rate = _toInt(tags.get("bps") or tags.get("bps-eng"))
    return rate or None


def _pixFmtBitDepth(pixFmt: Optional[str]) -> Optional[int]:
    if not pixFmt:
        return None
    pf = pixFmt.lower()
    if "12" in pf:
        return 12
    if "10" in pf or "p010" in pf:
        return 10
    return 8


def _audioBitDepth(stream: Dict[str, Any]) -> Optional[int]:
    for key in ("bits_per_raw_sample", "bits_per_sample"):
        depth = _toInt(stream.get(key)) or 0
        if depth > 0:
            return depth
    return None


def streamEntry(stream: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    One ffprobe stream in the shape the player reads, or None for data streams. Cover art
    is listed as an attachment. Forced and hearing impaired come from the disposition, or
    from the stream title when the muxer left the disposition unset.
    """
    codecType = stream.get("codec_type")
    if codecType == "video" and isAttachedPicture(stream):
        kind = "attachment"
    elif codecType in ("video", "audio", "subtitle", "attachment"):
        kind = codecType
    else:
        return None
    tags = _lowerTags(stream)
    disposition = stream.get("disposition") or {}
    title = tags.get("title") or None
    isVideo = kind == "video"
    isAudio = kind == "audio"
    if isVideo:
        bitDepth = _pixFmtBitDepth(stream.get("pix_fmt"))
    elif isAudio:
        bitDepth = _audioBitDepth(stream)
    else:
        bitDepth = None
    return {
        "index": stream.get("index"),
        "type": kind,
        "codec": stream.get("codec_name"),
        "profile": stream.get("profile"),
        "language": languages.normalizeLanguage(tags.get("language")),
        "title": title,
        "default": bool(disposition.get("default")),
        "forced": bool(disposition.get("forced")) or bool(title and _FORCED_TITLE.search(title)),
        "hearingImpaired": bool(disposition.get("hearing_impaired"))
        or bool(title and _HEARING_IMPAIRED_TITLE.search(title)),
        "channels": stream.get("channels") if isAudio else None,
        "channelLayout": stream.get("channel_layout") if isAudio else None,
        "sampleRate": _toInt(stream.get("sample_rate")) if isAudio else None,
        "bitDepth": bitDepth,
        "width": stream.get("width") if isVideo else None,
        "height": stream.get("height") if isVideo else None,
        "pixFmt": stream.get("pix_fmt") if isVideo else None,
        "colorTransfer": stream.get("color_transfer") if isVideo else None,
        "colorPrimaries": stream.get("color_primaries") if isVideo else None,
        "colorSpace": stream.get("color_space") if isVideo else None,
        "bitRate": _streamBitRate(stream, tags),
        "fps": (parseRate(stream.get("avg_frame_rate")) or parseRate(stream.get("r_frame_rate"))) if isVideo else None,
        "mimetype": tags.get("mimetype"),
        "filename": tags.get("filename"),
        "external": False,
    }


def parseChapters(chapters: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """ffprobe chapters as start, end and title in seconds, in start order."""
    parsed = []
    for chapter in chapters or []:
        start = _toFloat(chapter.get("start_time"))
        end = _toFloat(chapter.get("end_time"))
        if start is None:
            continue
        title = _lowerTags(chapter).get("title") or None
        parsed.append({"start": start, "end": end, "title": title})
    parsed.sort(key=lambda c: c["start"])
    return parsed


def doviRecord(stream: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The Dolby Vision configuration record in a stream's side data, or None."""
    for side in (stream or {}).get("side_data_list") or []:
        sideType = str(side.get("side_data_type", "")).lower()
        if "dovi" in sideType or "dolby vision" in sideType:
            return side
    return None


def hasHdr10PlusSideData(sideDataList: Optional[List[Dict[str, Any]]]) -> bool:
    """True when stream or frame side data holds HDR10+ dynamic metadata (SMPTE ST 2094-40)."""
    for side in sideDataList or []:
        sideType = str(side.get("side_data_type", "")).lower()
        if "hdr dynamic metadata" in sideType or "2094" in sideType or "hdr10+" in sideType:
            return True
    return False


def hdrDetails(stream: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """
    hdr_type, dv_profile and dv_bl_compat_id of a video stream. Dolby Vision wins over the
    transfer function, since a profile 8.1 file also signals PQ for its HDR10 base layer.
    No stream gives None for all three.
    """
    if not stream:
        return {"hdr_type": None, "dv_profile": None, "dv_bl_compat_id": None}
    record = doviRecord(stream)
    transfer = (stream.get("color_transfer") or "").lower()
    if record:
        hdrType = HDR_DV
    elif transfer in _PQ_TRANSFERS:
        hdrType = HDR_HDR10_PLUS if hasHdr10PlusSideData(stream.get("side_data_list")) else HDR_HDR10
    elif transfer in _HLG_TRANSFERS:
        hdrType = HDR_HLG
    else:
        hdrType = HDR_SDR
    return {
        "hdr_type": hdrType,
        "dv_profile": _toInt(record.get("dv_profile")) if record else None,
        "dv_bl_compat_id": _toInt(record.get("dv_bl_signal_compatibility_id")) if record else None,
    }


# Color tags ffprobe reports for a stream header that does not carry them.
_UNKNOWN_COLOR_VALUES = ("", "unknown", "unspecified", "reserved")
_FRAME_COLOR_FIELDS = ("color_transfer", "color_primaries", "color_space")


def needsFrameColor(stream: Optional[Dict[str, Any]]) -> bool:
    """
    True for a video stream of 10 bits or more whose header has no transfer tag and no Dolby
    Vision record. Its first frame may still carry the PQ or HLG transfer.
    """
    if not stream or doviRecord(stream):
        return False
    if (_pixFmtBitDepth(stream.get("pix_fmt")) or 8) < 10:
        return False
    return str(stream.get("color_transfer") or "").lower() in _UNKNOWN_COLOR_VALUES


def readFirstFrame(ffprobePath: str, filePath: str) -> Optional[Dict[str, Any]]:
    """The color tags and side data of the first video frame, or None when it cannot be read."""
    cmd = [
        ffprobePath,
        "-v",
        "quiet",
        "-select_streams",
        "v:0",
        "-read_intervals",
        "%+#1",
        "-show_entries",
        "frame=color_transfer,color_primaries,color_space,side_data_list",
        "-print_format",
        "json",
        filePath,
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=True)
        frames = json.loads(result.stdout).get("frames") or []
    except Exception:
        return None
    return frames[0] if frames else None


def applyFrameColor(stream: Dict[str, Any], frame: Optional[Dict[str, Any]]) -> None:
    """Copy the frame's color tags into the stream fields the header left unknown."""
    for field in _FRAME_COLOR_FIELDS:
        value = (frame or {}).get(field)
        current = str(stream.get(field) or "").lower()
        if value and str(value).lower() not in _UNKNOWN_COLOR_VALUES and current in _UNKNOWN_COLOR_VALUES:
            stream[field] = value


def fillStreamColorFromFrame(ffprobePath: str, filePath: str, streams: List[Dict[str, Any]]) -> None:
    """Fill the unknown color tags of the main video stream from its first frame, in place."""
    stream = mainVideoStream(streams)
    if needsFrameColor(stream):
        applyFrameColor(stream, readFirstFrame(ffprobePath, filePath))


def qualityFromDimensions(width: Optional[int], height: Optional[int]) -> Optional[str]:
    """
    Label a video by its 16:9 equivalent height, the larger of its height and the height
    its width implies. A letterboxed 3840x1600 scope film is 2160p rather than 1080p.
    """
    width = width or 0
    height = height or 0
    nominalHeight = max(height, width * 9 // 16)
    if not nominalHeight:
        return None
    for label, minHeight in release_vocab.RESOLUTION_MIN_HEIGHTS:
        if nominalHeight >= minHeight:
            return label
    return f"{height or nominalHeight}p"


class MetadataExtractor:
    """Extracts metadata from media files using ffprobe."""

    def __init__(self, ffprobe_path: str = "ffprobe"):
        """
        Initialize metadata extractor.

        Args:
            ffprobe_path: Path to ffprobe executable (default: 'ffprobe' from PATH)
        """
        self.ffprobe_path = ffprobe_path

    def extract_metadata(self, file_path: str) -> Optional[Dict[str, Any]]:
        """
        Extract metadata from media file using ffprobe.

        Args:
            file_path: Absolute path to media file

        Returns:
            Dictionary with extracted metadata or None if extraction fails
        """
        try:
            # Run ffprobe with JSON output
            cmd = [
                self.ffprobe_path,
                "-v",
                "quiet",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                "-show_chapters",
                file_path,
            ]

            result = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=True)

            data = json.loads(result.stdout)
            firstFrame = None
            video = mainVideoStream(data.get("streams") or [])
            if needsFrameColor(video):
                firstFrame = readFirstFrame(self.ffprobe_path, file_path)
                applyFrameColor(video, firstFrame)
            metadata = self._parse_ffprobe_output(data, file_path)
            if metadata.get("hdr_type") == HDR_HDR10 and self._firstFrameHasHdr10Plus(file_path, firstFrame):
                metadata["hdr_type"] = HDR_HDR10_PLUS
                if metadata.get("video"):
                    metadata["video"]["dynamic_range"] = HDR_HDR10_PLUS
            return metadata

        except subprocess.TimeoutExpired:
            return None
        except subprocess.CalledProcessError:
            return None
        except json.JSONDecodeError:
            return None
        except Exception:
            return None

    def _firstFrameHasHdr10Plus(self, file_path: str, firstFrame: Optional[Dict[str, Any]] = None) -> bool:
        """
        Report whether the first video frame carries HDR10+ metadata. A frame already read for
        its color tags is reused, otherwise the frame is read here.
        """
        frame = firstFrame if firstFrame is not None else readFirstFrame(self.ffprobe_path, file_path)
        return hasHdr10PlusSideData((frame or {}).get("side_data_list"))

    def _parse_ffprobe_output(self, data: Dict[str, Any], file_path: str) -> Dict[str, Any]:
        """Parse ffprobe JSON output into structured metadata."""
        format_data = data.get("format", {})
        streams = data.get("streams", [])

        # Find video stream
        video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)

        # Find audio streams
        audio_streams = [s for s in streams if s.get("codec_type") == "audio"]

        # Extract format tags (container-level metadata)
        tags = format_data.get("tags", {})

        # Normalize tag keys (ffprobe returns various casings)
        normalized_tags = {k.lower(): v for k, v in tags.items()}

        metadata = {
            "file_path": file_path,
            "file_name": Path(file_path).name,
            "file_size": int(format_data.get("size", 0)),
            "duration": float(format_data.get("duration", 0)),
            "format_name": format_data.get("format_name", ""),
            "bit_rate": int(format_data.get("bit_rate", 0)),
        }

        # Extract embedded title (many MKV/MP4 files have this)
        metadata["title"] = (
            normalized_tags.get("title") or normalized_tags.get("movie_name") or normalized_tags.get("show") or None
        )

        # Extract year from tags
        year_fields = ["year", "date", "creation_time", "release_date"]
        for field in year_fields:
            if field in normalized_tags:
                year_str = normalized_tags[field]
                # Extract 4-digit year
                import re

                year_match = re.search(r"(\d{4})", str(year_str))
                if year_match:
                    metadata["year"] = int(year_match.group(1))
                    break

        # Extract other useful tags
        metadata["description"] = normalized_tags.get("description") or normalized_tags.get("comment")
        metadata["genre"] = normalized_tags.get("genre")
        metadata["encoder"] = normalized_tags.get("encoder")

        # Video stream metadata
        if video_stream:
            pix_fmt = video_stream.get("pix_fmt")
            metadata["video"] = {
                "codec": video_stream.get("codec_name"),
                "codec_long": video_stream.get("codec_long_name"),
                "width": video_stream.get("width"),
                "height": video_stream.get("height"),
                "aspect_ratio": video_stream.get("display_aspect_ratio"),
                "frame_rate": self._parse_frame_rate(video_stream.get("r_frame_rate")),
                "bit_rate": int(video_stream.get("bit_rate", 0)),
                "profile": video_stream.get("profile"),
                "pix_fmt": pix_fmt,
                "color_transfer": video_stream.get("color_transfer"),
                "color_primaries": video_stream.get("color_primaries"),
                "color_space": video_stream.get("color_space"),
                "bit_depth": self._parse_bit_depth(pix_fmt),
                "dynamic_range": self._parse_dynamic_range(video_stream),
            }

            quality = qualityFromDimensions(metadata["video"]["width"], metadata["video"]["height"])
            if quality:
                metadata["quality"] = quality

        # Audio streams metadata
        if audio_streams:
            metadata["audio"] = []
            for audio in audio_streams:
                audio_info = {
                    "codec": audio.get("codec_name"),
                    "codec_long": audio.get("codec_long_name"),
                    "channels": audio.get("channels"),
                    "channel_layout": audio.get("channel_layout"),
                    "sample_rate": audio.get("sample_rate"),
                    "bit_rate": int(audio.get("bit_rate", 0)),
                    # Bit depth drives the lossless music tier. FLAC and ALAC report it
                    # in bits_per_raw_sample, PCM in bits_per_sample.
                    "bit_depth": self._parse_audio_bit_depth(audio),
                }

                # Extract language from stream tags
                stream_tags = audio.get("tags", {})
                normalized_stream_tags = {k.lower(): v for k, v in stream_tags.items()}
                audio_info["language"] = normalized_stream_tags.get("language")
                audio_info["title"] = normalized_stream_tags.get("title")

                metadata["audio"].append(audio_info)

        # Extract subtitle count
        subtitle_streams = [s for s in streams if s.get("codec_type") == "subtitle"]
        if subtitle_streams:
            metadata["subtitles"] = []
            for sub in subtitle_streams:
                sub_tags = sub.get("tags", {})
                normalized_sub_tags = {k.lower(): v for k, v in sub_tags.items()}
                metadata["subtitles"].append(
                    {
                        "codec": sub.get("codec_name"),
                        "language": normalized_sub_tags.get("language"),
                        "title": normalized_sub_tags.get("title"),
                    }
                )

        # Player fields. Cover art is never the main video, so an audio file has no fps or HDR type.
        main_video = mainVideoStream(streams)
        metadata["streams"] = [entry for entry in (streamEntry(s) for s in streams) if entry]
        metadata["chapters"] = parseChapters(data.get("chapters"))
        metadata.update(hdrDetails(main_video))
        # A container without a duration of its own, such as a FLAC whose header was never
        # finalized, takes the duration of its longest stream.
        if not metadata["duration"]:
            metadata["duration"] = max((_toFloat(s.get("duration")) or 0.0 for s in streams), default=0.0)
        metadata["fps"] = (
            (parseRate(main_video.get("avg_frame_rate")) or parseRate(main_video.get("r_frame_rate")))
            if main_video
            else None
        )

        return metadata

    def _parse_bit_depth(self, pix_fmt: Optional[str]) -> Optional[int]:
        """Derive video bit depth from the pixel format (e.g. yuv420p10le -> 10)."""
        return _pixFmtBitDepth(pix_fmt)

    def _parse_audio_bit_depth(self, audio_stream: Dict[str, Any]) -> Optional[int]:
        """Read the audio sample bit depth from an ffprobe audio stream."""
        return _audioBitDepth(audio_stream)

    def _parse_dynamic_range(self, video_stream: Dict[str, Any]) -> Optional[str]:
        """
        Determine the video dynamic range type: DV, HDR10+, HDR10, HLG, or SDR.
        Reads color transfer plus stream side data for Dolby Vision.
        """
        transfer = (video_stream.get("color_transfer") or "").lower()

        # Dolby Vision is signalled by a DOVI configuration record in side data.
        has_dv = False
        has_hdr10plus = False
        for side in video_stream.get("side_data_list", []) or []:
            side_type = str(side.get("side_data_type", "")).lower()
            if "dovi" in side_type or "dolby vision" in side_type:
                has_dv = True
            if "hdr dynamic metadata" in side_type or "smpte st 2094" in side_type:
                has_hdr10plus = True

        is_pq = transfer in ("smpte2084", "smpte st 2084")
        is_hlg = transfer in ("arib-std-b67", "arib_std_b67")

        if has_dv:
            return "DV HDR" if is_pq else "DV"
        if is_pq and has_hdr10plus:
            return "HDR10+"
        if is_pq:
            return "HDR10"
        if is_hlg:
            return "HLG"
        return "SDR"

    def _parse_frame_rate(self, frame_rate_str: Optional[str]) -> Optional[float]:
        """Parse frame rate string like '24000/1001' to float."""
        if not frame_rate_str:
            return None

        try:
            if "/" in frame_rate_str:
                num, denom = frame_rate_str.split("/")
                return float(num) / float(denom)
            return float(frame_rate_str)
        except ValueError, ZeroDivisionError:
            return None

    def is_video_file(self, file_path: str) -> bool:
        """Check if file has a video extension."""
        return file_types.isVideo(file_path)

    def is_audio_file(self, file_path: str) -> bool:
        """Check if file has an audio extension."""
        return file_types.isAudio(file_path)

    def is_sample(self, file_path: str) -> bool:
        """Check if file appears to be a sample/trailer based on filename or size."""

        if file_types.isSampleName(Path(file_path).stem):
            return True

        # Check file size (samples are usually < 100MB)
        try:
            file_size = Path(file_path).stat().st_size
            if file_size < 100 * 1024 * 1024:  # 100MB
                # If it's small AND has sample-like duration
                metadata = self.extract_metadata(file_path)
                if metadata and metadata.get("duration", 0) < 300:  # Less than 5 minutes
                    return True
        except:
            pass

        return False


# Module-level singleton
metadata_extractor = MetadataExtractor()
