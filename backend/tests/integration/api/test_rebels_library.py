"""Star Wars Rebels from a hand renamed library, scanned and imported end to end against a mocked TMDB.

The layout and titles are the real ones. TMDB lists Spark of Rebellion among six specials,
one S02E19 that a release splits over S02E19 and S02E20, and a two-part S04E15 and S04E16 the
library holds as one S04E15-E16 file. The files are tiny temporary files.
"""

import os

import pytest

from app.services import media_extras, show_health
from app.services.library_scanner import LibraryScanner
from app.services.metadata.tmdb import tmdb_service
from tests.integration.api.librarySupport import rootFolders, writeFile  # noqa: F401
from tests.integration.apiSupport import systemAdminClient  # noqa: F401

REBELS_TMDB_ID = 60554
SHOW = "Star Wars Rebels"

SPECIALS = [
    "The Machine in the Ghost",
    "Art Attack",
    "Entanglement",
    "Property of Ezra Bridger",
    "Spark of Rebellion",
    "The Siege of Lothal",
]
SEASON_ONE = [
    "Droids in Distress",
    "Fighter Flight",
    "Rise of the Old Masters",
    "Breaking Ranks",
    "Out of Darkness",
    "Empire Day",
    "Gathering Forces",
    "Path of the Jedi",
    "Idiot's Array",
    "Vision of Hope",
    "Call to Action",
    "Rebel Resolve",
    "Fire Across the Galaxy",
]
SEASON_TWO = [f"Season Two Story {number}" for number in range(1, 19)] + ["Twilight of the Apprentice"]
SEASON_THREE = [f"Season Three Story {number}" for number in range(1, 22)]
SEASON_FOUR = [f"Season Four Story {number}" for number in range(1, 15)] + [
    "Family Reunion - and Farewell (1)",
    "Family Reunion - and Farewell (2)",
]
TMDB_SEASONS = {0: SPECIALS, 1: SEASON_ONE, 2: SEASON_TWO, 3: SEASON_THREE, 4: SEASON_FOUR}


def userFiles():
    """The user's files as (relative path, the (season, episode) rows it should land on, part)."""
    files = []
    for number, title in enumerate(SEASON_ONE, start=1):
        # Hand renaming left stray numbers on two titles.
        shown = {6: "Empire Day 1", 7: "Gathering Forces 2"}.get(number, title)
        files.append((f"Season 01/{SHOW} - S01E{number:02d} - {shown}.mkv", [(1, number)], None))
    for number, title in enumerate(SEASON_TWO[:18], start=1):
        files.append((f"Season 02/{SHOW} - S02E{number:02d} - {title}.mkv", [(2, number)], None))
    files.append((f"Season 02/{SHOW} - S02E19 - Twilight of the Apprentice 1.mkv", [(2, 19)], 1))
    files.append((f"Season 02/{SHOW} - S02E20 - Twilight of the Apprentice 2.mkv", [(2, 19)], 2))
    for number, title in enumerate(SEASON_THREE, start=1):
        files.append((f"Season 03/{SHOW} - S03E{number:02d} - {title}.mkv", [(3, number)], None))
    for number, title in enumerate(SEASON_FOUR[:14], start=1):
        files.append((f"Season 04/{SHOW} - S04E{number:02d} - {title}.mkv", [(4, number)], None))
    files.append((f"Season 04/{SHOW} - S04E15-E16 - Family Reunion – and Farewell.mkv", [(4, 15), (4, 16)], None))
    return files


@pytest.fixture
def rebelsTmdb(monkeypatch):
    """TMDB answers for Star Wars Rebels without reaching the network."""

    def episodes(season):
        return [
            {"episode_number": number, "name": title, "air_date": f"{2014 + season}-01-{number:02d}"}
            for number, title in enumerate(TMDB_SEASONS[season], start=1)
        ]

    async def getTv(tmdbId):
        return {
            "id": tmdbId,
            "name": SHOW,
            "status": "Ended",
            "seasons": [
                {"season_number": season, "name": "Specials" if season == 0 else f"Season {season}"}
                for season in TMDB_SEASONS
            ],
        }

    async def getTvSeasons(tmdbId, numbers):
        return {season: {"episodes": episodes(season)} for season in numbers}

    monkeypatch.setattr(tmdb_service, "get_tv", getTv)
    monkeypatch.setattr(tmdb_service, "get_tv_seasons", getTvSeasons)


