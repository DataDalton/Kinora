"""
Media analysis end to end on generated episodes.

A season of episodes shares a generated opening and ending, each episode with its own cold
open of a different length before the opening, its own story after it and its own preview at
the end. From the second episode on, a recap of three clips of the previous episode's story
comes first. An anime episode names its parts in chapters, and a movie ends in credits on
black after a fade to black with silence. Analysis must find each part within a second or two,
and the accuracy over the season is printed. The thumbnail sheets go through the stream
service in process on the CPU, and a play session lists the markers and the sheets.
"""

import os
import random
import shutil
import statistics
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import httpx
import pytest

from app.core.cache import getCacheClient
from app.services import media_files
from app.services.ffmpeg_hardware import HardwareInfo
from app.services.background import governor
from app.services.media_analysis import analyze, markers, settings, store, thumbnails
from app.services.playback import records
from app.stream.main import buildAsgiApp
from app.stream.service import StreamService
from tests.helpers.analysisMedia import Part, buildEpisode
from tests.integration.api.librarySupport import insertRow

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")

EPISODES = 6
INTRO_SECONDS = 45.0
ENDING_SECONDS = 40.0
BODY_SECONDS = 150.0
RECAP_OFFSETS = (20.0, 60.0, 100.0)
RECAP_CLIP_SECONDS = 5.0
# How far a found boundary may sit from the generated one.
BOUNDARY_TOLERANCE = 2.0
RECAP_TOLERANCE = 3.0
CHROME = {
    "videoCodecs": ["h264"],
    "audioCodecs": ["aac"],
    "containers": ["mp4", "mkv"],
    "nativeHls": False,
    "mse": True,
    "hdr": {"hdr10": False, "hlg": False, "dolbyVision": False},
    "maxHeight": 1080,
    "maxAudioChannels": 2,
}


def seasonParts(number: int, rng: random.Random):
    parts = []
    if number > 1:
        for clip, offset in enumerate(RECAP_OFFSETS):
            parts.append(Part(f"recap{clip}", RECAP_CLIP_SECONDS, 200 + number - 1, offset=offset))
    parts += [
        Part("cold", round(rng.uniform(8, 40), 3), 100 + number),
        Part("intro", INTRO_SECONDS, 1),
        Part("body", BODY_SECONDS, 200 + number),
        Part("ending", ENDING_SECONDS, 2, picture="credits"),
        Part("preview", round(rng.uniform(8, 16), 3), 300 + number),
    ]
    return parts


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    root = tmp_path_factory.mktemp("analysis-media")
    rng = random.Random(21)
    season = []
    for number in range(1, EPISODES + 1):
        path = str(root / f"Show S01E{number:02d}.{'mkv' if number % 2 else 'mp4'}")
        season.append(buildEpisode(path, seasonParts(number, rng), audioCodec="ac3" if number % 3 == 0 else "aac"))
    chaptered = buildEpisode(
        str(root / "Anime 01.mkv"),
        [
            Part("prologue", 30, 400),
            Part("opening", 50, 401),
            Part("partA", 100, 402),
            Part("ending", 45, 403),
            Part("preview", 15, 404),
        ],
        chapters=[
            (0, 30, "Prologue"),
            (30, 80, "Opening"),
            (80, 180, "Part A"),
            (180, 225, "Ending"),
            (225, 240, "Preview"),
        ],
    )
    movie = buildEpisode(
        str(root / "Movie.mp4"),
        [
            Part("story", 150, 500),
            Part("fade", 1.5, 0, picture="black", silent=True),
            Part("credits", 50, 501, picture="credits"),
        ],
    )
    return {"season": season, "chaptered": chaptered, "movie": movie, "root": str(root)}


