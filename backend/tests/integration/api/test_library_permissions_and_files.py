"""Library write routes check permissions, file routes stay inside root folders, and list paging is validated."""

import os

import pytest

from tests.integration.api.librarySupport import (  # noqa: F401
    adminInGroup,
    clientWith,
    insertRow,
    rootFolders,
    viewerClient,
    writeFile,
)
from tests.integration.apiSupport import systemAdminClient  # noqa: F401


@pytest.mark.parametrize(
    "method, path, body",
    [
        ("post", "/music/artists", {"name": "Refused"}),
        ("delete", "/music/artists/1/delete?delete_files=true", None),
        ("delete", "/music/albums/1/delete?delete_files=true", None),
        ("delete", "/music/tracks/1/delete?delete_files=true", None),
        ("post", "/music/albums/1/search-download", None),
        ("post", "/music/artists/1/refresh-metadata", None),
        ("post", "/bulk/movie/delete", {"ids": [1], "delete_files": True}),
        ("post", "/bulk/album/monitor", {"ids": [1], "monitored": False}),
        (
            "post",
            "/bulk/rename-all",
            {
                "entries": [
                    {
                        "mediaType": "movie",
                        "itemId": 1,
                        "itemTitle": "x",
                        "oldPath": "/a",
                        "newPath": "/b",
                        "status": "change",
                    }
                ]
            },
        ),
        ("post", "/library-import/scan", {"directory_path": "/", "media_type": "movie"}),
        (
            "post",
            "/history/",
            {"media_type": "movie", "media_id": 1, "torrent_hash": "a" * 40, "torrent_title": "x", "indexer": "x"},
        ),
        ("delete", "/history/1", None),
        ("delete", "/history/media/movie/1", None),
        ("delete", "/history/", None),
        ("post", "/tags/", {"name": "refused"}),
        ("post", "/tags/media/movie/1", {"tag_ids": []}),
        ("post", "/anime/1/rescan", None),
        ("put", "/anime/1/episodes/1?monitored=false", None),
    ],
)
async def test_a_viewer_is_refused_every_library_write(viewerClient, method, path, body):
    kwargs = {"json": body} if body is not None else {}
    if method == "delete" and body is not None:
        response = await viewerClient.request("DELETE", path, **kwargs)
    else:
        response = await getattr(viewerClient, method)(path, **kwargs)
    assert response.status_code == 403, response.text


async def test_a_music_manager_without_download_permission_is_refused_search_download(adminUser):
    async with clientWith(adminUser, ["music.view"]) as client:
        assert (await client.post("/music/tracks/1/search-download")).status_code == 403
        assert (await client.get("/music/artists")).status_code == 200


async def test_a_viewer_reads_the_music_library(viewerClient):
    for path in ("/music/artists", "/music/albums", "/music/tracks"):
        assert (await viewerClient.get(path)).status_code == 200


@pytest.mark.parametrize(
    "path",
    [
        "/anime/?page=0",
        "/anime/?limit=0",
        "/anime/?limit=1000",
        "/shows/?page=0",
        "/shows/?limit=1000",
        "/music/artists?page=0",
        "/music/albums?limit=0",
        "/music/tracks?limit=1000",
        "/movies/?page=1000000000000000000",
        "/movies/?skip=1000000000000000000",
        "/shows/?page=1000000000000000000",
        "/anime/?page=1000000000000000000",
        "/music/artists?page=1000000000000000000",
        "/music/albums?page=1000000000000000000",
        "/music/tracks?page=1000000000000000000",
        "/music/search/artists?query=a&limit=100000",
        "/music/search/albums?query=a&limit=0",
        "/music/search/tracks?query=a&limit=100000",
    ],
)
async def test_out_of_range_paging_is_a_validation_error(systemAdminClient, path):
    assert (await systemAdminClient.get(path)).status_code == 422


async def test_the_anime_list_reports_its_total_and_matches_search(systemAdminClient, pool):
    ids = [
        await insertRow(pool, "anime", title=f"Paging Anime {n}", status="wanted", monitored=True, has_file=False)
        for n in range(3)
    ]
    try:
        first = (await systemAdminClient.get("/anime/", params={"limit": 2, "page": 1})).json()
        assert first["total"] == 3
        assert len(first["anime"]) == 2
        found = (await systemAdminClient.get("/anime/", params={"search": "anime 1"})).json()
        assert found["total"] == 1
        assert found["anime"][0]["title"] == "Paging Anime 1"
    finally:
        await pool.execute("DELETE FROM anime WHERE id = ANY($1)", ids)


