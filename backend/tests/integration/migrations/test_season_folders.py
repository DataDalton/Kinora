"""The season_folders migration moves untouched built-in show and anime layouts to season folders."""

import psycopg
import pytest

from tests.conftest import TEST_DATABASE, TEST_ROLE, testDatabaseUrl
from tests.integration.conftest import adminExecute, dropDatabase, runAlembic

PREVIOUS = "download_mode"
HEAD = "season_folders"

PROFILES = {
    "flat jellyfin": {
        "show_folder_format": "{Show Title} ({Release Year}) [tvdbid-{TvdbId}]",
        "show_naming_format": "{Show Title} - S{Season}E{Episode} - {Episode Title}",
        "anime_folder_format": "{Anime Title} ({Release Year}) [anilistid-{AnilistId}]",
    },
    "plex": {"show_folder_format": "{Show Title} ({Release Year})"},
    "absolute": {
        "anime_folder_format": "{Anime Title} ({Release Year}) [anilistid-{AnilistId}]",
        "anime_naming_format": "{Anime Title} - {Absolute Episode} - {Episode Title}",
    },
    "typed by hand": {"show_folder_format": "TV/{Show Title}"},
}


def value(database, profile, column):
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        return conn.execute(f"SELECT {column} FROM media_profiles WHERE name = %s", (profile,)).fetchone()[0]


@pytest.fixture(scope="module")
def database():
    name = f"{TEST_DATABASE}_season_folders"
    dropDatabase(name)
    adminExecute("CREATE DATABASE {} OWNER {}", name, TEST_ROLE)
    try:
        runAlembic(name, "upgrade", PREVIOUS)
        with psycopg.connect(testDatabaseUrl(name), autocommit=True) as conn:
            for profile, columns in PROFILES.items():
                names = ", ".join(["name", *columns])
                marks = ", ".join(["%s"] * (len(columns) + 1))
                conn.execute(f"INSERT INTO media_profiles ({names}) VALUES ({marks})", (profile, *columns.values()))
        runAlembic(name, "upgrade", HEAD)
        yield name
    finally:
        dropDatabase(name)


def test_built_in_layouts_gain_season_folders_and_padding(database):
    assert value(database, "flat jellyfin", "show_folder_format").endswith("[tvdbid-{TvdbId}]/Season {Season:00}")
    assert (
        value(database, "flat jellyfin", "show_naming_format")
        == "{Show Title} - S{Season:00}E{Episode:00} - {Episode Title}"
    )
    assert value(database, "flat jellyfin", "anime_folder_format").endswith("/Season {Season:00}")
    assert value(database, "plex", "show_folder_format") == "{Show Title} ({Release Year})/Season {Season:00}"


def test_absolute_numbering_and_hand_typed_layouts_stay(database):
    assert (
        value(database, "absolute", "anime_folder_format") == "{Anime Title} ({Release Year}) [anilistid-{AnilistId}]"
    )
    assert value(database, "typed by hand", "show_folder_format") == "TV/{Show Title}"


def test_down_and_up_round_trips(database):
    runAlembic(database, "downgrade", PREVIOUS)
    assert value(database, "plex", "show_folder_format") == "{Show Title} ({Release Year})"
    assert (
        value(database, "flat jellyfin", "show_naming_format")
        == "{Show Title} - S{Season}E{Episode} - {Episode Title}"
    )
    runAlembic(database, "upgrade", HEAD)
    assert value(database, "plex", "show_folder_format") == "{Show Title} ({Release Year})/Season {Season:00}"
