"""Player settings read over their defaults, take partial changes with null resets, reject values outside the
contract, and a title's audio and picture override sits on top of the profile's settings."""

import pytest

from app.services.playback import player_settings as ps


def test_a_profile_without_settings_reads_the_defaults():
    full = ps.fullSettings(None)
    assert full == ps.DEFAULT_SETTINGS
    assert full["audio"]["eq"] == {"preset": "flat", "bands": [0.0] * 10}
    assert full["music"] == {"repeat": "off", "shuffle": False, "crossfadeSeconds": 0}
    full["audio"]["boost"] = 150
    assert ps.DEFAULT_SETTINGS["audio"]["boost"] == 100


def test_stored_values_read_over_the_defaults_and_invalid_ones_are_ignored():
    stored = {"audio": {"boost": 150, "dialog": "loud"}, "picture": {"aspect": "zoom"}, "extra": {"x": 1}}
    full = ps.fullSettings(stored)
    assert full["audio"]["boost"] == 150
    assert full["audio"]["dialog"] == "off"
    assert full["picture"]["aspect"] == "zoom"
    assert "extra" not in full
    assert ps.fullSettings('{"music": {"shuffle": true}}')["music"]["shuffle"] is True
    assert ps.fullSettings("not json") == ps.DEFAULT_SETTINGS


def test_a_partial_change_merges_and_null_resets_a_leaf_or_a_section():
    stored = ps.mergeStored(None, ps.checkChanges({"audio": {"boost": 150, "night": "light"}}))
    assert stored == {"audio": {"boost": 150, "night": "light"}}
    stored = ps.mergeStored(stored, ps.checkChanges({"audio": {"boost": None}, "picture": {"brightness": 10}}))
    assert stored == {"audio": {"night": "light"}, "picture": {"brightness": 10}}
    stored = ps.mergeStored(stored, ps.checkChanges({"audio": None}))
    assert stored == {"picture": {"brightness": 10}}
    assert ps.mergeStored(stored, ps.checkChanges({"picture": {"brightness": None}})) is None


@pytest.mark.parametrize(
    "changes, field",
    [
        ({"audio": {"boost": 99}}, "audio.boost"),
        ({"audio": {"boost": 201}}, "audio.boost"),
        ({"audio": {"boost": 150.5}}, "audio.boost"),
        ({"audio": {"boost": True}}, "audio.boost"),
        ({"audio": {"balance": -101}}, "audio.balance"),
        ({"audio": {"delayMs": 30}}, "audio.delayMs"),
        ({"audio": {"delayMs": 2025}}, "audio.delayMs"),
        ({"audio": {"dialog": "max"}}, "audio.dialog"),
        ({"audio": {"night": "on"}}, "audio.night"),
        ({"audio": {"downmix": "surround"}}, "audio.downmix"),
        ({"audio": {"leveling": "yes"}}, "audio.leveling"),
        ({"audio": {"eq": {"preset": "flat", "bands": [0] * 9}}}, "audio.eq"),
        ({"audio": {"eq": {"preset": "flat", "bands": [13] + [0] * 9}}}, "audio.eq"),
        ({"audio": {"eq": {"preset": "loud", "bands": [0] * 10}}}, "audio.eq"),
        ({"audio": {"eq": {"preset": "custom"}}}, "audio.eq"),
        ({"audio": {"volume": 1}}, "audio.volume"),
        ({"picture": {"brightness": 51}}, "picture.brightness"),
        ({"picture": {"saturation": -101}}, "picture.saturation"),
        ({"picture": {"aspect": "2:1"}}, "picture.aspect"),
        ({"music": {"crossfadeSeconds": 13}}, "music.crossfadeSeconds"),
        ({"music": {"repeat": "two"}}, "music.repeat"),
        ({"sound": {}}, "playerSettings.sound"),
        ({"audio": 5}, "playerSettings.audio"),
    ],
)
def test_values_outside_the_contract_are_refused(changes, field):
    with pytest.raises(ps.PlayerSettingsError) as refused:
        ps.checkChanges(changes)
    assert field in str(refused.value)


def test_edges_of_every_range_are_accepted():
    checked = ps.checkChanges(
        {
            "audio": {"boost": 200, "balance": -100, "delayMs": -2000, "eq": {"preset": "custom", "bands": [12] * 10}},
            "picture": {"brightness": -50, "contrast": 50, "saturation": 100, "aspect": "21:9"},
            "music": {"repeat": "one", "shuffle": True, "crossfadeSeconds": 12},
        }
    )
    assert checked["audio"]["delayMs"] == -2000
    assert checked["audio"]["eq"]["bands"] == [12.0] * 10
    assert ps.checkChanges({"audio": {"boost": 150.0}})["audio"]["boost"] == 150


