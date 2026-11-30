"""
Release name vocabulary and the one parser every part of Kinora reads titles with.

Each quality field has a single table here. The values the parser returns are the same
values profiles store and the profile editor offers, so a release, a profile and the
options shown in the UI always use the same words. Quality words are read from the tag
area of a name, which starts where the media title ends, so a title such as Mr Hollands
Opus or Adventure Time never names an audio codec or a Dolby Vision release.
"""

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

_START = r"(?<![A-Z0-9])"
_END = r"(?![A-Z0-9])"


def _word(pattern: str) -> re.Pattern:
    """A pattern that matches only as a whole word inside an upper case title."""
    return re.compile(_START + "(?:" + pattern + ")" + _END)


# Resolutions, best first. Each row holds the value profiles store, the other words release
# names use for it, the lowest 16:9 equivalent height a measured video needs to earn it, and
# the pattern that reads it from a name. The lowest heights sit below the nominal height so
# encoder crops, such as 3832 wide instead of 3840, keep their label.
RESOLUTION_LADDER: Tuple[Tuple[str, Tuple[str, ...], int, re.Pattern], ...] = (
    ("4320p", ("8K",), 4000, re.compile(_START + r"(?:4320P|8K" + _END + r")")),
    ("2160p", ("4K", "UHD"), 2000, re.compile(_START + r"(?:2160P|4K" + _END + r"|UHD)")),
    ("1080p", (), 1000, re.compile(_START + r"1080[PI]")),
    ("720p", (), 700, re.compile(_START + r"720P")),
    ("576p", (), 560, re.compile(_START + r"576[PI]")),
    ("480p", (), 460, re.compile(_START + r"480[PI]")),
    ("360p", (), 340, re.compile(_START + r"360P")),
    ("240p", (), 220, re.compile(_START + r"240P")),
)
RESOLUTIONS: Tuple[Tuple[str, re.Pattern], ...] = tuple((value, pattern) for value, _, _, pattern in RESOLUTION_LADDER)
RESOLUTION_VALUES = tuple(value for value, _ in RESOLUTIONS)
# Every word a release name can use for each resolution, the stored value first.
RESOLUTION_WORDS: Dict[str, Tuple[str, ...]] = {value: (value, *aliases) for value, aliases, _, _ in RESOLUTION_LADDER}
RESOLUTION_MIN_HEIGHTS: Tuple[Tuple[str, int], ...] = tuple(
    (value, minHeight) for value, _, minHeight, _ in RESOLUTION_LADDER
)


def resolutionHeight(value: str) -> int:
    """The nominal frame height of a resolution value, such as 1080 for 1080p."""
    return int(value[:-1])


# Theater recordings and screeners, matched as whole words before any other source so
# Movie.2024.CAM.BluRay is a CAM and words such as DTS, SHORTS or CAMERON never count.
_CAM_TOKENS = frozenset({"CAM", "CAMRIP", "HDCAM", "CAMHD"})
_TELESYNC_TOKENS = frozenset({"TS", "HDTS", "TELESYNC", "TSRIP", "PDVD", "PREDVD", "TC", "HDTC", "TELECINE"})
_SCREENER_TOKENS = frozenset({"DVDSCR", "SCREENER", "SCR", "BDSCR", "WEBSCR"})

# Sources after the theater check, in the order they are tried, with the label file names use.
SOURCES: Tuple[Tuple[str, re.Pattern], ...] = (
    ("REMUX", re.compile(r"REMUX")),
    ("BLURAY", re.compile(_START + r"(?:BLU-?RAY|BD-?RIP|BR-?RIP|BD25|BD50)")),
    ("WEB-DL", re.compile(_START + r"WEB[-. ]?DL")),
    ("WEBRIP", re.compile(_START + r"WEB[-. ]?RIP")),
    ("DVDSCR", re.compile(_START + r"(?:DVD-SCR|DVDSCREENER)")),
    ("DVD", re.compile(_START + r"DVD[-. ]?RIP")),
    ("HDTV", re.compile(_START + r"HDTV")),
    ("SDTV", re.compile(_START + r"SDTV")),
    ("DVD", re.compile(_START + r"DVD")),
    # Scene releases name web downloads with WEB alone.
    ("WEB-DL", _word(r"WEB")),
)
SOURCE_VALUES = ("REMUX", "BLURAY", "WEB-DL", "WEBRIP", "DVD", "HDTV", "SDTV", "DVDSCR", "SCREENER", "TELESYNC", "CAM")
SOURCE_LABELS = {"BLURAY": "BluRay", "WEBRIP": "WEBRip"}

