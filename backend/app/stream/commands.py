"""
ffmpeg command lines of the stream service.

buildHlsCommand turns a play session record into one ffmpeg run that starts at a segment
and writes fragmented MP4 chunks with absolute timestamps. Copied video is cut on every
keyframe, so the chunks line up with the keyframe segments whichever segment the run
starts at. Converted video gets a keyframe forced at every segment start, the short leading
segments included. Audio-only runs cut on time. A run that starts mid-file drops copied
packets from before its start, so copied audio begins at the segment too. The segments
module groups the chunks into the playlist's segments.

buildSubtitleCommand converts one text subtitle, embedded or in a sidecar file, to WebVTT.
buildSubtitleCopyCommand copies an embedded ASS or PGS track out as stored, and
buildAttachmentCommand writes one attachment, such as a font, to a file.
"""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from app.services.ffmpeg_hardware import FfmpegVideoArgs, HardwareInfo, buildVideoArgs
from app.services.playback.segments import SEGMENT_SECONDS, keyframeExpression

FFMPEG = "ffmpeg"
CHUNK_PLAYLIST = "chunks.m3u8"
CHUNK_PATTERN = "c%d.m4s"
INIT_NAME = "init.mp4"
# A copied video run seeks this far before its segment's keyframe, so a keyframe time rounded
# up when it was stored still falls at or after the seek time.
COPY_SEEK_MARGIN = 0.001
# A segment length shorter than any keyframe interval, so the HLS muxer cuts at every keyframe.
CUT_EVERY_KEYFRAME = 0.001
# Samples per FLAC frame. The encoder otherwise takes over the frame length of its source, and
# TrueHD frames are a few dozen samples long, which browsers refuse to decode. Android decoders
# take frames of up to 32 KiB, which 8 channels of 24 bit samples stay under at this length even
# when nothing compresses.
FLAC_FRAME_SAMPLES = 1024
FLAC_FRAME_FILTER = f"asetnsamples=n={FLAC_FRAME_SAMPLES}:p=0"


@dataclass
class HlsCommand:
    args: List[str]
    startTime: float


def _seconds(value: float) -> str:
    return f"{value:.6f}"


def copySeekTime(starts: List[float], segment: int) -> float:
    """
    The -ss time of a copied video run. ffmpeg may land on an earlier keyframe, and the run's
    -copypriorss 0 drops every copied packet before this time, so the copied video starts on
    the segment's keyframe.
    """
    start = starts[segment]
    if segment == 0 and start <= 0:
        return 0.0
    return max(0.0, start - COPY_SEEK_MARGIN)


def _videoCopyArgs(decision: Dict[str, Any], canStripDolbyVision: bool) -> List[str]:
    args = ["-c:v", "copy"]
    codec = decision.get("videoCodec")
    if decision.get("stripDolbyVision") and canStripDolbyVision:
        args += ["-bsf:v", "dovi_rpu=strip=1"]
    if codec == "hevc":
        if decision.get("keepDolbyVision"):
            args += ["-tag:v", "dvh1", "-strict", "unofficial"]
        else:
            args += ["-tag:v", "hvc1"]
    return args


def audioArgs(decision: Dict[str, Any]) -> List[str]:
    action = decision.get("audioAction")
    if action == "copy":
        return ["-c:a", "copy"]
    if action != "convert":
        return []
    channels = str(decision.get("audioChannels") or 2)
    if decision.get("audioCodec") == "ac3":
        # The filter chain of the viewer's audio settings ends in the output layout itself.
        layout = ["-af", decision["audioFilter"]] if decision.get("audioFilter") else ["-ac", channels]
        return [*layout, "-c:a", "ac3", "-b:a", str(decision.get("audioBitrate") or 640000)]
    if decision.get("audioCodec") == "flac":
        return ["-af", FLAC_FRAME_FILTER, "-c:a", "flac", "-ac", channels, "-strict", "experimental"]
    return ["-c:a", "aac", "-ac", channels, "-b:a", str(decision.get("audioBitrate") or 192000)]


