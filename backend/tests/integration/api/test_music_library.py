"""Music adds link local ids, lists page server side, tracks support file actions, and history spans albums."""

import os

import pytest

from tests.integration.api.librarySupport import insertRow, rootFolders, writeFile  # noqa: F401
from tests.integration.apiSupport import systemAdminClient  # noqa: F401

DEEZER_ARTIST = {
    "id": 9100001,
    "name": "Deezer Artist",
    "picture": "p.jpg",
    "picture_medium": "pm.jpg",
    "picture_big": "pb.jpg",
    "picture_xl": "px.jpg",
    "nb_album": 3,
    "nb_fan": 10,
}
DEEZER_ALBUM = {
    "id": 9200001,
    "title": "Deezer Album",
    "cover": "c.jpg",
    "cover_medium": "cm.jpg",
    "cover_big": "cb.jpg",
    "cover_xl": "cx.jpg",
    "release_date": "2020-05-01",
    "nb_tracks": 9,
    "record_type": "album",
    "artist": {"id": DEEZER_ARTIST["id"], "name": DEEZER_ARTIST["name"]},
    "genres": {"data": []},
    "tracks": {"data": []},
}


@pytest.fixture
def fakeDeezer(monkeypatch):
    """Deezer answers for one artist and one album without reaching the network."""
    from app.services.metadata.deezer import deezer_service

    async def getArtist(artistId):
        return dict(DEEZER_ARTIST) if artistId == DEEZER_ARTIST["id"] else {"error": {}}

    async def getAlbum(albumId):
        return dict(DEEZER_ALBUM) if albumId == DEEZER_ALBUM["id"] else {"error": {}}

    async def getTopTracks(artistId, limit=10):
        return []

    async def getArtistAlbums(artistId, limit=12):
        return []

    monkeypatch.setattr(deezer_service, "get_artist", getArtist)
    monkeypatch.setattr(deezer_service, "get_album", getAlbum)
    monkeypatch.setattr(deezer_service, "get_artist_top_tracks", getTopTracks)
    monkeypatch.setattr(deezer_service, "get_artist_albums", getArtistAlbums)


@pytest.fixture
async def cleanMusic(pool):
    yield
    await pool.execute("DELETE FROM tracks WHERE deezer_id >= 9000000 OR title LIKE 'Music Test%'")
    await pool.execute("DELETE FROM albums WHERE deezer_id >= 9000000 OR title LIKE 'Music Test%'")
    await pool.execute("DELETE FROM artists WHERE deezer_id >= 9000000 OR name LIKE 'Music Test%'")


async def test_adding_a_track_adds_its_album_and_artist_and_links_local_ids(
    systemAdminClient, pool, fakeDeezer, cleanMusic, rootFolders
):
    response = await systemAdminClient.post(
        "/music/tracks",
        json={
            "title": "Deezer Track",
            "deezer_id": 9300001,
            "album_deezer_id": DEEZER_ALBUM["id"],
            "root_folder_id": rootFolders["music"]["id"],
            "monitored": True,
        },
    )
    assert response.status_code == 201, response.text
    track = response.json()
    album = await pool.fetchrow("SELECT * FROM albums WHERE deezer_id = $1", DEEZER_ALBUM["id"])
    artist = await pool.fetchrow("SELECT * FROM artists WHERE deezer_id = $1", DEEZER_ARTIST["id"])
    assert track["album_id"] == album["id"]
    assert track["album_title"] == "Deezer Album"
    assert track["album_cover_xl"] == "cx.jpg"
    assert album["artist_id"] == artist["id"]
    assert album["root_folder_id"] == rootFolders["music"]["id"]

    # A second track of the same album reuses the library album.
    again = await systemAdminClient.post(
        "/music/tracks",
        json={"title": "Deezer Track Two", "deezer_id": 9300002, "album_deezer_id": DEEZER_ALBUM["id"]},
    )
    assert again.json()["album_id"] == album["id"]
    assert await pool.fetchval("SELECT count(*) FROM albums WHERE deezer_id = $1", DEEZER_ALBUM["id"]) == 1


