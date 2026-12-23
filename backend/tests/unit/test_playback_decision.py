"""The playback decision picks direct play, remux, audio conversion or a full conversion, with reasons."""

import pytest

from app.services.playback.decision import (
    DeviceCapabilities,
    PlaybackRefused,
    decidePlayback,
    dolbyVisionBaseLayer,
    planAudioConversion,
    planHdr,
)

CHROME_VIDEO = ("h264", "vp9", "av1")
CHROME_AUDIO = ("aac", "mp3", "opus", "flac", "vorbis", "pcm")


def caps(
    video=CHROME_VIDEO,
    audio=CHROME_AUDIO,
    containers=("mp4", "webm"),
    hdr10=False,
    hlg=False,
    dv=False,
    mse=True,
    nativeHls=False,
    maxHeight=2160,
    channels=2,
    flacStreams=False,
):
    return DeviceCapabilities.fromDict(
        {
            "videoCodecs": list(video),
            "audioCodecs": list(audio),
            "containers": list(containers),
            "nativeHls": nativeHls,
            "mse": mse,
            "hdr": {"hdr10": hdr10, "hlg": hlg, "dolbyVision": dv},
            "maxHeight": maxHeight,
            "maxAudioChannels": channels,
            "flacStreams": flacStreams,
        }
    )


def videoRow(
    container="mkv",
    codec="h264",
    width=1920,
    height=1080,
    pixFmt="yuv420p",
    hdr="SDR",
    dvProfile=None,
    dvCompat=None,
    audio=(("aac", 2),),
    subtitles=(),
    bitRate=8_000_000,
):
    streams = [{"index": 0, "type": "video", "codec": codec, "width": width, "height": height, "pixFmt": pixFmt}]
    for position, (audioCodec, channels) in enumerate(audio, start=1):
        streams.append(
            {"index": position, "type": "audio", "codec": audioCodec, "channels": channels, "profile": None}
        )
    for position, subtitleCodec in enumerate(subtitles, start=len(streams)):
        streams.append({"index": position, "type": "subtitle", "codec": subtitleCodec})
    return {
        "id": 1,
        "file_path": f"/kinora/media/Movie/Movie.{container}",
        "streams": streams,
        "hdr_type": hdr,
        "dv_profile": dvProfile,
        "dv_bl_compat_id": dvCompat,
        "bit_rate": bitRate,
        "duration_seconds": 5400.0,
    }


def audioOf(row, position=0):
    return [stream for stream in row["streams"] if stream["type"] == "audio"][position]


def subtitleOf(row, position=0):
    return [stream for stream in row["streams"] if stream["type"] == "subtitle"][position]


def decide(row, device, audioPosition=0, subtitle=None, **options):
    audio = audioOf(row, audioPosition) if any(s["type"] == "audio" for s in row["streams"]) else None
    return decidePlayback(row, audio, subtitle, device, **options)


