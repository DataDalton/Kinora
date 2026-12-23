"""
GPU detection and ffmpeg video arguments shared by streaming and batch conversion.

detectHardware finds the GPU the container can use and proves every encoder, decoder and
filter with a one-frame test run, so HardwareInfo lists only what works. buildVideoArgs
turns a HardwareInfo and a source description into ffmpeg arguments that keep frames on
the GPU from decode through scaling and tone mapping to the encoder, and fall back to the
CPU for any step the GPU cannot do. The detection tests run the same pipelines
buildPipeline produces, so a filter that passes its test works in a real conversion.

libplacebo is only used for tone mapping on a Vulkan device that is a GPU. A software
Vulkan such as llvmpipe passes the test but tone maps slower than the CPU filters, and it
is all Docker Desktop on Windows offers an NVIDIA container. On the CPU, lut3d tone maps
from a table the zscale+tonemap chain wrote, which looks the same and runs faster. On
NVIDIA the detection also counts how many NVENC encodes the driver runs at once.

Dolby Vision profile 5 has no HDR10 base layer. Its pictures are IPT coded and only look
right once the RPU of each frame is applied, which no FFmpeg filter but libplacebo does.
dolbyVisionFilter names how a host applies it: libplacebo on a GPU Vulkan device, or
libplacebo on a software Vulkan device that only turns the picture into HDR10 with no tone
mapping, which keeps it cheap enough for llvmpipe. The CPU tone mapper takes over from
that HDR10 picture when the screen needs SDR.

Tone mapping methods depend on the filter. toneMapMethods lists the ones a filter offers
and resolveToneMapMethod falls back to the filter's default for anything else.
"""

import asyncio
import hashlib
import logging
import os
import re
import subprocess
import sys
import tempfile
from array import array
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Optional

from app.core.cache import cacheGet, cacheSet

logger = logging.getLogger(__name__)

FFMPEG = "ffmpeg"
CACHE_KEY_PREFIX = "ffmpeg:hardware:"
CACHE_TTL_SECONDS = 24 * 60 * 60
LIST_TIMEOUT_SECONDS = 15
TEST_TIMEOUT_SECONDS = 30
# Test runs at once. GPUs limit concurrent encode sessions, so tests run a few at a time.
TEST_CONCURRENCY = 3

KINDS = ("nvidia", "intel", "amd", "cpu")
TARGET_CODECS = ("h264", "hevc", "av1")
HDR_TYPES = frozenset({"HDR10", "HDR10+", "HLG", "DV"})
# Transfer function zscale reads an HDR source with, by HDR type.
HDR_TRANSFERS = {"HLG": "arib-std-b67"}
PQ_TRANSFER = "smpte2084"

# GPU encoders per target codec, best first.
HARDWARE_ENCODERS = {
    "nvidia": {"h264": ("h264_nvenc",), "hevc": ("hevc_nvenc",), "av1": ("av1_nvenc",)},
    "intel": {
        "h264": ("h264_qsv", "h264_vaapi"),
        "hevc": ("hevc_qsv", "hevc_vaapi"),
        "av1": ("av1_qsv", "av1_vaapi"),
        "vp9": ("vp9_qsv", "vp9_vaapi"),
    },
    "amd": {"h264": ("h264_vaapi",), "hevc": ("hevc_vaapi",), "av1": ("av1_vaapi",), "vp9": ("vp9_vaapi",)},
}
SOFTWARE_ENCODERS = {"h264": ("libx264",), "hevc": ("libx265",), "av1": ("libsvtav1", "libaom-av1")}
# Encoder a test pipeline ends in when the test is about decoding or filtering. It hands
# frames to the null muxer without encoding them.
PASSTHROUGH_ENCODER = "wrapped_avframe"

# Tone mapping candidates per kind, best first. zscale+tonemap is a chain of software
# filters, lut3d applies the same curve from a lookup table made with that chain, and the
# rest are single filters.
# NVIDIA frames cannot be mapped into OpenCL or VAAPI, so on NVIDIA libplacebo takes the
# frames from system memory and runs on the card through Vulkan.
TONE_MAP_PREFERENCE = {
    "nvidia": ("libplacebo", "lut3d", "zscale+tonemap"),
    "intel": ("tonemap_opencl", "tonemap_vaapi", "libplacebo", "lut3d", "zscale+tonemap"),
    "amd": ("libplacebo", "tonemap_opencl", "lut3d", "zscale+tonemap"),
    "cpu": ("lut3d", "zscale+tonemap"),
}
GPU_TONE_MAPS = frozenset({"tonemap_opencl", "tonemap_vaapi", "libplacebo"})
# Tone mapping filters that take VAAPI frames where they are. libplacebo is not one of them.
# Mapping a VAAPI surface into Vulkan needs the Vulkan driver to import multi-plane images
# with DRM format modifiers, and Intel's driver cannot render into such an image, so
# libplacebo reads frames from system memory on VAAPI GPUs as it does on NVIDIA.
VAAPI_TONE_MAPS = frozenset({"tonemap_opencl", "tonemap_vaapi"})
CPU_TONE_MAPS = ("lut3d", "zscale+tonemap")
# Tone mapping curves by filter, the default first. Names follow libplacebo.
TONE_MAP_METHODS = {
    "lut3d": ("hable", "mobius", "reinhard"),
    "zscale+tonemap": ("hable", "mobius", "reinhard"),
    "libplacebo": ("bt.2390", "bt.2446a", "spline", "hable", "mobius", "reinhard"),
    # Upstream tonemap_opencl has no BT.2390 curve, so asking for it fails the whole filter.
    "tonemap_opencl": ("hable", "mobius", "reinhard"),
    "tonemap_vaapi": (),
}
ALL_TONE_MAP_METHODS = ("bt.2390", "bt.2446a", "spline", "hable", "mobius", "reinhard")
TONE_MAP_METHOD_LABELS = {
    "bt.2390": "BT.2390",
    "bt.2446a": "BT.2446 method A",
    "spline": "Spline",
    "hable": "Hable",
    "mobius": "Mobius",
    "reinhard": "Reinhard",
}
# How Dolby Vision reshaping runs, see the module docstring. The software route works on any
# Vulkan device named by HardwareInfo.vulkanDevice and is the one a software device needs.
DOLBY_VISION_GPU = "libplacebo"
DOLBY_VISION_SOFTWARE = "libplacebo-software"
# libplacebo applying the RPU and writing HDR10, without peak detection, dithering or gamut
# mapping, which cost the most on a software Vulkan device and change nothing in this step.
# Profile 5 streams signal the IPT matrix, which swscale and other filters refuse to negotiate.
# The frames are tagged as BT.2020 before any of them, and libplacebo still reads them as IPT
# from the RPU each frame carries.
DOLBY_VISION_TAGS = "setparams=colorspace=bt2020nc"
DOLBY_VISION_TO_HDR10 = (
    "libplacebo=format=yuv420p10le:colorspace=bt2020nc:color_primaries=bt2020:color_trc=smpte2084:range=tv"
    ":peak_detect=0:dithering=-1:gamut_mode=clip:tonemapping=clip:apply_dolbyvision=1"
)
# Filters each tone mapping candidate needs ffmpeg to list. lut3d needs zscale and tonemap
# too, since its table is made with them.
TONE_MAP_FILTERS = {"zscale+tonemap": ("zscale", "tonemap"), "lut3d": ("lut3d", "zscale", "tonemap")}
SOFTWARE_FILTERS = ("scale", "format", "zscale", "tonemap", "lut3d")

# Frame location each kind's GPU works in, and the scaler for that location.
KIND_DOMAINS = {"nvidia": "cuda", "intel": "vaapi", "amd": "vaapi"}
SCALE_FILTERS = {"cuda": "scale_cuda", "vaapi": "scale_vaapi"}
# Options added to every GPU scale of a kind. Intel's default VAAPI scaling mode takes a large
# share of the GPU's video capacity once several streams convert at once, while its fast mode
# gives the same picture, compared against a CPU Lanczos downscale, at a fraction of the cost.
SCALE_OPTIONS = {"intel": ":mode=fast"}
GPU_LOCATIONS = frozenset({"cuda", "vaapi"})

# Source codecs a GPU decode test covers, with the software encoder and pixel format that
# make the sample. HEVC and AV1 samples are 10-bit, the depth HDR sources arrive in.
DECODE_SAMPLES = {
    "h264": ("libx264", "yuv420p"),
    "hevc": ("libx265", "yuv420p10le"),
    "av1": ("libsvtav1", "yuv420p10le"),
    "vp9": ("libvpx-vp9", "yuv420p"),
}
# Codecs a CPU decodes, with the decoder names that ffmpeg -decoders lists for each.
SOFTWARE_DECODERS = {
    "h264": ("h264",),
    "hevc": ("hevc",),
    "av1": ("libdav1d", "av1", "libaom-av1"),
    "vp9": ("vp9", "libvpx-vp9"),
    "vp8": ("vp8",),
    "mpeg2video": ("mpeg2video",),
    "mpeg4": ("mpeg4",),
    "vc1": ("vc1",),
}
# Tags for SDR frames that a GPU tone map wrote. FFmpeg negotiates color spaces between
# filters, and tonemap_opencl, tonemap_vaapi and the hwmap back to VAAPI do not declare the
# BT.709 they produce. Without the tags FFmpeg sees BT.2020 frames meeting an encoder set to
# BT.709 and inserts a software converter, which cannot take GPU frames, so the run fails.
SDR_TONE_MAPPED_TAGS = "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
# Output options that mark a tone mapped stream as SDR BT.709 in the encoded file.
SDR_COLOR_ARGS = ("-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709")
# Output options that mark a Dolby Vision stream reshaped to HDR10.
HDR10_COLOR_ARGS = ("-color_primaries", "bt2020", "-color_trc", "smpte2084", "-colorspace", "bt2020nc")
CODEC_LABELS = {"h264": "H.264", "hevc": "HEVC", "av1": "AV1", "vp9": "VP9"}
# Marks where buildPipeline leaves room for a subtitle overlay. Never reaches ffmpeg.
OVERLAY_POINT = "[subtitle overlay]"
# The overlay filter format for each system memory format the chain gives the picture at OVERLAY_POINT.
OVERLAY_FORMATS = {"format=yuv420p": "yuv420", "format=yuv420p10le": "yuv420p10"}