async def test_adding_an_album_by_deezer_artist_adds_the_artist(systemAdminClient, pool, fakeDeezer, cleanMusic):
    response = await systemAdminClient.post(
        "/music/albums",
        json={"title": "Deezer Album", "deezer_id": DEEZER_ALBUM["id"], "artist_deezer_id": DEEZER_ARTIST["id"]},
    )
    assert response.status_code == 201, response.text
    artistId = await pool.fetchval("SELECT id FROM artists WHERE deezer_id = $1", DEEZER_ARTIST["id"])
    assert response.json()["artist_id"] == artistId


async def test_an_artist_is_added_without_files(systemAdminClient, pool, rootFolders, cleanMusic):
    response = await systemAdminClient.post("/music/artists", json={"name": "Music Test Artist", "monitored": False})
    assert response.status_code == 201, response.text
    assert response.json()["name"] == "Music Test Artist"
    assert await pool.fetchval("SELECT has_files FROM artists WHERE id = $1", response.json()["id"]) is False


async def test_a_root_folder_of_another_library_is_refused(systemAdminClient, rootFolders, cleanMusic):
    response = await systemAdminClient.post(
        "/music/artists", json={"name": "Music Test Artist", "root_folder_id": rootFolders["movies"]["id"]}
    )
    assert response.status_code == 400


async def test_artist_and_album_details_carry_the_image_fields_the_add_request_stores(systemAdminClient, fakeDeezer):
    artist = (await systemAdminClient.get(f"/search/details/artist/{DEEZER_ARTIST['id']}")).json()
    assert [artist[key] for key in ("picture", "picture_medium", "picture_big", "picture_xl")] == [
        "p.jpg",
        "pm.jpg",
        "pb.jpg",
        "px.jpg",
    ]
    album = (await systemAdminClient.get(f"/search/details/album/{DEEZER_ALBUM['id']}")).json()
    assert [album[key] for key in ("cover", "cover_medium", "cover_big", "cover_xl")] == [
        "c.jpg",
        "cm.jpg",
        "cb.jpg",
        "cx.jpg",
    ]


async def test_album_search_options_read_the_music_profile_columns(systemAdminClient, pool, cleanMusic):
    profileId = await insertRow(pool, "media_profiles", name="Music Test Profile", music_indexers=["Music Indexer"])
    albumId = await insertRow(
        pool,
        "albums",
        title="Music Test Album",
        status="wanted",
        monitored=True,
        has_file=False,
        media_profile_id=profileId,
    )
    try:
        options = (await systemAdminClient.get(f"/search/options/album/{albumId}")).json()
        assert options["profile"]["indexers"] == ["Music Indexer"]
        assert options["profile"]["resolutions"] == []
    finally:
        await pool.execute("DELETE FROM albums WHERE id = $1", albumId)
        await pool.execute("DELETE FROM media_profiles WHERE id = $1", profileId)


async def test_music_lists_page_search_and_count_on_the_server(systemAdminClient, pool, cleanMusic):
    artistIds = [
        await insertRow(pool, "artists", name=f"Music Test Artist {n}", monitored=True, has_files=False)
        for n in range(25)
    ]
    albumId = await insertRow(
        pool,
        "albums",
        title="Music Test Wanted",
        status="wanted",
        monitored=True,
        has_file=False,
        artist_id=artistIds[0],
    )
    await insertRow(pool, "albums", title="Music Test Done", status="downloaded", monitored=True, has_file=True)
    await insertRow(pool, "tracks", title="Music Test Song", has_file=False, album_id=albumId)

    first = (await systemAdminClient.get("/music/artists", params={"search": "Music Test", "limit": 20})).json()
    second = (
        await systemAdminClient.get("/music/artists", params={"search": "Music Test", "limit": 20, "page": 2})
    ).json()
    assert first["total"] == 25 and len(first["artists"]) == 20 and len(second["artists"]) == 5

    wantedArtists = (await systemAdminClient.get("/music/artists", params={"status": "wanted"})).json()
    assert [a["id"] for a in wantedArtists["artists"]] == [artistIds[0]]

    wantedAlbums = (
        await systemAdminClient.get("/music/albums", params={"status": "wanted", "search": "music test"})
    ).json()
    assert wantedAlbums["total"] == 1 and wantedAlbums["albums"][0]["title"] == "Music Test Wanted"

    tracks = (await systemAdminClient.get("/music/tracks", params={"search": "Song"})).json()
    assert tracks["total"] == 1 and tracks["tracks"][0]["title"] == "Music Test Song"


