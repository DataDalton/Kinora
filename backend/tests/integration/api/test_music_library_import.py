"""Music library import scans audio files into albums, matches them on Deezer and imports each album on its own, as background jobs."""

import asyncio
import os
import shutil
import subprocess

import pytest

from tests.integration.api.librarySupport import clientWith, rootFolders, viewerClient  # noqa: F401
from tests.integration.apiSupport import runTask, systemAdminClient  # noqa: F401

ARTIST = {"id": 9610001, "name": "Import Test Artist", "picture_xl": "px.jpg"}
VARIOUS = {"id": 9610002, "name": "Various Artists"}
FIRST_ALBUM_ID = 9620001
SECOND_ALBUM_ID = 9620002
DOUBLE_ALBUM_ID = 9620003
COMPILATION_ID = 9620004
UNKNOWN_ALBUM_ID = 9620099


def deezerAlbum(albumId, title, trackTitles, discs=None, artist=ARTIST):
    """An album lookup and its album/{id}/tracks list, shaped like Deezer's answers."""
    tracks = []
    positions = {}
    for index, trackTitle in enumerate(trackTitles):
        disc = discs[index] if discs else 1
        positions[disc] = positions.get(disc, 0) + 1
        tracks.append(
            {
                "id": albumId * 10 + index,
                "title": trackTitle,
                "track_position": positions[disc],
                "disk_number": disc,
                "isrc": f"TEST{albumId}{index}",
                "duration": 100,
                "artist": {"name": artist["name"]},
            }
        )
    album = {
        "id": albumId,
        "title": title,
        "cover": "c.jpg",
        "cover_medium": "cm.jpg",
        "cover_xl": "cx.jpg",
        "release_date": "2015-06-01",
        "nb_tracks": len(trackTitles),
        "record_type": "album",
        "artist": {"id": artist["id"], "name": artist["name"]},
        "genres": {"data": [{"name": "Rock"}]},
        # The album lookup lists tracks without their disc or position, as Deezer does.
        "tracks": {"data": [{"id": t["id"], "title": t["title"]} for t in tracks]},
    }
    return album, tracks


ALBUMS = {
    FIRST_ALBUM_ID: deezerAlbum(FIRST_ALBUM_ID, "First Record", ["Opening", "Middle", "Closing"]),
    SECOND_ALBUM_ID: deezerAlbum(SECOND_ALBUM_ID, "Second Record", ["Alpha", "Beta"]),
    DOUBLE_ALBUM_ID: deezerAlbum(DOUBLE_ALBUM_ID, "Double Record", ["Side One", "Side Two"], discs=[1, 2]),
    COMPILATION_ID: deezerAlbum(COMPILATION_ID, "Party Hits", ["Hit One", "Hit Two"], artist=VARIOUS),
}


@pytest.fixture
def fakeDeezer(monkeypatch):
    """Deezer answers for two artists and four albums without reaching the network."""
    from app.services.metadata.deezer import deezer_service

    searches = []

    async def searchAlbum(query, limit=25):
        searches.append(query)
        return [
            {key: album[key] for key in ("id", "title", "cover_medium", "nb_tracks", "artist")}
            for album, _tracks in ALBUMS.values()
            if album["title"].lower() in query.lower()
        ]

    async def getAlbum(albumId):
        return dict(ALBUMS[albumId][0]) if albumId in ALBUMS else {"error": {}}

    async def getAlbumTracks(albumId):
        return [dict(track) for track in ALBUMS[albumId][1]] if albumId in ALBUMS else []

    async def getArtist(artistId):
        known = {ARTIST["id"]: ARTIST, VARIOUS["id"]: VARIOUS}
        return dict(known[artistId]) if artistId in known else {"error": {}}

    monkeypatch.setattr(deezer_service, "search_album", searchAlbum)
    monkeypatch.setattr(deezer_service, "get_album", getAlbum)
    monkeypatch.setattr(deezer_service, "get_album_tracks", getAlbumTracks)
    monkeypatch.setattr(deezer_service, "get_artist", getArtist)
    return searches


@pytest.fixture
async def cleanMusic(pool):
    yield
    await pool.execute("DELETE FROM library_import_jobs")
    await pool.execute("DELETE FROM media_files WHERE media_type = 'album' AND file_path LIKE '%kinora-roots-%'")
    await pool.execute("DELETE FROM tracks WHERE deezer_id BETWEEN 96000000 AND 96300000")
    await pool.execute("DELETE FROM albums WHERE deezer_id BETWEEN 9600000 AND 9630000")
    await pool.execute("DELETE FROM artists WHERE deezer_id = ANY($1)", [ARTIST["id"], VARIOUS["id"]])