def _outputWidth(video: Dict[str, Any], targetHeight: Optional[int]) -> Optional[int]:
    """Width of the converted picture, the same even width a -2 scale gives."""
    width, height = video.get("width"), video.get("height")
    if not width or not height:
        return None
    if not targetHeight:
        return int(width)
    return max(2, round(width * targetHeight / height / 2) * 2)


def burnGraph(video: Dict[str, Any], decision: Dict[str, Any], subtitleInput: str, videoArgs: FfmpegVideoArgs) -> str:
    """
    The filter graph that draws an image subtitle on the converted picture. The picture runs
    its usual chain, on the GPU where it would without a subtitle, up to system memory at its
    final size and bit depth. The subtitle canvas is scaled to the picture's width and centered,
    which keeps a canvas made for the full frame in place on a cropped picture, and the frames
    go on to the encoder. Image subtitles keep their own levels. A UHD disc authors them in the
    HDR picture's color space, and tone mapped output takes them as they are.
    """
    before, after = videoArgs.overlayFilters
    width = _outputWidth(video, decision.get("targetHeight"))
    subtitle = f"scale=w={width}:h=-2" if width else "null"
    overlay = f"overlay=x=(W-w)/2:y=(H-h)/2:eof_action=pass:repeatlast=0:format={videoArgs.overlayFormat}"
    return ";".join(
        [
            f"[0:{video['index']}]{','.join(before) or 'null'}[picture]",
            f"[{subtitleInput}]{subtitle}[subtitle]",
            f"[picture][subtitle]{','.join([overlay, *after])}[vout]",
        ]
    )


def buildHlsCommand(
    record: Dict[str, Any],
    hw: HardwareInfo,
    segment: int,
    *,
    ffmpeg: str = FFMPEG,
    canStripDolbyVision: bool = True,
    inputPath: Optional[str] = None,
    threads: Optional[int] = None,
) -> HlsCommand:
    """
    The ffmpeg run that writes chunks from a segment on into the current folder. inputPath
    overrides the record's path, so the service can read through the descriptor it holds.
    threads caps the threads of a conversion, see ffmpeg_hardware.threadCount.
    """
    decision = record["decision"]
    starts = record["segmentStarts"]
    segment = min(max(segment, 0), len(starts) - 1)
    start = starts[segment]
    source = inputPath or record["path"]
    video = record.get("video") or {}
    videoAction = decision.get("videoAction")
    converting = videoAction == "convert"

    args = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y"]
    videoArgs = None
    burn = record.get("burnSubtitle") if converting and decision.get("burnSubtitle") else None
    if converting:
        toneSource = decision.get("toneMapSource") or video.get("hdrType") or "SDR"
        videoArgs = buildVideoArgs(
            hw,
            sourceCodec=(video.get("codec") or "").lower(),
            sourceHdrType=toneSource if decision.get("toneMap") else (video.get("hdrType") or "SDR"),
            sourcePixFmt=video.get("pixFmt") or "yuv420p",
            targetCodec=decision.get("videoCodec") or "h264",
            targetHeight=decision.get("targetHeight"),
            targetBitrate=int(decision.get("targetBitrate") or 4_000_000),
            toneMap=bool(decision.get("toneMap")),
            keyframeSeconds=SEGMENT_SECONDS,
            threads=threads,
            keyframeExpression=keyframeExpression(starts, segment),
            toneMapMethod=decision.get("toneMapMethod"),
            dolbyVisionReshape=bool(decision.get("dolbyVisionReshape")),
            subtitleOverlay=bool(burn),
        )
        args += videoArgs.inputArgs
        if start > 0:
            args += ["-ss", _seconds(start)]
    elif videoAction == "copy":
        seek = copySeekTime(starts, segment)
        if seek > 0:
            args += ["-ss", _seconds(seek)]
    elif start > 0:
        args += ["-ss", _seconds(start)]
    args += ["-copyts", "-avoid_negative_ts", "disabled", "-i", source]

    # The burned subtitle always comes from its own input, the sidecar file or a second opening of
    # the source. Overlaying a subtitle stream from the input that also feeds the audio output
    # stalls ffmpeg's demuxer, and decoded frames pile up in memory without any output.
    subtitleInput = None
    if burn and (burn.get("path") or burn.get("index") is not None):
        if start > 0:
            args += ["-ss", _seconds(start)]
        args += ["-copyts", "-i", burn.get("path") or source]
        subtitleInput = "1:s:0" if burn.get("path") else f"1:{burn['index']}"

    if videoAction is not None and video.get("index") is not None:
        if subtitleInput and videoArgs is not None and videoArgs.overlayFilters is not None:
            args += ["-filter_complex", burnGraph(video, decision, subtitleInput, videoArgs), "-map", "[vout]"]
        else:
            args += ["-map", f"0:{video['index']}"]
            if videoArgs is not None:
                args += videoArgs.filterArgs
    if record.get("audioIndex") is not None and decision.get("audioAction"):
        args += ["-map", f"0:{record['audioIndex']}"]
    args += ["-map_metadata", "-1", "-map_chapters", "-1", "-sn", "-dn"]

    if videoArgs is not None:
        args += videoArgs.encoderArgs
        if decision.get("videoCodec") == "hevc":
            args += ["-tag:v", "hvc1"]
    elif videoAction == "copy":
        args += _videoCopyArgs(decision, canStripDolbyVision)
    else:
        args += ["-vn"]
    args += audioArgs(decision)
    if start > 0:
        # ffmpeg seeks the input to the keyframe before the -ss time and copies every packet
        # it reads from there by default, so copied audio would begin up to a keyframe interval
        # before the segment. This drops copied packets that start before the -ss time.
        args += ["-copypriorss", "0"]
    if threads and not converting:
        args += ["-threads", str(threads)]

    hlsTime = CUT_EVERY_KEYFRAME if videoAction is not None else SEGMENT_SECONDS
    args += [
        "-max_muxing_queue_size",
        "4096",
        "-f",
        "hls",
        "-hls_time",
        f"{hlsTime:g}",
        "-hls_segment_type",
        "fmp4",
        "-hls_fmp4_init_filename",
        INIT_NAME,
        "-hls_segment_filename",
        CHUNK_PATTERN,
        "-hls_segment_options",
        "movflags=+frag_discont",
        "-hls_flags",
        "temp_file",
        "-hls_playlist_type",
        "event",
        "-hls_list_size",
        "0",
        "-start_number",
        "0",
        CHUNK_PLAYLIST,
    ]
    return HlsCommand(args=args, startTime=start)