async def test_track_files_rescan_monitor_and_delete(systemAdminClient, pool, rootFolders, cleanMusic):
    albumFolder = os.path.join(rootFolders["music"]["root"], "Artist", "Album")
    path = writeFile(os.path.join(albumFolder, "01 Song.flac"))
    albumId = await insertRow(
        pool,
        "albums",
        title="Music Test Album",
        status="downloaded",
        monitored=True,
        has_file=True,
        file_path=albumFolder,
    )
    trackId = await insertRow(
        pool, "tracks", title="Music Test Track", has_file=True, file_path=path, album_id=albumId
    )

    files = await systemAdminClient.get(f"/files/track/{trackId}")
    assert files.status_code == 200, files.text
    assert [f["file_name"] for f in files.json()["files"]] == ["01 Song.flac"]

    assert (await systemAdminClient.post(f"/files/track/{trackId}/rescan")).status_code == 200
    monitor = await systemAdminClient.put(f"/music/tracks/{trackId}/monitoring", json={"monitored": False})
    assert monitor.status_code == 200, monitor.text
    assert monitor.json()["monitored"] is False

    bulk = await systemAdminClient.post("/bulk/track/monitor", json={"ids": [trackId], "monitored": True})
    assert bulk.json()["processed"] == 1
    assert (await systemAdminClient.post("/bulk/track/rescan", json={"ids": [trackId]})).json()["processed"] == 1

    deleted = await systemAdminClient.request("DELETE", f"/files/track/{trackId}", json={"delete_files": True})
    assert deleted.status_code == 200, deleted.text
    assert not os.path.exists(path)
    assert await pool.fetchval("SELECT count(*) FROM tracks WHERE id = $1", trackId) == 0


async def test_track_and_artist_history_cover_their_albums(systemAdminClient, pool, cleanMusic):
    artistId = await insertRow(pool, "artists", name="Music Test History", monitored=True, has_files=False)
    albumIds = [
        await insertRow(
            pool,
            "albums",
            title=f"Music Test H{n}",
            status="wanted",
            monitored=True,
            has_file=False,
            artist_id=artistId,
        )
        for n in range(2)
    ]
    trackId = await insertRow(pool, "tracks", title="Music Test H Track", has_file=False, album_id=albumIds[0])
    historyIds = [
        await insertRow(
            pool,
            "download_history",
            media_type="album",
            media_id=albumId,
            torrent_hash=f"{n:040x}",
            torrent_title=f"Release {n}",
            indexer="Test",
            status="completed",
        )
        for n, albumId in enumerate(albumIds)
    ]
    try:
        track = await systemAdminClient.get(f"/history/media/track/{trackId}")
        assert track.status_code == 200, track.text
        assert [entry["id"] for entry in track.json()] == [historyIds[0]]
        artist = await systemAdminClient.get(f"/history/media/artist/{artistId}")
        assert sorted(entry["id"] for entry in artist.json()) == sorted(historyIds)
    finally:
        await pool.execute("DELETE FROM download_history WHERE id = ANY($1)", historyIds)


async def test_album_tracks_return_every_track_past_the_list_page_size(systemAdminClient, pool, cleanMusic):
    from app.api.v1.endpoints.music import MAX_PAGE_SIZE

    albumId = await insertRow(
        pool, "albums", title="Music Test Long Album", status="wanted", monitored=True, has_file=False
    )
    trackCount = MAX_PAGE_SIZE + 1
    for position in range(trackCount, 0, -1):
        await insertRow(
            pool,
            "tracks",
            title=f"Music Test Long {position}",
            has_file=False,
            album_id=albumId,
            disk_number=1,
            track_position=position,
        )

    response = await systemAdminClient.get(f"/music/albums/{albumId}/tracks")
    assert response.status_code == 200
    positions = [track["track_position"] for track in response.json()]
    assert positions == list(range(1, trackCount + 1))

    missing = await systemAdminClient.get("/music/albums/999999999/tracks")
    assert missing.status_code == 404
