"""Seasons and episodes synced from TMDB, and anime episodes from AniList, against the session database.

TMDB and AniList are replaced by in-memory answers, so no request leaves the test. Every row a
test creates is deleted afterwards.
"""

from datetime import date, datetime

import pytest

from app.services import anime_sync, episode_matching, media_status, media_types, show_sync
from app.services.metadata.anilist import anilist_service
from app.services.metadata.tmdb import tmdb_service
from app.tasks import rss_monitor
from app.tasks import show_sync as show_sync_task

TMDB_ID = 9911001
ANILIST_ID = 9911002


class FakeTmdb:
    """A TMDB show whose seasons and episodes a test edits between syncs."""

    def __init__(self):
        self.seasons = {}
        self.status = "Returning Series"
        self.requests = 0

    def episode(self, number, name=None, airDate="2020-01-01"):
        return {
            "episode_number": number,
            "name": name or f"Episode {number}",
            "overview": f"Overview {number}",
            "still_path": f"/still{number}.jpg",
            "air_date": airDate,
            "runtime": 30,
        }

    async def getTv(self, tmdbId):
        self.requests += 1
        return {
            "id": tmdbId,
            "status": self.status,
            "number_of_seasons": len([n for n in self.seasons if n > 0]),
            "number_of_episodes": sum(len(s["episodes"]) for n, s in self.seasons.items() if n > 0),
            "seasons": [
                {
                    "season_number": n,
                    "name": s["name"],
                    "air_date": s.get("air_date"),
                    "episode_count": len(s["episodes"]),
                }
                for n, s in self.seasons.items()
            ],
        }

    async def getTvSeasons(self, tmdbId, numbers):
        self.requests += 1
        return {n: dict(self.seasons[n], season_number=n) for n in numbers if n in self.seasons}


@pytest.fixture
def fakeTmdb(monkeypatch):
    fake = FakeTmdb()
    monkeypatch.setattr(tmdb_service, "get_tv", fake.getTv)
    monkeypatch.setattr(tmdb_service, "get_tv_seasons", fake.getTvSeasons)
    return fake


def seasonsOf(fake, counts, specials=0):
    fake.seasons = {}
    if specials:
        fake.seasons[0] = {"name": "Specials", "episodes": [fake.episode(i) for i in range(1, specials + 1)]}
    for number, count in counts.items():
        fake.seasons[number] = {
            "name": f"Season {number}",
            "air_date": f"20{10 + number}-01-01",
            "episodes": [fake.episode(i, airDate=f"20{10 + number}-01-{i:02d}") for i in range(1, count + 1)],
        }


@pytest.fixture
async def makeShow(pool):
    created = []

    async def make(seasonMonitoring="all", monitored=True, createdAt=None, tmdbId=TMDB_ID):
        showId = await pool.fetchval(
            "INSERT INTO shows (title, tmdb_id, monitored, season_monitoring, status, created_at) "
            "VALUES ('Sync Show', $1, $2, $3, 'wanted', COALESCE($4, NOW())) RETURNING id",
            tmdbId,
            monitored,
            seasonMonitoring,
            createdAt,
        )
        created.append(showId)
        return showId

    yield make
    await pool.execute("DELETE FROM episodes WHERE show_id = ANY($1)", created)
    await pool.execute("DELETE FROM seasons WHERE show_id = ANY($1)", created)
    await pool.execute("DELETE FROM shows WHERE id = ANY($1)", created)


async def episodes(pool, showId):
    rows = await pool.fetch("SELECT * FROM episodes WHERE show_id = $1 ORDER BY season_number, episode_number", showId)
    return {(row["season_number"], row["episode_number"]): dict(row) for row in rows}


async def test_sync_creates_every_season_including_specials(pool, conn, fakeTmdb, makeShow):
    seasonsOf(fakeTmdb, {1: 3, 2: 2}, specials=2)
    showId = await makeShow()

    counts = await show_sync.syncShow(conn, showId)

    seasons = await pool.fetch("SELECT * FROM seasons WHERE show_id = $1 ORDER BY season_number", showId)
    assert [row["season_number"] for row in seasons] == [0, 1, 2]
    assert seasons[0]["title"] == "Specials"
    assert [row["episode_count"] for row in seasons] == [2, 3, 2]
    rows = await episodes(pool, showId)
    assert sorted(rows) == [(0, 1), (0, 2), (1, 1), (1, 2), (1, 3), (2, 1), (2, 2)]
    assert rows[(1, 2)]["title"] == "Episode 2"
    assert rows[(1, 2)]["still_path"] == "/still2.jpg"
    assert rows[(1, 2)]["air_date"] == date(2011, 1, 2)
    assert rows[(1, 2)]["season_id"] == seasons[1]["id"]
    assert counts["episodesAdded"] == 7
    show = await pool.fetchrow("SELECT * FROM shows WHERE id = $1", showId)
    assert show["episodes_synced_at"] is not None
    assert show["metadata_status"] == "Returning Series"


