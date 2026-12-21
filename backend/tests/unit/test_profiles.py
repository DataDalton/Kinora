"""Bedtime windows, limit reasons with an injected clock, the content filter of profiles that are not
kids profiles, and the track choice from profile language preferences."""

from datetime import datetime, time

import pytest

from app.api.v1.endpoints.playback import chooseAudio, chooseSubtitle
from app.services import profiles

STREAMS = [
    {"type": "video", "index": 0, "codec": "h264"},
    {"type": "audio", "index": 1, "codec": "aac", "language": "eng", "default": True},
    {"type": "audio", "index": 2, "codec": "aac", "language": "ger"},
]
SUBTITLES = [
    {"type": "subtitle", "apiIndex": 3, "codec": "subrip", "language": "ger", "forced": True},
    {"type": "subtitle", "apiIndex": 4, "codec": "subrip", "language": "ger"},
    {"type": "subtitle", "apiIndex": 5, "codec": "hdmv_pgs_subtitle", "language": "fre"},
    {"type": "subtitle", "apiIndex": 6, "codec": "subrip", "language": "eng", "forced": True},
]


@pytest.mark.parametrize(
    "start, end, current, expected",
    [
        ("20:00", "07:00", time(21, 0), True),
        ("20:00", "07:00", time(6, 59), True),
        ("20:00", "07:00", time(7, 0), False),
        ("20:00", "07:00", time(19, 59), False),
        ("13:00", "15:00", time(14, 0), True),
        ("13:00", "15:00", time(15, 0), False),
        ("13:00", "13:00", time(13, 0), False),
        (None, "07:00", time(3, 0), False),
    ],
)
def test_bedtime_windows_may_run_past_midnight(start, end, current, expected):
    assert profiles.inBedtime(start, end, current) is expected


def test_limit_reasons_follow_the_injected_clock():
    profile = {"name": "Mia", "daily_minutes": 30, "bedtime_start": time(20, 0), "bedtime_end": time(7, 0)}
    noon = datetime(2026, 12, 2, 12, 0)
    assert profiles.limitReason(profile, 29 * 60, noon) is None
    assert profiles.limitReason(profile, 30 * 60, noon) == "Mia has used up today's watch time. It resets at midnight."
    night = datetime(2026, 12, 2, 22, 15)
    assert profiles.limitReason(profile, 0, night) == "It is bedtime for Mia. Watching opens again at 07:00."
    snapshot = profiles.limitSnapshot({"id": 1, **profile})
    assert snapshot["bedtime_start"] == "20:00:00"
    assert profiles.limitReason(snapshot, 0, night) == "It is bedtime for Mia. Watching opens again at 07:00."
    assert profiles.limitSnapshot({"name": "Free", "daily_minutes": None}) is None


async def test_profiles_that_are_not_kids_profiles_see_everything():
    adult = {"id": 1, "is_kids": False}
    for mediaType in ("movie", "show", "anime", "episode", "anime_episode", "album", "track", "artist"):
        assert await profiles.profileContentFilter(None, adult, mediaType, "item") == ("TRUE", [])
    with pytest.raises(ValueError):
        await profiles.profileContentFilter(None, adult, "podcast", "item")


async def test_kids_music_filter_needs_no_ratings():
    condition, params = await profiles.profileContentFilter(None, {"is_kids": True}, "track", "t")
    assert params == []
    assert "t.explicit" in condition and "t.explicit_lyrics" in condition


async def test_pins_hash_and_verify():
    hashed = await profiles.hashPin("2580")
    assert hashed != "2580"
    assert await profiles.verifyPin("2580", hashed)
    assert not await profiles.verifyPin("2581", hashed)
    assert not await profiles.verifyPin(None, hashed)
    assert profiles.PIN_PATTERN.match("1234") and profiles.PIN_PATTERN.match("12345678")
    assert not profiles.PIN_PATTERN.match("123") and not profiles.PIN_PATTERN.match("12a4")


def test_audio_preference_picks_the_language_and_a_request_wins():
    assert chooseAudio(STREAMS, None)["index"] == 1
    assert chooseAudio(STREAMS, None, "de")["index"] == 2
    assert chooseAudio(STREAMS, None, "deu")["index"] == 2
    assert chooseAudio(STREAMS, None, "ja")["index"] == 1
    assert chooseAudio(STREAMS, 1, "de")["index"] == 1


def test_subtitle_preference_picks_a_full_text_track_unless_the_audio_matches():
    english = STREAMS[1]
    german = STREAMS[2]
    assert chooseSubtitle(SUBTITLES, None, False, english, "de")["apiIndex"] == 4
    # With the audio already in that language only the forced track of the audio language shows.
    assert chooseSubtitle(SUBTITLES, None, False, german, "de")["apiIndex"] == 3
    # Image subtitles would force a conversion, so only text tracks count.
    assert chooseSubtitle(SUBTITLES, None, False, english, "fr")["apiIndex"] == 6
    assert chooseSubtitle(SUBTITLES, None, True, english, "de") is None
    assert chooseSubtitle(SUBTITLES, 3, True, english, "de")["apiIndex"] == 3
