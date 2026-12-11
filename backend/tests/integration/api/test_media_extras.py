"""Extras of movies and shows. The index follows the item folders, the Watch detail lists them with the local
trailer first for the Trailer button, they play under their owner's permissions and content filter, keep their own
resume position and never reach watch progress, home rows or Year in review, and go when their owner goes."""

import os
from datetime import datetime
from urllib.parse import parse_qs, urlparse

import pytest

from app.services import media_extras, media_files
from app.services.discovery import review
from tests.integration.api.librarySupport import insertRow
from tests.integration.api.watchSupport import PLAY_ALL, VIEW_ALL, account, watchApi

__all__ = ["account"]

ALL = VIEW_ALL + PLAY_ALL
CHROME = {
    "videoCodecs": ["h264"],
    "audioCodecs": ["aac"],
    "containers": ["mp4"],
    "nativeHls": False,
    "mse": True,
    "hdr": {"hdr10": False, "hlg": False, "dolbyVision": False},
    "maxHeight": 2160,
    "maxAudioChannels": 2,
}
STREAMS = [
    {"type": "video", "index": 0, "codec": "h264", "width": 1280, "height": 720, "pixFmt": "yuv420p"},
    {"type": "audio", "index": 1, "codec": "aac", "channels": 2, "language": "en", "default": True},
]


def touch(path, size=64):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(b"\0" * size)
    return path


async def probed(pool, path, mediaType, mediaId, duration=600.0):
    """A current stored probe of a file, so playback needs no ffprobe."""
    return await insertRow(
        pool,
        "media_files",
        media_type=mediaType,
        media_id=mediaId,
        file_path=path,
        file_name=os.path.basename(path),
        file_size=os.path.getsize(path),
        container="MP4",
        resolution="1280x720",
        codec="H264",
        audio_codec="AAC",
        audio_channels="stereo",
        duration_seconds=duration,
        bit_rate=1_000_000,
        streams=STREAMS,
        chapters=[],
        probe_version=media_files.PROBE_VERSION,
    )


@pytest.fixture
async def extrasMovie(pool, tmp_path):
    """A rated R movie with a trailer suffix file, a featurette folder with a sample, and a behind the scenes folder."""
    folder = tmp_path / "Extras Movie (2020)"
    main = touch(str(folder / "Extras Movie (2020).mp4"))
    touch(str(folder / "Extras Movie (2020)-trailer.mp4"))
    touch(str(folder / "Featurettes" / "02 - The.Look.1080p.WEB-DL.mp4"))
    touch(str(folder / "Featurettes" / "01 - The Sound.mp4"))
    touch(str(folder / "Featurettes" / "featurette-sample.mp4"))
    touch(str(folder / "Behind The Scenes" / "Making of.mp4"))
    movieId = await insertRow(
        pool,
        "movies",
        title="Extras Movie",
        status="downloaded",
        monitored=True,
        has_file=True,
        file_path=main,
        certifications={"US": "R"},
    )
    await probed(pool, main, "movie", movieId)
    yield {"id": movieId, "folder": folder, "main": main}
    await pool.execute("DELETE FROM movies WHERE id = $1", movieId)
    await pool.execute("DELETE FROM media_files WHERE media_type = 'movie' AND media_id = $1", movieId)


@pytest.fixture
async def extrasShow(pool, tmp_path):
    """A show with a season folder extra named like an episode and a show level interview."""
    folder = tmp_path / "Extras Show"
    episode = touch(str(folder / "Season 01" / "Extras Show - S01E01.mp4"))
    touch(str(folder / "Season 01" / "Behind The Scenes" / "S01E01 making of.mp4"))
    touch(str(folder / "Interviews" / "Cast.mp4"))
    showId = await insertRow(pool, "shows", title="Extras Show", status="downloaded", monitored=True)
    episodeId = await insertRow(
        pool,
        "episodes",
        show_id=showId,
        season_number=1,
        episode_number=1,
        title="Pilot",
        has_file=True,
        monitored=True,
        file_path=episode,
    )
    await probed(pool, episode, "show", showId)
    yield {"id": showId, "episodeId": episodeId, "folder": folder, "episode": episode}
    await pool.execute("DELETE FROM episodes WHERE show_id = $1", showId)
    await pool.execute("DELETE FROM shows WHERE id = $1", showId)
    await pool.execute("DELETE FROM media_files WHERE media_type = 'show' AND media_id = $1", showId)


