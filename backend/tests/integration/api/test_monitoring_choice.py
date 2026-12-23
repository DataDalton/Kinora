"""What each monitoring choice counts as missing, and which files the scheduled upgrade search replaces."""

from datetime import date, timedelta

import pytest

from app.services import monitoring_choice
from app.tasks import upgrade_search
from app.services.automation import search_engine as engineModule
from tests.integration.api.librarySupport import insertRow
from tests.integration.api.test_series_search import searches, show  # noqa: F401
from tests.integration.apiSupport import systemAdminClient  # noqa: F401

COLLECTION = 9930777
AIRED = date.today() - timedelta(days=400)
UPCOMING = date.today() + timedelta(days=30)


@pytest.mark.parametrize("choice, missing", [("all", 5), ("existing", 4), ("future", 0), ("none", 0)])
async def test_a_choice_counts_the_released_episodes_it_would_download(systemAdminClient, pool, show, choice, missing):
    # A missing special, which only Everything takes, and a season 1 episode that has a file.
    await insertRow(
        pool, "episodes", show_id=show.id, season_number=0, episode_number=1, air_date=AIRED, has_file=False,
        monitored=False,
    )  # fmt: skip
    await pool.execute("UPDATE shows SET monitored = FALSE WHERE id = $1", show.id)
    counted = await systemAdminClient.get(f"/shows/{show.id}/monitoring/missing", params={"choice": choice})
    assert counted.status_code == 200, counted.text
    assert counted.json() == {"missing": missing}


async def test_episodes_with_a_file_and_those_already_searched_for_are_not_counted(pool, show):
    await pool.execute("UPDATE episodes SET has_file = TRUE WHERE id = $1", show.episodes[(1, 1)])
    assert await monitoring_choice.missingCount(pool, "show", show.id, "all") == 0, "the show is monitored already"
    await pool.execute("UPDATE episodes SET monitored = FALSE WHERE show_id = $1", show.id)
    assert await monitoring_choice.missingCount(pool, "show", show.id, "all") == 3


async def test_an_anime_counts_the_episodes_that_aired_without_a_known_date(systemAdminClient, pool):
    animeId = await insertRow(
        pool,
        "anime",
        title="Counted Anime",
        status="wanted",
        has_file=False,
        monitored=False,
        metadata_status="FINISHED",
    )
    try:
        for number in (1, 2):
            await insertRow(
                pool, "anime_episodes", anime_id=animeId, episode_number=number, has_file=False, monitored=False
            )
        for choice, missing in (("all", 2), ("existing", 2), ("future", 0)):
            counted = await systemAdminClient.get(f"/anime/{animeId}/monitoring/missing", params={"choice": choice})
            assert counted.json() == {"missing": missing}, choice
    finally:
        await pool.execute("DELETE FROM anime_episodes WHERE anime_id = $1", animeId)
        await pool.execute("DELETE FROM anime WHERE id = $1", animeId)


async def test_a_movie_series_counts_its_released_movies_without_a_file(systemAdminClient, pool):
    rows = ((AIRED, True), (AIRED, False), (UPCOMING, False), (None, False))
    try:
        for released, hasFile in rows:
            await insertRow(
                pool, "movies", title="Counted Movie", status="wanted", monitored=False, has_file=hasFile,
                release_date=released, collection_id=COLLECTION, collection_name="Counted Collection",
            )  # fmt: skip
        for choice, missing in (("all", 1), ("existing", 1), ("future", 0)):
            counted = await systemAdminClient.get(
                f"/movies/series/{COLLECTION}/monitoring/missing", params={"choice": choice}
            )
            assert counted.json() == {"missing": missing}, choice
    finally:
        await pool.execute("DELETE FROM movies WHERE collection_id = $1", COLLECTION)


# monitored, the item's own upgrade setting, the profile's setting, and whether it is upgraded.
UPGRADE_CASES = [
    (True, None, True, True),
    (True, None, False, False),
    (True, False, True, False),
    (False, None, True, False),
    (False, True, False, True),
    (False, False, True, False),
]


@pytest.mark.parametrize("monitored, own, byProfile, upgraded", UPGRADE_CASES)
async def test_a_movie_or_episode_is_upgraded_by_its_own_setting_before_its_profile(
    pool, show, searches, monitored, own, byProfile, upgraded
):
    await pool.execute("UPDATE media_profiles SET upgrade_allowed = $2 WHERE id = $1", show.profileId, byProfile)
    await pool.execute("UPDATE shows SET monitored = $2, upgrade_allowed = $3 WHERE id = $1", show.id, monitored, own)
    await pool.execute(
        "UPDATE episodes SET has_file = TRUE, quality_detected = '720p', monitored = $2 WHERE id = $1",
        show.episodes[(1, 1)],
        monitored,
    )
    movieId = await insertRow(
        pool, "movies", title="Upgraded Movie", status="downloaded", monitored=monitored, has_file=True,
        upgrade_allowed=own, quality_detected="720p", release_date=date(2020, 1, 1), media_profile_id=show.profileId,
    )  # fmt: skip
    try:
        await upgrade_search._searchDueItems(pool, "movie")
        await upgrade_search._searchEpisodeUpgrades(pool, "show")
        assert ("Upgraded Movie 2020" in searches.queries) is upgraded
        assert ("Wanted Show S01E01" in searches.queries) is upgraded
    finally:
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


@pytest.mark.parametrize(
    "ofArtist, ofAlbum, upgraded", [(True, None, True), (True, False, False), (None, None, False)]
)
async def test_an_album_without_its_own_upgrade_setting_goes_by_its_artist(
    pool, show, monkeypatch, ofArtist, ofAlbum, upgraded
):
    queries = []

    async def fakeSearch(self, query, profile, **kwargs):
        queries.append(query)

    monkeypatch.setattr(engineModule.SearchEngine, "search_music_and_download", fakeSearch)
    artistId = await insertRow(
        pool, "artists", name="Upgraded Artist", monitored=False, has_files=True, upgrade_allowed=ofArtist
    )
    albumId = await insertRow(
        pool, "albums", title="Upgraded Album", artist_id=artistId, status="downloaded", monitored=False,
        has_file=True, quality_detected="mp3-320", upgrade_allowed=ofAlbum, media_profile_id=show.profileId,
    )  # fmt: skip
    try:
        await upgrade_search._searchDueItems(pool, "album")
        assert ("Upgraded Artist Upgraded Album" in queries) is upgraded
    finally:
        await pool.execute("DELETE FROM albums WHERE id = $1", albumId)
        await pool.execute("DELETE FROM artists WHERE id = $1", artistId)


async def test_music_goes_back_to_the_profile_setting(systemAdminClient, pool):
    artistId = await insertRow(pool, "artists", name="Reset Artist", monitored=True, has_files=False)
    try:
        for value in (True, None):
            saved = await systemAdminClient.put(
                f"/music/artists/{artistId}/monitoring", json={"upgradeAllowed": value}
            )
            assert saved.status_code == 200, saved.text
            row = await pool.fetchrow("SELECT monitored, upgrade_allowed FROM artists WHERE id = $1", artistId)
            assert (row["monitored"], row["upgrade_allowed"]) == (True, value)
    finally:
        await pool.execute("DELETE FROM artists WHERE id = $1", artistId)
