"""Seed help, re-adding library releases to qBittorrent so members can download them.

Covers the layout planner that maps a torrent's files onto renamed library files, and the
seed help passes against a fake qBittorrent and library folders under tmp_path. A release is
offered and queued from a member's question, fetched by magnet, rechecked against the library
copy and seeded, and every failure path removes the torrent without deleting a file.
"""

import json
import os
import time

import pytest

from app.services.download_clients.qbittorrent import SEED_HELP_PENDING_TAG, SEED_HELP_TAG
from app.services.mesh import peers, privacy, reports, seedhelp, serve
from tests.integration.mesh.serveSupport import meshWorld  # noqa: F401
from tests.integration.mesh.serveSupport import (
    SERVE_SWITCHES_OFF,
    FakeQb,
    build,
    newHash,
    readFile,
    store,
    writeFile,
)

WORD = "zqseedunit"
NOTHING = {"seeding": [], "downloading": [], "reseed": []}


# Layout planning


def expectLayoutError(files, candidates):
    with pytest.raises(seedhelp.LayoutError):
        seedhelp.planLayout(files, candidates)


def test_single_file_layout(tmp_path):
    movie = str(tmp_path / "Movies" / "Unit Film (2020)")
    libraryFile = os.path.join(movie, "Unit Film (2020) - 1080p.mkv")
    writeFile(libraryFile, b"v" * 700)
    writeFile(os.path.join(movie, "Unit Film (2020) - 1080p.en.srt"), b"s" * 30)
    candidates = seedhelp.candidateFiles([libraryFile])
    single = seedhelp.planLayout([{"index": 0, "name": "Unit.Film.2020.1080p.WEB-DL.mkv", "size": 700}], candidates)
    assert single.savePath == movie and single.renames == {0: "Unit Film (2020) - 1080p.mkv"} and not single.skipped
    withNfo = seedhelp.planLayout(
        [
            {"index": 0, "name": "Unit.Film/Unit.Film.mkv", "size": 700},
            {"index": 1, "name": "Unit.Film/info.nfo", "size": 12},
        ],
        candidates,
    )
    assert withNfo.skipped == [1], "a file without a library copy that holds no media is skipped"
    assert withNfo.renames == {0: "Unit Film (2020) - 1080p.mkv"}


@pytest.mark.parametrize(
    "files",
    [
        [{"index": 0, "name": "Unit.Film.mkv", "size": 701}],
        [{"index": 0, "name": "../escape.mkv", "size": 700}],
        [{"index": 0, "name": "/etc/passwd", "size": 700}],
    ],
    ids=["another size", "a path leaving the folder", "an absolute path"],
)
def test_layout_refusals(tmp_path, files):
    libraryFile = str(tmp_path / "Movies" / "Unit Film (2020)" / "Unit Film (2020) - 1080p.mkv")
    writeFile(libraryFile, b"v" * 700)
    expectLayoutError(files, seedhelp.candidateFiles([libraryFile]))


def test_layout_refuses_a_different_file_at_the_torrent_name(tmp_path):
    movie = str(tmp_path / "Movies" / "Unit Film (2020)")
    writeFile(os.path.join(movie, "Unit Film (2020) - 1080p.mkv"), b"v" * 700)
    writeFile(os.path.join(movie, "Unit.Film.2020.1080p.WEB-DL.mkv"), b"x" * 5)
    files = [{"index": 0, "name": "Unit.Film.2020.1080p.WEB-DL.mkv", "size": 700}]
    expectLayoutError(files, seedhelp.candidateFiles([os.path.join(movie, "a.mkv")]))


def test_layout_refuses_two_library_files_of_one_size(tmp_path):
    twin = str(tmp_path / "Movies" / "Twin")
    writeFile(os.path.join(twin, "a.mkv"), b"a" * 900)
    writeFile(os.path.join(twin, "b.mkv"), b"b" * 900)
    expectLayoutError(
        [{"index": 0, "name": "t.mkv", "size": 900}], seedhelp.candidateFiles([os.path.join(twin, "a.mkv")])
    )