@pytest.fixture
async def cleanRebels(pool):
    yield
    showIds = [row["id"] for row in await pool.fetch("SELECT id FROM shows WHERE tmdb_id = $1", REBELS_TMDB_ID)]
    await pool.execute("DELETE FROM media_extras WHERE owner_type = 'show' AND owner_id = ANY($1)", showIds)
    await pool.execute("DELETE FROM episodes WHERE show_id = ANY($1)", showIds)
    await pool.execute("DELETE FROM seasons WHERE show_id = ANY($1)", showIds)
    await pool.execute("DELETE FROM shows WHERE id = ANY($1)", showIds)


async def importRebels(client, monkeypatch, rootFolders):
    """Write the user's layout, scan it and import every scanned file. Returns the source folder."""
    source = os.path.join(rootFolders["shows"]["downloads"], SHOW)
    for relative, _rows, _part in userFiles():
        writeFile(os.path.join(source, relative), b"x")
    os.makedirs(os.path.join(source, "Specials"), exist_ok=True)

    scanner = LibraryScanner()
    monkeypatch.setattr(scanner.metadata_extractor, "extract_metadata", lambda path: {})
    scanned = scanner.scan_directory(source, "show")
    assert len(scanned) == len(userFiles())

    response = await client.post(
        "/library-import/import",
        json={
            "scanned_files": [{"title": SHOW, "tmdb_id": REBELS_TMDB_ID, "scanned_file": entry} for entry in scanned],
            "media_type": "show",
            "root_folder_path": rootFolders["shows"]["root"],
            "copy_mode": "copy",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["failed_count"] == 0, body["failed_items"]
    return source


async def rowsOf(pool):
    showId = await pool.fetchval("SELECT id FROM shows WHERE tmdb_id = $1", REBELS_TMDB_ID)
    rows = await pool.fetch(
        "SELECT season_number, episode_number, title, file_path, file_match FROM episodes WHERE show_id = $1", showId
    )
    return showId, {(row["season_number"], row["episode_number"]): dict(row) for row in rows}


async def test_rebels_every_file_lands_on_its_tmdb_episode(
    systemAdminClient, pool, conn, rootFolders, rebelsTmdb, cleanRebels, monkeypatch
):
    await importRebels(systemAdminClient, monkeypatch, rootFolders)
    showId, rows = await rowsOf(pool)

    # TMDB's numbering is kept, specials included, with their titles exactly as TMDB gives them.
    assert len([key for key in rows if key[0] == 0]) == 6
    assert rows[(0, 5)]["title"] == "Spark of Rebellion"
    assert rows[(1, 1)]["title"] == "Droids in Distress"
    assert (2, 20) not in rows

    for relative, targets, part in userFiles():
        for target in targets:
            path = rows[target]["file_path"]
            assert path, f"{relative} left {target} without a file"
            assert os.path.exists(path), path
            if part is None:
                assert " - pt" not in os.path.basename(path), relative
    # The stray numbers keep their episodes, with no part.
    assert rows[(1, 6)]["file_match"] is None and rows[(1, 7)]["file_match"] is None
    # Both halves of the split episode belong to S02E19, the first recorded and the second beside it.
    twilight = rows[(2, 19)]["file_path"]
    assert twilight.endswith(" - pt1.mkv") and rows[(2, 19)]["file_match"] == "part"
    assert os.path.exists(twilight.replace(" - pt1.mkv", " - pt2.mkv"))
    # The one file of the two-part finale is recorded on both episodes.
    assert rows[(4, 15)]["file_path"] == rows[(4, 16)]["file_path"]
    # Its library name keeps the whole range, so a later scan still finds both episodes.
    assert " - S04E15-E16 - " in os.path.basename(rows[(4, 15)]["file_path"])
    # The empty Specials folder leaves every special without a file.
    assert all(rows[(0, number)]["file_path"] is None for number in range(1, 7))

    report = await show_health.showHealth(conn, showId)
    assert report["unmatchedFiles"] == []
    assert [(e["seasonNumber"], e["episodeNumber"], e["how"]) for e in report["matchedByTitleOrPart"]] == [
        (2, 19, "part")
    ]
    # Episodes without a file are counted on the season rows, so the report leaves them out.
    assert set(report) == {"folder", "unmatchedFiles", "matchedByTitleOrPart"}


async def test_rebels_spark_of_rebellion_numbered_s01e01_lands_on_the_special(
    systemAdminClient, pool, rootFolders, rebelsTmdb, cleanRebels, monkeypatch
):
    await importRebels(systemAdminClient, monkeypatch, rootFolders)
    _showId, before = await rowsOf(pool)
    droids = before[(1, 1)]["file_path"]
    source = os.path.join(rootFolders["shows"]["downloads"], "Spark")
    names = [f"{SHOW} - S01E01 - Spark of Rebellion Part 1.mkv", f"{SHOW} - S01E01 - Spark of Rebellion Part 2.mkv"]
    scanned = [
        {"file_path": writeFile(os.path.join(source, name), b"x"), "file_name": name, "season": 1, "episode": 1}
        for name in names
    ]
    response = await systemAdminClient.post(
        "/library-import/import",
        json={
            "scanned_files": [{"title": SHOW, "tmdb_id": REBELS_TMDB_ID, "scanned_file": entry} for entry in scanned],
            "media_type": "show",
            "root_folder_path": rootFolders["shows"]["root"],
            "copy_mode": "copy",
        },
    )
    assert response.json()["failed_count"] == 0, response.text

    _showId, after = await rowsOf(pool)
    # Droids in Distress keeps its own file.
    assert after[(1, 1)]["file_path"] == droids and after[(1, 1)]["file_match"] is None
    rows = after
    spark = rows[(0, 5)]
    assert spark["file_path"].endswith(" - pt1.mkv") and spark["file_match"] == "title"
    assert os.path.exists(spark["file_path"].replace(" - pt1.mkv", " - pt2.mkv"))


async def test_rebels_specials_attach_from_an_extras_folder_by_title(
    systemAdminClient, pool, conn, rootFolders, rebelsTmdb, cleanRebels, monkeypatch
):
    """The extras index records a special whose file sits in an extras folder under its title."""
    await importRebels(systemAdminClient, monkeypatch, rootFolders)
    showId, rows = await rowsOf(pool)
    showFolder = os.path.dirname(os.path.dirname(rows[(1, 1)]["file_path"]))
    for part in (1, 2):
        writeFile(os.path.join(showFolder, "Featurettes", f"Spark of Rebellion - Part {part}.mkv"), b"x")

    await media_extras.indexOwner(conn, "show", showId)

    _showId, rows = await rowsOf(pool)
    assert rows[(0, 5)]["file_path"].endswith("Spark of Rebellion - Part 1.mkv")
    report = await show_health.showHealth(conn, showId)
    assert report["unmatchedFiles"] == []


async def test_import_takes_the_match_as_tmdb_returns_it(
    systemAdminClient, pool, rootFolders, rebelsTmdb, cleanRebels, monkeypatch
):
    # The scan answers with the TMDB payload untouched, so the show arrives under name with text dates.
    source = os.path.join(rootFolders["shows"]["downloads"], SHOW)
    writeFile(
        os.path.join(source, f"Season 01/{SHOW} - S01E01 - Droids in Distress [WEBDL-1080p][x265]-Group.mkv"), b"x"
    )
    scanner = LibraryScanner()
    monkeypatch.setattr(scanner.metadata_extractor, "extract_metadata", lambda path: {})
    scanned = scanner.scan_directory(source, "show")
    match = {
        "id": REBELS_TMDB_ID,
        "name": SHOW,
        "original_name": SHOW,
        "first_air_date": "2014-10-03",
        "last_air_date": "2018-03-05",
        "genres": [{"id": 16, "name": "Animation"}],
        "vote_average": 8.1,
        "status": "Ended",
        "scanned_file": scanned[0],
    }

    response = await systemAdminClient.post(
        "/library-import/import",
        json={
            "scanned_files": [match],
            "media_type": "show",
            "root_folder_path": rootFolders["shows"]["root"],
            "copy_mode": "copy",
            "monitored": False,
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["failed_count"] == 0, response.json()["failed_items"]

    show = await pool.fetchrow("SELECT * FROM shows WHERE tmdb_id = $1", REBELS_TMDB_ID)
    assert (show["title"], show["monitored"], show["first_air_date"].year) == (SHOW, False, 2014)
    episodes = await pool.fetch("SELECT monitored, file_path FROM episodes WHERE show_id = $1", show["id"])
    assert not any(row["monitored"] for row in episodes)
    assert [os.path.basename(row["file_path"]) for row in episodes if row["file_path"]] == [
        f"{SHOW} - S01E01 - Droids in Distress.mkv"
    ]


async def test_a_show_renames_through_its_episode_files(
    systemAdminClient, pool, rootFolders, rebelsTmdb, cleanRebels, monkeypatch
):
    await importRebels(systemAdminClient, monkeypatch, rootFolders)
    showId, rows = await rowsOf(pool)
    # A file named off the format, recorded on its episode the way a hand rename leaves it.
    wanted = rows[(1, 1)]["file_path"]
    offFormat = os.path.join(os.path.dirname(wanted), "Rebels.S01E01.mkv")
    os.rename(wanted, offFormat)
    await pool.execute("UPDATE episodes SET file_path = $1 WHERE file_path = $2", offFormat, wanted)

    preview = await systemAdminClient.post(f"/files/show/{showId}/auto-rename/preview")
    assert preview.status_code == 200, preview.text
    changes = [entry for entry in preview.json()["entries"] if entry["status"] == "change"]
    changes = [entry for entry in changes if entry["oldPath"] == offFormat]
    assert [entry["newPath"] for entry in changes] == [wanted]

    everything = await systemAdminClient.post("/bulk/rename-all/preview", json={"media_type": "show"})
    assert everything.status_code == 200, everything.text
    assert any(entry["oldPath"] == offFormat for entry in everything.json()["entries"])

    applied = await systemAdminClient.post(f"/files/show/{showId}/auto-rename", json={"entries": changes})
    assert applied.status_code == 200, applied.text
    assert applied.json()["applied"] == 1
    assert os.path.isfile(wanted) and not os.path.exists(offFormat)
    _showId, after = await rowsOf(pool)
    assert after[(1, 1)]["file_path"] == wanted


async def test_import_brings_subtitles_and_extras_and_never_overwrites(
    systemAdminClient, pool, rootFolders, rebelsTmdb, cleanRebels, monkeypatch
):
    source = os.path.join(rootFolders["shows"]["downloads"], SHOW)
    video = os.path.join(source, "Season 01", f"{SHOW} - S01E01 - Droids in Distress [WEBDL-1080p].mkv")
    writeFile(video, b"x")
    writeFile(os.path.splitext(video)[0] + ".en.srt", b"s")
    writeFile(os.path.join(source, "Featurettes", "Rebels Recon", "Inside Droids in Distress.mkv"), b"e")
    scanner = LibraryScanner()
    monkeypatch.setattr(scanner.metadata_extractor, "extract_metadata", lambda path: {})

    async def importFrom(folder, mode):
        scanned = [
            entry for entry in scanner.scan_directory(folder, "show") if "Featurettes" not in entry["file_path"]
        ]
        response = await systemAdminClient.post(
            "/library-import/import",
            json={
                "scanned_files": [
                    {"title": SHOW, "tmdb_id": REBELS_TMDB_ID, "scanned_file": entry} for entry in scanned
                ],
                "media_type": "show",
                "root_folder_path": rootFolders["shows"]["root"],
                "copy_mode": mode,
            },
        )
        assert response.status_code == 200, response.text
        return response.json()

    body = await importFrom(source, "move")
    assert body["failed_count"] == 0, body["failed_items"]
    _showId, rows = await rowsOf(pool)
    libraryFile = rows[(1, 1)]["file_path"]
    showFolder = os.path.dirname(os.path.dirname(libraryFile))
    assert os.path.isfile(os.path.splitext(libraryFile)[0] + ".en.srt")
    assert os.path.isfile(os.path.join(showFolder, "Featurettes", "Rebels Recon", "Inside Droids in Distress.mkv"))
    # A move leaves nothing behind in the folder it came from.
    assert [name for _folder, _dirs, names in os.walk(source) for name in names] == []

    # A second file for the same episode is refused, and the library file keeps its content.
    other = os.path.join(rootFolders["shows"]["downloads"], "Other copy")
    writeFile(os.path.join(other, f"{SHOW} - S01E01 - Droids in Distress.mkv"), b"different")
    again = await importFrom(other, "move")
    assert again["failed_count"] == 1 and "already at" in again["failed_items"][0]["error"]
    with open(libraryFile, "rb") as handle:
        assert handle.read() == b"x"
