"""The episode a release or file name says it is, in the forms shows and anime are really named."""

from datetime import date

import pytest

from app.services.release_matching import EpisodeNumbers, MatchTarget, readEpisode


@pytest.mark.parametrize(
    "name, expected",
    [
        ("Dark.S02E05.1080p.WEB", EpisodeNumbers(2, 5)),
        ("Dark - 2x05 - Lost and Found", EpisodeNumbers(2, 5)),
        ("The.Daily.Show.2026.05.06.Some.Guest.1080p", EpisodeNumbers(airDate=date(2026, 5, 6))),
        ("[Group] One Piece - 1071 [1080p]", EpisodeNumbers(None, 1071)),
        ("[Group] Naruto - 005v2 (720p)", EpisodeNumbers(None, 5)),
        ("05 - The Beginning", EpisodeNumbers(None, 5)),
        ("[Group] Show - 01-12 [Batch]", EpisodeNumbers()),
        ("Some Film 2019 1080p", EpisodeNumbers()),
    ],
)
def test_names_give_their_episode(name, expected):
    assert readEpisode(name) == expected


def test_a_number_in_the_title_is_not_an_episode():
    target = MatchTarget(kind="anime", titles=["Mob Psycho 100"])
    assert readEpisode("[Group] Mob Psycho 100 - 07 [1080p]", target) == EpisodeNumbers(None, 7)
    assert readEpisode("[Group] Mob Psycho 100 [1080p]", target).episode is None
