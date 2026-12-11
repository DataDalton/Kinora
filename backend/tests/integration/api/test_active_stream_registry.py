"""The played file registry in Dragonfly keeps a path listed while any session streams it."""

import asyncio
import uuid

from app.core.cache import getCacheClient
from app.services.playback import active_streams, records


async def _listed(client, path: str) -> bool:
    return bool(await client.sismember(active_streams.STREAM_FILES_KEY, path))


async def test_a_path_leaves_the_file_set_with_its_last_session():
    client = await getCacheClient()
    path = f"/media/registry-{uuid.uuid4().hex}.mkv"
    try:
        await active_streams.registerStream(client, path, "first", 60)
        await active_streams.registerStream(client, path, "second", 60)
        await active_streams.unregisterStream(client, path, "first")
        assert await _listed(client, path)
        await active_streams.unregisterStream(client, path, "second")
        assert not await _listed(client, path)
        assert not await client.exists(active_streams.streamsKey(path))
    finally:
        await client.delete(active_streams.streamsKey(path))
        await client.srem(active_streams.STREAM_FILES_KEY, path)


async def test_a_session_registered_while_another_ends_keeps_the_path_listed():
    client = await getCacheClient()
    path = f"/media/registry-{uuid.uuid4().hex}.mkv"
    try:
        for turn in range(30):
            leaving, arriving = f"leaving-{turn}", f"arriving-{turn}"
            await active_streams.registerStream(client, path, leaving, 60)
            await asyncio.gather(
                active_streams.unregisterStream(client, path, leaving),
                active_streams.registerStream(client, path, arriving, 60),
            )
            assert await client.zcard(active_streams.streamsKey(path)) == 1
            assert await _listed(client, path)
            await active_streams.unregisterStream(client, path, arriving)
            assert not await _listed(client, path)
    finally:
        await client.delete(active_streams.streamsKey(path))
        await client.srem(active_streams.STREAM_FILES_KEY, path)


async def test_live_streams_drop_sessions_without_a_record():
    client = await getCacheClient()
    path = f"/media/registry-{uuid.uuid4().hex}.mkv"
    alive = f"alive-{uuid.uuid4().hex}"
    try:
        await client.set(records.sessionKey(alive), "{}", ex=60)
        await active_streams.registerStream(client, path, alive, 60)
        await active_streams.registerStream(client, path, "gone", 60)
        assert await active_streams.liveStreams(client, path) == [alive]
        assert await client.zrange(active_streams.streamsKey(path), 0, -1) == [alive]
        assert await _listed(client, path)
        await client.delete(records.sessionKey(alive))
        assert await active_streams.liveStreams(client, path) == []
        assert not await _listed(client, path)
    finally:
        await client.delete(active_streams.streamsKey(path), records.sessionKey(alive))
        await client.srem(active_streams.STREAM_FILES_KEY, path)


async def test_touching_a_live_record_extends_it_and_registers_its_stream_in_one_step():
    client = await getCacheClient()
    playSessionId = uuid.uuid4().hex
    path = f"/media/registry-{uuid.uuid4().hex}.mkv"
    record = {"playSessionId": playSessionId, "path": path, "userSessionId": f"user-{playSessionId}"}
    indexKey = records.bySessionKey(record["userSessionId"])
    try:
        await client.set(records.sessionKey(playSessionId), "{}", ex=30)
        await client.sadd(indexKey, playSessionId)
        await client.expire(indexKey, 30)
        assert await records.touchRecord(client, record)
        assert await client.ttl(records.sessionKey(playSessionId)) > 60
        assert await client.ttl(indexKey) > 60
        assert await client.zscore(active_streams.streamsKey(path), playSessionId) is not None
        assert await _listed(client, path)
    finally:
        await client.delete(records.sessionKey(playSessionId), indexKey, active_streams.streamsKey(path))
        await client.srem(active_streams.STREAM_FILES_KEY, path)


async def test_touching_an_ended_record_registers_nothing():
    client = await getCacheClient()
    playSessionId = uuid.uuid4().hex
    path = f"/media/registry-{uuid.uuid4().hex}.mkv"
    record = {"playSessionId": playSessionId, "path": path}
    try:
        assert not await records.touchRecord(client, record)
        assert not await client.exists(active_streams.streamsKey(path))
        assert not await _listed(client, path)
    finally:
        await client.delete(active_streams.streamsKey(path))
        await client.srem(active_streams.STREAM_FILES_KEY, path)