PCI_VENDORS = {"0x8086": "intel", "0x1002": "amd", "0x10de": "nvidia"}
VENDOR_LABELS = {"intel": "Intel", "amd": "AMD", "nvidia": "NVIDIA"}

SAMPLE_SIZE = "320x240"
SDR_SOURCE = f"testsrc2=size={SAMPLE_SIZE}:rate=1"
HDR_SOURCE = (
    f"testsrc2=size={SAMPLE_SIZE}:rate=1,format=yuv420p10le,"
    "setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc:range=tv"
)
# x265 settings that write HDR10 mastering display and light level metadata like a real HDR10
# release, BT.2020 primaries with a D65 white point mastered between 0.0001 and 1000 nits.
# tonemap_vaapi refuses frames without it.
HDR10_X265_PARAMS = (
    "log-level=error:hdr10=1:master-display=G(8500,39850)B(6550,2300)R(35400,14600)WP(15635,16450)"
    "L(10000000,1):max-cll=1000,400"
)
# Key of the HDR10 HEVC file among the detection samples.
HDR_SAMPLE = "hdr10"
# GOP length given to every encoder so only the forced keyframes start a new GOP.
LONG_GOP_FRAMES = 100000


@dataclass(frozen=True)
class KernelCache:
    """Where one GPU runtime keeps the kernels it compiles, set through an environment variable."""

    # The environment variable naming the folder.
    env: str
    # The folder's name on the stream cache volume and in the fallback folders.
    folder: str
    # The runtime's own folder under the home folder, used as it is when writable. None for a
    # runtime whose default folder it never creates.
    homeDefault: Optional[str]


# The CUDA driver compiles the kernels of filters such as scale_cuda from PTX each time a
# process loads them, which takes seconds, and keeps the result in CUDA_CACHE_PATH. Its
# default is under the home folder, which is read-only in the stream container.
CUDA_KERNELS = KernelCache("CUDA_CACHE_PATH", "cuda-kernels", ".nv")
# Intel's OpenCL runtime compiles the kernel of tonemap_opencl in every process before its
# first frame and keeps the result in NEO_CACHE_DIR. Its default is a neo_compiler_cache
# folder under XDG_CACHE_HOME, which it uses only when that folder already exists, and in the
# stream container XDG_CACHE_HOME is an empty temporary folder.
INTEL_KERNELS = KernelCache("NEO_CACHE_DIR", "intel-kernels", None)
# Without a writable folder that already exists, every conversion compiles these again before
# its first frame, which every start and seek waits for.
KERNEL_CACHES = (CUDA_KERNELS, INTEL_KERNELS)


def _writableFolder(path: str) -> bool:
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        return False
    return os.access(path, os.W_OK | os.X_OK)


def kernelCacheFolder(environ=None, cache: KernelCache = CUDA_KERNELS) -> Optional[str]:
    """
    The folder for one runtime's compiled kernels. An explicit setting wins. Otherwise the
    stream cache volume, which outlives the container, then the runtime's default under a
    writable home folder (None leaves it in place), then the temporary folder.
    """
    environ = os.environ if environ is None else environ
    if environ.get(cache.env):
        return environ[cache.env]
    streamCache = environ.get("STREAM_CACHE_DIR")
    if streamCache and _writableFolder(os.path.join(streamCache, cache.folder)):
        return os.path.join(streamCache, cache.folder)
    home = environ.get("HOME") or os.path.expanduser("~")
    if cache.homeDefault and home and _writableFolder(os.path.join(home, cache.homeDefault)):
        return None
    for base in (environ.get("XDG_CACHE_HOME"), tempfile.gettempdir()):
        if base and _writableFolder(os.path.join(base, cache.folder)):
            return os.path.join(base, cache.folder)
    return None


def configureKernelCache(environ=None) -> Optional[str]:
    """
    Point every runtime's kernel cache at its kernelCacheFolder for this process and the
    ffmpeg runs it starts. Returns the CUDA folder.
    """
    environ = os.environ if environ is None else environ
    folders = {}
    for cache in KERNEL_CACHES:
        folders[cache.env] = kernelCacheFolder(environ, cache)
        if folders[cache.env]:
            environ[cache.env] = folders[cache.env]
    return folders[CUDA_KERNELS.env]


configureKernelCache()


@dataclass
class HardwareInfo:
    """
    What the container can use for video conversion.

    encoders, decoders and filters hold only what passed a one-frame test. decoders holds
    source codec names (h264, hevc, av1, vp9) the GPU decodes, or the codecs ffmpeg decodes
    in software for the cpu kind. device is the render node for Intel and AMD and the CUDA
    device index for NVIDIA.
    """

    kind: str
    device: Optional[str] = None
    encoders: set[str] = field(default_factory=set)
    decoders: set[str] = field(default_factory=set)
    filters: set[str] = field(default_factory=set)
    toneMapFilter: Optional[str] = None
    notes: list[str] = field(default_factory=list)
    # Most GPU encodes the driver runs at once, None when no limit was found.
    encoderSessionLimit: Optional[int] = None
    # How Dolby Vision RPUs are applied, DOLBY_VISION_GPU, DOLBY_VISION_SOFTWARE or None.
    dolbyVisionFilter: Optional[str] = None
    # Index of the software Vulkan device DOLBY_VISION_SOFTWARE runs on.
    vulkanDevice: Optional[str] = None

    def toDict(self) -> dict:
        return {
            "kind": self.kind,
            "device": self.device,
            "encoders": sorted(self.encoders),
            "decoders": sorted(self.decoders),
            "filters": sorted(self.filters),
            "toneMapFilter": self.toneMapFilter,
            "notes": list(self.notes),
            "encoderSessionLimit": self.encoderSessionLimit,
            "dolbyVisionFilter": self.dolbyVisionFilter,
            "vulkanDevice": self.vulkanDevice,
        }

    @classmethod
    def fromDict(cls, data: dict) -> "HardwareInfo":
        return cls(
            kind=data["kind"],
            device=data.get("device"),
            encoders=set(data.get("encoders") or ()),
            decoders=set(data.get("decoders") or ()),
            filters=set(data.get("filters") or ()),
            toneMapFilter=data.get("toneMapFilter"),
            notes=list(data.get("notes") or ()),
            encoderSessionLimit=data.get("encoderSessionLimit"),
            dolbyVisionFilter=data.get("dolbyVisionFilter"),
            vulkanDevice=data.get("vulkanDevice"),
        )


@dataclass
class FfmpegVideoArgs:
    """
    Video arguments for one ffmpeg run. inputArgs go before -i, filterArgs and encoderArgs
    after it. filterArgs is empty or a single -vf with the whole chain.
    """

    inputArgs: list[str]
    filterArgs: list[str]
    encoderArgs: list[str]
    # With subtitleOverlay, the chain split where a subtitle is drawn: the filters that bring
    # the frames into system memory at their final bit depth, and those that take them on to
    # the encoder. filterArgs holds both halves joined.
    overlayFilters: Optional[tuple[list[str], list[str]]] = None
    # The overlay filter's format for the picture at the split, 10 bit for a 10 bit picture.
    # The overlay default converts any picture to 8 bit.
    overlayFormat: Optional[str] = None


def assumedHardware(kind: str, device: Optional[str] = None) -> HardwareInfo:
    """
    A HardwareInfo that takes every encoder and filter of a kind as working, for building
    arguments when detection has not run, and as the base the detection tests narrow down.
    """
    encoders = {encoder for names in SOFTWARE_ENCODERS.values() for encoder in names}
    filters = set(SOFTWARE_FILTERS)
    decoders = set(SOFTWARE_DECODERS) if kind == "cpu" else set()
    domain = KIND_DOMAINS.get(kind)
    if domain:
        encoders |= {encoder for names in HARDWARE_ENCODERS[kind].values() for encoder in names}
        filters.add(SCALE_FILTERS[domain])
        decoders = set(DECODE_SAMPLES)
    toneMapFilter = TONE_MAP_PREFERENCE[kind][0]
    filters |= set(TONE_MAP_FILTERS.get(toneMapFilter, (toneMapFilter,)))
    defaultDevice = "0" if kind == "nvidia" else "/dev/dri/renderD128" if domain else None
    return HardwareInfo(
        kind=kind,
        device=device or defaultDevice,
        encoders=encoders,
        decoders=decoders,
        filters=filters,
        toneMapFilter=toneMapFilter,
    )


def softwareOnly(hw: HardwareInfo) -> HardwareInfo:
    """The CPU part of a HardwareInfo, for a conversion that must not use the GPU."""
    toneMapFilter = next(
        (
            candidate
            for candidate in TONE_MAP_PREFERENCE["cpu"]
            if all(name in hw.filters for name in TONE_MAP_FILTERS.get(candidate, (candidate,)))
        ),
        None,
    )
    return HardwareInfo(
        kind="cpu",
        encoders={encoder for names in SOFTWARE_ENCODERS.values() for encoder in names if encoder in hw.encoders},
        decoders=set(SOFTWARE_DECODERS) if hw.kind != "cpu" else set(hw.decoders),
        filters={name for name in hw.filters if name in SOFTWARE_FILTERS},
        toneMapFilter=toneMapFilter,
        notes=list(hw.notes),
        dolbyVisionFilter=hw.dolbyVisionFilter if hw.dolbyVisionFilter == DOLBY_VISION_SOFTWARE else None,
        vulkanDevice=hw.vulkanDevice,
    )


def withoutGpuEncoders(hw: HardwareInfo) -> HardwareInfo:
    """
    hw with its GPU encoders left out, for a conversion past the driver's encoder session
    limit. Decoding and scaling stay on the GPU, which has no such limit.
    """
    gpu = {name for names in HARDWARE_ENCODERS.get(hw.kind, {}).values() for name in names}
    return replace(hw, encoders=hw.encoders - gpu)


def usesGpuEncoder(hw: HardwareInfo, targetCodec: str) -> bool:
    return encoderLocation(chooseEncoder(hw, targetCodec)) != "cpu"