def test_multi_file_layout_and_download_folder(tmp_path):
    season = str(tmp_path / "Shows" / "Unit Show" / "Season 01")
    for episode in (1, 2):
        writeFile(os.path.join(season, f"Unit Show - S01E0{episode}.mkv"), bytes([episode]) * (300 + episode))
    multi = seedhelp.planLayout(
        [{"index": i, "name": f"Unit.Show.S01/Unit.Show.S01E0{i + 1}.mkv", "size": 301 + i} for i in range(2)],
        seedhelp.candidateFiles([os.path.join(season, "Unit Show - S01E01.mkv")]),
    )
    assert multi.savePath == season
    assert multi.renames == {0: "Unit Show - S01E01.mkv", 1: "Unit Show - S01E02.mkv"}

    libraryFile = str(tmp_path / "Movies" / "Unit Film (2020)" / "Unit Film (2020) - 1080p.mkv")
    writeFile(libraryFile, b"v" * 700)
    download = str(tmp_path / "downloads")
    writeFile(os.path.join(download, "Unit.Film", "Unit.Film.mkv"), b"v" * 700)
    original = seedhelp.planLayout(
        [{"index": 0, "name": "Unit.Film/Unit.Film.mkv", "size": 700}],
        seedhelp.candidateFiles([libraryFile]),
        download,
    )
    assert original.source == "download" and original.savePath == download and not original.renames


# Seed help passes


class SeedWorld:
    """The mesh world with serving on, a fake qBittorrent and a library folder under tmp_path."""

    def __init__(self, world, base):
        self.world = world
        self.conn = world.conn
        self.client = FakeQb()
        self.base = base
        self.nextMediaId = 910001

    async def addRelease(self, infoHash, indexer="YTS", private=False):
        await self.conn.execute(
            "INSERT INTO releases (dedupe_key, info_hash, title, normalized_title, indexer, mesh_source, seeders, "
            "private_torrent) VALUES ($1, $1, $2, $2, $3, $4, 2, $5)",
            infoHash,
            f"{WORD} {infoHash[:6]} 1080p WEB-DL x264-GRP",
            indexer,
            "YTS" if indexer == "YTS" else None,
            private,
        )

    async def libraryRelease(self, infoHash, swarmFiles, folder, download=None, indexer="YTS", private=False):
        """A release imported into the library, with its files on disk and in media_files, and its swarm known."""
        mediaId = self.nextMediaId
        self.nextMediaId += 1
        if swarmFiles is not None:
            self.client.addSwarm(infoHash, swarmFiles)
        await self.addRelease(infoHash, indexer=indexer, private=private)
        await self.conn.execute(
            "INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status, "
            "info_hash, save_path, size) VALUES ($1, 'movie', $2, $3, $4, 'completed', $2, $5, $6)",
            mediaId,
            infoHash,
            f"{WORD} {infoHash[:6]}",
            indexer,
            download,
            sum(len(c) for _n, c in (swarmFiles or [])),
        )
        for path, content in folder:
            writeFile(path, content)
            await self.conn.execute(
                "INSERT INTO media_files (media_type, media_id, file_path, file_name) VALUES ('movie', $1, $2, $3)",
                mediaId,
                path,
                os.path.basename(path),
            )
        return mediaId

    def path(self, *parts):
        return os.path.join(self.base, *parts)

    async def runPass(self):
        settings = await reports.featureSettings(self.conn)
        overrides = await reports.kindOverrides(self.conn)
        torrents = await self.client.get_torrents()
        return await seedhelp.runPass(
            self.conn, self.client, torrents, settings, overrides, self.world.owner.publicKey
        )

    async def state(self, infoHash):
        return await self.conn.fetchrow(
            "SELECT state, detail, save_path, layout FROM mesh_seed_help WHERE info_hash = $1", infoHash
        )

    async def request(self, infoHash):
        return await seedhelp.request(self.conn, infoHash, self.world.m1, self.world.bravo.publicKey, "request")

    async def drive(self, infoHash):
        """Run passes through metadata, recheck and start, the way minutes of passes would."""
        await self.runPass()
        if infoHash in self.client.torrents:
            self.client.deliverMetadata(infoHash)
        await self.runPass()
        if infoHash in self.client.torrents and self.client.torrents[infoHash]["raw"] == "checkingDL":
            self.client.finishCheck(infoHash)
        await self.conn.execute(
            "UPDATE mesh_seed_help SET started_at = NOW() - INTERVAL '1 minute' WHERE info_hash = $1", infoHash
        )
        await self.runPass()
        return await self.state(infoHash)

    async def seedingSingle(self):
        """A single file library release driven to seeding."""
        infoHash = newHash()
        content = b"F" * 1200
        libraryFile = self.path("Movies", "Unit Seed Film (2021)", "Unit Seed Film (2021) - 1080p.mkv")
        await self.libraryRelease(infoHash, [("Unit.Seed.Film.2021.1080p.mkv", content)], [(libraryFile, content)])
        await self.request(infoHash)
        row = await self.drive(infoHash)
        assert row["state"] == "seeding", str(dict(row))
        return infoHash, libraryFile, content


