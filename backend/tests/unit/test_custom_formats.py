"""Profile release rules, the release group list in prefer or require mode and regex filters in include or exclude mode.

Kinora has no separate custom format table. These two rule lists on a media profile are
what filter and rank releases by name beyond the quality lists.
"""

import pytest

from app.services import release_vocab
from app.services.indexers.base import TorrentRelease
from app.services.media_profile import MediaProfile, media_profile_service as service


def release(title, **fields):
    parsed = release_vocab.parseVideoTitle(title)
    parsed.update(fields)
    return TorrentRelease(title=title, seeders=50, **parsed)


def profile(**fields):
    return MediaProfile(id=1, name="test", search_sort_preference="seeders", **fields)


def passes(rel, prof, mediaType="movie"):
    return service._meets_minimum_requirements(rel, prof, mediaType)


def test_require_mode_takes_anime_group_names():
    prof = profile(anime_resolutions=["1080p"], release_groups=["SubsPlease"], release_group_mode="require")
    assert passes(release("[SubsPlease] Frieren - 01 (1080p) [ABCD1234].mkv"), prof, "anime")


@pytest.mark.parametrize(
    "group, expected",
    [("SPARKS", True), ("sparks", True), ("SPARKS-fake", False), (None, False), ("OTHER", False)],
)
def test_require_mode_compares_whole_names(group, expected):
    prof = profile(release_groups=["SPARKS"], release_group_mode="require")
    assert passes(release("Movie.2020.1080p.WEB-DL.x264", release_group=group), prof) is expected


def test_prefer_mode_only_changes_the_score():
    prof = profile(release_groups=["FIRST", "SECOND"], release_group_mode="prefer")
    first = release("Movie.2020.1080p.WEB-DL.x264-FIRST")
    second = release("Movie.2020.1080p.WEB-DL.x264-SECOND")
    other = release("Movie.2020.1080p.WEB-DL.x264-OTHER")
    assert passes(other, prof)
    scores = [service.score_release(r, prof, media_type="movie") for r in (first, second, other)]
    assert scores[0] == pytest.approx(scores[2] + 30)
    assert scores[1] == pytest.approx(scores[2] + 25)


@pytest.mark.parametrize(
    "mode, patterns, title, expected",
    [
        ("exclude", [r"\bCAM\b"], "Movie.2024.CAM.x264-GRP", False),
        ("exclude", [r"\bCAM\b"], "Cameron.2020.1080p.WEB-GRP", True),
        ("exclude", ["hardsub", "korsub"], "Movie.2020.KORSUB.1080p", False),
        ("include", ["1080p", "web"], "Movie.2020.1080p.WEB-DL", True),
        ("include", ["1080p", "bluray"], "Movie.2020.1080p.WEB-DL", False),
        ("include", ["", "  "], "Movie.2020.720p.HDTV", True),
    ],
)
def test_regex_filters(mode, patterns, title, expected):
    assert passes(release(title), profile(regex_filters=patterns, regex_mode=mode)) is expected
