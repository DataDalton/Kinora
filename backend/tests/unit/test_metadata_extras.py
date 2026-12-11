"""Keywords, age ratings, studios, people and trailers are read from recorded TMDB and AniList payloads."""

import copy
import json
from pathlib import Path

import pytest

from app.services.metadata import extras
from app.services.metadata.anilist import anilist_service
from app.services.metadata.tmdb import MOVIE_APPENDS, TV_APPENDS, tmdb_service

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "metadata"


def loadFixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture
def movieData():
    return loadFixture("tmdb_movie.json")


@pytest.fixture
def tvData():
    return loadFixture("tmdb_tv.json")


@pytest.fixture
def animeData():
    return loadFixture("anilist_anime.json")


def test_movie_extras_from_a_recorded_payload(movieData):
    parsed = extras.parseMovieExtras(movieData)
    assert parsed["keywords"] == ["saving the world", "artificial intelligence (a.i.)", "dystopia"]
    assert parsed["certifications"] == {"US": "R", "GB": "15", "DE": "FSK 16"}
    assert parsed["studios"] == ["Village Roadshow Pictures", "Groucho II Film Partnership", "Warner Bros. Pictures"]
    assert parsed["directors"] == [{"id": 9339, "name": "Lilly Wachowski"}, {"id": 9340, "name": "Lana Wachowski"}]
    assert parsed["writers"] == [{"id": 9340, "name": "Lana Wachowski"}]
    assert [person["name"] for person in parsed["top_cast"]] == [
        "Keanu Reeves",
        "Laurence Fishburne",
        "Carrie-Anne Moss",
    ]
    assert parsed["top_cast"][0] == {
        "id": 6384,
        "name": "Keanu Reeves",
        "character": "Thomas A. Anderson / Neo",
        "profilePath": "/4D.jpg",
    }
    assert parsed["trailer_key"] == "officialHD0"
    assert parsed["metadata_extras_at"] is not None


def test_tv_extras_from_a_recorded_payload(tvData):
    parsed = extras.parseTvExtras(tvData)
    assert parsed["keywords"] == ["drug dealer", "cancer", "new mexico"]
    assert parsed["certifications"] == {"US": "TV-MA", "DE": "16", "BR": "18"}
    assert parsed["studios"] == [
        "Sony Pictures Television Studios",
        "High Bridge Productions",
        "Gran Via Productions",
    ]
    assert parsed["directors"] == [{"id": 66633, "name": "Vince Gilligan"}]
    assert parsed["top_cast"][1]["character"] == "Jesse Pinkman"
    assert parsed["trailer_key"] == "HhesaQXLuRY"


def test_anime_extras_from_a_recorded_payload(animeData):
    parsed = extras.parseAnimeExtras(animeData)
    assert parsed["keywords"] == ["Gore", "Military", "Survival", "Tragedy"]
    assert parsed["certifications"] == {}
    assert parsed["directors"] == [{"id": 100994, "name": "Tetsurou Araki"}]
    assert parsed["top_cast"] == [
        {
            "id": 95672,
            "name": "Yuki Kaji",
            "character": "Eren Yeager",
            "profilePath": "https://s4.anilist.co/kaji.jpg",
        },
        {"id": None, "name": "Titan", "character": None, "profilePath": "https://s4.anilist.co/titan.jpg"},
    ]
    assert parsed["trailer_key"] == "LHtdKWJdif4"
    assert "studios" not in parsed


def test_an_adult_anime_is_rated_for_adults_everywhere(animeData):
    animeData["isAdult"] = True
    assert extras.parseAnimeExtras(animeData)["certifications"] == {"*": "18+"}


def test_an_anime_with_a_tmdb_match_takes_its_ratings_and_trailer(animeData, tvData):
    animeData["trailer"] = None
    parsed = extras.parseAnimeExtras(animeData, tvData)
    assert parsed["certifications"] == {"US": "TV-MA", "DE": "16", "BR": "18"}
    assert parsed["trailer_key"] == "HhesaQXLuRY"
    animeData["isAdult"] = True
    assert extras.parseAnimeExtras(animeData, tvData)["certifications"]["*"] == "18+"


def test_payloads_without_the_appended_blocks_give_no_extras(movieData, tvData, animeData):
    for key in ("keywords", "videos"):
        trimmed = copy.deepcopy(movieData)
        trimmed.pop(key)
        assert extras.parseMovieExtras(trimmed) == {}
    trimmed = copy.deepcopy(tvData)
    trimmed.pop("content_ratings")
    assert extras.parseTvExtras(trimmed) == {}
    animeData.pop("tags")
    assert extras.parseAnimeExtras(animeData) == {}
    assert extras.parseMovieExtras(None) == {}