@pytest.fixture
async def seedWorld(meshWorld, tmp_path):
    await meshWorld.conn.execute(SERVE_SWITCHES_OFF)
    world = SeedWorld(meshWorld, str(tmp_path))
    return world


async def seedOn(conn, **values):
    columns = {"serve_mode": "invite", "seed_help_mode": "invite", **values}
    assignments = ", ".join(f"{k} = ${i + 1}" for i, k in enumerate(columns))
    await conn.execute(f"UPDATE mesh_settings SET {assignments} WHERE id = 1", *columns.values())


async def test_a_member_question_queues_and_seeds_a_library_release(seedWorld):
    sw = seedWorld
    conn, client, m1, bravo = sw.conn, sw.client, sw.world.m1, sw.world.bravo
    single = newHash()
    content = b"F" * 1200
    film = sw.path("Movies", "Unit Seed Film (2021)")
    libraryFile = os.path.join(film, "Unit Seed Film (2021) - 1080p.mkv")
    await sw.libraryRelease(single, [("Unit.Seed.Film.2021.1080p.mkv", content)], [(libraryFile, content)])
    policy = await privacy.sharingPolicy(conn)
    assert await seedhelp.libraryHashes(conn, [single], policy, m1) == {single}

    await conn.execute("UPDATE mesh_settings SET serve_mode = 'invite'")
    assert await serve.answerWhoHas(conn, m1, bravo.publicKey, [single]) == NOTHING, "not offered with seed help off"
    await seedOn(conn)
    answer = await serve.answerWhoHas(conn, m1, bravo.publicKey, [single])
    assert answer["reseed"] == [single]
    assert (await sw.state(single))["state"] == "queued"

    row = await sw.drive(single)
    magnet, tags, stop = client.magnets[0]
    assert magnet.startswith(f"magnet:?xt=urn:btih:{single}") and stop == "MetadataReceived"
    assert SEED_HELP_PENDING_TAG in tags
    assert (
        client.filesAdded and client.filesAdded[0][1] == film and client.filesAdded[0][3] is True
    ), "re-added stopped"
    assert client.renames == [(single, "Unit.Seed.Film.2021.1080p.mkv", "Unit Seed Film (2021) - 1080p.mkv")]
    assert row["state"] == "seeding" and client.torrents[single]["raw"] == "stalledUP"
    assert client.torrents[single]["tags"] == [SEED_HELP_TAG]
    assert all(not flag for _x, flag in client.deleted) and readFile(libraryFile) == content
    assert ("down", single, seedhelp.DOWNLOAD_LIMIT) in client.limits, "a re-added torrent cannot download"
    await serve.writeOwnTorrents(conn, await client.get_torrents())
    assert (await serve.answerWhoHas(conn, m1, bravo.publicKey, [single]))["seeding"] == [single]