def buildSubtitleCommand(
    inputPath: str,
    streamIndex: Optional[int],
    outputPath: str,
    *,
    characterEncoding: Optional[str] = None,
    ffmpeg: str = FFMPEG,
) -> List[str]:
    """
    Convert an embedded subtitle stream, or the first subtitle of a sidecar file when
    streamIndex is None, to WebVTT. ASS styling is dropped and its text kept.
    """
    args = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y"]
    if characterEncoding:
        args += ["-sub_charenc", characterEncoding]
    args += ["-i", inputPath]
    args += ["-map", f"0:{streamIndex}" if streamIndex is not None else "0:s:0"]
    args += ["-c:s", "webvtt", "-f", "webvtt", outputPath]
    return args


def buildSubtitleCopyCommand(
    inputPath: str, streamIndex: int, outputPath: str, muxer: str, *, ffmpeg: str = FFMPEG
) -> List[str]:
    """Copy one embedded subtitle stream out unchanged, as ASS with the ass muxer or as PGS with the sup muxer."""
    return [
        ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        "error",
        "-y",
        "-i",
        inputPath,
        "-map",
        f"0:{streamIndex}",
        "-c:s",
        "copy",
        "-f",
        muxer,
        outputPath,
    ]


def buildAttachmentCommand(inputPath: str, streamIndex: int, outputPath: str, *, ffmpeg: str = FFMPEG) -> List[str]:
    """
    Write one attachment stream, such as a font, to outputPath. ffmpeg dumps attachments while
    opening the input and then exits with an error, since the command names no output file.
    """
    return [
        ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        "error",
        f"-dump_attachment:{streamIndex}",
        outputPath,
        "-i",
        inputPath,
    ]
