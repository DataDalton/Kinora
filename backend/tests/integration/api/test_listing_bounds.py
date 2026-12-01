"""List endpoints refuse offsets past the shared bound, and their search terms match LIKE wildcards literally."""

import pytest

from app.db.listing import MAX_OFFSET
from tests.integration.apiSupport import insertMovie, systemAdminClient  # noqa: F401


@pytest.mark.parametrize(
    "path, offsetParam",
    [
        ("/history/", "skip"),
        ("/blocklist/", "skip"),
        ("/notifications", "offset"),
        ("/admin/database/tables/movies", "offset"),
    ],
)
async def test_an_offset_past_the_bound_is_refused(systemAdminClient, path, offsetParam):
    response = await systemAdminClient.get(path, params={offsetParam: MAX_OFFSET + 1})
    assert response.status_code == 422
    assert (await systemAdminClient.get(path, params={offsetParam: MAX_OFFSET})).status_code == 200


async def test_library_search_matches_wildcards_literally(systemAdminClient, pool):
    plainId = await insertMovie(pool, "Wildcard Plain Movie", 818001)
    percentId = await insertMovie(pool, "Wildcard 100% Movie", 818002)
    try:
        percentMatches = (await systemAdminClient.get("/library-search/", params={"query": "%"})).json()
        assert plainId not in {row["id"] for row in percentMatches if row["media_type"] == "movie"}
        assert percentId in {row["id"] for row in percentMatches if row["media_type"] == "movie"}
    finally:
        await pool.execute("DELETE FROM movies WHERE id = ANY($1)", [plainId, percentId])


async def test_blocklist_search_matches_wildcards_literally(systemAdminClient, pool):
    ids = [
        await pool.fetchval(
            "INSERT INTO blocklist (media_type, media_id, release_title) VALUES ('movie', 818003, $1) RETURNING id",
            title,
        )
        for title in ("Wildcard_Release", "WildcardXRelease")
    ]
    try:
        found = (await systemAdminClient.get("/blocklist/", params={"search": "Wildcard_Release"})).json()
        assert [entry["release_title"] for entry in found] == ["Wildcard_Release"]
    finally:
        await pool.execute("DELETE FROM blocklist WHERE id = ANY($1)", ids)


async def test_source_search_matches_wildcards_literally(systemAdminClient, pool):
    ids = [
        await pool.fetchval(
            "INSERT INTO download_history (torrent_hash, media_type, media_id, torrent_title, indexer, status, "
            "magnet_link) VALUES ($1, 'movie', 818004, $2, 'YTS', 'completed', 'magnet:?xt=urn:btih:x') RETURNING id",
            infoHash,
            title,
        )
        for infoHash, title in (("d" * 40, "Wildcard_Source"), ("e" * 40, "WildcardXSource"))
    ]
    try:
        found = (await systemAdminClient.get("/downloads/sources", params={"search": "Wildcard_Source"})).json()
        assert [row["torrent_title"] for row in found] == ["Wildcard_Source"]
    finally:
        await pool.execute("DELETE FROM download_history WHERE id = ANY($1)", ids)


async def test_library_search_covers_only_libraries_the_user_may_view(adminUser, pool):
    from tests.integration.api.librarySupport import clientWith

    movieId = await insertMovie(pool, "Scoped Search Movie", 818010)
    albumId = await pool.fetchval(
        "INSERT INTO albums (title, monitored, status, has_file) VALUES ('Scoped Search Album', TRUE, 'wanted', FALSE) RETURNING id"
    )
    try:
        async with clientWith(adminUser, ["music.view"]) as client:
            found = (await client.get("/library-search/", params={"query": "Scoped Search"})).json()
            assert {row["media_type"] for row in found} == {"album"}
        async with clientWith(adminUser, []) as client:
            assert (await client.get("/library-search/", params={"query": "Scoped Search"})).json() == []
    finally:
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)
        await pool.execute("DELETE FROM albums WHERE id = $1", albumId)


async def test_admin_table_search_matches_wildcards_literally(systemAdminClient, pool):
    plainId = await insertMovie(pool, "AdminWildcardXMovie", 818011)
    underscoreId = await insertMovie(pool, "AdminWildcard_Movie", 818012)
    try:
        response = await systemAdminClient.get(
            "/admin/database/tables/movies", params={"search": "AdminWildcard_Movie"}
        )
        assert response.status_code == 200
        body = response.json()
        rows = body.get("rows", body) if isinstance(body, dict) else body
        titles = {row.get("title") for row in rows if isinstance(row, dict)}
        assert "AdminWildcard_Movie" in titles and "AdminWildcardXMovie" not in titles
    finally:
        await pool.execute("DELETE FROM movies WHERE id = ANY($1)", [plainId, underscoreId])