# Each case: id, row options, capability options, decide options, expected method and expected fields.
CASES = [
    ("mp4 h264 aac plays directly", dict(container="mp4"), {}, {}, "direct", {}),
    ("mkv in a browser without mkv is remuxed", {}, {}, {}, "remux", {"videoAction": "copy", "audioAction": "copy"}),
    ("mkv in a browser with mkv plays directly", {}, dict(containers=("mp4", "mkv")), {}, "direct", {}),
    ("webm vp9 opus plays directly", dict(container="webm", codec="vp9", audio=(("opus", 2),)), {}, {}, "direct", {}),
    (
        "dts audio is converted to aac stereo",
        dict(container="mp4", audio=(("dts", 6),)),
        {},
        {},
        "audio",
        {"audioCodec": "aac", "audioChannels": 2, "videoAction": "copy"},
    ),
    (
        "ac3 5.1 stays surround on a surround device",
        dict(audio=(("ac3", 6),)),
        dict(channels=6),
        {},
        "audio",
        {"audioCodec": "aac", "audioChannels": 6},
    ),
    (
        "ac3 in a browser that plays ac3 is copied",
        dict(audio=(("ac3", 6),)),
        dict(audio=CHROME_AUDIO + ("ac3", "eac3")),
        {},
        "remux",
        {"audioAction": "copy", "audioCodec": "ac3"},
    ),
    (
        "truehd becomes flac where the browser plays flac",
        dict(audio=(("truehd", 8),)),
        dict(channels=8),
        {},
        "audio",
        {"audioCodec": "flac", "audioChannels": 8},
    ),
    (
        "truehd becomes aac 5.1 without flac support",
        dict(audio=(("truehd", 8),)),
        dict(audio=("aac", "mp3"), channels=8),
        {},
        "audio",
        {"audioCodec": "aac", "audioChannels": 6},
    ),
    (
        "hevc in a browser without hevc is converted to h264",
        dict(codec="hevc"),
        {},
        {},
        "transcode",
        {"videoCodec": "h264", "toneMap": False},
    ),
    (
        "hevc in a browser with hevc is remuxed",
        dict(codec="hevc"),
        dict(video=CHROME_VIDEO + ("hevc",)),
        {},
        "remux",
        {"videoCodec": "hevc"},
    ),
    (
        "mpeg2 is converted",
        dict(container="ts", codec="mpeg2video", audio=(("mp2", 2),)),
        {},
        {},
        "transcode",
        {"videoCodec": "h264", "audioAction": "convert", "audioCodec": "aac"},
    ),
    (
        "10-bit h264 is converted",
        dict(container="mp4", pixFmt="yuv420p10le"),
        {},
        {},
        "transcode",
        {"videoCodec": "h264"},
    ),
    (
        "the 720p limit converts a 1080p file",
        dict(container="mp4"),
        {},
        dict(maxHeight=720),
        "transcode",
        {"targetHeight": 720, "videoCodec": "h264"},
    ),
    (
        "a scope film keeps its shape when scaled",
        dict(container="mp4", width=3840, height=1600),
        {},
        dict(maxHeight=1080),
        "transcode",
        {"targetHeight": 800},
    ),
    (
        "the screen height limits a conversion",
        dict(codec="hevc", width=3840, height=2160),
        dict(maxHeight=1080),
        {},
        "transcode",
        {"targetHeight": 1080},
    ),
    (
        "a big file on a small screen still plays directly",
        dict(container="mp4", width=3840, height=2160),
        dict(maxHeight=1080),
        {},
        "direct",
        {},
    ),
    (
        "hevc is the target when the device decodes it and the gpu encodes it",
        dict(codec="mpeg2video", container="ts"),
        dict(video=CHROME_VIDEO + ("hevc",)),
        dict(hardwareEncodes={"hevc"}),
        "transcode",
        {"videoCodec": "hevc"},
    ),
    (
        "av1 is preferred over hevc",
        dict(codec="mpeg2video", container="ts"),
        dict(video=CHROME_VIDEO + ("hevc",)),
        dict(hardwareEncodes={"hevc", "av1"}),
        "transcode",
        {"videoCodec": "av1"},
    ),
    (
        "h264 is the target without a gpu",
        dict(codec="mpeg2video", container="ts"),
        dict(video=CHROME_VIDEO + ("hevc",)),
        {},
        "transcode",
        {"videoCodec": "h264"},
    ),
    (
        "hdr10 on an hdr10 screen is copied",
        dict(codec="hevc", hdr="HDR10", pixFmt="yuv420p10le", width=3840, height=2160),
        dict(video=CHROME_VIDEO + ("hevc",), hdr10=True),
        {},
        "remux",
        {"toneMap": False},
    ),
    (
        "hdr10 on an sdr screen is tone mapped",
        dict(codec="hevc", hdr="HDR10", pixFmt="yuv420p10le"),
        dict(video=CHROME_VIDEO + ("hevc",)),
        {},
        "transcode",
        {"toneMap": True, "toneMapSource": "HDR10", "videoCodec": "h264"},
    ),
    (
        "hdr10+ on an hdr10 screen is copied",
        dict(codec="hevc", hdr="HDR10+", pixFmt="yuv420p10le"),
        dict(video=CHROME_VIDEO + ("hevc",), hdr10=True),
        {},
        "remux",
        {"toneMap": False},
    ),
    (
        "hdr10+ on an sdr screen is tone mapped",
        dict(codec="hevc", hdr="HDR10+", pixFmt="yuv420p10le"),
        dict(video=CHROME_VIDEO + ("hevc",)),
        {},
        "transcode",
        {"toneMap": True},
    ),
    (
        "hlg on an hlg screen is copied",
        dict(codec="hevc", hdr="HLG", pixFmt="yuv420p10le"),
        dict(video=CHROME_VIDEO + ("hevc",), hlg=True),
        {},
        "remux",
        {"toneMap": False},
    ),
    (
        "hlg on an hdr10 only screen is tone mapped",
        dict(codec="hevc", hdr="HLG", pixFmt="yuv420p10le"),
        dict(video=CHROME_VIDEO + ("hevc",), hdr10=True),
        {},
        "transcode",
        {"toneMap": True, "toneMapSource": "HLG"},
    ),
    (
        "dolby vision on a dolby vision screen plays directly",
        dict(container="mp4", codec="hevc", hdr="DV", dvProfile=5, dvCompat=0, pixFmt="yuv420p10le"),
        dict(video=CHROME_VIDEO + ("hevc",), dv=True, hdr10=True),
        {},
        "direct",
        {"keepDolbyVision": True},
    ),
    (
        "dolby vision profile 5 on an hdr10 screen is tone mapped",
        dict(codec="hevc", hdr="DV", dvProfile=5, dvCompat=0, pixFmt="yuv420p10le"),
        dict(video=CHROME_VIDEO + ("hevc",), hdr10=True),
        {},
        "transcode",
        {"toneMap": True, "toneMapSource": "DV"},
    ),
    (
        "dolby vision profile 5 on an sdr screen is tone mapped",
        dict(codec="hevc", hdr="DV", dvProfile=5, dvCompat=0, pixFmt="yuv420p10le"),
        dict(video=CHROME_VIDEO + ("hevc",)),
        {},
        "transcode",
        {"toneMap": True},
    ),
    (
        "dolby vision 8.1 on an hdr10 screen plays its hdr10 layer",
        dict(container="mp4", codec="hevc", hdr="DV", dvProfile=8, dvCompat=1, pixFmt="yuv420p10le"),
        dict(video=CHROME_VIDEO + ("hevc",), hdr10=True),
        {},
        "remux",
        {"stripDolbyVision": True, "toneMap": False},
    ),
    (
        "dolby vision 8.1 on an sdr screen tone maps its hdr10 base layer",
        dict(codec="hevc", hdr="DV", dvProfile=8, dvCompat=1, pixFmt="yuv420p10le"),
        dict(video=CHROME_VIDEO + ("hevc",)),
        {},
        "transcode",
        {"toneMap": True, "toneMapSource": "HDR10", "dolbyVisionReshape": False},
    ),
    (
        "dolby vision 8.4 on an hlg screen plays its hlg layer",
        dict(codec="hevc", hdr="DV", dvProfile=8, dvCompat=4, pixFmt="yuv420p10le"),
        dict(video=CHROME_VIDEO + ("hevc",), hlg=True),
        {},
        "remux",
        {"stripDolbyVision": True},
    ),
    (
        "dolby vision 8.4 on an hdr10 only screen is tone mapped as hlg",
        dict(codec="hevc", hdr="DV", dvProfile=8, dvCompat=4, pixFmt="yuv420p10le"),
        dict(video=CHROME_VIDEO + ("hevc",), hdr10=True),
        {},
        "transcode",
        {"toneMap": True, "toneMapSource": "HLG"},
    ),
    (
        "dolby vision 8.2 plays its sdr layer anywhere",
        dict(codec="hevc", hdr="DV", dvProfile=8, dvCompat=2),
        dict(video=CHROME_VIDEO + ("hevc",)),
        {},
        "remux",
        {"stripDolbyVision": True, "toneMap": False},
    ),
    (
        "dolby vision 7 on an hdr10 screen plays its base layer",
        dict(codec="hevc", hdr="DV", dvProfile=7, dvCompat=6, pixFmt="yuv420p10le"),
        dict(video=CHROME_VIDEO + ("hevc",), hdr10=True),
        {},
        "remux",
        {"stripDolbyVision": True},
    ),
    (
        "dolby vision 7 on an sdr screen is tone mapped",
        dict(codec="hevc", hdr="DV", dvProfile=7, dvCompat=6, pixFmt="yuv420p10le"),
        dict(video=CHROME_VIDEO + ("hevc",)),
        {},
        "transcode",
        {"toneMap": True},
    ),
    (
        "dolby vision av1 profile 10.1 on an hdr10 screen plays its base layer",
        dict(codec="av1", hdr="DV", dvProfile=10, dvCompat=1, pixFmt="yuv420p10le"),
        dict(hdr10=True),
        {},
        "remux",
        {"stripDolbyVision": True},
    ),
    (
        "an hdr file under a bitrate limit keeps hdr with a gpu hevc encoder",
        dict(codec="hevc", hdr="HDR10", pixFmt="yuv420p10le", bitRate=40_000_000),
        dict(video=CHROME_VIDEO + ("hevc",), hdr10=True),
        dict(maxBitrate=10_000_000, hardwareEncodes={"hevc"}),
        "transcode",
        {"videoCodec": "hevc", "toneMap": False},
    ),
    (
        "an hdr file under a bitrate limit is tone mapped when only h264 is possible",
        dict(codec="hevc", hdr="HDR10", pixFmt="yuv420p10le", bitRate=40_000_000),
        dict(video=CHROME_VIDEO + ("hevc",), hdr10=True),
        dict(maxBitrate=10_000_000),
        "transcode",
        {"videoCodec": "h264", "toneMap": True},
    ),
    (
        "without a tone mapper an hdr file is not converted only for colors",
        dict(codec="hevc", hdr="HDR10", pixFmt="yuv420p10le"),
        dict(video=CHROME_VIDEO + ("hevc",)),
        dict(toneMapAvailable=False),
        "remux",
        {"toneMap": False},
    ),
    (
        "image subtitles are burned in",
        dict(container="mp4", subtitles=("hdmv_pgs_subtitle",)),
        {},
        dict(subtitle="first"),
        "transcode",
        {"burnSubtitle": True},
    ),
    (
        "text subtitles leave a direct play alone",
        dict(container="mp4", subtitles=("subrip",)),
        {},
        dict(subtitle="first"),
        "direct",
        {"burnSubtitle": False},
    ),
    (
        "a second audio track in an mp4 is remuxed",
        dict(container="mp4", audio=(("aac", 2), ("aac", 2))),
        {},
        dict(audioPosition=1),
        "remux",
        {"audioAction": "copy"},
    ),
    (
        "the default audio track of an mp4 plays directly",
        dict(container="mp4", audio=(("aac", 2), ("aac", 6))),
        {},
        {},
        "direct",
        {},
    ),
    (
        "vp8 that has to be streamed is converted",
        dict(container="mkv", codec="vp8", audio=(("vorbis", 2),)),
        dict(video=CHROME_VIDEO + ("vp8",)),
        {},
        "transcode",
        {"videoCodec": "h264"},
    ),
    (
        "safari native hls without mse can still stream",
        dict(codec="hevc"),
        dict(video=("h264", "hevc"), mse=False, nativeHls=True),
        {},
        "remux",
        {},
    ),
]


