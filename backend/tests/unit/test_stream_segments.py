"""HLS segment layout from keyframes, playlists, chunk grouping, byte ranges and ffmpeg command lines."""

import pytest

from app.services.ffmpeg_hardware import assumedHardware
from app.services.playback import segments
from app.stream import commands
from app.stream.ranges import RangeNotSatisfiable, parseRange


def test_keyframe_segments_start_on_the_first_keyframe_after_the_target_length():
    keyframes = [0.0, 2.0, 4.0, 6.0, 8.0, 10.0, 12.0, 14.0, 16.0, 18.0]
    assert segments.keyframeSegmentStarts(keyframes, 20.0, 6.0) == [0.0, 6.0, 12.0, 18.0]
    assert segments.keyframeSegmentStarts(keyframes, 20.0) == keyframes


def test_keyframe_segments_follow_uneven_keyframes():
    keyframes = [0.0, 5.005, 7.007, 9.5, 13.1, 30.0, 31.0]
    assert segments.keyframeSegmentStarts(keyframes, 40.0, 6.0) == [0.0, 7.007, 13.1, 30.0]


def test_a_long_gop_makes_long_segments():
    assert segments.keyframeSegmentStarts([0.0, 10.0, 20.0], 30.0) == [0.0, 10.0, 20.0]


def test_a_tiny_last_segment_joins_the_one_before():
    assert segments.keyframeSegmentStarts([0.0, 6.0, 12.0], 12.5) == [0.0, 6.0]
    assert segments.fixedSegmentStarts(12.5, 6.0) == [0.0, 6.0]
    assert segments.fixedSegmentStarts(4.5) == [0.0, 2.0]


def test_keyframes_past_the_duration_and_duplicates_are_ignored():
    assert segments.keyframeSegmentStarts([6.0, 0.0, 0.0, 99.0], 20.0) == [0.0, 6.0]
    assert segments.keyframeSegmentStarts([], 20.0) == [0.0]


def test_fixed_segments():
    assert segments.fixedSegmentStarts(20.0, 6.0) == [0.0, 6.0, 12.0, 18.0]
    assert segments.fixedSegmentStarts(18.0, 6.0) == [0.0, 6.0, 12.0]
    assert segments.fixedSegmentStarts(9.0) == [0.0, 2.0, 4.0, 6.0, 8.0]
    assert segments.fixedSegmentStarts(None) == [0.0]


def longerSegmentStarts(duration):
    """A converted layout with segments longer than the leading ones, which start with short segments."""
    return segments.fixedSegmentStarts(duration, 6.0, segments.LEADING_SEGMENTS, segments.LEADING_SEGMENT_SECONDS)


def test_converted_video_starts_with_short_segments():
    assert longerSegmentStarts(30.0) == [0.0, 2.0, 4.0, 6.0, 12.0, 18.0, 24.0]
    assert longerSegmentStarts(12.5) == [0.0, 2.0, 4.0, 6.0]
    assert segments.convertedSegmentStarts(9.0) == [0.0, 2.0, 4.0, 6.0, 8.0]
    assert segments.convertedSegmentStarts(5.0) == [0.0, 2.0, 4.0]
    assert segments.convertedSegmentStarts(4.5) == [0.0, 2.0]
    assert segments.convertedSegmentStarts(1.0) == [0.0]
    assert segments.convertedSegmentStarts(None) == [0.0]


def test_keyframe_expression_steps_through_the_short_segments_from_any_run_start():
    starts = longerSegmentStarts(30.0)

    def keyframesOf(segment, frames=30 * 24):
        """Frame times ffmpeg would force for a run from segment, by evaluating the expression in Python."""
        expression = segments.keyframeExpression(starts, segment, 6.0)[len("expr:") :]
        python = expression.replace("gte(", "_gte(").replace("lt(", "_lt(").replace("if(", "_if(")
        forced = []
        for frame in range(frames):
            t = frame / 24
            if starts[segment] + t >= 30.0:
                break
            if eval(
                python,
                {"_gte": lambda a, b: a >= b, "_lt": lambda a, b: a < b, "_if": lambda c, a, b: a if c else b},
                {"t": t, "n_forced": len(forced)},
            ):
                forced.append(round(starts[segment] + t, 6))
        return forced

    assert keyframesOf(0) == starts
    assert keyframesOf(1) == starts[1:]
    assert keyframesOf(2) == starts[2:]
    assert keyframesOf(3) == starts[3:]
    assert keyframesOf(5) == starts[5:]
    assert segments.keyframeExpression(starts, 4, 6.0) == "expr:gte(t,n_forced*6)"
    assert segments.keyframeExpression([0.0, 6.0, 12.0], 0, 6.0) == "expr:gte(t,n_forced*6)"
    converted = segments.convertedSegmentStarts(30.0)
    assert segments.keyframeExpression(converted, 4) == f"expr:gte(t,n_forced*{segments.SEGMENT_SECONDS:g})"


