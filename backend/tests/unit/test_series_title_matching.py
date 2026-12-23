"""Shows and anime accept only releases that name the series itself, in the forms release names really take."""

from datetime import date

import pytest

from app.services.release_matching import (
    MatchTarget,
    TitleIndex,
    coveredEpisodes,
    fileNamesOtherTitle,
    readEpisode,
    releaseMatches,
)

FIRST = {"season": 1, "episode": 1}
ONE_EPISODE = [{"season": 1, "episode": 1, "absolute": 1}]
DAILY = [
    {"season": 30, "episode": 5, "air_date": date(2026, 5, 6)},
    {"season": 30, "episode": 6, "air_date": date(2026, 5, 7)},
]


def show(title, year=None, **fields):
    return MatchTarget(kind="show", titles=[title], year=year, **{**FIRST, **fields})


def anime(*titles, episode=1, **fields):
    return MatchTarget(kind="anime", titles=list(titles), season=1, episode=episode, absoluteEpisode=episode, **fields)


@pytest.mark.parametrize(
    "title, release",
    [
        ("Lost", "Lost.S01E01.1080p.WEB-DL"),
        ("The Office", "The.Office.US.S01E01.720p"),
        ("The Office", "The Office (U.S.) - S01E01"),
        ("The Office (US)", "The.Office.S01E01"),
        ("Marvel's Daredevil", "Daredevil.S01E01"),
        ("Daredevil", "Marvels.Daredevil.S01E01"),
        ("S.W.A.T.", "S.W.A.T.2017.S01E01"),
        ("9-1-1", "9-1-1.S01E01"),
        ("1923", "1923.S01E01.1080p"),
        ("The 100", "The.100.S01E01"),
        ("Spider-Man", "Spiderman.S01E01"),
        ("Pokémon", "Pokemon.S01E01"),
        ("Law & Order", "Law.and.Order.S01E01"),
        ("Dark", "Dark.1x01.720p"),
        ("Dark", "Dark Season 1 Episode 1"),
        ("Dark", "Dark.S01-S03.COMPLETE.1080p"),
        ("Chernobyl", "Chernobyl.E01.1080p"),
        ("Chernobyl", "Chernobyl.2019.1080p.BluRay"),
        ("Dark", "www.site.org - Dark.S01E01"),
        ("The Sopranos", "The.Sopranos.The.Complete.Series.1080p.BluRay"),
        ("Firefly", "Firefly (2002) Complete Series 1080p"),
        ("Severance", "Severance.INTEGRALE.S01.MULTi"),
        ("S.W.A.T.", "SWAT.2017.S01E01"),
        ("Ramy", "Ramy.AMZN.S01E01"),
    ],
)
def test_real_names_of_a_show_match(title, release):
    assert releaseMatches(release, show(title))


@pytest.mark.parametrize(
    "title, release",
    [
        ("House", "House.of.the.Dragon.S01E01.1080p.WEB"),
        ("Lost", "Lost.in.Space.S01E01"),
        ("Dark", "Dark.Web.S01E01"),
        ("FBI", "FBI.Most.Wanted.S01E01"),
        ("9-1-1", "9-1-1.Lone.Star.S01E01"),
        ("Law & Order", "Law.and.Order.SVU.S01E01"),
        ("Dark", "Dark.Matter.Complete.Series.1080p"),
        ("The Office US", "The.Office.UK.S01E01"),
        ("Dark", "Dark Season 1 Episode 2"),
        ("Chernobyl", "Chernobyl.E02.1080p"),
    ],
)
def test_another_show_or_episode_does_not_match(title, release):
    assert not releaseMatches(release, show(title))


def test_the_year_tells_a_remake_apart():
    release = "Battlestar.Galactica.2003.S01E01.1080p"
    assert releaseMatches(release, show("Battlestar Galactica", 2004))
    assert not releaseMatches(release, show("Battlestar Galactica", 1978))


def test_a_daily_show_matches_by_its_air_date():
    target = show("The Daily Show", 1996, season=30, episode=5, episodes=DAILY)
    assert releaseMatches("The.Daily.Show.2026.05.06.Some.Guest.1080p.WEB", target)
    assert not releaseMatches("The.Daily.Show.2026.05.07.Some.Guest.1080p.WEB", target)
    assert coveredEpisodes("The.Daily.Show.2026.05.06.1080p", target, DAILY) == DAILY[:1]


def test_two_episodes_on_one_day_are_not_guessed():
    sameDay = [{**episode, "air_date": date(2026, 5, 6)} for episode in DAILY]
    target = show("The Daily Show", 1996, season=30, episode=5, episodes=sameDay)
    assert coveredEpisodes("The.Daily.Show.2026.05.06.1080p", target, sameDay) is None


