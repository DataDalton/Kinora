"""
The backfill that links older library videos to their torrents, against small files in a temporary folder. A hardlink
or a same size file in a torrent's content proves the download, the records alone decide only when nothing else is
left, and every file whose download is not certain stays unlinked. A second run changes nothing.
"""

import os
import uuid

import pytest

from app.services.library_tie_ins import release_backfill
from app.tasks import library_tie_ins as tieInTasks


def hashOf(label: str) -> str:
    return uuid.uuid5(uuid.NAMESPACE_OID, label).hex + "0" * 8


def write(path, content: bytes) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(content)
    return str(path)


@pytest.fixture
async def txConn(pool):
    """A connection inside a transaction that is rolled back after the test."""
    async with pool.acquire() as connection:
        transaction = connection.transaction()
        await transaction.start()
        try:
            await connection.execute("DELETE FROM app_settings WHERE key = $1", release_backfill.STATE_KEY)
            yield connection
        finally:
            await transaction.rollback()


@pytest.fixture
def folders(tmp_path):
    library = tmp_path / "library"
    downloads = tmp_path / "downloads"
    library.mkdir()
    downloads.mkdir()
    return {"library": library, "downloads": downloads}


async def addRoot(conn, folders) -> int:
    return await conn.fetchval(
        "INSERT INTO root_folders (media_type, name, root_path, download_path) VALUES ('movies', $1, $2, $3) RETURNING id",
        f"Backfill {uuid.uuid4().hex[:6]}",
        str(folders["library"]),
        str(folders["downloads"]),
    )


async def addMovie(conn, title: str) -> int:
    return await conn.fetchval(
        "INSERT INTO movies (title, status, monitored, has_file) VALUES ($1, 'completed', false, true) RETURNING id",
        title,
    )


async def addShow(conn, title: str) -> int:
    return await conn.fetchval(
        "INSERT INTO shows (title, status, monitored) VALUES ($1, 'continuing', false) RETURNING id", title
    )


async def addEpisode(conn, showId: int, number: int, path: str) -> int:
    return await conn.fetchval(
        "INSERT INTO episodes (show_id, season_number, episode_number, monitored, has_file, file_path) "
        "VALUES ($1, 1, $2, false, true, $3) RETURNING id",
        showId,
        number,
        path,
    )


async def addDownload(conn, mediaType, mediaId, title, rootId=None, size=None, episodeIds=None, status="completed"):
    torrentHash = hashOf(f"{mediaType}{mediaId}{title}")
    await conn.execute(
        """
        INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status, size,
                                      completed_at, root_folder_id, episode_ids)
        VALUES ($1, $2, $3, $4, 'test', $5, $6, NOW(), $7, $8)
        """,
        mediaId,
        mediaType,
        torrentHash.upper(),
        title,
        status,
        size,
        rootId,
        episodeIds,
    )
    return torrentHash


async def addFile(conn, mediaType, mediaId, path) -> int:
    return await conn.fetchval(
        "INSERT INTO media_files (media_type, media_id, file_path, file_size) VALUES ($1, $2, $3, $4) RETURNING id",
        mediaType,
        mediaId,
        path,
        os.path.getsize(path),
    )


async def linkOf(conn, path):
    return await conn.fetchval("SELECT info_hash FROM release_files WHERE file_path = $1", path)


async def test_a_hardlink_picks_the_download_among_several(txConn, folders):
    rootId = await addRoot(txConn, folders)
    movieId = await addMovie(txConn, "Hardlinked")
    source = write(folders["downloads"] / "Hardlinked.2020.1080p" / "Hardlinked.mkv", b"x" * 300)
    write(folders["downloads"] / "Hardlinked.2020.720p" / "Hardlinked.mkv", b"x" * 300)
    library = str(folders["library"] / "Hardlinked (2020).mkv")
    os.link(source, library)
    right = await addDownload(txConn, "movie", movieId, "Hardlinked.2020.1080p", rootId)
    await addDownload(txConn, "movie", movieId, "Hardlinked.2020.720p", rootId)
    await addFile(txConn, "movie", movieId, library)

    result = await release_backfill.runPass(txConn, budgetSeconds=60)

    # Both downloads hold a file of the same size, and only the hardlink tells them apart.
    assert result["status"] == "done" and result["linked"] >= 1
    assert await linkOf(txConn, library) == right


async def test_a_copy_is_matched_by_size_and_other_content_rules_a_download_out(txConn, folders):
    rootId = await addRoot(txConn, folders)
    movieId = await addMovie(txConn, "Copied")
    write(folders["downloads"] / "Copied.2021.WEB" / "Copied.mkv", b"y" * 500)
    write(folders["downloads"] / "Copied.2021.Other.mkv", b"y" * 10)
    library = write(folders["library"] / "Copied (2021).mkv", b"y" * 500)
    right = await addDownload(txConn, "movie", movieId, "Copied.2021.WEB", rootId)
    await addDownload(txConn, "movie", movieId, "Copied.2021.Other", rootId, status="removed")
    await addFile(txConn, "movie", movieId, library)

    await release_backfill.runPass(txConn, budgetSeconds=60)

    assert await linkOf(txConn, library) == right


