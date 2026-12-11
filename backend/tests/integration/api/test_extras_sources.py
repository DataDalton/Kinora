"""
Extras left in a seeding download folder. A title another importer hardlinked into the library gets the extras of
its torrent hardlinked beside it, specials released as featurettes become the special's file and play part after
part, featurettes about an episode link to it, and nothing in the download folder is ever changed. Every folder is
a temporary one, built from the Star Wars Rebels release in tests/rebelsLayout.py.
"""

import errno
import os
from datetime import date

import pytest

from app.services import extras_sources, media_extras, rename_plan, watch_progress
from tests import rebelsLayout
from tests.integration.api.librarySupport import insertRow, rootFolders
from tests.integration.api.test_media_extras import CHROME, probed, tokenOf
from tests.integration.api.watchSupport import PLAY_ALL, VIEW_ALL, account, watchApi

__all__ = ["account", "rootFolders"]

ALL = VIEW_ALL + PLAY_ALL


def link(source, destination):
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    os.link(source, destination)
    return destination


def touch(path, text="x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


async def rebelsShow(pool, rootFolders, specials=rebelsLayout.SPECIAL_TITLES, profileId=None):
    """
    The Rebels release seeding in the shows download folder, its episodes hardlinked into the library's Season 01
    folder the way Sonarr imports them, and the show's rows with season 0 as TMDB lists it.
    """
    folders = rootFolders["shows"]
    paths = rebelsLayout.build(folders["downloads"])
    showFolder = os.path.join(folders["root"], "Star Wars Rebels (2014)")
    showId = await insertRow(
        pool,
        "shows",
        title=rebelsLayout.SHOW_TITLE,
        status="downloaded",
        monitored=True,
        root_folder_id=folders["id"],
        media_profile_id=profileId,
    )
    episodeIds = {}
    for number, name in enumerate(rebelsLayout.episodeNames(), 1):
        libraryPath = link(paths[name], os.path.join(showFolder, "Season 01", name))
        episodeIds[(1, number)] = await insertRow(
            pool,
            "episodes",
            show_id=showId,
            season_number=1,
            episode_number=number,
            title=rebelsLayout.EPISODE_TITLES[number - 1],
            has_file=True,
            monitored=True,
            file_path=libraryPath,
            file_size=os.path.getsize(libraryPath),
        )
    for number, title in enumerate(specials, 1):
        episodeIds[(0, number)] = await insertRow(
            pool,
            "episodes",
            show_id=showId,
            season_number=0,
            episode_number=number,
            title=title,
            monitored=False,
            has_file=False,
        )
    torrentFolder = os.path.join(folders["downloads"], rebelsLayout.TORRENT)
    return {"id": showId, "folder": showFolder, "torrent": torrentFolder, "paths": paths, "episodes": episodeIds}


@pytest.fixture
async def cleanup(pool):
    shows = []
    yield shows
    for showId in shows:
        await pool.execute("DELETE FROM episodes WHERE show_id = $1", showId)
        await pool.execute("DELETE FROM shows WHERE id = $1", showId)


def downloadState(torrentFolder):
    """Every file under the torrent folder with its size and modification time."""
    state = {}
    for current, _dirs, files in os.walk(torrentFolder):
        for name in files:
            info = os.stat(os.path.join(current, name))
            state[os.path.join(current, name)] = (info.st_size, info.st_mtime_ns)
    return state


async def test_the_rebels_extras_are_linked_from_the_seeding_folder(pool, rootFolders, cleanup):
    show = await rebelsShow(pool, rootFolders)
    cleanup.append(show["id"])
    before = downloadState(show["torrent"])

    async with pool.acquire() as conn:
        counts = await extras_sources.refreshOwner(conn, "show", show["id"])
    assert counts["linked"] == len(rebelsLayout.EXTRAS)
    assert counts["crossDevice"] == 0

    for relative in rebelsLayout.EXTRAS:
        libraryPath = os.path.join(show["folder"], *relative.split("/"))
        assert os.path.samefile(libraryPath, show["paths"][relative]), relative
    # The torrent's files are untouched, each now with the library's link beside the download.
    assert downloadState(show["torrent"]) == before
    assert all(os.stat(path).st_nlink == 2 for path in show["paths"].values())

    # A second run finds every extra already in the library and links nothing.
    async with pool.acquire() as conn:
        again = await extras_sources.refreshOwner(conn, "show", show["id"])
    assert again["linked"] == 0 and again["added"] == 0


async def test_rebels_specials_take_their_featurettes_and_recon_links_to_episodes(pool, rootFolders, cleanup, account):
    show = await rebelsShow(pool, rootFolders)
    cleanup.append(show["id"])
    episodes = show["episodes"]
    async with pool.acquire() as conn:
        await extras_sources.refreshOwner(conn, "show", show["id"])

    specials = {
        row["episode_number"]: row
        for row in await pool.fetch(
            "SELECT episode_number, has_file, file_path FROM episodes WHERE show_id = $1 AND season_number = 0",
            show["id"],
        )
    }
    featurettes = os.path.join(show["folder"], "Featurettes")
    assert specials[1]["has_file"] and specials[1]["file_path"] == os.path.join(
        featurettes, "Spark of Rebellion - Part 1.mkv"
    )
    assert specials[2]["file_path"] == os.path.join(featurettes, "Animated Shorts", "The Machine in the Ghost.mkv")
    assert specials[3]["file_path"] is None and not specials[3]["has_file"]
    assert specials[4]["file_path"] == os.path.join(featurettes, "Animated Shorts", "Entanglement.mkv")
    # No featurette ever became a regular episode.
    regular = await pool.fetch(
        "SELECT file_path FROM episodes WHERE show_id = $1 AND season_number = 1 ORDER BY episode_number", show["id"]
    )
    assert [os.path.basename(row["file_path"]) for row in regular] == rebelsLayout.episodeNames()

    async with watchApi(pool, account, ALL) as api:
        detail = (await api.get(f"/watch/item/show/{show['id']}")).json()
    listed = [(extra["title"], extra["group"]) for extra in detail["extras"]]
    assert listed == [
        ("Rebels - The Ultimate Guide", None),
        ("Rebels Infiltrates Star Wars Celebration 2015", None),
        ("Season 2 A Look Ahead", None),
    ] + [(f"Inside {subject}", "Rebels Recon") for subject in sorted(rebelsLayout.RECON_SUBJECTS, key=str.lower)]
    episodesById = {episode["id"]: episode for season in detail["seasons"] for episode in season["episodes"]}
    assert [extra["title"] for extra in episodesById[episodes[(1, 1)]]["extras"]] == ["Inside Droids in Distress"]
    assert [extra["title"] for extra in episodesById[episodes[(0, 1)]]["extras"]] == ["Inside Spark of Rebellion"]
    assert episodesById[episodes[(1, 13)]]["extras"] == []
    assert episodesById[episodes[(0, 1)]]["playable"]


async def test_a_special_in_parts_plays_resumes_and_counts_as_one_item(pool, rootFolders, cleanup, account):
    show = await rebelsShow(pool, rootFolders)
    cleanup.append(show["id"])
    specialId = show["episodes"][(0, 1)]
    async with pool.acquire() as conn:
        await extras_sources.refreshOwner(conn, "show", show["id"])
    featurettes = os.path.join(show["folder"], "Featurettes")
    partPaths = [os.path.join(featurettes, f"Spark of Rebellion - Part {part}.mkv") for part in (1, 2)]
    partIds = [await probed(pool, path, "show", show["id"], 600.0) for path in partPaths]
    body = {"mediaType": "episode", "mediaId": specialId, "capabilities": {**CHROME, "containers": ["mp4", "mkv"]}}

    async def play(api, **extra):
        started = await api.post("/playback/sessions", json={**body, **extra})
        assert started.status_code == 200, started.text
        return started.json()

    async def report(api, session, position, ended=False):
        reported = await api.post(
            f"/playback/sessions/{session['playSessionId']}/progress",
            json={"position": position, "ended": ended},
            params={"t": tokenOf(session)},
        )
        assert reported.status_code in (200, 204), reported.text

    async def watched():
        async with pool.acquire() as conn:
            progress = await watch_progress.progressFor(conn, account["profileId"], [("episode", specialId)])
        entry = progress.get(watch_progress.itemRef("episode", specialId)) or {}
        return entry.get("watched"), entry.get("position"), entry.get("duration")

    async with watchApi(pool, account, ALL) as api:
        first = await play(api)
        assert first["fileId"] == partIds[0] and first["nextPartFileId"] == partIds[1]
        assert first["versions"] == []
        # The end of the first part is not the end of the special.
        await report(api, first, 600, ended=True)
        assert await watched() == (False, 600.0, 1200.0)

        second = await play(api, fileId=partIds[1], startPosition=0)
        assert second["nextPartFileId"] is None
        await report(api, second, 300)
        assert await watched() == (False, 900.0, 1200.0)

        resumed = await play(api)
        assert resumed["fileId"] == partIds[1] and resumed["startPosition"] == 300

        await report(api, resumed, 600, ended=True)
        assert (await watched())[0] is True
    await pool.execute("DELETE FROM watch_progress WHERE profile_id = $1", account["profileId"])
    await pool.execute("DELETE FROM media_files WHERE id = ANY($1::int[])", partIds)


async def test_a_special_with_its_own_file_lists_its_featurettes(pool, rootFolders, cleanup, account):
    show = await rebelsShow(pool, rootFolders)
    cleanup.append(show["id"])
    specialId = show["episodes"][(0, 1)]
    ownFile = touch(os.path.join(show["folder"], "Specials", "Star Wars Rebels - S00E01 - Spark of Rebellion.mkv"))
    await pool.execute("UPDATE episodes SET has_file = TRUE, file_path = $2 WHERE id = $1", specialId, ownFile)
    async with pool.acquire() as conn:
        await extras_sources.refreshOwner(conn, "show", show["id"])
        rows = await media_extras.rowsOf(conn, "show", show["id"])
    assert await pool.fetchval("SELECT file_path FROM episodes WHERE id = $1", specialId) == ownFile
    parts = [row for row in rows if row["title"].startswith("Spark of Rebellion")]
    assert [(row["title"], row["episode_id"], row["special_episode_id"]) for row in parts] == [
        ("Spark of Rebellion - Part 1", specialId, None),
        ("Spark of Rebellion - Part 2", specialId, None),
    ]
    async with watchApi(pool, account, ALL) as api:
        detail = (await api.get(f"/watch/item/show/{show['id']}")).json()
    special = next(
        episode for season in detail["seasons"] for episode in season["episodes"] if episode["id"] == specialId
    )
    assert [extra["title"] for extra in special["extras"]] == [
        "Spark of Rebellion - Part 1",
        "Spark of Rebellion - Part 2",
        "Inside Spark of Rebellion",
    ]


async def test_a_movie_rename_takes_its_extras_to_the_new_folder(pool, rootFolders):
    folders = rootFolders["movies"]
    release = os.path.join(folders["downloads"], "Wtst Rename 1999 1080p")
    making = touch(os.path.join(release, "Featurettes", "Making of.mkv"))
    oldFolder = os.path.join(folders["root"], "Old Name (1999)")
    main = touch(os.path.join(oldFolder, "Old Name (1999).mkv"), "main")
    linked = link(making, os.path.join(oldFolder, "Featurettes", "Making of.mkv"))
    trailer = touch(os.path.join(oldFolder, "Old Name (1999)-trailer.mkv"))
    neighbour = touch(os.path.join(folders["root"], "Loose Movie (2001)-trailer.mkv"))
    movieId = await insertRow(
        pool,
        "movies",
        title="Wtst Renamed",
        release_date=date(1999, 5, 1),
        status="downloaded",
        monitored=True,
        has_file=True,
        file_path=main,
        root_folder_id=folders["id"],
    )
    try:
        async with pool.acquire() as conn:
            await media_extras.indexOwner(conn, "movie", movieId)
            before = {row["title"]: row["id"] for row in await media_extras.rowsOf(conn, "movie", movieId)}
            row = dict(await conn.fetchrow("SELECT * FROM movies WHERE id = $1", movieId))
            plans = await rename_plan.buildPreview(conn, {"movie": [row]})
            entries = [
                {"mediaType": e.mediaType, "itemId": e.itemId, "oldPath": e.oldPath, "newPath": e.newPath}
                for plan in plans
                for e in plan.entries
                if e.status == rename_plan.STATUS_CHANGE
            ]
            assert len(entries) == 1
            results = await rename_plan.applyEntries(conn, entries)
            assert [result.status for result in results] == [rename_plan.STATUS_APPLIED]
            newFolder = os.path.dirname(entries[0]["newPath"])
            assert newFolder != oldFolder
            await media_extras.indexOwner(conn, "movie", movieId)
            after = await media_extras.rowsOf(conn, "movie", movieId)
        movedMaking = os.path.join(newFolder, "Featurettes", "Making of.mkv")
        assert os.path.samefile(movedMaking, making)
        assert os.path.isfile(os.path.join(newFolder, os.path.basename(trailer)))
        assert not os.path.exists(linked) and not os.path.exists(trailer)
        assert os.path.isfile(neighbour)
        assert {row["title"]: row["id"] for row in after} == before
        assert all(row["file_path"].startswith(newFolder + os.sep) for row in after)
    finally:
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


async def test_without_matching_specials_the_shorts_are_a_group(pool, rootFolders, cleanup):
    show = await rebelsShow(pool, rootFolders, specials=["Spark of Rebellion"])
    cleanup.append(show["id"])
    async with pool.acquire() as conn:
        await extras_sources.refreshOwner(conn, "show", show["id"])
        rows = await media_extras.rowsOf(conn, "show", show["id"])
    shorts = [row["title"] for row in rows if row["group_name"] == "Animated Shorts"]
    assert shorts == ["Entanglement", "Property of Ezra Bridger", "The Machine in the Ghost"]
    assert not any(row["title"].startswith("Spark of Rebellion") for row in rows)


async def test_a_download_on_another_filesystem_is_skipped_and_never_copied(pool, rootFolders, cleanup, monkeypatch):
    show = await rebelsShow(pool, rootFolders)
    cleanup.append(show["id"])

    def crossDevice(source, destination):
        raise OSError(errno.EXDEV, "Invalid cross-device link")

    monkeypatch.setattr(extras_sources.os, "link", crossDevice)
    async with pool.acquire() as conn:
        counts = await extras_sources.refreshOwner(conn, "show", show["id"])
    assert counts["linked"] == 0 and counts["crossDevice"] == len(rebelsLayout.EXTRAS)
    copied = [
        name for _current, _dirs, files in os.walk(os.path.join(show["folder"], "Featurettes")) for name in files
    ]
    assert copied == []


async def test_a_profile_without_extras_import_is_left_alone(pool, rootFolders, cleanup):
    profileId = await pool.fetchval(
        "INSERT INTO media_profiles (name, import_extra_files) VALUES ('Wtst no extras', FALSE) RETURNING id"
    )
    try:
        show = await rebelsShow(pool, rootFolders, profileId=profileId)
        cleanup.append(show["id"])
        async with pool.acquire() as conn:
            counts = await extras_sources.refreshOwner(conn, "show", show["id"])
        assert counts["linked"] == 0
        assert not os.path.exists(os.path.join(show["folder"], "Featurettes"))
    finally:
        await pool.execute("UPDATE shows SET media_profile_id = NULL WHERE media_profile_id = $1", profileId)
        await pool.execute("DELETE FROM media_profiles WHERE id = $1", profileId)


async def test_a_radarr_movie_gets_its_trailer_and_featurettes(pool, rootFolders):
    folders = rootFolders["movies"]
    release = os.path.join(folders["downloads"], "Wtst Movie 2020 1080p BluRay")
    main = touch(os.path.join(release, "Wtst.Movie.2020.1080p.BluRay.mkv"), "main")
    trailer = touch(os.path.join(release, "Wtst.Movie.2020-trailer.mkv"))
    making = touch(os.path.join(release, "Featurettes", "Making of.mkv"))
    touch(os.path.join(release, "Sample", "sample.mkv"))
    libraryMain = link(main, os.path.join(folders["root"], "Wtst Movie (2020)", "Wtst Movie (2020).mkv"))
    movieId = await insertRow(
        pool,
        "movies",
        title="Wtst Movie",
        status="downloaded",
        monitored=True,
        has_file=True,
        file_path=libraryMain,
        root_folder_id=folders["id"],
    )
    try:
        from app.tasks.media_extras import backfillLibraryExtras

        result = await backfillLibraryExtras(batchSize=500)
        assert result["status"] == "ok" and result["linked"] >= 2
        movieFolder = os.path.dirname(libraryMain)
        assert os.path.samefile(os.path.join(movieFolder, "Trailers", "Wtst.Movie.2020-trailer.mkv"), trailer)
        assert os.path.samefile(os.path.join(movieFolder, "Featurettes", "Making of.mkv"), making)
        assert not os.path.exists(os.path.join(movieFolder, "Sample"))
        kinds = await pool.fetch(
            "SELECT kind FROM media_extras WHERE owner_type = 'movie' AND owner_id = $1 ORDER BY kind", movieId
        )
        assert [row["kind"] for row in kinds] == ["featurette", "trailer"]
        checked = await pool.fetchval(
            "SELECT sources_checked_at IS NOT NULL FROM media_extra_scans WHERE owner_type = 'movie' AND owner_id = $1",
            movieId,
        )
        assert checked
    finally:
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)
