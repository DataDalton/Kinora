"""Extension sets and name checks in file_types, and the never-import list built from them in torrent_contents."""

import pytest

from app.services import file_types, torrent_contents


@pytest.mark.parametrize(
    "name, check, expected",
    [
        ("Movie.m2ts", file_types.isVideo, True),
        ("Movie.MKV", file_types.isVideo, True),
        ("Movie.srt", file_types.isVideo, False),
        ("Track.dsf", file_types.isAudio, True),
        ("Track.ape", file_types.isAudio, True),
        ("Track.flac", file_types.isAudio, True),
        ("Movie.en.srt", file_types.isSubtitle, True),
        ("Movie.sup", file_types.isSubtitle, True),
        ("movie.r01", file_types.isArchive, True),
        ("movie.part2.rar", file_types.isArchive, True),
        ("movie.001", file_types.isArchive, True),
        ("disc.iso", file_types.isArchive, True),
        ("movie.mkv", file_types.isArchive, False),
    ],
)
def test_name_checks(name, check, expected):
    assert check(name) is expected


@pytest.mark.parametrize(
    "name, expected",
    [
        ("movie-sample", True),
        ("Sample/movie.mkv", True),
        ("movie_sample.mkv", True),
        ("Samples.Of.Life.2020", False),
        ("Movie.2020.1080p.RARBG", False),
        ("Trailer.Park.Boys.S01E01", False),
    ],
)
def test_sample_names(name, expected):
    assert file_types.isSampleName(name) is expected


def test_extension_of():
    assert file_types.extensionOf("A/B/Movie.MKV") == ".mkv"
    assert file_types.extensionOf("README") == ""
    assert file_types.extensionOf(None) == ""


def test_default_allowed_lists():
    video = file_types.DEFAULT_ALLOWED["movie"]
    assert video == file_types.DEFAULT_ALLOWED["show"] == file_types.DEFAULT_ALLOWED["anime"]
    assert {".m2ts", ".mpg", ".mpeg"} <= set(video)
    assert file_types.DEFAULT_ALLOWED["music"] == file_types.DEFAULT_ALLOWED["album"]
    assert {".dsf", ".dff", ".ape", ".wv"} <= set(file_types.DEFAULT_ALLOWED["music"])
    assert set(video) <= file_types.VIDEO_EXTENSIONS
    assert set(file_types.DEFAULT_ALLOWED["music"]) <= file_types.AUDIO_EXTENSIONS


def test_sets_do_not_overlap():
    executables = set(file_types.EXECUTABLE_EXTENSIONS)
    for name in ("VIDEO_EXTENSIONS", "AUDIO_EXTENSIONS", "SUBTITLE_EXTENSIONS", "ARCHIVE_EXTENSIONS"):
        assert not executables & getattr(file_types, name), name
    assert not file_types.VIDEO_EXTENSIONS & file_types.AUDIO_EXTENSIONS


def test_never_import_list():
    assert ".cab" in torrent_contents.neverImportList(None)
    assert ".nfo" in torrent_contents.neverImportList(None)
    assert ".exe" in torrent_contents.neverImportList([])
    assert ".nfo" not in torrent_contents.neverImportList([])
    assert torrent_contents.neverImportList(["TXT", "", ".Html"]) >= {".txt", ".html", ".exe"}


@pytest.mark.parametrize(
    "name, expected",
    [("movie.exe.mkv", True), ("movie.scr.mp4", True), ("Movie.App.2020.mkv", False), ("movie.mkv", False)],
)
def test_disguised_executables(name, expected):
    assert torrent_contents.hasDisguisedExecutable(name) is expected
