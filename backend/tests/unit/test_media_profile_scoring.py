"""Release scoring and selection in MediaProfileService, with list positions, families, sort modes and upgrades."""

from datetime import datetime, timedelta, timezone

import pytest

from app.services import release_vocab
from app.services.indexers.base import TorrentRelease
from app.services.media_profile import (
    LANGUAGE_SCORE_FLOOR,
    LANGUAGE_SCORE_MAX,
    LANGUAGE_SCORE_STEP,
    MediaProfile,
    media_profile_service as service,
)


def release(title, **fields):
    parsed = release_vocab.parseVideoTitle(title)
    seeders = fields.pop("seeders", 50)
    parsed.update(fields)
    return TorrentRelease(title=title, seeders=seeders, **parsed)


def profile(**fields):
    return MediaProfile(id=1, name="test", **fields)


def test_codec_score_follows_list_position_across_a_family():
    prof = profile(movie_resolutions=["1080p"], movie_codecs=["x265", "x264"])
    hevc = service._score_codec("HEVC", prof, "movie")
    x264 = service._score_codec("x264", prof, "movie")
    assert hevc > x264 > 0
    assert service._score_codec("AV1", prof, "movie") == 0.0


def test_dv_hdr_scores_above_dolby_vision_above_hdr10_plus():
    scores = release_vocab.HDR_SCORES
    assert scores["DV HDR"] > scores["Dolby Vision"] > scores["HDR10+"]


def test_dv_hdr_wins_over_dolby_vision_on_equal_list_terms():
    dvHdr = service._score_hdr(
        release("Movie.2021.2160p.DV.HDR10.HEVC"), profile(movie_hdr_formats=["DV HDR"]), "movie"
    )
    dvOnly = service._score_hdr(
        release("Movie.2021.2160p.DV.HEVC"), profile(movie_hdr_formats=["Dolby Vision"]), "movie"
    )
    assert dvHdr > dvOnly


def test_quality_score_rejects_unlisted_and_ignores_missing():
    prof = profile(movie_resolutions=["1080p"])
    assert service._score_quality("720p", prof, "movie") == -1.0
    assert service._score_quality(None, prof, "movie") == 0.0
    assert service._score_quality("1080p", profile(), "movie") == 0.0
    assert service._score_quality("1080p", prof, "movie") > 0


def test_earlier_resolution_scores_higher_within_the_list():
    prof = profile(movie_resolutions=["1080p", "2160p"])
    assert service._score_resolution(release("M.2021.1080p.WEB"), prof, "movie") > service._score_resolution(
        release("M.2021.2160p.WEB"), prof, "movie"
    )


def test_accepted_release_scores_above_zero():
    prof = profile(movie_resolutions=["1080p"], movie_codecs=["HEVC"], movie_audio_codecs=["EAC3"])
    assert service.score_release(release("Movie.2021.1080p.WEB-DL.DDP5.1.HEVC-GRP"), prof, media_type="movie") > 0


def test_rejected_release_scores_minus_one():
    prof = profile(movie_resolutions=["1080p"], movie_codecs=["HEVC"])
    assert service.score_release(release("Movie.2021.1080p.WEB-DL.x264-GRP"), prof, media_type="movie") == -1.0


def test_blocked_and_preferred_uploaders():
    prof = profile(search_sort_preference="seeders")
    rel = release("Movie.2021.1080p.WEB-DL.x264-GRP", uploader="someone")
    assert service.score_release(rel, prof, blocked_uploaders=["someone"], media_type="movie") == -1.0
    plain = service.score_release(rel, prof, media_type="movie")
    preferred = service.score_release(rel, prof, preferred_uploaders=["someone"], media_type="movie")
    assert preferred == pytest.approx(plain + 50)


def test_proper_and_repack_earn_a_bonus():
    prof = profile(search_sort_preference="seeders")
    plain = service.score_release(release("Movie.2021.1080p.WEB-DL.x264-GRP"), prof, media_type="movie")
    proper = service.score_release(
        release("Movie.2021.PROPER.1080p.WEB-DL.x264-GRP", is_proper=True), prof, media_type="movie"
    )
    assert proper == pytest.approx(plain + 20)


