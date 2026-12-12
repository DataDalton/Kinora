"""A TMDB id written into a file or folder name decides the match, ahead of the title search."""

import pytest

from app.services.filename_parser import FilenameParser
from app.services.library_scanner import LibraryScanner
from app.services.media_matcher import MediaMatcher, taggedTmdbId


@pytest.mark.parametrize(
    "path, expected",
    [
        ("/movies/2 Fast 2 Furious (2003)/2 Fast 2 Furious (2003) [tmdbid-584] - [Bluray-2160p].mkv", 584),
        ("/movies/Film (2020) {tmdb-77}/Film.mkv", 77),
        ("/movies/Film (2020) [tmdbid=12]/Film [tmdbid-34].mkv", 34),
        ("/movies/Film (2020) [imdbid-tt0322259]/Film.mkv", None),
        (None, None),
    ],
)
def test_tagged_tmdb_id(path, expected):
    assert taggedTmdbId(path) == expected


async def test_a_tagged_name_skips_the_title_search(monkeypatch):
    matcher = MediaMatcher()

    async def getMovie(tmdbId):
        return {"id": tmdbId, "title": "2 Fast 2 Furious"}

    async def searchMovie(*args, **kwargs):
        raise AssertionError("A tagged file needs no search")

    monkeypatch.setattr(matcher.tmdb, "get_movie", getMovie)
    monkeypatch.setattr(matcher.tmdb, "search_movie", searchMovie)
    scanned = {"media_type": "movie", "title": "Wrong Words", "file_path": "/m/Film [tmdbid-584].mkv"}
    matched = await matcher.match_scanned_file(scanned)
    assert (matched["id"], matched["scanned_file"]) == (584, scanned)


async def test_a_tag_tmdb_does_not_know_falls_back_to_the_title(monkeypatch):
    matcher = MediaMatcher()

    async def getMovie(tmdbId):
        if tmdbId == 999:
            raise RuntimeError("not found")
        return {"id": tmdbId, "title": "Film"}

    async def searchMovie(title, year=None):
        return [{"id": 5, "title": "Film", "release_date": "2020-01-01"}]

    monkeypatch.setattr(matcher.tmdb, "get_movie", getMovie)
    monkeypatch.setattr(matcher.tmdb, "search_movie", searchMovie)
    scanned = {"media_type": "movie", "title": "Film", "year": 2020, "file_path": "/m/Film (2020) [tmdbid-999].mkv"}
    assert (await matcher.match_scanned_file(scanned))["id"] == 5


@pytest.mark.parametrize(
    "name, title, year",
    [
        (
            "Wednesday (2022) - S01E01 - Wednesdays Child is Full of Woe [Bluray-1080p][x265]-Ghost.mkv",
            "Wednesday",
            2022,
        ),
        (
            "Avatar - The Last Airbender (2024) - S02E01 - Somewhere Safe [WEBDL-1080p].mkv",
            "Avatar - The Last Airbender",
            2024,
        ),
        (
            "The Book of Boba Fett (2021) - S01E05 - Chapter 5 Return of the Mandalorian [WEBDL-2160p].mkv",
            "The Book of Boba Fett",
            2021,
        ),
        ("Show.Name.2024.S01E02.1080p.WEB.x264-GRP.mkv", "Show Name", 2024),
        ("Legacies - S01E01 - Pilot.mkv", "Legacies", None),
    ],
)
def test_show_names_give_the_title_and_year(name, title, year):
    parsed = FilenameParser().parse_show(name)
    assert (parsed["title"], parsed["year"]) == (title, year)


def test_the_file_name_wins_over_embedded_tags_and_short_specials_are_kept(tmp_path, monkeypatch):
    folder = tmp_path / "Star Wars Rebels (2014)" / "Specials"
    folder.mkdir(parents=True)
    special = folder / "Star Wars Rebels - S00E02 - Art Attack.mkv"
    special.write_bytes(b"x")
    scanner = LibraryScanner()
    # The release tagged the file with its episode name and encode year, and it is short and small.
    monkeypatch.setattr(
        scanner.metadata_extractor,
        "extract_metadata",
        lambda path: {"title": "Art Attack", "year": 2026, "duration": 180},
    )
    (scanned,) = scanner.scan_directory(str(tmp_path), "show")
    assert (scanned["title"], scanned["year"], scanned["season"], scanned["episode"]) == (
        "Star Wars Rebels",
        2014,
        0,
        2,
    )


async def test_episodes_of_one_show_share_one_lookup(monkeypatch):
    matcher = MediaMatcher()
    searches = []

    async def searchTv(title, year=None):
        searches.append((title, year))
        return [{"id": 9, "name": "Wednesday", "first_air_date": "2022-11-23"}]

    async def getTv(tmdbId):
        return {"id": tmdbId, "name": "Wednesday"}

    monkeypatch.setattr(matcher.tmdb, "search_tv", searchTv)
    monkeypatch.setattr(matcher.tmdb, "get_tv", getTv)
    files = [
        {"media_type": "show", "title": "Wednesday", "year": 2022, "file_path": f"/s/e{n}.mkv"} for n in (1, 2, 3)
    ]
    result = await matcher.batch_match_files(files)
    assert searches == [("Wednesday", 2022)]
    assert [entry["scanned_file"]["file_path"] for entry in result["matched"]] == [
        "/s/e1.mkv",
        "/s/e2.mkv",
        "/s/e3.mkv",
    ]


@pytest.mark.parametrize(
    "name, title, year",
    [
        ("Shelter 2026.mkv", "Shelter", 2026),
        ("The Matrix (1999) 1080p BluRay x264.mkv", "The Matrix", 1999),
        ("Inception.2010.2160p.WEB-DL.x265.mkv", "Inception", 2010),
    ],
)
def test_movie_names_give_the_title_and_year(name, title, year):
    parsed = FilenameParser().parse_movie(name)
    assert (parsed["title"], parsed["year"]) == (title, year)