@pytest.fixture
def sources(tmp_path):
    """A folder outside every root folder and download folder, holding the files to import."""
    folder = tmp_path / "existing-music"
    folder.mkdir()
    yield str(folder)
    for root, dirs, _files in os.walk(folder):
        for name in dirs:
            os.chmod(os.path.join(root, name), 0o755)


def writeAudio(path, tags=None):
    """A short real FLAC file at the path, tagged with the given tags."""
    from app.services import music_tagging

    os.makedirs(os.path.dirname(path), exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=d=0.2", "-c:a", "flac", path], check=True
    )
    if tags:
        music_tagging.write_tags(path, tags)
    return path


def firstAlbumFiles(base):
    """The first album as tagged files, plus one stray file no track fits."""
    tagged = {"artist": ARTIST["name"], "album": "First Record", "date": 2015}
    return [
        writeAudio(os.path.join(base, "rip1", "a.flac"), {**tagged, "title": "Opening", "track": 1}),
        writeAudio(os.path.join(base, "rip1", "b.flac"), {**tagged, "title": "Middle", "track": 2}),
        writeAudio(os.path.join(base, "rip1", "z.flac"), {**tagged, "title": "Hidden Bonus", "track": 9}),
    ]


def secondAlbumFiles(base):
    """The second album without tags, laid out as Artist/Album (Year)/NN - Title."""
    folder = os.path.join(base, ARTIST["name"], "Second Record (2015)")
    return [
        writeAudio(os.path.join(folder, "01 - Alpha.flac")),
        writeAudio(os.path.join(folder, "02 - Beta.flac")),
    ]


async def scanJob(client, directory):
    """Run a scan job over the directory and return the finished job."""
    from app.tasks.library_import import run_music_scan

    response = await client.post("/library-import/music/scan", json={"directory_path": directory})
    assert response.status_code == 202, response.text
    jobId = response.json()["job_id"]
    runTask(run_music_scan, jobId)
    return (await client.get(f"/library-import/jobs/{jobId}")).json()


async def scan(client, directory):
    job = await scanJob(client, directory)
    assert job["status"] == "completed", job
    return job["result"]


def importBody(directory, albums, rootFolders, copyMode="copy", **extra):
    return {
        "directory_path": directory,
        "albums": albums,
        "root_folder_path": rootFolders["music"]["root"],
        "copy_mode": copyMode,
        **extra,
    }


async def importJob(client, body, expectStatus=202):
    """Start an import job, run it and return the finished job, or the refusal when one is expected."""
    from app.tasks.library_import import run_music_import

    response = await client.post("/library-import/music/import", json=body)
    assert response.status_code == expectStatus, response.text
    if expectStatus != 202:
        return response.json()
    jobId = response.json()["job_id"]
    runTask(run_music_import, jobId)
    return (await client.get(f"/library-import/jobs/{jobId}")).json()


def albumPayload(album):
    return {"deezer_album_id": album["match"]["deezer_id"], "files": album["files"]}


def matchedBy(result, deezerId):
    return next(album for album in result["albums"] if album["match"] and album["match"]["deezer_id"] == deezerId)


async def test_a_scan_groups_files_into_albums_matches_them_and_reports_progress(
    systemAdminClient, pool, rootFolders, fakeDeezer, cleanMusic, sources
):
    stray = firstAlbumFiles(sources)[2]
    secondAlbumFiles(sources)
    writeAudio(os.path.join(sources, "loose", "untitled.flac"))

    job = await scanJob(systemAdminClient, sources)
    assert job["status"] == "completed"
    assert job["progress"]["files_total"] == 6 and job["progress"]["files_scanned"] == 6
    assert job["progress"]["albums_total"] == 3 and job["progress"]["albums_matched"] == 3
    body = job["result"]
    assert body["scanned_count"] == 6 and body["album_count"] == 3
    assert body["matched_count"] == 2 and body["unmatched_count"] == 1

    first = matchedBy(body, FIRST_ALBUM_ID)
    assert first["artist"] == ARTIST["name"] and first["album"] == "First Record"
    assert first["match"]["year"] == 2015 and first["match"]["cover"] == "cm.jpg"
    assert first["matched_track_count"] == 2 and first["total_track_count"] == 3
    assert first["unmatched_files"] == [stray]

    # Untagged files take their details from the folder and file names.
    second = matchedBy(body, SECOND_ALBUM_ID)
    assert second["artist"] == ARTIST["name"] and second["year"] == 2015
    assert [track["title"] for track in second["tracks"]] == ["Alpha", "Beta"]


