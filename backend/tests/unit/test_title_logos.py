"""Title logos are chosen from recorded TMDB images blocks by language, vote average and file type."""

import copy
import json
from pathlib import Path

import pytest

from app.services.metadata import extras
from app.services.metadata.tmdb import MOVIE_APPENDS, TV_APPENDS, tmdb_service

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "metadata"


def loadFixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture
def movieData():
    return {**loadFixture("tmdb_movie.json"), "images": loadFixture("tmdb_movie_images.json")}


@pytest.fixture
def tvData():
    return {**loadFixture("tmdb_tv.json"), "images": loadFixture("tmdb_tv_images.json")}


def test_the_region_language_logo_comes_first(movieData):
    assert extras.parseMovieExtras(movieData, "de")["logo_path"] == "/xc9C6jxDPQr2gn7Uuc7bJpfsiJ3.png"


def test_english_logos_follow_and_the_higher_vote_average_wins(movieData):
    assert extras.parseMovieExtras(movieData, "en")["logo_path"] == "/zAyA6wq5bqeGfJ3B5fdkdtYCB8G.png"
    assert extras.parseMovieExtras(movieData, "fr")["logo_path"] == "/zAyA6wq5bqeGfJ3B5fdkdtYCB8G.png"


def test_jpg_logos_are_skipped():
    images = {
        "logos": [
            {"iso_639_1": "en", "file_path": "/photo.jpg", "vote_average": 9},
            {"iso_639_1": "en", "file_path": "/vector.svg", "vote_average": 1},
        ]
    }
    assert extras.bestLogoPath(images, "en") == "/vector.svg"


def test_textless_logos_are_used_when_no_language_matches(movieData):
    movieData["images"]["logos"] = [logo for logo in movieData["images"]["logos"] if logo["iso_639_1"] != "en"]
    assert extras.parseMovieExtras(movieData, "fr")["logo_path"] == "/nY5FLZcbx5kdc6Yc4MfnX3tScWJ.png"


def test_logos_in_other_languages_are_never_chosen():
    images = {"logos": [{"iso_639_1": "ko", "file_path": "/korean.png", "vote_average": 10}]}
    assert extras.bestLogoPath(images, "en") is None
    assert extras.bestLogoPath(images, "ko") == "/korean.png"


def test_vote_count_breaks_ties():
    images = {
        "logos": [
            {"iso_639_1": "en", "file_path": "/few.png", "vote_average": 5, "vote_count": 1},
            {"iso_639_1": "en", "file_path": "/many.png", "vote_average": 5, "vote_count": 9},
        ]
    }
    assert extras.bestLogoPath(images, "en") == "/many.png"


def test_show_logo_prefers_english_over_textless(tvData):
    assert extras.parseTvExtras(tvData, "en")["logo_path"] == "/ggFHVNu6YYI5L9pCfOacjizRGt.png"


def test_an_images_block_without_logos_clears_the_logo(movieData):
    movieData["images"]["logos"] = []
    parsed = extras.parseMovieExtras(movieData, "en")
    assert "logo_path" in parsed and parsed["logo_path"] is None


def test_a_payload_without_images_keeps_the_stored_logo(movieData):
    trimmed = copy.deepcopy(movieData)
    trimmed.pop("images")
    parsed = extras.parseMovieExtras(trimmed, "en")
    assert parsed["trailer_key"] == "officialHD0" and "logo_path" not in parsed


def test_the_default_language_follows_the_release_region(movieData, monkeypatch):
    monkeypatch.setattr(tmdb_service, "releaseRegion", "AT")
    assert extras.parseMovieExtras(movieData)["logo_path"] == "/xc9C6jxDPQr2gn7Uuc7bJpfsiJ3.png"
    monkeypatch.setattr(tmdb_service, "releaseRegion", "US")
    assert tmdb_service.parse_movie_data(movieData)["logo_path"] == "/zAyA6wq5bqeGfJ3B5fdkdtYCB8G.png"


def test_an_anime_takes_the_logo_of_its_tmdb_match(tvData, monkeypatch):
    monkeypatch.setattr(tmdb_service, "releaseRegion", "US")
    animeData = loadFixture("anilist_anime.json")
    assert "logo_path" not in extras.parseAnimeExtras(animeData)
    assert extras.parseAnimeExtras(animeData, tvData)["logo_path"] == "/ggFHVNu6YYI5L9pCfOacjizRGt.png"


def test_region_languages_and_request_values():
    assert extras.regionLanguage("de") == "de"
    assert extras.regionLanguage("JP") == "ja"
    assert extras.regionLanguage("ZZ") == "en"
    assert extras.regionLanguage(None) == "en"
    assert extras.imageLanguages("DE") == "de,en,null"
    assert extras.imageLanguages("GB") == "en,null"


async def test_detail_requests_ask_for_images_in_the_region_languages(monkeypatch):
    requested = []

    async def fakeRequest(endpoint, params=None, ttl=None):
        requested.append((endpoint, params))
        return {}

    async def fakeRegion():
        return "FR"

    monkeypatch.setattr(tmdb_service, "_request", fakeRequest)
    monkeypatch.setattr(tmdb_service, "getReleaseRegion", fakeRegion)
    await tmdb_service.get_movie(603)
    await tmdb_service.get_tv(1396)
    assert requested == [
        ("movie/603", {"append_to_response": MOVIE_APPENDS, "include_image_language": "fr,en,null"}),
        ("tv/1396", {"append_to_response": TV_APPENDS, "include_image_language": "fr,en,null"}),
    ]
    assert "images" in MOVIE_APPENDS.split(",") and "images" in TV_APPENDS.split(",")