# Video codecs in the order they are tried. Several words name one codec family, and a
# profile listing any word of a family accepts every word of it.
VIDEO_CODECS: Tuple[Tuple[str, re.Pattern], ...] = (
    ("AV1", _word(r"AV1")),
    ("HEVC", re.compile(_START + r"HEVC")),
    ("x265", re.compile(_START + r"X265")),
    ("H265", re.compile(_START + r"H\.?265")),
    ("H264", re.compile(_START + r"H\.?264")),
    ("x264", re.compile(_START + r"X264")),
    ("H264", _word(r"AVC")),
    ("XVID", _word(r"XVID|DIVX")),
    ("VP9", _word(r"VP9")),
    ("VC1", _word(r"VC-?1")),
    ("MPEG2", _word(r"MPEG-?2")),
)
CODEC_FAMILIES = {
    "AV1": "av1",
    "HEVC": "hevc",
    "x265": "hevc",
    "H265": "hevc",
    "H264": "h264",
    "x264": "h264",
    "XVID": "xvid",
    "VP9": "vp9",
    "VC1": "vc1",
    "MPEG2": "mpeg2",
}
CODEC_VALUES = tuple(CODEC_FAMILIES)

# Audio codecs in the order they are tried.
AUDIO_CODECS: Tuple[Tuple[str, re.Pattern], ...] = (
    ("FLAC", re.compile(_START + r"FLAC")),
    ("TrueHD", re.compile(_START + r"TRUE[-. ]?HD")),
    ("Dolby Atmos", re.compile(_START + r"ATMOS")),
    ("DTS-HD MA", re.compile(_START + r"DTS[-. ]?HD[-. ]?MA")),
    ("DTS", re.compile(_START + r"DTS")),
    ("EAC3", re.compile(_START + r"(?:E-?AC-?3|DDPA?|DD\+|DOLBY[ .]DIGITAL[ .]PLUS)(?![A-Z])")),
    ("AC3", re.compile(_START + r"(?:AC-?3|DD|DOLBY[ .]DIGITAL)(?![A-Z+])")),
    ("AAC", re.compile(_START + r"AAC")),
    ("Opus", _word(r"OPUS")),
    ("PCM", re.compile(_START + r"L?PCM(?![A-Z])")),
    ("MP3", re.compile(_START + r"MP3")),
)
AUDIO_VALUES = ("FLAC", "PCM", "TrueHD", "Dolby Atmos", "DTS-HD MA", "DTS", "EAC3", "AC3", "AAC", "Opus", "MP3")

# Audio layouts. A layout number counts when it follows a codec or a separator, so
# version numbers such as v1.0 and season numbers such as S07 1080p never match.
_LAYOUT = re.compile(r"(?<![0-9V])([1257])[. ]([01])(?![0-9])")
_LAYOUT_WORDS = {("7", "1"): "7.1", ("5", "1"): "5.1", ("2", "0"): "2.0", ("1", "0"): "Mono"}
CHANNEL_VALUES = ("Atmos", "7.1", "5.1", "2.0", "Mono")

# HDR formats. A release naming Dolby Vision and HDR10 carries an HDR10 base layer.
_DOLBY_VISION = _word(r"DV|DOVI|DOLBY[ .-]?VISION")
_HDR10_PLUS = re.compile(_START + r"HDR10(?:\+|PLUS)")
_HDR = _word(r"HDR(?:10)?")
_HLG = _word(r"HLG")
_SDR = _word(r"SDR")
HDR_VALUES = ("DV HDR", "Dolby Vision", "HDR10+", "HDR10", "HLG", "SDR")

# Special editions in the order they are tried.
EDITIONS: Tuple[Tuple[str, re.Pattern], ...] = (
    ("IMAX", _word(r"IMAX")),
    ("Remastered", _word(r"REMASTERED")),
    ("Director's Cut", _word(r"DIRECTOR'?S[ .]CUT")),
    ("Unrated", _word(r"UNRATED")),
    ("Extended", _word(r"EXTENDED")),
    ("Theatrical", _word(r"THEATRICAL")),
)
EDITION_VALUES = tuple(value for value, _ in EDITIONS)

