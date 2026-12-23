"""The episodes the database picks for Next Up are the ones pickNextEpisode picks, and the buffer index stays small."""

import random
import time
from datetime import timedelta

import pytest

from app.core.cache import getCacheClient
from app.core.clock import utcNowNaive
from app.services import watch_progress
from app.services.watch_progress import DIRTY_KEY, itemKey, itemRef, profileKey
from tests.integration.api.librarySupport import insertRow
from tests.integration.api.test_watch_progress import watcher  # noqa: F401

DURATION = 1500.0
SERIES_COUNT = 40


async def makeSeries(pool, dice, showType):
    """One show or anime with random seasons, specials, gaps and missing files. Returns its id and episode ids."""
    table = "shows" if showType == "show" else "anime"
    extra = {"absolute_numbering": dice.random() < 0.3, "has_file": True} if showType == "anime" else {}
    seriesId = await insertRow(pool, table, title="Pick Series", status="wanted", monitored=True, **extra)
    episodeIds = []
    absolute = 0
    for season in dice.sample([None, 0, 1, 2, 3], k=dice.randint(1, 4)):
        if season is None and showType == "show":
            continue
        for number in range(1, dice.randint(2, 6)):
            absolute += 1
            values = {"season_number": season, "title": f"E{absolute}", "has_file": dice.random() < 0.8}
            if showType == "show":
                values.update(show_id=seriesId, episode_number=number)
            else:
                values.update(anime_id=seriesId, episode_number=absolute, season_episode=dice.choice([number, None]))
            table = "episodes" if showType == "show" else "anime_episodes"
            episodeIds.append(await insertRow(pool, table, monitored=True, **values))
    return seriesId, episodeIds


async def storeProgress(pool, profileId, mediaType, mediaId, dice):
    watched = dice.random() < 0.6
    # A watched episode with a position was played again halfway.
    position = (
        0.0 if watched and dice.random() < 0.7 else dice.choice([0.0, 30.0, 60.0, 700.0, 1349.0, 1350.0, 1500.0])
    )
    await pool.execute(
        "INSERT INTO watch_progress (profile_id, user_id, media_type, media_id, position_seconds, duration_seconds, "
        "watched, play_count, last_watched_at) SELECT $1, vp.user_id, $2, $3, $4, $5, $6, 1, $7 "
        "FROM viewer_profiles vp WHERE vp.id = $1",
        profileId,
        mediaType,
        mediaId,
        position,
        dice.choice([DURATION, DURATION, None, 0.0]),
        watched,
        utcNowNaive() - timedelta(minutes=dice.randint(1, 9000)),
    )


@pytest.mark.parametrize("showType", ["show", "anime"])
async def test_the_database_picks_the_episodes_the_rule_picks(pool, conn, watcher, showType):  # noqa: F811
    dice = random.Random(20261225)
    _table, episodeType = watch_progress.SERIES_TYPES[showType]
    made = [await makeSeries(pool, dice, showType) for _ in range(SERIES_COUNT)]
    try:
        for _seriesId, episodeIds in made:
            for episodeId in episodeIds:
                if dice.random() < dice.choice([0.1, 0.4, 0.9]):
                    await storeProgress(pool, watcher, episodeType, episodeId, dice)
        # A few series also have a report the flush has not stored yet.
        for _seriesId, episodeIds in made[:6]:
            if episodeIds:
                position = dice.choice([10.0, 500.0, 1490.0])
                await watch_progress.recordProgress(watcher, episodeType, dice.choice(episodeIds), position, DURATION)
        seriesIds = [seriesId for seriesId, _episodeIds in made]
        expected = {}
        for seriesId in seriesIds:
            upcoming = await watch_progress.nextEpisode(conn, watcher, showType, seriesId)
            if upcoming is not None and upcoming["resumePosition"] <= 0:
                expected[seriesId] = upcoming["mediaId"]
        assert 5 < len(expected) < SERIES_COUNT
        assert await watch_progress.nextUnstartedEpisodes(conn, watcher, showType, seriesIds) == expected
    finally:
        episodeIds = [episodeId for _seriesId, ids in made for episodeId in ids]
        episodeTable = "episodes" if showType == "show" else "anime_episodes"
        await pool.execute(f"DELETE FROM {episodeTable} WHERE id = ANY($1::int[])", episodeIds)
        await pool.execute(
            f"DELETE FROM {'shows' if showType == 'show' else 'anime'} WHERE id = ANY($1::int[])",
            [seriesId for seriesId, _ids in made],
        )


