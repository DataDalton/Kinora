"""
Thumbnail sheets of a Dolby Vision profile 5 file.

Profile 5 has no HDR10 base layer. Its pictures are IPTPQc2 coded, so a plain decode shows
green and purple where the source has red, green and blue. The sample from
tests.helpers.dolby_vision shows colour bars, and the sheet is made with the same command the
stream service runs, on the CPU with libplacebo on a software Vulkan device. The bars must
keep their colours, and the same sheet made without the Vulkan device must not.
"""

import shutil
import subprocess

import pytest

from app.services import ffmpeg_hardware as fh
from app.services.ffmpeg_hardware import HardwareInfo
from app.services.media_analysis import thumbnails
from tests.helpers import dolby_vision

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")

WIDTH = 640
HEIGHT = 360
BAR_COUNT = 7
# Bars of the sample left to right after white.
RED, GREEN, BLUE = 1, 2, 3


def vulkanWorks():
    return subprocess.run(fh.dolbyVisionTestCommand("0"), capture_output=True).returncode == 0


def hardware(dolbyVision):
    return HardwareInfo(
        kind="cpu",
        encoders={"libx264", "libx265"},
        decoders={"h264", "hevc"},
        filters={"scale", "format", "zscale", "tonemap"},
        toneMapFilter="zscale+tonemap",
        dolbyVisionFilter=fh.DOLBY_VISION_SOFTWARE if dolbyVision else None,
        vulkanDevice="0" if dolbyVision else None,
    )


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    folder = tmp_path_factory.mktemp("dv5-thumbnails")
    return dolby_vision.makeProfile5Sample(str(folder), width=WIDTH, height=HEIGHT, frames=72)


def sheetColours(hw, path, folder):
    """The middle colour of the red, green and blue bars on the first tile of the first sheet."""
    layout = thumbnails.layoutFor(3.0, WIDTH, HEIGHT)
    video = {"codec": "hevc", "pixFmt": "yuv420p10le", "hdrType": "DV", "dvProfile": 5, "dvCompatId": 0}
    args = thumbnails.buildCommand(hw, path, str(folder), layout, video, False)
    result = subprocess.run(args, capture_output=True)
    assert result.returncode == 0, result.stderr.decode(errors="replace")[-1000:]
    sheet = str(folder / thumbnails.sheetName(0))
    sheetWidth = layout.tileWidth * layout.columns
    sheetHeight = layout.tileHeight * layout.rows
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", sheet, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        check=True,
        capture_output=True,
    ).stdout
    assert len(raw) == sheetWidth * sheetHeight * 3

    def pixel(x, y):
        offset = (y * sheetWidth + x) * 3
        return tuple(raw[offset : offset + 3])

    barWidth = layout.tileWidth // BAR_COUNT
    y = layout.tileHeight // 4
    return [pixel(bar * barWidth + barWidth // 2, y) for bar in (RED, GREEN, BLUE)]


def primariesHold(red, green, blue):
    return (
        red[0] > 120
        and red[0] > 3 * max(red[1], red[2])
        and green[1] > 120
        and green[1] > 3 * max(green[0], green[2])
        and blue[2] > 120
        and blue[2] > 2 * max(blue[0], blue[1])
    )


def test_a_non_dolby_vision_sheet_keeps_its_hdr_type():
    hw = hardware(dolbyVision=True)
    assert thumbnails.hdrSource(hw, {"hdrType": "HDR10"}) == ("HDR10", False)
    assert thumbnails.hdrSource(hw, {"hdrType": None}) == (None, False)
    assert thumbnails.hdrSource(hw, {"hdrType": "DV", "dvProfile": 8, "dvCompatId": 1}) == ("HDR10", False)
    assert thumbnails.hdrSource(hw, {"hdrType": "DV", "dvProfile": 8, "dvCompatId": 4}) == ("HLG", False)
    assert thumbnails.hdrSource(hw, {"hdrType": "DV", "dvProfile": 5, "dvCompatId": 0}) == ("DV", True)
    assert thumbnails.hdrSource(hardware(dolbyVision=False), {"hdrType": "DV", "dvProfile": 5}) == ("DV", False)


@pytest.mark.skipif(not vulkanWorks(), reason="libplacebo has no Vulkan device here")
def test_profile_5_sheets_show_the_colours_of_the_source(sample, tmp_path):
    (tmp_path / "reshaped").mkdir()
    (tmp_path / "plain").mkdir()
    reshaped = sheetColours(hardware(dolbyVision=True), sample, tmp_path / "reshaped")
    assert primariesHold(*reshaped), reshaped
    plain = sheetColours(hardware(dolbyVision=False), sample, tmp_path / "plain")
    assert not primariesHold(*plain), plain