@pytest.fixture(scope="module")
async def library(pool, media):
    showId = await insertRow(pool, "shows", title="Analysis Show", status="downloaded", monitored=True)
    episodeIds = []
    for number, episode in enumerate(media["season"], start=1):
        episodeIds.append(
            await insertRow(
                pool,
                "episodes",
                show_id=showId,
                season_number=1,
                episode_number=number,
                monitored=True,
                has_file=True,
                file_path=episode.path,
            )
        )
    animeId = await insertRow(
        pool, "anime", title="Analysis Anime", status="downloaded", monitored=True, has_file=True
    )
    animeEpisodeId = await insertRow(
        pool,
        "anime_episodes",
        anime_id=animeId,
        episode_number=1,
        monitored=True,
        has_file=True,
        file_path=media["chaptered"].path,
    )
    movieId = await insertRow(
        pool,
        "movies",
        title="Analysis Movie",
        status="downloaded",
        monitored=True,
        has_file=True,
        file_path=media["movie"].path,
    )
    fileIds = {}
    async with pool.acquire() as conn:
        for episode in media["season"]:
            row = await media_files.probeAndStore(conn, "show", showId, episode.path, False)
            fileIds[episode.path] = row["id"]
        row = await media_files.probeAndStore(conn, "anime", animeId, media["chaptered"].path, False)
        fileIds[media["chaptered"].path] = row["id"]
        row = await media_files.probeAndStore(conn, "movie", movieId, media["movie"].path, False)
        fileIds[media["movie"].path] = row["id"]
    yield {
        "showId": showId,
        "episodeIds": episodeIds,
        "animeId": animeId,
        "animeEpisodeId": animeEpisodeId,
        "movieId": movieId,
        "fileIds": fileIds,
    }
    await pool.execute("DELETE FROM media_files WHERE id = ANY($1::int[])", list(fileIds.values()))
    await pool.execute("DELETE FROM episodes WHERE show_id = $1", showId)
    await pool.execute("DELETE FROM shows WHERE id = $1", showId)
    await pool.execute("DELETE FROM anime_episodes WHERE anime_id = $1", animeId)
    await pool.execute("DELETE FROM anime WHERE id = $1", animeId)
    await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


@pytest.fixture(scope="module")
async def analyzed(pool, library, media):
    """Every sample analyzed through passes, the way the automatic job runs them, with the switch at its default."""
    await pool.execute("DELETE FROM app_settings WHERE key = $1", settings.ENABLED_KEY)
    passes = []
    for _ in range(6):
        summary = await analyze.runPass(pool, None, 600)
        passes.append(summary)
        if not summary["analyzed"] and not summary["failed"]:
            break
    yield passes


def found(markerList, kind):
    return next((marker for marker in markerList if marker["kind"] == kind), None)


async def test_a_season_shares_its_intro_credits_and_recaps(pool, library, media, analyzed):
    assert sum(summary["failed"] for summary in analyzed) == 0
    errors = {"intro start": [], "intro end": [], "credits start": [], "recap start": [], "recap end": []}
    rows = []
    for number, episode in enumerate(media["season"], start=1):
        stored = await store.markersFor(pool, library["fileIds"][episode.path])
        rows.append((number, episode, stored))
    print("\nBoundaries per episode in seconds, generated then found:")
    for number, episode, stored in rows:
        cells = []
        for kind, first, last in (
            ("intro", "intro", "intro"),
            ("recap", "recap0", "recap2"),
            ("credits", "ending", "ending"),
        ):
            marker = found(stored, kind)
            seen = "none" if marker is None else f"{marker['start']:7.2f} {marker['end']:7.2f}"
            if first in episode.truth:
                generated = f"{episode.truth[first][0]:7.2f} {episode.truth[last][1]:7.2f}"
            else:
                generated = "none"
            cells.append(f"{kind} {generated:>15} | {seen:>15}")
        print(f"  E{number:02d}  " + "   ".join(cells))
    for number, episode, stored in rows:
        intro = found(stored, "intro")
        assert intro is not None and intro["source"] == "fingerprint", (number, stored)
        assert intro["confidence"] >= 0.9
        errors["intro start"].append(intro["start"] - episode.truth["intro"][0])
        errors["intro end"].append(intro["end"] - episode.truth["intro"][1])
        credits = found(stored, "credits")
        assert credits is not None and credits["source"] == "fingerprint", (number, stored)
        errors["credits start"].append(credits["start"] - episode.truth["ending"][0])
        assert abs(credits["end"] - episode.truth["ending"][1]) <= BOUNDARY_TOLERANCE + 1
        recap = found(stored, "recap")
        if number == 1:
            assert recap is None
            continue
        assert recap is not None, (number, stored)
        errors["recap start"].append(recap["start"] - episode.truth["recap0"][0])
        errors["recap end"].append(recap["end"] - episode.truth["recap2"][1])
    print("\nDetection error in seconds over the generated season (found minus generated):")
    for name, values in errors.items():
        print(
            f"  {name:<14} mean {statistics.mean(values):+.2f}  worst {max(values, key=abs):+.2f}  "
            f"within {BOUNDARY_TOLERANCE:g}s {sum(abs(v) <= BOUNDARY_TOLERANCE for v in values)}/{len(values)}"
        )
    for name in ("intro start", "intro end", "credits start"):
        assert all(abs(value) <= BOUNDARY_TOLERANCE for value in errors[name]), (name, errors[name])
    for name in ("recap start", "recap end"):
        assert all(abs(value) <= RECAP_TOLERANCE for value in errors[name]), (name, errors[name])


