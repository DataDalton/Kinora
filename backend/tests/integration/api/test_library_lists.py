"""Quick search order, lists by date added, the ids behind select all, and the finished flag of setup."""

from datetime import datetime, timedelta

import pytest

from tests.integration.api.librarySupport import clientWith, insertRow
from tests.integration.apiSupport import systemAdminClient  # noqa: F401

NOW = datetime(2026, 1, 10)


async def _search(client, query, **params):
    return (await client.get("/library-search/", params={"query": query, **params})).json()


@pytest.fixture
async def rows(pool):
    """Adds library rows and removes them again. Calling it returns the new row's id."""
    added = []

    async def add(table: str, **fields):
        values = {"monitored": True, **fields}
        if table != "artists":
            values.setdefault("status", "wanted")
        if table != "shows":
            values.setdefault("has_files" if table == "artists" else "has_file", False)
        rowId = await insertRow(pool, table, **values)
        added.append((table, rowId))
        return rowId

    yield add
    for table, rowId in reversed(added):
        await pool.execute(f"DELETE FROM {table} WHERE id = $1", rowId)


async def test_quick_search_puts_the_closest_title_first(systemAdminClient, rows):
    for title in ("Before Qzorvex", "Unqzorvexed", "Qzorvex Rising", "The Qzorvex"):
        await rows("movies", title=title)
    found = await _search(systemAdminClient, " qzorvex ", limit=10)
    # The leading article does not count, so "The Qzorvex" is the whole title.
    assert [row["title"] for row in found] == ["The Qzorvex", "Qzorvex Rising", "Before Qzorvex", "Unqzorvexed"]


async def test_quick_search_gives_every_library_a_turn(systemAdminClient, rows):
    for number in range(8):
        await rows("movies", title=f"Vrindel Part {number}")
    await rows("shows", title="Vrindel Files", first_air_date=datetime(2019, 3, 1))
    await rows("artists", name="Vrindel Quartet")
    await rows("albums", title="Vrindel Nights", artist_name="Somebody")
    found = await _search(systemAdminClient, "vrindel", limit=5)
    assert {row["media_type"] for row in found} == {"movie", "show", "artist", "album"}
    details = {row["media_type"]: row["detail"] for row in found}
    assert details["show"] == "2019" and details["album"] == "Somebody" and details["artist"] is None


@pytest.mark.parametrize("path, table, key", [("/shows/", "shows", "shows"), ("/anime/", "anime", "anime")])
async def test_a_list_sorted_by_date_added_starts_with_the_newest(systemAdminClient, rows, path, table, key):
    oldId = await rows(table, title="Aardvark Sorting", created_at=NOW)
    newId = await rows(table, title="Zebra Sorting", created_at=NOW + timedelta(days=1))

    async def order(**params):
        body = (await systemAdminClient.get(path, params={"search": "Sorting", **params})).json()
        return [row["id"] for row in body[key]]

    assert await order() == [oldId, newId]
    assert await order(sort="added") == [newId, oldId]
    assert (await systemAdminClient.get(path, params={"sort": "size"})).status_code == 422


@pytest.mark.parametrize(
    "path, table, mediaType",
    [("/movies", "movies", "movie"), ("/shows", "shows", "show"), ("/anime", "anime", "anime")],
)
async def test_ids_cover_every_page_and_follow_the_filters(systemAdminClient, pool, rows, path, table, mediaType):
    ids = [await rows(table, title=f"Selectable {n}", genres=["Noir"] if n < 2 else ["Heist"]) for n in range(25)]
    await rows(table, title="Unrelated")
    tagId = await pool.fetchval("INSERT INTO tags (name) VALUES ('select-tag') RETURNING id")
    try:
        await pool.execute(
            "INSERT INTO media_tags (media_type, media_id, tag_id) VALUES ($1, $2, $3)", mediaType, ids[5], tagId
        )

        async def matching(**params):
            response = await systemAdminClient.get(f"{path}/ids", params={"search": "Selectable", **params})
            assert response.status_code == 200, response.text
            return sorted(response.json()["ids"])

        assert await matching() == sorted(ids)
        assert await matching(genre="Noir") == sorted(ids[:2])
        assert await matching(status="downloaded") == []
        tags = (await systemAdminClient.get(f"{path}/ids", params={"search": "Selectable"})).json()["tags"]
        assert [(tag["name"], tag["ids"]) for tag in tags] == [("select-tag", [ids[5]])]
    finally:
        await pool.execute("DELETE FROM media_tags WHERE tag_id = $1", tagId)
        await pool.execute("DELETE FROM tags WHERE id = $1", tagId)


async def test_anime_ids_hold_one_entry_per_series_like_the_grouped_list(systemAdminClient, rows):
    first = await rows("anime", title="Seasonal One", season_order=1)
    second = await rows("anime", title="Seasonal Two", season_order=2)
    grouped = (await systemAdminClient.get("/anime/ids", params={"search": "Seasonal"})).json()["ids"]
    single = (await systemAdminClient.get("/anime/ids", params={"search": "Seasonal", "grouped": False})).json()["ids"]
    assert grouped == [first] and sorted(single) == sorted([first, second])


async def test_grouped_movies_also_report_how_many_movies_match(systemAdminClient, rows):
    for number in range(3):
        await rows("movies", title=f"Grouped Total {number}", collection_id=998877)
    body = (
        await systemAdminClient.get("/movies/", params={"search": "Grouped Total", "group_collections": True})
    ).json()
    assert body["total"] == 1 and body["movie_total"] == 3


async def test_ids_need_the_view_permission(adminUser):
    async with clientWith(adminUser, ["music.view"]) as client:
        for path in ("/movies/ids", "/shows/ids", "/anime/ids"):
            assert (await client.get(path)).status_code == 403


async def test_setup_reports_whether_it_was_finished(systemAdminClient, pool):
    before = await pool.fetchrow("SELECT value FROM app_settings WHERE key = 'setup_complete'")
    assert before is None
    assert (await systemAdminClient.get("/setup/status")).json()["is_finished"] is False
    await pool.execute(
        "INSERT INTO app_settings (key, value, value_type, is_encrypted, category) "
        "VALUES ('setup_complete', 'true', 'boolean', FALSE, 'internal')"
    )
    try:
        assert (await systemAdminClient.get("/setup/status")).json()["is_finished"] is True
    finally:
        await pool.execute("DELETE FROM app_settings WHERE key = 'setup_complete'")
