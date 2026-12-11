"""Reading Jellyfin items, matching them to the library and merging imported progress for the Jellyfin history import."""

import pytest

from app.services import jellyfin_import as ji
from tests.helpers import jellyfinFake as fake


def library() -> ji.LibraryIndex:
    index = ji.LibraryIndex()
    index.addMovie(1, "Arrival", None, 2016, 329865, "tt2543164", "/media/movies/Arrival (2016)/Arrival.mkv")
    index.addMovie(2, "Solaris", None, 1972, None, None, None)
    index.addMovie(3, "Solaris", None, 2002, None, None, None)
    index.addMovie(4, "Crash", None, 2004, None, None, None)
    index.addMovie(5, "Crash", None, 2004, None, None, None)
    index.addPath("/media/movies/Arrival (2016)/Arrival.Extended.mkv", ("movie", 1))
    index.addSeries("show", 10, "Severance", None, 2022, 95396, tvdbId=371980, imdbId="tt11280740")
    index.addShowEpisode(100, 10, 1, 1, "/media/shows/Severance/Season 01/S01E01.mkv")
    index.addShowEpisode(101, 10, 1, 2, None)
    index.addSeries("anime", 20, "Frieren", "Sousou no Frieren", 2023, 209867)
    index.addAnimeEpisode(200, 20, 1)
    index.addAnimeEpisode(201, 20, 2)
    index.addSeries("anime", 21, "Frieren Season 2", None, 2026, 209867, seasonOrder=2)
    index.addAnimeEpisode(210, 21, 29, 2, 1)
    index.addTrack(300, "Teardrop", "Massive Attack", "Mezzanine", "/media/music/Massive Attack/Mezzanine/01.flac")
    index.addTrack(301, "Angel", "Massive Attack", "Mezzanine", None)
    index.addTrack(302, "Angel", "Massive Attack", "Live at Somewhere", None)
    return index


def movie(name, year, providerIds=None, path=None, **data):
    dto = fake.movieDto("m-" + name, name, year, 7000, providerIds, path)
    dto["UserData"] = fake.userData(dto["Id"], **data)
    return ji.sourceItem(dto, {})


def episode(series, season, number, path=None, **data):
    dto = fake.episodeDto(f"e-{season}-{number}", series, season, number, "Episode", 3000, path)
    dto["UserData"] = fake.userData(dto["Id"], **data)
    return ji.sourceItem(dto, {series["Id"]: series})


def song(name, artist, album, path=None):
    dto = fake.audioDto("a-" + name, name, artist, album, 240, path)
    dto["UserData"] = fake.userData(dto["Id"], played=True, playCount=3)
    return ji.sourceItem(dto, {})


def match(source, mappings=()):
    return ji.decideMatch(library().candidateSteps(source, list(mappings)))


# Matching


def test_a_movie_matches_by_tmdb_id_before_anything_else():
    result = match(movie("Some Other Name", 1990, {"Tmdb": "329865"}))
    assert (result["status"], result["method"], result["ref"]) == ("matched", "tmdb", ("movie", 1))


def test_a_movie_matches_by_imdb_id_when_tmdb_is_missing():
    result = match(movie("Arrival", 2016, {"Imdb": "TT2543164"}))
    assert (result["status"], result["method"]) == ("matched", "imdb")


def test_a_movie_version_file_matches_through_the_reversed_path_mapping():
    mappings = ji.reversedMappings([{"kinora_path": "/media/movies", "jellyfin_path": "/data/films"}])
    result = match(movie("Unknown", 1900, path="/data/films/Arrival (2016)/Arrival.Extended.mkv"), mappings)
    assert (result["status"], result["method"], result["ref"]) == ("matched", "path", ("movie", 1))


def test_title_and_year_tell_remakes_apart():
    assert match(movie("Solaris", 2002))["ref"] == ("movie", 3)
    assert match(movie("Solaris", 2003))["ref"] == ("movie", 3)
    assert match(movie("Solaris", 1972))["ref"] == ("movie", 2)