async def test_multi_file_and_hardlinked_releases_seed(seedWorld):
    sw = seedWorld
    conn, client = sw.conn, sw.client
    await seedOn(conn)
    season = sw.path("Shows", "Unit Seed Show", "Season 02")
    multi = newHash()
    episodes = [(f"Unit.Seed.Show.S02/Unit.Seed.Show.S02E0{i}.mkv", bytes([64 + i]) * (500 + i)) for i in (1, 2)]
    await sw.libraryRelease(
        multi,
        episodes + [("Unit.Seed.Show.S02/release.nfo", b"n" * 9)],
        [(os.path.join(season, f"Unit Seed Show - S02E0{i}.mkv"), bytes([64 + i]) * (500 + i)) for i in (1, 2)],
    )
    await sw.request(multi)
    row = await sw.drive(multi)
    layout = row["layout"] if isinstance(row["layout"], dict) else json.loads(row["layout"])
    assert row["state"] == "seeding" and layout["skipped"] == [2], str(dict(row))

    download = sw.path("downloads")
    linked = newHash()
    linkedContent = b"L" * 800
    downloadFile = os.path.join(download, "Unit.Linked", "Unit.Linked.mkv")
    linkedLibrary = sw.path("Movies", "Unit Linked (2022)", "Unit Linked (2022) - 1080p.mkv")
    writeFile(downloadFile, linkedContent)
    os.makedirs(os.path.dirname(linkedLibrary), exist_ok=True)
    os.link(downloadFile, linkedLibrary)
    mediaId = await sw.libraryRelease(linked, [("Unit.Linked/Unit.Linked.mkv", linkedContent)], [], download=download)
    await conn.execute(
        "INSERT INTO media_files (media_type, media_id, file_path, file_name) VALUES ('movie', $1, $2, 'x')",
        mediaId,
        linkedLibrary,
    )
    await sw.request(linked)
    row = await sw.drive(linked)
    assert row["state"] == "seeding" and row["save_path"] == download, str(dict(row))
    assert not any(r[0] == linked for r in client.renames), "seeds from the download folder without renames"


async def test_failures_remove_the_torrent_and_keep_files(seedWorld):
    sw = seedWorld
    conn, client = sw.conn, sw.client
    await seedOn(conn, seed_help_max_torrents=10)

    mismatch = newHash()
    mismatchPath = sw.path("Movies", "Unit Mismatch (2020)", "Unit Mismatch (2020).mkv")
    await sw.libraryRelease(mismatch, [("Unit.Mismatch.mkv", b"R" * 640)], [(mismatchPath, b"T" * 640)])
    await sw.request(mismatch)
    row = await sw.drive(mismatch)
    assert row["state"] == "failed" and mismatch not in client.torrents and "percent" in (row["detail"] or "")
    assert (mismatch, False) in client.deleted and readFile(mismatchPath) == b"T" * 640
    assert mismatch not in client.resumed, "a failed torrent never started"
    assert not await sw.request(mismatch), "a recently failed release is not offered again"

    nomatch = newHash()
    await sw.libraryRelease(
        nomatch,
        [("Unit.Nomatch.mkv", b"Q" * 333)],
        [(sw.path("Movies", "Unit Nomatch", "Unit Nomatch.mkv"), b"Q" * 334)],
    )
    await sw.request(nomatch)
    row = await sw.drive(nomatch)
    assert row["state"] == "failed" and "layout" in row["detail"]
    assert not any(f[0] == nomatch for f in client.filesAdded), "never pointed at the library"

    flagged = newHash()
    client.addSwarm(flagged, [("Unit.Flagged.mkv", b"P" * 210)], private=True)
    await sw.libraryRelease(flagged, None, [(sw.path("Movies", "Unit Flagged", "Unit Flagged.mkv"), b"P" * 210)])
    await sw.request(flagged)
    row = await sw.drive(flagged)
    assert row["state"] == "failed"
    assert await conn.fetchval("SELECT private_torrent FROM releases WHERE info_hash = $1", flagged)
    assert not any(flag for _x, flag in client.deleted), "no file was deleted"


