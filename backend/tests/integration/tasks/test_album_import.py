"""Finished album downloads, whose files are linked to the album's tracks so missing ones are known."""

import os

import pytest

from app.core.cache import cacheDelete
from app.services import album_tracks
from app.services.metadata.deezer import deezer_service
from app.tasks import download_monitor, music_monitor
from tests.integration.api.librarySupport import insertRow, rootFolders  # noqa: F401
from tests.integration.api.test_music_library_import import writeAudio
from tests.integration.apiSupport import FakeDownloadClient, makeTorrent

HASH_A = "a7" * 20
HASH_B = "b7" * 20
ALBUM_ID = 9750001
TITLES = ("Opening", "Middle", "Closing")


def deezerList(albumId=ALBUM_ID, titles=TITLES):
    return [
        {"id": albumId * 10 + number, "title": title, "disk_number": 1, "track_position": number, "duration": 200}
        for number, title in enumerate(titles, start=1)
    ]


@pytest.fixture
def deezer(monkeypatch):
    """Deezer's track lists by album id, and the albums it was asked for. An album without a list fails."""
    state = {"tracks": {ALBUM_ID: deezerList()}, "asked": []}

    async def getAlbumTracks(albumId):
        state["asked"].append(albumId)
        if albumId not in state["tracks"]:
            raise RuntimeError("Deezer is away")
        return state["tracks"][albumId]

    monkeypatch.setattr(deezer_service, "get_album_tracks", getAlbumTracks)
    return state


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    async def nothing(*args, **kwargs):
        return None

    monkeypatch.setattr(download_monitor.artwork, "write_album_cover", nothing)
    monkeypatch.setattr(download_monitor.artwork, "write_artist_image", nothing)
    monkeypatch.setattr(download_monitor.artwork, "download_image", nothing)
    monkeypatch.setattr(album_tracks, "BACKFILL_PAUSE", 0)


@pytest.fixture
async def album(pool, rootFolders, deezer):  # noqa: F811
    """A wanted album of three tracks on a profile whose upgrades delete the old files."""
    profileId = await insertRow(pool, "media_profiles", name="Album import", upgrade_replace_policy="delete_old")
    artistId = await insertRow(pool, "artists", name="The Band", monitored=True, has_files=False)
    albumId = await insertRow(
        pool,
        "albums",
        title="First Record",
        artist_id=artistId,
        artist_name="The Band",
        deezer_id=ALBUM_ID,
        monitored=True,
        status="downloading",
        has_file=False,
        nb_tracks=3,
        media_profile_id=profileId,
        root_folder_id=rootFolders["music"]["id"],
    )
    await cacheDelete(album_tracks.BACKFILL_VISITED_KEY)
    yield {"id": albumId, "artist": artistId, "folders": rootFolders["music"]}
    await cacheDelete(album_tracks.BACKFILL_VISITED_KEY)
    for infoHash in (HASH_A, HASH_B):
        await cacheDelete(download_monitor._importAttemptKey(infoHash))
    await pool.execute("DELETE FROM download_history WHERE media_id = $1 AND media_type = 'album'", albumId)
    await pool.execute("DELETE FROM media_files WHERE media_id = $1 AND media_type = 'album'", albumId)
    await pool.execute("DELETE FROM blocklist WHERE media_id = $1 AND media_type = 'album'", albumId)
    await pool.execute("DELETE FROM notifications")
    await pool.execute("DELETE FROM albums WHERE id = $1", albumId)
    await pool.execute("DELETE FROM artists WHERE id = $1", artistId)
    await pool.execute("DELETE FROM media_profiles WHERE id = $1", profileId)


async def importRelease(pool, album, files, infoHash=HASH_A, mode="auto", name="The.Band-First.Record-FLAC"):
    """Import a finished download holding the given (file name, tags) pairs. Returns the source folder."""
    folder = os.path.join(album["folders"]["downloads"], name)
    listed = []
    for index, (fileName, tags) in enumerate(files):
        path = writeAudio(os.path.join(folder, fileName), tags)
        listed.append({"index": index, "name": f"{name}/{fileName}", "size": os.path.getsize(path)})
    await insertRow(
        pool,
        "download_history",
        media_type="album",
        media_id=album["id"],
        torrent_hash=infoHash,
        torrent_title=name,
        indexer="test",
        status="processing",
        download_mode=mode,
        root_folder_id=album["folders"]["id"],
    )
    client = FakeDownloadClient(
        torrents=[makeTorrent(infoHash, name, save_path=album["folders"]["downloads"])], files={infoHash: listed}
    )
    record = dict(await pool.fetchrow("SELECT * FROM download_history WHERE torrent_hash = $1", infoHash))
    await download_monitor.handle_completed_download(pool, record, await client.get_torrent(infoHash), client)
    row = await pool.fetchrow("SELECT status, error_message FROM download_history WHERE torrent_hash = $1", infoHash)
    assert row["status"] == "completed", row["error_message"]
    return folder


