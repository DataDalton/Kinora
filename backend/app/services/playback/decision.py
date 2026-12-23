"""
How a file reaches a player, the web app in a browser or the TV app.

decidePlayback compares a probed media_files row with what the device and screen can do
and returns one of four methods:
- direct, the file is served as it is
- remux, the streams are copied into fragmented MP4 HLS because the container or the
  chosen audio track cannot be played from the file
- audio, the video is copied and only the audio is converted
- transcode, the video is converted, to scale it, tone map it, burn in image subtitles or
  change its codec

Every choice comes with plain-language reasons the player shows in its info panel. The
function is pure, so the API and the tests call it with plain values.

HDR follows the profile's hdrMode. auto shows HDR when the screen and the device support
it, alwaysSdr converts every HDR source to SDR, and preferHdr keeps HDR whenever the device
decodes it, even on a screen that reports no HDR. Dolby Vision profile 5 has no base layer
another screen can show, so without a Dolby Vision screen it is converted with its RPU
applied, to HDR10 on an HDR10 screen and to SDR otherwise. Profiles 7 and 8 drop the RPU on a
screen that shows their base layer and tone map the base layer for SDR.
"""

from dataclasses import dataclass, field, replace
from typing import Any, Dict, Iterable, List, Optional

from app.services.playback import server_audio

METHOD_DIRECT = "direct"
METHOD_REMUX = "remux"
METHOD_AUDIO = "audio"
METHOD_TRANSCODE = "transcode"

STREAM_FILE = "file"
STREAM_HLS = "hls"

# Containers a browser opens from a file, by file extension.
CONTAINER_BY_EXTENSION = {"mp4": "mp4", "m4v": "mp4", "webm": "webm", "mkv": "mkv"}
# Audio file containers the audio element plays, mapped to the codecs they may hold.
AUDIO_FILE_CONTAINERS = {
    "mp3": {"mp3"},
    "flac": {"flac"},
    "m4a": {"aac", "alac", "flac", "mp3", "opus"},
    "mp4": {"aac", "alac", "flac", "mp3", "opus"},
    "aac": {"aac"},
    "ogg": {"vorbis", "opus", "flac"},
    "oga": {"vorbis", "opus", "flac"},
    "opus": {"opus"},
    "webm": {"opus", "vorbis"},
    "wav": {"pcm"},
}

# Video codecs that can be copied into fragmented MP4.
FMP4_VIDEO_CODECS = frozenset({"h264", "hevc", "av1", "vp9"})
# Audio codecs that can be copied into fragmented MP4.
FMP4_AUDIO_CODECS = frozenset({"aac", "mp3", "opus", "flac", "ac3", "eac3"})
# Codecs whose conversion keeps every bit, so FLAC keeps their quality.
LOSSLESS_AUDIO_CODECS = frozenset({"truehd", "mlp", "flac", "alac", "pcm", "wavpack", "tta", "ape"})

TEXT_SUBTITLE_CODECS = frozenset({"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text"})
IMAGE_SUBTITLE_CODECS = frozenset(
    {"hdmv_pgs_subtitle", "pgssub", "dvd_subtitle", "dvdsub", "dvb_subtitle", "dvbsub", "xsub", "vobsub"}
)

# Conversion targets, best first among those the device decodes and the GPU encodes.
EFFICIENT_TARGETS = ("av1", "hevc")
# Most channels a converted AAC track carries. Browsers decode AAC 5.1 everywhere.
AAC_MAX_CHANNELS = 6
AAC_BITRATE_PER_CHANNEL = 64000
AAC_MAX_BITRATE = 384000

# Video bitrate of an H.264 conversion by output height. HEVC and AV1 need a share of it.
H264_BITRATE_BY_HEIGHT = (
    (2160, 20_000_000),
    (1440, 12_000_000),
    (1080, 8_000_000),
    (720, 4_000_000),
    (480, 2_000_000),
)
LOWEST_H264_BITRATE = 1_500_000
EFFICIENT_CODEC_SHARE = 0.6
MIN_VIDEO_BITRATE = 500_000