async def test_private_releases_are_never_offered(seedWorld):
    sw = seedWorld
    conn, m1, bravo = sw.conn, sw.world.m1, sw.world.bravo
    await seedOn(conn)
    await conn.execute(
        "INSERT INTO custom_indexers (name, kind, base_url, is_private) "
        "VALUES ('Unit Seed Tracker', 'unit3d', 'https://seed.invalid', TRUE)"
    )
    privateSource, privateFlag = newHash(), newHash()
    await sw.libraryRelease(
        privateSource, [], [(sw.path("Movies", "Unit Private", "p.mkv"), b"z" * 50)], indexer="Unit Seed Tracker"
    )
    await sw.libraryRelease(privateFlag, [], [(sw.path("Movies", "Unit Private2", "q.mkv"), b"y" * 50)], private=True)
    policy = await privacy.sharingPolicy(conn)
    assert await seedhelp.libraryHashes(conn, [privateSource, privateFlag], policy, m1) == set()
    assert await serve.answerWhoHas(conn, m1, bravo.publicKey, [privateSource, privateFlag]) == NOTHING
    queued = await conn.fetchval(
        "SELECT COUNT(*) FROM mesh_seed_help WHERE info_hash = ANY($1::text[])", [privateSource, privateFlag]
    )
    assert queued == 0


async def test_cap_guard_and_stop_rules(seedWorld):
    sw = seedWorld
    conn, client = sw.conn, sw.client
    await seedOn(conn)
    single, singleFile, singleContent = await sw.seedingSingle()
    multi = newHash()
    season = sw.path("Shows", "Unit Cap Show", "Season 01")
    episodes = [(f"Unit.Cap.S01/Unit.Cap.S01E0{i}.mkv", bytes([70 + i]) * (400 + i)) for i in (1, 2)]
    await sw.libraryRelease(
        multi,
        episodes,
        [(os.path.join(season, f"Unit Cap - S01E0{i}.mkv"), c) for i, (_n, c) in zip((1, 2), episodes)],
    )
    await sw.request(multi)
    assert (await sw.drive(multi))["state"] == "seeding"
    guarded = newHash()
    guardedFile = sw.path("Movies", "Unit Guard", "Unit Guard.mkv")
    await sw.libraryRelease(guarded, [("Unit.Guard.mkv", b"G" * 150)], [(guardedFile, b"G" * 150)])
    await sw.request(guarded)
    assert (await sw.drive(guarded))["state"] == "seeding"

    await conn.execute("UPDATE mesh_settings SET seed_help_max_torrents = 3")
    capped = newHash()
    await sw.libraryRelease(
        capped, [("Unit.Capped.mkv", b"C" * 120)], [(sw.path("Movies", "Unit Capped", "Unit Capped.mkv"), b"C" * 120)]
    )
    await sw.request(capped)
    await sw.runPass()
    assert (await sw.state(capped))["state"] == "queued" and capped not in client.torrents, "past the cap it waits"

    client.torrents[guarded]["raw"] = "downloading"
    client.torrents[guarded]["download_speed"] = 5000
    await sw.runPass()
    assert (await sw.state(guarded))["state"] == "stopped" and client.torrents[guarded]["raw"].startswith("stopped")
    assert readFile(guardedFile) == b"G" * 150 and (guarded, True) not in client.deleted

    await conn.execute("UPDATE mesh_settings SET seed_help_stop_hours = 1")
    await conn.execute(
        "UPDATE mesh_seed_help SET seeding_at = NOW() - INTERVAL '2 hours' WHERE info_hash = $1", single
    )
    await sw.runPass()
    row = await sw.state(single)
    assert (
        row["state"] == "stopped" and "hour" in row["detail"] and client.torrents[single]["raw"].startswith("stopped")
    )
    assert readFile(singleFile) == singleContent and single in client.torrents, "the stop rule deletes no data"

    await conn.execute(
        "UPDATE mesh_settings SET seed_help_stop_hours = NULL, seed_help_stop_ratio = 0.5, "
        "seed_help_stop_action = 'remove'"
    )
    client.torrents[multi]["uploaded"] = 2000
    await sw.runPass()
    row = await sw.state(multi)
    assert row["state"] == "removed" and (multi, False) in client.deleted
    assert os.path.exists(os.path.join(season, "Unit Cap - S01E01.mkv")), "removed without its files"

    await conn.execute(
        "UPDATE mesh_settings SET seed_help_stop_ratio = NULL, seed_help_stop_action = 'pause', "
        "seed_help_upload_cap_gb = 1"
    )
    assert (await sw.drive(capped))["state"] == "seeding", "a waiting request starts once a slot is free"
    await conn.execute(
        "UPDATE mesh_seed_help SET uploaded = 2::bigint * 1024 * 1024 * 1024 WHERE info_hash = $1", capped
    )
    await sw.runPass()
    row = await sw.state(capped)
    assert row["state"] == "stopped" and "upload cap" in row["detail"]
    assert client.torrents[capped]["raw"].startswith("stopped")
    assert not any(flag for _x, flag in client.deleted), "no file was ever deleted"