async def tracksOf(pool, album):
    rows = await pool.fetch("SELECT * FROM tracks WHERE album_id = $1 ORDER BY track_position", album["id"])
    return {row["title"]: row for row in rows}


async def albumRow(pool, album):
    return await pool.fetchrow("SELECT * FROM albums WHERE id = $1", album["id"])


def libraryNames(album):
    return sorted(
        name
        for _root, _dirs, names in os.walk(album["folders"]["root"])
        for name in names
        if name.endswith((".flac", ".mp3"))
    )


async def test_files_link_to_their_tracks_and_a_full_album_is_completed(pool, album):
    """The file names sort differently from the track order, which the tags settle."""
    source = await importRelease(
        pool,
        album,
        [
            ("a.flac", {"title": "Closing", "track": 3}),
            ("b.flac", {"title": "Opening", "track": 1}),
            ("c.flac", {"title": "Middle", "track": 2}),
        ],
    )
    tracks = await tracksOf(pool, album)
    assert list(tracks) == list(TITLES)
    for title, row in tracks.items():
        assert row["has_file"] and os.path.isfile(row["file_path"]) and title in os.path.basename(row["file_path"])
        assert row["file_size"] == os.path.getsize(row["file_path"])
    stored = await albumRow(pool, album)
    assert (stored["status"], stored["has_file"]) == ("completed", True)
    assert stored["file_size"] == sum(row["file_size"] for row in tracks.values())
    assert await pool.fetchval("SELECT has_files FROM artists WHERE id = $1", album["artist"]) is True
    # The seeded copies keep the tags they came with.
    from app.services.music_import import readTags

    assert readTags(os.path.join(source, "b.flac"))["album"] is None
    assert readTags(tracks["Opening"]["file_path"])["album"] == "First Record"


async def test_an_album_missing_tracks_stays_wanted_until_another_release_brings_them(pool, album):
    await importRelease(pool, album, [("01 - Opening.flac", None), ("02 - Middle.flac", None)])
    first = await tracksOf(pool, album)
    assert [row["has_file"] for row in first.values()] == [True, True, False]
    assert (await albumRow(pool, album))["status"] == "wanted"
    blocked = await pool.fetch(
        "SELECT info_hash FROM blocklist WHERE media_type = 'album' AND media_id = $1", album["id"]
    )
    assert [row["info_hash"] for row in blocked] == [HASH_A]

    full = [("01 - Opening.flac", None), ("02 - Middle.flac", None), ("03 - Closing.flac", None)]
    await importRelease(pool, album, full, HASH_B, name="The.Band-First.Record-Complete")
    second = await tracksOf(pool, album)
    assert second["Closing"]["has_file"]
    assert second["Opening"]["file_path"] == first["Opening"]["file_path"]
    assert (await albumRow(pool, album))["status"] == "completed"
    assert len(libraryNames(album)) == 3, "a track that was already there was added again"


async def test_a_release_without_the_missing_tracks_waits_the_longest_before_the_next(pool, album):
    pair = [("01 - Opening.flac", None), ("02 - Middle.flac", None)]
    await importRelease(pool, album, pair)
    await importRelease(pool, album, pair, HASH_B, name="The.Band-First.Record-Again")
    row = await albumRow(pool, album)
    assert (row["status"], row["search_attempts"]) == ("wanted", download_monitor.MAX_COUNTED_ATTEMPTS)
    assert len(libraryNames(album)) == 2
    assert await pool.fetchval("SELECT count(*) FROM blocklist WHERE media_id = $1", album["id"]) == 2


async def test_a_file_no_track_fits_keeps_its_own_name_and_tags(pool, album):
    await importRelease(
        pool,
        album,
        [
            ("01 - Opening.flac", None),
            ("02 - Middle.flac", None),
            ("03 - Closing.flac", None),
            ("04 - x.flac", {"title": "Hidden Bonus", "track": 4, "artist": "Guest"}),
        ],
    )
    bonus = [name for name in libraryNames(album) if "Hidden Bonus" in name]
    assert len(bonus) == 1
    assert (await albumRow(pool, album))["status"] == "completed"


async def test_a_second_attempt_does_not_add_the_tracks_again(pool, album, monkeypatch):
    """The first attempt places and tags every file, then fails before the rows are written."""
    files = [(f"0{number} - {title}.flac", None) for number, title in enumerate(TITLES, start=1)]
    original = album_tracks.linkFile

    async def broken(*args):
        raise OSError("the database went away")

    monkeypatch.setattr(album_tracks, "linkFile", broken)
    with pytest.raises(AssertionError):
        await importRelease(pool, album, files)
    monkeypatch.setattr(album_tracks, "linkFile", original)
    assert len(libraryNames(album)) == 3
    await pool.execute("DELETE FROM download_history WHERE torrent_hash = $1", HASH_A)
    await importRelease(pool, album, files)
    assert len(libraryNames(album)) == 3
    assert (await albumRow(pool, album))["status"] == "completed"