CODEC_LABELS = {
    "h264": "H.264",
    "hevc": "HEVC",
    "av1": "AV1",
    "vp9": "VP9",
    "vp8": "VP8",
    "mpeg2video": "MPEG-2",
    "mpeg4": "MPEG-4",
    "msmpeg4v3": "DivX",
    "vc1": "VC-1",
    "wmv3": "WMV",
    "aac": "AAC",
    "ac3": "Dolby Digital",
    "eac3": "Dolby Digital Plus",
    "truehd": "Dolby TrueHD",
    "mlp": "MLP",
    "dts": "DTS",
    "flac": "FLAC",
    "opus": "Opus",
    "mp3": "MP3",
    "mp2": "MP2",
    "vorbis": "Vorbis",
    "alac": "ALAC",
    "pcm": "PCM",
    "wavpack": "WavPack",
    "ape": "Monkey's Audio",
    "tta": "TTA",
    "wmav2": "WMA",
}
HDR_LABELS = {"HDR10": "HDR10", "HDR10+": "HDR10+", "HLG": "HLG", "DV": "Dolby Vision"}

HDR_MODE_AUTO = "auto"
HDR_MODE_ALWAYS_SDR = "alwaysSdr"
HDR_MODE_PREFER_HDR = "preferHdr"
HDR_MODES = (HDR_MODE_AUTO, HDR_MODE_ALWAYS_SDR, HDR_MODE_PREFER_HDR)


class PlaybackRefused(Exception):
    """The file cannot be played for this user on this device. status is the HTTP status to answer with."""

    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


@dataclass(frozen=True)
class DeviceCapabilities:
    """What the device decodes and the screen shows, as the player reports it."""

    videoCodecs: frozenset = frozenset()
    audioCodecs: frozenset = frozenset()
    containers: frozenset = frozenset()
    nativeHls: bool = False
    mse: bool = False
    hdr10: bool = False
    hlg: bool = False
    dolbyVision: bool = False
    maxHeight: Optional[int] = None
    maxAudioChannels: int = 2
    # What the device decodes whatever the screen shows, which preferHdr plays.
    hdr10Decode: bool = False
    hlgDecode: bool = False
    dolbyVisionDecode: bool = False
    # Whether a player outside a browser corrects FLAC for its decoder, see playsAudio.
    flacStreams: bool = False

    @classmethod
    def fromDict(cls, data: Optional[Dict[str, Any]]) -> "DeviceCapabilities":
        data = data or {}
        hdr = data.get("hdr") or {}
        decode = data.get("hdrDecode") or {}

        def names(key: str) -> frozenset:
            return frozenset(str(name).lower() for name in data.get(key) or [] if name)

        maxHeight = data.get("maxHeight")
        channels = data.get("maxAudioChannels")
        return cls(
            videoCodecs=names("videoCodecs"),
            audioCodecs=names("audioCodecs"),
            containers=names("containers"),
            nativeHls=bool(data.get("nativeHls")),
            mse=bool(data.get("mse")),
            hdr10=bool(hdr.get("hdr10")),
            hlg=bool(hdr.get("hlg")),
            dolbyVision=bool(hdr.get("dolbyVision")),
            maxHeight=int(maxHeight) if isinstance(maxHeight, (int, float)) and maxHeight > 0 else None,
            maxAudioChannels=int(channels) if isinstance(channels, (int, float)) and channels >= 1 else 2,
            hdr10Decode=bool(decode.get("hdr10")),
            hlgDecode=bool(decode.get("hlg")),
            dolbyVisionDecode=bool(decode.get("dolbyVision")),
            flacStreams=bool(data.get("flacStreams")),
        )

    def withHdrMode(self, hdrMode: Optional[str]) -> "DeviceCapabilities":
        """The capabilities a decision uses under a profile's HDR mode."""
        if hdrMode == HDR_MODE_ALWAYS_SDR:
            return replace(self, hdr10=False, hlg=False, dolbyVision=False)
        if hdrMode == HDR_MODE_PREFER_HDR:
            return replace(
                self,
                hdr10=self.hdr10 or self.hdr10Decode,
                hlg=self.hlg or self.hlgDecode,
                dolbyVision=self.dolbyVision or self.dolbyVisionDecode,
            )
        return self

    @property
    def streamsHls(self) -> bool:
        return self.mse or self.nativeHls

    def playsAudio(self, codec: Optional[str], channels: Optional[int]) -> bool:
        """
        Whether an audio track of a file plays without a conversion. Android's FLAC decoder has too
        little room for the frames of a surround track unless the player asks for more, so other
        players outside a browser get FLAC as stored only in mono and stereo.
        """
        if not codec or codec not in self.audioCodecs:
            return False
        return codec != "flac" or self.takesConvertedFlac or (channels or 2) <= 2

    @property
    def takesConvertedFlac(self) -> bool:
        """
        Whether a conversion can produce FLAC. Each ffmpeg run numbers its frames from zero, and
        Android's decoder stops where the numbers jump ahead between two runs, so a player outside
        a browser has to say that it corrects them.
        """
        return "flac" in self.audioCodecs and (self.mse or self.flacStreams)