def encoderLocation(encoder: str) -> str:
    """Where an encoder takes its frames from, cuda, vaapi, qsv or cpu."""
    if encoder.endswith("_nvenc"):
        return "cuda"
    if encoder.endswith("_qsv"):
        return "qsv"
    if encoder.endswith("_vaapi"):
        return "vaapi"
    return "cpu"


def isTenBit(pixFmt: Optional[str]) -> bool:
    """Whether a pixel format holds more than eight bits per component."""
    if not pixFmt:
        return False
    return any(depth in pixFmt for depth in ("10", "12", "16")) or pixFmt.startswith("p01")


def chooseEncoder(hw: HardwareInfo, targetCodec: str) -> str:
    """The best working encoder for a target codec, GPU first, then software."""
    for encoder in HARDWARE_ENCODERS.get(hw.kind, {}).get(targetCodec, ()):
        if encoder in hw.encoders:
            return encoder
    software = SOFTWARE_ENCODERS[targetCodec]
    return next((encoder for encoder in software if encoder in hw.encoders), software[0])


class _Chain:
    """A filter chain under construction, tracking where frames are and their bit depth."""

    def __init__(self, location: str, domain: Optional[str], tenBit: bool):
        self.location = location
        self.domain = domain
        self.tenBit = tenBit
        self.filters: list[str] = []
        # True once a CPU step has already left the frames in their final pixel format.
        self.softwareFormatSet = False
        # hwupload sends frames to the filter graph's device. When that device is a Vulkan
        # device derived from the VAAPI one, the upload names VAAPI, which resolves to the
        # device the Vulkan one came from.
        self.uploadFilter = "hwupload"

    def gpuFormat(self) -> str:
        return "p010le" if self.tenBit else "nv12"

    def upload(self) -> None:
        if self.location == "cpu":
            self.filters += [f"format={self.gpuFormat()}", self.uploadFilter]
            self.location = self.domain
            self.softwareFormatSet = False

    def download(self) -> None:
        if self.location in GPU_LOCATIONS:
            self.filters += ["hwdownload", f"format={self.gpuFormat()}"]
            self.location = "cpu"


def toneMapMethods(toneMapFilter: Optional[str]) -> tuple:
    """The tone mapping curves a filter offers, its default first."""
    return TONE_MAP_METHODS.get(toneMapFilter or "", ())


def resolveToneMapMethod(toneMapFilter: Optional[str], requested: Optional[str]) -> Optional[str]:
    """requested when the filter offers it, else the filter's default curve, None for a filter without a choice."""
    methods = toneMapMethods(toneMapFilter)
    if not methods:
        return None
    return requested if requested in methods else methods[0]


# swscale flags for the conversions around the lut3d table.
LUT_CHROMA_SCALER = "fast_bilinear"


def _softwareToneMap(chain: _Chain, toneMapFilter: str, sourceHdrType: str, method: Optional[str] = None) -> None:
    transfer = HDR_TRANSFERS.get(sourceHdrType, PQ_TRANSFER)
    curve = resolveToneMapMethod(toneMapFilter, method)
    if toneMapFilter == "lut3d":
        # swscale does the two matrix conversions around the table in fewer CPU cycles per frame
        # than zscale, and its output matches the floating point chain at least as closely.
        # Neither conversion resizes, so the scaler only resamples chroma, where fast bilinear
        # costs less CPU than the default bicubic and changes the picture far less than encoding.
        chain.filters += [
            f"scale=in_color_matrix=bt2020:in_range=tv:out_range=pc:flags={LUT_CHROMA_SCALER}",
            "format=gbrp16le",
            f"lut3d=file={toneMapLutPath(transfer, curve)}:interp=tetrahedral",
            "setparams=color_primaries=bt709:color_trc=bt709:colorspace=gbr",
            f"scale=out_color_matrix=bt709:out_range=tv:flags={LUT_CHROMA_SCALER}",
            "format=yuv420p",
        ]
    else:
        chain.filters += [
            f"zscale=tin={transfer}:min=bt2020nc:pin=bt2020:rin=tv:t=linear:npl=100",
            "format=gbrpf32le",
            "zscale=p=bt709",
            f"tonemap=tonemap={curve}:desat=0",
            "zscale=t=bt709:m=bt709:r=tv",
            "format=yuv420p",
        ]
    chain.tenBit = False
    chain.softwareFormatSet = True


# Tone mapping lookup tables. Each one holds what the zscale+tonemap chain makes of an even
# grid of BT.2020 RGB values in the source transfer, so lut3d gives the same picture from
# one table lookup per pixel instead of the floating point chain. ffmpeg parses the text table
# on every start, and the parse grows with the cube of the size, so a seek waits on it. Tetrahedral
# interpolation between 33 points per axis stays within a fraction of a decibel of the floating
# point chain, far less than the encode changes, and parses several times faster than a finer grid.
TONE_MAP_LUT_SIZE = 33
TONE_MAP_LUT_CHAIN = (
    "setparams=colorspace=gbr:color_trc={transfer}:color_primaries=bt2020:range=pc,"
    "zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap={method}:desat=0,"
    "zscale=t=bt709,format=rgb48le"
)
LUT_NAMES = {PQ_TRANSFER: "pq", "arib-std-b67": "hlg"}
DEFAULT_LUT_METHOD = "hable"


def toneMapLutFolder() -> str:
    return os.getenv("KINORA_TONEMAP_DIR") or os.path.join(tempfile.gettempdir(), "kinora-tonemap")


def toneMapLutPath(transfer: str = PQ_TRANSFER, method: Optional[str] = None, *, create: bool = True) -> str:
    """
    The lookup table file for a source transfer and tone mapping curve, written the first
    time it is asked for. A table that can't be written leaves the path as it is, and the
    ffmpeg run reports it.
    """
    method = method if method in TONE_MAP_METHODS["lut3d"] else DEFAULT_LUT_METHOD
    curve = "" if method == DEFAULT_LUT_METHOD else f"-{method}"
    name = f"tonemap-{LUT_NAMES.get(transfer, 'pq')}{curve}-{TONE_MAP_LUT_SIZE}.cube"
    path = os.path.join(toneMapLutFolder(), name)
    if create and not os.path.exists(path):
        try:
            writeToneMapLut(path, transfer, method=method)
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            logger.warning("Could not write the tone mapping table %s. %s", path, error)
    return path


def lutGrid(size: int) -> bytes:
    """Every point of a size cubed RGB grid as 16-bit little-endian pixels, red changing fastest."""
    steps = [round(index * 65535 / (size - 1)) for index in range(size)]
    pixels = array("H")
    for blue in steps:
        for green in steps:
            for red in steps:
                pixels.extend((red, green, blue))
    if sys.byteorder != "little":
        pixels.byteswap()
    return pixels.tobytes()


def cubeText(size: int, mapped: bytes) -> str:
    """A .cube file from the mapped grid, in the order lutGrid wrote it."""
    values = array("H")
    values.frombytes(mapped)
    if sys.byteorder != "little":
        values.byteswap()
    if len(values) != 3 * size**3:
        raise ValueError("The tone mapped grid has the wrong size")
    lines = [f"LUT_3D_SIZE {size}"]
    lines += [
        f"{values[i] / 65535:.6f} {values[i + 1] / 65535:.6f} {values[i + 2] / 65535:.6f}"
        for i in range(0, len(values), 3)
    ]
    return "\n".join(lines) + "\n"


def writeToneMapLut(path: str, transfer: str, size: int = TONE_MAP_LUT_SIZE, method: str = DEFAULT_LUT_METHOD) -> None:
    """Run the grid through the zscale+tonemap chain and save the result as a .cube table."""
    grid = lutGrid(size)
    result = subprocess.run(
        [
            FFMPEG,
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb48le",
            "-s",
            f"{size * size}x{size}",
            "-i",
            "-",
            "-vf",
            TONE_MAP_LUT_CHAIN.format(transfer=transfer, method=method),
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb48le",
            "-",
        ],
        input=grid,
        capture_output=True,
        timeout=TEST_TIMEOUT_SECONDS,
    )
    if result.returncode != 0:
        raise ValueError(result.stderr.decode(errors="replace").strip()[-300:])
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = f"{path}.{os.getpid()}.tmp"
    with open(temporary, "w", encoding="ascii") as table:
        table.write(cubeText(size, result.stdout))
    os.replace(temporary, path)


# libplacebo given frames in system memory. It uploads them to its Vulkan device itself and
# hands back 8-bit frames in system memory.
LIBPLACEBO_FROM_MEMORY_TEMPLATE = (
    "libplacebo=format=yuv420p:tonemapping={method}:colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv"
    ":apply_dolbyvision=0"
)
LIBPLACEBO_FROM_MEMORY = LIBPLACEBO_FROM_MEMORY_TEMPLATE.format(method="bt.2390")


def _memoryLibplaceboToneMap(chain: _Chain, method: Optional[str] = None) -> None:
    chain.download()
    chain.filters.append(LIBPLACEBO_FROM_MEMORY_TEMPLATE.format(method=resolveToneMapMethod("libplacebo", method)))
    chain.tenBit = False
    chain.softwareFormatSet = True


def _gpuToneMap(chain: _Chain, toneMapFilter: str, method: Optional[str] = None) -> None:
    """Tone map on the GPU. The frames end on the domain's device as 8-bit."""
    curve = resolveToneMapMethod(toneMapFilter, method)
    if toneMapFilter == "tonemap_vaapi":
        chain.filters.append("tonemap_vaapi=format=nv12:p=bt709:t=bt709:m=bt709")
    elif toneMapFilter == "tonemap_opencl":
        chain.filters += [
            "hwmap=derive_device=opencl:mode=read",
            f"tonemap_opencl=format=nv12:p=bt709:t=bt709:m=bt709:tonemap={curve.replace('.', '')}:peak=100:desat=0",
            "hwmap=derive_device=vaapi:mode=write:reverse=1",
            "format=vaapi",
        ]
    chain.filters.append(SDR_TONE_MAPPED_TAGS)
    chain.tenBit = False


def _gpuToneMapWorksIn(toneMapFilter: Optional[str], domain: Optional[str]) -> bool:
    """Whether the tone mapping filter works on frames held in the domain's GPU memory."""
    return toneMapFilter in VAAPI_TONE_MAPS and domain == "vaapi"


