"""
Real software conversions with the container's ffmpeg on generated clips. Steps that need a
filter or encoder this ffmpeg lacks are skipped with the missing name as the reason, so the
suite passes on any upstream ffmpeg build and covers more on builds with more filters.
"""

import json
import subprocess
from dataclasses import replace

import pytest

from app.services import ffmpeg_hardware as fh
from app.services import transcoding

CLIP_SECONDS = 5
KEYFRAME_SECONDS = 2


def listed(flag: str) -> set[str]:
    result = subprocess.run(["ffmpeg", "-hide_banner", flag], capture_output=True, text=True)
    return fh.parseListing(result.stdout)


@pytest.fixture(scope="module")
def ffmpegListings():
    try:
        return {"encoders": listed("-encoders"), "filters": listed("-filters")}
    except FileNotFoundError:
        pytest.skip("ffmpeg is not installed in this container")


def requireNames(listing: set[str], *names: str) -> None:
    missing = [name for name in names if name not in listing]
    if missing:
        pytest.skip(f"this ffmpeg lacks {', '.join(missing)}")


@pytest.fixture(scope="module")
def hdrClip(tmp_path_factory, ffmpegListings):
    """A 10-bit HDR10 HEVC clip tagged with BT.2020 primaries and the PQ transfer."""
    requireNames(ffmpegListings["encoders"], "libx265")
    path = tmp_path_factory.mktemp("hdr") / "hdr10.mkv"
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size=640x360:rate=24:duration={CLIP_SECONDS}",
            "-pix_fmt",
            "yuv420p10le",
            "-c:v",
            "libx265",
            "-x265-params",
            "log-level=error:hdr10=1:colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc",
            "-color_primaries",
            "bt2020",
            "-color_trc",
            "smpte2084",
            "-colorspace",
            "bt2020nc",
            str(path),
        ],
        check=True,
    )
    return path


def probeVideo(path) -> dict:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)["streams"][0]


def keyframeTimes(path) -> list[float]:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-skip_frame",
            "nokey",
            "-show_entries",
            "frame=pts_time",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return [round(float(frame["pts_time"]), 3) for frame in json.loads(result.stdout)["frames"]]


def runConversion(source, output, args: fh.FfmpegVideoArgs) -> None:
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", *args.inputArgs, "-i", str(source)]
    command += [*args.filterArgs, *args.encoderArgs, "-an", "-y", str(output)]
    subprocess.run(command, check=True)


async def test_detection_finds_working_software_encoders(monkeypatch):
    monkeypatch.setattr(fh, "_cachedInfo", None)
    info = await fh.detectHardware(refresh=True)
    assert info.kind in fh.KINDS
    assert "libx264" in info.encoders
    if info.kind == "cpu":
        assert info.notes, "a CPU-only container explains how to add a GPU"
    assert info.toneMapFilter is None or info.toneMapFilter in fh.TONE_MAP_PREFERENCE[info.kind]


@pytest.mark.parametrize("toneMapFilter", ["zscale+tonemap", "lut3d"])
def test_hdr10_hevc_is_tone_mapped_to_8_bit_h264(tmp_path, hdrClip, ffmpegListings, toneMapFilter):
    requireNames(ffmpegListings["filters"], *fh.TONE_MAP_FILTERS.get(toneMapFilter, (toneMapFilter,)))
    requireNames(ffmpegListings["encoders"], "libx264")
    hw = replace(fh.assumedHardware("cpu"), toneMapFilter=toneMapFilter)
    args = fh.buildVideoArgs(
        hw,
        sourceCodec="hevc",
        sourceHdrType="HDR10",
        sourcePixFmt="yuv420p10le",
        targetCodec="h264",
        targetHeight=240,
        targetBitrate=1_000_000,
        toneMap=True,
        keyframeSeconds=KEYFRAME_SECONDS,
    )
    output = tmp_path / "sdr.mp4"
    runConversion(hdrClip, output, args)

    video = probeVideo(output)
    assert video["codec_name"] == "h264"
    assert video["pix_fmt"] == "yuv420p"
    assert video["height"] == 240
    assert video["color_transfer"] == "bt709"
    assert video["color_primaries"] == "bt709"
    assert keyframeTimes(output) == [float(t) for t in range(0, CLIP_SECONDS, KEYFRAME_SECONDS)]


def test_hevc_without_tone_mapping_keeps_10_bit(tmp_path, hdrClip, ffmpegListings):
    args = fh.buildVideoArgs(
        fh.assumedHardware("cpu"),
        sourceCodec="hevc",
        sourceHdrType="HDR10",
        sourcePixFmt="yuv420p10le",
        targetCodec="hevc",
        targetHeight=None,
        targetBitrate=1_000_000,
        toneMap=False,
        keyframeSeconds=KEYFRAME_SECONDS,
    )
    output = tmp_path / "hdr.mp4"
    runConversion(hdrClip, output, args)
    video = probeVideo(output)
    assert video["codec_name"] == "hevc"
    assert video["pix_fmt"] == "yuv420p10le"
    assert keyframeTimes(output) == [float(t) for t in range(0, CLIP_SECONDS, KEYFRAME_SECONDS)]


def test_av1_software_encode_places_keyframes(tmp_path, hdrClip, ffmpegListings):
    requireNames(ffmpegListings["encoders"], "libsvtav1")
    args = fh.buildVideoArgs(
        fh.assumedHardware("cpu"),
        sourceCodec="hevc",
        sourceHdrType="SDR",
        sourcePixFmt="yuv420p10le",
        targetCodec="av1",
        targetHeight=180,
        targetBitrate=500_000,
        toneMap=False,
        keyframeSeconds=KEYFRAME_SECONDS,
    )
    output = tmp_path / "av1.mp4"
    runConversion(hdrClip, output, args)
    assert probeVideo(output)["codec_name"] == "av1"
    assert keyframeTimes(output) == [float(t) for t in range(0, CLIP_SECONDS, KEYFRAME_SECONDS)]


async def test_batch_conversion_tone_maps_an_hdr_file(tmp_path, hdrClip, ffmpegListings, monkeypatch):
    detected = fh.softwareOnly(fh.assumedHardware("cpu"))
    detected.filters = {name for name in detected.filters if name in ffmpegListings["filters"]}
    detected = fh.softwareOnly(detected)
    if detected.toneMapFilter is None:
        pytest.skip("this ffmpeg lacks zscale and tonemap")

    async def detectHardware(refresh=False):
        return detected

    monkeypatch.setattr(fh, "detectHardware", detectHardware)
    output = tmp_path / "batch.mkv"
    profile = {"video_codec": "libx264", "resolution": "480p", "audio_codec": "copy", "video_preset": "veryfast"}
    ok = await transcoding.ffmpeg_service.transcode(1, str(hdrClip), str(output), profile, "cpu")
    assert ok
    video = probeVideo(output)
    assert video["codec_name"] == "h264"
    assert video["pix_fmt"] == "yuv420p"
    assert video["height"] == 480
    assert video["color_transfer"] == "bt709"


def test_an_hdr_clip_whose_header_lost_its_transfer_tag_probes_as_hdr10(hdrClip):
    from app.services.metadata_extractor import MetadataExtractor

    header = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=color_transfer",
            "-of",
            "default=nw=1:nk=1",
            str(hdrClip),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    metadata = MetadataExtractor().extract_metadata(str(hdrClip))
    assert metadata is not None
    assert metadata["hdr_type"] == "HDR10", f"the stream header says {header!r}"