def test_segment_lookup():
    starts = [0.0, 6.0, 12.0]
    assert segments.segmentAt(starts, 0) == 0
    assert segments.segmentAt(starts, 5.99) == 0
    assert segments.segmentAt(starts, 6.0) == 1
    assert segments.segmentAt(starts, 500) == 2
    assert segments.segmentAt(starts, -3) == 0


def test_media_playlist_lists_every_segment_with_the_token():
    text = segments.mediaPlaylist([0.0, 7.007, 13.1], 20.0, "TOKEN")
    lines = text.splitlines()
    assert lines[0] == "#EXTM3U"
    assert "#EXT-X-PLAYLIST-TYPE:VOD" in lines
    assert "#EXT-X-TARGETDURATION:7" in lines
    assert '#EXT-X-MAP:URI="init.mp4?t=TOKEN"' in lines
    assert [line for line in lines if line.startswith("#EXTINF")] == [
        "#EXTINF:7.007000,",
        "#EXTINF:6.093000,",
        "#EXTINF:6.900000,",
    ]
    assert [line for line in lines if line.endswith(".m4s?t=TOKEN")] == [
        "0.m4s?t=TOKEN",
        "1.m4s?t=TOKEN",
        "2.m4s?t=TOKEN",
    ]
    assert lines[-1] == "#EXT-X-ENDLIST"


def test_the_target_duration_covers_a_segment_of_a_half_second():
    lines = segments.mediaPlaylist([0.0, 6.5], 12.0, "TOKEN").splitlines()
    assert "#EXT-X-TARGETDURATION:7" in lines, "6.5 seconds rounds up to 7"


def test_master_playlist():
    text = segments.masterPlaylist("v", "TOKEN", 4_000_000, 1280, 720)
    assert "#EXT-X-STREAM-INF:BANDWIDTH=4000000,RESOLUTION=1280x720" in text
    assert "v/index.m3u8?t=TOKEN" in text
    audioOnly = segments.masterPlaylist("v", "TOKEN", 256000, None, None, audioOnly=True)
    assert "RESOLUTION" not in audioOnly


CHUNKS = """#EXTM3U
#EXT-X-VERSION:7
#EXT-X-TARGETDURATION:2
#EXT-X-MEDIA-SEQUENCE:0
#EXT-X-MAP:URI="init.mp4"
#EXTINF:2.000000,
c0.m4s
#EXTINF:2.000000,
c1.m4s
#EXTINF:2.000000,
c2.m4s
#EXTINF:2.000000,
c3.m4s
"""


def test_chunk_playlist_starts_count_from_the_run_start():
    chunks, finished = segments.parseChunkPlaylist(CHUNKS, 12.0)
    assert chunks == [("c0.m4s", 12.0, 2.0), ("c1.m4s", 14.0, 2.0), ("c2.m4s", 16.0, 2.0), ("c3.m4s", 18.0, 2.0)]
    assert not finished
    _chunks, finished = segments.parseChunkPlaylist(CHUNKS + "#EXT-X-ENDLIST\n", 0.0)
    assert finished


def test_chunks_group_into_segments_once_the_next_segment_starts():
    starts = [0.0, 6.0, 12.0, 18.0]
    chunks, _ = segments.parseChunkPlaylist(CHUNKS, 6.0)
    assert segments.readySegments(starts, chunks, False, 1) == [(1, ["c0.m4s", "c1.m4s", "c2.m4s"])]
    assert segments.readySegments(starts, chunks, True, 1) == [(1, ["c0.m4s", "c1.m4s", "c2.m4s"]), (2, ["c3.m4s"])]


