"""Language codes, names, release tokens and subtitle file names in services/languages."""

import pytest

from app.services import languages


@pytest.mark.parametrize(
    "path, expected",
    [
        ("Movie.English.srt", "en"),
        ("Movie.en.forced.srt", "en"),
        ("Movie.por.sdh.srt", "pt"),
        ("Movie.2020.WEB.srt", None),
        ("Movie.AAC.srt", None),
        ("Movie.hi.srt", "hi"),
        ("Movie.fr.hi.srt", "fr"),
        ("/media/Movie (2020)/Movie_Spanish.srt", "es"),
        ("Movie.srt", None),
        ("", None),
    ],
)
def test_language_from_file_name(path, expected):
    assert languages.languageFromFileName(path) == expected


@pytest.mark.parametrize(
    "value, expected",
    [
        ("ger", "de"),
        ("deu", "de"),
        ("jpn", "ja"),
        ("EN", "en"),
        (" fr ", "fr"),
        ("und", None),
        ("mul", None),
        ("zz", None),
        ("e1", None),
        ("english", None),
        (None, None),
        ("haw", "haw"),
    ],
)
def test_normalize_language(value, expected):
    assert languages.normalizeLanguage(value) == expected


def test_language_names():
    names = languages.languageNames()
    assert len(names) >= 180
    assert names["el"] == "Greek"
    assert names["fa"] == "Persian"
    assert names["en"] == "English"
    assert languages.languageName("ta") == "Tamil"
    assert languages.languageName("xx") == "XX"
    assert languages.languageName(None) == ""


def test_release_tokens():
    tokens = languages.releaseTokens()
    assert tokens["ROMANIAN"] == "ro"
    assert tokens["SWEDISH"] == "sv"
    assert tokens["TRUEFRENCH"] == "fr"
    assert tokens["GER"] == "de"
    assert "LATIN" not in tokens
    assert "LAO" not in tokens


def test_bracket_codes_are_iso_codes():
    assert languages.BRACKET_CODES <= set(languages.languageNames())
    assert "ts" not in languages.BRACKET_CODES


def test_scene_tokens_map_to_known_codes():
    assert set(languages.SCENE_LANGUAGE_TOKENS.values()) <= set(languages.languageNames())