async def test_specials_start_unmonitored_and_regular_seasons_follow_the_setting(pool, conn, fakeTmdb, makeShow):
    seasonsOf(fakeTmdb, {1: 2}, specials=1)
    showId = await makeShow("all")
    await show_sync.syncShow(conn, showId)

    rows = await episodes(pool, showId)
    assert rows[(0, 1)]["monitored"] is False
    assert rows[(1, 1)]["monitored"] is True
    monitoredSeasons = dict(
        await pool.fetch("SELECT season_number, monitored FROM seasons WHERE show_id = $1", showId)
    )
    assert monitoredSeasons == {0: False, 1: True}


@pytest.mark.parametrize(
    "seasonMonitoring, showMonitored, expected",
    [
        ("all", True, {(1, 1): True, (1, 2): True}),
        ("none", True, {(1, 1): False, (1, 2): False}),
        ("future", True, {(1, 1): False, (1, 2): True}),
        ("existing", True, {(1, 1): True, (1, 2): False}),
        ("all", False, {(1, 1): False, (1, 2): False}),
    ],
)
async def test_new_rows_take_monitored_from_the_season_monitoring_setting(
    pool, conn, fakeTmdb, makeShow, seasonMonitoring, showMonitored, expected
):
    added = datetime(2024, 6, 1)
    fakeTmdb.seasons = {
        1: {
            "name": "Season 1",
            "episodes": [fakeTmdb.episode(1, airDate="2024-05-01"), fakeTmdb.episode(2, airDate="2024-07-01")],
        }
    }
    showId = await makeShow(seasonMonitoring, showMonitored, createdAt=added)
    await show_sync.syncShow(conn, showId)

    rows = await episodes(pool, showId)
    assert {key: row["monitored"] for key, row in rows.items()} == expected


@pytest.mark.parametrize(
    "seasonMonitoring, showMonitored, expected, expectedSeasons",
    [
        ("all", True, {(0, 1): True, (1, 1): True, (2, 1): True, (2, 2): True}, {0: True, 1: True, 2: True, 3: True}),
        ("none", True, {(0, 1): False, (1, 1): False, (2, 1): False, (2, 2): False}, dict.fromkeys(range(4), False)),
        (
            "future",
            True,
            {(0, 1): False, (1, 1): False, (2, 1): True, (2, 2): True},
            {0: False, 1: False, 2: True, 3: True},
        ),
        (
            "existing",
            True,
            {(0, 1): False, (1, 1): True, (2, 1): False, (2, 2): False},
            {0: False, 1: True, 2: False, 3: False},
        ),
        (
            "future",
            False,
            {(0, 1): False, (1, 1): False, (2, 1): False, (2, 2): False},
            dict.fromkeys(range(4), False),
        ),
    ],
)
async def test_a_monitoring_choice_applies_to_the_rows_a_show_already_has(
    pool, conn, makeShow, seasonMonitoring, showMonitored, expected, expectedSeasons
):
    # Every row starts the opposite of what the choice gives it, so each one has to be written.
    showId = await makeShow(seasonMonitoring, showMonitored)
    today = date(2024, 6, 1)
    seasonAirDates = {0: date(2020, 1, 1), 1: date(2023, 1, 1), 2: date(2024, 6, 1), 3: None}
    episodeAirDates = {(0, 1): date(2024, 7, 1), (1, 1): date(2024, 5, 31), (2, 1): date(2024, 6, 1), (2, 2): None}
    seasonIds = {}
    for number, airDate in seasonAirDates.items():
        seasonIds[number] = await pool.fetchval(
            "INSERT INTO seasons (show_id, season_number, air_date, monitored) VALUES ($1, $2, $3, $4) RETURNING id",
            showId,
            number,
            airDate,
            not expectedSeasons[number],
        )
    for (season, number), airDate in episodeAirDates.items():
        await pool.execute(
            "INSERT INTO episodes (show_id, season_id, season_number, episode_number, air_date, monitored, has_file) "
            "VALUES ($1, $2, $3, $4, $5, $6, FALSE)",
            showId,
            seasonIds[season],
            season,
            number,
            airDate,
            not expected[(season, number)],
        )

    await show_sync.applySeasonMonitoring(conn, showId, today)

    rows = await episodes(pool, showId)
    assert {key: row["monitored"] for key, row in rows.items()} == expected
    seasons = dict(await pool.fetch("SELECT season_number, monitored FROM seasons WHERE show_id = $1", showId))
    assert seasons == expectedSeasons