_PROPER = _word(r"PROPER")
_REPACK = _word(r"REPACK|RERIP")

# Quality markers that end the media title in a release name.
TITLE_END_TOKENS = frozenset(
    {"4K", "8K", "UHD", "BLURAY", "BLU", "BDRIP", "BRRIP", "BDREMUX", "REMUX", "WEB", "WEBDL", "WEBRIP", "HDRIP"}
    | {"HDTV", "SDTV", "PDTV", "DVDRIP", "DVD", "DVDSCR", "HDCAM", "CAM", "TELESYNC"}
    | {"X264", "X265", "H264", "H265", "HEVC", "AV1", "XVID", "AVC"}
)

# Hierarchy scores, higher is better. Profiles rank by list position first, and these break
# ties between values a profile lists together.
RESOLUTION_SCORES = {
    "240p": 10,
    "360p": 20,
    "480p": 30,
    "576p": 35,
    "720p": 50,
    "1080p": 75,
    "2160p": 100,
    "4320p": 125,
}
SOURCE_SCORES = {
    "CAM": 5,
    "TELESYNC": 10,
    "SCREENER": 20,
    "DVDSCR": 22,
    "SDTV": 28,
    "HDTV": 40,
    "DVD": 45,
    "WEBRIP": 60,
    "WEB-DL": 70,
    "BLURAY": 90,
    "REMUX": 95,
}
CODEC_SCORES = {
    "XVID": 10,
    "MPEG2": 20,
    "VC1": 25,
    "H264": 50,
    "x264": 55,
    "VP9": 60,
    "H265": 75,
    "x265": 80,
    "HEVC": 80,
    "AV1": 100,
}
AUDIO_SCORES = {
    "MP3": 10,
    "AAC": 20,
    "Opus": 30,
    "AC3": 40,
    "EAC3": 50,
    "DTS": 60,
    "DTS-HD MA": 75,
    "TrueHD": 85,
    "Dolby Atmos": 90,
    "FLAC": 98,
    "PCM": 100,
}
# DV HDR ranks first because its HDR10 layer keeps colors right on screens and players
# without Dolby Vision, where a Dolby Vision only file shows a green and purple tint.
HDR_SCORES = {"SDR": 0, "HLG": 40, "HDR10": 50, "HDR10+": 70, "Dolby Vision": 85, "DV HDR": 100}
EDITION_SCORES = {
    "Theatrical": 0,
    "Unrated": 10,
    "Extended": 15,
    "Remastered": 20,
    "Director's Cut": 25,
    "IMAX": 30,
}


def theaterSource(title: Optional[str]) -> Optional[str]:
    """CAM, TELESYNC, DVDSCR or SCREENER when the title marks a theater recording or screener."""
    tokens = set(re.split(r"[^A-Z0-9]+", (title or "").upper()))
    if tokens & _CAM_TOKENS:
        return "CAM"
    if tokens & _TELESYNC_TOKENS:
        return "TELESYNC"
    if tokens & _SCREENER_TOKENS:
        return "DVDSCR" if "DVDSCR" in tokens else "SCREENER"
    return None


def _first(table: Iterable[Tuple[str, re.Pattern]], text: str) -> Optional[str]:
    return next((value for value, pattern in table if pattern.search(text)), None)


def _channels(text: str) -> Optional[str]:
    if "ATMOS" in text:
        return "Atmos"
    for match in _LAYOUT.finditer(text):
        word = _LAYOUT_WORDS.get(match.groups())
        if word:
            return word
    if _word(r"STEREO").search(text):
        return "2.0"
    if _word(r"MONO").search(text):
        return "Mono"
    return None


def _hdr(text: str) -> Optional[str]:
    dolbyVision = bool(_DOLBY_VISION.search(text))
    hdr10Plus = bool(_HDR10_PLUS.search(text))
    hdr = hdr10Plus or bool(_HDR.search(text))
    if dolbyVision:
        return "DV HDR" if hdr else "Dolby Vision"
    if hdr10Plus:
        return "HDR10+"
    if hdr:
        return "HDR10"
    if _HLG.search(text):
        return "HLG"
    if _SDR.search(text):
        return "SDR"
    return None