async def test_two_downloads_with_matching_content_stay_unlinked(txConn, folders):
    rootId = await addRoot(txConn, folders)
    movieId = await addMovie(txConn, "Twice")
    write(folders["downloads"] / "Twice.A" / "Twice.mkv", b"z" * 400)
    write(folders["downloads"] / "Twice.B" / "Twice.mkv", b"z" * 400)
    library = write(folders["library"] / "Twice.mkv", b"z" * 400)
    await addDownload(txConn, "movie", movieId, "Twice.A", rootId)
    await addDownload(txConn, "movie", movieId, "Twice.B", rootId)
    await addFile(txConn, "movie", movieId, library)

    result = await release_backfill.runPass(txConn, budgetSeconds=60)

    assert result["ambiguous"] >= 1
    assert await linkOf(txConn, library) is None


async def test_records_decide_only_when_they_single_out_one_download(txConn, folders):
    rootId = await addRoot(txConn, folders)
    # The movie's only download, whose content was removed from disk.
    lonelyId = await addMovie(txConn, "Lonely")
    lonely = write(folders["library"] / "Lonely.mkv", b"l" * 100)
    lonelyHash = await addDownload(txConn, "movie", lonelyId, "Lonely.Gone", rootId)
    await addFile(txConn, "movie", lonelyId, lonely)
    # Two downloads of another movie, both gone from disk and neither matching the file's size.
    unsureId = await addMovie(txConn, "Unsure")
    unsure = write(folders["library"] / "Unsure.mkv", b"u" * 100)
    await addDownload(txConn, "movie", unsureId, "Unsure.One", rootId, size=999)
    await addDownload(txConn, "movie", unsureId, "Unsure.Two", rootId, size=998)
    await addFile(txConn, "movie", unsureId, unsure)
    # A movie with no download at all, such as a file from a library import.
    importedId = await addMovie(txConn, "Imported")
    imported = write(folders["library"] / "Imported.mkv", b"i" * 100)
    await addFile(txConn, "movie", importedId, imported)

    result = await release_backfill.runPass(txConn, budgetSeconds=60)

    assert await linkOf(txConn, lonely) == lonelyHash
    assert await linkOf(txConn, unsure) is None
    assert await linkOf(txConn, imported) is None
    assert result["linked"] >= 1 and result["ambiguous"] >= 1 and result["unmatched"] >= 1


async def test_episodes_follow_the_downloads_that_list_them(txConn, folders):
    rootId = await addRoot(txConn, folders)
    showId = await addShow(txConn, "Backfill Show")
    first = write(folders["library"] / "Show" / "S01E01.mkv", b"1" * 120)
    second = write(folders["library"] / "Show" / "S01E02.mkv", b"2" * 130)
    episodeOne = await addEpisode(txConn, showId, 1, first)
    episodeTwo = await addEpisode(txConn, showId, 2, second)
    # Content of both is gone, so the episode lists decide.
    oneHash = await addDownload(txConn, "show", showId, "Show.S01E01", rootId, episodeIds=[episodeOne])
    twoHash = await addDownload(txConn, "show", showId, "Show.S01E02", rootId, episodeIds=[episodeTwo])
    await addFile(txConn, "show", showId, first)
    await addFile(txConn, "show", showId, second)

    await release_backfill.runPass(txConn, budgetSeconds=60)

    assert await linkOf(txConn, first) == oneHash
    assert await linkOf(txConn, second) == twoHash


async def test_a_recorded_import_is_kept_and_a_second_run_does_nothing(txConn, folders):
    rootId = await addRoot(txConn, folders)
    movieId = await addMovie(txConn, "Recorded")
    library = write(folders["library"] / "Recorded.mkv", b"r" * 100)
    await addDownload(txConn, "movie", movieId, "Recorded.Gone", rootId)
    await addFile(txConn, "movie", movieId, library)
    await txConn.execute(
        "INSERT INTO release_files (file_path, info_hash, media_type, media_id) VALUES ($1, $2, 'movie', $3)",
        library,
        "f" * 40,
        movieId,
    )

    first = await release_backfill.runPass(txConn, budgetSeconds=60)
    again = await release_backfill.runPass(txConn, budgetSeconds=60)

    assert await linkOf(txConn, library) == "f" * 40
    assert first["status"] == "done"
    assert again["status"] == "done" and "visited" not in again


async def test_a_pass_out_of_time_continues_from_its_cursor(txConn, folders):
    rootId = await addRoot(txConn, folders)
    paths = []
    for number in range(3):
        movieId = await addMovie(txConn, f"Cursor {number}")
        path = write(folders["library"] / f"Cursor{number}.mkv", bytes([number]) * 50)
        await addDownload(txConn, "movie", movieId, f"Cursor.{number}", rootId)
        await addFile(txConn, "movie", movieId, path)
        paths.append(path)

    stopped = await release_backfill.runPass(txConn, budgetSeconds=0)
    assert stopped["status"] == "partial" and stopped["visited"] == 0
    finished = await release_backfill.runPass(txConn, budgetSeconds=60, batchSize=2)

    assert finished["status"] == "done" and finished["linked"] >= 3
    for path in paths:
        assert await linkOf(txConn, path) is not None


async def test_the_task_runs_a_pass_and_is_a_scheduled_job(pool, monkeypatch):
    from app.tasks.jobs import JOBS_BY_KEY

    calls = []

    async def fakePass(conn, budgetSeconds):
        calls.append(budgetSeconds)
        return {"status": "done", "visited": 0, "linked": 0, "ambiguous": 0, "unmatched": 0}

    monkeypatch.setattr(release_backfill, "runPass", fakePass)
    result = await tieInTasks.backfillReleaseFiles(budgetSeconds=5)
    assert result["status"] == "done" and calls == [5]
    job = JOBS_BY_KEY[tieInTasks.RELEASE_BACKFILL_JOB_KEY]
    assert job.task == tieInTasks.RELEASE_BACKFILL_TASK and job.dispatched