def test_chunks_slightly_off_their_keyframe_still_land_in_their_segment():
    starts = [0.0, 6.0, 12.0]
    chunks = [("a", 5.97, 6.0), ("b", 11.98, 1.0)]
    assert segments.readySegments(starts, chunks, True, 1) == [(1, ["a"]), (2, ["b"])]


@pytest.mark.parametrize(
    "header,size,expected",
    [
        (None, 100, None),
        ("bytes=0-", 100, (0, 99)),
        ("bytes=10-19", 100, (10, 19)),
        ("bytes=90-500", 100, (90, 99)),
        ("bytes=-10", 100, (90, 99)),
        ("bytes=-500", 100, (0, 99)),
        ("bytes=5-1", 100, None),
        ("bytes=0-1,5-9", 100, None),
        ("items=0-1", 100, None),
        ("bytes=abc", 100, None),
        ("bytes=", 100, None),
        ("bytes=1_0-20", 100, None),
        ("bytes=+5-20", 100, None),
        ("bytes=-1_0", 100, None),
    ],
)
def test_range_parsing(header, size, expected):
    assert parseRange(header, size) == expected


@pytest.mark.parametrize("header", ["bytes=100-", "bytes=200-300", "bytes=-0"])
def test_unsatisfiable_ranges(header):
    with pytest.raises(RangeNotSatisfiable):
        parseRange(header, 100)


@pytest.mark.parametrize("header", ["bytes=0-", "bytes=-10", "bytes=0-0"])
def test_no_range_of_an_empty_file_is_satisfiable(header):
    with pytest.raises(RangeNotSatisfiable):
        parseRange(header, 0)


def baseRecord(**decision):
    defaults = {
        "videoAction": "copy",
        "videoCodec": "h264",
        "audioAction": "copy",
        "audioCodec": "aac",
        "toneMap": False,
        "burnSubtitle": False,
    }
    defaults.update(decision)
    return {
        "path": "/media/movie.mkv",
        "decision": defaults,
        "segmentStarts": [0.0, 6.0, 12.0, 18.0],
        "video": {"index": 0, "codec": "h264", "pixFmt": "yuv420p", "hdrType": "SDR", "width": 1920, "height": 1080},
        "audioIndex": 1,
        "burnSubtitle": None,
    }


def test_copy_seeks_to_the_keyframe_and_cuts_on_every_keyframe():
    command = commands.buildHlsCommand(baseRecord(), assumedHardware("cpu"), 2)
    args = command.args
    assert command.startTime == 12.0
    assert args[args.index("-ss") + 1] == "11.999000"
    assert "-copyts" in args
    assert args[args.index("-copypriorss") + 1] == "0"
    assert args[args.index("-c:v") + 1] == "copy"
    assert args[args.index("-hls_time") + 1] == "0.001"
    assert args[args.index("-map") + 1] == "0:0"
    assert args[-1] == commands.CHUNK_PLAYLIST


def test_the_first_segment_reads_from_the_start():
    args = commands.buildHlsCommand(baseRecord(), assumedHardware("cpu"), 0).args
    assert "-ss" not in args
    assert "-copypriorss" not in args


def test_copied_audio_under_a_conversion_drops_packets_before_the_segment():
    record = baseRecord(videoAction="convert", videoCodec="h264", targetHeight=720, targetBitrate=4_000_000)
    args = commands.buildHlsCommand(record, assumedHardware("cpu"), 2).args
    assert args[args.index("-ss") + 1] == "12.000000"
    assert args[args.index("-c:a") + 1] == "copy"
    assert args.index("-copypriorss") > args.index("-i")
    assert args[args.index("-copypriorss") + 1] == "0"


def test_copied_audio_of_an_audio_only_run_drops_packets_before_the_segment():
    record = baseRecord(videoAction=None)
    args = commands.buildHlsCommand(record, assumedHardware("cpu"), 1).args
    assert args[args.index("-ss") + 1] == "6.000000"
    assert args[args.index("-copypriorss") + 1] == "0"


def test_dolby_vision_is_stripped_when_the_screen_lacks_it():
    record = baseRecord(videoCodec="hevc", stripDolbyVision=True)
    args = commands.buildHlsCommand(record, assumedHardware("cpu"), 0).args
    assert args[args.index("-bsf:v") + 1] == "dovi_rpu=strip=1"
    assert args[args.index("-tag:v") + 1] == "hvc1"
    withoutFilter = commands.buildHlsCommand(record, assumedHardware("cpu"), 0, canStripDolbyVision=False).args
    assert "-bsf:v" not in withoutFilter


