"""
Library tie-ins through the API with a sample file made by ffmpeg and a fake download client, so no real torrent is
touched. Covers file health reports from play sessions, the flag, its notification, the confirmed replacement that
blocklists the release and searches again, dismissing, arriving soon for monitored items, play while downloading from
preparing the torrent to reading the partial file through the stream service and moving to the import, the steps after
an import, and the replacement search task.
"""

import json
import os
import shutil
import subprocess
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import httpx
import pytest

from app.core.cache import getCacheClient
from app.services.download_clients.base import TorrentState
from app.services.ffmpeg_hardware import HardwareInfo
from app.services.library_tie_ins import file_health, imports, partial, partial_ranges
from app.stream import partial as streamPartial
from app.stream.main import buildAsgiApp
from app.stream.service import StreamService
from tests.integration.api.librarySupport import insertRow
from tests.integration.apiSupport import fakeClient, makeTorrent, runTask  # noqa: F401

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")

PLAY = ["movies.play", "movies.view", "shows.play", "shows.view", "playback.transcode"]
CHROME = {
    "videoCodecs": ["h264", "vp9", "av1"],
    "audioCodecs": ["aac", "mp3", "opus", "flac"],
    "containers": ["mp4", "webm"],
    "nativeHls": False,
    "mse": True,
    "hdr": {"hdr10": False, "hlg": False, "dolbyVision": False},
    "maxHeight": 1080,
    "maxAudioChannels": 2,
}
PIECE = 16384


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    """A short H.264 and AAC MP4 in a library folder, and the same bytes in a download folder."""
    root = tmp_path_factory.mktemp("tie-ins")
    (root / "media").mkdir()
    (root / "torrents" / "Arriving.2024").mkdir(parents=True)
    path = str(root / "media" / "Health.mp4")
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=24", "-f", "lavfi",
            "-i", "sine=frequency=440:sample_rate=48000", "-ac", "2", "-t", "8", "-c:v", "libx264",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", path,
        ],
        check=True,
        capture_output=True,
    )  # fmt: skip
    partialPath = str(root / "torrents" / "Arriving.2024" / "Arriving.2024.mp4")
    shutil.copyfile(path, partialPath)
    return {"root": str(root), "path": path, "partial": partialPath, "size": os.path.getsize(path)}


@pytest.fixture
async def viewer(pool):
    from app.core.sessions import createSession
    from app.services.profiles import createDefaultProfile

    name = f"tie-ins-{uuid.uuid4().hex[:8]}"
    userId = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ($1, NULL, true) RETURNING id", name
    )
    async with pool.acquire() as conn:
        sessionId = await createSession(conn, userId, "Mozilla/5.0 Chrome/140.0", "127.0.0.1")
        profileId = await createDefaultProfile(conn, userId, name)
    yield {"id": userId, "sessionId": sessionId, "profileId": profileId, "name": name}
    await pool.execute("DELETE FROM users WHERE id = $1", userId)


@asynccontextmanager
async def apiAs(user, permissions):
    from app.api.v1.endpoints.auth import get_current_user, optionalCurrentUser
    from app.core.permissions import expandPermissions
    from app.main import app
    from app.schemas.user import UserWithPermissions

    now = datetime.now(timezone.utc)
    current = UserWithPermissions(
        id=user["id"],
        username=user["name"],
        is_active=True,
        permissions=sorted(expandPermissions(set(permissions))),
        created_at=now,
        updated_at=now,
    )
    current.sessionId = user.get("sessionId")

    async def currentUser():
        return current

    app.dependency_overrides[get_current_user] = currentUser
    app.dependency_overrides[optionalCurrentUser] = currentUser
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://kinora.test/api/v1"
        ) as client:
            yield client
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(optionalCurrentUser, None)


