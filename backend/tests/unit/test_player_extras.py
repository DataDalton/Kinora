"""Listen mode decisions, clip cut commands, clip links and file tokens, and prepared start markers."""

import time
from datetime import datetime, timedelta, timezone

import pytest

from app.services.ffmpeg_hardware import HardwareInfo
from app.services.offline import plan
from app.services.playback import clip_files, clips, prepare
from app.services.playback import decision as playbackDecision

CHROME = playbackDecision.DeviceCapabilities.fromDict(
    {"videoCodecs": ["h264"], "audioCodecs": ["aac", "opus"], "containers": ["mp4"], "mse": True}
)
CPU = HardwareInfo(kind="cpu", encoders={"libx264"}, decoders={"h264"}, filters={"scale", "format"})


def test_listen_copies_a_small_stereo_track():
    chosen = playbackDecision.decideListen(
        {"index": 1, "codec": "aac", "channels": 2, "bitRate": 128000}, CHROME, canTranscode=False
    )
    assert (chosen.method, chosen.streamType, chosen.videoAction, chosen.audioAction) == ("audio", "hls", None, "copy")


@pytest.mark.parametrize(
    "audio",
    [
        {"index": 1, "codec": "ac3", "channels": 6, "bitRate": 448000},
        {"index": 1, "codec": "aac", "channels": 6, "bitRate": 384000},
        {"index": 1, "codec": "aac", "channels": 2, "bitRate": 320000},
        {"index": 1, "codec": "aac", "channels": 2},
    ],
)
def test_listen_converts_large_or_surround_audio_to_stereo_aac(audio):
    chosen = playbackDecision.decideListen(audio, CHROME, canTranscode=True)
    assert chosen.audioAction == "convert" and chosen.audioCodec == "aac"
    assert chosen.audioChannels == 2 and chosen.audioBitrate == playbackDecision.LISTEN_AUDIO_BITRATE
    assert "Listen mode plays the audio only" in chosen.reasons[0]


def test_listen_refusals():
    with pytest.raises(playbackDecision.PlaybackRefused) as refused:
        playbackDecision.decideListen({"codec": "ac3", "channels": 6}, CHROME, canTranscode=False)
    assert refused.value.status == 403
    with pytest.raises(playbackDecision.PlaybackRefused) as missing:
        playbackDecision.decideListen(None, CHROME, canTranscode=True)
    assert missing.value.status == 404
    noHls = playbackDecision.DeviceCapabilities.fromDict({"audioCodecs": ["aac"]})
    with pytest.raises(playbackDecision.PlaybackRefused) as streamed:
        playbackDecision.decideListen({"codec": "aac", "channels": 2, "bitRate": 1000}, noHls, canTranscode=True)
    assert streamed.value.status == 415


def test_a_clip_request_seeks_before_the_input_and_stops_after_its_length():
    video = {"index": 0, "codec": "h264", "pixFmt": "yuv420p", "width": 1920, "height": 1080, "hdrType": "SDR"}
    clip = {"request_id": "r1", "rendition_key": "clipabc", "duration_seconds": 12.5, "start_seconds": 63.25}
    row = {"id": 4, "file_path": "/library/Movie.mkv"}
    request = clips.cutRequest(clip, row, video, {"index": 1}, 1.0)
    assert request["resultsKey"] == clips.CLIP_RESULTS_KEY and request["targetHeight"] == 720
    args = plan.buildConvertCommand(request, CPU, "/out/media.mp4")
    seek = args.index("-ss")
    assert args[seek + 1] == "63.250" and seek < args.index("-i")
    length = args.index("-t")
    assert args[length + 1] == "12.500" and length == args.index("-i") + 2
    plain = plan.buildConvertCommand({**request, "clipStart": None, "clipDuration": None}, CPU, "/out/media.mp4")
    assert "-ss" not in plain and "-t" not in plain


def test_max_seconds_validation():
    assert clips.validateMaxSeconds(" 90 ") == "90"
    for bad in ("4", "601", "abc", "1.5", ""):
        with pytest.raises(ValueError):
            clips.validateMaxSeconds(bad)


def test_links_match_only_their_clip_and_nonce():
    token = clips.linkToken(7, "nonce")
    clipId, mac = clips.parseLink(token)
    assert clipId == 7 and clips.linkMatches(7, "nonce", mac)
    assert not clips.linkMatches(8, "nonce", mac)
    assert not clips.linkMatches(7, "other", mac)
    assert not clips.linkMatches(7, None, mac)
    assert clips.parseLink("7.short") is None and clips.parseLink("") is None
    now = datetime.now(timezone.utc)
    assert clips.linkOpen({"share_nonce": "n", "share_expires_at": now + timedelta(hours=1)})
    assert not clips.linkOpen({"share_nonce": "n", "share_expires_at": now - timedelta(seconds=1)})
    assert not clips.linkOpen({"share_nonce": None, "share_expires_at": now + timedelta(hours=1)})


def test_link_with_an_id_past_the_integer_column_is_malformed():
    mac = "A" * clips.MAC_LENGTH
    assert clips.parseLink(f"{clips.MAX_CLIP_ID}.{mac}") == (clips.MAX_CLIP_ID, mac)
    assert clips.parseLink(f"{clips.MAX_CLIP_ID + 1}.{mac}") is None
    assert clips.parseLink(f"9999999999.{mac}") is None


def test_clip_file_tokens_name_one_clip_and_end_with_the_link():
    row = {"id": 3, "rendition_key": "clip0a1b"}
    token = clip_files.fileToken(row)
    assert clip_files.readFileToken(token, 3)["k"] == "clip0a1b"
    with pytest.raises(ValueError):
        clip_files.readFileToken(token, 4)
    expired = clip_files.fileToken(row, int(time.time()) - 5)
    with pytest.raises(ValueError):
        clip_files.readFileToken(expired, 3)
    sneaky = clip_files.fileToken({"id": 3, "rendition_key": "../x"})
    with pytest.raises(ValueError):
        clip_files.readFileToken(sneaky, 3)


def test_prepared_marker_follows_the_output_and_the_start_segment():
    record = {
        "profileId": 1,
        "fileId": 2,
        "decision": {"method": "remux"},
        "audioIndex": 1,
        "segmentStarts": [0.0, 6.0, 12.0],
        "startPosition": 7.0,
    }
    same = prepare.preparedKey({**record, "startPosition": 11.0})
    assert prepare.preparedKey(record) == same
    assert prepare.preparedKey({**record, "startPosition": 13.0}) != same
    assert prepare.preparedKey({**record, "decision": {"method": "transcode"}}) != same
    assert prepare.preparedKey(record).startswith(prepare.PREPARED_PREFIX)