async def test_turning_seed_help_off_and_on(seedWorld):
    sw = seedWorld
    conn, client, owner = sw.conn, sw.client, sw.world.owner
    await seedOn(conn)
    seeding, _file, _content = await sw.seedingSingle()
    pending = newHash()
    await sw.libraryRelease(
        pending,
        [("Unit.Pending.mkv", b"W" * 90)],
        [(sw.path("Movies", "Unit Pending", "Unit Pending.mkv"), b"W" * 90)],
    )
    await sw.request(pending)
    await sw.runPass()
    assert (await sw.state(pending))["state"] == "fetching"
    await conn.execute("UPDATE mesh_settings SET seed_help_mode = 'off'")
    await sw.runPass()
    assert (await sw.state(seeding))["state"] == "off" and client.torrents[seeding]["raw"].startswith("stopped")
    assert (await sw.state(pending))["state"] == "failed" and (pending, False) in client.deleted
    await conn.execute("UPDATE mesh_settings SET seed_help_mode = 'invite'")
    await sw.runPass()
    assert (await sw.state(seeding))["state"] == "seeding" and client.torrents[seeding]["raw"] == "stalledUP"
    await conn.execute("UPDATE mesh_settings SET enabled = FALSE")
    await peers.runOnce(conn, client, owner)
    assert (await sw.state(seeding))["state"] == "off", "with the mesh off re-added torrents pause"
    assert client.torrents[seeding]["raw"].startswith("stopped")


async def test_rare_member_downloads_are_queued_and_listed(seedWorld):
    sw = seedWorld
    conn, m1, uid, bravo = sw.conn, sw.world.m1, sw.world.uid, sw.world.bravo
    await seedOn(conn)
    single, _file, _content = await sw.seedingSingle()
    rare = newHash()
    await sw.libraryRelease(
        rare, [("Unit.Rare.mkv", b"U" * 77)], [(sw.path("Movies", "Unit Rare", "Unit Rare.mkv"), b"U" * 77)]
    )
    snap = int(time.time() * 1000) + 5000
    have = {"snap": snap, "part": 0, "parts": 1, "seeding": [], "downloading": [rare]}
    await store(conn, m1, build(bravo, uid, "have", have))
    await sw.runPass()
    assert await conn.fetchval("SELECT COUNT(*) FROM mesh_seed_help WHERE info_hash = $1", rare) == 0
    await conn.execute("UPDATE mesh_settings SET seed_help_rare = TRUE")
    await sw.runPass()
    assert await conn.fetchval("SELECT reason FROM mesh_seed_help WHERE info_hash = $1", rare) == "rare"
    listed = await seedhelp.listView(conn)
    assert {r["info_hash"] for r in listed} >= {single, rare}
    assert all(r["state_label"] == seedhelp.STATE_LABELS[r["state"]] for r in listed)
    assert all(r["detail"] != r["state_label"] for r in listed)