_leadingGroup = re.compile(r"^\s*\[([^\]]+)\]")
_trailingDashGroup = re.compile(r"-([A-Za-z0-9]+)$")
# Quality tags written with a dash, such as WEB-DL or Blu-Ray, whose second half is never a group.
_DASHED_TAG = re.compile(r"(?:WEB|BLU|DVD|BD|BR|HD|TRUE)-(?:DL|RIP|RAY|SCR|HD|TV)$", re.IGNORECASE)
_trailingBracketGroup = re.compile(r"\[([A-Za-z0-9]+)\]$")
_checksum = re.compile(r"^[0-9A-Fa-f]{8}$")
_siteTag = re.compile(r"\.|WWW|\s", re.IGNORECASE)


def releaseGroup(title: str) -> Optional[str]:
    """
    The release group of a name. Anime names lead with it, as in [SubsPlease] Show - 01,
    and scene names end with it, as in Movie.2020.1080p.WEB-DL-GROUP. A trailing eight
    character checksum such as [ABCD1234] and a leading site tag such as [ www.site.com ]
    are never taken as a group.
    """
    name = (title or "").strip()
    for extension in (".mkv", ".mp4", ".avi"):
        if name.lower().endswith(extension):
            name = name[: -len(extension)]
    leading = _leadingGroup.match(name)
    if leading and not _siteTag.search(leading.group(1).strip()):
        return leading.group(1).strip()
    dash = _trailingDashGroup.search(name)
    if dash and not _DASHED_TAG.search(name):
        return dash.group(1)
    bracket = _trailingBracketGroup.search(name)
    if bracket and not _checksum.match(bracket.group(1)):
        return bracket.group(1)
    return None


def parseVideoTitle(title: str) -> Dict[str, Any]:
    """
    Read every quality field from a video release name. Fields the name does not carry
    are None.
    """
    from app.services.release_language import tagAreaText

    text = tagAreaText(title)
    source = theaterSource(text) or _first(SOURCES, text)
    return {
        "quality": _first(RESOLUTIONS, text),
        "codec": _first(VIDEO_CODECS, text),
        "source": source,
        "audio": _first(AUDIO_CODECS, text),
        "audio_channels": _channels(text),
        "hdr": _hdr(text),
        "edition": _first(EDITIONS, text),
        "release_group": releaseGroup(title),
    }


def isProper(title: str) -> bool:
    from app.services.release_language import tagAreaText

    return bool(_PROPER.search(tagAreaText(title)))


def isRepack(title: str) -> bool:
    from app.services.release_language import tagAreaText

    return bool(_REPACK.search(tagAreaText(title)))


def sourceLabel(source: Optional[str]) -> str:
    """The spelling file names use for a source, such as BluRay for BLURAY."""
    return SOURCE_LABELS.get(source or "", source or "")


# Profile values a release value also satisfies. A Dolby Vision release with an HDR10 base
# layer plays as HDR10 where Dolby Vision is not supported.
_HDR_SATISFIES = {"DV HDR": ("DV HDR", "Dolby Vision", "HDR10")}


def _matches(field: str, releaseValue: str, profileValue: str) -> bool:
    if field == "codec":
        family = CODEC_FAMILIES.get(releaseValue)
        return family is not None and CODEC_FAMILIES.get(profileValue) == family
    if field == "hdr":
        return profileValue in _HDR_SATISFIES.get(releaseValue, (releaseValue,))
    return releaseValue == profileValue


def profilePosition(field: str, releaseValue: Optional[str], profileValues: Optional[List[str]]) -> Optional[int]:
    """
    Where a release value sits in a profile's ordered list for a field, or None when the
    list does not accept it. Codec words of one family accept each other, so a profile
    listing x265 accepts HEVC.
    """
    if not releaseValue or not profileValues:
        return None
    return next((i for i, value in enumerate(profileValues) if _matches(field, releaseValue, value)), None)


# ffprobe codec names mapped to the codec words above.
FFPROBE_VIDEO_CODECS = {
    "hevc": "HEVC",
    "h265": "HEVC",
    "h264": "H264",
    "avc": "H264",
    "av1": "AV1",
    "vp9": "VP9",
    "mpeg4": "XVID",
    "mpeg2video": "MPEG2",
    "vc1": "VC1",
}
FFPROBE_AUDIO_CODECS = {
    "aac": "AAC",
    "ac3": "AC3",
    "eac3": "EAC3",
    "dts": "DTS",
    "truehd": "TrueHD",
    "flac": "FLAC",
    "opus": "Opus",
    "mp3": "MP3",
    "vorbis": "Vorbis",
    "mp2": "MP2",
    "pcm": "PCM",
}


