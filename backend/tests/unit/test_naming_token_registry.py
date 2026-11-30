"""One token list for the renderer and the profile editor, whole token matching, and music names through the same renderer."""

import pytest

from app.services import naming_tokens, rename_plan


def test_every_offered_token_renders_its_example():
    options = naming_tokens.tokenOptions()
    for mediaType, tokens in options.items():
        for entry in tokens:
            assert naming_tokens.unknown_tokens(entry["token"]) == [], entry["token"]
            assert entry["example"], f"{mediaType} {entry['token']} renders empty against the sample"
            assert entry["description"]


@pytest.mark.parametrize(
    "mediaType, token",
    [
        ("movie", "{Movie Title}"),
        ("movie", "{Movie TitleThe}"),
        ("movie", "{Quality Title}"),
        ("movie", "{Quality Source}"),
        ("movie", "{MediaInfo SubtitleLanguages}"),
        ("show", "{Show CleanTitle}"),
        ("show", "{Show TitleThe}"),
        ("anime", "{Anime CleanTitle}"),
        ("music", "{albumartist}"),
        ("music", "{bitrate}"),
        ("music", "{format}"),
        ("music", "{quality}"),
    ],
)
def test_tokens_the_editor_used_to_offer_now_render(mediaType, token):
    offered = [entry["token"] for entry in naming_tokens.tokenOptions()[mediaType]]
    assert token in offered
    assert naming_tokens.render(token, naming_tokens.sample_context(mediaType))


def test_movie_tokens_are_not_offered_for_anime():
    offered = [entry["token"] for entry in naming_tokens.tokenOptions()["anime"]]
    assert "{Movie CleanTitle}" not in offered


def test_a_token_name_inside_a_longer_name_does_not_match():
    context = {"title": "Mother", "album": "The Wall", "artist": "Pink Floyd"}
    assert naming_tokens.render("{MediaInfo SubtitleLanguages}", context) == ""
    assert naming_tokens.render("{albumartists}", context) == ""
    assert naming_tokens.unknown_tokens("{Subtitle}") == ["Subtitle"]


def test_albumartist_renders_the_artist_and_not_album_plus_artist():
    context = naming_tokens.build_music_context(
        artist="Pink Floyd", album="The Wall", year=1979, track=5, disc=1, title="Mother", genre="Rock"
    )
    assert naming_tokens.render("{albumartist}", context) == "Pink Floyd"


def test_title_the_moves_a_leading_article():
    context = naming_tokens.build_movie_context({"title": "The Dark Knight"}, None, None)
    assert context["Movie TitleThe"] == "Dark Knight, The"
    assert context["Movie Title"] == "The Dark Knight"


def test_quality_title_and_source_come_from_the_release_name():
    context = naming_tokens.build_movie_context({"title": "X"}, None, "X.2020.1080p.BluRay.x264-GROUP")
    assert context["Quality Source"] == "BluRay"
    assert context["Quality Title"] == "BluRay"


def test_a_slash_inside_a_value_does_not_start_a_folder():
    context = {"artist": "AC/DC", "genre": "Rock"}
    assert naming_tokens.render("{genre}/{artist}", context, illegal_replacement="_") == "Rock/AC_DC"


def test_music_audio_tokens_come_from_the_stream():
    context = naming_tokens.build_music_context(
        artist="A",
        album="B",
        year=None,
        track=1,
        disc=1,
        title="T",
        genre=None,
        audio={"codec": "flac", "bit_rate": 900000, "bit_depth": 24, "sample_rate": 96000},
    )
    assert context["format"] == "FLAC"
    assert context["bitrate"] == "900"
    assert context["quality"] == "Hi-Res"


def _albumPlan(formats, row):
    naming = rename_plan.NamingConfig(
        illegalReplacement="_",
        colonReplacement=" -",
        artistFolderFormat=formats["artist"],
        albumFolderFormat=formats["album"],
        trackFormat="{track:00} - {title}",
        multiDiscFormat="{disc:00}-{track:00} - {title}",
    )
    tracks = [{"disk_number": 1, "track_position": 1, "title": "Song"}]
    return rename_plan.planItemPaths("album", row, naming, "/music", ["/dl/01.flac"], trackRows=tracks)


def test_the_genre_preset_makes_two_folders_on_import_as_in_the_preview():
    row = {"id": 1, "title": "Album", "artist_name": "Artist", "genres": ["Rock"], "release_date": None}
    entries = _albumPlan({"artist": "{genre}/{artist}", "album": "{album} ({year})"}, row)
    assert entries[0].newPath.replace("\\", "/") == "/music/Rock/Artist/Album/01 - Song.flac"
    preview = naming_tokens.render("{genre}/{artist}", naming_tokens.sample_context("music"))
    assert preview == "Rock/Pink Floyd"


def test_an_album_without_a_year_drops_the_empty_brackets():
    row = {"id": 1, "title": "Album", "artist_name": "Artist", "genres": [], "release_date": None}
    entries = _albumPlan({"artist": "{artist}", "album": "{album} ({year})"}, row)
    assert entries[0].newPath.replace("\\", "/") == "/music/Artist/Album/01 - Song.flac"


def test_file_manager_has_no_name_formatters():
    from app.services.file_manager import FileManager

    for name in ("format_music_filename", "format_movie_filename", "MUSIC_TOKENS", "MOVIE_TOKENS", "_clean_filename"):
        assert not hasattr(FileManager, name), name
