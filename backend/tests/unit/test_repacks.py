"""Which releases count as a REPACK or PROPER of a file, and what each profile policy does with them."""

import pytest

from app.services import release_vocab, repacks
from app.services.indexers.base import TorrentRelease
from app.services.media_profile import MediaProfile, media_profile_service

CURRENT = "Movie.2021.1080p.WEB-DL.DDP5.1.H.264-GRP"


@pytest.mark.parametrize(
    "candidate",
    [
        "Movie.2021.REPACK.1080p.WEB-DL.DDP5.1.H.264-GRP",
        "Movie.2021.PROPER.1080p.WEB-DL.DDP5.1.H.264-GRP",
        "Movie.2021.RERIP.1080p.WEB-DL.DDP5.1.H.264-GRP",
        "Movie.2021.REPACK.1080p.WEB-DL.DDP5.1.H.264-grp",
    ],
)
def test_a_fixed_release_from_the_same_group_and_resolution_counts(candidate):
    assert repacks.isRepackOf(CURRENT, candidate)


@pytest.mark.parametrize(
    "candidate",
    [
        "Movie.2021.REPACK.1080p.WEB-DL.DDP5.1.H.264-OTHER",
        "Movie.2021.REPACK.2160p.WEB-DL.DDP5.1.H.265-GRP",
        "Movie.2021.1080p.BluRay.x264-GRP",
        CURRENT,
        "",
    ],
)
def test_other_releases_do_not_count(candidate):
    assert not repacks.isRepackOf(CURRENT, candidate)


def test_nothing_counts_without_a_known_current_release():
    assert not repacks.isRepackOf(None, "Movie.2021.REPACK.1080p.WEB-DL.x264-GRP")
    assert not repacks.isRepackOf("Movie.2021.1080p.WEB-DL", "Movie.2021.REPACK.1080p.WEB-DL")


def test_anime_groups_lead_the_name():
    current = "[SubsPlease] Show - 01 (1080p) [ABCD1234].mkv"
    assert repacks.isRepackOf(current, "[SubsPlease] Show - 01 (1080p) REPACK [EFAB5678].mkv")
    assert not repacks.isRepackOf(current, "[Erai-raws] Show - 01 (1080p) REPACK [EFAB5678].mkv")


@pytest.mark.parametrize(
    "policy, prefers, replaces",
    [("download", True, True), ("prefer", True, False), ("ignore", False, False), (None, True, True)],
)
def test_policies(policy, prefers, replaces):
    profile = MediaProfile(id=1, name="p", repack_policy=policy)
    assert repacks.prefersRepacks(profile) is prefers
    assert repacks.replacesWithRepacks(profile) is replaces


def test_the_default_policy_downloads_fixed_versions():
    assert MediaProfile(id=1, name="p").repack_policy == repacks.DEFAULT_REPACK_POLICY == "download"
    assert repacks.REPACK_POLICIES == ("download", "prefer", "ignore")


def _score(title, policy):
    release = TorrentRelease(
        title=title,
        seeders=50,
        is_repack=release_vocab.isRepack(title),
        is_proper=release_vocab.isProper(title),
        **release_vocab.parseVideoTitle(title),
    )
    profile = MediaProfile(id=1, name="p", movie_resolutions=["1080p"], repack_policy=policy)
    return media_profile_service.score_release(release, profile, media_type="movie")


@pytest.mark.parametrize("policy", ["download", "prefer"])
def test_a_repack_ranks_above_the_original_unless_ignored(policy):
    original = "Movie.2021.1080p.WEB-DL.x264-GRP"
    fixed = "Movie.2021.REPACK.1080p.WEB-DL.x264-GRP"
    assert _score(fixed, policy) > _score(original, policy)


def test_an_ignored_repack_scores_like_the_original():
    assert _score("Movie.2021.REPACK.1080p.WEB-DL.x264-GRP", "ignore") == _score(
        "Movie.2021.1080p.WEB-DL.x264-GRP", "ignore"
    )


@pytest.mark.parametrize(
    "title, group",
    [
        ("Movie.2021.1080p.WEB-DL", None),
        ("Movie.2021.1080p.Blu-Ray", None),
        ("Movie.2021.720p.WEB-Rip", None),
        ("Movie.2021.1080p.WEB-DL-GRP", "GRP"),
        ("Movie.2021.1080p.WEB-DL.x264-GRP", "GRP"),
    ],
)
def test_a_dashed_quality_tag_is_never_a_release_group(title, group):
    assert release_vocab.releaseGroup(title) == group