def test_two_library_items_with_the_same_title_and_year_are_ambiguous():
    result = match(movie("Crash", 2004))
    assert result["status"] == "ambiguous"
    assert result["candidates"] == [("movie", 4), ("movie", 5)]


def test_an_unknown_movie_is_unmatched():
    assert match(movie("Not In The Library", 2020, {"Tmdb": "1"}))["status"] == "unmatched"


def test_an_episode_matches_through_its_series_ids_and_numbers():
    series = fake.seriesDto("s-1", "Severance", 2022, {"Tvdb": "371980"})
    result = match(episode(series, 1, 2))
    assert (result["status"], result["method"], result["ref"]) == ("matched", "tvdb", ("episode", 101))


def test_an_episode_of_an_unknown_series_matches_by_its_file_path():
    series = fake.seriesDto("s-2", "Renamed", 1999)
    result = match(episode(series, 1, 1, path="/media/shows/Severance/Season 01/S01E01.mkv"))
    assert (result["method"], result["ref"]) == ("path", ("episode", 100))


def test_anime_split_into_seasons_matches_the_row_holding_the_episode():
    series = fake.seriesDto("s-3", "Frieren", 2023, {"Tmdb": "209867"})
    assert match(episode(series, 1, 2))["ref"] == ("anime_episode", 201)
    assert match(episode(series, 2, 1))["ref"] == ("anime_episode", 210)
    assert match(episode(series, 3, 1))["status"] == "unmatched"


def test_an_episode_matches_by_series_title_when_ids_are_missing():
    series = fake.seriesDto("s-4", "Sousou no Frieren", 2023)
    assert match(episode(series, 1, 1))["ref"] == ("anime_episode", 200)


def test_a_song_matches_by_path_then_title_and_artist_narrowed_by_album():
    assert match(song("Anything", "Nobody", "None", "/media/music/Massive Attack/Mezzanine/01.flac"))["ref"] == (
        "track",
        300,
    )
    assert match(song("Angel", "Massive Attack", "Mezzanine"))["ref"] == ("track", 301)
    assert match(song("Angel", "Massive Attack", "Unknown Album"))["status"] == "ambiguous"


def test_ids_win_over_a_path_that_points_elsewhere_and_later_steps_narrow_ties():
    steps = [("tmdb", {("movie", 1)}), ("path", {("movie", 2)})]
    assert ji.decideMatch(steps)["ref"] == ("movie", 1)
    steps = [("tmdb", {("movie", 1), ("movie", 2)}), ("path", set()), ("title", {("movie", 2)})]
    assert ji.decideMatch(steps) == {"status": "matched", "method": "tmdb", "ref": ("movie", 2), "candidates": []}


def test_title_keys_ignore_case_accents_and_punctuation():
    assert ji.titleKey("Amélie & Friends: Part II") == ji.titleKey("amelie and friends part ii")


# Reading Jellyfin items


def test_a_recorded_movie_item_becomes_a_source_item():
    dto = fake.movieDto("7a2c", "Spider-Man: Brand New Day", 2026, 8700.64, {"Imdb": "tt22084616", "Tmdb": "969681"})
    dto["UserData"] = fake.userData(
        "7a2c", played=False, positionSeconds=1200, lastPlayed="2026-11-26T05:17:24.9457314Z"
    )
    source = ji.sourceItem(dto, {})
    assert source["kind"] == "movie"
    assert source["ids"] == {"imdb": "tt22084616", "tmdb": "969681"}
    assert source["position"] == pytest.approx(1200)
    assert source["runtime"] == pytest.approx(8700.64)
    assert source["lastPlayed"] == pytest.approx(1795670244.945731)


def test_folders_and_other_item_types_are_left_out():
    assert ji.sourceItem(fake.seriesDto("s", "Show", 2020), {}) is None


@pytest.mark.parametrize("value", [None, "", "not a date", "0001-01-01T00:00:00.0000000Z"])
def test_missing_and_placeholder_dates_read_as_none(value):
    assert ji.parseJellyfinDate(value) is None


