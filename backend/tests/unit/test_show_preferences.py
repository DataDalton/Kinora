"""Picking tracks from a show's remembered choices."""

from app.services import show_preferences


def isText(stream):
    return stream.get("codec") in ("subrip", "ass", "webvtt")


SUBTITLES = [
    {"apiIndex": 3, "language": "eng", "codec": "hdmv_pgs_subtitle"},
    {"apiIndex": 4, "language": "eng", "codec": "subrip"},
    {"apiIndex": 5, "language": "eng", "codec": "subrip", "hearingImpaired": True},
    {"apiIndex": 6, "language": "ger", "codec": "subrip", "forced": True},
    {"apiIndex": 7, "language": "ger", "codec": "subrip"},
]


def stored(enabled, language=None, forced=False, hearingImpaired=False):
    return {
        "subtitle_enabled": enabled,
        "subtitle_language": language,
        "subtitle_forced": forced,
        "subtitle_hearing_impaired": hearingImpaired,
    }


def test_without_a_choice_nothing_is_decided():
    assert show_preferences.pickSubtitle(SUBTITLES, {}, isText) == (False, None)


def test_subtitles_off_decides_on_none():
    assert show_preferences.pickSubtitle(SUBTITLES, stored(False), isText) == (True, None)


def test_flags_pick_the_matching_track_and_text_comes_first():
    assert show_preferences.pickSubtitle(SUBTITLES, stored(True, "en"), isText)[1]["apiIndex"] == 4
    assert (
        show_preferences.pickSubtitle(SUBTITLES, stored(True, "en", hearingImpaired=True), isText)[1]["apiIndex"] == 5
    )
    assert show_preferences.pickSubtitle(SUBTITLES, stored(True, "de", forced=True), isText)[1]["apiIndex"] == 6
    assert show_preferences.pickSubtitle(SUBTITLES, stored(True, "de"), isText)[1]["apiIndex"] == 7


def test_a_language_the_file_lacks_leaves_the_choice_to_the_profile():
    assert show_preferences.pickSubtitle(SUBTITLES, stored(True, "fr"), isText) == (False, None)


def test_the_audio_language_applies_only_when_the_file_has_it():
    audio = [{"language": "jpn"}, {"language": "eng"}]
    assert show_preferences.audioLanguage(audio, {"audio_language": "en"}) == "en"
    assert show_preferences.audioLanguage(audio, {"audio_language": "de"}) is None
    assert show_preferences.audioLanguage(audio, {}) is None


def test_subtitle_choices_become_columns():
    assert show_preferences.subtitleChanges(None)["subtitle_enabled"] is None
    assert show_preferences.subtitleChanges({"enabled": False}) == {
        "subtitle_enabled": False,
        "subtitle_language": None,
        "subtitle_forced": None,
        "subtitle_hearing_impaired": None,
    }
    assert show_preferences.subtitleChanges({"enabled": True, "language": "ger", "hearingImpaired": True}) == {
        "subtitle_enabled": True,
        "subtitle_language": "de",
        "subtitle_forced": False,
        "subtitle_hearing_impaired": True,
    }


def test_the_autoplay_in_force_follows_the_override():
    assert show_preferences.describe({}, "show", 1, True)["effectiveAutoplayNext"] is True
    assert show_preferences.describe({"autoplay_next": False}, "show", 1, True)["effectiveAutoplayNext"] is False
    assert show_preferences.describe({"autoplay_next": True}, "anime", 2, False)["effectiveAutoplayNext"] is True