def tokenOf(session):
    """The stream token of a session's stream link, which progress and stop calls accept."""
    return parse_qs(urlparse(session["streamUrl"]).query)["t"][0]


async def indexed(pool, ownerType, ownerId):
    async with pool.acquire() as conn:
        return await media_extras.indexOwner(conn, ownerType, ownerId)


async def extraIds(pool, ownerType, ownerId):
    rows = await pool.fetch(
        "SELECT id, title FROM media_extras WHERE owner_type = $1 AND owner_id = $2", ownerType, ownerId
    )
    return {row["title"]: row["id"] for row in rows}


async def test_the_index_follows_the_movie_folder(pool, extrasMovie):
    assert await indexed(pool, "movie", extrasMovie["id"]) == {"added": 4, "updated": 0, "removed": 0}
    rows = await pool.fetch(
        "SELECT kind, title, season_number, sort_order FROM media_extras WHERE owner_type = 'movie' AND owner_id = $1 "
        "ORDER BY title",
        extrasMovie["id"],
    )
    assert [tuple(row) for row in rows] == [
        ("trailer", "Extras Movie (2020)", None, None),
        ("behindTheScenes", "Making of", None, None),
        ("featurette", "The Look", None, 2),
        ("featurette", "The Sound", None, 1),
    ]
    assert await indexed(pool, "movie", extrasMovie["id"]) == {"added": 0, "updated": 0, "removed": 0}

    os.remove(str(extrasMovie["folder"] / "Behind The Scenes" / "Making of.mp4"))
    touch(str(extrasMovie["folder"] / "Deleted Scenes" / "Alternate ending.mp4"))
    assert await indexed(pool, "movie", extrasMovie["id"]) == {"added": 1, "updated": 0, "removed": 1}
    assert await pool.fetchval(
        "SELECT count(*) FROM media_extra_scans WHERE owner_type = 'movie' AND owner_id = $1", extrasMovie["id"]
    )
    # The trailer is no version of the movie.
    async with pool.acquire() as conn:
        files = await media_files.playableFiles(conn, "movie", extrasMovie["id"])
    assert [row["file_path"] for row in files] == [extrasMovie["main"]]


async def test_the_backfill_reads_titles_never_read(pool, extrasMovie):
    from app.tasks.media_extras import backfillLibraryExtras

    await pool.execute("DELETE FROM media_extra_scans WHERE owner_type = 'movie' AND owner_id = $1", extrasMovie["id"])
    result = await backfillLibraryExtras(batchSize=500)
    assert result["status"] in ("ok", "skipped")
    if result["status"] == "ok":
        assert len(await extraIds(pool, "movie", extrasMovie["id"])) == 4


async def test_the_detail_lists_extras_in_kind_order_with_the_local_trailer(pool, account, extrasMovie):
    await indexed(pool, "movie", extrasMovie["id"])
    ids = await extraIds(pool, "movie", extrasMovie["id"])
    async with watchApi(pool, account, ALL) as api:
        detail = (await api.get(f"/watch/item/movie/{extrasMovie['id']}")).json()
    assert [(extra["kind"], extra["title"]) for extra in detail["extras"]] == [
        ("trailer", "Extras Movie (2020)"),
        ("featurette", "The Sound"),
        ("featurette", "The Look"),
        ("behindTheScenes", "Making of"),
    ]
    assert set(detail["extras"][0]) == {
        "id",
        "kind",
        "title",
        "seasonNumber",
        "group",
        "episodeId",
        "durationSeconds",
        "thumbnailUrl",
    }
    assert detail["trailerExtraId"] == ids["Extras Movie (2020)"]
    assert detail["versions"] == []

    async with watchApi(pool, account, VIEW_ALL) as api:
        viewOnly = (await api.get(f"/watch/item/movie/{extrasMovie['id']}")).json()
    assert viewOnly["extras"] == [] and viewOnly["trailerExtraId"] is None


async def test_show_extras_sit_with_their_season_and_never_become_episodes(pool, account, extrasShow):
    await indexed(pool, "show", extrasShow["id"])
    async with watchApi(pool, account, ALL) as api:
        detail = (await api.get(f"/watch/item/show/{extrasShow['id']}")).json()
    assert [(extra["title"], extra["seasonNumber"]) for extra in detail["extras"]] == [
        ("Cast", None),
        ("S01E01 making of", 1),
    ]
    (season,) = detail["seasons"]
    assert [extra["title"] for extra in season["extras"]] == ["S01E01 making of"]
    assert [episode["id"] for episode in season["episodes"]] == [extrasShow["episodeId"]]
    assert season["episodes"][0]["versions"] == []
    async with pool.acquire() as conn:
        files = await media_files.playableFiles(conn, "episode", extrasShow["episodeId"])
    assert [row["file_path"] for row in files] == [extrasShow["episode"]]