async def test_chapters_name_the_markers_of_a_lone_episode(pool, library, media, analyzed):
    stored = await store.markersFor(pool, library["fileIds"][media["chaptered"].path])
    assert [(m["kind"], m["start"], m["end"], m["source"]) for m in stored] == [
        ("intro", 30.0, 80.0, "chapters"),
        ("credits", 180.0, 225.0, "chapters"),
        ("preview", 225.0, 240.0, "chapters"),
    ]


async def test_movie_credits_come_from_black_frames_and_silence(pool, library, media, analyzed):
    stored = await store.markersFor(pool, library["fileIds"][media["movie"].path])
    credits = found(stored, "credits")
    assert credits is not None and credits["source"] == "blackframes", stored
    print(f"\nMovie credits found at {credits['start']:.2f}s, generated at {media['movie'].truth['credits'][0]:.2f}s")
    assert abs(credits["start"] - media["movie"].truth["fade"][0]) <= BOUNDARY_TOLERANCE
    assert credits["confidence"] >= markers.OFFER_CONFIDENCE
    assert found(stored, "intro") is None


async def test_a_new_pass_finds_nothing_left_to_do(pool, library, analyzed):
    assert analyzed[-1]["analyzed"] == 0
    assert await store.candidates(pool, 50) == [] or all(
        info.id not in library["fileIds"].values() for info in await store.candidates(pool, 50)
    )


async def test_a_replaced_file_is_analyzed_again(pool, library, media, analyzed):
    episode = media["season"][2]
    fileId = library["fileIds"][episode.path]
    await pool.execute("UPDATE media_files SET file_size = file_size + 1 WHERE id = $1", fileId)
    try:
        assert fileId in [info.id for info in await store.candidates(pool, 50)]
    finally:
        await pool.execute("UPDATE media_files SET file_size = file_size - 1 WHERE id = $1", fileId)


async def test_a_pass_while_switched_off_or_beside_busy_playback_does_nothing(pool, library, monkeypatch):
    await pool.execute(
        "INSERT INTO app_settings (key, value, value_type, category, is_encrypted) "
        "VALUES ($1, 'false', 'boolean', 'playback', FALSE) "
        "ON CONFLICT (key) DO UPDATE SET value = 'false'",
        settings.ENABLED_KEY,
    )
    try:
        assert (await analyze.runPass(pool, None, 60))["status"] == "off"
        assert (await analyze.runPass(pool, None, 60, force=True))["status"] == "ok"
        await pool.execute("UPDATE app_settings SET value = 'true' WHERE key = $1", settings.ENABLED_KEY)

        async def busy(client, conn=None):
            return governor.decide(governor.Snapshot(conversionLoad=3.0, conversionCount=3, cpuThreads=8))

        monkeypatch.setattr(governor, "current", busy)
        assert (await analyze.runPass(pool, None, 60))["status"] == "paused for playback"
    finally:
        await pool.execute("DELETE FROM app_settings WHERE key = $1", settings.ENABLED_KEY)


# Thumbnails and the play session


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
        transport=httpx.ASGITransport(app=buildAsgiApp(service)), base_url="http://kinora.test", timeout=120
    ) as client:
        client.service = service
        yield client
    await service.shutdown()


@pytest.fixture
async def viewer(pool):
    from app.core.sessions import createSession
    from app.services.profiles import createDefaultProfile

    userId = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('analysis-viewer', NULL, true) RETURNING id"
    )
    async with pool.acquire() as conn:
        sessionId = await createSession(conn, userId, "Mozilla/5.0 (Windows NT 10.0) Chrome/140.0", "127.0.0.1")
        await createDefaultProfile(conn, userId, "analysis-viewer")
    yield {"id": userId, "sessionId": sessionId}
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
        username="analysis-viewer",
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


