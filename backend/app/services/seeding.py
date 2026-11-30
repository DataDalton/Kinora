"""
Seeding limit resolution and application.

Kinora manages qBittorrent's global seeding limits. The limits saved in Kinora are written
into qBittorrent's preferences, and every torrent follows them through qBittorrent's "use
the global limit" value. A media profile that overrides a limit (when the client allows
overrides) writes its own value onto its torrents, and a limit set on one torrent from
the downloads page overrides both.

Stored limits are None for no limit. Times are in minutes.
"""

from typing import Optional, Tuple, Dict, Any, TYPE_CHECKING
import logging

from app.db import get_pool
from app.services.download_clients.base import NO_LIMIT, USE_GLOBAL_LIMIT

if TYPE_CHECKING:
    from app.services.download_clients.qbittorrent import QBittorrentClient
    from app.services.media_profile import MediaProfile

logger = logging.getLogger(__name__)

# qBittorrent max_ratio_act values for the action taken when a share limit is reached.
SEED_ACTION_MAP = {
    "pause": 0,
    "remove": 1,
    "remove_delete": 3,
}

# Tag on torrents whose share limits are held at unlimited until the indexer's minimum
# ratio and seed time are met. The seeding rules engine restores the normal limits then.
SEED_HOLD_TAG = "kinora-seed-hold"


async def indexer_minimum_for(torrent_hash: str) -> Optional[Dict[str, Any]]:
    """
    The enabled per-indexer seeding minimum of the indexer a torrent was downloaded from,
    or None when that indexer has no minimum.
    """
    try:
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT r.min_ratio, r.min_seed_minutes
                FROM download_history h
                JOIN indexer_seed_rules r ON lower(r.indexer) = lower(h.indexer)
                WHERE h.torrent_hash = $1 AND r.enabled = TRUE
                  AND (r.min_ratio > 0 OR r.min_seed_minutes > 0)
                LIMIT 1
                """,
                torrent_hash,
            )
    except Exception as e:
        logger.debug(f"Could not read the indexer seeding minimum for {torrent_hash[:8]}: {e}")
        return None
    return dict(row) if row else None


async def hold_share_limits(client: "QBittorrentClient", torrent_hash: str) -> None:
    """
    Set a torrent's share limits to no limit and tag it, so neither the global limits nor
    the global seed action can pause or remove it before the indexer's minimum is met. qBittorrent acts on whichever limit is reached first, so a minimum
    that needs both a ratio and a seed time cannot be expressed as qBittorrent limits.
    """
    await client.set_share_limits(
        torrent_hash,
        ratio_limit=NO_LIMIT,
        seeding_time_limit=NO_LIMIT,
        inactive_seeding_time_limit=NO_LIMIT,
    )
    await client.set_tags(torrent_hash, [SEED_HOLD_TAG])


async def get_global_seed_defaults() -> Dict[str, Any]:
    """
    Load the global seeding limits and automation settings from the enabled download
    client. Share limits are None for no limit, and the automation settings are the
    stored values over their defaults.
    """
    from app.services.automation_settings import enabledClientRow, mergeAutomation

    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await enabledClientRow(conn)

    if not row:
        return {
            "ratio": None,
            "time": None,
            "inactive": None,
            "action": "pause",
            "allow_override": True,
            "automation": mergeAutomation(None),
        }

    return {
        "ratio": row["seed_ratio_limit"],
        "time": row["seed_time_limit"],
        "inactive": row["inactive_seed_time_limit"],
        "action": row["seed_action"] or "pause",
        "allow_override": row["allow_profile_seed_override"],
        "automation": mergeAutomation(row["automation_settings"]),
    }


def resolve_share_limits(
    global_defaults: Dict[str, Any],
    profile: Optional["MediaProfile"],
) -> Tuple[float, int, int]:
    """
    The per-torrent (ratio_limit, seeding_time_limit, inactive_seeding_time_limit) for a
    torrent of an optional profile. A limit the profile overrides, when overrides are
    allowed, is the profile's value. Every other limit follows the global limit.
    """
    allow_override = global_defaults.get("allow_override", True)

    def pick(field: str) -> float:
        value = getattr(profile, field, None) if profile else None
        return value if allow_override and value is not None else USE_GLOBAL_LIMIT

    return (
        pick("seed_ratio_limit"),
        int(pick("seed_time_limit")),
        int(pick("inactive_seed_time_limit")),
    )


def globalLimitPreferences(global_defaults: Dict[str, Any]) -> Dict[str, Any]:
    """The qBittorrent preferences that hold Kinora's global seeding limits and seed action."""
    ratio = global_defaults.get("ratio")
    seedingTime = global_defaults.get("time")
    inactive = global_defaults.get("inactive")
    prefs: Dict[str, Any] = {
        "max_ratio_enabled": ratio is not None,
        "max_seeding_time_enabled": seedingTime is not None,
        "max_inactive_seeding_time_enabled": inactive is not None,
    }
    # A limit that is off keeps whatever number qBittorrent holds, which it ignores.
    if ratio is not None:
        prefs["max_ratio"] = float(ratio)
    if seedingTime is not None:
        prefs["max_seeding_time"] = int(seedingTime)
    if inactive is not None:
        prefs["max_inactive_seeding_time"] = int(inactive)
    act = SEED_ACTION_MAP.get(global_defaults.get("action") or "pause")
    if act is not None:
        prefs["max_ratio_act"] = act
    return prefs


async def syncGlobalLimits(client: "QBittorrentClient", global_defaults: Optional[Dict[str, Any]] = None) -> bool:
    """
    Write Kinora's global seeding limits into qBittorrent where they differ, so a change
    made in qBittorrent's own settings is put back. Returns True when anything changed.
    """
    defaults = global_defaults if global_defaults is not None else await get_global_seed_defaults()
    wanted = globalLimitPreferences(defaults)
    current = await client.get_preferences()
    changed = {key: value for key, value in wanted.items() if current.get(key) != value}
    if not changed:
        return False
    await client.set_preferences(changed)
    logger.info(f"Wrote Kinora's seeding limits into qBittorrent: {sorted(changed)}")
    return True


async def apply_seeding_limits(
    client: "QBittorrentClient",
    torrent_hash: str,
    profile: Optional["MediaProfile"] = None,
) -> None:
    """
    Apply a newly added torrent's share limits. It follows the global limits unless its
    profile overrides them. Failures are logged and swallowed so they never block a download.
    """
    try:
        defaults = await get_global_seed_defaults()
        try:
            await syncGlobalLimits(client, defaults)
        except Exception as e:
            logger.debug(f"Could not write the global seeding limits into qBittorrent: {e}")

        # A torrent from an indexer with a seeding minimum keeps unlimited share limits
        # until the minimum is met. The seeding rules engine then applies the limits below.
        if await indexer_minimum_for(torrent_hash) is not None:
            await hold_share_limits(client, torrent_hash)
            logger.info(f"Holding share limits for {torrent_hash[:8]} until the indexer's seeding minimum is met")
            return

        ratio, seeding_time, inactive = resolve_share_limits(defaults, profile)

        await client.set_share_limits(
            torrent_hash,
            ratio_limit=ratio,
            seeding_time_limit=seeding_time,
            inactive_seeding_time_limit=inactive,
        )
        logger.info(
            f"Applied seeding limits to {torrent_hash[:8]}: " f"ratio={ratio} time={seeding_time} inactive={inactive}"
        )
    except Exception as e:
        logger.warning(f"Failed to apply seeding limits to {torrent_hash[:8]}: {e}")