async def test_a_scan_skips_files_the_library_tracks(
    systemAdminClient, pool, rootFolders, fakeDeezer, cleanMusic, sources
):
    files = secondAlbumFiles(sources)
    await pool.execute(
        "INSERT INTO media_files (media_type, media_id, file_path, file_name) VALUES ('album', 0, $1, 'x')", files[0]
    )
    try:
        body = await scan(systemAdminClient, sources)
    finally:
        await pool.execute("DELETE FROM media_files WHERE file_path = $1", files[0])
    assert body["skipped_count"] == 1 and body["scanned_count"] == 1


async def test_a_rescan_after_a_copy_import_flags_the_album_as_in_the_library(
    systemAdminClient, pool, rootFolders, fakeDeezer, cleanMusic, sources
):
    secondAlbumFiles(sources)
    album = (await scan(systemAdminClient, sources))["albums"][0]
    assert album["in_library"] is False

    job = await importJob(systemAdminClient, importBody(sources, [albumPayload(album)], rootFolders))
    assert job["result"]["success_count"] == 2

    rescanned = (await scan(systemAdminClient, sources))["albums"][0]
    assert rescanned["in_library"] is True
    response = await systemAdminClient.post(
        "/library-import/music/match", json={"deezer_album_id": SECOND_ALBUM_ID, "files": rescanned["files"]}
    )
    assert response.status_code == 200, response.text
    assert response.json()["in_library"] is True


async def test_a_compilation_folder_stays_one_album(
    systemAdminClient, pool, rootFolders, fakeDeezer, cleanMusic, sources
):
    from mutagen.flac import FLAC

    folder = os.path.join(sources, "Party Hits")
    # Tags with a track artist and no album artist, as many compilation rips carry.
    for number, (artist, title) in enumerate([("Singer", "Hit One"), ("Band", "Hit Two")], start=1):
        audio = FLAC(writeAudio(os.path.join(folder, f"0{number}.flac")))
        audio.update({"artist": artist, "album": "Party Hits", "title": title, "tracknumber": str(number)})
        audio.save()
    body = await scan(systemAdminClient, sources)
    assert body["album_count"] == 1
    album = body["albums"][0]
    assert album["compilation"] and album["artist"] == "Various Artists"
    assert album["match"]["deezer_id"] == COMPILATION_ID and album["matched_track_count"] == 2
    assert fakeDeezer == ["Party Hits"]

    job = await importJob(systemAdminClient, importBody(sources, [albumPayload(album)], rootFolders))
    assert job["result"]["success_count"] == 2
    assert os.path.isdir(os.path.join(rootFolders["music"]["root"], "Various Artists", "Party Hits (2015)"))


async def test_choosing_another_album_rematches_the_files(
    systemAdminClient, rootFolders, fakeDeezer, cleanMusic, sources
):
    files = secondAlbumFiles(sources)
    album = (await scan(systemAdminClient, sources))["albums"][0]
    response = await systemAdminClient.post(
        "/library-import/music/match", json={"deezer_album_id": FIRST_ALBUM_ID, "files": album["files"]}
    )
    assert response.status_code == 200, response.text
    rematched = response.json()
    assert rematched["match"]["deezer_id"] == FIRST_ALBUM_ID
    assert rematched["matched_track_count"] == 0 and rematched["unmatched_files"] == files

    missing = await systemAdminClient.post(
        "/library-import/music/match", json={"deezer_album_id": UNKNOWN_ALBUM_ID, "files": album["files"]}
    )
    assert missing.status_code == 404

    search = await systemAdminClient.get("/library-import/music/search", params={"query": "First Record"})
    assert [candidate["deezer_id"] for candidate in search.json()] == [FIRST_ALBUM_ID]


