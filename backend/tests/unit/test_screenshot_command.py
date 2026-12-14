"""Screenshot commands seek with the file's own timestamps, tone map HDR, draw text subtitles with libass and image
subtitles through the burn-in graph, and end in a square pixel JPEG."""

import struct

from app.services.ffmpeg_hardware import assumedHardware
from app.services.playback import screenshots

SDR = {"index": 0, "codec": "h264", "pixFmt": "yuv420p", "width": 720, "height": 480, "hdrType": None}
HDR = {"index": 0, "codec": "hevc", "pixFmt": "yuv420p10le", "width": 3840, "height": 2160, "hdrType": "HDR10"}


def command(video, subtitle=None, path="/media/Film.mkv"):
    return screenshots.screenshotCommand(
        assumedHardware("cpu"), {"path": path, "video": video}, 12.5, "/tmp/out.jpg", subtitle
    )


def option(args, name):
    return args[args.index(name) + 1]


def test_an_sdr_frame_is_seeked_with_its_own_timestamps_and_written_as_jpeg():
    args = command(SDR)
    assert option(args, "-ss") == "12.500"
    assert "-copyts" in args[: args.index("-i")]
    assert option(args, "-map") == "0:0"
    chain = option(args, "-vf").split(",")
    assert chain[-3:] == list(screenshots.FINISH_FILTERS)
    assert not any("tonemap" in name or "zscale" in name for name in chain)
    assert args[-11:] == [
        "-frames:v",
        "1",
        "-c:v",
        "mjpeg",
        "-q:v",
        "2",
        "-f",
        "image2",
        "-update",
        "1",
        "/tmp/out.jpg",
    ]


def test_an_hdr_frame_is_tone_mapped():
    chain = option(command(HDR), "-vf")
    hardware = assumedHardware("cpu")
    assert any(name in chain for name in ("tonemap", "zscale", "libplacebo")), chain
    assert hardware.toneMapFilter


def test_a_text_subtitle_is_drawn_by_libass_from_the_file_or_its_sidecar():
    embedded = option(command(SDR, {"kind": "text", "path": None, "index": 4, "order": 2}), "-vf")
    assert "subtitles=filename=/media/Film.mkv:si=2" in embedded
    assert embedded.index("subtitles=") < embedded.index(screenshots.FINISH_FILTERS[0])
    sidecar = option(command(SDR, {"kind": "text", "path": "/media/Film.en.srt", "index": None}), "-vf")
    assert "subtitles=filename=/media/Film.en.srt," in sidecar
    withFonts = screenshots.screenshotCommand(
        assumedHardware("cpu"),
        {"path": "/media/Film.mkv", "video": SDR},
        1.0,
        "/tmp/out.jpg",
        {"kind": "text", "path": None, "index": 4, "order": 0},
        fontsDir="/usr/share/fonts",
    )
    assert "subtitles=filename=/media/Film.mkv:si=0:fontsdir=/usr/share/fonts," in option(withFonts, "-vf")


def test_paths_are_escaped_for_the_filter_graph():
    assert screenshots.escapeFilterValue("/media/It's: here, [1];x") == ("/media/It\\\\\\'s\\\\: here\\, \\[1\\]\\;x")
    tricky = option(command(SDR, {"kind": "text", "path": None, "index": 3, "order": 0}, path="/m/A: B.mkv"), "-vf")
    assert "subtitles=filename=/m/A\\\\: B.mkv:si=0" in tricky


def test_an_image_subtitle_goes_through_the_burn_in_graph():
    args = command(SDR, {"kind": "image", "path": None, "index": 5, "order": 1})
    inputs = [args[position + 1] for position, value in enumerate(args) if value == "-i"]
    assert inputs == ["/media/Film.mkv", "/media/Film.mkv"]
    graph = option(args, "-filter_complex")
    assert "[1:5]" in graph and "overlay=" in graph
    assert graph.endswith(f"[vout]{','.join(screenshots.FINISH_FILTERS)}[shot]")
    assert option(args, "-map") == "[shot]"
    # The embedded track is read from before the frame, so a cue that started earlier still shows.
    second = [position for position, value in enumerate(args) if value == "-i"][1]
    assert args[second - 3 : second] == ["-ss", "2.500", "-copyts"]
    sidecar = command(SDR, {"kind": "image", "path": "/media/Film.sup", "index": None})
    assert "[1:s:0]" in option(sidecar, "-filter_complex")
    # A sidecar is read whole.
    second = [position for position, value in enumerate(sidecar) if value == "-i"][1]
    assert sidecar[second - 1] == "-copyts" and "-ss" not in sidecar[second - 3 : second]


def test_subtitle_order_counts_embedded_subtitle_streams_before_the_track():
    streams = [
        {"index": 0, "type": "video"},
        {"index": 1, "type": "audio"},
        {"index": 2, "type": "subtitle"},
        {"index": 3, "type": "subtitle"},
        {"index": None, "type": "subtitle", "external": True},
        {"index": 4, "type": "subtitle"},
    ]
    assert [screenshots.subtitleOrder(streams, index) for index in (2, 3, 4)] == [0, 1, 2]


def test_jpeg_size_reads_the_frame_header(tmp_path):
    path = tmp_path / "frame.jpg"
    header = b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00" + b"\x00" * 9
    frame = b"\xff\xc0" + struct.pack(">HBHH", 17, 8, 1080, 1920) + b"\x00" * 10
    path.write_bytes(header + frame + b"\xff\xd9")
    assert screenshots.jpegSize(str(path)) == (1920, 1080)


def test_titles_name_the_year_of_a_movie_and_the_show_of_an_episode():
    assert screenshots.displayTitle({"mediaType": "movie", "title": "Film", "subtitle": "2019"}) == "Film (2019)"
    episode = {"mediaType": "episode", "title": "Pilot", "subtitle": "Show S1E1"}
    assert screenshots.displayTitle(episode) == "Show S1E1, Pilot"
    assert screenshots.displayTitle({"mediaType": "movie", "title": "Film", "subtitle": None}) == "Film"