def test_equalizer_bands_round_to_one_decimal_and_named_presets_fill_their_bands():
    checked = ps.checkChanges({"audio": {"eq": {"preset": "custom:a1", "bands": [1.26, -0.04] + [0] * 8}}})
    assert checked["audio"]["eq"] == {"preset": "custom:a1", "bands": [1.3, 0.0] + [0.0] * 8}
    assert ps.checkChanges({"audio": {"eq": {"preset": "bassBoost"}}})["audio"]["eq"]["bands"] == [
        6.0,
        5.0,
        4.0,
        2.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
    ]


def test_a_title_overrides_audio_and_picture_only():
    with pytest.raises(ps.PlayerSettingsError):
        ps.checkChanges({"music": {"shuffle": True}}, ps.TITLE_SECTIONS)
    profile = {"audio": {"boost": 150, "night": "light"}, "music": {"shuffle": True}}
    title = {"audio": {"boost": 100}, "picture": {"contrast": 5}, "music": {"shuffle": False}}
    settings = ps.effectiveSettings(profile, title)
    assert settings["audio"]["boost"] == 100
    assert settings["audio"]["night"] == "light"
    assert settings["picture"]["contrast"] == 5
    assert settings["music"]["shuffle"] is True
    assert ps.titleOverride(title) == {"audio": {"boost": 100}, "picture": {"contrast": 5}}
    assert ps.titleOverride(None) is None
    assert ps.effectiveSettings(profile, None) == ps.fullSettings(profile)


def test_server_audio_is_a_full_audio_section():
    audio = ps.audioSettings({"dialog": "high", "boost": None})
    assert audio["dialog"] == "high"
    assert audio["boost"] == 100
    assert set(audio) == set(ps.DEFAULT_SETTINGS["audio"])
    with pytest.raises(ps.PlayerSettingsError) as refused:
        ps.audioSettings({"boost": 300})
    assert "serverAudio.boost" in str(refused.value)
    with pytest.raises(ps.PlayerSettingsError):
        ps.audioSettings(["off"])


def test_audio_counts_as_off_until_a_sound_changing_value_moves():
    assert ps.audioProcessingOff(ps.audioSettings({"leveling": True, "delayMs": 100, "keepSurroundOverArc": True}))
    assert not ps.audioProcessingOff(ps.audioSettings({"boost": 110}))
    assert not ps.audioProcessingOff(ps.audioSettings({"eq": {"preset": "custom", "bands": [0.5] + [0] * 9}}))
    assert ps.audioProcessingOff(ps.audioSettings({"eq": {"preset": "custom:z", "bands": [0] * 10}}))


def test_saved_presets_are_checked_and_get_an_id():
    presets = ps.checkPresets(
        [{"id": "mine", "name": "  Mine  ", "bands": [1] * 10}, {"name": "New", "bands": [-2.25] + [0] * 9}]
    )
    assert presets[0] == {"id": "mine", "name": "Mine", "bands": [1.0] * 10}
    assert presets[1]["name"] == "New" and ps.PRESET_ID_PATTERN.match(presets[1]["id"])
    assert presets[1]["bands"][0] == -2.2


@pytest.mark.parametrize(
    "presets, message",
    [
        ([{"id": "a", "name": "x", "bands": [0] * 10}] * 2, "repeats"),
        ([{"id": f"p{n}", "name": "x", "bands": [0] * 10} for n in range(21)], "at most 20"),
        ([{"id": "a", "name": "", "bands": [0] * 10}], "name"),
        ([{"id": "a", "name": "x" * 41, "bands": [0] * 10}], "name"),
        ([{"id": "a b", "name": "x", "bands": [0] * 10}], ".id"),
        ([{"id": "a", "name": "x", "bands": [0] * 10, "color": 1}], "unknown"),
        ([{"id": "a", "name": "x", "bands": [20] * 10}], "bands"),
        ("presets", "list"),
    ],
)
def test_invalid_presets_are_refused(presets, message):
    with pytest.raises(ps.PlayerSettingsError) as refused:
        ps.checkPresets(presets)
    assert message in str(refused.value)


def test_stored_presets_leave_out_broken_entries():
    stored = [{"id": "ok", "name": "Ok", "bands": [0] * 10}, {"id": "bad", "name": "", "bands": []}, "junk"]
    assert ps.storedPresets(stored) == [{"id": "ok", "name": "Ok", "bands": [0.0] * 10}]
    assert ps.storedPresets(None) == []