@pytest.mark.parametrize("policy, expected", [("delete_old", 3), ("keep_old", 5)])
async def test_an_upgrade_replaces_old_tracks_only_when_the_profile_deletes_them(pool, album, policy, expected):
    """The new files share the folder, so the old ones are told apart by the track they belong to."""
    await pool.execute("UPDATE media_profiles SET upgrade_replace_policy = $1 WHERE name = 'Album import'", policy)
    await importRelease(pool, album, [(f"0{n} - {title}.flac", None) for n, title in enumerate(TITLES, start=1)])
    folder = (await albumRow(pool, album))["file_path"]
    # The old set was in another format, so its file names differ from the new ones.
    for row in (await tracksOf(pool, album)).values():
        old = os.path.splitext(row["file_path"])[0] + " (old).flac"
        os.rename(row["file_path"], old)
        await pool.execute("UPDATE tracks SET file_path = $2 WHERE id = $1", row["id"], old)

    upgrade = [("01 - Opening.flac", None), ("02 - Middle.flac", None)]
    await importRelease(pool, album, upgrade, HASH_B, mode="upgrade", name="The.Band-First.Record-24bit")
    names = libraryNames(album)
    assert len(names) == expected, names
    tracks = await tracksOf(pool, album)
    assert tracks["Closing"]["file_path"].endswith("(old).flac"), "a track the upgrade lacks lost its file"
    assert all(os.path.isfile(row["file_path"]) for row in tracks.values())
    assert os.path.isdir(folder)
    assert (await albumRow(pool, album))["status"] == "completed"


async def test_an_import_without_deezer_goes_by_the_track_count(pool, album, deezer):
    deezer["tracks"].clear()
    await importRelease(pool, album, [("01 - Opening.flac", None), ("02 - Middle.flac", None)])
    assert (await albumRow(pool, album))["status"] == "wanted"


async def test_the_backfill_links_the_files_of_albums_imported_before(pool, album, deezer):
    folder = os.path.join(album["folders"]["root"], "The Band", "First Record (2015)")
    for name in ("01 - Opening.flac", "02 - Middle.flac"):
        writeAudio(os.path.join(folder, name))
    await pool.execute(
        "UPDATE albums SET has_file = TRUE, status = 'completed', file_path = $2, nb_tracks = NULL WHERE id = $1",
        album["id"],
        folder,
    )
    assert await album_tracks.backfill(pool) >= 1
    tracks = await tracksOf(pool, album)
    assert [row["has_file"] for row in tracks.values()] == [True, True, False]
    row = await albumRow(pool, album)
    assert (row["status"], row["nb_tracks"]) == ("wanted", 3)
    # An album visited once is not read again on the next run.
    asked = len(deezer["asked"])
    await album_tracks.backfill(pool)
    assert len(deezer["asked"]) == asked


async def test_the_backfill_concludes_nothing_while_the_files_cannot_be_seen(pool, album):
    await pool.execute(
        "UPDATE albums SET has_file = TRUE, status = 'completed', file_path = '/nowhere/First Record' WHERE id = $1",
        album["id"],
    )
    await album_tracks.backfill(pool)
    assert (await albumRow(pool, album))["status"] == "completed"


async def test_an_album_missing_tracks_is_still_wanted_after_a_download_goes_away(pool, album):
    from app.services import media_status

    await importRelease(pool, album, [("01 - Opening.flac", None), ("02 - Middle.flac", None)])
    await pool.execute("UPDATE albums SET status = 'downloading' WHERE id = $1", album["id"])
    await media_status.releaseDownloadingStatus(pool, "album", album["id"])
    assert (await albumRow(pool, album))["status"] == "wanted"


async def test_a_new_release_takes_the_artists_profile_and_lists_its_tracks(pool, album, deezer, monkeypatch):
    newId = ALBUM_ID + 1
    profileId = (await albumRow(pool, album))["media_profile_id"]
    await pool.execute(
        "UPDATE artists SET deezer_id = 9750, updated_at = NOW() - INTERVAL '100 years' WHERE id = $1", album["artist"]
    )
    deezer["tracks"][newId] = deezerList(newId, ("One", "Two"))

    async def albums(artistId, limit=100):
        return [{"id": newId, "title": "Second Record", "release_date": "2026-01-01", "nb_tracks": 2}]

    async def noPause(seconds):
        return None

    monkeypatch.setattr(deezer_service, "get_artist_albums", albums)
    monkeypatch.setattr(music_monitor.asyncio, "sleep", noPause)
    try:
        assert (await music_monitor.async_check_new_releases())["status"] == "success"
        added = await pool.fetchrow("SELECT * FROM albums WHERE deezer_id = $1", newId)
        assert added["media_profile_id"] == profileId
        titles = await pool.fetch("SELECT title FROM tracks WHERE album_id = $1 ORDER BY track_position", added["id"])
        assert [row["title"] for row in titles] == ["One", "Two"]
    finally:
        await pool.execute("DELETE FROM albums WHERE deezer_id = $1", newId)