def videoCodecWord(ffprobeName: Optional[str]) -> str:
    """The codec word for a measured video codec, or the measured name when it has none."""
    name = (ffprobeName or "").lower()
    return FFPROBE_VIDEO_CODECS.get(name, ffprobeName or "")


def audioCodecWord(ffprobeName: Optional[str]) -> str:
    """The codec word for a measured audio codec, such as EAC3 for eac3 or PCM for pcm_s24le."""
    name = (ffprobeName or "").lower()
    if name.startswith("pcm_"):
        name = "pcm"
    return FFPROBE_AUDIO_CODECS.get(name, ffprobeName or "")


def channelWord(channels: Optional[int]) -> Optional[str]:
    """
    The profile layout word a channel count meets, such as 5.1 for six or seven channels.
    Profiles offer 7.1, 5.1, 2.0 and Mono, so other counts round down to one of them.
    """
    for count, word in ((8, "7.1"), (6, "5.1"), (2, "2.0"), (1, "Mono")):
        if channels and channels >= count:
            return word
    return None


def channelLayout(channels: Optional[int]) -> str:
    """The exact layout of a channel count for file names, such as 6.1 for seven channels."""
    if not channels:
        return ""
    return {1: "Mono", 2: "2.0", 3: "2.1", 6: "5.1", 7: "6.1", 8: "7.1"}.get(channels, f"{channels}.0")


# Values a profile can choose, in the order the editor shows them.
PROFILE_OPTIONS = {
    "resolutions": list(RESOLUTION_VALUES),
    "sources": list(SOURCE_VALUES),
    "codecs": ["AV1", "HEVC", "x265", "H265", "x264", "H264", "VP9", "VC1", "MPEG2", "XVID"],
    "audio_codecs": list(AUDIO_VALUES),
    "audio_channels": list(CHANNEL_VALUES),
    "hdr_formats": list(HDR_VALUES),
    "editions": list(EDITION_VALUES),
}


# Lossless music formats, and the lossy ones a music release name can carry, in the order
# they are tried. FLAC and ALAC come before DSD so a PCM rip of an SACD titled "SACD FLAC"
# reads as FLAC.
MUSIC_FORMATS: Tuple[Tuple[str, re.Pattern], ...] = (
    ("FLAC", _word(r"FLAC")),
    ("ALAC", _word(r"ALAC")),
    ("WAV", _word(r"WAV")),
    ("APE", _word(r"APE")),
    ("DSD", re.compile(_START + r"(?:DSD|DSF|DFF|SACD)")),
    ("MP3", re.compile(_START + r"MP3")),
    ("AAC", _word(r"AAC")),
    ("OGG", _word(r"OGG|VORBIS")),
    ("OPUS", _word(r"OPUS")),
    ("WMA", _word(r"WMA")),
)
# Upper case format and codec names of one-bit DSD audio, from release names and from ffprobe.
DSD_MUSIC_FORMATS = frozenset({"DSD", "DSF", "DFF", "DSDIFF"})
# Upper case format and codec names of lossless audio, from release names and from ffprobe.
# ffprobe names PCM by sample layout, such as pcm_s24le, so PCM is matched by prefix.
LOSSLESS_MUSIC_FORMATS = frozenset(
    {"FLAC", "ALAC", "WAV", "APE", "WAVPACK", "WV", "TAK", "TTA", "TRUEHD", "MLP"} | DSD_MUSIC_FORMATS
)


def isLosslessMusicFormat(name: Optional[str]) -> bool:
    """Whether a format or codec name, from a release name or ffprobe, is lossless audio."""
    upper = (name or "").upper()
    return upper in LOSSLESS_MUSIC_FORMATS or upper.startswith("PCM") or upper.startswith("DSD")


def isDsdMusicFormat(name: Optional[str]) -> bool:
    """Whether a format or codec name is DSD audio. ffprobe names DSD streams such as dsd_lsbf."""
    upper = (name or "").upper()
    return upper in DSD_MUSIC_FORMATS or upper.startswith("DSD")


def musicFormat(title: str) -> Optional[str]:
    """The audio format a music release name carries, such as FLAC or MP3."""
    return _first(MUSIC_FORMATS, (title or "").upper())
