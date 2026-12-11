"""Files being played are registered in Dragonfly, deletes of them wait until playback ends, and the sweep runs them."""

import json
import os
import uuid

import pytest

from app.core.cache import getCacheClient
from app.services.playback import active_streams
from app.services.playback.active_streams import (
    PENDING_DELETES_KEY,
    STREAM_FILES_KEY,
    liveStreams,
    registerStream,
    removePath,
    streamingPaths,
    sweepPendingDeletes,
)
from tests.integration.api.librarySupport import insertRow, rootFolders, writeFile  # noqa: F401
from tests.integration.apiSupport import systemAdminClient  # noqa: F401

TTL = 600


@pytest.fixture
async def client(pool):
    redis = await getCacheClient()
    await redis.delete(PENDING_DELETES_KEY, STREAM_FILES_KEY)
    yield redis
    for path in await redis.smembers(STREAM_FILES_KEY):
        await redis.delete(active_streams.streamsKey(path))
    keys = [key async for key in redis.scan_iter("playback:session:*")]
    await redis.delete(PENDING_DELETES_KEY, STREAM_FILES_KEY, *keys)


async def startPlaying(redis, path):
    """A fake play session record with the file registered under it. Returns the play session id."""
    playSessionId = str(uuid.uuid4())
    await redis.set(f"playback:session:{playSessionId}", json.dumps({"path": path}), ex=TTL)
    await registerStream(redis, path, playSessionId, TTL)
    return playSessionId


async def stopPlaying(redis, playSessionId):
    await redis.delete(f"playback:session:{playSessionId}")


def write(path, text="data"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as handle:
        handle.write(text)
    return str(path)


async def test_a_registered_file_counts_while_its_record_exists(client, tmp_path):
    video = write(tmp_path / "Movie" / "movie.mkv")
    playSessionId = await startPlaying(client, video)
    assert await liveStreams(client, video) == [playSessionId]
    assert await streamingPaths(client, str(tmp_path / "Movie")) == [video]
    assert await streamingPaths(client, str(tmp_path / "Mov")) == []

    await stopPlaying(client, playSessionId)
    assert await liveStreams(client, video) == []
    assert video not in await client.smembers(STREAM_FILES_KEY)


async def test_an_expired_entry_no_longer_counts(client, tmp_path):
    video = write(tmp_path / "movie.mkv")
    playSessionId = str(uuid.uuid4())
    await client.set(f"playback:session:{playSessionId}", "{}", ex=TTL)
    await registerStream(client, video, playSessionId, -1)
    assert await liveStreams(client, video) == []


async def test_remove_path_waits_for_playback_and_the_sweep_runs_it(client, tmp_path):
    folder = tmp_path / "Album"
    track = write(folder / "01.flac")
    other = write(folder / "02.flac")
    playSessionId = await startPlaying(client, track)

    assert await removePath(str(folder)) is False
    assert os.path.exists(track) and os.path.exists(other)
    assert str(folder) in await client.hkeys(PENDING_DELETES_KEY)

    assert (await sweepPendingDeletes(client))["waiting"] == 1
    assert os.path.exists(track)

    await stopPlaying(client, playSessionId)
    result = await sweepPendingDeletes(client)
    assert result["ran"] == 1 and result["removed"] == 2
    assert not folder.exists()
    assert await client.hlen(PENDING_DELETES_KEY) == 0


async def test_remove_path_deletes_at_once_when_nothing_plays(client, tmp_path):
    video = write(tmp_path / "movie.mkv")
    subtitle = write(tmp_path / "movie.en.srt")
    assert await removePath(video, [subtitle]) is True
    assert not os.path.exists(video) and not os.path.exists(subtitle)


async def test_the_sweep_keeps_a_file_placed_again_at_the_same_path(client, tmp_path):
    video = write(tmp_path / "movie.mkv", "old")
    playSessionId = await startPlaying(client, video)
    assert await removePath(video) is False
    os.remove(video)
    write(tmp_path / "movie.mkv", "a newly downloaded file")
    await stopPlaying(client, playSessionId)
    result = await sweepPendingDeletes(client)
    assert result == {"ran": 1, "waiting": 0, "removed": 0, "kept": 1}
    assert os.path.exists(video)


async def test_the_files_endpoint_defers_a_played_movie(client, systemAdminClient, pool, rootFolders):
    path = os.path.realpath(writeFile(os.path.join(rootFolders["movies"]["root"], "Played (2020)", "played.mkv")))
    movieId = await insertRow(
        pool, "movies", title="Played", status="downloaded", monitored=True, has_file=True, file_path=path
    )
    playSessionId = await startPlaying(client, path)
    response = await systemAdminClient.request("DELETE", f"/files/movie/{movieId}", json={"delete_files": True})
    assert response.status_code == 200, response.text
    assert os.path.exists(path)
    assert await pool.fetchval("SELECT count(*) FROM movies WHERE id = $1", movieId) == 0

    await stopPlaying(client, playSessionId)
    await sweepPendingDeletes(client)
    assert not os.path.exists(path)


async def test_an_upgrade_keeps_the_played_old_file_until_playback_ends(client, rootFolders):
    from app.tasks.download_monitor import apply_replace_policy

    root = rootFolders["movies"]["root"]
    old = os.path.realpath(writeFile(os.path.join(root, "Upgrade (2020)", "upgrade.720p.mkv")))
    subtitle = write(os.path.join(os.path.dirname(old), "upgrade.720p.en.srt"))
    new = writeFile(os.path.join(root, "Upgrade (2020)", "upgrade.1080p.mkv"))
    playSessionId = await startPlaying(client, old)

    apply_replace_policy("upgrade", "delete_old", old, new, root, rootFolders["movies"]["downloads"], "movie")
    assert os.path.exists(old) and os.path.exists(subtitle) and os.path.exists(new)

    await stopPlaying(client, playSessionId)
    await sweepPendingDeletes(client)
    assert not os.path.exists(old) and not os.path.exists(subtitle)
    assert os.path.exists(new)


async def test_a_replace_in_place_keeps_the_played_data_under_a_hidden_name(client, tmp_path):
    from app.services.file_manager import FileManager

    destination = write(tmp_path / "library" / "movie.mkv", "old file")
    source = write(tmp_path / "downloads" / "movie.mkv", "the upgraded file")
    playSessionId = await startPlaying(client, destination)

    FileManager(use_hardlinks=False).link_into_library(source, destination, replace_existing=True)
    assert open(destination).read() == "the upgraded file"
    kept = [name for name in os.listdir(tmp_path / "library") if ".kinora-played-" in name]
    assert len(kept) == 1
    assert open(tmp_path / "library" / kept[0]).read() == "old file"

    await stopPlaying(client, playSessionId)
    await sweepPendingDeletes(client)
    assert os.listdir(tmp_path / "library") == ["movie.mkv"]
