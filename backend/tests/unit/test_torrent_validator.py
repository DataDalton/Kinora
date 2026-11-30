"""Torrent file validation against profile extension rules in torrent_validator."""

from app.services.media_profile import MediaProfile
from app.services.torrent_validator import (
    TorrentValidator,
    ValidationResult,
    builtin_executable_files,
    run_profile_validation,
)

validator = TorrentValidator()


def validate(files, mediaType="movie", **kwargs):
    return validator.validate_files([{"name": name, "size": size} for name, size in files], mediaType, **kwargs)


def test_dsd_and_ape_music_pass():
    assert validate([("Album/01.dsf", 50_000_000)], "music").result == ValidationResult.PASSED
    report = validate([("Album/01.ape", 50_000_000), ("Album/album.cue", 100)], "music")
    assert report.result == ValidationResult.PASSED


def test_m2ts_movie_passes():
    assert validate([("Movie/movie.m2ts", 5_000_000_000)]).result == ValidationResult.PASSED


def test_subtitles_only_fails_blocklist():
    report = validate([("Movie/movie.sup", 5_000_000), ("Movie/movie.vtt", 1000)], mode="blocklist")
    assert report.result != ValidationResult.PASSED


def test_executable_is_forbidden_in_both_modes():
    for mode in ("allowlist", "blocklist"):
        report = validate([("Movie/movie.mkv", 5_000_000), ("Movie/movie.exe", 5_000)], mode=mode)
        assert report.result == ValidationResult.FAILED_FORBIDDEN, mode


def test_executable_is_forbidden_with_an_empty_profile_list():
    report = validate([("Movie/movie.mkv", 5_000_000), ("Movie/movie.exe", 5_000)], forbidden_extensions=[])
    assert report.result == ValidationResult.FAILED_FORBIDDEN


def test_disguised_executable_is_forbidden():
    report = validate([("Movie/movie.exe.mkv", 5_000_000_000)])
    assert report.result == ValidationResult.FAILED_FORBIDDEN
    assert builtin_executable_files(report) == ["Movie/movie.exe.mkv"]


def test_profile_forbidden_extension_is_not_builtin():
    report = validate([("Movie/movie.mkv", 5_000_000), ("Movie/x.iso", 10)], forbidden_extensions=[".iso"])
    assert report.result == ValidationResult.FAILED_FORBIDDEN
    assert builtin_executable_files(report) == []


def test_archive_bigger_than_media_fails():
    report = validate([("Movie/movie.mkv", 5_000), ("Movie/x.cab", 50_000)])
    assert report.result == ValidationResult.FAILED_ARCHIVE
    report = validate([("Movie/movie.mkv", 5_000_000), ("Movie/x.rar", 50_000)])
    assert report.result == ValidationResult.PASSED


def test_no_allowed_file_fails():
    report = validate([("Movie/movie.flac", 5_000_000)])
    assert report.result == ValidationResult.FAILED_NO_VALID
    assert report.invalid_files == ["Movie/movie.flac"]


def test_companion_files_are_ignored():
    report = validate([("Movie/movie.mkv", 5_000_000), ("Movie/movie.nfo", 10), ("Movie/poster.jpg", 10)])
    assert report.result == ValidationResult.PASSED
    assert report.invalid_files == []
    assert report.total_files == 3


def test_profile_with_validation_off_still_blocks_executables():
    profile = MediaProfile(id=1, name="off", validation_enabled=False)
    files = [{"name": "Movie/movie.flac", "size": 10}]
    assert run_profile_validation(validator, files, "movie", profile).result == ValidationResult.PASSED
    files.append({"name": "Movie/setup.exe", "size": 10})
    assert run_profile_validation(validator, files, "movie", profile).result == ValidationResult.FAILED_FORBIDDEN
