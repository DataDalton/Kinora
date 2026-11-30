"""Kinora's seeding limits are qBittorrent's global limits, and torrents follow them."""

from types import SimpleNamespace

from app.services import seeding
from app.services.download_clients.base import NO_LIMIT, USE_GLOBAL_LIMIT
from app.services.seeding import (
    globalLimitPreferences,
    hold_share_limits,
    resolve_share_limits,
    syncGlobalLimits,
)
from app.services.seeding_rules import goal_met


class FakeClient:
    """Records preference writes and share limits like qBittorrent would hold them."""

    def __init__(self, prefs=None):
        self.prefs = dict(prefs or {})
        self.writes = []
        self.shareLimits = {}
        self.tags = {}

    async def get_preferences(self):
        return dict(self.prefs)

    async def set_preferences(self, prefs):
        self.writes.append(prefs)
        self.prefs.update(prefs)
        return True

    async def set_share_limits(self, torrent_hash, ratio_limit, seeding_time_limit, inactive_seeding_time_limit):
        self.shareLimits[torrent_hash] = (ratio_limit, seeding_time_limit, inactive_seeding_time_limit)
        return True

    async def set_tags(self, torrent_hash, tags):
        self.tags[torrent_hash] = tags
        return True


def limits(ratio=None, time=None, inactive=None, action="pause", allow_override=True):
    return {"ratio": ratio, "time": time, "inactive": inactive, "action": action, "allow_override": allow_override}


def test_share_limit_values_match_the_qbittorrent_api():
    # qBittorrent's setShareLimits reads -2 as the global limit and -1 as no limit.
    assert USE_GLOBAL_LIMIT == -2
    assert NO_LIMIT == -1


def test_no_limit_turns_each_global_limit_off():
    assert globalLimitPreferences(limits()) == {
        "max_ratio_enabled": False,
        "max_seeding_time_enabled": False,
        "max_inactive_seeding_time_enabled": False,
        "max_ratio_act": seeding.SEED_ACTION_MAP["pause"],
    }


def test_set_limits_become_qbittorrents_global_limits():
    prefs = globalLimitPreferences(limits(ratio=2, time=10080, inactive=60, action="remove"))
    assert prefs["max_ratio_enabled"] is True and prefs["max_ratio"] == 2.0
    assert prefs["max_seeding_time_enabled"] is True and prefs["max_seeding_time"] == 10080
    assert prefs["max_inactive_seeding_time_enabled"] is True and prefs["max_inactive_seeding_time"] == 60
    assert prefs["max_ratio_act"] == seeding.SEED_ACTION_MAP["remove"]


async def test_sync_writes_only_what_differs_and_puts_back_a_change_made_in_qbittorrent():
    wanted = limits(ratio=2)
    client = FakeClient(globalLimitPreferences(wanted))
    assert await syncGlobalLimits(client, wanted) is False
    assert client.writes == []

    # Someone raises the ratio in qBittorrent's own settings.
    client.prefs["max_ratio"] = 5.0
    assert await syncGlobalLimits(client, wanted) is True
    assert client.writes == [{"max_ratio": 2.0}]


def test_torrents_follow_the_global_limits_unless_their_profile_overrides():
    assert resolve_share_limits(limits(ratio=2), None) == (USE_GLOBAL_LIMIT, USE_GLOBAL_LIMIT, USE_GLOBAL_LIMIT)

    profile = SimpleNamespace(seed_ratio_limit=3.0, seed_time_limit=None, inactive_seed_time_limit=120)
    assert resolve_share_limits(limits(ratio=2), profile) == (3.0, USE_GLOBAL_LIMIT, 120)
    # With overrides off, the profile's values are ignored.
    assert resolve_share_limits(limits(ratio=2, allow_override=False), profile) == (
        USE_GLOBAL_LIMIT,
        USE_GLOBAL_LIMIT,
        USE_GLOBAL_LIMIT,
    )


async def test_a_seed_hold_removes_every_limit():
    client = FakeClient()
    await hold_share_limits(client, "abc")
    assert client.shareLimits["abc"] == (NO_LIMIT, NO_LIMIT, NO_LIMIT)
    assert client.tags["abc"] == [seeding.SEED_HOLD_TAG]


async def test_a_new_torrent_is_set_to_follow_the_global_limits(monkeypatch):
    async def defaults():
        return limits(ratio=2)

    async def noMinimum(torrent_hash):
        return None

    monkeypatch.setattr(seeding, "get_global_seed_defaults", defaults)
    monkeypatch.setattr(seeding, "indexer_minimum_for", noMinimum)
    client = FakeClient()
    await seeding.apply_seeding_limits(client, "abc")
    assert client.shareLimits["abc"] == (USE_GLOBAL_LIMIT, USE_GLOBAL_LIMIT, USE_GLOBAL_LIMIT)
    assert client.prefs["max_ratio"] == 2.0


def test_a_torrent_following_the_global_limit_is_measured_against_it():
    torrent = SimpleNamespace(
        ratio=2.5, ratio_limit=USE_GLOBAL_LIMIT, seeding_time=0, seeding_time_limit=USE_GLOBAL_LIMIT
    )
    assert goal_met(torrent, limits(ratio=2)) is True
    assert goal_met(torrent, limits(ratio=3)) is False
    assert goal_met(torrent, limits()) is False

    own = SimpleNamespace(ratio=2.5, ratio_limit=2.0, seeding_time=0, seeding_time_limit=NO_LIMIT)
    assert goal_met(own, limits()) is True
    unlimited = SimpleNamespace(ratio=9.0, ratio_limit=NO_LIMIT, seeding_time=10**6, seeding_time_limit=NO_LIMIT)
    assert goal_met(unlimited, limits(ratio=1, time=1)) is False
