"""Rare-torrent preservation lifting qBittorrent's limits, and idle torrents checking for new peers."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.services.automation_settings import AutomationSettings
from app.services.download_clients.base import NO_LIMIT, TorrentState
from app.services.seeding import SEED_HOLD_TAG
from app.services.seeding_rules import (
    AUTOPAUSE_TAG,
    PEER_CHECK_INTERVAL_MINUTES,
    PEER_CHECK_MINUTES,
    SeedingRulesEngine,
)

NOW = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)


class FakeClient:
    """Records the calls the rules engine makes on qBittorrent."""

    def __init__(self):
        self.calls = []

    async def set_share_limits(self, torrent_hash, ratio_limit, seeding_time_limit, inactive_seeding_time_limit):
        self.calls.append(("limits", (ratio_limit, seeding_time_limit, inactive_seeding_time_limit)))
        return True

    async def set_tags(self, torrent_hash, tags):
        self.calls.append(("tag", tuple(tags)))
        return True

    async def remove_tags(self, torrent_hash, tags):
        self.calls.append(("untag", tuple(tags)))
        return True

    async def pause_torrent(self, torrent_hash):
        self.calls.append(("pause", torrent_hash))
        return True

    async def resume_torrent(self, torrent_hash):
        self.calls.append(("resume", torrent_hash))
        return True


def makeTorrent(seeds=3, leechers=0, state=TorrentState.SEEDING, tags=None):
    return SimpleNamespace(
        hash="abc123",
        state=state,
        progress=1.0,
        ratio=2.0,
        seeding_time=0,
        num_complete=seeds,
        num_incomplete=leechers,
        tags=tags or [],
    )


def makeEngine(timers):
    engine = SeedingRulesEngine()
    engine._defaults = {}

    async def setTimer(conn, torrent_hash, column, value):
        timers[column] = value

    async def releaseHold(conn, client, torrent, ctx):
        await client.remove_tags(torrent.hash, [SEED_HOLD_TAG])

    engine._set_timer = setTimer
    engine._release_seed_hold = releaseHold
    return engine


async def evaluate(torrent, automation, state=None, timers=None):
    timers = {} if timers is None else timers
    client = FakeClient()
    actions = {"paused": 0, "resumed": 0, "cleaned": 0, "recovered": 0}
    await makeEngine(timers)._evaluate(
        None, client, torrent, None, automation, {}, {"abc123": state or {}}, NOW, 12, 0, set(), actions
    )
    return client.calls, timers


def automationWith(**overrides):
    return {**AutomationSettings().model_dump(), **overrides}


def test_rare_preservation_is_on_by_default():
    assert AutomationSettings().rare_seed_preserve_enabled is True


async def test_a_rare_torrent_has_qbittorrents_limits_lifted():
    calls, _ = await evaluate(makeTorrent(seeds=2), automationWith())
    assert ("limits", (NO_LIMIT, NO_LIMIT, NO_LIMIT)) in calls
    assert ("tag", (SEED_HOLD_TAG,)) in calls


async def test_a_well_seeded_torrent_keeps_its_limits():
    calls, _ = await evaluate(makeTorrent(seeds=40), automationWith())
    assert calls == []


async def test_a_hold_ends_once_the_swarm_has_enough_seeds():
    calls, _ = await evaluate(makeTorrent(seeds=40, tags=[SEED_HOLD_TAG]), automationWith())
    assert ("untag", (SEED_HOLD_TAG,)) in calls


async def test_an_unknown_seed_count_keeps_the_hold():
    calls, _ = await evaluate(makeTorrent(seeds=0, tags=[SEED_HOLD_TAG]), automationWith())
    assert ("untag", (SEED_HOLD_TAG,)) not in calls


async def test_turning_preservation_off_ends_the_hold():
    calls, _ = await evaluate(
        makeTorrent(seeds=2, tags=[SEED_HOLD_TAG]), automationWith(rare_seed_preserve_enabled=False)
    )
    assert ("untag", (SEED_HOLD_TAG,)) in calls


async def test_an_idle_torrent_pauses_after_the_set_time():
    automation = automationWith(active_peer_pause_enabled=True, rare_seed_preserve_enabled=False)
    since = NOW - timedelta(minutes=automation["active_peer_pause_minutes"])
    calls, _ = await evaluate(makeTorrent(), automation, state={"no_peers_since": since})
    assert ("pause", "abc123") in calls


async def test_a_paused_idle_torrent_resumes_to_check_for_peers():
    automation = automationWith(active_peer_pause_enabled=True, rare_seed_preserve_enabled=False)
    pauseAfter = automation["active_peer_pause_minutes"]
    since = NOW - timedelta(minutes=pauseAfter + PEER_CHECK_INTERVAL_MINUTES)
    calls, timers = await evaluate(
        makeTorrent(state=TorrentState.PAUSED, tags=[AUTOPAUSE_TAG]),
        automation,
        state={"no_peers_since": since},
    )
    assert ("resume", "abc123") in calls
    assert timers["no_peers_since"] == NOW - timedelta(minutes=pauseAfter - PEER_CHECK_MINUTES)


async def test_a_paused_idle_torrent_stays_paused_between_checks():
    automation = automationWith(active_peer_pause_enabled=True, rare_seed_preserve_enabled=False)
    since = NOW - timedelta(minutes=automation["active_peer_pause_minutes"] + PEER_CHECK_INTERVAL_MINUTES - 1)
    calls, _ = await evaluate(
        makeTorrent(state=TorrentState.PAUSED, tags=[AUTOPAUSE_TAG]),
        automation,
        state={"no_peers_since": since},
    )
    assert ("resume", "abc123") not in calls


async def test_a_check_run_pauses_again_when_no_leecher_appeared():
    automation = automationWith(active_peer_pause_enabled=True, rare_seed_preserve_enabled=False)
    since = NOW - timedelta(minutes=automation["active_peer_pause_minutes"] - PEER_CHECK_MINUTES)
    calls, _ = await evaluate(makeTorrent(), automation, state={"no_peers_since": since})
    assert ("pause", "abc123") not in calls
    later = since - timedelta(minutes=PEER_CHECK_MINUTES)
    calls, _ = await evaluate(makeTorrent(), automation, state={"no_peers_since": later})
    assert ("pause", "abc123") in calls
