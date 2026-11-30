"""Profile hard filters in MediaProfileService._meets_minimum_requirements, from release names parsed by release_vocab."""

import pytest

from app.services import release_vocab
from app.services.indexers.base import TorrentRelease
from app.services.media_profile import MediaProfile, media_profile_service as service


def release(title, **fields):
    parsed = release_vocab.parseVideoTitle(title)
    seeders = fields.pop("seeders", 50)
    parsed.update(fields)
    return TorrentRelease(title=title, seeders=seeders, **parsed)


def profile(**fields):
    return MediaProfile(id=1, name="test", **fields)


def passes(rel, prof, mediaType="movie"):
    return service._meets_minimum_requirements(rel, prof, mediaType)


@pytest.mark.parametrize(
    "title, expected",
    [
        ("Movie.2021.1080p.WEB-DL.HEVC-GRP", True),
        ("Movie.2021.1080p.WEB-DL.H.265-GRP", True),
        ("Movie.2021.1080p.BluRay.x264-GRP", False),
        ("Movie.2021.1080p.BluRay.Remux.AVC-GRP", False),
    ],
)
def test_codec_list_accepts_the_whole_family(title, expected):
    assert passes(release(title), profile(movie_resolutions=["1080p"], movie_codecs=["x265"])) is expected


@pytest.mark.parametrize(
    "title, expected",
    [
        ("Paddington.2014.1080p.BluRay.x264-GRP", True),
        ("Hidden.Figures.2016.1080p.BluRay.x264-GRP", True),
        ("Movie.2014.1080p.BluRay.AC3.x264-GRP", False),
    ],
)
def test_audio_list_ignores_words_inside_titles(title, expected):
    assert passes(release(title), profile(movie_resolutions=["1080p"], movie_audio_codecs=["DTS", "AAC"])) is expected


def test_eac3_is_selectable():
    prof = profile(movie_resolutions=["1080p"], movie_audio_codecs=["EAC3"])
    assert passes(release("Movie.2020.1080p.WEB-DL.DDP5.1.H.264-GRP"), prof)


@pytest.mark.parametrize(
    "title, expected",
    [
        ("Movie.2020.REPACK.1080p.BluRay.x264-GRP", True),
        ("Movie.2020.PROPER.1080p.BluRay.x264-GRP", True),
        ("Movie.2020.IMAX.1080p.BluRay.x264-GRP", False),
    ],
)
def test_proper_and_repack_pass_an_editions_list(title, expected):
    assert passes(release(title), profile(movie_resolutions=["1080p"], movie_editions=["Extended"])) is expected


@pytest.mark.parametrize(
    "hdrList, title, expected",
    [
        (["DV HDR"], "Movie.2021.2160p.WEB-DL.DV.HDR10.HEVC-GRP", True),
        (["Dolby Vision"], "Movie.2021.2160p.WEB-DL.DV.HDR10.HEVC-GRP", True),
        (["HDR10"], "Movie.2021.2160p.WEB-DL.DV.HDR10.HEVC-GRP", True),
        (["HDR10"], "Movie.2021.2160p.WEB-DL.DV.HEVC-GRP", False),
    ],
)
def test_hdr_lists(hdrList, title, expected):
    assert passes(release(title), profile(movie_resolutions=["2160p"], movie_hdr_formats=hdrList)) is expected


def test_a_value_the_name_lacks_passes_its_list():
    assert passes(release("Movie.2010.DVDRip.XviD-GRP", quality=None), profile(movie_hdr_formats=["HDR10"]))


def test_season_number_is_not_a_channel_layout():
    prof = profile(show_resolutions=["1080p"], show_audio_channels=["5.1"])
    assert passes(release("Show S07 1080p WEB-DL x264-GRP"), prof, "show")


def test_language_lists():
    romanian = profile(movie_resolutions=["1080p"], languages=["ro"])
    assert passes(release("Film.2020.ROMANIAN.1080p.WEB-DL.x264-GRP", language="ro"), romanian)
    japanese = profile(anime_resolutions=["1080p"], languages=["ja"])
    assert passes(release("[SubsPlease] Frieren - 01 (1080p) [ABCD1234].mkv", language="ja"), japanese, "anime")


def test_language_detected_from_the_title_when_unset():
    english = profile(languages=["en"])
    assert passes(release("Movie.2020.1080p.WEB-DL.x264-GRP"), english)
    assert not passes(release("Film.2020.ROMANIAN.1080p.WEB-DL.x264-GRP"), english)


@pytest.mark.parametrize("languages, expected", [(["en", "fr"], True), (["en"], False), (["multi"], True)])
def test_multi_release_needs_several_languages(languages, expected):
    assert passes(release("Movie.2020.MULTi.1080p.WEB-DL.x264-GRP"), profile(languages=languages)) is expected


def test_4k_title_reaches_the_resolution_check():
    assert release_vocab.parseVideoTitle("Movie 2021 4K HDR HEVC")["quality"] == "2160p"
    assert passes(release("Movie 2021 4K HDR HEVC-GRP"), profile(movie_resolutions=["2160p"]))


def test_unlisted_resolution_is_rejected():
    assert not passes(release("Movie.2021.720p.WEB-DL.x264-GRP"), profile(movie_resolutions=["1080p"]))


def test_size_limits_per_episode_in_megabytes():
    gigabyte = 1024**3
    prof = profile(show_min_size=512, show_max_size=2048)
    pack = release("Show.S01.1080p.WEB-DL.x264-GRP", size=10 * gigabyte, episode_count=10)
    assert passes(pack, prof, "show")
    single = release("Show.S01E01.1080p.WEB-DL.x264-GRP", size=10 * gigabyte)
    assert not passes(single, prof, "show")
    tiny = release("Show.S01E01.1080p.WEB-DL.x264-GRP", size=gigabyte // 10)
    assert not passes(tiny, prof, "show")


def test_min_seeds():
    prof = profile(min_seeds=5)
    assert not passes(release("Movie.2021.1080p.WEB-DL.x264-GRP", seeders=4), prof)
    assert passes(release("Movie.2021.1080p.WEB-DL.x264-GRP", seeders=5), prof)


def test_lists_apply_only_to_their_media_type():
    prof = profile(movie_resolutions=["2160p"])
    assert passes(release("Show.S01E01.1080p.WEB-DL.x264-GRP"), prof, "show")
    assert not passes(release("Movie.2021.1080p.WEB-DL.x264-GRP"), prof, "movie")