def _memoryToneMapOnGpu(toneMapFilter: Optional[str], domain: Optional[str]) -> bool:
    """Whether the filter runs on the GPU from frames in system memory, as libplacebo does on every GPU."""
    return toneMapFilter == "libplacebo" and domain in ("cuda", "vaapi")


def buildPipeline(
    hw: HardwareInfo,
    *,
    encoder: str,
    sourceCodec: Optional[str],
    sourceHdrType: Optional[str],
    sourcePixFmt: Optional[str],
    targetHeight: Optional[int],
    toneMap: bool,
    eightBitOutput: bool,
    ensureFormat: bool,
    device: Optional[str] = None,
    toneMapMethod: Optional[str] = None,
    dolbyVisionReshape: bool = False,
    overlayPoint: bool = False,
) -> tuple[list[str], list[str]]:
    """
    The input arguments and filter list that bring a source's frames to an encoder.

    Frames are decoded on the GPU when it decodes the source codec, scaled and tone mapped
    on the GPU when it has the filter, and uploaded to the GPU once when the encoder runs
    there. A step the GPU cannot do downloads the frames and runs on the CPU. eightBitOutput
    converts a 10-bit source to 8-bit. ensureFormat ends a CPU chain in a fixed 4:2:0 pixel
    format even when nothing else changed. device overrides hw.device. toneMapMethod picks
    the tone mapping curve, see resolveToneMapMethod.

    dolbyVisionReshape applies the RPU of a Dolby Vision source with libplacebo after any
    scaling, which leaves an HDR10 picture that is tone mapped like any HDR10 source when
    toneMap is set. On a software Vulkan device the filter graph's device is that Vulkan
    device, so nothing is uploaded after it. The tone mapping runs on the CPU and an NVENC
    encoder takes the frames from system memory. A Dolby Vision source is tagged as BT.2020
    first even without reshaping, so a profile 5 picture converts with wrong colors instead of
    failing on its IPT matrix.

    overlayPoint puts OVERLAY_POINT in the list where the frames are in system memory in
    their final bit depth, after scaling and tone mapping, for a subtitle drawn on the
    picture the viewer sees. Every step before it runs where it would without a subtitle.
    """
    domain = KIND_DOMAINS.get(hw.kind)
    location = encoderLocation(encoder)
    if location != "cpu" and domain != ("vaapi" if location == "qsv" else location):
        raise ValueError(f"{encoder} does not run on {hw.kind} hardware")
    device = device or hw.device

    reshape = dolbyVisionReshape and sourceHdrType == "DV" and hw.dolbyVisionFilter is not None
    softwareVulkan = reshape and hw.dolbyVisionFilter == DOLBY_VISION_SOFTWARE
    if softwareVulkan and location in ("vaapi", "qsv"):
        raise ValueError(f"{encoder} can't take frames from a software Vulkan filter graph")
    toneMapFilter = hw.toneMapFilter if toneMap and sourceHdrType in HDR_TYPES else None
    if softwareVulkan and toneMapFilter and toneMapFilter not in CPU_TONE_MAPS:
        toneMapFilter = next(
            (
                candidate
                for candidate in CPU_TONE_MAPS
                if all(name in hw.filters for name in TONE_MAP_FILTERS[candidate])
            ),
            None,
        )
    toneMapOnGpu = _gpuToneMapWorksIn(toneMapFilter, domain)
    toneMapFromMemory = _memoryToneMapOnGpu(toneMapFilter, domain)
    decodeOnGpu = domain is not None and sourceCodec is not None and sourceCodec in hw.decoders
    scaleFilter = SCALE_FILTERS.get(domain) if domain else None
    if scaleFilter not in hw.filters:
        scaleFilter = None
    scaleOptions = SCALE_OPTIONS.get(hw.kind, "")
    # libplacebo uses the filter graph's device when it is a Vulkan device and otherwise opens
    # the first Vulkan GPU it finds, which can be built-in graphics or a software device. The
    # Vulkan device is derived from the CUDA or VAAPI one instead, so libplacebo runs on the
    # GPU that decodes and encodes. hwupload names the GPU's own device type, which resolves
    # to the device the Vulkan one was derived from.
    vulkanFromGpu = domain in ("cuda", "vaapi") and not softwareVulkan and (toneMapFromMemory or reshape)
    usesGpu = domain is not None and (decodeOnGpu or toneMapOnGpu or location != "cpu" or vulkanFromGpu)
    gpuFilterDevice = ["-init_hw_device", "vulkan=vk@{source}", "-filter_hw_device", "vk"]

    inputArgs: list[str] = []
    if softwareVulkan:
        inputArgs += ["-init_hw_device", f"vulkan=vk:{hw.vulkanDevice or '0'}", "-filter_hw_device", "vk"]
    elif (toneMapFromMemory or reshape) and not (vulkanFromGpu and usesGpu):
        inputArgs += ["-init_hw_device", "vulkan=vk"]
    if usesGpu and domain == "cuda":
        inputArgs += ["-init_hw_device", f"cuda=cu:{device or '0'}"]
        if vulkanFromGpu:
            inputArgs += [arg.format(source="cu") for arg in gpuFilterDevice]
        elif not softwareVulkan:
            inputArgs += ["-filter_hw_device", "cu"]
        if decodeOnGpu:
            inputArgs += ["-hwaccel", "cuda", "-hwaccel_device", "cu", "-hwaccel_output_format", "cuda"]
    elif usesGpu and domain == "vaapi":
        inputArgs += ["-init_hw_device", f"vaapi=va:{device or '/dev/dri/renderD128'}"]
        if location == "qsv":
            inputArgs += ["-init_hw_device", "qsv=qs@va"]
        if vulkanFromGpu:
            inputArgs += [arg.format(source="va") for arg in gpuFilterDevice]
        elif not softwareVulkan:
            inputArgs += ["-filter_hw_device", "va"]
        if decodeOnGpu:
            inputArgs += ["-hwaccel", "vaapi", "-hwaccel_device", "va", "-hwaccel_output_format", "vaapi"]

    chain = _Chain(domain if decodeOnGpu else "cpu", domain, isTenBit(sourcePixFmt))
    if vulkanFromGpu:
        chain.uploadFilter = f"hwupload=derive_device={domain}"
    gpuEncoder = location != "cpu"
    if sourceHdrType == "DV":
        chain.filters.append(DOLBY_VISION_TAGS)

    if targetHeight:
        convert = ":format=nv12" if eightBitOutput and not toneMapFilter and not reshape else ""
        onGpu = chain.location in GPU_LOCATIONS
        if scaleFilter and (onGpu or (not softwareVulkan and (gpuEncoder or toneMapOnGpu))):
            chain.upload()
            chain.filters.append(f"{scaleFilter}=w=-2:h={targetHeight}{convert}{scaleOptions}")
            if convert:
                chain.tenBit = False
        else:
            chain.download()
            chain.filters.append(f"scale=-2:{targetHeight}")

    if reshape:
        chain.download()
        chain.filters.append(DOLBY_VISION_TO_HDR10)
        chain.tenBit = True
        chain.softwareFormatSet = True
        sourceHdrType = "HDR10"

    if toneMapFilter:
        if toneMapOnGpu:
            chain.upload()
            _gpuToneMap(chain, toneMapFilter, toneMapMethod)
        elif toneMapFromMemory:
            _memoryLibplaceboToneMap(chain, toneMapMethod)
        else:
            chain.download()
            _softwareToneMap(chain, toneMapFilter, sourceHdrType, toneMapMethod)

    if eightBitOutput and chain.tenBit:
        if chain.location in GPU_LOCATIONS and scaleFilter:
            chain.filters.append(f"{scaleFilter}=format=nv12{scaleOptions}")
            chain.tenBit = False
        elif chain.location in GPU_LOCATIONS:
            chain.download()

    if overlayPoint:
        chain.download()
        if eightBitOutput:
            chain.tenBit = False
        chain.filters += [f"format={'yuv420p10le' if chain.tenBit else 'yuv420p'}", OVERLAY_POINT]
        chain.softwareFormatSet = True

    if gpuEncoder and softwareVulkan:
        # NVENC reads frames from system memory, since nothing can be uploaded to CUDA here.
        chain.download()
        if eightBitOutput:
            chain.tenBit = False
        chain.filters.append(f"format={chain.gpuFormat()}")
    elif gpuEncoder:
        if chain.location == "cpu" and eightBitOutput and chain.tenBit:
            chain.filters.append("format=yuv420p")
            chain.tenBit = False
        chain.upload()
        if location == "qsv":
            chain.filters += ["hwmap=derive_device=qsv", "format=qsv"]
    else:
        chain.download()
        if eightBitOutput and chain.tenBit:
            chain.tenBit = False
            chain.filters.append("format=yuv420p")
        elif ensureFormat and not chain.softwareFormatSet:
            chain.filters.append(f"format={'yuv420p10le' if chain.tenBit else 'yuv420p'}")

    return inputArgs, _dropRepeatedFormats(chain.filters)


def _dropRepeatedFormats(filters: list[str]) -> list[str]:
    """
    Drop a software format filter that directly follows another, since only the last one
    counts. The format after hwdownload stays, because it names the GPU frames' layout.
    """
    hardwareFormats = {f"format={name}" for name in ("cuda", "vaapi", "qsv", "vulkan", "opencl")}
    result: list[str] = []
    for name in filters:
        previous = result[-1] if result else ""
        if (
            name.startswith("format=")
            and previous.startswith("format=")
            and name not in hardwareFormats
            and previous not in hardwareFormats
            and (len(result) < 2 or result[-2] != "hwdownload")
        ):
            result[-1] = name
            continue
        result.append(name)
    return result


def keyframeArgs(encoder: str, keyframeSeconds: float, keyframeExpression: Optional[str] = None) -> list[str]:
    """
    Arguments that put a keyframe every keyframeSeconds, or where keyframeExpression says, and
    nowhere else, so HLS segments cut exactly. Scene cut detection is off and the GOP is longer
    than any segment.
    """
    forced = keyframeExpression or f"expr:gte(t,n_forced*{keyframeSeconds:g})"
    args = ["-force_key_frames", forced, "-g", str(LONG_GOP_FRAMES)]
    if encoder == "libx264":
        args += ["-sc_threshold", "0", "-x264-params", "open_gop=0"]
    elif encoder == "libx265":
        args += ["-x265-params", "scenecut=0:open-gop=0:keyint=-1"]
    elif encoder == "libsvtav1":
        args += ["-svtav1-params", "scd=0:enable-overlays=0"]
    elif encoder.endswith("_nvenc"):
        args += ["-no-scenecut", "1", "-forced-idr", "1"]
    elif encoder.endswith("_qsv"):
        args += ["-forced_idr", "1", "-adaptive_i", "0"]
    return args


