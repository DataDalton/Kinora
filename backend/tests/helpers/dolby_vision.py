"""
Dolby Vision profile 5 test material made from scratch.

ffmpeg writes Dolby Vision only when the frames it encodes already carry Dolby Vision
metadata, so it cannot make a profile 5 file from a test pattern by itself. This helper
does the parts ffmpeg lacks:
- profile5Rpu writes one RPU NAL unit the way ffmpeg's dovi_rpudec reads it, with an
  identity reshaping curve and the IPT matrices profile 5 uses
- iptFrame converts a BT.2020 linear light picture to the full range IPTPQc2 base layer
  a profile 5 stream carries
- injectRpu appends the RPU to every access unit of an Annex B HEVC stream

makeProfile5Sample encodes the base layer with libx265, injects the RPU, then lets ffmpeg
decode that stream, which attaches the RPU to each frame, and encode it again with
-dolbyvision 1. That second encode writes the RPU and the Dolby Vision configuration record
of the container itself, so the result is a profile 5 file ffprobe and players recognise.
The MP4 muxer writes that record only with -strict unofficial.
"""

import os
import subprocess
from typing import Callable, List, Optional

import numpy as np

FFMPEG = "ffmpeg"

# Matrix from linear BT.2020 RGB to LMS without crosstalk, the inverse of libplacebo's
# Dolby Vision LMS to RGB matrix.
LMS_TO_RGB = np.array(
    [
        [3.06441879, -2.16597676, 0.10155818],
        [-0.65612108, 1.78554118, -0.12943749],
        [0.01736321, -0.04725154, 1.03004253],
    ]
)
RGB_TO_LMS = np.linalg.inv(LMS_TO_RGB)
# Profile 5 RPU matrices in their stored fixed point form. ycc_to_rgb maps IPT to PQ coded
# LMS in units of 1/8192, rgb_to_lms removes the crosstalk in units of 1/16384, and the
# offsets centre P and T in units of 1/2^28.
YCC_TO_RGB_COEFS = (8192, 799, 1681, 8192, -933, 1091, 8192, 267, -5545)
YCC_TO_RGB_OFFSETS = (0, 1 << 27, 1 << 27)
RGB_TO_LMS_COEFS = (17081, -349, -349, -349, 17081, -349, -349, -349, 17081)
# PQ code of the mastering display peak in 12 bits. 3079 is 1000 nits.
SOURCE_MAX_PQ = 3079
COEF_LOG2_DENOM = 23
BL_BIT_DEPTH = 10

PQ_M1 = 2610 / 16384
PQ_M2 = 2523 / 4096 * 128
PQ_C1 = 3424 / 4096
PQ_C2 = 2413 / 4096 * 32
PQ_C3 = 2392 / 4096 * 32


class BitWriter:
    def __init__(self):
        self.bits: List[int] = []

    def put(self, value: int, count: int) -> None:
        for shift in range(count - 1, -1, -1):
            self.bits.append((value >> shift) & 1)

    def ue(self, value: int) -> None:
        code = value + 1
        length = code.bit_length()
        self.put(0, length - 1)
        self.put(code, length)

    def se(self, value: int) -> None:
        self.ue(2 * value - 1 if value > 0 else -2 * value)

    def align(self) -> None:
        while len(self.bits) % 8:
            self.bits.append(0)

    def bytes(self) -> bytes:
        self.align()
        out = bytearray()
        for index in range(0, len(self.bits), 8):
            byte = 0
            for bit in self.bits[index : index + 8]:
                byte = (byte << 1) | bit
            out.append(byte)
        return bytes(out)


def crc32Mpeg2(data: bytes) -> int:
    """CRC-32 with polynomial 0x04C11DB7, not reflected, initial value all ones, no final xor."""
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) if crc & 0x80000000 else (crc << 1)
            crc &= 0xFFFFFFFF
    return crc


def escapeEmulation(payload: bytes) -> bytes:
    """Insert emulation prevention bytes, so no start code appears inside a NAL unit."""
    out = bytearray()
    zeros = 0
    for byte in payload:
        if zeros >= 2 and byte <= 3:
            out.append(3)
            zeros = 0
        out.append(byte)
        zeros = zeros + 1 if byte == 0 else 0
    return bytes(out)


def _identityCurve(writer: BitWriter) -> None:
    """One polynomial piece from code 0 to the top code, mapping x to x."""
    writer.ue(0)  # mapping_idc polynomial
    writer.ue(0)  # poly_order_minus1, so first order
    writer.put(0, 1)  # linear_interp_flag
    for integer in (0, 1):
        writer.se(integer)
        writer.put(0, COEF_LOG2_DENOM)


