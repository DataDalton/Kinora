"""The naming token engine, its defaults, contexts built from rows and release names, and unknown token detection."""

from datetime import date

import pytest

from app.services import naming_tokens


def test_shows_and_anime_default_to_a_folder_per_season():
    assert naming_tokens.NAMING_DEFAULTS["show_folder_format"].endswith("/Season {Season:00}")
    assert naming_tokens.NAMING_DEFAULTS["anime_folder_format"].endswith("/Season {Season:00}")
    assert "S{Season:00}E{Episode:00}" in naming_tokens.NAMING_DEFAULTS["show_naming_format"]
    assert naming_tokens.NAMING_DEFAULTS["music_track_naming_format"] == "{track:00} - {title}"


def test_every_default_and_preset_uses_known_tokens():
    formats = [value for key, value in naming_tokens.NAMING_DEFAULTS.items() if key.endswith("_format")]
    for kind in ("movie", "show", "anime"):
        for preset in naming_tokens.NAMING_PRESETS[kind]:
            formats += [preset["folder"], preset["file"]]
    for presets in naming_tokens.NAMING_PRESETS["music"].values():
        formats += [preset["format"] for preset in presets]
    for fmt in formats:
        assert naming_tokens.unknown_tokens(fmt) == [], fmt


def test_the_first_preset_of_each_type_is_the_default():
    for kind in ("movie", "show", "anime"):
        first = naming_tokens.NAMING_PRESETS[kind][0]
        assert first["folder"] == naming_tokens.NAMING_DEFAULTS[f"{kind}_folder_format"]
        assert first["file"] == naming_tokens.NAMING_DEFAULTS[f"{kind}_naming_format"]


def test_show_presets_all_use_season_folders():
    for preset in naming_tokens.NAMING_PRESETS["show"]:
        assert preset["folder"].endswith("/Season {Season:00}"), preset["name"]


@pytest.mark.parametrize(
    "profile, column, expected",
    [
        (None, "show_folder_format", naming_tokens.NAMING_DEFAULTS["show_folder_format"]),
        ({"show_folder_format": ""}, "show_folder_format", naming_tokens.NAMING_DEFAULTS["show_folder_format"]),
        ({"show_folder_format": "{Show Title}"}, "show_folder_format", "{Show Title}"),
        ({}, "illegal_char_replacement", "_"),
        ({"illegal_char_replacement": ""}, "illegal_char_replacement", ""),
        ({"colon_replacement": None}, "colon_replacement", " -"),
    ],
)
def test_naming_format_resolves_one_way(profile, column, expected):
    assert naming_tokens.namingFormat(profile, column) == expected


def test_naming_format_reads_objects_too():
    class Request:
        illegal_char_replacement = "-"

    assert naming_tokens.namingFormat(Request(), "illegal_char_replacement") == "-"


def test_movie_context_from_a_release_name():
    ctx = naming_tokens.build_movie_context(
        {"title": "Movie", "release_date": None}, None, "[SubsPlease] Movie (1080p) [ABCD1234]"
    )
    assert ctx["Release Group"] == "SubsPlease"
    assert ctx["Release Year"] == ""


def test_movie_context_fields():
    row = {"title": "The Matrix", "release_date": date(1999, 3, 31), "tmdb_id": 603, "imdb_id": "tt0133093"}
    ctx = naming_tokens.build_movie_context(row, None, "The.Matrix.1999.IMAX.1080p.BluRay.x264-GRP")
    assert ctx["Movie CleanTitle"] == "The Matrix"
    assert ctx["Release Year"] == "1999"
    assert ctx["TmdbId"] == "603"
    assert ctx["ImdbId"] == "tt0133093"
    assert ctx["Edition Tags"] == "IMAX"
    assert ctx["Release Group"] == "GRP"
    assert ctx["Quality Full"] == "BluRay"
    rowWithText = dict(row, release_date="2003-05-15")
    assert naming_tokens.build_movie_context(rowWithText, None, None)["Release Year"] == "2003"


def test_show_and_anime_contexts():
    show = naming_tokens.build_show_context(
        {"title": "Show", "first_air_date": date(2008, 1, 20), "tmdb_id": 1, "tvdb_id": 2},
        {"season_number": 1, "episode_number": 5, "episode_title": "Pilot"},
        None,
        "Show.S01E05.720p.HDTV.x264-GRP",
    )
    assert (show["Show Title"], show["Season"], show["Episode"], show["Episode Title"]) == ("Show", "1", "5", "Pilot")
    assert show["TvdbId"] == "2"
    assert show["Quality Full"] == "HDTV"
    anime = naming_tokens.build_anime_context(
        {"title": "Anime", "season_year": 2013, "anilist_id": 7, "mal_id": 8},
        {"episode_number": 3, "absolute_episode": 28},
        None,
        "[Group] Anime - 28 [1080p]",
    )
    assert anime["Absolute Episode"] == "28"
    assert anime["Release Year"] == "2013"
    assert (anime["AnilistId"], anime["MalId"]) == ("7", "8")
    assert anime["Release Group"] == "Group"