@pytest.mark.parametrize("name,rowOptions,capOptions,options,method,expected", CASES, ids=[case[0] for case in CASES])
def test_decision_table(name, rowOptions, capOptions, options, method, expected):
    row = videoRow(**rowOptions)
    options = dict(options)
    audioPosition = options.pop("audioPosition", 0)
    subtitle = subtitleOf(row) if options.pop("subtitle", None) == "first" else None
    result = decide(row, caps(**capOptions), audioPosition, subtitle, **options)
    assert result.method == method, result.reasons
    for key, value in expected.items():
        assert getattr(result, key) == value, (key, result.toDict())
    assert result.reasons and all(reason.endswith(".") for reason in result.reasons)
    assert result.streamType == ("file" if method == "direct" else "hls")


def test_reasons_name_the_codec():
    result = decide(videoRow(container="mp4", audio=(("dts", 6),)), caps())
    assert "This device can't play DTS audio, so the audio is converted to AAC stereo." in result.reasons
    result = decide(videoRow(), caps())
    assert any("MKV" in reason for reason in result.reasons)
    result = decide(videoRow(codec="hevc", hdr="HDR10", pixFmt="yuv420p10le"), caps())
    assert "This screen can't show HDR10, so the video is converted to standard dynamic range." in result.reasons
    assert "This device can't play HEVC video, so the video is converted to H.264." in result.reasons


