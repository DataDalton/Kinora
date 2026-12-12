"""Monitored defaults of synced rows, the TMDB season batching, and season 0 in names and parsing."""

from datetime import date

import pytest

from app.services import anime_sync, episode_matching, naming_tokens
from app.services.filename_parser import FilenameParser
from app.services.metadata import tmdb as tmdbModule
from app.services.metadata.tmdb import tmdb_service
from app.services.show_sync import newRowMonitored
from app.tasks.download_monitor import parse_episode_info

ADDED = date(2024, 6, 1)


@pytest.mark.parametrize("mode", ["all", "future", "existing", "none", None, "unknown"])
def test_specials_start_unmonitored_under_every_setting(mode):
    assert newRowMonitored(True, mode, ADDED, 0, "2030-01-01") is False
    assert newRowMonitored(True, mode, ADDED, 0, "2001-01-01") is False


@pytest.mark.parametrize(
    "mode, airDate, expected",
    [
        ("all", "2001-01-01", True),
        ("all", None, True),
        (None, "2001-01-01", True),
        ("none", "2030-01-01", False),
        ("future", "2024-05-31", False),
        ("future", "2024-06-01", True),
        ("future", None, True),
        ("existing", "2024-05-31", True),
        ("existing", "2024-06-01", False),
        ("existing", None, False),
    ],
)
def test_regular_rows_follow_the_season_monitoring_choice(mode, airDate, expected):
    assert newRowMonitored(True, mode, ADDED, 1, airDate) is expected


def test_an_unmonitored_show_monitors_nothing_new():
    assert newRowMonitored(False, "all", ADDED, 1, "2030-01-01") is False


@pytest.mark.parametrize(
    "schedule, expected",
    [
        ({"episodes": 12, "airDates": {}, "nextEpisode": None}, 12),
        ({"episodes": None, "airDates": {1: None, 2: None}, "nextEpisode": 5}, 5),
        ({"episodes": None, "airDates": {7: None}, "nextEpisode": None}, 7),
        ({"episodes": None, "airDates": {}, "nextEpisode": None}, None),
    ],
)
def test_anime_episode_total(schedule, expected):
    assert anime_sync.episodeTotal(schedule) == expected


async def test_seasons_are_fetched_in_batches_appended_to_the_show_request(monkeypatch):
    requests = []

    async def fakeRequest(endpoint, params=None, ttl=None):
        requests.append((endpoint, params["append_to_response"]))
        numbers = [int(part.split("/")[1]) for part in params["append_to_response"].split(",")]
        return {f"season/{n}": {"episodes": [{"episode_number": 1}]} for n in numbers if n != 3}

    monkeypatch.setattr(tmdb_service, "_request", fakeRequest)
    numbers = list(range(0, tmdbModule.SEASONS_PER_REQUEST + 5))
    seasons = await tmdb_service.get_tv_seasons(42, numbers)

    assert len(requests) == 2
    assert requests[0][1].split(",")[0] == "season/0"
    assert sorted(seasons) == [n for n in numbers if n != 3]


def test_season_zero_renders_in_names():
    context = naming_tokens.build_show_context(
        {"title": "Show"}, {"season_number": 0, "episode_number": 4, "episode_title": "Making Of"}, None, None
    )
    assert naming_tokens.render("Season {Season:00}", context) == "Season 00"
    assert naming_tokens.render("{Show Title} - S{Season:00}E{Episode:00}", context) == "Show - S00E04"


def test_special_file_names_keep_season_zero():
    assert parse_episode_info("Show.S00E04.1080p.mkv")["season_number"] == 0
    parsed = FilenameParser().parse_show("Show - S00E04 - Making Of - 1080p.mkv")
    assert (parsed["season"], parsed["episode"], parsed["episode_title"]) == (0, 4, "Making Of")


@pytest.mark.parametrize(
    "fileName, part",
    [
        ("Rebels.S01E01.Spark.of.Rebellion.Part.1.mkv", 1),
        ("Rebels S01E01 Spark of Rebellion pt2.mkv", 2),
        ("Rebels - S01E01 - Spark of Rebellion (Part 2).mkv", 2),
        ("Rebels.S01E01.Spark.of.Rebellion.1080p.mkv", None),
        ("Rebels.S01E01.Departure.mkv", None),
    ],
)
def test_part_markers(fileName, part):
    assert episode_matching.filePart(fileName) == part


def test_library_part_reads_only_the_suffix_withpart_writes():
    assert episode_matching.libraryPart(episode_matching.withPart("/lib/Show - S00E01.mkv", 2)) == 2
    assert episode_matching.libraryPart("/lib/Show - S02E10 - The Reckoning Part 2.mkv") is None


@pytest.mark.parametrize(
    "title, fileName, expected",
    [
        ("Spark of Rebellion", "Star.Wars.Rebels.S01E01.Spark.of.Rebellion.1080p.mkv", True),
        ("Spark of Rebellion", "Star.Wars.Rebels.S01E01.Spark.Of.Rebelion.mkv", True),
        ("Droids in Distress", "Star.Wars.Rebels.S01E01.Spark.of.Rebellion.mkv", False),
        ("Spark of Rebellion", "Star.Wars.Rebels.S01E01.1080p.mkv", False),
        (None, "Star.Wars.Rebels.S01E01.mkv", False),
    ],
)
def test_title_in_name(title, fileName, expected):
    assert episode_matching.titleInName(title, fileName) is expected


