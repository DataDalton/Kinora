"""The release_vocab_defaults migration. Profiles holding the old default extension lists move to the new ones,
edited lists stay, PROPER and REPACK leave movie editions, new rows get the new defaults, and down and up again
round trips."""

import psycopg
import pytest

from tests.conftest import TEST_DATABASE, TEST_ROLE, testDatabaseUrl
from tests.integration.conftest import adminExecute, dropDatabase, runAlembic

PREVIOUS = "mesh_expiry_partitions"
HEAD = "release_vocab_defaults"

OLD_VIDEO = "{.mkv,.mp4,.avi,.m4v,.mov,.wmv,.flv,.webm,.ts}"
OLD_ANIME = "{.mkv,.mp4,.avi,.m4v}"
NEW_VIDEO = "{.mkv,.mp4,.avi,.m4v,.mov,.wmv,.flv,.webm,.ts,.m2ts,.mpg,.mpeg}"
NEW_MUSIC = "{.flac,.mp3,.m4a,.aac,.ogg,.opus,.wav,.wma,.alac,.ape,.wv,.dsf,.dff}"


def fetchValue(database: str, query: str, *params):
    """One value as Postgres prints it, so arrays compare as their text form."""
    with psycopg.connect(testDatabaseUrl(database), autocommit=True) as conn:
        row = conn.execute(query, params or None).fetchone()
        return row[0] if row else None


def column(database: str, name: str, profile: str):
    return fetchValue(database, f"SELECT {name}::text FROM media_profiles WHERE name = %s", profile)


def seedProfiles(name: str) -> None:
    """One profile on every old default, one with edited lists and one with editions to clean."""
    with psycopg.connect(testDatabaseUrl(name), autocommit=True) as conn:
        conn.execute("INSERT INTO media_profiles (name) VALUES ('defaults')")
        conn.execute(
            "INSERT INTO media_profiles (name, movie_allowed_extensions, music_allowed_extensions, "
            "forbidden_extensions) VALUES ('edited', '{.mkv}', '{.flac,.mp3}', '{.exe,.bat}')"
        )
        conn.execute(
            "INSERT INTO media_profiles (name, movie_editions) VALUES ('editions', '{IMAX,PROPER,Extended,REPACK}')"
        )


@pytest.fixture(scope="module")
def upgradedProfiles():
    """One database seeded at mesh_expiry_partitions and taken to release_vocab_defaults, shared by the checks that only read it."""
    name = f"{TEST_DATABASE}_vocab_head"
    dropDatabase(name)
    adminExecute("CREATE DATABASE {} OWNER {}", name, TEST_ROLE)
    try:
        runAlembic(name, "upgrade", PREVIOUS)
        seedProfiles(name)
        before = column(name, "movie_allowed_extensions", "defaults")
        runAlembic(name, "upgrade", HEAD)
        yield name, before
    finally:
        dropDatabase(name)


@pytest.fixture
def profileDatabase(scratchDatabase):
    """A seeded database at mesh_expiry_partitions for the checks that move it up and down."""
    name = scratchDatabase("vocab")
    runAlembic(name, "upgrade", PREVIOUS)
    seedProfiles(name)
    return name


def test_the_previous_revision_holds_the_old_movie_default(upgradedProfiles):
    name, before = upgradedProfiles
    assert before == OLD_VIDEO


@pytest.mark.parametrize(
    "columnName, profile, expected",
    [
        ("movie_allowed_extensions", "defaults", NEW_VIDEO),
        ("show_allowed_extensions", "defaults", NEW_VIDEO),
        ("anime_allowed_extensions", "defaults", NEW_VIDEO),
        ("music_allowed_extensions", "defaults", NEW_MUSIC),
        ("movie_allowed_extensions", "edited", "{.mkv}"),
        ("music_allowed_extensions", "edited", "{.flac,.mp3}"),
        ("forbidden_extensions", "edited", "{.exe,.bat}"),
        ("movie_editions", "editions", "{IMAX,Extended}"),
    ],
)
def test_upgrade_moves_old_defaults_and_keeps_edits(upgradedProfiles, columnName, profile, expected):
    name, before = upgradedProfiles
    assert column(name, columnName, profile) == expected


def test_upgrade_reaches_the_head_and_widens_the_forbidden_default(upgradedProfiles):
    name, before = upgradedProfiles
    assert fetchValue(name, "SELECT version_num FROM alembic_version") == HEAD
    forbidden = fetchValue(
        name, "SELECT array_length(forbidden_extensions, 1) FROM media_profiles WHERE name = 'defaults'"
    )
    assert forbidden == 29


def test_a_new_row_gets_the_new_music_default(upgradedProfiles):
    name, before = upgradedProfiles
    with psycopg.connect(testDatabaseUrl(name)) as conn:
        conn.execute("INSERT INTO media_profiles (name) VALUES ('fresh')")
        row = conn.execute("SELECT music_allowed_extensions::text FROM media_profiles WHERE name = 'fresh'").fetchone()
        conn.rollback()
    assert row[0] == NEW_MUSIC


def test_down_restores_the_old_defaults_and_up_moves_them_again(profileDatabase):
    runAlembic(profileDatabase, "upgrade", "head")
    runAlembic(profileDatabase, "downgrade", PREVIOUS)
    assert column(profileDatabase, "movie_allowed_extensions", "defaults") == OLD_VIDEO
    assert column(profileDatabase, "anime_allowed_extensions", "defaults") == OLD_ANIME
    assert column(profileDatabase, "movie_allowed_extensions", "edited") == "{.mkv}"
    runAlembic(profileDatabase, "upgrade", "head")
    assert column(profileDatabase, "music_allowed_extensions", "defaults") == NEW_MUSIC