async def test_thumbnail_sheets_are_made_listed_and_served(pool, library, media, analyzed, stream, viewer):
    client = await getCacheClient()
    await client.delete(thumbnails.QUEUE_KEY, thumbnails.RESULTS_KEY)
    episode = media["season"][0]
    fileId = library["fileIds"][episode.path]
    info = await store.loadFile(pool, fileId)
    assert await analyze.requestSheets(pool, client, info, 600)
    assert fileId not in [candidate.id for candidate in await store.thumbnailCandidates(pool, 50)]

    outcome = await stream.service.thumbnails.takeOne()
    assert outcome["status"] == "done", outcome
    layout = thumbnails.SheetLayout(**outcome["layout"])
    assert outcome["sheetCount"] == thumbnails.expectedSheets(info.duration, layout)
    assert (await analyze.collectSheets(pool, client))["done"] == 1

    async with apiAs(viewer, ["shows.play"]) as api:
        response = await api.post(
            "/playback/sessions",
            json={"mediaType": "episode", "mediaId": library["episodeIds"][0], "capabilities": CHROME},
        )
    assert response.status_code == 200, response.text
    session = response.json()
    assert [marker["kind"] for marker in session["markers"]] == ["intro", "credits"]
    sheets = session["thumbnails"]
    assert sheets["interval"] == layout.interval and sheets["columns"] == thumbnails.COLUMNS
    assert sheets["tileWidth"] == thumbnails.TILE_WIDTH and sheets["tileHeight"] == 180
    assert len(sheets["sheets"]) == outcome["sheetCount"]

    first = await stream.get(sheets["sheets"][0])
    assert first.status_code == 200
    assert first.headers["content-type"] == "image/webp"
    assert "immutable" in first.headers["cache-control"]
    assert first.content[:4] == b"RIFF" and first.content[8:12] == b"WEBP"
    path = sheets["sheets"][0].split("?", 1)[0]
    assert (await stream.get(path + "?t=forged")).status_code == 401
    missing = sheets["sheets"][0].replace("/thumbs/0.webp", f"/thumbs/{outcome['sheetCount']}.webp")
    assert (await stream.get(missing)).status_code == 404


async def test_a_session_on_a_changed_file_lists_no_stale_sheets(pool, library, media, analyzed, viewer):
    episode = media["season"][1]
    fileId = library["fileIds"][episode.path]
    layout = thumbnails.layoutFor(episode.duration, 320, 180)
    await store.saveThumbnails(pool, fileId, layout, 1, "0" * 32, None)
    async with apiAs(viewer, ["shows.play"]) as api:
        response = await api.post(
            "/playback/sessions",
            json={"mediaType": "episode", "mediaId": library["episodeIds"][1], "capabilities": CHROME},
        )
    assert response.status_code == 200, response.text
    assert response.json()["thumbnails"] is None
    assert await store.thumbnailsFor(pool, fileId) is None


async def test_conversions_hold_back_thumbnail_requests(pool, library, media, stream):
    client = await getCacheClient()
    await client.delete(thumbnails.QUEUE_KEY, thumbnails.RESULTS_KEY, governor.LIMIT_KEY, governor.STATE_KEY)
    info = await store.loadFile(pool, library["fileIds"][media["season"][3].path])
    await analyze.requestSheets(pool, client, info, 600)
    # A conversion slot reserved for a viewer counts like a running conversion.
    await records.markConversionActive(client, "analysis-busy-viewer")
    try:
        decision = await stream.service.background.evaluate()
        assert decision.paused and decision.watching == 1
        assert decision.summary == "Paused while 1 person is watching"
        assert await stream.service.thumbnails.takeOne() is None
        assert await thumbnails.queuedCount(client) == 1
    finally:
        await records.releaseReservation(client, "analysis-busy-viewer")
    assert not (await stream.service.background.evaluate()).paused
    await client.delete(thumbnails.QUEUE_KEY, governor.STATE_KEY)


# Admin routes