async def test_the_movie_and_show_lists_match_search_in_their_total(systemAdminClient, pool):
    movieIds = [
        await insertRow(pool, "movies", title=title, status="wanted", monitored=True, has_file=False)
        for title in ("Search Alpha", "Search Beta")
    ]
    showIds = [
        await insertRow(pool, "shows", title=title, status="wanted", monitored=True)
        for title in ("Show Alpha", "Show Beta")
    ]
    try:
        movies = (await systemAdminClient.get("/movies/", params={"search": "alpha"})).json()
        assert movies["total"] == 1 and movies["movies"][0]["title"] == "Search Alpha"
        shows = (await systemAdminClient.get("/shows/", params={"search": "BETA"})).json()
        assert shows["total"] == 1 and shows["shows"][0]["title"] == "Show Beta"
    finally:
        await pool.execute("DELETE FROM movies WHERE id = ANY($1)", movieIds)
        await pool.execute("DELETE FROM shows WHERE id = ANY($1)", showIds)


async def test_title_search_matches_wildcards_literally(systemAdminClient, pool):
    created = {
        "movies": [
            await insertRow(pool, "movies", title=title, status="wanted", monitored=True, has_file=False)
            for title in ("Wild 100% Movie", "Wild 1000 Movie")
        ],
        "shows": [
            await insertRow(pool, "shows", title=title, status="wanted", monitored=True)
            for title in ("Wild_Show", "WildXShow")
        ],
        "anime": [
            await insertRow(pool, "anime", title=title, status="wanted", monitored=True, has_file=False)
            for title in ("Wild_Anime", "WildXAnime")
        ],
        "artists": [
            await insertRow(pool, "artists", name=name, monitored=True, has_files=False)
            for name in ("Wild_Artist", "WildXArtist")
        ],
    }
    try:
        movies = (await systemAdminClient.get("/movies/", params={"search": "100%"})).json()
        assert [m["title"] for m in movies["movies"]] == ["Wild 100% Movie"]
        shows = (await systemAdminClient.get("/shows/", params={"search": "Wild_"})).json()
        assert [s["title"] for s in shows["shows"]] == ["Wild_Show"]
        anime = (await systemAdminClient.get("/anime/", params={"search": "wild_"})).json()
        assert [a["title"] for a in anime["anime"]] == ["Wild_Anime"]
        artists = (await systemAdminClient.get("/music/artists", params={"search": "wild_"})).json()
        assert [a["name"] for a in artists["artists"]] == ["Wild_Artist"]
    finally:
        for table, ids in created.items():
            await pool.execute(f"DELETE FROM {table} WHERE id = ANY($1)", ids)


async def test_manual_import_refuses_a_path_outside_the_root_folders(systemAdminClient, pool, rootFolders):
    movieId = await insertRow(pool, "movies", title="Outside", status="wanted", monitored=True, has_file=False)
    try:
        response = await systemAdminClient.post(f"/files/movie/{movieId}/manual-import", json={"file_path": "/app"})
        assert response.status_code == 400
        traversal = os.path.join(rootFolders["movies"]["root"], "..", "..")
        response = await systemAdminClient.post(f"/files/movie/{movieId}/manual-import", json={"file_path": traversal})
        assert response.status_code == 400
        assert await pool.fetchval("SELECT file_path FROM movies WHERE id = $1", movieId) is None
    finally:
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


async def test_manual_import_accepts_a_file_in_a_root_or_download_folder(systemAdminClient, pool, rootFolders):
    movieId = await insertRow(pool, "movies", title="Inside", status="wanted", monitored=True, has_file=False)
    path = writeFile(os.path.join(rootFolders["movies"]["downloads"], "Inside", "inside.mkv"))
    try:
        response = await systemAdminClient.post(f"/files/movie/{movieId}/manual-import", json={"file_path": path})
        assert response.status_code == 200, response.text
        row = await pool.fetchrow("SELECT file_path, has_file FROM movies WHERE id = $1", movieId)
        assert row["has_file"] and row["file_path"] == os.path.realpath(path)
    finally:
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