def test_without_transcode_permission_only_direct_play_works():
    assert decide(videoRow(container="mp4"), caps(), canTranscode=False).method == "direct"
    for row in (videoRow(), videoRow(container="mp4", audio=(("dts", 6),)), videoRow(codec="hevc")):
        with pytest.raises(PlaybackRefused) as refused:
            decide(row, caps(), canTranscode=False)
        assert refused.value.status == 403
        assert "not allowed to convert" in refused.value.reason


def test_streaming_needs_hls():
    with pytest.raises(PlaybackRefused) as refused:
        decide(videoRow(), caps(mse=False, nativeHls=False))
    assert refused.value.status == 415


def test_bitrate_limit_leaves_room_for_audio():
    row = videoRow(container="mp4", bitRate=20_000_000, audio=(("dts", 6),))
    result = decide(row, caps(), maxBitrate=4_000_000)
    assert result.method == "transcode"
    assert result.targetBitrate + result.audioBitrate <= 4_000_000


def test_conversion_bitrate_never_exceeds_the_source():
    result = decide(videoRow(codec="hevc", bitRate=3_000_000), caps())
    assert result.targetBitrate <= 3_000_000


@pytest.mark.parametrize(
    "path,codec,capAudio,method,target",
    [
        ("/m/a.flac", "flac", CHROME_AUDIO, "direct", None),
        ("/m/a.mp3", "mp3", CHROME_AUDIO, "direct", None),
        ("/m/a.m4a", "aac", CHROME_AUDIO, "direct", None),
        ("/m/a.m4a", "alac", CHROME_AUDIO, "audio", "flac"),
        ("/m/a.m4a", "alac", ("aac", "mp3"), "audio", "aac"),
        ("/m/a.wma", "wmav2", CHROME_AUDIO, "audio", "aac"),
        ("/m/a.wav", "pcm_s16le", CHROME_AUDIO, "direct", None),
        ("/m/a.aiff", "pcm_s16be", CHROME_AUDIO, "audio", "flac"),
        ("/m/a.ogg", "vorbis", ("aac", "mp3"), "audio", "aac"),
    ],
)
def test_tracks(path, codec, capAudio, method, target):
    audio = {"index": 0, "type": "audio", "codec": codec, "channels": 2}
    row = {"id": 1, "file_path": path, "streams": [audio], "duration_seconds": 200.0}
    result = decidePlayback(row, audio, None, caps(audio=capAudio), isTrack=True)
    assert result.method == method
    if target:
        assert result.audioCodec == target
        assert result.streamType == "hls"
        assert result.videoAction is None