async def test_admins_read_and_start_the_analysis_of_an_item(pool, library, analyzed, viewer, monkeypatch):
    queued = []
    import app.tasks.media_analysis as task

    monkeypatch.setattr(task, "queueItemAnalysis", lambda mediaType, mediaId: queued.append((mediaType, mediaId)))
    async with apiAs(viewer, ["shows.play"]) as api:
        assert (await api.get(f"/media-analysis/show/{library['showId']}")).status_code == 403
        assert (await api.post(f"/media-analysis/show/{library['showId']}")).status_code == 403
    async with apiAs(viewer, ["system.settings"]) as api:
        listing = await api.get(f"/media-analysis/show/{library['showId']}")
        assert listing.status_code == 200
        files = listing.json()["files"]
        assert len(files) == EPISODES
        assert all(found(entry["markers"], "intro") for entry in files)
        assert all(entry["analysis"]["analyzedAt"] for entry in files)
        started = await api.post(f"/media-analysis/episode/{library['episodeIds'][0]}")
        assert started.status_code == 202 and started.json() == {"queued": True, "files": 1}
        assert (await api.post("/media-analysis/movie/999999")).status_code == 404
    assert queued == [("episode", library["episodeIds"][0])]
    async with apiAs(viewer, ["system.admin"]) as api:
        refused = await api.put(f"/settings/{settings.ENABLED_KEY}", json={"value": "1-7"})
        assert refused.status_code == 400
        saved = await api.put(f"/settings/{settings.ENABLED_KEY}", json={"value": " Off "})
        assert saved.status_code == 200
    assert await pool.fetchval("SELECT value FROM app_settings WHERE key = $1", settings.ENABLED_KEY) == "false"
    await pool.execute("DELETE FROM app_settings WHERE key = $1", settings.ENABLED_KEY)


async def test_run_now_queues_a_forced_pass_of_video_and_music(pool, viewer, monkeypatch):
    import app.tasks.media_analysis as videoTasks
    import app.tasks.music_analysis as musicTasks

    queued = []
    monkeypatch.setattr(videoTasks, "queuePassNow", lambda: queued.append("video"))
    monkeypatch.setattr(musicTasks, "queuePassNow", lambda: queued.append("music"))
    async with apiAs(viewer, ["shows.play"]) as api:
        assert (await api.post("/media-analysis/run")).status_code == 403
    async with apiAs(viewer, ["system.settings"]) as api:
        answer = await api.post("/media-analysis/run")
        assert answer.status_code == 202 and answer.json() == {"queued": True}
    assert queued == ["video", "music"]


async def test_analyzing_an_item_now_ignores_the_switch(pool, library, media):
    await pool.execute(
        "INSERT INTO app_settings (key, value, value_type, category, is_encrypted) "
        "VALUES ($1, 'false', 'boolean', 'playback', FALSE) "
        "ON CONFLICT (key) DO UPDATE SET value = 'false'",
        settings.ENABLED_KEY,
    )
    try:
        result = await analyze.analyzeItem(pool, None, "movie", library["movieId"])
        assert result["files"] == 1 and result["results"][0]["status"] == "analyzed"
    finally:
        await pool.execute("DELETE FROM app_settings WHERE key = $1", settings.ENABLED_KEY)


async def test_the_status_reports_the_switch_the_governor_and_the_backlog(pool, library, analyzed, viewer):
    async with apiAs(viewer, ["shows.play"]) as api:
        assert (await api.get("/media-analysis/status")).status_code == 403
    await pool.execute("DELETE FROM app_settings WHERE key = $1", settings.ENABLED_KEY)
    try:
        async with apiAs(viewer, ["system.settings"]) as api:
            answer = await api.get("/media-analysis/status")
            assert answer.status_code == 200, answer.text
            status = answer.json()
            assert status["enabled"] is True
            assert status["background"]["summary"] and status["background"]["paused"] is False
            assert status["analysisWaiting"] == 0
            assert status["analyzedFiles"] >= EPISODES
            assert status["lastAnalyzedAt"] is not None
            assert isinstance(status["thumbnailsWaiting"], int)
            assert "lastRun" in status

            await pool.execute(
                "UPDATE media_analysis SET stale = TRUE WHERE media_file_id = ANY($1::int[])",
                [
                    row["id"]
                    for row in await pool.fetch(
                        "SELECT id FROM media_files WHERE media_type = 'show' AND media_id = $1", library["showId"]
                    )
                ],
            )
            assert (await api.get("/media-analysis/status")).json()["analysisWaiting"] == EPISODES
            await pool.execute(
                "INSERT INTO app_settings (key, value, value_type, category, is_encrypted) "
                "VALUES ($1, 'false', 'boolean', 'playback', FALSE)",
                settings.ENABLED_KEY,
            )
            assert (await api.get("/media-analysis/status")).json()["enabled"] is False
    finally:
        await pool.execute("DELETE FROM app_settings WHERE key = $1", settings.ENABLED_KEY)
        await pool.execute("UPDATE media_analysis SET stale = FALSE")