async def test_resync_adds_new_episodes_and_keeps_files_and_monitored_choices(pool, conn, fakeTmdb, makeShow):
    seasonsOf(fakeTmdb, {1: 2})
    showId = await makeShow()
    await show_sync.syncShow(conn, showId)
    await pool.execute(
        "UPDATE episodes SET has_file = TRUE, file_path = '/library/s01e01.mkv', file_size = 1000, "
        "quality_detected = '1080p', monitored = FALSE WHERE show_id = $1 AND season_number = 1 AND episode_number = 1",
        showId,
    )

    fakeTmdb.seasons[1]["episodes"][0]["name"] = "Pilot"
    fakeTmdb.seasons[1]["episodes"].append(fakeTmdb.episode(3, airDate="2011-01-03"))
    fakeTmdb.seasons[2] = {"name": "Season 2", "episodes": [fakeTmdb.episode(1, airDate="2030-01-01")]}
    await show_sync.syncShow(conn, showId)

    rows = await episodes(pool, showId)
    assert sorted(rows) == [(1, 1), (1, 2), (1, 3), (2, 1)]
    first = rows[(1, 1)]
    assert first["title"] == "Pilot"
    assert (first["has_file"], first["file_path"], first["file_size"], first["quality_detected"]) == (
        True,
        "/library/s01e01.mkv",
        1000,
        "1080p",
    )
    assert first["monitored"] is False
    assert rows[(2, 1)]["monitored"] is True


async def test_episodes_tmdb_dropped_are_removed_only_without_a_file(pool, conn, fakeTmdb, makeShow):
    seasonsOf(fakeTmdb, {1: 3, 2: 1})
    showId = await makeShow()
    await show_sync.syncShow(conn, showId)
    await pool.execute(
        "UPDATE episodes SET has_file = TRUE, file_path = '/library/kept.mkv' "
        "WHERE show_id = $1 AND season_number = 1 AND episode_number = 3",
        showId,
    )

    # TMDB merged episode 2 away, dropped episode 3 that has a file and dropped season 2.
    fakeTmdb.seasons[1]["episodes"] = [fakeTmdb.episode(1)]
    del fakeTmdb.seasons[2]
    counts = await show_sync.syncShow(conn, showId)

    rows = await episodes(pool, showId)
    assert sorted(rows) == [(1, 1), (1, 3)]
    assert rows[(1, 3)]["file_path"] == "/library/kept.mkv"
    assert counts["episodesRemoved"] == 2
    seasons = [
        row["season_number"]
        for row in await pool.fetch("SELECT season_number FROM seasons WHERE show_id = $1", showId)
    ]
    assert seasons == [1]


async def test_a_partial_tmdb_answer_removes_nothing(pool, conn, fakeTmdb, makeShow, monkeypatch):
    seasonsOf(fakeTmdb, {1: 2, 2: 2})
    showId = await makeShow()
    await show_sync.syncShow(conn, showId)

    async def missingSeasonTwo(tmdbId, numbers):
        return {n: dict(fakeTmdb.seasons[n], season_number=n) for n in numbers if n == 1}

    monkeypatch.setattr(tmdb_service, "get_tv_seasons", missingSeasonTwo)
    await show_sync.syncShow(conn, showId)
    assert sorted(await episodes(pool, showId)) == [(1, 1), (1, 2), (2, 1), (2, 2)]


async def test_a_special_file_without_a_row_syncs_the_show_and_lands_on_its_special(pool, conn, fakeTmdb, makeShow):
    seasonsOf(fakeTmdb, {1: 1})
    showId = await makeShow()
    await show_sync.syncShow(conn, showId)
    await pool.execute("UPDATE shows SET episodes_synced_at = NOW() - INTERVAL '2 days' WHERE id = $1", showId)

    fakeTmdb.seasons[0] = {"name": "Specials", "episodes": [fakeTmdb.episode(4, name="Making Of")]}
    unmatched = await media_status.recordEpisodeFiles(
        conn,
        media_types.episodeRow("show"),
        showId,
        [(0, 4, "/library/Specials/S00E04.mkv", 500, "1080p")],
    )

    assert unmatched == []
    special = (await episodes(pool, showId))[(0, 4)]
    assert (special["title"], special["has_file"], special["file_path"]) == (
        "Making Of",
        True,
        "/library/Specials/S00E04.mkv",
    )
    assert (await episodes(pool, showId))[(1, 1)]["has_file"] is False