def test_track_conversion_needs_permission():
    audio = {"index": 0, "type": "audio", "codec": "wmav2", "channels": 2}
    row = {"id": 1, "file_path": "/m/a.wma", "streams": [audio]}
    with pytest.raises(PlaybackRefused) as refused:
        decidePlayback(row, audio, None, caps(), isTrack=True, canTranscode=False)
    assert refused.value.status == 403


def test_track_with_cover_art_is_still_a_track():
    audio = {"index": 0, "type": "audio", "codec": "flac", "channels": 2}
    art = {"index": 1, "type": "attachment", "codec": "mjpeg"}
    row = {"id": 1, "file_path": "/m/a.flac", "streams": [audio, art]}
    assert decidePlayback(row, audio, None, caps()).method == "direct"


@pytest.mark.parametrize(
    "profile,compat,base",
    [
        (5, 0, None),
        (7, 6, "HDR10"),
        (8, 1, "HDR10"),
        (8, 2, "SDR"),
        (8, 4, "HLG"),
        (8, 6, "HDR10"),
        (8, 0, None),
        (9, 2, "SDR"),
        (10, 1, "HDR10"),
        (10, 4, "HLG"),
        (10, 0, None),
        (4, 2, None),
        (None, 1, "HDR10"),
        (None, None, None),
    ],
)
def test_dolby_vision_base_layer(profile, compat, base):
    assert dolbyVisionBaseLayer(profile, compat) == base


@pytest.mark.parametrize(
    "hdrType,profile,compat,screen,toneMap,strip",
    [
        ("SDR", None, None, {}, False, False),
        (None, None, None, {}, False, False),
        ("HDR10", None, None, {}, True, False),
        ("HDR10", None, None, {"hdr10": True}, False, False),
        ("HDR10+", None, None, {}, True, False),
        ("HDR10+", None, None, {"hdr10": True}, False, False),
        ("HLG", None, None, {}, True, False),
        ("HLG", None, None, {"hlg": True}, False, False),
        ("HLG", None, None, {"hdr10": True}, True, False),
        ("DV", 5, 0, {}, True, False),
        ("DV", 5, 0, {"hdr10": True, "hlg": True}, True, False),
        ("DV", 5, 0, {"dv": True}, False, False),
        ("DV", 7, 6, {}, True, False),
        ("DV", 7, 6, {"hdr10": True}, False, True),
        ("DV", 7, 6, {"dv": True}, False, False),
        ("DV", 8, 1, {}, True, False),
        ("DV", 8, 1, {"hdr10": True}, False, True),
        ("DV", 8, 1, {"dv": True}, False, False),
        ("DV", 8, 2, {}, False, True),
        ("DV", 8, 4, {}, True, False),
        ("DV", 8, 4, {"hlg": True}, False, True),
        ("DV", 8, 4, {"hdr10": True}, True, False),
        ("DV", 8, 6, {"hdr10": True}, False, True),
        ("DV", 9, 2, {}, False, True),
        ("DV", 10, 1, {"hdr10": True}, False, True),
        ("DV", 10, 0, {"hdr10": True}, True, False),
    ],
)
def test_hdr_plans(hdrType, profile, compat, screen, toneMap, strip):
    plan = planHdr(hdrType, profile, compat, caps(**screen))
    assert plan.toneMap is toneMap
    assert plan.stripDolbyVision is strip
    if toneMap or strip:
        assert plan.reason