def test_top_cast_is_capped(movieData):
    movieData["credits"]["cast"] = [
        {"id": index, "name": f"Actor {index}", "character": "Extra", "order": index} for index in range(40)
    ]
    topCast = extras.parseMovieExtras(movieData)["top_cast"]
    assert len(topCast) == extras.TOP_CAST_LIMIT
    assert topCast[0]["name"] == "Actor 0"


def test_trailer_choice_prefers_trailers_then_official_then_size():
    def video(key, kind="Trailer", official=True, size=1080, published="2020-01-01", site="YouTube"):
        return {"key": key, "type": kind, "official": official, "size": size, "published_at": published, "site": site}

    assert extras.bestTrailerKey({"results": [video("teaser", kind="Teaser"), video("fan", official=False)]}) == "fan"
    assert extras.bestTrailerKey({"results": [video("fan", official=False), video("own")]}) == "own"
    assert extras.bestTrailerKey({"results": [video("small", size=480), video("large", size=2160)]}) == "large"
    assert extras.bestTrailerKey({"results": [video("clip", kind="Clip"), video("vimeo", site="Vimeo")]}) is None
    assert extras.bestTrailerKey({"results": [video("teaser", kind="Teaser")]}) == "teaser"
    assert extras.bestTrailerKey(None) is None


def test_movie_certification_prefers_the_theatrical_rating():
    releaseDates = {
        "results": [
            {
                "iso_3166_1": "gb",
                "release_dates": [
                    {"certification": "12", "type": 5},
                    {"certification": "12A", "type": 3},
                ],
            },
            {"iso_3166_1": "JP", "release_dates": [{"certification": "G", "type": 7}]},
        ]
    }
    assert extras.movieCertifications(releaseDates) == {"GB": "12A", "JP": "G"}


def test_parsed_movies_and_shows_carry_the_extra_columns(movieData, tvData):
    movie = tmdb_service.parse_movie_data(movieData)
    assert movie["keywords"][0] == "saving the world"
    assert movie["certifications"]["US"] == "R"
    assert movie["title"] == "The Matrix"
    show = tmdb_service.parse_tv_data(tvData)
    assert show["certifications"]["US"] == "TV-MA"
    assert show["title"] == "Breaking Bad"
    olderPayload = {key: value for key, value in movieData.items() if key not in ("keywords", "videos")}
    assert "keywords" not in tmdb_service.parse_movie_data(olderPayload)


def test_parsed_anime_carry_the_extra_columns_and_keep_their_studios(animeData):
    parsed = anilist_service.parse_anime_data(animeData)
    assert parsed["studios"] == ["Wit Studio", "Production I.G"]
    assert parsed["keywords"][0] == "Gore"
    assert parsed["trailer_key"] == "LHtdKWJdif4"


async def test_detail_requests_append_keywords_ratings_and_videos(monkeypatch):
    requested = []

    async def fakeRequest(endpoint, params=None, ttl=None):
        requested.append((endpoint, params))
        return {}

    async def fakeRegion():
        return "US"

    monkeypatch.setattr(tmdb_service, "_request", fakeRequest)
    monkeypatch.setattr(tmdb_service, "getReleaseRegion", fakeRegion)
    await tmdb_service.get_movie(603)
    await tmdb_service.get_tv(1396)
    assert requested == [
        ("movie/603", {"append_to_response": MOVIE_APPENDS, "include_image_language": "en,null"}),
        ("tv/1396", {"append_to_response": TV_APPENDS, "include_image_language": "en,null"}),
    ]
    assert {"release_dates", "keywords", "videos", "credits"} <= set(MOVIE_APPENDS.split(","))
    assert {"content_ratings", "keywords", "videos", "credits"} <= set(TV_APPENDS.split(","))


async def test_the_anime_query_asks_for_tags_trailer_staff_and_cast(monkeypatch, animeData):
    queries = []

    async def fakeQuery(query, variables=None, ttl=None):
        queries.append(query)
        return {"Media": animeData}

    monkeypatch.setattr(anilist_service, "_query", fakeQuery)
    assert (await anilist_service.get_anime(16498))["id"] == 16498
    for field in ("tags", "isMediaSpoiler", "trailer", "directorStaff", "castCharacters", "voiceActors"):
        assert field in queries[0]


def test_detail_responses_name_the_extras_in_camel_case():
    item = {"id": 1, "top_cast": [{"name": "A"}], "trailer_key": "abc", "keywords": None}
    detail = extras.withDetailExtras(item)
    assert detail["topCast"] == [{"name": "A"}]
    assert detail["trailerKey"] == "abc"
    assert detail["keywords"] == []
    assert detail["certifications"] == {}
    assert detail["studios"] == []
    assert detail["directors"] == []
    assert detail["top_cast"] == [{"name": "A"}]
    assert extras.withDetailExtras(None) is None
