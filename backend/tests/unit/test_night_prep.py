"""Night prep, which files get a copy, what the copy is, when playback uses it, and the bitrate-by-content rule."""

from app.services.night_prep import measure, plan
from app.services.playback import decision as playbackDecision

GIB = 1024**3
CHROME = playbackDecision.DeviceCapabilities(
    videoCodecs=frozenset({"h264", "vp9", "av1"}),
    audioCodecs=frozenset({"aac", "mp3", "opus", "flac"}),
    containers=frozenset({"mp4", "webm"}),
    mse=True,
    maxHeight=1080,
)


def row(codec="hevc", width=3840, height=2160, size=20 * GIB, audio="truehd", hdr="HDR10", path="/kinora/media/A.mkv"):
    return {
        "id": 7,
        "file_path": path,
        "file_size": size,
        "duration_seconds": 7200.0,
        "bit_rate": 40_000_000,
        "hdr_type": hdr,
        "streams": [
            {"index": 0, "type": "video", "codec": codec, "width": width, "height": height, "pixFmt": "yuv420p10le"},
            {"index": 1, "type": "audio", "codec": audio, "channels": 8, "bitRate": 4_000_000},
            {"index": 2, "type": "audio", "codec": "ac3", "channels": 6, "bitRate": 640_000},
        ],
    }


def test_large_files_most_devices_convert_get_a_copy():
    big = row()
    assert set(plan.convertingProfiles(big)) >= {"Web browser", "Chromecast", "Phone"}
    assert plan.needsCopy(big)
    assert not plan.needsCopy(row(size=GIB))
    friendly = row(codec="h264", width=1920, height=1080, audio="aac", hdr="SDR", path="/kinora/media/B.mp4")
    friendly["streams"][0]["pixFmt"] = "yuv420p"
    assert not plan.needsCopy(friendly)
    audioOnly = dict(big, streams=[big["streams"][1]])
    assert not plan.needsCopy(audioOnly)


def test_the_copy_is_1080p_h264_scaled_by_the_title_factor():
    target = plan.copyTarget(row())
    assert target["targetHeight"] == 1080 and target["height"] == 1080 and target["width"] == 1920
    plain = target["targetBitrate"]
    assert plain == playbackDecision.videoBitrateFor("h264", 1080)
    assert plan.copyTarget(row(), 0.6)["targetBitrate"] == int(plain * 0.6)
    assert target["audioIndex"] == 1 and target["audioBitrate"] == plan.COPY_AUDIO_BITRATE
    small = row(width=1280, height=720)
    small["bit_rate"] = 1_000_000
    assert plan.copyTarget(small)["targetBitrate"] == 1_000_000
    assert plan.copyTarget(small)["targetHeight"] is None


def test_prepare_requests_carry_the_source_identity():
    target = plan.copyTarget(row(), 1.2)
    request = plan.prepareRequest(row(), "key1", target, 123)
    assert request["type"] == plan.REQUEST_PREPARE and request["mtimeNs"] == 123 and request["size"] == 20 * GIB
    assert request["video"]["hdrType"] == "HDR10" and request["kind"] == "video"
    assert plan.copyKey(row(), 123) != plan.copyKey(row(), 124)


def readyCopy(audioIndex=1, height=1080):
    return {
        "path": "/cache/prepared/key1.mp4",
        "size_bytes": 4 * GIB,
        "width": 1920,
        "height": height,
        "video_bitrate": 8_000_000,
        "audio_bitrate": 160_000,
        "audio_channels": 2,
        "audio_index": audioIndex,
        "duration_seconds": 7200.0,
    }


def decideOriginal(source, audio, caps=CHROME, **limits):
    return playbackDecision.decidePlayback(source, audio, None, caps, hardwareEncodes=(), **limits)


def test_playback_uses_a_ready_copy_that_fits():
    source = row()
    audio = source["streams"][1]
    chosen = decideOriginal(source, audio)
    assert chosen.method == playbackDecision.METHOD_TRANSCODE
    decided = plan.decideCopy(chosen, readyCopy(), source, audio, CHROME)
    assert decided is not None and decided.method == playbackDecision.METHOD_DIRECT
    assert "prepared copy" in decided.reasons[0]


def test_playback_keeps_converting_when_the_copy_does_not_fit():
    source = row()
    audio = source["streams"][1]
    chosen = decideOriginal(source, audio)
    other = source["streams"][2]
    assert plan.decideCopy(chosen, readyCopy(), source, other, CHROME) is None
    assert plan.decideCopy(chosen, readyCopy(), source, audio, CHROME, maxHeight=720) is None
    assert plan.decideCopy(chosen, readyCopy(), source, audio, CHROME, maxBitrate=3_000_000) is None
    assert plan.decideCopy(chosen, None, source, audio, CHROME) is None
    direct = playbackDecision.PlaybackDecision(method=playbackDecision.METHOD_DIRECT, streamType="file")
    assert plan.decideCopy(direct, readyCopy(), source, audio, CHROME) is None


def test_bitrate_need_factor_and_samples():
    assert measure.factorFor(measure.REFERENCE_BITRATE) == 1.0
    assert measure.factorFor(100_000) == measure.MIN_FACTOR
    assert measure.factorFor(50_000_000) == measure.MAX_FACTOR
    assert measure.sampleStarts(10) == [0.0]
    starts = measure.sampleStarts(3600)
    assert len(starts) == 3 and starts == sorted(starts) and starts[0] > 0
    short = measure.sampleStarts(45)
    assert (
        len(short) == 2 and short[1] - short[0] >= measure.SAMPLE_SECONDS and short[1] + measure.SAMPLE_SECONDS <= 45
    )
    command = measure.sampleCommand("/kinora/a.mkv", 90.0, 20.0, 0)
    assert command[-1] == "pipe:1" and "-crf" in command and command[command.index("-ss") + 1] == "90.000"


def test_conversions_scale_their_bitrate_by_content():
    source = row()
    audio = source["streams"][1]
    plain = decideOriginal(source, audio)
    cartoon = decideOriginal(source, audio, contentFactor=0.6)
    grainy = decideOriginal(source, audio, contentFactor=1.5)
    assert cartoon.targetBitrate == int(plain.targetBitrate * 0.6)
    assert grainy.targetBitrate == int(plain.targetBitrate * 1.5)
    capped = decideOriginal(source, audio, contentFactor=1.5, maxBitrate=5_000_000)
    assert capped.targetBitrate <= 5_000_000