def test_audio_conversion_targets():
    assert planAudioConversion({"codec": "dts", "channels": 6, "profile": "DTS-HD MA"}, caps(channels=6)) == {
        "codec": "flac",
        "channels": 6,
        "bitrate": None,
    }
    plain = planAudioConversion({"codec": "dts", "channels": 6, "profile": "DTS"}, caps(channels=6))
    assert plain["codec"] == "aac" and plain["channels"] == 6
    quad = planAudioConversion({"codec": "ac3", "channels": 4}, caps(channels=6))
    assert quad["channels"] == 2
    mono = planAudioConversion({"codec": "mp2", "channels": 1}, caps())
    assert mono["channels"] == 1


def tvCaps(channels=6, flacStreams=False):
    return caps(
        audio=("aac", "ac3", "eac3", "flac"),
        containers=("mp4", "mkv", "webm"),
        mse=False,
        nativeHls=True,
        channels=channels,
        flacStreams=flacStreams,
    )


@pytest.mark.parametrize(
    "codec, profile", [("dts", "DTS-HD MA"), ("truehd", None), ("pcm_s24le", None), ("flac", None)]
)
@pytest.mark.parametrize("channels", [6, 8])
def test_a_tv_that_does_not_correct_flac_gets_aac(codec, profile, channels):
    target = planAudioConversion({"codec": codec, "channels": channels, "profile": profile}, tvCaps(channels))
    assert target["codec"] == "aac" and target["channels"] == 6
    row = videoRow(audio=((codec, channels),))
    row["streams"][1]["profile"] = profile
    decision = decide(row, tvCaps(channels))
    assert (decision.videoAction, decision.audioAction, decision.audioCodec) == ("copy", "convert", "aac")
    assert decision.audioChannels == 6


def test_a_tv_plays_stereo_flac_as_it_is():
    assert decide(videoRow(audio=(("flac", 2),)), tvCaps()).method == "direct"
    assert planAudioConversion({"codec": "alac", "channels": 2}, tvCaps())["codec"] == "aac"


def test_a_tv_that_corrects_flac_keeps_lossless_surround():
    tv = tvCaps(flacStreams=True)
    assert decide(videoRow(audio=(("flac", 6),)), tv).method == "direct"
    target = planAudioConversion({"codec": "dts", "channels": 6, "profile": "DTS-HD MA"}, tv)
    assert target == {"codec": "flac", "channels": 6, "bitrate": None}


def test_a_browser_keeps_surround_flac():
    decision = decide(videoRow(audio=(("flac", 6),)), caps(channels=6))
    assert (decision.audioAction, decision.audioCodec) == ("copy", "flac")


def test_capabilities_from_dict():
    parsed = DeviceCapabilities.fromDict(
        {
            "videoCodecs": ["H264", "hevc"],
            "audioCodecs": ["AAC"],
            "containers": ["mp4"],
            "nativeHls": True,
            "mse": False,
            "hdr": {"hdr10": True},
            "maxHeight": 1080,
            "maxAudioChannels": 6,
        }
    )
    assert parsed.videoCodecs == {"h264", "hevc"}
    assert parsed.audioCodecs == {"aac"}
    assert parsed.hdr10 and not parsed.hlg and not parsed.dolbyVision
    assert parsed.streamsHls
    assert parsed.maxHeight == 1080 and parsed.maxAudioChannels == 6
    empty = DeviceCapabilities.fromDict({})
    assert empty.maxAudioChannels == 2 and empty.maxHeight is None and not empty.streamsHls
