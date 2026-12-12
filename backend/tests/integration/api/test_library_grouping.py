"""Movie pages that keep a collection whole, and season rows that carry their own file counts."""

import pytest

from tests.integration.apiSupport import systemAdminClient  # noqa: F401

TOKEN = "Grpzq"


@pytest.fixture
async def groupedMovies(pool):
    rows = [
        (f"{TOKEN} Pirates One", 9001, f"{TOKEN} Pirates Collection", 1),
        (f"{TOKEN} Loner A", None, None, 2),
        (f"{TOKEN} Loner B", None, None, 3),
        (f"{TOKEN} Pirates Two", 9001, f"{TOKEN} Pirates Collection", 4),
        (f"{TOKEN} Loner C", None, None, 5),
    ]
    for title, collectionId, collectionName, age in rows:
        await pool.execute(
            "INSERT INTO movies (title, status, monitored, has_file, collection_id, collection_name, created_at) "
            "VALUES ($1, 'wanted', FALSE, FALSE, $2, $3, NOW() - make_interval(mins => $4))",
            title,
            collectionId,
            collectionName,
            age,
        )
    yield
    await pool.execute("DELETE FROM movies WHERE title LIKE $1", f"{TOKEN}%")


async def test_a_grouped_page_never_splits_a_collection(systemAdminClient, groupedMovies):
    pages = []
    for page in (1, 2):
        response = await systemAdminClient.get(
            "/movies/", params={"search": TOKEN, "limit": 2, "page": page, "group_collections": True}
        )
        assert response.status_code == 200, response.text
        body = response.json()
        # Four groups in all, the collection and three movies outside any.
        assert body["total"] == 4
        pages.append([movie["title"].removeprefix(f"{TOKEN} ") for movie in body["movies"]])
    assert pages == [["Pirates One", "Pirates Two", "Loner A"], ["Loner B", "Loner C"]]

    plain = await systemAdminClient.get("/movies/", params={"search": TOKEN, "limit": 2})
    assert plain.json()["total"] == 5 and len(plain.json()["movies"]) == 2


async def test_seasons_carry_their_file_counts(systemAdminClient, pool):
    showId = await pool.fetchval(
        "INSERT INTO shows (title, status, monitored, episodes_synced_at) VALUES ($1, 'completed', FALSE, NOW()) RETURNING id",
        f"{TOKEN} Show",
    )
    try:
        seasonId = await pool.fetchval(
            "INSERT INTO seasons (show_id, season_number, episode_count, monitored) VALUES ($1, 1, 3, FALSE) RETURNING id",
            showId,
        )
        for number, hasFile in ((1, True), (2, True), (3, False)):
            await pool.execute(
                "INSERT INTO episodes (show_id, season_id, season_number, episode_number, monitored, has_file) "
                "VALUES ($1, $2, 1, $3, FALSE, $4)",
                showId,
                seasonId,
                number,
                hasFile,
            )
        response = await systemAdminClient.get(f"/shows/{showId}/seasons")
        assert response.status_code == 200, response.text
        (season,) = response.json()["seasons"]
        assert (season["episodes_total"], season["episodes_with_file"]) == (3, 2)
    finally:
        await pool.execute("DELETE FROM shows WHERE id = $1", showId)