@pytest.fixture
async def stream(tmp_path):
    service = StreamService(
        str(tmp_path / "cache"),
        1024**3,
        clientFactory=getCacheClient,
        hardwareInfo=HardwareInfo(kind="cpu", encoders={"libx264"}, decoders={"h264"}, filters={"scale", "format"}),
    )
    service.prepareCache()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=buildAsgiApp(service)), base_url="http://kinora.test", timeout=60
    ) as client:
        client.service = service
        yield client
    await service.shutdown()


async def startSession(api, movieId):
    response = await api.post(
        "/playback/sessions", json={"mediaType": "movie", "mediaId": movieId, "capabilities": CHROME}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def reportProblem(api, session, kind, position=None):
    response = await api.post(
        "/library-tie-ins/health/reports",
        json={"playSessionId": session["playSessionId"], "kind": kind, "position": position},
    )
    assert response.status_code == 200, response.text
    return response.json()


# File health


async def test_reports_flag_a_release_and_the_admin_confirms_what_follows(pool, sample, viewer, monkeypatch):
    infoHash = uuid.uuid4().hex[:40].ljust(40, "a")
    title = "Health.Movie.2020.1080p.WEB-DL-GRP"
    movieId = await insertRow(
        pool, "movies", title="Health Movie", status="downloaded", monitored=True, has_file=True,
        file_path=sample["path"],
    )  # fmt: skip
    await pool.execute(
        "INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status, info_hash) "
        "VALUES ($1, 'movie', $2, $3, 'YTS', 'completed', $2)",
        movieId,
        infoHash,
        title,
    )
    await pool.execute(
        "INSERT INTO release_files (file_path, info_hash, media_type, media_id) VALUES ($1, $2, 'movie', $3)",
        sample["path"],
        infoHash,
        movieId,
    )
    dispatched = []
    from app.tasks import library_tie_ins as tieInTasks

    monkeypatch.setattr(tieInTasks.search_replacement, "delay", lambda fileId: dispatched.append(fileId))
    try:
        async with apiAs(viewer, PLAY) as api:
            sessions = [await startSession(api, movieId) for _ in range(6)]
            fileId = await pool.fetchval("SELECT id FROM media_files WHERE file_path = $1", sample["path"])
            assert (await reportProblem(api, sessions[0], "decode", 3.0))["flagged"] is False
            assert (await reportProblem(api, sessions[0], "decode", 4.0))["flagged"] is False, "one session once"
            assert (await reportProblem(api, sessions[1], "segment"))["flagged"] is False
            assert (await reportProblem(api, sessions[2], "stall", 200.0))["flagged"] is False, "a lone stall"
            assert (await reportProblem(api, sessions[3], "stall", 210.0))["flagged"] is True, "stalls at one place"
            occurrences = await pool.fetchval(
                "SELECT occurrences FROM file_health_reports WHERE media_file_id = $1 AND play_session_id = $2",
                fileId,
                sessions[0]["playSessionId"],
            )
            assert occurrences == 2
            notice = await pool.fetchrow(
                "SELECT title, url FROM notifications WHERE type = $1", f"file_health_{fileId}"
            )
            assert notice["url"] == "/settings/health" and "Health Movie" in notice["title"]

            refused = await api.get("/library-tie-ins/health")
            assert refused.status_code == 403
            bad = await api.post("/library-tie-ins/health/reports", json={"playSessionId": "x" * 36, "kind": "decode"})
            assert bad.status_code == 422
        async with apiAs(viewer, PLAY + ["system.downloads"]) as admin:
            listed = (await admin.get("/library-tie-ins/health")).json()
            entry = next(f for f in listed["files"] if f["fileId"] == fileId)
            assert entry["countedSessions"] == 4 and entry["reports"]["stall"] == 2
            assert entry["release"] == {"infoHash": infoHash, "title": title}
            assert await pool.fetchval("SELECT COUNT(*) FROM blocklist WHERE media_id = $1", movieId) == 0

            replaced = await admin.post(f"/library-tie-ins/health/{fileId}/replace")
            assert replaced.status_code == 200, replaced.text
            assert replaced.json()["byHash"] is True and replaced.json()["byTitle"] is True
            assert dispatched == [fileId]
            blocked = await pool.fetch(
                "SELECT info_hash, scope, release_title FROM blocklist WHERE media_type = 'movie' AND media_id = $1",
                movieId,
            )
            assert [(r["info_hash"], r["scope"], r["release_title"]) for r in blocked] == [(infoHash, "item", title)]
            assert os.path.exists(sample["path"]), "nothing is deleted"

            assert (await admin.post(f"/library-tie-ins/health/{fileId}/dismiss")).status_code == 204
            assert (await admin.post(f"/library-tie-ins/health/{fileId}/dismiss")).status_code == 404
            assert (await admin.post(f"/library-tie-ins/health/{fileId}/replace")).status_code == 404
            assert (await reportProblem(admin, sessions[4], "decode"))["flagged"] is False, "needs as many again"
            await pool.execute(
                "UPDATE file_health SET dismissed_sessions = 2 WHERE media_file_id = $1", fileId
            )  # fmt: skip
            assert (await reportProblem(admin, sessions[5], "decode"))["flagged"] is True

            await admin.post(f"/playback/sessions/{sessions[5]['playSessionId']}/stop", json={"position": 1})
            ended = await reportProblem(admin, sessions[5], "decode")
            assert ended == {"counted": False, "flagged": False}
    finally:
        await pool.execute("DELETE FROM notifications WHERE type LIKE 'file_health_%'")
        await pool.execute("DELETE FROM blocklist WHERE media_type = 'movie' AND media_id = $1", movieId)
        await pool.execute("DELETE FROM download_history WHERE torrent_hash = $1", infoHash)
        await pool.execute("DELETE FROM release_files WHERE file_path = $1", sample["path"])
        await pool.execute("DELETE FROM media_files WHERE file_path = $1", sample["path"])
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


# Arriving soon


async def test_arriving_lists_monitored_downloads_with_the_time_left(pool, viewer, fakeClient):  # noqa: F811
    showId = await insertRow(
        pool, "shows", title="Arriving Show", monitored=True, poster_path="/show.jpg", status="continuing"
    )
    episodeId = await insertRow(
        pool, "episodes", show_id=showId, season_number=1, episode_number=6, title="Six", monitored=True,
        has_file=False,
    )  # fmt: skip
    quietId = await insertRow(
        pool, "movies", title="Quiet Movie", monitored=False, status="downloading", has_file=False
    )
    showHash, quietHash = "c" * 40, "d" * 40
    for mediaType, mediaId, infoHash, episodes in (
        ("show", showId, showHash, [episodeId]),
        ("movie", quietId, quietHash, None),
    ):
        await pool.execute(
            "INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status, "
            "progress, size, episode_ids) VALUES ($1, $2, $3, 'x', 'YTS', 'downloading', 0.4, 1000000, $4)",
            mediaId,
            mediaType,
            infoHash,
            episodes,
        )
    fakeClient.torrents[showHash] = makeTorrent(
        showHash, "Arriving.Show.S01E06", progress=0.75, eta=1200, download_speed=500_000
    )
    try:
        async with apiAs(viewer, ["shows.view", "movies.view"]) as api:
            answer = (await api.get("/library-tie-ins/arriving")).json()
            assert answer["playWhileDownloading"] is False
            [entry] = [e for e in answer["entries"] if e["mediaId"] in (showId, quietId)]
            assert entry["mediaType"] == "show" and entry["title"] == "Arriving Show"
            assert entry["progress"] == 0.75 and entry["secondsLeft"] == 1200 and entry["state"] == "downloading"
            assert entry["episodes"] == [
                {
                    "mediaType": "episode", "id": episodeId, "season": 1, "episode": 6, "title": "Six",
                    "stillPath": None, "hasFile": False,
                }
            ]  # fmt: skip
            one = (await api.get("/library-tie-ins/arriving", params={"mediaType": "show", "mediaId": showId})).json()
            assert [e["hash"] for e in one["entries"]] == [showHash]
        async with apiAs(viewer, ["movies.view"]) as api:
            answer = (await api.get("/library-tie-ins/arriving")).json()
            assert all(e["mediaId"] != showId for e in answer["entries"]), "a library the user may not view"
    finally:
        await pool.execute("DELETE FROM download_history WHERE torrent_hash = ANY($1::text[])", [showHash, quietHash])
        await pool.execute("DELETE FROM episodes WHERE show_id = $1", showId)
        await pool.execute("DELETE FROM shows WHERE id = $1", showId)
        await pool.execute("DELETE FROM movies WHERE id = $1", quietId)


# Play while downloading


def installTorrent(client, infoHash, sample, states):
    """Give the fake client what qBittorrent tells about a torrent that downloads the sample's copy."""
    folder = os.path.dirname(os.path.dirname(sample["partial"]))
    raw = {"hash": infoHash, "save_path": folder, "download_path": "", "seq_dl": False, "f_l_piece_prio": False}

    async def torrentRaw(_hash):
        return {**raw, "dlspeed": 50_000, "progress": sum(1 for s in states if s == 2) / len(states)}

    async def properties(_hash):
        return {"piece_size": PIECE}

    async def pieceStates(_hash):
        return list(states)

    client.get_torrent_raw = torrentRaw
    client.get_torrent_properties = properties
    client.get_piece_states = pieceStates
    pieces = len(states)
    client.files[infoHash] = [
        {"index": 0, "name": "Arriving.2024/Arriving.2024.nfo", "size": 0, "piece_range": [0, 0], "priority": 1},
        {
            "index": 1,
            "name": "Arriving.2024/Arriving.2024.mp4",
            "size": sample["size"],
            "piece_range": [0, pieces - 1],
            "priority": 1,
        },
    ]


async def test_play_while_downloading(pool, sample, viewer, stream, fakeClient, monkeypatch):  # noqa: F811
    monkeypatch.setattr(partial, "DATA_ROOT", sample["root"])
    monkeypatch.setattr(partial, "START_BYTES", sample["size"] // 2)
    monkeypatch.setattr(partial, "START_SHARE", 0.0)
    monkeypatch.setattr(partial, "TAIL_BYTES", PIECE)
    monkeypatch.setattr(streamPartial, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(streamPartial, "READ_SECONDS", 0.0)
    refreshers = []

    async def noRefresher(cache, infoHash, entry):
        refreshers.append(infoHash)
        return False

    monkeypatch.setattr(partial, "ensureRefresher", noRefresher)
    pieces = -(-sample["size"] // PIECE)
    infoHash = "e" * 40
    movieId = await insertRow(
        pool, "movies", title="Arriving Movie", monitored=True, status="downloading", has_file=False
    )
    await pool.execute(
        "INSERT INTO download_history (media_id, media_type, torrent_hash, torrent_title, indexer, status) "
        "VALUES ($1, 'movie', $2, 'Arriving.2024', 'YTS', 'downloading')",
        movieId,
        infoHash,
    )
    fakeClient.torrents[infoHash] = makeTorrent(infoHash, "Arriving.2024", state=TorrentState.DOWNLOADING)
    early = [2] * 2 + [0] * (pieces - 2)
    installTorrent(fakeClient, infoHash, sample, early)
    target = {"mediaType": "movie", "mediaId": movieId}
    try:
        async with apiAs(viewer, PLAY) as api:
            off = await api.post("/library-tie-ins/partial/prepare", json=target)
            assert off.status_code == 403, "off until the user turns it on"
            assert fakeClient.called("set_sequential_download") == []
            await api.patch("/auth/me/preferences", json={"playWhileDownloading": True})

            prepared = (await api.post("/library-tie-ins/partial/prepare", json=target)).json()
            assert prepared["ready"] is False and prepared["prefixBytes"] == 2 * PIECE
            assert fakeClient.called("set_sequential_download")[0][1] == (infoHash, True)
            assert fakeClient.called("set_first_last_piece_priority")[0][1] == (infoHash, True)
            assert fakeClient.called("set_file_priority")[0][1] == (infoHash, [1], partial.MAX_FILE_PRIORITY)
            assert fakeClient.called("delete_torrent") == [] and fakeClient.called("pause_torrent") == []
            waiting = await api.post("/library-tie-ins/partial/sessions", json={**target, "capabilities": CHROME})
            assert waiting.status_code == 409 and "Retry-After" in waiting.headers

            present = pieces // 2 + 2
            states = [2] * present + [0] * (pieces - present - 2) + [2, 2]
            installTorrent(fakeClient, infoHash, sample, states)
            created = await api.post("/library-tie-ins/partial/sessions", json={**target, "capabilities": CHROME})
            assert created.status_code == 200, created.text
            session = created.json()
            assert session["streamType"] == "file" and session["fileId"] is None
            assert session["partial"]["ready"] is True and session["subtitleTracks"] == []
            assert refreshers == [infoHash]

            original = open(sample["partial"], "rb").read()
            part = await stream.get(session["streamUrl"], headers={"Range": "bytes=100-4099"})
            assert part.status_code == 206 and part.content == original[100:4100]
            assert part.headers["content-range"] == f"bytes 100-4099/{len(original)}"

            cache = await getCacheClient()
            await partial_ranges.writeAvailability(cache, infoHash, 1, len(original), [(0, len(original) - 1)], True)
            whole = await stream.get(session["streamUrl"])
            assert whole.status_code == 200 and whole.content == original

            playSessionId = session["playSessionId"]
            record = stream.service.sessions[playSessionId].record
            assert stream.service.sessions[playSessionId].inputPath() == streamPartial.sourceUrl(record)
            key = record["partial"]["sourceKey"]
            source = await stream.get(f"/stream/{playSessionId}/source?k={key}", headers={"Range": "bytes=0-99"})
            assert source.status_code == 206 and source.content == original[:100]
            assert (await stream.get(f"/stream/{playSessionId}/source?k=wrong")).status_code == 404

            status = (await api.get(f"/library-tie-ins/partial/sessions/{playSessionId}")).json()
            assert status["imported"] is False and status["status"] == "downloading"
            await pool.execute("UPDATE download_history SET status = 'completed' WHERE torrent_hash = $1", infoHash)
            await pool.execute(
                "UPDATE movies SET has_file = TRUE, file_path = $2, status = 'downloaded' WHERE id = $1",
                movieId,
                sample["path"],
            )
            status = (await api.get(f"/library-tie-ins/partial/sessions/{playSessionId}")).json()
            assert status["imported"] is True, "the player moves to the imported file"
            assert fakeClient.called("delete_torrent") == [], "the torrent is kept to seed"
            reported = await reportProblem(api, session, "decode")
            assert reported == {"counted": False, "flagged": False}, "a partial file is not a library file"
    finally:
        await pool.execute("DELETE FROM download_history WHERE torrent_hash = $1", infoHash)
        await pool.execute("DELETE FROM media_files WHERE file_path = $1", sample["path"])
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


# After an import and the replacement search


async def test_after_an_import(pool, sample):
    movieId = await insertRow(
        pool, "movies", title="Imported Movie", monitored=True, status="downloaded", has_file=False
    )
    quietId = await insertRow(
        pool, "movies", title="Unmonitored Movie", monitored=False, status="downloaded", has_file=False
    )
    infoHash = "f" * 40
    try:
        async with pool.acquire() as conn:
            await imports.noteImport(conn, infoHash.upper(), "movie", movieId, [sample["path"]], [], "Imported Movie")
            await imports.noteImport(conn, infoHash, "movie", quietId, ["/kinora/media/q.mkv"], [], "Unmonitored")
            await imports.noteImport(conn, infoHash, "album", 1, ["/kinora/music/a"], [], "Album")
        row = await pool.fetchrow("SELECT info_hash, media_id FROM release_files WHERE file_path = $1", sample["path"])
        assert row["info_hash"] == infoHash and row["media_id"] == movieId
        assert await pool.fetchval("SELECT COUNT(*) FROM release_files WHERE file_path = '/kinora/music/a'") == 0
        titles = [
            r["title"]
            for r in await pool.fetch(
                "SELECT title FROM notifications WHERE type = ANY($1::text[])",
                [f"ready_to_play_movie_{movieId}", f"ready_to_play_movie_{quietId}"],
            )
        ]
        assert titles == ["Imported Movie is ready to play"], "only monitored items"
    finally:
        await pool.execute("DELETE FROM notifications WHERE type LIKE 'ready_to_play_%'")
        await pool.execute("DELETE FROM release_files WHERE info_hash = $1", infoHash)
        await pool.execute("DELETE FROM movies WHERE id = ANY($1::int[])", [movieId, quietId])


async def test_replacement_search(pool, monkeypatch):
    from app.services.automation import search_engine as engineModule
    from app.tasks.library_tie_ins import search_replacement

    profileId = await pool.fetchval("INSERT INTO media_profiles (name) VALUES ('Replacement profile') RETURNING id")
    movieId = await insertRow(
        pool, "movies", title="Replace Movie", monitored=True, status="downloaded", has_file=False, media_profile_id=profileId,
        release_date=datetime(2021, 5, 1).date(),
    )  # fmt: skip
    showId = await insertRow(
        pool, "shows", title="Replace Show", monitored=True, media_profile_id=profileId, status="continuing"
    )
    await insertRow(
        pool, "episodes", show_id=showId, season_number=2, episode_number=3, file_path="/kinora/r/S02E03.mkv",
        has_file=True, monitored=True,
    )  # fmt: skip
    movieFile = await insertRow(pool, "media_files", media_type="movie", media_id=movieId, file_path="/kinora/r/m.mkv")
    episodeFile = await insertRow(
        pool, "media_files", media_type="show", media_id=showId, file_path="/kinora/r/S02E03.mkv"
    )
    searches = []

    async def fakeSearch(self, query, profile, **kwargs):
        searches.append((query, kwargs))
        return None

    monkeypatch.setattr(engineModule.SearchEngine, "search_and_download", fakeSearch)
    try:
        assert runTask(search_replacement, movieFile)["reason"] == "No acceptable release found"
        assert runTask(search_replacement, episodeFile)["status"] == "success"
        (movieQuery, movieArgs), (episodeQuery, episodeArgs) = searches
        assert movieQuery == "Replace Movie 2021" and movieArgs["download_mode"] == "upgrade"
        assert movieArgs["episode_target"] is None and "current_quality" not in movieArgs
        assert episodeQuery == "Replace Show S02E03"
        assert episodeArgs["episode_target"] == {"season": 2, "episode": 3, "absolute_episode": None}
        assert runTask(search_replacement, 999_999_999)["status"] == "skipped"
    finally:
        await pool.execute("DELETE FROM media_files WHERE id = ANY($1::int[])", [movieFile, episodeFile])
        await pool.execute("DELETE FROM episodes WHERE show_id = $1", showId)
        await pool.execute("DELETE FROM shows WHERE id = $1", showId)
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)
        await pool.execute("DELETE FROM media_profiles WHERE id = $1", profileId)


def test_flag_threshold_is_meaningful():
    assert file_health.FLAG_SESSIONS >= 2 and file_health.STALL_SESSIONS >= 2
    assert json.loads(partial_ranges.encode(1, [(0, 0)], True))["complete"] is True