async def indexed(profileId):
    return set(await watch_progress._bufferedItemsOf(profileId))


async def test_a_flushed_item_leaves_the_buffer_index(conn, watcher):  # noqa: F811
    await watch_progress.recordProgress(watcher, "track", 990001, 100.0, DURATION)
    await watch_progress.recordProgress(watcher, "track", 990002, 100.0, DURATION)
    assert await indexed(watcher) == {("track", 990001), ("track", 990002)}
    await watch_progress.flushBuffer(conn)
    assert await indexed(watcher) == set()
    cache = await getCacheClient()
    assert await cache.exists(itemKey(watcher, "track", 990001))
    progress = await watch_progress.progressFor(conn, watcher, [("track", 990001)])
    assert progress["track:990001"]["position"] == 100.0


async def test_an_item_reported_during_the_flush_stays_in_the_buffer_index(conn, watcher, monkeypatch):  # noqa: F811
    await watch_progress.recordProgress(watcher, "track", 990001, 100.0, DURATION)
    write = watch_progress.writeBatch

    async def writeThenReport(writeConn, rows):
        await write(writeConn, rows)
        await watch_progress.recordProgress(watcher, "track", 990001, 200.0, DURATION)

    monkeypatch.setattr(watch_progress, "writeBatch", writeThenReport)
    await watch_progress.flushBuffer(conn)
    assert await indexed(watcher) == {("track", 990001)}


async def test_old_entries_leave_the_buffer_index(watcher):  # noqa: F811
    cache = await getCacheClient()
    expired = time.time() - watch_progress.BUFFER_TTL_SECONDS - 60
    await cache.zadd(profileKey(watcher), {itemRef("track", 1): expired})
    assert await indexed(watcher) == set()
    await watch_progress.recordProgress(watcher, "track", 2, 100.0, DURATION)
    assert await cache.zrange(profileKey(watcher), 0, -1) == [itemRef("track", 2)]


async def test_an_index_kept_as_a_plain_set_is_taken_over(conn, watcher):  # noqa: F811
    """The buffer an older release left keeps its unsaved positions."""
    cache = await getCacheClient()

    async def oldIndex():
        await cache.delete(profileKey(watcher))
        await cache.sadd(profileKey(watcher), itemRef("track", 990001), itemRef("track", 990002))

    await watch_progress.recordProgress(watcher, "track", 990001, 321.0, DURATION)
    await oldIndex()
    assert await indexed(watcher) == {("track", 990001), ("track", 990002)}
    assert await cache.type(profileKey(watcher)) == "zset"
    assert 0 < await cache.ttl(profileKey(watcher)) <= watch_progress.BUFFER_TTL_SECONDS

    await oldIndex()
    await watch_progress.recordProgress(watcher, "track", 990003, 50.0, DURATION)
    assert len(await indexed(watcher)) == 3

    await oldIndex()
    await watch_progress._dropBuffered(watcher, "track", 990002)
    assert await indexed(watcher) == {("track", 990001)}
    assert not await cache.exists(itemKey(watcher, "track", 990002))

    await oldIndex()
    await watch_progress.flushBuffer(conn)
    assert ("track", 990001) not in await indexed(watcher)
    stored = await conn.fetchval(
        "SELECT position_seconds FROM watch_progress WHERE profile_id = $1 AND media_id = 990001", watcher
    )
    assert stored == 321.0
    assert not [member for member in await cache.smembers(DIRTY_KEY) if member.startswith(f"{watcher}:")]