async def test_a_file_tmdb_does_not_list_stays_unmatched_after_one_sync(pool, conn, fakeTmdb, makeShow):
    seasonsOf(fakeTmdb, {1: 1})
    showId = await makeShow()
    await show_sync.syncShow(conn, showId)
    before = fakeTmdb.requests

    unmatched = await media_status.recordEpisodeFiles(
        conn,
        media_types.episodeRow("show"),
        showId,
        [(1, 9, "/library/x.mkv", 1, None), (1, 10, "/library/y.mkv", 1, None)],
    )
    assert unmatched == [(1, 9), (1, 10)]
    # The show was synced moments ago, so the missing rows do not reach TMDB again.
    assert fakeTmdb.requests == before


async def test_library_import_keeps_season_zero(pool, conn, fakeTmdb, makeShow):
    from app.api.v1.endpoints import library_import

    seasonsOf(fakeTmdb, {1: 1}, specials=2)
    showId = await makeShow()
    await show_sync.syncShow(conn, showId)

    await library_import._recordEpisodeFile(
        conn, "show", showId, {"season": 0, "episode": 2, "file_size": 10}, "/library/S00E02.mkv", None
    )
    rows = await episodes(pool, showId)
    assert rows[(0, 2)]["file_path"] == "/library/S00E02.mkv"
    assert rows[(1, 1)]["file_path"] is None


async def test_the_season_list_syncs_a_never_synced_show_once_and_episode_reads_never_sync(
    pool, fakeTmdb, makeShow, apiClient
):
    seasonsOf(fakeTmdb, {1: 2}, specials=1)
    showId = await makeShow()

    first = await apiClient.get(f"/shows/{showId}/seasons")
    assert first.status_code == 200, first.text
    assert [s["season_number"] for s in first.json()["seasons"]] == [0, 1]
    requests = fakeTmdb.requests

    again = await apiClient.get(f"/shows/{showId}/seasons")
    specials = await apiClient.get(f"/shows/{showId}/seasons/0/episodes")
    assert again.status_code == 200 and specials.status_code == 200
    assert [e["episode_number"] for e in specials.json()["episodes"]] == [1]
    assert fakeTmdb.requests == requests


async def test_an_unmonitored_episode_is_not_downloaded_from_rss(pool, conn, fakeTmdb, makeShow):
    seasonsOf(fakeTmdb, {1: 2})
    showId = await makeShow()
    await show_sync.syncShow(conn, showId)
    await pool.execute("UPDATE episodes SET monitored = FALSE WHERE show_id = $1 AND episode_number = 2", showId)
    assert await rss_monitor._episodeDownloadMode(conn, None, "show", showId, None, 1, 1) == "auto"
    assert await rss_monitor._episodeDownloadMode(conn, None, "show", showId, None, 1, 2) is None


async def test_the_sync_job_visits_never_synced_and_stale_continuing_shows(pool, conn, fakeTmdb, makeShow):
    seasonsOf(fakeTmdb, {1: 1})
    neverSynced = await makeShow(tmdbId=TMDB_ID)
    staleEnded = await makeShow(tmdbId=TMDB_ID + 1)
    staleContinuing = await makeShow(tmdbId=TMDB_ID + 2)
    fresh = await makeShow(tmdbId=TMDB_ID + 3)
    await pool.execute(
        "UPDATE shows SET episodes_synced_at = NOW() - INTERVAL '3 days', metadata_status = 'Ended' WHERE id = $1",
        staleEnded,
    )
    await pool.execute(
        "UPDATE shows SET episodes_synced_at = NOW() - INTERVAL '3 days', metadata_status = 'Returning Series' "
        "WHERE id = $1",
        staleContinuing,
    )
    await pool.execute(
        "UPDATE shows SET episodes_synced_at = NOW(), metadata_status = 'Returning Series' WHERE id = $1", fresh
    )

    candidates = [itemId for table, itemId in await show_sync_task.syncCandidates(conn, 500) if table == "shows"]
    assert neverSynced in candidates and staleContinuing in candidates
    assert staleEnded not in candidates and fresh not in candidates
    assert candidates.index(neverSynced) < candidates.index(staleContinuing)