def rateArgs(encoder: str, targetBitrate: int) -> list[str]:
    """
    Bitrate arguments for a capped variable bitrate, in bits per second. SVT-AV1 takes a
    maximum rate only in constant quality mode, so it gets the average alone.
    """
    if encoder == "libsvtav1":
        return ["-b:v", str(targetBitrate)]
    args = ["-b:v", str(targetBitrate), "-maxrate", str(targetBitrate), "-bufsize", str(targetBitrate * 2)]
    if encoder.endswith("_nvenc"):
        args += ["-rc", "vbr"]
    elif encoder.endswith("_vaapi"):
        args += ["-rc_mode", "VBR"]
    return args


# Software encoders that copy Dolby Vision metadata from their input frames unless told not to.
DOLBY_VISION_ENCODERS = frozenset({"libx265", "libsvtav1", "libaom-av1"})


# NVENC preset for conversions while playing. p2 encodes nearly as fast as p1 and keeps the
# quality of the slower presets at streaming bitrates, so one GPU serves more viewers than p4.
NVENC_PRESET = "p2"
# Fewest threads a conversion gets when the cores are shared.
MIN_CONVERSION_THREADS = 2


def threadCount(activeConversions: int, cpuCount: Optional[int] = None) -> Optional[int]:
    """
    Threads for one more conversion while activeConversions already run, or None for
    ffmpeg's own choice when it runs alone. Each conversion gets an even share of the cores,
    so many at once share the CPU without fighting over it.
    """
    cpus = cpuCount or os.cpu_count() or 1
    running = activeConversions + 1
    if running <= 1:
        return None
    return max(MIN_CONVERSION_THREADS, cpus // running)


def speedArgs(encoder: str) -> list[str]:
    """Encoder speed settings fast enough to convert while playing."""
    if encoder in ("libx264", "libx265"):
        return ["-preset", "veryfast"]
    if encoder == "libsvtav1":
        return ["-preset", "10"]
    if encoder == "libaom-av1":
        return ["-cpu-used", "8", "-row-mt", "1"]
    if encoder.endswith("_nvenc"):
        return ["-preset", NVENC_PRESET]
    if encoder.endswith("_qsv"):
        return ["-preset", "veryfast"]
    return []


def buildVideoArgs(
    hw: HardwareInfo,
    *,
    sourceCodec: str,
    sourceHdrType: str,
    sourcePixFmt: str,
    targetCodec: str,
    targetHeight: Optional[int],
    targetBitrate: int,
    toneMap: bool,
    keyframeSeconds: float,
    threads: Optional[int] = None,
    keyframeExpression: Optional[str] = None,
    toneMapMethod: Optional[str] = None,
    dolbyVisionReshape: bool = False,
    subtitleOverlay: bool = False,
) -> FfmpegVideoArgs:
    """
    ffmpeg video arguments for converting a source to targetCodec while it plays.

    toneMap converts an HDR source to 8-bit SDR and is ignored for SDR sources. H.264 is
    always 8-bit. targetBitrate is in bits per second. threads caps the decoder, filter and
    encoder threads, see threadCount. keyframeExpression replaces the keyframe every
    keyframeSeconds with a -force_key_frames expression. toneMapMethod picks the curve.
    dolbyVisionReshape applies the RPU of a Dolby Vision profile 5 source, giving HDR10, or
    SDR together with toneMap. Encoders never write Dolby Vision metadata of their own.
    subtitleOverlay splits the chain into overlayFilters for a burned in subtitle.
    """
    if targetCodec not in TARGET_CODECS:
        raise ValueError(f"targetCodec must be one of {', '.join(TARGET_CODECS)}")
    reshape = dolbyVisionReshape and sourceHdrType == "DV" and hw.dolbyVisionFilter is not None
    encoder = chooseEncoder(hw, targetCodec)
    if reshape and hw.dolbyVisionFilter == DOLBY_VISION_SOFTWARE and encoderLocation(encoder) in ("vaapi", "qsv"):
        encoder = chooseEncoder(withoutGpuEncoders(hw), targetCodec)
    doToneMap = toneMap and sourceHdrType in HDR_TYPES and hw.toneMapFilter is not None
    inputArgs, filters = buildPipeline(
        hw,
        encoder=encoder,
        sourceCodec=sourceCodec,
        sourceHdrType=sourceHdrType,
        sourcePixFmt=sourcePixFmt,
        targetHeight=targetHeight,
        toneMap=doToneMap,
        eightBitOutput=targetCodec == "h264" or doToneMap,
        ensureFormat=True,
        toneMapMethod=toneMapMethod,
        dolbyVisionReshape=reshape,
        overlayPoint=subtitleOverlay,
    )
    overlayFilters = overlayFormat = None
    if subtitleOverlay:
        point = filters.index(OVERLAY_POINT)
        overlayFilters = (filters[:point], filters[point + 1 :])
        overlayFormat = OVERLAY_FORMATS[filters[point - 1]]
        filters = filters[:point] + filters[point + 1 :]
    encoderArgs = ["-c:v", encoder, *speedArgs(encoder), *rateArgs(encoder, targetBitrate)]
    if encoder in DOLBY_VISION_ENCODERS:
        encoderArgs += ["-dolbyvision", "0"]
    encoderArgs += keyframeArgs(encoder, keyframeSeconds, keyframeExpression)
    if threads:
        # A burned in subtitle puts the chain in a complex filter graph, which takes its
        # thread count from -filter_complex_threads.
        filterThreads = "-filter_complex_threads" if subtitleOverlay else "-filter_threads"
        inputArgs = ["-threads", str(threads), filterThreads, str(threads), *inputArgs]
        if encoderLocation(encoder) == "cpu":
            encoderArgs += ["-threads", str(threads)]
    if doToneMap:
        encoderArgs += SDR_COLOR_ARGS
    elif reshape:
        encoderArgs += HDR10_COLOR_ARGS
    return FfmpegVideoArgs(
        inputArgs=inputArgs,
        filterArgs=["-vf", ",".join(filters)] if filters else [],
        encoderArgs=encoderArgs,
        overlayFilters=overlayFilters,
        overlayFormat=overlayFormat,
    )


# Detection


async def _run(args: list[str], timeout: float = TEST_TIMEOUT_SECONDS) -> tuple[int, str]:
    """Run a command and return its exit code with stdout and stderr together."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError, PermissionError:
        return 127, ""
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return -1, "timed out"
    return proc.returncode, (stdout + stderr).decode(errors="replace")


def kernelWarmupCommand(hw: HardwareInfo, ffmpeg: str = FFMPEG) -> Optional[list[str]]:
    """A one-frame run through the GPU scaler, or None when the GPU has no CUDA kernels to compile."""
    if KIND_DOMAINS.get(hw.kind) != "cuda" or SCALE_FILTERS["cuda"] not in hw.filters:
        return None
    return [
        ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        "error",
        "-init_hw_device",
        f"cuda=cu:{hw.device or '0'}",
        "-filter_hw_device",
        "cu",
        "-f",
        "lavfi",
        "-i",
        SDR_SOURCE,
        "-frames:v",
        "1",
        "-vf",
        f"format=nv12,hwupload,{SCALE_FILTERS['cuda']}=w=160:h=120,hwdownload,format=nv12",
        "-f",
        "null",
        "-",
    ]


async def warmGpuKernels(hw: HardwareInfo, ffmpeg: str = FFMPEG) -> bool:
    """
    Compile the GPU scaler's kernels into the kernel cache ahead of the first conversion, which
    would otherwise wait for the compile before its first frame. True when a run succeeded.
    """
    command = kernelWarmupCommand(hw, ffmpeg)
    if command is None:
        return False
    code, output = await _run(command, TEST_TIMEOUT_SECONDS)
    if code != 0:
        logger.info("Compiling the GPU scaler kernels failed. %s", output.strip()[-300:])
    return code == 0


def parseListing(text: str) -> set[str]:
    """Names from ffmpeg -encoders, -decoders or -filters output."""
    names = set()
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 2 or parts[1] == "=":
            continue
        flags = parts[0]
        if 2 <= len(flags) <= 6 and all(c == "." or c.isupper() for c in flags):
            names.add(parts[1])
    return names


async def _listed(flag: str) -> set[str]:
    code, output = await _run([FFMPEG, "-hide_banner", flag], LIST_TIMEOUT_SECONDS)
    return parseListing(output) if code == 0 else set()


@dataclass
class RenderNode:
    """A /dev/dri render node with the GPU vendor behind it."""

    path: str
    vendor: Optional[str]
    accessible: bool
    # PCI device ID from sysfs, which matches the render node to its Vulkan device.
    deviceId: Optional[int] = None
    # Built into the CPU, as the GPU's Vulkan driver reports it. None until withGpuTypes fills it in.
    integrated: Optional[bool] = None
    # Dedicated graphics memory, which only the AMD driver reports.
    memoryBytes: Optional[int] = None


def _sysfsNumber(path: Path, base: int = 10) -> Optional[int]:
    try:
        return int(path.read_text().strip(), base)
    except OSError, ValueError:
        return None


def withGpuTypes(nodes: list[RenderNode], devices: list["VulkanDevice"]) -> list[RenderNode]:
    """
    The nodes with integrated set from the device type the Vulkan driver reports for the
    same PCI device. A node no Vulkan device matches keeps None.
    """
    types = {device.deviceId: device.deviceType for device in devices if device.deviceId is not None}
    return [
        replace(node, integrated=types[node.deviceId] == "integrated") if node.deviceId in types else node
        for node in nodes
    ]


def renderNodes() -> list[RenderNode]:
    """The render nodes in /dev/dri, with the vendor read from sysfs."""
    base = Path("/dev/dri")
    if not base.is_dir():
        return []
    nodes = []
    for node in sorted(base.glob("renderD*")):
        device = Path("/sys/class/drm") / node.name / "device"
        try:
            vendor = PCI_VENDORS.get((device / "vendor").read_text().strip().lower())
        except OSError:
            vendor = None
        nodes.append(
            RenderNode(
                str(node),
                vendor,
                os.access(node, os.R_OK | os.W_OK),
                deviceId=_sysfsNumber(device / "device", 16),
                memoryBytes=_sysfsNumber(device / "mem_info_vram_total"),
            )
        )
    return nodes


# The PCI ID database from the pci.ids package, which names a GPU from its vendor and device IDs.
PCI_IDS_FILES = (Path("/usr/share/misc/pci.ids"), Path("/usr/share/hwdata/pci.ids"))


def pciDeviceName(idsText: str, vendorId: int, deviceId: int) -> Optional[str]:
    """
    The device name pci.ids lists for a vendor and device ID. Vendor lines start at the margin
    and their device lines follow indented by one tab.
    """
    vendorKey = f"{vendorId:04x}"
    deviceKey = f"{deviceId:04x}"
    inVendor = False
    for line in idsText.splitlines():
        if not line or line.startswith("#"):
            continue
        if not line.startswith("\t"):
            if inVendor:
                return None
            inVendor = line[:4].lower() == vendorKey
        elif inVendor and not line.startswith("\t\t") and line[1:5].lower() == deviceKey:
            return line[5:].strip() or None
    return None


def gpuModel(path: str, idsFiles: tuple = PCI_IDS_FILES) -> Optional[str]:
    """
    The marketing name of the GPU behind a render node, such as Arc A770, taken from the
    bracketed part of its pci.ids name when there is one. None without the database.
    """
    device = Path("/sys/class/drm") / Path(path).name / "device"
    vendorId = _sysfsNumber(device / "vendor", 16)
    deviceId = _sysfsNumber(device / "device", 16)
    if vendorId is None or deviceId is None:
        return None
    for idsFile in idsFiles:
        try:
            text = idsFile.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        name = pciDeviceName(text, vendorId, deviceId)
        if name:
            match = re.search(r"\[([^\]]+)\]", name)
            return match.group(1).strip() if match else name
    return None


def gpuTitle(vendor: str, path: str, model: Optional[str] = None) -> Optional[str]:
    """The GPU's model with the vendor in front once, such as Intel Arc A770. None when the model is unknown."""
    model = model or gpuModel(path)
    if not model:
        return None
    label = VENDOR_LABELS[vendor]
    return model if model.lower().startswith(label.lower()) else f"{label} {model}"


def gpuPreference(node: RenderNode) -> tuple:
    """Sort key putting graphics cards before built-in graphics, then more graphics memory first."""
    return (node.integrated is True, -(node.memoryBytes or 0))


async def vainfoDriver(path: str) -> Optional[str]:
    """The VAAPI driver line vainfo reports for a render node, or None when it cannot open it."""
    code, output = await _run(["vainfo", "--display", "drm", "--device", path], LIST_TIMEOUT_SECONDS)
    if code != 0:
        return None
    for line in output.splitlines():
        if "Driver version:" in line:
            return line.split("Driver version:", 1)[1].strip()
    return None


def vendorFromDriver(driver: Optional[str]) -> Optional[str]:
    text = (driver or "").lower()
    if "intel" in text or "ihd" in text or "i965" in text:
        return "intel"
    if "amd" in text or "radeon" in text:
        return "amd"
    return None


async def nvidiaPresent() -> bool:
    """Whether an NVIDIA GPU is visible, through nvidia-smi or the device nodes the toolkit adds."""
    code, output = await _run(["nvidia-smi", "-L"], LIST_TIMEOUT_SECONDS)
    if code == 0 and "GPU" in output:
        return True
    return Path("/dev/nvidiactl").exists() and Path("/dev/nvidia0").exists()


def dockerDesktopHost() -> Optional[str]:
    """windows or macos when the container runs in Docker Desktop's VM, from the kernel version."""
    try:
        version = Path("/proc/version").read_text().lower()
    except OSError:
        return None
    if "microsoft" in version or "wsl" in version:
        return "windows"
    if "linuxkit" in version:
        return "macos"
    return None


def _testCommand(
    hw: HardwareInfo,
    *,
    encoder: str,
    source: str,
    sourceIsFile: bool = False,
    sourceCodec: Optional[str] = None,
    sourceHdrType: str = "SDR",
    sourcePixFmt: str = "yuv420p",
    targetHeight: Optional[int] = None,
    toneMap: bool = False,
) -> list[str]:
    """A one-frame ffmpeg run through the same pipeline and output color tags a real conversion uses."""
    inputArgs, filters = buildPipeline(
        hw,
        encoder=encoder,
        sourceCodec=sourceCodec,
        sourceHdrType=sourceHdrType,
        sourcePixFmt=sourcePixFmt,
        targetHeight=targetHeight,
        toneMap=toneMap,
        eightBitOutput=toneMap or encoder.startswith("h264") or encoder == "libx264",
        ensureFormat=encoder != PASSTHROUGH_ENCODER,
    )
    sourceArgs = ["-i", source] if sourceIsFile else ["-f", "lavfi", "-i", source]
    command = [FFMPEG, "-hide_banner", "-nostdin", "-loglevel", "error", *inputArgs, *sourceArgs, "-frames:v", "1"]
    if filters:
        command += ["-vf", ",".join(filters)]
    if toneMap and sourceHdrType in HDR_TYPES and hw.toneMapFilter:
        command += SDR_COLOR_ARGS
    return command + ["-c:v", encoder, "-f", "null", "-"]


class _Tester:
    """Runs one-frame tests a few at a time and remembers why the last one failed."""

    def __init__(self):
        self.semaphore = asyncio.Semaphore(TEST_CONCURRENCY)

    async def passes(self, command: list[str]) -> bool:
        async with self.semaphore:
            code, output = await _run(command)
        if code != 0:
            logger.debug("ffmpeg test failed: %s\n%s", " ".join(command), output.strip()[-500:])
        return code == 0


async def _softwareEncoders(tester: _Tester, listedEncoders: set[str]) -> set[str]:
    """The first software encoder per target codec that encodes a frame."""
    working = set()
    for names in SOFTWARE_ENCODERS.values():
        for encoder in names:
            if encoder not in listedEncoders:
                continue
            command = _testCommand(assumedHardware("cpu"), encoder=encoder, source=SDR_SOURCE)
            if await tester.passes(command):
                working.add(encoder)
                break
    return working


async def _toneMapCandidates(
    tester: _Tester,
    hw: HardwareInfo,
    listedFilters: set[str],
    skipped: frozenset = frozenset(),
    hdrSample: Optional[str] = None,
) -> list[str]:
    """
    Tone mapping candidates of the kind that work, best first, leaving out skipped ones.

    On a GPU each candidate runs the way playback runs it. hdrSample, an HDR10 HEVC file, is
    decoded on the GPU when it decodes HEVC, and the frames end in the GPU's own encoder. A
    chain that only works when FFmpeg can convert frames in system memory fails here as it
    would while playing.
    """
    gpuEncoder = next(
        (e for names in HARDWARE_ENCODERS.get(hw.kind, {}).values() for e in names if e in hw.encoders), None
    )
    fileSource = hdrSample if hdrSample and "hevc" in hw.decoders else None
    candidates = []
    for candidate in TONE_MAP_PREFERENCE[hw.kind]:
        needed = TONE_MAP_FILTERS.get(candidate, (candidate,))
        if candidate in skipped or not all(name in listedFilters for name in needed):
            continue
        if candidate == "lut3d":
            await asyncio.to_thread(toneMapLutPath, PQ_TRANSFER)
        candidates.append(candidate)

    async def works(candidate: str) -> bool:
        probe = replace(hw, filters=hw.filters | set(TONE_MAP_FILTERS.get(candidate, (candidate,))))
        probe.toneMapFilter = candidate
        command = _testCommand(
            probe,
            encoder=gpuEncoder or PASSTHROUGH_ENCODER,
            source=fileSource or HDR_SOURCE,
            sourceIsFile=fileSource is not None,
            sourceCodec="hevc" if fileSource else None,
            sourceHdrType="HDR10",
            sourcePixFmt="yuv420p10le",
            toneMap=True,
        )
        return await tester.passes(command)

    results = await asyncio.gather(*(works(candidate) for candidate in candidates))
    return [candidate for candidate, ok in zip(candidates, results) if ok]


async def _makeDecodeSamples(tester: _Tester, folder: str, listedEncoders: set[str]) -> dict[str, str]:
    """
    One-frame sample files per codec in DECODE_SAMPLES, made with software encoders, and an
    HDR10 HEVC frame with mastering metadata under HDR_SAMPLE for the tone mapping tests.
    """

    async def make(codec: str, encoder: str, pixFmt: str) -> Optional[str]:
        if encoder not in listedEncoders and not (codec == "av1" and "libaom-av1" in listedEncoders):
            return None
        if encoder not in listedEncoders:
            encoder = "libaom-av1"
        path = os.path.join(folder, f"{codec}.mkv")
        command = [FFMPEG, "-hide_banner", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", SDR_SOURCE]
        command += ["-frames:v", "1", "-pix_fmt", pixFmt, "-c:v", encoder]
        if encoder == "libx265":
            command += ["-x265-params", "log-level=error"]
        command += ["-y", path]
        return path if await tester.passes(command) else None

    async def makeHdr() -> Optional[str]:
        if "libx265" not in listedEncoders:
            return None
        path = os.path.join(folder, f"{HDR_SAMPLE}.mkv")
        command = [FFMPEG, "-hide_banner", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", HDR_SOURCE]
        command += ["-frames:v", "1", "-c:v", "libx265", "-x265-params", HDR10_X265_PARAMS, "-y", path]
        return path if await tester.passes(command) else None

    paths, hdr = await asyncio.gather(
        asyncio.gather(*(make(codec, *spec) for codec, spec in DECODE_SAMPLES.items())), makeHdr()
    )
    samples = {codec: path for codec, path in zip(DECODE_SAMPLES, paths) if path}
    if hdr:
        samples[HDR_SAMPLE] = hdr
    return samples


async def _testGpu(
    tester: _Tester,
    kind: str,
    device: str,
    listedEncoders: set[str],
    listedDecoders: set[str],
    listedFilters: set[str],
    samples: dict[str, str],
) -> HardwareInfo:
    """Test every encoder, decoder and filter of one GPU and return what works."""
    domain = KIND_DOMAINS[kind]
    base = HardwareInfo(kind=kind, device=device, filters={f for f in SOFTWARE_FILTERS if f in listedFilters})

    candidates = [e for names in HARDWARE_ENCODERS[kind].values() for e in names if e in listedEncoders]
    encoderResults = await asyncio.gather(
        *(
            tester.passes(_testCommand(replace(base, encoders={encoder}), encoder=encoder, source=SDR_SOURCE))
            for encoder in candidates
        )
    )
    encoders = {encoder for encoder, ok in zip(candidates, encoderResults) if ok}
    if not encoders:
        return replace(base)

    decodeCodecs = [
        codec
        for codec in DECODE_SAMPLES
        if codec in samples and (codec in listedDecoders or codec in SOFTWARE_DECODERS)
    ]

    async def decodes(codec: str) -> bool:
        probe = replace(base, decoders={codec})
        command = _testCommand(
            probe,
            encoder=PASSTHROUGH_ENCODER,
            source=samples[codec],
            sourceIsFile=True,
            sourceCodec=codec,
            sourcePixFmt=DECODE_SAMPLES[codec][1],
        )
        return await tester.passes(command)

    decodeResults = await asyncio.gather(*(decodes(codec) for codec in decodeCodecs))
    decoders = {codec for codec, ok in zip(decodeCodecs, decodeResults) if ok}

    filters = set(base.filters)
    scaleFilter = SCALE_FILTERS[domain]
    if scaleFilter in listedFilters:
        encoder = next(encoder for encoder in candidates if encoder in encoders)
        probe = replace(base, encoders={encoder}, filters=filters | {scaleFilter})
        if await tester.passes(_testCommand(probe, encoder=encoder, source=SDR_SOURCE, targetHeight=120)):
            filters.add(scaleFilter)

    info = HardwareInfo(kind=kind, device=device, encoders=encoders, decoders=decoders, filters=filters)
    skipped = frozenset()
    if "libplacebo" in listedFilters and "libplacebo" in TONE_MAP_PREFERENCE[kind]:
        note = vulkanNote(await vulkanDevices(), kind, dockerDesktopHost())
        if note:
            skipped = frozenset({"libplacebo"})
            info.notes.append(note)
    toneMaps = await _toneMapCandidates(tester, info, listedFilters, skipped, samples.get(HDR_SAMPLE))
    for candidate in toneMaps:
        info.filters |= set(TONE_MAP_FILTERS.get(candidate, (candidate,)))
    info.toneMapFilter = toneMaps[0] if toneMaps else None
    info.dolbyVisionFilter, info.vulkanDevice = await _dolbyVisionCandidate(tester, info, listedFilters)
    if kind == "nvidia":
        sessionEncoder = next((name for name in ("h264_nvenc", "hevc_nvenc", "av1_nvenc") if name in encoders), None)
        if sessionEncoder:
            info.encoderSessionLimit = await measuredSessionLimit(sessionEncoder)
    return info


async def _testCpu(tester: _Tester, listedDecoders: set[str], listedFilters: set[str]) -> HardwareInfo:
    filters = {f for f in SOFTWARE_FILTERS if f in listedFilters}
    decoders = {codec for codec, names in SOFTWARE_DECODERS.items() if any(n in listedDecoders for n in names)}
    info = HardwareInfo(kind="cpu", decoders=decoders, filters=filters)
    toneMaps = await _toneMapCandidates(tester, info, listedFilters)
    info.filters = filters | {name for c in toneMaps for name in TONE_MAP_FILTERS.get(c, (c,))}
    info.toneMapFilter = toneMaps[0] if toneMaps else None
    info.dolbyVisionFilter, info.vulkanDevice = await _dolbyVisionCandidate(tester, info, listedFilters)
    return info


def dolbyVisionTestCommand(vulkanDevice: str) -> list[str]:
    """One HDR10 frame through the Dolby Vision filter on a software Vulkan device."""
    return [
        FFMPEG,
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        "error",
        "-init_hw_device",
        f"vulkan=vk:{vulkanDevice}",
        "-filter_hw_device",
        "vk",
        "-f",
        "lavfi",
        "-i",
        HDR_SOURCE,
        "-frames:v",
        "1",
        "-vf",
        DOLBY_VISION_TO_HDR10,
        "-f",
        "null",
        "-",
    ]


async def _dolbyVisionCandidate(
    tester: _Tester, info: HardwareInfo, listedFilters: set[str]
) -> tuple[Optional[str], Optional[str]]:
    """
    How this host applies Dolby Vision RPUs with the Vulkan device it runs on, see the module
    docstring. libplacebo tone mapping on a GPU covers it, also on a VAAPI GPU that tone maps
    with another filter but passed the libplacebo test, otherwise the first Vulkan device
    that passes a test frame does, GPUs before software devices, with the frames passed in
    system memory.
    """
    if "libplacebo" not in listedFilters:
        return None, None
    # libplacebo passing its tone mapping test on a VAAPI GPU proves the same Vulkan device,
    # derived from the GPU, takes the RPU step too, so the encoder stays on the GPU.
    if info.toneMapFilter == "libplacebo" or (KIND_DOMAINS.get(info.kind) == "vaapi" and "libplacebo" in info.filters):
        return DOLBY_VISION_GPU, None
    devices = list(enumerate(await vulkanDevices()))
    devices.sort(key=lambda entry: entry[1].software)
    for index, _device in devices:
        if await tester.passes(dolbyVisionTestCommand(str(index))):
            return DOLBY_VISION_SOFTWARE, str(index)
    return None, None


@dataclass
class VulkanDevice:
    name: str
    # Vulkan's physical device type as the driver reports it, such as discrete, integrated or software.
    deviceType: str
    # PCI device ID, the same number sysfs gives for the GPU behind a render node.
    deviceId: Optional[int] = None

    @property
    def software(self) -> bool:
        return self.deviceType in ("software", "cpu")


VULKAN_DEVICE_LINE = re.compile(r"^\s*\[Vulkan @ [^\]]*\]\s+\d+: (.+) \((\w+)\) \((0x[0-9a-fA-F]+)\)\s*$")


def parseVulkanDevices(output: str) -> list[VulkanDevice]:
    """The devices from the GPU listing ffmpeg prints at verbose level when it opens Vulkan."""
    devices = []
    for line in output.splitlines():
        match = VULKAN_DEVICE_LINE.match(line)
        if match:
            devices.append(VulkanDevice(match.group(1).strip(), match.group(2).lower(), int(match.group(3), 16)))
    return devices


async def vulkanDevices() -> list[VulkanDevice]:
    """The Vulkan devices ffmpeg sees, empty when Vulkan can't be opened at all."""
    command = [FFMPEG, "-hide_banner", "-nostdin", "-loglevel", "verbose", "-init_hw_device", "vulkan=vk"]
    command += ["-f", "lavfi", "-i", "nullsrc=s=16x16", "-frames:v", "1", "-f", "null", "-"]
    _code, output = await _run(command, LIST_TIMEOUT_SECONDS)
    return parseVulkanDevices(output)


def vulkanNote(devices: list[VulkanDevice], kind: str, host: Optional[str]) -> Optional[str]:
    """Why libplacebo is left out, or None when a GPU Vulkan device is there."""
    if any(not device.software for device in devices):
        return None
    if kind == "nvidia" and host == "windows":
        return (
            "Docker Desktop on Windows gives containers NVIDIA's CUDA, NVENC and NVDEC but no Vulkan driver, "
            "so libplacebo could only run on a software Vulkan device that is slower than the CPU tone mapper. "
            "HDR is tone mapped on the CPU from a lookup table instead. A Linux host with the NVIDIA driver "
            "runs libplacebo on the GPU."
        )
    if devices:
        names = ", ".join(device.name.split(" (")[0] for device in devices)
        return (
            f"libplacebo found only software Vulkan ({names}), which is slower than the CPU tone mapper, "
            "so HDR is tone mapped on the CPU from a lookup table."
        )
    if kind == "nvidia":
        return (
            "libplacebo could not open a Vulkan device. Start the container with docker-compose.gpu-nvidia.yml, "
            "which adds the graphics capability that mounts the NVIDIA Vulkan driver."
        )
    if kind in ("intel", "amd"):
        return "libplacebo could not open a Vulkan device on this GPU, so HDR is tone mapped another way."
    return None


# Most encodes the session limit test opens at once. Consumer NVIDIA drivers cap NVENC
# sessions per system well below this, professional cards have no cap.
SESSION_TEST_MAX = 24
SESSION_TEST_SECONDS = 1
# Test encodes the binary search runs, one per halving of 0 to SESSION_TEST_MAX.
SESSION_TEST_RUNS = SESSION_TEST_MAX.bit_length()


async def _sessionsOpen(encoder: str, count: int) -> bool:
    """
    Whether count encodes open together. One FFmpeg process splits a test picture into count
    outputs on the encoder. FFmpeg frees its encoders only when it exits, so every session that
    opened is still open when the last one opens, and the run fails if the driver refuses any.
    """
    labels = "".join(f"[s{index}]" for index in range(count))
    command = [FFMPEG, "-hide_banner", "-nostdin", "-loglevel", "error", "-t", str(SESSION_TEST_SECONDS)]
    command += ["-f", "lavfi", "-i", "color=s=256x144:r=30", "-filter_complex", f"[0:v]split={count}{labels}"]
    for index in range(count):
        command += ["-map", f"[s{index}]", "-c:v", encoder, "-f", "null", "-"]
    code, _output = await _run(command)
    return code == 0


async def encoderSessionLimit(encoder: str, activeElsewhere: int = 0) -> Optional[int]:
    """
    How many encodes the driver runs at once, found by a binary search for the largest number
    of sessions that open together. activeElsewhere adds sessions other containers held during
    the test. None when the encoder does not open at all or every test count opened.
    """
    opened, refused = 0, SESSION_TEST_MAX + 1
    while refused - opened > 1:
        count = (opened + refused) // 2
        if await _sessionsOpen(encoder, count):
            opened = count
        else:
            refused = count
    if opened == 0 or opened >= SESSION_TEST_MAX:
        return None
    return opened + activeElsewhere


# Held while a container runs the session limit test, so tests in containers that start
# together do not take each other's sessions and count too few.
SESSION_TEST_LOCK = "gpu:sessiontestlock"
SESSION_TEST_LOCK_SECONDS = SESSION_TEST_RUNS * TEST_TIMEOUT_SECONDS


async def measuredSessionLimit(encoder: str, client=None) -> Optional[int]:
    """encoderSessionLimit run under SESSION_TEST_LOCK, counting the slots live encodes hold."""
    from app.services.playback import encoder_sessions

    if client is None:
        from app.core.cache import getCacheClient

        client = await getCacheClient()
    token = os.urandom(8).hex()
    held = False
    if client is not None:
        deadline = asyncio.get_running_loop().time() + SESSION_TEST_LOCK_SECONDS * 2
        while not held and asyncio.get_running_loop().time() < deadline:
            try:
                held = bool(await client.set(SESSION_TEST_LOCK, token, nx=True, ex=SESSION_TEST_LOCK_SECONDS))
            except Exception:
                break
            if not held:
                await asyncio.sleep(0.5)
    try:
        return await encoderSessionLimit(encoder, await encoder_sessions.activeSessions(client))
    finally:
        if held:
            try:
                if await client.get(SESSION_TEST_LOCK) in (token, token.encode()):
                    await client.delete(SESSION_TEST_LOCK)
            except Exception:
                pass


def _gpuNotes(info: HardwareInfo) -> list[str]:
    """Plain-language notes on what a working GPU leaves to the CPU."""
    notes = []
    for codec in TARGET_CODECS:
        if not any(encoder in info.encoders for encoder in HARDWARE_ENCODERS[info.kind].get(codec, ())):
            notes.append(
                f"The GPU cannot encode {CODEC_LABELS[codec]}, so {CODEC_LABELS[codec]} is encoded on the CPU."
            )
    missingDecode = [CODEC_LABELS[codec] for codec in ("h264", "hevc", "av1") if codec not in info.decoders]
    if missingDecode:
        notes.append(f"The GPU cannot decode {', '.join(missingDecode)}, so those sources are decoded on the CPU.")
    domain = KIND_DOMAINS[info.kind]
    if SCALE_FILTERS[domain] not in info.filters:
        notes.append("The GPU scaler did not pass its test, so resizing runs on the CPU.")
    explained = any("libplacebo" in note for note in info.notes)
    if info.toneMapFilter and info.toneMapFilter not in GPU_TONE_MAPS and not explained:
        notes.append("HDR tone mapping runs on the CPU because no GPU tone mapping filter passed its test.")
    if info.encoderSessionLimit:
        notes.append(
            f"The GPU driver runs at most {info.encoderSessionLimit} encodes at once. Conversions past that "
            "are encoded on the CPU."
        )
    return notes


async def _probeHardware() -> HardwareInfo:
    versionCode, _ = await _run([FFMPEG, "-hide_banner", "-version"], LIST_TIMEOUT_SECONDS)
    if versionCode != 0:
        return HardwareInfo(kind="cpu", notes=["ffmpeg is not installed, so video cannot be converted."])
    listedEncoders, listedDecoders, listedFilters = await asyncio.gather(
        _listed("-encoders"), _listed("-decoders"), _listed("-filters")
    )
    tester = _Tester()
    notes: list[str] = []
    softwareEncoders = await _softwareEncoders(tester, listedEncoders)

    candidates: list[tuple[str, str]] = []
    if await nvidiaPresent():
        candidates.append(("nvidia", "0"))
    nodes = renderNodes()
    if len(nodes) > 1:
        nodes = withGpuTypes(nodes, await vulkanDevices())
    # The first GPU that encodes is used, so a graphics card is tried before built-in graphics.
    for node in sorted(nodes, key=gpuPreference):
        if not node.accessible:
            notes.append(
                f"The GPU at {node.path} is present but user {os.getuid()} cannot open it. "
                "Start the container with docker-compose.gpu-intel-amd.yml so it joins the render group."
            )
            continue
        vendor = node.vendor or vendorFromDriver(await vainfoDriver(node.path))
        if vendor in ("intel", "amd"):
            candidates.append((vendor, node.path))

    info: Optional[HardwareInfo] = None
    if candidates:
        with tempfile.TemporaryDirectory(prefix="kinora-hwtest-") as folder:
            samples = await _makeDecodeSamples(tester, folder, listedEncoders)
            for kind, device in candidates:
                tested = await _testGpu(tester, kind, device, listedEncoders, listedDecoders, listedFilters, samples)
                if tested.encoders:
                    info = tested
                    notes += tested.notes
                    break
                if kind == "nvidia":
                    notes.append(
                        "An NVIDIA GPU is visible but its test encode failed. Check that the NVIDIA Container "
                        "Toolkit is installed and the driver supports NVENC."
                    )
                else:
                    notes.append(
                        f"The {VENDOR_LABELS[kind]} GPU at {device} did not pass a test encode. Check that the host "
                        "has its graphics driver loaded."
                    )

    if info is None:
        info = await _testCpu(tester, listedDecoders, listedFilters)
        if not candidates and not nodes:
            notes.append(
                "No GPU found. Add docker-compose.gpu-nvidia.yml to use an NVIDIA GPU, or "
                "docker-compose.gpu-intel-amd.yml to use an Intel or AMD GPU."
            )
        host = dockerDesktopHost()
        if host == "windows":
            notes.append("Docker Desktop on Windows can only pass through NVIDIA GPUs.")
        elif host == "macos":
            notes.append("Docker Desktop on macOS cannot pass a GPU through, so video is converted on the CPU.")
    else:
        notes += _gpuNotes(info)

    info.encoders |= softwareEncoders
    for codec in TARGET_CODECS:
        if not any(e in info.encoders for e in SOFTWARE_ENCODERS[codec]) and not any(
            e in info.encoders for e in HARDWARE_ENCODERS.get(info.kind, {}).get(codec, ())
        ):
            notes.append(
                f"No {CODEC_LABELS[codec]} encoder works, so video cannot be converted to {CODEC_LABELS[codec]}."
            )
    if info.toneMapFilter is None:
        notes.append("No tone mapping filter works, so HDR video shows washed out colors on SDR screens.")
    if info.dolbyVisionFilter == DOLBY_VISION_SOFTWARE:
        notes.append(
            "Dolby Vision profile 5 is turned into HDR10 by libplacebo on Vulkan device "
            f"{info.vulkanDevice} in system memory, then tone mapped like HDR10 where the screen needs SDR."
        )
    elif info.dolbyVisionFilter is None:
        notes.append(
            "libplacebo has no working Vulkan device, so converted Dolby Vision profile 5 video shows wrong colors."
        )
    info.notes = notes
    return info


_cachedInfo: Optional[HardwareInfo] = None
_detectLock: Optional[asyncio.Lock] = None


VULKAN_DRIVER_FOLDERS = ("/etc/vulkan/icd.d", "/usr/share/vulkan/icd.d", "/usr/local/share/vulkan/icd.d")
DPKG_STATUS = "/var/lib/dpkg/status"


async def hardwareFingerprint() -> str:
    """
    What detection depends on, read without running a test. That is the FFmpeg build, the
    NVIDIA GPUs and driver, the render nodes, the Vulkan drivers, the WSL GPU device, the
    driver capabilities the container was given, the image's installed packages, which hold
    the VAAPI, Quick Sync and OpenCL runtimes, and this module, so an update that changes how
    detection tests runs it again.
    """
    parts = []
    for path in (DPKG_STATUS, __file__):
        try:
            parts.append(hashlib.sha256(Path(path).read_bytes()).hexdigest())
        except OSError:
            parts.append(f"no {path}")
    code, output = await _run([FFMPEG, "-hide_banner", "-version"], LIST_TIMEOUT_SECONDS)
    parts.append(output.strip() if code == 0 else "no ffmpeg")
    code, output = await _run(
        ["nvidia-smi", "--query-gpu=uuid,driver_version", "--format=csv,noheader"], LIST_TIMEOUT_SECONDS
    )
    parts.append(output.strip() if code == 0 else "no nvidia-smi")
    parts.extend(f"{node.path} {node.vendor} {node.accessible} {node.deviceId}" for node in renderNodes())
    for folder in VULKAN_DRIVER_FOLDERS:
        try:
            parts.extend(sorted(os.path.join(folder, name) for name in os.listdir(folder)))
        except OSError:
            pass
    parts.append(f"dxg {os.path.exists('/dev/dxg')}")
    parts.append(f"capabilities {os.environ.get('NVIDIA_DRIVER_CAPABILITIES', '')}")
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:32]


async def _cacheKey() -> str:
    """
    Per set of devices and drivers a container sees. A recreated container finds the result
    its predecessor stored, and containers that see the same hardware share one.
    """
    return CACHE_KEY_PREFIX + await hardwareFingerprint()


async def detectHardware(refresh: bool = False) -> HardwareInfo:
    """
    The GPU this container converts video with, tested once and cached in the process and
    in Dragonfly. refresh runs the tests again.
    """
    global _cachedInfo, _detectLock
    if not refresh and _cachedInfo is not None:
        return _cachedInfo
    if _detectLock is None:
        _detectLock = asyncio.Lock()
    async with _detectLock:
        if not refresh and _cachedInfo is not None:
            return _cachedInfo
        key = await _cacheKey()
        if not refresh:
            cached = await cacheGet(key)
            if isinstance(cached, dict) and cached.get("kind") in KINDS:
                _cachedInfo = HardwareInfo.fromDict(cached)
                return _cachedInfo
        info = await _probeHardware()
        logger.info(
            "Video hardware is %s with encoders %s and tone mapping %s",
            info.kind,
            ", ".join(sorted(info.encoders)) or "none",
            info.toneMapFilter or "none",
        )
        _cachedInfo = info
        await cacheSet(key, info.toDict(), expire=CACHE_TTL_SECONDS)
        return info