@dataclass
class HdrPlan:
    """How an HDR source is shown. sourceHdrType is the type a tone mapper reads the frames as."""

    toneMap: bool = False
    stripDolbyVision: bool = False
    sourceHdrType: str = "SDR"
    reason: Optional[str] = None
    # Apply the Dolby Vision RPU while converting, which profile 5 needs to show right colors.
    dolbyVisionReshape: bool = False


@dataclass
class PlaybackDecision:
    method: str
    streamType: str
    reasons: List[str] = field(default_factory=list)
    # copy or convert, or None when the file has no video.
    videoAction: Optional[str] = None
    videoCodec: Optional[str] = None
    targetHeight: Optional[int] = None
    targetBitrate: Optional[int] = None
    toneMap: bool = False
    # The HDR type the tone mapper reads the source as. Dolby Vision with an HLG base layer reads as HLG.
    toneMapSource: Optional[str] = None
    stripDolbyVision: bool = False
    keepDolbyVision: bool = False
    # The conversion applies the Dolby Vision RPU, giving HDR10, or SDR with toneMap.
    dolbyVisionReshape: bool = False
    # Tone mapping curve the profile picked, None for the host's default.
    toneMapMethod: Optional[str] = None
    burnSubtitle: bool = False
    # copy or convert, or None when the file has no audio.
    audioAction: Optional[str] = None
    audioCodec: Optional[str] = None
    audioChannels: Optional[int] = None
    audioBitrate: Optional[int] = None
    # The ffmpeg filter chain of a conversion that applies the viewer's audio settings, see
    # app.services.playback.server_audio.
    audioFilter: Optional[str] = None

    def toDict(self) -> Dict[str, Any]:
        return dict(self.__dict__)


def label(codec: Optional[str]) -> str:
    if not codec:
        return "unknown"
    return CODEC_LABELS.get(codec, codec.upper())


def normalizeVideoCodec(codec: Optional[str]) -> Optional[str]:
    if not codec:
        return None
    name = codec.lower()
    return {"h265": "hevc", "avc": "h264", "avc1": "h264", "libdav1d": "av1"}.get(name, name)


def normalizeAudioCodec(codec: Optional[str]) -> Optional[str]:
    if not codec:
        return None
    name = codec.lower()
    if name.startswith("pcm_"):
        return "pcm"
    return {"mp3float": "mp3", "aac_latm": "aac", "dca": "dts", "e-ac-3": "eac3", "ac-3": "ac3"}.get(name, name)


def isTenBitPixFmt(pixFmt: Optional[str]) -> bool:
    if not pixFmt:
        return False
    return any(depth in pixFmt for depth in ("10", "12", "16")) or pixFmt.startswith("p01")


def fileExtension(path: Optional[str]) -> str:
    if not path or "." not in path:
        return ""
    return path.rsplit(".", 1)[1].lower()


def isTextSubtitle(stream: Optional[Dict[str, Any]]) -> bool:
    return bool(stream) and (stream.get("codec") or "").lower() in TEXT_SUBTITLE_CODECS


def isImageSubtitle(stream: Optional[Dict[str, Any]]) -> bool:
    return bool(stream) and (stream.get("codec") or "").lower() in IMAGE_SUBTITLE_CODECS