@pytest.fixture
async def makeAnime(pool):
    created = []

    async def make():
        animeId = await pool.fetchval(
            "INSERT INTO anime (title, anilist_id, monitored, episode_monitoring, status, has_file) "
            "VALUES ('Sync Anime', $1, TRUE, 'all', 'wanted', FALSE) RETURNING id",
            ANILIST_ID,
        )
        created.append(animeId)
        return animeId

    yield make
    await pool.execute("DELETE FROM anime_episodes WHERE anime_id = ANY($1)", created)
    await pool.execute("DELETE FROM anime WHERE id = ANY($1)", created)


@pytest.mark.parametrize(
    "episodeMonitoring, animeMonitored, expected",
    [
        ("all", True, {1: True, 2: True, 3: True}),
        ("none", True, {1: False, 2: False, 3: False}),
        ("future", True, {1: False, 2: True, 3: True}),
        ("existing", True, {1: True, 2: False, 3: False}),
        ("all", False, {1: False, 2: False, 3: False}),
    ],
)
async def test_an_anime_monitoring_choice_applies_to_the_episodes_it_already_has(
    pool, conn, makeAnime, episodeMonitoring, animeMonitored, expected
):
    animeId = await makeAnime()
    await pool.execute(
        "UPDATE anime SET monitored = $2, episode_monitoring = $3 WHERE id = $1",
        animeId,
        animeMonitored,
        episodeMonitoring,
    )
    for number, airDate in {1: date(2024, 5, 31), 2: date(2024, 6, 1), 3: None}.items():
        await pool.execute(
            "INSERT INTO anime_episodes (anime_id, episode_number, air_date, monitored, has_file) "
            "VALUES ($1, $2, $3, $4, FALSE)",
            animeId,
            number,
            airDate,
            not expected[number],
        )

    await anime_sync.applyEpisodeMonitoring(conn, animeId, date(2024, 6, 1))

    rows = await pool.fetch("SELECT episode_number, monitored FROM anime_episodes WHERE anime_id = $1", animeId)
    assert dict(rows) == expected


async def test_anime_sync_writes_a_row_per_episode_and_keeps_files(pool, conn, monkeypatch, makeAnime):
    schedule = {"episodes": None, "status": "RELEASING", "nextEpisode": 4, "airDates": {1: date(2026, 1, 1)}}

    async def getSchedule(anilistId):
        return schedule

    monkeypatch.setattr(anilist_service, "getEpisodeSchedule", getSchedule)
    animeId = await makeAnime()
    await anime_sync.syncAnime(conn, animeId)
    rows = await pool.fetch("SELECT * FROM anime_episodes WHERE anime_id = $1 ORDER BY episode_number", animeId)
    assert [row["episode_number"] for row in rows] == [1, 2, 3, 4]
    assert rows[0]["air_date"] == date(2026, 1, 1)
    assert all(row["monitored"] for row in rows)

    await pool.execute(
        "UPDATE anime_episodes SET has_file = TRUE, file_path = '/library/e04.mkv' WHERE anime_id = $1 AND episode_number = 4",
        animeId,
    )
    schedule.update({"episodes": 2, "status": "FINISHED", "nextEpisode": None})
    await anime_sync.syncAnime(conn, animeId)
    rows = await pool.fetch(
        "SELECT episode_number, file_path FROM anime_episodes WHERE anime_id = $1 ORDER BY 1", animeId
    )
    assert [(row["episode_number"], row["file_path"]) for row in rows] == [
        (1, None),
        (2, None),
        (4, "/library/e04.mkv"),
    ]
    assert await pool.fetchval("SELECT metadata_status FROM anime WHERE id = $1", animeId) == "FINISHED"


def rebels(fake):
    """Star Wars Rebels as TMDB numbers it, with Spark of Rebellion as a special."""
    fake.seasons = {
        0: {"name": "Specials", "episodes": [fake.episode(1, name="Spark of Rebellion", airDate="2014-10-03")]},
        1: {
            "name": "Season 1",
            "episodes": [
                fake.episode(1, name="Droids in Distress", airDate="2014-10-13"),
                fake.episode(2, name="Fighter Flight", airDate="2014-10-20"),
            ],
        },
    }


