"""A movie release must name the film itself before its year, so a longer title that starts the same is rejected."""

import pytest

from app.services.release_matching import MatchTarget, releaseMatches


def movie(title, year, *alternatives):
    return MatchTarget(kind="movie", titles=[title, *alternatives], year=year)


@pytest.mark.parametrize(
    "releaseTitle",
    [
        "Spring 2019 1080p WEBRip x264",
        "Spring.2019.2160p.WEB-DL.DDP5.1",
        "[Blender] Spring (2019) 1080p",
        "www.example.org - Spring 2019 720p",
        "Spring Extended 2019 1080p BluRay",
        "Spring Directors Cut 2019 1080p",
    ],
)
def test_releases_of_the_film_match(releaseTitle):
    assert releaseMatches(releaseTitle, movie("Spring", 2019))


@pytest.mark.parametrize(
    "releaseTitle",
    [
        "Spring Breakaway 2019 (BratTv) 1080p WEBRip X264 Solar",
        "Spring Awakening 2019 1080p",
        "Final Spring 2019 720p",
    ],
)
def test_a_longer_title_that_shares_the_words_is_another_film(releaseTitle):
    assert not releaseMatches(releaseTitle, movie("Spring", 2019))


def test_a_title_that_holds_a_year_reads_up_to_the_release_year():
    target = movie("Blade Runner 2049", 2017)
    assert releaseMatches("Blade.Runner.2049.2017.2160p.UHD.BluRay", target)
    assert not releaseMatches("Blade Runner 2049 Black Out 2022 2017 1080p", target)


def test_a_sequel_number_is_another_film():
    assert not releaseMatches("Final Destination 2 2003 1080p", movie("Final Destination", 2000))
    assert releaseMatches("Final Destination 2000 1080p", movie("Final Destination", 2000))


def test_an_aka_name_or_an_alternative_title_matches():
    target = movie("Spirited Away", 2001, "Sen to Chihiro no Kamikakushi")
    assert releaseMatches("Sen to Chihiro no Kamikakushi AKA Spirited Away 2001 1080p", target)
    assert releaseMatches("Sen to Chihiro no Kamikakushi 2001 BluRay", target)


def test_a_release_without_a_year_falls_back_to_the_title_words():
    assert releaseMatches("Spring 1080p WEBRip", movie("Spring", 2019))