@pytest.mark.parametrize(
    "titles, release, episode",
    [
        (["One Piece"], "[SubsPlease] One Piece - 1080 (1080p) [ABCD].mkv", 1080),
        (["One Piece"], "One.Piece.E1100.1080p.WEB.H.264", 1100),
        (["One Piece"], "One Piece 1100 [1080p]", 1100),
        (["Attack on Titan", "Shingeki no Kyojin"], "[Judas] Shingeki no Kyojin - 05v2 [1080p]", 5),
        (["Attack on Titan"], "[Judas] Shingeki no Kyojin (Attack on Titan) - 05 [1080p]", 5),
        (["Kaiju No. 8"], "[Erai-raws] Kaiju No. 8 - 08 [1080p]", 8),
        (["Bleach"], "[G] Bleach (01-366) [BD 1080p]", 40),
        (["Frieren"], "[G] Frieren [BD 1080p]", 12),
        (["Frieren"], "[G] Frieren S01E12 1080p", 12),
        (["Cowboy Bebop"], "[Judas] Cowboy Bebop 01-26 [BD 1080p]", 5),
        (["Cowboy Bebop"], "Cowboy Bebop Collection [1080p]", 5),
        (["One Piece"], "[A] One Piece 0001-1085 [1080p]", 1000),
        (["Trigun"], "Trigun Complete Series [BD]", 5),
        (["Boku no Hero Academia 7"], "[G] Boku no Hero Academia S7 - 05 [1080p]", 5),
        (["Overlord Season 2"], "[G] Overlord Season 2 - 05 [1080p]", 5),
        (["Overlord Season 2"], "[G] Overlord S2 - 05 [1080p]", 5),
        (["Re:Zero 2nd Season"], "[G] ReZero S02E05 [1080p]", 5),
    ],
)
def test_fansub_names_of_an_anime_match(titles, release, episode):
    assert releaseMatches(release, anime(*titles, episode=episode))


@pytest.mark.parametrize(
    "title, release, episode",
    [
        ("One Piece", "[SubsPlease] One Piece - 1090 (1080p) [ABCD].mkv", 1080),
        ("One Piece", "One.Piece.E1101.1080p.WEB.DDP5.1.H.264", 1100),
        ("Overlord", "[G] Overlord 2 - 05 [1080p]", 5),
        ("Overlord", "[G] Overlord S2 - 05 [1080p]", 5),
        ("Overlord Season 2", "[G] Overlord - 05 [1080p]", 5),
        ("Naruto", "[G] Naruto Shippuuden - 012 [720p]", 12),
        ("Naruto", "[G] Naruto Shippuuden 01-26 [720p]", 12),
        ("Naruto", "[G] Naruto OVA 05 [720p]", 5),
    ],
)
def test_another_anime_or_episode_does_not_match(title, release, episode):
    assert not releaseMatches(release, anime(title, episode=episode))


@pytest.mark.parametrize(
    "release",
    [
        "Your.Name.2016.1080p.BluRay.x264",
        "[G] Kimi no Na wa. (2016) [BD 1080p]",
        "[G] Your Name. Movie [1080p]",
        "[G] Kimi no Na wa. - Your Name. [1080p]",
    ],
)
def test_an_anime_film_needs_no_episode_number(release):
    target = anime("Your Name.", "Kimi no Na wa.", year=2016, episodes=ONE_EPISODE)
    assert releaseMatches(release, target)
    assert coveredEpisodes(release, target, ONE_EPISODE) == ONE_EPISODE


def test_an_ova_series_may_name_its_format():
    assert releaseMatches("Hellsing Ultimate OVA 05 [BD]", anime("Hellsing Ultimate", episode=5, animeFormat="OVA"))


def test_a_half_episode_is_not_read_as_the_one_before():
    target = anime("Trigun")
    assert readEpisode("[G] Trigun - 13 [1080p]", target).episode == 13
    assert readEpisode("[G] Trigun - 13.5 [1080p]", target).episode is None


@pytest.mark.parametrize(
    "fileName, release, title, other",
    [
        ("House.of.the.Dragon.S01E01.mkv", "House.of.the.Dragon.S01", "House", True),
        ("hotd.s01e01.mkv", "House.of.the.Dragon.S01.1080p", "House", True),
        ("S01E01.mkv", "Lost.in.Space.S01.1080p", "Lost", True),
        ("got.s01e01.mkv", "Game.of.Thrones.S01.1080p", "Game of Thrones", False),
        ("S01E01 - Pilot.mkv", "Lost.S01.1080p", "Lost", False),
        ("Lost - Pilot - S01E01.mkv", "Lost.S01", "Lost", False),
        ("Lost.S01E01.mkv", None, "Lost", False),
        ("cakes-severance.s02e03.1080p.web.h264.mkv", "Severance.S02E03.1080p.WEB.H264-CAKES", "Severance", False),
        ("ntb-the.bear.s02e03.mkv", "The.Bear.S02.1080p", "The Bear", False),
        ("Severance.Who.Is.Alive.S02E03.mkv", "Severance.S02.1080p", "Severance", False),
        ("Lost.in.Space.S01E01.mkv", "Lost.in.Space.S01.1080p", "Lost", True),
        ("Breaking.Bad.S01E01.mkv", "Severance.S01.1080p", "Severance", True),
    ],
)
def test_a_file_of_another_show_is_told_apart(fileName, release, title, other):
    assert fileNamesOtherTitle(fileName, release, MatchTarget(kind="show", titles=[title])) is other


def test_the_index_finds_a_row_by_any_of_its_titles_once():
    rows = [{"id": 1, "titles": ["Attack on Titan", "Shingeki no Kyojin"]}, {"id": 2, "titles": ["Bleach"]}]
    index = TitleIndex(rows, title=lambda row: row["titles"])
    assert index.matches("[G] Shingeki no Kyojin (Attack on Titan) - 05") == rows[:1]