def test_media_info_from_ffprobe(monkeypatch):
    measured = {
        "quality": "2160p",
        "video": {"codec": "hevc", "bit_depth": 10, "dynamic_range": "HDR10"},
        "audio": [
            {"codec": "eac3", "channels": 6, "language": "eng"},
            {"codec": "aac", "channels": 2, "language": "jpn"},
            {"codec": "aac", "channels": 2, "language": "eng"},
            {"codec": "aac", "channels": 2, "language": "und"},
        ],
    }
    monkeypatch.setattr(naming_tokens.metadata_extractor, "extract_metadata", lambda path: measured)
    info = naming_tokens.build_media_info("/tmp/x.mkv")
    assert info["Quality Resolution"] == "2160p"
    assert info["MediaInfo VideoCodec"] == "HEVC"
    assert info["MediaInfo VideoBitDepth"] == "10"
    assert info["MediaInfo VideoDynamicRangeType"] == "HDR10"
    assert info["MediaInfo AudioCodec"] == "EAC3"
    assert info["MediaInfo AudioChannels"] == "5.1"
    assert info["MediaInfo AudioLanguages"] == "ENG+JPN"
    ctx = naming_tokens.build_movie_context({"title": "M"}, "/tmp/x.mkv", "M.2020.2160p.BluRay.x265-GRP")
    assert ctx["Quality Full"] == "BluRay-2160p"


def test_media_info_hides_sdr_and_missing_files(monkeypatch):
    monkeypatch.setattr(
        naming_tokens.metadata_extractor, "extract_metadata", lambda path: {"video": {"dynamic_range": "SDR"}}
    )
    assert naming_tokens.build_media_info("/tmp/x.mkv")["MediaInfo VideoDynamicRangeType"] == ""
    assert set(naming_tokens.build_media_info(None).values()) == {""}


@pytest.mark.parametrize(
    "mediaType, fmt, expected",
    [
        (
            "movie",
            "{Movie CleanTitle} ({Release Year}) {[Quality Full]}{-Release Group}",
            "The Matrix (1999) [Bluray-1080p]-GROUP",
        ),
        ("show", "{Show Title} - S{Season:00}E{Episode:00} - {Episode Title}", "Breaking Bad - S01E05 - Gray Matter"),
        ("show", "{Show Title}/Season {Season:00}", "Breaking Bad/Season 01"),
        ("anime", "{Anime Title} - {Absolute Episode:000}", "Attack on Titan - 005"),
        ("music", "{track:00} - {title}", "05 - Mother"),
    ],
)
def test_render_sample_contexts(mediaType, fmt, expected):
    assert naming_tokens.render(fmt, naming_tokens.sample_context(mediaType)) == expected


def test_render_drops_empty_groups_and_separators():
    ctx = {"Movie CleanTitle": "Movie", "Release Year": "", "Release Group": "", "TmdbId": ""}
    fmt = "{Movie CleanTitle} ({Release Year}) [tmdbid-{TmdbId}] {-Release Group}"
    assert naming_tokens.render(fmt, ctx) == "Movie"


def test_render_replaces_colons_and_illegal_characters():
    ctx = {"Movie CleanTitle": 'Mission: Impossible? "Cut"', "Release Year": "1996"}
    assert naming_tokens.render("{Movie CleanTitle} ({Release Year})", ctx) == "Mission - Impossible_ _Cut_ (1996)"
    custom = naming_tokens.render(
        "{Movie CleanTitle}", ctx, illegal_replacement="", colon_replacement="", extension=".mkv"
    )
    assert custom == "Mission Impossible Cut.mkv"


def test_render_unknown_tokens_render_empty():
    assert naming_tokens.render("{Movie CleanTitle} {Bogus}", {"Movie CleanTitle": "Movie"}) == "Movie"
    assert naming_tokens.render("", {}) == ""


def test_unknown_tokens():
    assert naming_tokens.unknown_tokens("{Movie CleanTitle} {Bogus Token} {[Other]}") == ["Bogus Token", "Other"]
    assert naming_tokens.unknown_tokens("{Season:00}") == []
    assert naming_tokens.unknown_tokens(None) == []
