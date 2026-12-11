"""The background work governor against the cache server: slot claims, viewers, the stored limit and the published decision."""

import json
import time

import pytest

from app.core.cache import getCacheClient
from app.services.background import governor, triggers
from app.services.playback import activity, records


@pytest.fixture
async def cache(pool):
    client = await getCacheClient()
    keys = (governor.RUNNING_KEY, governor.STATE_KEY, governor.LIMIT_KEY, activity.POSITIONS_KEY)
    await client.delete(*keys)
    yield client
    await client.delete(*keys)


async def test_slots_are_claimed_up_to_the_limit_and_freed(cache):
    first = await governor.claim(cache, "analysis", 2)
    second = await governor.claim(cache, "thumbnails", 2)
    assert first and second and first.startswith("analysis:")
    assert await governor.claim(cache, "analysis", 2) is None
    assert await governor.claim(cache, "analysis", 0) is None
    assert await governor.runningCount(cache) == 2
    await governor.release(cache, first)
    assert await governor.runningCount(cache) == 1
    # A claim nobody renews lapses, so a process that died frees its slot.
    await cache.zadd(governor.RUNNING_KEY, {second: time.time() - 1})
    assert await governor.claim(cache, "analysis", 1) is not None


async def test_holding_releases_the_claim_when_the_work_ends(cache):
    claimId = await governor.claim(cache, "nightPrep", 1)

    async def work():
        assert await governor.runningCount(cache) == 1
        return "done"

    assert await governor.holding(cache, claimId, work()) == "done"
    assert await governor.runningCount(cache) == 0


async def test_only_playing_players_count_as_watching(cache):
    await activity.notePosition(cache, "playing", 10.0, False)
    await activity.notePosition(cache, "paused", 20.0, True)
    old = {"position": 5.0, "paused": False, "at": time.time() - governor.VIEWER_SECONDS - 5}
    await cache.hset(activity.POSITIONS_KEY, "gone", json.dumps(old))
    assert await governor.watchingNow(cache) == 1


async def test_the_limit_is_stored_for_evaluations_without_a_database(cache, conn):
    stored = await governor.refreshLimit(conn, cache)
    assert await governor.cachedLimit(cache) == json.loads(json.dumps(stored))


async def test_an_evaluation_is_published_and_reused(cache, conn):
    await governor.refreshLimit(conn, cache)
    await records.markConversionActive(cache, "governor-viewer")
    try:
        decision = await governor.evaluate(cache)
        assert decision.conversions == 1 and decision.watching == 1
        published = await governor.published(cache)
        assert published == decision
        assert await governor.current(cache) == decision
    finally:
        await records.releaseReservation(cache, "governor-viewer")
    stale = dict(decision.toDict(), at=time.time() - governor.STATE_STALE_SECONDS - 1)
    await cache.set(governor.STATE_KEY, json.dumps(stale))
    assert await governor.published(cache) is None
    fresh = await governor.current(cache, conn)
    assert fresh.conversions == 0 and not fresh.paused


async def test_new_files_queue_their_passes_once(cache, monkeypatch):
    from app.tasks.celery_app import celery_app

    sent = []
    monkeypatch.setattr(celery_app, "send_task", lambda name, **options: sent.append((name, options["countdown"])))
    for task in triggers.VIDEO_PASSES + triggers.AUDIO_PASSES:
        await cache.delete(triggers.MARKER_PREFIX + task)
    assert await triggers.workArrived(cache, "/kinora/movies/A (2020)/A.mkv") == 2
    assert await triggers.workArrived(cache, "/kinora/movies/B (2021)/B.mp4") == 0
    assert await triggers.workArrived(cache, "/kinora/music/X/01.flac") == 1
    assert await triggers.workArrived(cache, "/kinora/movies/A (2020)/A.srt") == 0
    assert [name for name, _ in sent] == list(triggers.VIDEO_PASSES + triggers.AUDIO_PASSES)
    assert all(countdown == triggers.ARRIVAL_DELAY_SECONDS for _, countdown in sent)
    for task in triggers.VIDEO_PASSES + triggers.AUDIO_PASSES:
        await cache.delete(triggers.MARKER_PREFIX + task)