async def test_an_import_copies_files_to_their_track_names_and_records_them(
    systemAdminClient, pool, rootFolders, fakeDeezer, cleanMusic, sources
):
    originals = firstAlbumFiles(sources)
    album = matchedBy(await scan(systemAdminClient, sources), FIRST_ALBUM_ID)

    job = await importJob(systemAdminClient, importBody(sources, [albumPayload(album)], rootFolders))
    assert job["status"] == "completed"
    assert job["progress"]["files_total"] == 3 and job["progress"]["files_imported"] == 2
    assert job["progress"]["files_processed"] == 3
    body = job["result"]
    assert body["success_count"] == 2 and body["failed_count"] == 0
    assert body["skipped_count"] == 1 and body["skipped_items"][0]["file"] == originals[2]

    albumFolder = os.path.join(rootFolders["music"]["root"], ARTIST["name"], "First Record (2015)")
    assert sorted(os.listdir(albumFolder)) == ["01 - Opening.flac", "02 - Middle.flac"]
    assert all(os.path.exists(source) for source in originals)

    albumRow = await pool.fetchrow("SELECT * FROM albums WHERE deezer_id = $1", FIRST_ALBUM_ID)
    # Two of three tracks have a file, so the album is still wanted. It is not monitored, so nothing searches for it.
    assert albumRow["status"] == "wanted" and albumRow["has_file"] and not albumRow["monitored"]
    assert albumRow["file_path"] == albumFolder
    assert albumRow["root_folder_id"] == rootFolders["music"]["id"]
    assert albumRow["quality_detected"]
    tracks = await pool.fetch(
        "SELECT title, has_file, file_path, file_size, disk_number, track_position, isrc FROM tracks "
        "WHERE album_id = $1 ORDER BY track_position",
        albumRow["id"],
    )
    assert [(t["title"], t["has_file"]) for t in tracks] == [("Opening", True), ("Middle", True), ("Closing", False)]
    assert [t["isrc"] for t in tracks] == [f"TEST{FIRST_ALBUM_ID}{index}" for index in range(3)]
    assert tracks[0]["file_path"] == os.path.join(albumFolder, "01 - Opening.flac")
    assert tracks[0]["file_size"] == os.path.getsize(tracks[0]["file_path"])
    assert albumRow["file_size"] == tracks[0]["file_size"] + tracks[1]["file_size"]
    quality = await pool.fetchval("SELECT quality FROM media_files WHERE file_path = $1", tracks[0]["file_path"])
    assert quality
    artist = await pool.fetchrow(
        "SELECT has_files, monitored, root_folder_id FROM artists WHERE deezer_id = $1", ARTIST["id"]
    )
    # A new artist is not monitored, so its new releases are not added and downloaded.
    assert artist["has_files"] and not artist["monitored"]
    assert artist["root_folder_id"] == rootFolders["music"]["id"]

    # The copies are tracked now, so a second import of the same files skips them.
    again = await importJob(
        systemAdminClient,
        importBody(
            rootFolders["music"]["root"],
            [{"deezer_album_id": FIRST_ALBUM_ID, "files": [{"file_path": tracks[0]["file_path"]}]}],
            rootFolders,
        ),
    )
    assert again["result"]["skipped_items"] == [{"file": tracks[0]["file_path"], "reason": "Already in the library"}]


async def test_a_full_album_is_completed_and_monitoring_follows_the_request(
    systemAdminClient, pool, rootFolders, fakeDeezer, cleanMusic, sources
):
    secondAlbumFiles(sources)
    album = (await scan(systemAdminClient, sources))["albums"][0]
    job = await importJob(
        systemAdminClient,
        importBody(sources, [albumPayload(album)], rootFolders, monitored=True, artist_monitored=True),
    )
    assert job["result"]["success_count"] == 2
    albumRow = await pool.fetchrow("SELECT status, monitored FROM albums WHERE deezer_id = $1", SECOND_ALBUM_ID)
    assert albumRow["status"] == "completed" and albumRow["monitored"]
    assert await pool.fetchval("SELECT monitored FROM artists WHERE deezer_id = $1", ARTIST["id"])


