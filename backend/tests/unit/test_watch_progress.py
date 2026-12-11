"""Watched threshold, resume rules, item references, buffer merging and next episode choice of the watch progress service."""

from datetime import datetime, timedelta

import pytest

from app.services.watch_progress import (
    MIN_RESUME_SECONDS,
    WATCHED_FRACTION,
    episodeCode,
    isCompleted,
    itemRef,
    mergeProgress,
    parseItemRef,
    pickNextEpisode,
    resumeFrom,
)

DURATION = 3000.0


def test_an_item_is_watched_from_the_watched_point_of_its_duration():
    point = DURATION * WATCHED_FRACTION
    assert isCompleted(point, DURATION)
    assert not isCompleted(point - 1, DURATION)


def test_the_end_flag_marks_watched_without_a_duration():
    assert isCompleted(10, None, ended=True)
    assert not isCompleted(10_000, None)
    assert not isCompleted(10_000, 0)


@pytest.mark.parametrize(
    "position, watched, expected",
    [
        (MIN_RESUME_SECONDS - 1, False, 0.0),
        (MIN_RESUME_SECONDS, False, MIN_RESUME_SECONDS),
        (1200.0, False, 1200.0),
        (1200.0, True, 0.0),
        (DURATION * WATCHED_FRACTION, False, 0.0),
        (None, False, 0.0),
    ],
)
def test_resume_starts_over_when_watched_or_barely_started(position, watched, expected):
    assert resumeFrom(position, DURATION, watched) == expected


def test_item_references_round_trip_and_unknown_types_are_refused():
    assert parseItemRef(itemRef("anime_episode", 7)) == ("anime_episode", 7)
    assert parseItemRef(" movie:12 ") == ("movie", 12)
    for bad in ("show:1", "movie:", "movie:abc", "movie", "album:3"):
        with pytest.raises(ValueError):
            parseItemRef(bad)


def stored(position, watched=False, at=None):
    return {
        "position_seconds": position,
        "duration_seconds": DURATION,
        "watched": watched,
        "last_watched_at": at or datetime(2026, 1, 1),
    }


def buffered(position, at, done="0", completions="0"):
    return {
        "position": str(position),
        "duration": str(DURATION),
        "done": done,
        "completions": completions,
        "at": str(at),
    }


def test_a_newer_buffered_report_wins_over_the_stored_row():
    merged = mergeProgress(
        stored(100.0), buffered(500.0, (datetime(2026, 1, 2) - datetime(1970, 1, 1)).total_seconds())
    )
    assert merged["position"] == 500.0


def test_an_older_buffered_report_leaves_the_stored_row():
    old = (datetime(2025, 12, 1) - datetime(1970, 1, 1)).total_seconds()
    merged = mergeProgress(stored(100.0), buffered(500.0, old))
    assert merged["position"] == 100.0


def test_watched_holds_when_either_side_says_so():
    later = (datetime(2026, 2, 1) - datetime(1970, 1, 1)).total_seconds()
    assert mergeProgress(stored(0.0, watched=True), buffered(200.0, later))["watched"] is True
    assert mergeProgress(None, buffered(2900.0, later, done="1", completions="1"))["watched"] is True
    assert mergeProgress(None, {}) is None


def episode(episodeId, season, number, hasFile=True):
    return {"id": episodeId, "season": season, "number": number, "title": f"E{episodeId}", "has_file": hasFile}


def progress(position=0.0, watched=False, minutesAgo=0):
    return {
        "position": position,
        "duration": DURATION,
        "watched": watched,
        "lastWatchedAt": datetime(2026, 1, 1) - timedelta(minutes=minutesAgo),
    }


# Play order with specials last. Season 1 has a missing file, season 2 follows.
EPISODES = [
    episode(1, 1, 1),
    episode(2, 1, 2),
    episode(3, 1, 3, hasFile=False),
    episode(4, 1, 4),
    episode(5, 2, 1),
    episode(6, 2, 2),
    episode(90, 0, 1),
]


def test_next_episode_starts_at_the_first_episode():
    assert pickNextEpisode(EPISODES, {})["id"] == 1


def test_the_most_recent_episode_in_progress_comes_first():
    chosen = pickNextEpisode(
        EPISODES, {1: progress(600.0, minutesAgo=30), 5: progress(900.0, minutesAgo=5), 4: progress(watched=True)}
    )
    assert chosen["id"] == 5


def test_next_episode_skips_missing_files_and_crosses_seasons():
    assert pickNextEpisode(EPISODES, {2: progress(watched=True)})["id"] == 4
    assert pickNextEpisode(EPISODES, {4: progress(watched=True)})["id"] == 5


def test_unwatched_episodes_before_the_last_watched_one_are_passed_over():
    assert pickNextEpisode(EPISODES, {5: progress(watched=True)})["id"] == 6


def test_specials_come_only_when_no_regular_episode_is_left():
    allRegular = {episodeId: progress(watched=True) for episodeId in (1, 2, 4, 5, 6)}
    assert pickNextEpisode(EPISODES, allRegular)["id"] == 90
    allRegular[90] = progress(watched=True)
    assert pickNextEpisode(EPISODES, allRegular) is None


def test_episode_codes_name_the_season_or_the_absolute_number():
    assert episodeCode({"season": 2, "number": 5, "absolute_numbering": False, "absolute_number": 30}) == "S2E5"
    assert episodeCode({"season": 1, "number": 12, "absolute_numbering": True, "absolute_number": 12}) == "E12"


@pytest.mark.parametrize("raw", ['{"position": Infinity}', '{"position": NaN}'])
def test_progress_reports_refuse_positions_that_are_not_finite(raw):
    import json

    from pydantic import ValidationError

    from app.api.v1.endpoints.playback import ProgressBody, StopBody

    with pytest.raises(ValidationError):
        ProgressBody.model_validate(json.loads(raw))
    with pytest.raises(ValidationError):
        StopBody.model_validate(json.loads(raw))
    assert ProgressBody.model_validate({"position": 12.5}).position == 12.5