def mainVideo(streams: Iterable[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    return next((stream for stream in streams or [] if stream.get("type") == "video"), None)


def audioStreams(streams: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [stream for stream in streams or [] if stream.get("type") == "audio"]


def nominalHeight(width: Optional[int], height: Optional[int]) -> int:
    """The 16:9 equivalent height, so a letterboxed scope film counts as its full resolution."""
    return max(height or 0, (width or 0) * 9 // 16)


def dolbyVisionBaseLayer(profile: Optional[int], compatId: Optional[int]) -> Optional[str]:
    """
    The format a Dolby Vision file's base layer shows on a screen without Dolby Vision, or
    None when it has no usable base layer. Profile 5 has none. Profiles 7 and 8.1 carry
    HDR10, 8.4 carries HLG and 8.2 and 9 carry SDR.
    """
    if profile == 5:
        return None
    if profile == 7:
        return "HDR10"
    if profile in (8, 10, None):
        return {1: "HDR10", 6: "HDR10", 4: "HLG", 2: "SDR"}.get(compatId)
    if profile == 9:
        return "SDR"
    return None


def planHdr(
    hdrType: Optional[str],
    dvProfile: Optional[int],
    dvCompatId: Optional[int],
    caps: DeviceCapabilities,
    dolbyVisionReshape: bool = False,
) -> HdrPlan:
    """
    Whether the screen shows the source's dynamic range, plays a Dolby Vision base layer, or
    needs a conversion. dolbyVisionReshape tells whether the server can apply Dolby Vision RPUs.
    """
    kind = (hdrType or "SDR").upper()
    if kind in ("HDR10", "HDR10+"):
        if caps.hdr10:
            return HdrPlan(sourceHdrType=kind)
        return HdrPlan(
            toneMap=True,
            sourceHdrType=kind,
            reason=f"This screen can't show {HDR_LABELS[kind]}, so the video is converted to standard dynamic range.",
        )
    if kind == "HLG":
        if caps.hlg:
            return HdrPlan(sourceHdrType="HLG")
        return HdrPlan(
            toneMap=True,
            sourceHdrType="HLG",
            reason="This screen can't show HLG, so the video is converted to standard dynamic range.",
        )
    if kind == "DV":
        if caps.dolbyVision:
            return HdrPlan(sourceHdrType="DV")
        base = dolbyVisionBaseLayer(dvProfile, dvCompatId)
        if base == "SDR":
            return HdrPlan(
                stripDolbyVision=True,
                sourceHdrType="SDR",
                reason="This screen can't show Dolby Vision, so the video plays its standard dynamic range layer.",
            )
        if base == "HDR10" and caps.hdr10:
            return HdrPlan(
                stripDolbyVision=True,
                sourceHdrType="HDR10",
                reason="This screen can't show Dolby Vision, so the video plays its HDR10 layer.",
            )
        if base == "HLG" and caps.hlg:
            return HdrPlan(
                stripDolbyVision=True,
                sourceHdrType="HLG",
                reason="This screen can't show Dolby Vision, so the video plays its HLG layer.",
            )
        if base is None and dolbyVisionReshape and caps.hdr10:
            return HdrPlan(
                dolbyVisionReshape=True,
                sourceHdrType="DV",
                reason="This screen can't show Dolby Vision, so the video is converted to HDR10.",
            )
        if base is None and dolbyVisionReshape:
            return HdrPlan(
                toneMap=True,
                dolbyVisionReshape=True,
                sourceHdrType="DV",
                reason="This screen can't show Dolby Vision, so the video is converted to standard dynamic range.",
            )
        if base is None:
            return HdrPlan(
                toneMap=True,
                sourceHdrType="DV",
                reason=(
                    "This screen can't show Dolby Vision, and the server has no Vulkan device for libplacebo "
                    "to read its colors, so the converted video shows wrong colors."
                ),
            )
        return HdrPlan(
            toneMap=True,
            sourceHdrType="HLG" if base == "HLG" else "HDR10",
            reason="This screen can't show Dolby Vision, so the video is converted to standard dynamic range.",
        )
    return HdrPlan()


def videoBitrateFor(codec: str, outputHeight: int) -> int:
    """A conversion bitrate in bits per second for a codec at an output height."""
    bitrate = LOWEST_H264_BITRATE
    for height, rate in H264_BITRATE_BY_HEIGHT:
        if outputHeight >= height * 0.9:
            bitrate = rate
            break
    if codec in EFFICIENT_TARGETS:
        bitrate = int(bitrate * EFFICIENT_CODEC_SHARE)
    return bitrate


def heightLabel(height: int) -> str:
    return "4K" if height >= 2000 else f"{height}p"


def planAudioConversion(source: Dict[str, Any], caps: DeviceCapabilities) -> Dict[str, Any]:
    """
    Target of an audio conversion. A lossless source becomes FLAC when the device takes
    converted FLAC, and anything else AAC. Channels stay up to what the output device takes.
    """
    codec = normalizeAudioCodec(source.get("codec"))
    channels = int(source.get("channels") or 2)
    deviceChannels = max(1, caps.maxAudioChannels or 2)
    profile = (source.get("profile") or "").lower()
    lossless = codec in LOSSLESS_AUDIO_CODECS or (codec == "dts" and "ma" in profile.split())
    if lossless and caps.takesConvertedFlac:
        return {"codec": "flac", "channels": min(channels, deviceChannels, 8), "bitrate": None}
    outputChannels = min(channels, deviceChannels, AAC_MAX_CHANNELS)
    if outputChannels > 2 and outputChannels < 6:
        outputChannels = 2
    bitrate = min(AAC_MAX_BITRATE, max(2, outputChannels) * AAC_BITRATE_PER_CHANNEL + 64000)
    return {"codec": "aac", "channels": outputChannels, "bitrate": bitrate}


def describeAudioTarget(target: Dict[str, Any]) -> str:
    if target["codec"] == "flac":
        return "FLAC"
    channels = target["channels"]
    layout = "stereo" if channels == 2 else "mono" if channels == 1 else f"{channels - 1}.1 surround"
    return f"AAC {layout}"


def decideTrack(
    row: Dict[str, Any],
    audio: Optional[Dict[str, Any]],
    caps: DeviceCapabilities,
    canTranscode: bool,
) -> PlaybackDecision:
    """A music track plays directly when the audio element takes its codec, otherwise its audio is converted."""
    codec = normalizeAudioCodec((audio or {}).get("codec") or row.get("audio_codec"))
    extension = fileExtension(row.get("file_path"))
    containerCodecs = AUDIO_FILE_CONTAINERS.get(extension, set())
    playable = caps.playsAudio(codec, (audio or {}).get("channels"))
    if playable and codec in containerCodecs:
        return PlaybackDecision(
            method=METHOD_DIRECT,
            streamType=STREAM_FILE,
            reasons=["This device plays the file as it is."],
            audioAction="copy" if audio else None,
            audioCodec=codec,
            audioChannels=(audio or {}).get("channels"),
        )
    if audio is None:
        raise PlaybackRefused(404, "This file has no audio track to play.")
    if playable:
        reason = f"This device can't open .{extension} files, so the audio is converted"
    else:
        reason = f"This device can't play {label(codec)} audio, so the audio is converted"
    target = planAudioConversion(audio, caps)
    reason += f" to {describeAudioTarget(target)}."
    if not canTranscode:
        raise PlaybackRefused(403, f"{reason[:-1]}, and your account is not allowed to convert files while playing.")
    if not caps.streamsHls:
        raise PlaybackRefused(415, "This device can't play streamed audio, and this file needs converting.")
    return PlaybackDecision(
        method=METHOD_AUDIO,
        streamType=STREAM_HLS,
        reasons=[reason],
        audioAction="convert",
        audioCodec=target["codec"],
        audioChannels=target["channels"],
        audioBitrate=target["bitrate"],
    )


# Bitrate of listen mode's AAC stereo, which keeps speech and music clear on a phone.
LISTEN_AUDIO_BITRATE = 128000
# A copied track above this bitrate is converted in listen mode, to save data.
LISTEN_COPY_MAX_BITRATE = 256000


def decideListen(audio: Optional[Dict[str, Any]], caps: DeviceCapabilities, canTranscode: bool) -> PlaybackDecision:
    """
    Listen mode streams only the audio of a movie or episode. A track the device plays and
    fragmented MP4 carries is copied when its bitrate stays at or under LISTEN_COPY_MAX_BITRATE,
    anything else becomes AAC stereo at LISTEN_AUDIO_BITRATE.
    """
    if audio is None:
        raise PlaybackRefused(404, "This file has no audio track to play.")
    if not caps.streamsHls:
        raise PlaybackRefused(415, "This device can't play streamed audio, which listen mode needs.")
    codec = normalizeAudioCodec(audio.get("codec"))
    bitrate = audio.get("bitRate")
    channels = int(audio.get("channels") or 2)
    copyable = codec in caps.audioCodecs and codec in FMP4_AUDIO_CODECS and channels <= 2
    if copyable and bitrate and int(bitrate) <= LISTEN_COPY_MAX_BITRATE:
        return PlaybackDecision(
            method=METHOD_AUDIO,
            streamType=STREAM_HLS,
            reasons=["Listen mode plays the audio only, as it is stored."],
            audioAction="copy",
            audioCodec=codec,
            audioChannels=audio.get("channels"),
        )
    reason = f"Listen mode plays the audio only, converted from {label(codec)} to AAC stereo to save data."
    if not canTranscode:
        raise PlaybackRefused(403, f"{reason[:-1]}, and your account is not allowed to convert files while playing.")
    return PlaybackDecision(
        method=METHOD_AUDIO,
        streamType=STREAM_HLS,
        reasons=[reason],
        audioAction="convert",
        audioCodec="aac",
        audioChannels=2,
        audioBitrate=LISTEN_AUDIO_BITRATE,
    )


def chooseTargetCodec(caps: DeviceCapabilities, hardwareEncodes: Iterable[str], keepHdr: bool) -> Optional[str]:
    """
    The conversion codec. AV1 or HEVC when the device decodes it and the GPU encodes it,
    H.264 otherwise. None when the source's HDR must be kept but only H.264 is possible.
    """
    encodable = set(hardwareEncodes or ())
    for codec in EFFICIENT_TARGETS:
        if codec in caps.videoCodecs and codec in encodable:
            return codec
    if keepHdr:
        return None
    return "h264"


def decidePlayback(
    row: Dict[str, Any],
    audio: Optional[Dict[str, Any]],
    subtitle: Optional[Dict[str, Any]],
    caps: DeviceCapabilities,
    *,
    maxHeight: Optional[int] = None,
    maxBitrate: Optional[int] = None,
    canTranscode: bool = True,
    hardwareEncodes: Iterable[str] = (),
    toneMapAvailable: bool = True,
    isTrack: bool = False,
    hdrMode: str = HDR_MODE_AUTO,
    toneMapMethod: Optional[str] = None,
    dolbyVisionReshape: bool = False,
    dolbyVisionMaxHeight: Optional[int] = None,
    contentFactor: Optional[float] = None,
    serverAudio: Optional[Any] = None,
) -> PlaybackDecision:
    """
    The playback method for a probed file. audio and subtitle are the chosen stream entries
    of the row, or None. maxHeight and maxBitrate are the quality limits in force.
    hardwareEncodes names the codecs the GPU encodes. hdrMode is the profile's HDR mode and
    toneMapMethod its tone mapping curve, None for the host's default. dolbyVisionReshape
    tells whether the server can apply Dolby Vision RPUs and dolbyVisionMaxHeight the
    largest picture it applies them to while playing. contentFactor is the title's measured
    bitrate need, see app.services.night_prep.measure, which scales the bitrate of a conversion.
    serverAudio is an AudioPlan of app.services.playback.server_audio. With it the chosen audio
    track is always converted to Dolby Digital through the plan's filter chain, and the video is
    copied whenever nothing else needs it converted.
    Raises PlaybackRefused when the file cannot be played for this user on this device.
    """
    streams = row.get("streams") or []
    video = mainVideo(streams)
    if isTrack or video is None:
        return decideTrack(row, audio, caps, canTranscode)

    reasons: List[str] = []
    videoCodec = normalizeVideoCodec(video.get("codec"))
    width, height = video.get("width"), video.get("height")
    sourceNominal = nominalHeight(width, height)
    tenBit = isTenBitPixFmt(video.get("pixFmt"))
    container = CONTAINER_BY_EXTENSION.get(fileExtension(row.get("file_path")))
    containerLabel = (fileExtension(row.get("file_path")) or "this").upper()

    hdr = planHdr(
        row.get("hdr_type"),
        row.get("dv_profile"),
        row.get("dv_bl_compat_id"),
        caps.withHdrMode(hdrMode),
        dolbyVisionReshape,
    )
    if hdrMode == HDR_MODE_ALWAYS_SDR and hdr.toneMap:
        hdr.reason = "This profile plays HDR video in standard dynamic range, so the video is converted."
    toneMapReason = hdr.reason if hdr.toneMap or hdr.dolbyVisionReshape else None
    if hdr.toneMap and not toneMapAvailable:
        hdr = HdrPlan(sourceHdrType=hdr.sourceHdrType, dolbyVisionReshape=hdr.dolbyVisionReshape)
        toneMapReason = None
        reasons.append("The server has no tone mapping filter, so colors look washed out on this screen.")

    videoReasons: List[str] = []
    if videoCodec not in caps.videoCodecs:
        videoReasons.append(f"This device can't play {label(videoCodec)} video")
    elif videoCodec == "h264" and tenBit:
        videoReasons.append("This device can't play 10-bit H.264 video")
    capReasons: List[str] = []
    if maxHeight and sourceNominal > maxHeight:
        capReasons.append(
            f"The {heightLabel(maxHeight)} quality limit is below this {heightLabel(sourceNominal)} video"
        )
    sourceBitrate = row.get("bit_rate") or video.get("bitRate")
    if maxBitrate and sourceBitrate and sourceBitrate > maxBitrate:
        capReasons.append(
            f"The {maxBitrate / 1_000_000:.1f} Mbps quality limit is below this {sourceBitrate / 1_000_000:.1f} Mbps file"
        )
    burn = isImageSubtitle(subtitle)

    audioCodec = normalizeAudioCodec((audio or {}).get("codec"))
    audioPlayable = audio is None or (caps.playsAudio(audioCodec, audio.get("channels")) and audioCodec != "pcm")
    audioCopyable = audio is None or (audioPlayable and audioCodec in FMP4_AUDIO_CODECS)
    firstAudio = audioStreams(streams)[:1]
    chosenIsFirst = audio is None or not firstAudio or firstAudio[0].get("index") == audio.get("index")

    convertVideo = bool(videoReasons or capReasons or burn or hdr.toneMap or hdr.dolbyVisionReshape)
    forceAudio = serverAudio is not None and audio is not None
    directPossible = not hdr.stripDolbyVision and container in caps.containers and audioPlayable
    if not convertVideo and directPossible and not forceAudio:
        if chosenIsFirst:
            return PlaybackDecision(
                method=METHOD_DIRECT,
                streamType=STREAM_FILE,
                reasons=reasons + ["This device plays the file as it is."],
                videoAction="copy",
                videoCodec=videoCodec,
                keepDolbyVision=(row.get("hdr_type") or "").upper() == "DV",
                audioAction="copy" if audio else None,
                audioCodec=audioCodec,
                audioChannels=(audio or {}).get("channels"),
            )

    if not convertVideo and videoCodec not in FMP4_VIDEO_CODECS:
        videoReasons.append(f"{label(videoCodec)} video can't be repackaged for streaming")
        convertVideo = True

    if not caps.streamsHls:
        raise PlaybackRefused(415, "This device can't play streamed video, and this file can't be played as it is.")

    decision = PlaybackDecision(method=METHOD_REMUX, streamType=STREAM_HLS, reasons=reasons)
    decision.stripDolbyVision = hdr.stripDolbyVision
    decision.keepDolbyVision = (row.get("hdr_type") or "").upper() == "DV" and not hdr.stripDolbyVision

    if convertVideo:
        decision.method = METHOD_TRANSCODE
        decision.videoAction = "convert"
        keepHdr = (row.get("hdr_type") or "SDR").upper() not in ("SDR", "") and not hdr.toneMap
        target = chooseTargetCodec(caps, hardwareEncodes, keepHdr)
        toneMap = hdr.toneMap
        if target is None:
            target = "h264"
            if toneMapAvailable:
                toneMap = True
                toneMapReason = (
                    "This server can only produce H.264 here, which has no HDR, "
                    "so the video is converted to standard dynamic range."
                )
        decision.videoCodec = target
        decision.toneMap = toneMap
        decision.toneMapSource = hdr.sourceHdrType if toneMap else None
        decision.dolbyVisionReshape = hdr.dolbyVisionReshape
        decision.toneMapMethod = toneMapMethod if toneMap else None
        decision.stripDolbyVision = False
        decision.keepDolbyVision = False
        decision.burnSubtitle = burn
        limits = [value for value in (maxHeight, caps.maxHeight) if value]
        reshapeLimited = bool(
            hdr.dolbyVisionReshape
            and dolbyVisionMaxHeight
            and sourceNominal > dolbyVisionMaxHeight
            and not any(value <= dolbyVisionMaxHeight for value in limits)
        )
        if reshapeLimited:
            limits.append(dolbyVisionMaxHeight)
            reasons.append(
                "This server applies Dolby Vision on a software Vulkan device, which keeps up with playback up to "
                f"{heightLabel(dolbyVisionMaxHeight)}, so the video is converted at {heightLabel(dolbyVisionMaxHeight)}."
            )
        outputNominal = sourceNominal
        if limits and sourceNominal and sourceNominal > min(limits):
            outputNominal = min(limits)
            scaled = int(round((height or outputNominal) * outputNominal / sourceNominal / 2)) * 2
            decision.targetHeight = max(2, scaled)
        bitrate = videoBitrateFor(target, outputNominal or 1080)
        if contentFactor and contentFactor > 0:
            bitrate = max(MIN_VIDEO_BITRATE, int(bitrate * contentFactor))
        if sourceBitrate and outputNominal == sourceNominal:
            bitrate = min(bitrate, max(MIN_VIDEO_BITRATE, int(sourceBitrate)))
        decision.targetBitrate = bitrate

        for text in videoReasons:
            reasons.append(f"{text}, so the video is converted to {label(target)}.")
        for text in capReasons:
            reasons.append(f"{text}, so the video is converted.")
        if toneMapReason:
            reasons.append(toneMapReason)
        if burn:
            reasons.append("Image subtitles are drawn into the picture, so the video is converted.")
    else:
        decision.videoAction = "copy"
        decision.videoCodec = videoCodec
        if hdr.reason and hdr.stripDolbyVision:
            reasons.append(hdr.reason)
        if container not in caps.containers:
            reasons.append(
                f"This device can't open {containerLabel} files, so the video is repackaged without converting it."
            )
        elif not chosenIsFirst:
            reasons.append(
                "Only the first audio track of a file plays as it is, so the stream is repackaged with the chosen track."
            )

    if audio is None:
        decision.audioAction = None
    elif forceAudio:
        decision.audioAction = "convert"
        decision.audioCodec = server_audio.OUTPUT_CODEC
        decision.audioChannels = serverAudio.channels
        decision.audioBitrate = server_audio.OUTPUT_BITRATE
        decision.audioFilter = serverAudio.filter
        layout = server_audio.describeChannels(serverAudio.channels)
        if serverAudio.processed:
            reasons.append(f"The audio settings are applied on the server, in Dolby Digital {layout}.")
        else:
            reasons.append(f"The audio is converted to Dolby Digital {layout} for surround sound over ARC.")
        if decision.method == METHOD_REMUX:
            decision.method = METHOD_AUDIO
    elif audioCopyable:
        decision.audioAction = "copy"
        decision.audioCodec = audioCodec
        decision.audioChannels = audio.get("channels")
    else:
        target = planAudioConversion(audio, caps)
        decision.audioAction = "convert"
        decision.audioCodec = target["codec"]
        decision.audioChannels = target["channels"]
        decision.audioBitrate = target["bitrate"]
        if audioPlayable:
            reasons.append(
                f"{label(audioCodec)} audio can't be streamed as it is, so it is converted to {describeAudioTarget(target)}."
            )
        else:
            reasons.append(
                f"This device can't play {label(audioCodec)} audio, so the audio is converted to {describeAudioTarget(target)}."
            )
        if decision.method == METHOD_REMUX:
            decision.method = METHOD_AUDIO

    if maxBitrate and decision.method == METHOD_TRANSCODE:
        audioShare = decision.audioBitrate or (audio or {}).get("bitRate") or 0
        decision.targetBitrate = max(MIN_VIDEO_BITRATE, min(decision.targetBitrate, maxBitrate - audioShare))

    if not canTranscode:
        raise PlaybackRefused(
            403,
            "This file can't be played as it is on this device, and your account is not allowed "
            "to convert files while playing. " + (reasons[-1] if reasons else ""),
        )
    if not reasons:
        reasons.append("The file is repackaged for streaming without converting it.")
    return decision