def profile5Rpu() -> bytes:
    """One Dolby Vision profile 5 RPU as an HEVC NAL unit of type 62, without a start code."""
    writer = BitWriter()
    writer.put(2, 6)  # rpu_type
    writer.put(18, 11)  # rpu_format
    writer.put(0, 4)  # vdr_rpu_profile
    writer.put(0, 4)  # vdr_rpu_level
    writer.put(1, 1)  # vdr_seq_info_present_flag
    writer.put(0, 1)  # chroma_resampling_explicit_filter_flag
    writer.put(0, 2)  # coefficient_data_type fixed point
    writer.ue(COEF_LOG2_DENOM)
    writer.put(1, 2)  # vdr_rpu_normalized_idc
    writer.put(1, 1)  # bl_video_full_range_flag, which marks profile 5
    writer.ue(BL_BIT_DEPTH - 8)
    writer.ue(2)  # el_bit_depth_minus8
    writer.ue(4)  # vdr_bit_depth_minus8
    writer.put(0, 1)  # spatial_resampling_filter_flag
    writer.put(0, 3)  # reserved_zero_3bits
    writer.put(0, 1)  # el_spatial_resampling_filter_flag
    writer.put(1, 1)  # disable_residual_flag
    writer.put(1, 1)  # vdr_dm_metadata_present_flag
    writer.put(0, 1)  # use_prev_vdr_rpu_flag
    writer.ue(0)  # vdr_rpu_id
    writer.ue(0)  # mapping_color_space
    writer.ue(0)  # mapping_chroma_format_idc
    top = (1 << BL_BIT_DEPTH) - 1
    for _component in range(3):
        writer.ue(0)  # num_pivots_minus_2
        writer.put(0, BL_BIT_DEPTH)
        writer.put(top, BL_BIT_DEPTH)
    writer.ue(0)  # num_x_partitions_minus1
    writer.ue(0)  # num_y_partitions_minus1
    for _component in range(3):
        _identityCurve(writer)
    writer.ue(0)  # affected_dm_metadata_id
    writer.ue(0)  # current_dm_metadata_id
    writer.ue(0)  # scene_refresh_flag
    for coef in YCC_TO_RGB_COEFS:
        writer.put(coef & 0xFFFF, 16)
    for offset in YCC_TO_RGB_OFFSETS:
        writer.put(offset, 32)
    for coef in RGB_TO_LMS_COEFS:
        writer.put(coef & 0xFFFF, 16)
    writer.put(65535, 16)  # signal_eotf
    writer.put(0, 16)  # signal_eotf_param0
    writer.put(0, 16)  # signal_eotf_param1
    writer.put(0, 32)  # signal_eotf_param2
    writer.put(12, 5)  # signal_bit_depth
    writer.put(0, 2)  # signal_color_space
    writer.put(0, 2)  # signal_chroma_format
    writer.put(1, 2)  # signal_full_range_flag
    writer.put(0, 12)  # source_min_pq
    writer.put(SOURCE_MAX_PQ, 12)  # source_max_pq
    writer.put(42, 10)  # source_diagonal
    writer.ue(0)  # num_ext_blocks
    body = writer.bytes()
    crc = crc32Mpeg2(body)
    rbsp = bytes([0x19]) + body + crc.to_bytes(4, "big") + bytes([0x80])
    return bytes([62 << 1, 1]) + escapeEmulation(rbsp)


def pqEncode(linear: np.ndarray) -> np.ndarray:
    """PQ code values from linear light, where 1.0 is 10000 nits."""
    power = np.power(np.clip(linear, 0, 1), PQ_M1)
    return np.power((PQ_C1 + PQ_C2 * power) / (1 + PQ_C3 * power), PQ_M2)


def iptFrame(rgbNits: np.ndarray) -> np.ndarray:
    """
    The IPTPQc2 planes of a picture given as linear BT.2020 RGB in nits, shape (h, w, 3),
    as full range 10-bit 4:4:4 planes of shape (3, h, w).
    """
    linear = rgbNits / 10000.0
    crosstalk = np.array(RGB_TO_LMS_COEFS, dtype=float).reshape(3, 3) / 16384
    lms = linear @ (crosstalk @ RGB_TO_LMS).T
    lmsPq = pqEncode(lms)
    toLms = np.array(YCC_TO_RGB_COEFS, dtype=float).reshape(3, 3) / 8192
    offsets = np.array(YCC_TO_RGB_OFFSETS, dtype=float) / (1 << 28)
    ipt = lmsPq @ np.linalg.inv(toLms).T + offsets
    codes = np.clip(np.round(ipt * 1023), 0, 1023).astype(np.uint16)
    return np.moveaxis(codes, 2, 0)