async def test_an_extra_plays_under_its_owner_and_keeps_its_own_position(pool, account, extrasMovie):
    await indexed(pool, "movie", extrasMovie["id"])
    ids = await extraIds(pool, "movie", extrasMovie["id"])
    trailer, sound = ids["Extras Movie (2020)"], ids["The Sound"]
    trailerPath = str(extrasMovie["folder"] / "Extras Movie (2020)-trailer.mp4")
    await probed(pool, trailerPath, "extra", trailer, duration=120.0)
    body = {"mediaType": "extra", "mediaId": trailer, "capabilities": CHROME}

    async with watchApi(pool, account, ["movies.view"]) as api:
        refused = await api.post("/playback/sessions", json=body)
    assert refused.status_code == 403

    async with watchApi(pool, account, ALL, profileId=account["kidsId"]) as api:
        hidden = await api.post("/playback/sessions", json=body)
    assert hidden.status_code == 404

    async with watchApi(pool, account, ALL) as api:
        started = await api.post("/playback/sessions", json=body)
        assert started.status_code == 200, started.text
        session = started.json()
        assert session["media"]["title"] == "Extras Movie (2020)"
        assert session["media"]["subtitle"] == "Extras Movie"
        assert session["media"]["owner"] == {"type": "movie", "id": extrasMovie["id"], "title": "Extras Movie"}
        assert session["next"]["mediaType"] == "extra" and session["next"]["mediaId"] == sound
        token = {"t": tokenOf(session)}
        reported = await api.post(
            f"/playback/sessions/{session['playSessionId']}/progress", json={"position": 45}, params=token
        )
        assert reported.status_code in (200, 204)
        stopped = await api.post(
            f"/playback/sessions/{session['playSessionId']}/stop", json={"position": 50}, params=token
        )
        assert stopped.status_code == 204

        again = (await api.post("/playback/sessions", json=body)).json()
        assert again["startPosition"] == 50
        await api.post(
            f"/playback/sessions/{again['playSessionId']}/stop", json={"position": 50}, params={"t": tokenOf(again)}
        )
        home = (await api.get("/watch/rows/continue")).json()

    other = await pool.fetchval(
        "SELECT count(*) FROM extra_progress WHERE profile_id = $1 AND extra_id = $2", account["otherId"], trailer
    )
    assert other == 0
    assert await pool.fetchval("SELECT count(*) FROM watch_progress WHERE media_type = 'extra'") == 0
    assert all(item["mediaType"] != "extra" for item in home.get("items", []))
    async with pool.acquire() as conn:
        sessions = await review._sessions(conn, account["profileId"], datetime.now().year)
        await conn.execute("DELETE FROM playback_history WHERE profile_id = $1", account["profileId"])
    assert all(entry["media_type"] != "extra" for entry in sessions)


async def test_deleting_the_owner_removes_its_extras_and_their_probes(pool, extrasMovie):
    await indexed(pool, "movie", extrasMovie["id"])
    ids = await extraIds(pool, "movie", extrasMovie["id"])
    trailer = ids["Extras Movie (2020)"]
    await probed(pool, str(extrasMovie["folder"] / "Extras Movie (2020)-trailer.mp4"), "extra", trailer)

    await pool.execute("DELETE FROM movies WHERE id = $1", extrasMovie["id"])
    assert (
        await pool.fetchval(
            "SELECT count(*) FROM media_extras WHERE owner_type = 'movie' AND owner_id = $1", extrasMovie["id"]
        )
        == 0
    )
    assert (
        await pool.fetchval("SELECT count(*) FROM media_files WHERE media_type = 'extra' AND media_id = $1", trailer)
        == 0
    )
    assert (
        await pool.fetchval(
            "SELECT count(*) FROM media_extra_scans WHERE owner_type = 'movie' AND owner_id = $1", extrasMovie["id"]
        )
        == 0
    )
    # Removing rows never touches the files.
    assert os.path.isfile(str(extrasMovie["folder"] / "Extras Movie (2020)-trailer.mp4"))