def test_conversion_seeks_exactly_and_forces_keyframes():
    record = baseRecord(
        videoAction="convert",
        videoCodec="h264",
        targetHeight=720,
        targetBitrate=4_000_000,
        audioAction="convert",
        audioCodec="aac",
        audioChannels=2,
        audioBitrate=192000,
    )
    args = commands.buildHlsCommand(record, assumedHardware("cpu"), 1).args
    assert args[args.index("-ss") + 1] == "6.000000"
    assert "-noaccurate_seek" not in args
    assert args[args.index("-c:v") + 1] == "libx264"
    assert args[args.index("-force_key_frames") + 1] == segments.keyframeExpression(record["segmentStarts"], 1)
    assert args[args.index("-c:a") + 1] == "aac"
    assert args[args.index("-ac") + 1] == "2"
    assert "scale=-2:720" in args[args.index("-vf") + 1]


def test_conversion_inside_the_short_segments_forces_their_keyframes():
    record = baseRecord(videoAction="convert", videoCodec="h264", targetBitrate=4_000_000)
    record["segmentStarts"] = segments.convertedSegmentStarts(20.0)
    args = commands.buildHlsCommand(record, assumedHardware("cpu"), 1).args
    assert args[args.index("-ss") + 1] == "2.000000"
    assert args[args.index("-force_key_frames") + 1] == segments.keyframeExpression(record["segmentStarts"], 1)


def test_tone_mapping_uses_the_hardware_filter():
    record = baseRecord(videoAction="convert", toneMap=True, toneMapSource="HDR10", targetBitrate=8_000_000)
    record["video"].update(codec="hevc", pixFmt="yuv420p10le", hdrType="HDR10")
    args = commands.buildHlsCommand(record, assumedHardware("cpu"), 0).args
    assert "lut3d=file=" in args[args.index("-vf") + 1]


def burnRecord(burn, **decision):
    record = baseRecord(videoAction="convert", burnSubtitle=True, targetBitrate=4_000_000, **decision)
    record["burnSubtitle"] = burn
    return record


EMBEDDED_PGS = {"index": 3, "path": None, "codec": "hdmv_pgs_subtitle"}


def graphOf(args) -> str:
    return args[args.index("-filter_complex") + 1]


def test_a_burned_in_subtitle_keeps_decoding_scaling_and_encoding_on_the_gpu():
    record = burnRecord(EMBEDDED_PGS, targetHeight=720)
    args = commands.buildHlsCommand(record, assumedHardware("nvidia"), 0).args
    picture, subtitle, overlay = graphOf(args).split(";")
    assert "-hwaccel" in args
    assert args[args.index("-c:v") + 1] == "h264_nvenc"
    assert picture.startswith("[0:0]scale_cuda=w=-2:h=720") and "hwdownload" in picture
    assert picture.endswith("format=yuv420p[picture]")
    assert subtitle == "[1:3]scale=w=1280:h=-2[subtitle]"
    assert overlay.startswith(
        "[picture][subtitle]overlay=x=(W-w)/2:y=(H-h)/2:eof_action=pass:repeatlast=0:format=yuv420,"
    )
    assert "hwupload" in overlay and overlay.endswith("[vout]")
    assert args[args.index("-map") + 1] == "[vout]"


def test_an_embedded_subtitle_is_read_from_a_second_opening_of_the_source():
    record = burnRecord(EMBEDDED_PGS)
    args = commands.buildHlsCommand(record, assumedHardware("cpu"), 2).args
    inputs = [i for i, arg in enumerate(args) if arg == "-i"]
    assert len(inputs) == 2
    assert args[inputs[0] + 1] == args[inputs[1] + 1]
    seeks = [args[i + 1] for i, arg in enumerate(args) if arg == "-ss"]
    assert len(seeks) == 2 and seeks[0] == seeks[1]
    assert "[1:3]" in graphOf(args) and "[0:3]" not in graphOf(args)