async def test_a_double_album_is_matched_and_named_by_disc(
    systemAdminClient, pool, rootFolders, fakeDeezer, cleanMusic, sources
):
    folder = os.path.join(sources, ARTIST["name"], "Double Record (2015)")
    writeAudio(os.path.join(folder, "CD1", "01 - Side One.flac"))
    writeAudio(os.path.join(folder, "CD2", "01 - Side Two.flac"))
    album = (await scan(systemAdminClient, sources))["albums"][0]
    assert [(t["disc"], t["position"]) for t in album["tracks"]] == [(1, 1), (2, 1)]
    job = await importJob(systemAdminClient, importBody(sources, [albumPayload(album)], rootFolders))
    assert job["result"]["success_count"] == 2
    albumFolder = os.path.join(rootFolders["music"]["root"], ARTIST["name"], "Double Record (2015)")
    assert sorted(os.listdir(albumFolder)) == ["01-01 - Side One.flac", "02-01 - Side Two.flac"]
    discs = await pool.fetch(
        "SELECT disk_number FROM tracks WHERE deezer_id = ANY($1) ORDER BY disk_number",
        [track["id"] for track in ALBUMS[DOUBLE_ALBUM_ID][1]],
    )
    assert [row["disk_number"] for row in discs] == [1, 2]


async def test_an_album_with_files_keeps_its_folder(
    systemAdminClient, pool, rootFolders, fakeDeezer, cleanMusic, sources
):
    alpha, beta = secondAlbumFiles(sources)
    album = (await scan(systemAdminClient, sources))["albums"][0]
    first = {"deezer_album_id": SECOND_ALBUM_ID, "files": [f for f in album["files"] if f["file_path"] == alpha]}
    await importJob(systemAdminClient, importBody(sources, [first], rootFolders))

    # The album's folder now lives elsewhere in the library.
    elsewhere = os.path.join(rootFolders["music"]["root"], "Moved Album")
    os.makedirs(elsewhere)
    await pool.execute("UPDATE albums SET file_path = $1 WHERE deezer_id = $2", elsewhere, SECOND_ALBUM_ID)

    second = {"deezer_album_id": SECOND_ALBUM_ID, "files": [f for f in album["files"] if f["file_path"] == beta]}
    job = await importJob(systemAdminClient, importBody(sources, [second], rootFolders))
    assert job["result"]["imported_items"][0]["file_path"] == os.path.join(elsewhere, "02 - Beta.flac")
    row = await pool.fetchrow("SELECT status, file_path FROM albums WHERE deezer_id = $1", SECOND_ALBUM_ID)
    assert row["file_path"] == elsewhere and row["status"] == "completed"


async def test_a_failing_album_leaves_the_other_albums_imported(
    systemAdminClient, pool, rootFolders, fakeDeezer, cleanMusic, sources
):
    firstAlbumFiles(sources)
    moved = secondAlbumFiles(sources)
    result = await scan(systemAdminClient, sources)
    first, second = matchedBy(result, FIRST_ALBUM_ID), matchedBy(result, SECOND_ALBUM_ID)

    job = await importJob(
        systemAdminClient,
        importBody(
            sources,
            [{"deezer_album_id": UNKNOWN_ALBUM_ID, "files": first["files"]}, albumPayload(second)],
            rootFolders,
            copyMode="move",
        ),
    )
    body = job["result"]
    assert body["success_count"] == 2 and body["failed_count"] == 3
    assert {item["file"] for item in body["failed_items"]} == {f["file_path"] for f in first["files"]}
    assert all("Deezer" in item["error"] for item in body["failed_items"])
    assert not any(os.path.exists(source) for source in moved)
    assert all(os.path.exists(f["file_path"]) for f in first["files"])
    assert await pool.fetchval("SELECT count(*) FROM albums WHERE deezer_id = $1", SECOND_ALBUM_ID) == 1
    assert await pool.fetchval("SELECT count(*) FROM albums WHERE deezer_id = $1", UNKNOWN_ALBUM_ID) == 0


async def test_a_file_that_fails_to_place_is_reported_and_its_album_rolls_back(
    systemAdminClient, pool, rootFolders, fakeDeezer, cleanMusic, sources
):
    originals = secondAlbumFiles(sources)
    album = (await scan(systemAdminClient, sources))["albums"][0]
    for source in originals:
        os.remove(source)
    job = await importJob(systemAdminClient, importBody(sources, [albumPayload(album)], rootFolders))
    body = job["result"]
    assert body["success_count"] == 0 and body["failed_count"] == 2
    assert await pool.fetchval("SELECT count(*) FROM albums WHERE deezer_id = $1", SECOND_ALBUM_ID) == 0