async def test_delete_never_removes_a_path_outside_the_root_folders(systemAdminClient, pool, rootFolders, tmp_path):
    outside = tmp_path / "keep"
    outside.mkdir()
    (outside / "file.txt").write_text("keep")
    movieId = await insertRow(
        pool, "movies", title="Planted", status="wanted", monitored=True, has_file=True, file_path=str(outside)
    )
    try:
        response = await systemAdminClient.request("DELETE", f"/files/movie/{movieId}", json={"delete_files": True})
        assert response.status_code == 400
        assert (outside / "file.txt").exists()

        response = await systemAdminClient.post("/bulk/movie/delete", json={"ids": [movieId], "delete_files": True})
        assert response.status_code == 200
        assert (outside / "file.txt").exists()
        assert any("outside" in error for error in response.json()["errors"])
    finally:
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


async def test_delete_removes_a_file_inside_a_root_folder(systemAdminClient, pool, rootFolders):
    path = writeFile(os.path.join(rootFolders["movies"]["root"], "Kept (2020)", "kept.mkv"))
    movieId = await insertRow(
        pool, "movies", title="Kept", status="downloaded", monitored=True, has_file=True, file_path=path
    )
    response = await systemAdminClient.request("DELETE", f"/files/movie/{movieId}", json={"delete_files": True})
    assert response.status_code == 200, response.text
    assert not os.path.exists(path)


async def test_rename_only_touches_the_item_s_own_file(systemAdminClient, pool, rootFolders):
    own = writeFile(os.path.join(rootFolders["movies"]["root"], "Own", "own.mkv"))
    other = writeFile(os.path.join(rootFolders["movies"]["root"], "Other", "other.mkv"))
    movieId = await insertRow(
        pool, "movies", title="Own", status="downloaded", monitored=True, has_file=True, file_path=own
    )
    try:
        refused = await systemAdminClient.post(
            f"/files/movie/{movieId}/rename", json={"file_path": other, "new_name": "taken"}
        )
        assert refused.status_code == 400
        assert os.path.exists(other)

        escape = await systemAdminClient.post(
            f"/files/movie/{movieId}/rename", json={"file_path": own, "new_name": "../escaped"}
        )
        assert escape.status_code == 400

        renamed = await systemAdminClient.post(
            f"/files/movie/{movieId}/rename", json={"file_path": own, "new_name": "renamed"}
        )
        assert renamed.status_code == 200, renamed.text
        newPath = os.path.join(os.path.dirname(own), "renamed.mkv")
        assert os.path.exists(newPath)
        assert await pool.fetchval("SELECT file_path FROM movies WHERE id = $1", movieId) == os.path.realpath(newPath)
    finally:
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


async def test_manual_import_assigns_the_chosen_episode(systemAdminClient, pool, rootFolders):
    showId = await insertRow(pool, "shows", title="Episodic", status="wanted", monitored=True)
    episodeId = await insertRow(
        pool, "episodes", show_id=showId, season_number=1, episode_number=2, monitored=True, has_file=False
    )
    otherShowId = await insertRow(pool, "shows", title="Other Show", status="wanted", monitored=True)
    otherEpisodeId = await insertRow(
        pool, "episodes", show_id=otherShowId, season_number=1, episode_number=1, monitored=True, has_file=False
    )
    animeId = await insertRow(pool, "anime", title="Episodic Anime", status="wanted", monitored=True, has_file=False)
    animeEpisodeId = await insertRow(
        pool, "anime_episodes", anime_id=animeId, episode_number=3, monitored=True, has_file=False
    )
    showFile = writeFile(os.path.join(rootFolders["shows"]["root"], "Episodic", "S01E02.mkv"))
    animeFile = writeFile(os.path.join(rootFolders["anime"]["root"], "Episodic", "03.mkv"))
    try:
        response = await systemAdminClient.post(
            f"/files/show/{showId}/manual-import", json={"file_path": showFile, "episode_id": episodeId}
        )
        assert response.status_code == 200, response.text
        episode = await pool.fetchrow("SELECT file_path, has_file FROM episodes WHERE id = $1", episodeId)
        assert episode["has_file"] and episode["file_path"] == os.path.realpath(showFile)

        foreign = await systemAdminClient.post(
            f"/files/show/{showId}/manual-import", json={"file_path": showFile, "episode_id": otherEpisodeId}
        )
        assert foreign.status_code == 404

        response = await systemAdminClient.post(
            f"/files/anime/{animeId}/manual-import", json={"file_path": animeFile, "episode_id": animeEpisodeId}
        )
        assert response.status_code == 200, response.text
        assert await pool.fetchval("SELECT has_file FROM anime_episodes WHERE id = $1", animeEpisodeId)
    finally:
        await pool.execute("DELETE FROM shows WHERE id = ANY($1)", [showId, otherShowId])
        await pool.execute("DELETE FROM anime WHERE id = $1", animeId)