@pytest.mark.parametrize(
    "fileName, season, episodes",
    [
        ("Star Wars Rebels - S04E15-E16 - Family Reunion – and Farewell.mkv", 4, [15, 16]),
        ("Rebels.S04E15E16.1080p.mkv", 4, [15, 16]),
        ("Rebels.S04E15-16.mkv", 4, [15, 16]),
        ("Rebels 4x15-16.mkv", 4, [15, 16]),
        ("Rebels.S01E09.10bit.mkv", 1, [9]),
        ("Rebels.S01E05.1080p.mkv", 1, [5]),
        ("Rebels - S01E06 - Empire Day 1.mkv", 1, [6]),
    ],
)
def test_multi_episode_names(fileName, season, episodes):
    ref = episode_matching.parseFile(fileName)
    assert (ref.season, ref.episodes) == (season, episodes)


@pytest.mark.parametrize(
    "fileName, part",
    [("Show - S01E01-part1.mkv", 1), ("Show S01E01 cd2.mkv", 2), ("Show S01E01 Part 1.mkv", 1)],
)
def test_cd_and_dash_part_markers(fileName, part):
    assert episode_matching.parseFile(fileName).part == part


@pytest.mark.parametrize(
    "first, second, expected",
    [
        ("Family Reunion – and Farewell", "Family Reunion - and Farewell (1)", True),
        ("Twilight of the Apprentice 2", "Twilight of the Apprentice", True),
        ("Idiots Array", "Idiot's Array", True),
        ("Empire Day 1", "Gathering Forces", False),
    ],
)
def test_titles_match_ignoring_punctuation_and_part_numbers(first, second, expected):
    assert episode_matching.titlesMatch(first, second) is expected


def test_parts_play_in_order():
    files = [
        {"id": 1, "file_path": "/s/Show - S02E19 - pt2.mkv"},
        {"id": 2, "file_path": "/s/Show - S02E19 - pt1.mkv"},
        {"id": 3, "file_path": "/s/Show - S02E18.mkv"},
    ]
    assert episode_matching.firstPart(files, files[0])["id"] == 2
    assert episode_matching.nextPartFileId(files, files[1]) == 1
    assert episode_matching.nextPartFileId(files, files[0]) is None
    assert episode_matching.nextPartFileId(files, files[2]) is None


def test_shared_file_start_uses_the_chapter_nearest_the_half():
    chapters = [{"start": 0}, {"start": 600}, {"start": 1290}, {"start": 2000}]
    assert episode_matching.sharedFileStart(chapters, 2600, 0, 2) == 0
    assert episode_matching.sharedFileStart(chapters, 2600, 1, 2) == 1290
    assert episode_matching.sharedFileStart([], 2600, 1, 2) == 0


def showContext(numbers):
    episodeInfo = {
        "season_number": 4,
        "episode_number": numbers[0],
        "episode_numbers": numbers,
        "episode_title": "Farewell",
    }
    return naming_tokens.build_show_context({"title": "Star Wars Rebels"}, episodeInfo, None, None)


@pytest.mark.parametrize(
    "fmt, numbers, expected",
    [
        (
            "{Show Title} - S{Season:00}E{Episode:00} - {Episode Title}",
            [15, 16],
            "Star Wars Rebels - S04E15-E16 - Farewell",
        ),
        ("{Show Title} - S{Season:00}E{Episode:00} - {Episode Title}", [15], "Star Wars Rebels - S04E15 - Farewell"),
        ("{Show Title} - {Season}x{Episode:00}", [15, 16], "Star Wars Rebels - 4x15-16"),
        ("{Show Title} - s{Season:00}e{Episode:00}", [1, 2, 3], "Star Wars Rebels - s04e01-e03"),
    ],
)
def test_multi_episode_files_are_named_with_their_range(fmt, numbers, expected):
    assert naming_tokens.render(fmt, showContext(numbers)) == expected


def test_rename_plan_keeps_a_multi_episode_range_and_parts():
    from app.services import rename_plan

    naming = rename_plan.namingFromProfile("show", None)
    folder = "/library/Star Wars Rebels/Season 04"
    sources = [
        f"{folder}/Star Wars Rebels - S04E15-E16 - Family Reunion.mkv",
        # Recorded on two episodes though its name lost the second number.
        f"{folder}/Star Wars Rebels - S04E13 - Story.mkv",
        f"{folder}/Star Wars Rebels - S02E19 - Twilight of the Apprentice - pt2.mkv",
        f"{folder}/Star Wars Rebels - S00E05 - Spark of Rebellion.mkv",
    ]
    row = {
        "id": 1,
        "title": "Star Wars Rebels",
        "episode_file_numbers": {sources[1]: [(4, 13), (4, 14)]},
    }
    entries = rename_plan.planItemPaths("show", row, naming, "/library", sources)
    names = [entry.newPath.rsplit("/", 1)[-1] for entry in entries]
    assert "S04E15-E16" in names[0]
    assert "S04E13-E14" in names[1]
    assert "S02E19" in names[2] and names[2].endswith(" - pt2.mkv")
    assert "S00E05" in names[3]


def test_episode_title_ends_at_the_release_tags():
    parsed = FilenameParser().parse_show(
        "Show (2022) - S03E03 - The Secret Fire [WEBDL-2160p][EAC3 5.1][x265]-Group.mkv"
    )
    assert (parsed["season"], parsed["episode"], parsed["episode_title"]) == (3, 3, "The Secret Fire")


def test_a_part_number_is_read_ahead_of_bracketed_release_tags():
    name = "Star Wars Rebels (2014) - S02E20 - Twilight of the Apprentice 2 [Bluray-1080p][AC3 5.1][x265]-RCVR.mkv"
    ref = episode_matching.parseFile(name)
    assert (ref.title, episode_matching.trailingNumber(ref.title)) == ("Twilight of the Apprentice 2", 2)