async def test_an_existing_library_file_is_never_replaced(
    systemAdminClient, pool, rootFolders, fakeDeezer, cleanMusic, sources
):
    secondAlbumFiles(sources)
    album = (await scan(systemAdminClient, sources))["albums"][0]
    taken = os.path.join(rootFolders["music"]["root"], ARTIST["name"], "Second Record (2015)", "01 - Alpha.flac")
    os.makedirs(os.path.dirname(taken))
    with open(taken, "wb") as handle:
        handle.write(b"keep")
    body = (await importJob(systemAdminClient, importBody(sources, [albumPayload(album)], rootFolders)))["result"]
    assert body["success_count"] == 1 and body["failed_count"] == 1
    assert "already exists" in body["failed_items"][0]["error"]
    with open(taken, "rb") as handle:
        assert handle.read() == b"keep"


async def test_a_move_that_fails_after_copying_leaves_no_copy_and_can_be_retried(
    systemAdminClient, pool, rootFolders, fakeDeezer, cleanMusic, sources, monkeypatch
):
    from app.services.file_manager import FileManager

    originals = secondAlbumFiles(sources)
    album = (await scan(systemAdminClient, sources))["albums"][0]
    realOrganize = FileManager.organize_file

    def copyThenFail(self, source_path, destination_path, operation="move"):
        os.makedirs(os.path.dirname(destination_path), exist_ok=True)
        shutil.copy2(source_path, destination_path)
        raise PermissionError(f"Cannot remove {source_path}")

    monkeypatch.setattr(FileManager, "organize_file", copyThenFail)
    failed = await importJob(
        systemAdminClient, importBody(sources, [albumPayload(album)], rootFolders, copyMode="move")
    )
    assert failed["result"]["failed_count"] == 2
    assert all(os.path.exists(source) for source in originals)
    assert os.listdir(rootFolders["music"]["root"]) == []

    monkeypatch.setattr(FileManager, "organize_file", realOrganize)
    retried = await importJob(
        systemAdminClient, importBody(sources, [albumPayload(album)], rootFolders, copyMode="move")
    )
    assert retried["result"]["success_count"] == 2


async def test_a_move_out_of_a_read_only_folder_is_reported_clearly(
    systemAdminClient, pool, rootFolders, fakeDeezer, cleanMusic, sources
):
    originals = secondAlbumFiles(sources)
    album = (await scan(systemAdminClient, sources))["albums"][0]
    os.chmod(os.path.dirname(originals[0]), 0o555)
    body = (
        await importJob(systemAdminClient, importBody(sources, [albumPayload(album)], rootFolders, copyMode="move"))
    )["result"]
    assert body["failed_count"] == 2
    assert all("Import with copy instead" in item["error"] for item in body["failed_items"])
    assert os.listdir(rootFolders["music"]["root"]) == []


async def test_import_files_must_be_inside_the_scanned_directory(
    systemAdminClient, rootFolders, fakeDeezer, cleanMusic, sources, tmp_path
):
    outside = writeAudio(str(tmp_path / "elsewhere" / "01 - Alpha.flac"))
    body = importBody(sources, [{"deezer_album_id": SECOND_ALBUM_ID, "files": [{"file_path": outside}]}], rootFolders)
    refusal = await importJob(systemAdminClient, body, expectStatus=400)
    assert "outside the scanned directory" in refusal["detail"]


async def test_a_move_from_a_download_folder_is_refused_and_a_copy_is_allowed(
    systemAdminClient, pool, rootFolders, fakeDeezer, cleanMusic
):
    downloads = rootFolders["music"]["downloads"]
    secondAlbumFiles(downloads)
    album = (await scan(systemAdminClient, downloads))["albums"][0]
    refusal = await importJob(
        systemAdminClient,
        importBody(downloads, [albumPayload(album)], rootFolders, copyMode="move"),
        expectStatus=400,
    )
    assert "still be seeding" in refusal["detail"]
    copied = await importJob(systemAdminClient, importBody(downloads, [albumPayload(album)], rootFolders))
    assert copied["result"]["success_count"] == 2