async def test_rebels_keeps_tmdb_numbering_and_exact_special_titles(pool, conn, fakeTmdb, makeShow):
    rebels(fakeTmdb)
    showId = await makeShow()
    await show_sync.syncShow(conn, showId)
    await show_sync.syncShow(conn, showId)

    rows = await episodes(pool, showId)
    assert rows[(0, 1)]["title"] == "Spark of Rebellion"
    assert rows[(1, 1)]["title"] == "Droids in Distress"
    assert sorted(rows) == [(0, 1), (1, 1), (1, 2)]


@pytest.mark.parametrize(
    "fileName, expected",
    [
        ("Star.Wars.Rebels.S01E01.Spark.of.Rebellion.1080p.WEB.mkv", (0, 1, None)),
        ("Star Wars Rebels - S01E01 - Spark of Rebellion Part 1.mkv", (0, 1, 1)),
        ("Star.Wars.Rebels.S01E01.Spark.Of.Rebelion.pt2.720p.mkv", (0, 1, 2)),
        ("Star.Wars.Rebels.S01E01.Droids.in.Distress.1080p.mkv", (1, 1, None)),
        ("Star.Wars.Rebels.S01E01.1080p.mkv", (1, 1, None)),
        ("Star.Wars.Rebels.S01E02.Fighter.Flight.mkv", (1, 2, None)),
    ],
)
async def test_rebels_files_named_s01e01_land_by_title(pool, conn, fakeTmdb, makeShow, fileName, expected):
    rebels(fakeTmdb)
    showId = await makeShow()
    await show_sync.syncShow(conn, showId)
    placement = await episode_matching.placeFile(conn, showId, fileName)
    assert (placement.season, placement.episodes[0], placement.part) == expected


async def test_rebels_two_part_special_keeps_both_parts_on_one_special(pool, conn, fakeTmdb, makeShow):
    rebels(fakeTmdb)
    showId = await makeShow()
    await show_sync.syncShow(conn, showId)
    folder = "/library/Star Wars Rebels/Season 00"
    partOne = episode_matching.withPart(f"{folder}/Star Wars Rebels - S00E01.mkv", 1)
    partTwo = episode_matching.withPart(f"{folder}/Star Wars Rebels - S00E01.mkv", 2)
    assert partOne.endswith("S00E01 - pt1.mkv") and partTwo.endswith("S00E01 - pt2.mkv")

    table = media_types.episodeRow("show")
    assert (
        await media_status.recordEpisodeFiles(
            conn, table, showId, [(0, 1, partTwo, 2, None), (0, 1, partOne, 1, None)]
        )
        == []
    )
    # A later import of the second part alone never replaces the first.
    await media_status.recordEpisodeFiles(conn, table, showId, [(0, 1, partTwo, 2, None)])

    rows = await episodes(pool, showId)
    assert rows[(0, 1)]["file_path"] == partOne
    assert rows[(1, 1)]["has_file"] is False
    assert len([key for key in rows if key[0] == 0]) == 1


async def test_a_multi_episode_file_plays_and_counts_as_watched_for_both(
    pool, conn, fakeTmdb, makeShow, tmp_path, adminUser
):
    from app.services import media_files, watch_progress

    seasonsOf(fakeTmdb, {4: 16})
    showId = await makeShow()
    await show_sync.syncShow(conn, showId)
    path = tmp_path / "Rebels - S04E15.mkv"
    path.write_bytes(b"x")
    await media_status.recordEpisodeFiles(
        conn, media_types.episodeRow("show"), showId, [(4, 15, str(path), 1, None), (4, 16, str(path), 1, None)]
    )
    rows = await episodes(pool, showId)
    first, second = rows[(4, 15)]["id"], rows[(4, 16)]["id"]

    target = await media_files._playableTarget(conn, "episode", second)
    assert target[2] == [str(path)]

    profileId = await pool.fetchval(
        "INSERT INTO viewer_profiles (user_id, name) VALUES ($1, 'Shared File Viewer') RETURNING id", adminUser.id
    )
    try:
        await watch_progress.setWatched(conn, profileId, "episode", first, True)
        watched = await pool.fetchval(
            "SELECT watched FROM watch_progress WHERE profile_id = $1 AND media_type = 'episode' AND media_id = $2",
            profileId,
            second,
        )
        assert watched is True
    finally:
        await pool.execute(
            "DELETE FROM watch_progress WHERE profile_id = $1 AND media_type = 'episode' AND media_id = ANY($2)",
            profileId,
            [first, second],
        )
        await pool.execute("DELETE FROM viewer_profiles WHERE id = $1", profileId)