@pytest.mark.parametrize(
    "preference, packScore, episodeScore",
    [("prefer", "higher", "plain"), ("only", "plain", "rejected"), ("avoid", "rejected", "plain")],
)
def test_season_pack_preference(preference, packScore, episodeScore):
    prof = profile(season_pack_preference=preference, search_sort_preference="seeders")
    pack = service.score_release(release("Show.S01.1080p.WEB-DL.x264-GRP"), prof, media_type="show")
    episode = service.score_release(release("Show.S01E01.1080p.WEB-DL.x264-GRP"), prof, media_type="show")
    outcomes = {"pack": pack, "episode": episode}
    for name, expected in (("pack", packScore), ("episode", episodeScore)):
        if expected == "rejected":
            assert outcomes[name] == -1.0, name
        else:
            assert outcomes[name] >= 0, name
    if packScore == "higher":
        assert pack > episode


def test_season_pack_detection():
    assert service._is_season_pack("Show.S01.1080p.WEB-DL")
    assert service._is_season_pack("Show Season 2 Complete 720p")
    assert not service._is_season_pack("Show.S01E01.1080p.WEB-DL")


def test_language_score_by_position():
    prof = profile(languages=["en", "fr", "de", "es"])
    scores = [
        service._score_language(release("M.2020.1080p", language=code), prof) for code in ("en", "fr", "de", "es")
    ]
    assert scores[0] == LANGUAGE_SCORE_MAX
    assert scores[1] == LANGUAGE_SCORE_MAX - LANGUAGE_SCORE_STEP
    assert min(scores) >= LANGUAGE_SCORE_FLOOR
    assert service._score_language(release("M.2020.1080p", language="multi"), prof) == scores[1]
    assert service._score_language(release("M.2020.1080p", language="ja"), prof) == 0.0
    assert service._score_language(release("M.2020.1080p", language="en"), profile()) == 0.0


def test_recency_decays_with_age():
    fresh = service._score_recency(release("M", upload_date=datetime.now(timezone.utc)))
    old = service._score_recency(release("M", upload_date=datetime.now(timezone.utc) - timedelta(days=90)))
    naive = service._score_recency(release("M", upload_date=datetime.now() - timedelta(days=1)))
    assert fresh > naive > old > 0
    assert service._score_recency(release("M")) == 0.0


def test_size_penalty_outside_limits():
    megabyte = 1024**2
    prof = profile(movie_min_size=1000, movie_max_size=2000)
    assert service._score_size(1500 * megabyte, prof, "movie") == 0.0
    assert service._score_size(700 * megabyte, prof, "movie") == -20
    assert service._score_size(3000 * megabyte, prof, "movie") == -20
    assert service._score_size(None, prof, "movie") == 0.0


def test_dual_audio_bonus_for_anime():
    prof = profile(anime_audio_preference="prefer_dual", search_sort_preference="seeders")
    dual = release("[Group] Show - 01 [Dual Audio][1080p]", raw_data={"subtitle_type": "dual_audio"})
    single = release("[Group] Show - 01 [1080p]", raw_data={"subtitle_type": "softsub"})
    assert service.score_release(dual, prof, media_type="anime") == pytest.approx(
        service.score_release(single, prof, media_type="anime") + 50
    )


def test_select_best_release_skips_rejected():
    prof = profile(movie_resolutions=["2160p", "1080p"])
    rejected = release("Movie.2021.720p.WEB-DL.x264-GRP")
    good = release("Movie.2021.1080p.WEB-DL.x264-GRP")
    best = release("Movie.2021.2160p.WEB-DL.x264-GRP")
    assert service.select_best_release([rejected, good, best], prof, media_type="movie") is best
    assert service.select_best_release([rejected], prof, media_type="movie") is None
    assert service.select_best_release([], prof, media_type="movie") is None


def test_needs_upgrade():
    prof = profile(movie_resolutions=["1080p", "720p"])
    assert service.needs_upgrade("720p", "1080p", prof, "movie")
    assert not service.needs_upgrade("1080p", "720p", prof, "movie")
    assert not service.needs_upgrade("1080p", "2160p", prof, "movie")
    assert not service.needs_upgrade("720p", "1080p", profile(upgrade_allowed=False), "movie")
    assert service.needs_upgrade("720p", "1080p", profile(upgrade_allowed=False), "movie", upgrade_allowed=True)
    assert not service.needs_upgrade("720p", "1080p", prof, "movie", upgrade_allowed=False)