async def test_two_imports_over_the_same_files_are_not_active_at_once(
    systemAdminClient, pool, rootFolders, fakeDeezer, cleanMusic, sources
):
    secondAlbumFiles(sources)
    album = (await scan(systemAdminClient, sources))["albums"][0]
    activeId = await pool.fetchval(
        "INSERT INTO library_import_jobs (kind, status, directory_path) VALUES ('music_import', 'running', $1) "
        "RETURNING id",
        os.path.dirname(sources),
    )
    refusal = await importJob(
        systemAdminClient, importBody(sources, [albumPayload(album)], rootFolders), expectStatus=409
    )
    assert f"Import job {activeId}" in refusal["detail"]

    # A job that stopped reporting long ago no longer blocks the folder.
    await pool.execute("UPDATE library_import_jobs SET updated_at = NOW() - INTERVAL '1 day' WHERE id = $1", activeId)
    job = await importJob(systemAdminClient, importBody(sources, [albumPayload(album)], rootFolders))
    assert job["status"] == "completed"


async def test_a_queued_job_cancelled_before_it_runs_does_nothing(
    systemAdminClient, pool, rootFolders, fakeDeezer, cleanMusic, sources
):
    from app.tasks.library_import import run_music_import

    secondAlbumFiles(sources)
    album = (await scan(systemAdminClient, sources))["albums"][0]
    started = await systemAdminClient.post(
        "/library-import/music/import", json=importBody(sources, [albumPayload(album)], rootFolders)
    )
    jobId = started.json()["job_id"]
    cancelled = (await systemAdminClient.post(f"/library-import/jobs/{jobId}/cancel")).json()
    assert cancelled["status"] == "cancelled"
    runTask(run_music_import, jobId)
    assert (await systemAdminClient.get(f"/library-import/jobs/{jobId}")).json()["status"] == "cancelled"
    assert await pool.fetchval("SELECT count(*) FROM albums WHERE deezer_id = $1", SECOND_ALBUM_ID) == 0


async def test_a_running_import_stops_after_the_album_it_is_on(
    systemAdminClient, pool, rootFolders, fakeDeezer, cleanMusic, sources, monkeypatch
):
    from app.services import library_import_jobs

    firstAlbumFiles(sources)
    secondAlbumFiles(sources)
    result = await scan(systemAdminClient, sources)
    albums = [albumPayload(matchedBy(result, FIRST_ALBUM_ID)), albumPayload(matchedBy(result, SECOND_ALBUM_ID))]
    checks = []

    async def cancelAfterFirstAlbum(conn, jobId):
        checks.append(jobId)
        return len(checks) > 1

    monkeypatch.setattr(library_import_jobs, "isCancelRequested", cancelAfterFirstAlbum)
    job = await importJob(systemAdminClient, importBody(sources, albums, rootFolders))
    assert job["status"] == "cancelled"
    assert job["result"]["success_count"] == 2 and job["result"]["cancelled"]
    assert await pool.fetchval("SELECT count(*) FROM albums WHERE deezer_id = $1", FIRST_ALBUM_ID) == 1
    assert await pool.fetchval("SELECT count(*) FROM albums WHERE deezer_id = $1", SECOND_ALBUM_ID) == 0


async def test_the_destination_must_be_a_music_root_folder(
    systemAdminClient, rootFolders, fakeDeezer, cleanMusic, sources
):
    refusal = await importJob(
        systemAdminClient,
        {"directory_path": sources, "albums": [], "root_folder_path": rootFolders["movies"]["root"]},
        expectStatus=400,
    )
    assert "music root folders" in refusal["detail"]
    missing = await systemAdminClient.post(
        "/library-import/music/scan", json={"directory_path": os.path.join(sources, "nowhere")}
    )
    assert missing.status_code == 404