def test_the_server_watched_rule_marks_a_position_near_the_end_watched():
    near = ji.importedProgress({"position": 6400, "runtime": 7000, "played": False, "playCount": 0})
    assert near["watched"] is True and near["playCount"] == 1
    halfway = ji.importedProgress({"position": 3500, "runtime": 7000, "played": False, "playCount": 0})
    assert halfway["watched"] is False and halfway["playCount"] == 0


def test_a_plan_combines_two_versions_of_one_movie():
    sources = [
        movie("Arrival", 2016, {"Tmdb": "329865"}, played=True, playCount=2),
        movie("Arrival Extended", 2016, {"Tmdb": "329865"}, positionSeconds=900, playCount=1),
    ]
    entries, summary = ji.buildUserPlan(sources, library(), [])
    assert len(entries) == 1
    assert entries[0]["watched"] is True and entries[0]["playCount"] == 2
    assert summary["counts"]["movie"]["matched"] == 2
    assert summary["methods"] == {"tmdb": 2}


def test_the_preview_keeps_samples_for_each_result():
    sources = [movie("Crash", 2004, played=True), movie("Nowhere", 2001, played=True)]
    _entries, summary = ji.buildUserPlan(sources, library(), [])
    assert summary["totals"] == {"matched": 0, "ambiguous": 1, "unmatched": 1}
    assert summary["samples"]["ambiguous"][0]["candidates"] == ["Crash (2004)", "Crash (2004)"]
    assert summary["samples"]["unmatched"][0]["name"] == "Nowhere (2001)"


# Merging with stored progress


def stored(position=0.0, duration=7000.0, watched=False, playCount=0, at=1_000_000.0):
    return {
        "position": position,
        "duration": duration,
        "watched": watched,
        "playCount": playCount,
        "lastWatchedAt": at,
    }


def entry(position=0.0, watched=False, playCount=0, lastPlayed=None, duration=7000.0):
    return {
        "position": position,
        "duration": duration,
        "watched": watched,
        "playCount": playCount,
        "lastPlayed": lastPlayed,
    }


def test_a_new_row_takes_the_imported_values_and_now_without_a_date():
    merged = ji.mergeWithStored(None, entry(position=600), now=5.0)
    assert merged == {"position": 600, "duration": 7000.0, "watched": False, "playCount": 0, "lastWatchedAt": 5.0}


def test_a_position_never_moves_back():
    assert ji.mergeWithStored(stored(position=3000), entry(position=1000, lastPlayed=500.0), now=0) is None
    assert ji.mergeWithStored(stored(position=1000), entry(position=3000), now=0)["position"] == 3000


def test_a_watched_item_stays_watched_with_the_higher_play_count():
    assert ji.mergeWithStored(stored(watched=True, playCount=4), entry(watched=True, playCount=2), now=0) is None
    merged = ji.mergeWithStored(stored(watched=True, playCount=1), entry(watched=True, playCount=3), now=0)
    assert merged["watched"] is True and merged["playCount"] == 3


def test_importing_watched_over_a_resume_point_marks_it_watched_and_keeps_the_point():
    merged = ji.mergeWithStored(stored(position=1200), entry(watched=True, playCount=1, lastPlayed=2_000_000.0), now=0)
    assert merged["watched"] is True and merged["position"] == 1200
    assert merged["lastWatchedAt"] == 2_000_000.0


def test_an_older_last_played_date_keeps_the_stored_one():
    merged = ji.mergeWithStored(stored(position=100, at=2_000_000.0), entry(position=900, lastPlayed=10.0), now=0)
    assert merged["lastWatchedAt"] == 2_000_000.0


def test_credentials_stay_out_of_the_repr():
    credentials = ji.Credentials(url="http://jf:8096", apiKey="secret-key", username="ann", password="hunter2")
    assert "secret-key" not in repr(credentials) and "hunter2" not in repr(credentials)


def test_the_server_address_needs_a_scheme():
    with pytest.raises(ji.JellyfinImportError):
        ji.normalizeUrl("jellyfin:8096")
    assert ji.normalizeUrl(" http://jellyfin:8096/ ") == "http://jellyfin:8096"
