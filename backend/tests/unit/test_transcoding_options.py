"""The transcoding option table drives validation, the ffmpeg command and the request schemas."""

import pytest
from pydantic import ValidationError

from app.schemas.transcoding import TranscodingJobCreate, TranscodingProfileCreate, TranscodingRuleCreate
from app.services import release_vocab, transcoding

ffmpeg = transcoding.ffmpeg_service


def command(profile, hardware=None):
    return ffmpeg.build_ffmpeg_command("/in/a.mp4", "/in/a_transcoded.mkv", profile, hardware)


def test_the_codec_fallback_is_the_profile_default():
    cmd = command({})
    assert cmd[cmd.index("-c:v") + 1] == transcoding.PROFILE_DEFAULTS["video_codec"] == "libx265"


@pytest.mark.parametrize(
    "codec, hardware, encoder",
    [
        ("libaom-av1", "nvidia", "av1_nvenc"),
        ("libaom-av1", "intel", "av1_qsv"),
        ("libvpx-vp9", "intel", "vp9_qsv"),
        ("libvpx-vp9", "amd", "vp9_vaapi"),
        ("libx265", "nvidia", "hevc_nvenc"),
        ("libvpx-vp9", "nvidia", "libvpx-vp9"),
        ("libx264", "cpu", "libx264"),
    ],
)
def test_the_codecs_the_page_offers_reach_their_hardware_encoder(codec, hardware, encoder):
    cmd = command({"video_codec": codec}, hardware)
    assert cmd[cmd.index("-c:v") + 1] == encoder


def test_every_offered_resolution_scales_to_its_height():
    for value in transcoding.TRANSCODE_RESOLUTIONS:
        assert value in release_vocab.RESOLUTION_VALUES
        cmd = command({"resolution": value})
        assert cmd[cmd.index("-vf") + 1] == f"scale=-2:{value[:-1]}"
    assert "-vf" not in command({"resolution": "original"})


def test_channel_layouts_map_to_channel_counts():
    cmd = command({"audio_channels": "5.1"})
    assert cmd[cmd.index("-ac") + 1] == "6"
    assert "-ac" not in command({"audio_channels": "original"})


@pytest.mark.parametrize(
    "settings",
    [
        {"video_quality_mode": "crf", "video_quality_value": 52},
        {"video_quality_mode": "crf", "video_quality_value": -1},
        {"video_quality_mode": "bitrate", "video_quality_value": 50},
        {"video_quality_mode": "bitrate", "video_quality_value": 100001},
        {"video_codec": "h264"},
        {"container": "avi"},
        {"resolution": "4k"},
        {"hardware_accel_type": "quantum"},
    ],
)
def test_out_of_range_or_unknown_settings_are_refused(settings):
    with pytest.raises(ValueError):
        transcoding.validateProfileSettings(settings)
    with pytest.raises(ValidationError):
        TranscodingProfileCreate(name="x", **settings)


def test_lossless_takes_any_value_and_the_bounds_are_inclusive():
    transcoding.validateProfileSettings({"video_quality_mode": "lossless", "video_quality_value": 9999})
    transcoding.validateProfileSettings({"video_quality_mode": "crf", "video_quality_value": 51})
    transcoding.validateProfileSettings({"video_quality_mode": "bitrate", "video_quality_value": 100})


def test_the_rule_request_takes_the_camel_case_keys_the_page_sends():
    rule = TranscodingRuleCreate.model_validate(
        {
            "name": "Big files",
            "triggerType": "on_import",
            "profileId": 3,
            "outputAction": "new_file",
            "mediaTypes": ["movie"],
            "useMediaProfileNaming": False,
            "conditions": {},
        }
    )
    assert (rule.trigger_type, rule.profile_id, rule.output_action) == ("on_import", 3, "new_file")
    assert rule.media_types == ["movie"]
    assert rule.use_media_profile_naming is False


def test_the_job_request_takes_camel_case_keys():
    job = TranscodingJobCreate.model_validate({"inputPath": "/a.mkv", "profileId": 2, "hardwareAccelType": "cpu"})
    assert (job.input_path, job.profile_id, job.hardware_accel_type) == ("/a.mkv", 2, "cpu")


def test_rule_choices_come_from_the_option_table():
    with pytest.raises(ValidationError):
        TranscodingRuleCreate.model_validate({"name": "x", "profileId": 1, "triggerType": "hourly"})
    with pytest.raises(ValidationError):
        TranscodingRuleCreate.model_validate({"name": "x", "profileId": 1, "mediaTypes": ["album"]})


def test_string_rows_and_objects_read_the_same():
    assert transcoding.jsonValue('{"codec": "h264"}') == {"codec": "h264"}
    assert transcoding.jsonValue({"codec": "h264"}) == {"codec": "h264"}
    assert transcoding.jsonValue(None) is None
    row = transcoding.rowDict({"id": 1, "conditions": '{"a": 1}', "profile_snapshot": "{}"})
    assert row["conditions"] == {"a": 1} and row["profile_snapshot"] == {}


def test_the_options_carry_the_ranges_and_defaults():
    options = transcoding.transcodingOptions()
    crf = next(mode for mode in options["quality_modes"] if mode["value"] == "crf")
    assert (crf["min"], crf["max"]) == (0, 51)
    assert options["profile_defaults"]["video_codec"] == "libx265"
    assert [c["value"] for c in options["video_codecs"]] == ["libx264", "libx265", "libaom-av1", "libvpx-vp9"]