async def test_the_estimate_counts_audio_files_for_music(systemAdminClient, rootFolders, sources):
    secondAlbumFiles(sources)
    response = await systemAdminClient.get(
        "/library-import/estimate", params={"directory_path": sources, "media_type": "music"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["audio_file_count"] == 2


# Rolling back placed files


async def importSecondAlbum(client, rootFolders, sources, copyMode):
    album = (await scan(client, sources))["albums"][0]
    return (await importJob(client, importBody(sources, [albumPayload(album)], rootFolders, copyMode=copyMode)))[
        "result"
    ]


async def test_a_moved_file_whose_rows_fail_goes_back_to_its_original_path(
    systemAdminClient, pool, rootFolders, fakeDeezer, cleanMusic, monkeypatch, sources
):
    from app.services import music_import_apply

    originals = secondAlbumFiles(sources)
    realStore = music_import_apply.media_files.store

    async def failingStore(conn, mediaType, mediaId, path, attrs):
        if path.endswith("01 - Alpha.flac"):
            raise RuntimeError("store failed")
        return await realStore(conn, mediaType, mediaId, path, attrs)

    monkeypatch.setattr(music_import_apply.media_files, "store", failingStore)
    body = await importSecondAlbum(systemAdminClient, rootFolders, sources, "move")

    assert body["success_count"] == 1 and body["failed_count"] == 1
    assert body["failed_items"][0] == {"file": originals[0], "error": "store failed"}
    albumFolder = os.path.join(rootFolders["music"]["root"], ARTIST["name"], "Second Record (2015)")
    assert os.path.exists(originals[0]) and not os.path.exists(originals[1])
    assert os.listdir(albumFolder) == ["02 - Beta.flac"]
    tracks = await pool.fetch(
        "SELECT t.title, t.has_file FROM tracks t JOIN albums a ON a.id = t.album_id "
        "WHERE a.deezer_id = $1 ORDER BY t.track_position",
        SECOND_ALBUM_ID,
    )
    assert [(t["title"], t["has_file"]) for t in tracks] == [("Alpha", False), ("Beta", True)]


@pytest.mark.parametrize("copyMode", ["move", "copy"])
async def test_an_album_that_rolls_back_puts_every_placed_file_back(
    systemAdminClient, pool, rootFolders, fakeDeezer, cleanMusic, monkeypatch, copyMode, sources
):
    from app.services import music_import_apply

    originals = secondAlbumFiles(sources)
    contents = {source: open(source, "rb").read() for source in originals}

    async def failingFinish(*args, **kwargs):
        raise RuntimeError("finish failed")

    monkeypatch.setattr(music_import_apply, "finishAlbum", failingFinish)
    body = await importSecondAlbum(systemAdminClient, rootFolders, sources, copyMode)

    assert body["success_count"] == 0 and body["failed_count"] == 2
    assert {item["file"] for item in body["failed_items"]} == set(originals)
    assert all(item["error"] == "finish failed" for item in body["failed_items"])
    for source in originals:
        with open(source, "rb") as handle:
            assert handle.read() == contents[source]
    assert os.listdir(rootFolders["music"]["root"]) == []
    assert await pool.fetchval("SELECT count(*) FROM albums WHERE deezer_id = $1", SECOND_ALBUM_ID) == 0


async def test_a_cancelled_album_import_puts_its_files_back(
    conn, pool, rootFolders, fakeDeezer, cleanMusic, monkeypatch, sources
):
    from app.services import music_import, music_import_apply
    from app.services.file_manager import FileManager

    originals = secondAlbumFiles(sources)
    files = [music_import.scanFile(path) for path in originals]

    async def cancelledFinish(*args, **kwargs):
        raise asyncio.CancelledError()

    monkeypatch.setattr(music_import_apply, "finishAlbum", cancelledFinish)
    options = music_import_apply.ImportOptions(
        rootFolderId=rootFolders["music"]["id"],
        rootPath=rootFolders["music"]["root"],
        operation="move",
        mediaProfileId=None,
        monitored=False,
        artistMonitored=False,
        fileManager=FileManager(),
        trackedPaths=set(),
    )
    with pytest.raises(asyncio.CancelledError):
        await music_import_apply.importAlbum(conn, SECOND_ALBUM_ID, files, options)
    assert all(os.path.exists(source) for source in originals)
    assert os.listdir(rootFolders["music"]["root"]) == []
    assert await pool.fetchval("SELECT count(*) FROM albums WHERE deezer_id = $1", SECOND_ALBUM_ID) == 0


@pytest.mark.parametrize(
    "method, path, body",
    [
        ("post", "/library-import/music/scan", {"directory_path": "/"}),
        ("post", "/library-import/music/match", {"deezer_album_id": 1, "files": [{"file_path": "/a.flac"}]}),
        ("get", "/library-import/music/search?query=x", None),
        ("post", "/library-import/music/import", {"directory_path": "/", "albums": [], "root_folder_path": "/"}),
        ("get", "/library-import/jobs/1", None),
        ("post", "/library-import/jobs/1/cancel", None),
        ("get", "/library-import/estimate?directory_path=/&media_type=music", None),
    ],
)
async def test_music_import_needs_system_admin(adminUser, method, path, body):
    async with clientWith(adminUser, ["music.view", "music.manage"]) as client:
        kwargs = {"json": body} if body is not None else {}
        response = await getattr(client, method)(path, **kwargs)
    assert response.status_code == 403, response.text