def yuv420Bytes(planes: np.ndarray) -> bytes:
    """Little-endian yuv420p10le bytes from three 4:4:4 planes, averaging chroma over 2x2 blocks."""
    luma = planes[0]
    chroma = []
    for plane in planes[1:]:
        height, width = plane.shape
        blocks = plane.reshape(height // 2, 2, width // 2, 2).astype(np.uint32).mean(axis=(1, 3))
        chroma.append(np.round(blocks).astype(np.uint16))
    return b"".join(part.astype("<u2").tobytes() for part in [luma, *chroma])


def colorBars(width: int, height: int) -> np.ndarray:
    """
    Linear BT.2020 RGB in nits. The top half holds bars of white, red, green, blue, yellow,
    cyan and magenta at moderate levels, the bottom half a grey ramp up to 1000 nits.
    """
    picture = np.zeros((height, width, 3))
    bars = [(1, 1, 1), (1, 0.1, 0.1), (0.1, 1, 0.1), (0.1, 0.1, 1), (1, 1, 0.1), (0.1, 1, 1), (1, 0.1, 1)]
    barWidth = width // len(bars)
    for index, color in enumerate(bars):
        picture[: height // 2, index * barWidth : (index + 1) * barWidth] = np.array(color) * 100
    ramp = np.linspace(0, 1000, width)
    picture[height // 2 :] = ramp[None, :, None]
    return picture


def splitAccessUnits(stream: bytes) -> List[bytes]:
    """NAL units of an Annex B stream with their start codes removed."""
    units = []
    position = stream.find(b"\x00\x00\x01")
    while position != -1:
        start = position + 3
        following = stream.find(b"\x00\x00\x01", start)
        end = len(stream) if following == -1 else following
        unit = stream[start:end]
        if following != -1 and unit.endswith(b"\x00"):
            unit = unit.rstrip(b"\x00")
        units.append(unit)
        position = following
    return units


def injectRpu(stream: bytes, rpu: bytes) -> bytes:
    """
    The stream with the RPU NAL unit after the last slice of every picture. A picture ends
    where the next one starts, at an access unit delimiter, parameter set, prefix SEI or a
    slice with first_slice_segment_in_pic_flag set.
    """
    units = splitAccessUnits(stream)
    out = bytearray()
    seenSlice = False
    for unit in units:
        nalType = (unit[0] >> 1) & 0x3F
        startsPicture = nalType in (32, 33, 34, 35, 39) or (nalType < 32 and unit[2] & 0x80)
        if seenSlice and startsPicture:
            out += b"\x00\x00\x00\x01" + rpu
            seenSlice = False
        out += b"\x00\x00\x00\x01" + unit
        if nalType < 32:
            seenSlice = True
    if seenSlice:
        out += b"\x00\x00\x00\x01" + rpu
    return bytes(out)


def _run(args: List[str], data: Optional[bytes] = None) -> bytes:
    result = subprocess.run(args, input=data, capture_output=True, timeout=300)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode(errors="replace")[-2000:])
    return result.stdout


def makeProfile5Sample(
    folder: str,
    *,
    width: int = 640,
    height: int = 360,
    frames: int = 24,
    picture: Optional[Callable[[int, int], np.ndarray]] = None,
    container: str = "mp4",
    ffmpeg: str = FFMPEG,
) -> str:
    """Write a Dolby Vision profile 5 file into folder and return its path. Intermediate files are removed."""
    rgb = (picture or colorBars)(width, height)
    frame = yuv420Bytes(iptFrame(rgb))
    base = os.path.join(folder, "dv5-base.hevc")
    _run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "yuv420p10le",
            "-s",
            f"{width}x{height}",
            "-r",
            "24",
            "-i",
            "-",
            "-c:v",
            "libx265",
            "-x265-params",
            "log-level=error:range=full:colorprim=2:transfer=2:colormatrix=2",
            "-f",
            "hevc",
            base,
        ],
        frame * frames,
    )
    with open(base, "rb") as handle:
        injected = injectRpu(handle.read(), profile5Rpu())
    withRpu = os.path.join(folder, "dv5-rpu.hevc")
    with open(withRpu, "wb") as handle:
        handle.write(injected)
    output = os.path.join(folder, f"dv5.{container}")
    _run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-r",
            "24",
            "-i",
            withRpu,
            "-c:v",
            "libx265",
            "-dolbyvision",
            "1",
            "-x265-params",
            "log-level=error:vbv-maxrate=8000:vbv-bufsize=16000",
            "-color_range",
            "pc",
            "-strict",
            "unofficial",
            output,
        ]
    )
    for intermediate in (base, withRpu):
        os.remove(intermediate)
    return output