def test_a_burned_in_subtitle_on_tone_mapped_output_is_drawn_after_the_tone_map_in_8_bit():
    record = burnRecord(EMBEDDED_PGS, videoCodec="h264", toneMap=True)
    record["video"].update(hdrType="HDR10", pixFmt="yuv420p10le", codec="hevc")
    picture, subtitle, overlay = graphOf(commands.buildHlsCommand(record, assumedHardware("intel"), 0).args).split(";")
    assert "tonemap_opencl" in picture and picture.endswith("format=yuv420p[picture]")
    assert subtitle == "[1:3]scale=w=1920:h=-2[subtitle]"
    assert ":format=yuv420," in overlay


def test_a_burned_in_subtitle_on_hdr_output_keeps_the_picture_10_bit_and_its_own_levels():
    record = burnRecord(EMBEDDED_PGS, videoCodec="hevc")
    record["video"].update(hdrType="HDR10", pixFmt="yuv420p10le", codec="hevc")
    picture, subtitle, overlay = graphOf(commands.buildHlsCommand(record, assumedHardware("intel"), 0).args).split(";")
    assert picture.endswith("format=yuv420p10le[picture]")
    assert subtitle == "[1:3]scale=w=1920:h=-2[subtitle]"
    assert ":format=yuv420p10," in overlay


def test_sidecar_image_subtitles_are_a_second_input():
    record = burnRecord({"index": None, "path": "/media/movie.sup", "codec": "hdmv_pgs_subtitle"})
    args = commands.buildHlsCommand(record, assumedHardware("cpu"), 2).args
    assert args.count("-i") == 2
    assert "[1:s:0]scale=w=1920:h=-2[subtitle]" in graphOf(args)
    assert args[args.index("-c:v") + 1] == "libx264"


def test_a_capped_burn_in_sets_the_complex_graph_thread_count():
    record = burnRecord(EMBEDDED_PGS)
    args = commands.buildHlsCommand(record, assumedHardware("cpu"), 0, threads=4).args
    assert args[args.index("-filter_complex_threads") + 1] == "4"
    assert "-filter_threads" not in args


def test_audio_only_conversion_cuts_on_time():
    record = baseRecord(videoAction=None, audioAction="convert", audioCodec="flac", audioChannels=2)
    record["video"] = None
    record["audioIndex"] = 0
    args = commands.buildHlsCommand(record, assumedHardware("cpu"), 1).args
    assert "-vn" in args
    assert args[args.index("-hls_time") + 1] == f"{segments.SEGMENT_SECONDS:g}"
    assert args[args.index("-c:a") + 1] == "flac"
    # Full length frames, whatever the frame length of the source codec.
    assert args[args.index("-af") + 1] == commands.FLAC_FRAME_FILTER


def test_flac_frames_fit_the_input_buffer_of_android_decoders():
    channels, bytesPerSample, bufferBytes = 8, 3, 32 * 1024
    assert commands.FLAC_FRAME_SAMPLES * channels * bytesPerSample < bufferBytes
    assert f"n={commands.FLAC_FRAME_SAMPLES}:" in commands.FLAC_FRAME_FILTER


def test_subtitle_command():
    args = commands.buildSubtitleCommand("/media/a.mkv", 4, "/cache/x.vtt")
    assert args[args.index("-map") + 1] == "0:4"
    assert args[-3:] == ["-f", "webvtt", "/cache/x.vtt"]
    sidecar = commands.buildSubtitleCommand("/media/a.srt", None, "/cache/y.vtt", characterEncoding="CP1252")
    assert sidecar[sidecar.index("-sub_charenc") + 1] == "CP1252"
    assert sidecar[sidecar.index("-map") + 1] == "0:s:0"


def test_a_segment_is_complete_once_its_last_chunk_reaches_the_next_segment():
    starts = [0.0, 6.0, 12.0, 18.0]
    whole = [("c0.m4s", 0.0, 6.0)]
    assert segments.readySegments(starts, whole, False, 0) == [(0, ["c0.m4s"])]
    partial = [("c0.m4s", 0.0, 2.0), ("c1.m4s", 2.0, 2.0)]
    assert segments.readySegments(starts, partial, False, 0) == []
    nearlyThere = [("c0.m4s", 0.0, 2.0), ("c1.m4s", 2.0, 3.95)]
    assert segments.readySegments(starts, nearlyThere, False, 0) == [(0, ["c0.m4s", "c1.m4s"])]
    last = [("c3.m4s", 18.0, 6.0)]
    assert segments.readySegments(starts, last, False, 3) == [], "the last segment waits for the run to finish"
