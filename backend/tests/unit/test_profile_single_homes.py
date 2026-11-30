"""Profile defaults and choices, music tiers, trust labels and the resolution ladder each come from one table."""

import dataclasses

import pytest
from pydantic import ValidationError

from app.api.v1.endpoints.media_profiles import MediaProfileCreate, MediaProfileUpdate
from app.services import media_profile, metadata_extractor, music_quality, release_trust, release_vocab, repacks
from app.services.automation import search_engine


def test_the_dataclass_and_the_create_request_start_from_profile_defaults():
    fields = {field.name: field.default for field in dataclasses.fields(media_profile.MediaProfile)}
    request = MediaProfileCreate(name="x")
    for setting, value in media_profile.PROFILE_DEFAULTS.items():
        assert getattr(request, setting) == value, setting
        if setting in fields and setting != "safety_template":
            assert fields[setting] == value, setting


def test_safety_template_defaults_come_from_release_trust():
    assert MediaProfileCreate(name="x").safety_template == release_trust.DEFAULT_TEMPLATE_FOR_NEW_PROFILES
    assert media_profile.MediaProfile(id=1, name="x").safety_template == release_trust.FALLBACK_TEMPLATE


@pytest.mark.parametrize("setting", sorted(media_profile.PROFILE_CHOICES))
def test_every_choice_setting_refuses_values_outside_its_table(setting):
    for value in media_profile.choiceValues(setting):
        MediaProfileUpdate(**{setting: value})
    with pytest.raises(ValidationError):
        MediaProfileUpdate(**{setting: "not-a-choice"})
    assert media_profile.PROFILE_DEFAULTS[setting] in media_profile.choiceValues(setting)


def test_repack_choices_follow_the_repack_policies():
    assert media_profile.choiceValues("repack_policy") == repacks.REPACK_POLICIES


def test_music_tiers_have_one_table():
    options = music_quality.tierOptions()
    assert [tier["value"] for tier in options["tiers"]] == music_quality.TIER_ORDER
    assert {tier["group"] for tier in options["tiers"]} == set(options["groups"])
    assert options["default_tiers"] == music_quality.DEFAULT_TIERS
    assert MediaProfileCreate(name="x").music_quality_tiers == music_quality.DEFAULT_TIERS
    for tier in options["tiers"]:
        assert tier["label"] == music_quality.label(tier["value"])
    assert music_quality.LOSSLESS_TIERS == {t["value"] for t in options["tiers"] if t["group"] != "Lossy"}


@pytest.mark.parametrize(
    "fields, tier",
    [
        ({"codec": "alac", "bit_depth": 16, "sample_rate": 44100}, "lossless_16_44"),
        ({"codec": "wavpack", "bit_depth": 24, "sample_rate": 96000}, "lossless_24_96"),
        ({"codec": "pcm_s24le", "bit_depth": 24, "sample_rate": 192000}, "lossless_24_192"),
        ({"codec": "dsd_lsbf"}, "dsd"),
    ],
)
def test_lossless_codecs_from_ffprobe(fields, tier):
    assert music_quality.tier_from_audio_info(fields) == tier


@pytest.mark.parametrize("fmt", ["FLAC", "ALAC", "WAV", "APE", "WAVPACK", "TAK", "TTA"])
def test_lossless_formats_from_titles_and_files_agree(fmt):
    assert release_vocab.isLosslessMusicFormat(fmt)
    assert music_quality.is_lossless(music_quality.tier_from_fields(fmt))
    assert music_quality.is_lossless(music_quality.tier_from_audio_info({"codec": fmt.lower()}))


def test_every_word_of_a_resolution_parses_to_it():
    for value, words in release_vocab.RESOLUTION_WORDS.items():
        for word in words:
            assert release_vocab.parseVideoTitle(f"Movie.2020.{word}.WEB-DL")["quality"] == value, word
    assert search_engine.RESOLUTION_QUERY_SYNONYMS["2160p"] == ("2160p", "4K", "UHD")


def test_measured_heights_use_the_same_ladder():
    assert [value for value, _ in release_vocab.RESOLUTION_MIN_HEIGHTS] == list(release_vocab.RESOLUTION_VALUES)
    assert metadata_extractor.qualityFromDimensions(3832, 1600) == "2160p"
    assert metadata_extractor.qualityFromDimensions(1280, 534) == "720p"


def test_trust_labels_cover_every_category():
    categories = release_trust.describeTemplate("trusted")["uploader_categories"]
    keys = [entry["key"] for entry in categories]
    assert "indexer_trusted" in keys
    for entry in categories:
        assert entry["name"] == release_trust.CATEGORY_LABELS[entry["key"]]
        assert entry["description"]


def test_the_balanced_description_names_the_balanced_sites():
    balanced = next(t for t in release_trust.templateOptions() if t["value"] == "balanced")
    for name, tier in release_trust.SITES.values():
        assert (name in balanced["description"]) == (tier == "balanced"), name
    trusted = next(t for t in release_trust.templateOptions() if t["value"] == "trusted")
    assert "default for new profiles" in trusted["description"]
