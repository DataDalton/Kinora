"""
Smart seeding and reliability rules engine.

Evaluated once per cycle by the seeding-monitor Celery task. Applies:
- Active-peer-aware seeding (pause when idle, resume when peers return)
- Rare-torrent preservation (keep seeding scarce content)
- Per-indexer hit-and-run protection (never stop before tracker minimums)
- Off-peak scheduling (pause or throttle outside configured hours/days)
- Seed-then-cleanup (remove imported torrents once goals and tracker minimums are met; opt-in)
- Disk-space-aware pausing (pause downloads on a filesystem low on free space; never deletes)
- Stalled/failed auto-recovery (blocklist and re-queue the media item; opt-in)
- Stalled download notices (one per stall, for downloads auto-recovery leaves alone)
- VPN kill switch + forwarded-port sync + drift notifications

Per-torrent rule timers live in the durable torrent_rule_state table (not the
cache) so countdowns survive restarts. Torrents auto-paused by a rule are tagged
so only rule-paused torrents are auto-resumed, never user-paused ones. Cleanup and
auto-recovery delete torrents, so they only act on torrents Kinora added, which have a
download history row.
"""

import os
import shutil
import logging
from datetime import datetime, timedelta, timezone
from typing import Dict, Any, List, Optional, Tuple

from app.services import media_status, media_types, notifications
from app.db import get_pool
from app.services.download_clients.qbittorrent import (
    METADATA_CHECK_TAG,
    SEED_HELP_PENDING_TAG,
    SEED_HELP_TAG,
    get_qbittorrent_client,
)
from app.services.download_clients.base import USE_GLOBAL_LIMIT, TorrentState
from app.services.automation_settings import BYTES_PER_GB
from app.services.seeding import (
    SEED_HOLD_TAG,
    get_global_seed_defaults,
    syncGlobalLimits,
    hold_share_limits,
    resolve_share_limits,
)
from app.services.notifications import (
    create_notification,
    SEVERITY_ERROR,
    SEVERITY_SUCCESS,
    SEVERITY_WARNING,
    SEVERITY_INFO,
)

logger = logging.getLogger(__name__)

AUTOPAUSE_TAG = "kinora-autopause"
VPNKILL_TAG = "kinora-vpnkill"

# A torrent paused for having no leechers stops announcing, so its leecher count never updates.
# It resumes for PEER_CHECK_MINUTES once every PEER_CHECK_INTERVAL_MINUTES to announce and
# learn whether anyone wants it, and pauses again when no leecher shows up.
PEER_CHECK_INTERVAL_MINUTES = 6 * 60
PEER_CHECK_MINUTES = 15


def isRare(torrent, automation: Dict[str, Any]) -> bool:
    """Whether rare-torrent preservation covers a torrent, with fewer seeds than the threshold.
    Zero seeds means the tracker has not answered, so it does not count as rare."""
    return automation["rare_seed_preserve_enabled"] and 0 < torrent.num_complete < automation["rare_seed_threshold"]


def rareHoldEnds(torrent, automation: Dict[str, Any]) -> bool:
    """Whether a rare torrent's hold may end. An unknown seed count of zero keeps it."""
    return not automation["rare_seed_preserve_enabled"] or torrent.num_complete >= automation["rare_seed_threshold"]


def hour_in_window(hour: int, start: int, end: int) -> bool:
    """Whether an hour falls inside a [start, end) window that may wrap midnight."""
    if start == end:
        return True
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def goal_met(torrent, global_defaults: Dict[str, Any]) -> bool:
    """
    Whether a torrent has reached its ratio or seeding-time limit. A torrent that follows
    the global limit is measured against Kinora's global value, which qBittorrent holds.
    """

    def effective(limit, globalValue):
        return globalValue if limit == USE_GLOBAL_LIMIT else limit

    ratioLimit = effective(torrent.ratio_limit, global_defaults.get("ratio"))
    if ratioLimit is not None and ratioLimit > 0 and torrent.ratio >= ratioLimit:
        return True
    timeLimit = effective(torrent.seeding_time_limit, global_defaults.get("time"))
    if timeLimit is not None and timeLimit > 0 and torrent.seeding_time >= timeLimit * 60:
        return True
    return False


def _auto_recovery_on(profile_auto_recovery: Optional[bool], automation: Dict[str, Any]) -> bool:
    """The profile's auto-recovery switch when it sets one, the global switch otherwise."""
    if profile_auto_recovery is not None:
        return bool(profile_auto_recovery)
    return bool(automation["auto_recovery_enabled"])


def stallTimeoutPassed(stalled_since, automation: Dict[str, Any], now_dt) -> bool:
    """Whether a download stalled since stalled_since has reached the auto-recovery stall timeout."""
    elapsed_min = (now_dt - stalled_since).total_seconds() / 60.0
    return elapsed_min >= automation["stall_timeout_minutes"]


def hasFreeSpace(path: str, automation: Dict[str, Any], size: int = 0) -> bool:
    """
    Whether the filesystem holding path keeps the configured minimum free space after size
    more bytes are written. Always True when disk-space pausing is off, or when the free
    space cannot be read.
    """
    if not automation["disk_pause_enabled"]:
        return True
    try:
        usage = shutil.disk_usage(path)
    except (OSError, TypeError, ValueError) as e:
        logger.warning(f"Could not read the free space of {path}: {e}")
        return True
    freeAfter = usage.free - size
    threshold = automation["disk_min_free_gb"]
    if automation["disk_min_free_unit"] == "percent":
        return not usage.total or freeAfter * 100 / usage.total >= threshold
    return freeAfter >= threshold * BYTES_PER_GB


async def folderHasRoom(conn, folder: Optional[Dict[str, Any]], size: Optional[int]) -> bool:
    """
    Whether a download of size bytes fits in a root folder's download path under the
    configured minimum free space. A download with no resolved folder is not checked.
    """
    if not folder or not folder.get("download_path"):
        return True
    from app.services.automation_settings import loadAutomation

    return hasFreeSpace(folder["download_path"], await loadAutomation(conn), size or 0)


def minFreeLabel(automation: Dict[str, Any]) -> str:
    """The configured minimum free space as text, such as 10 GB or 10%."""
    threshold = automation["disk_min_free_gb"]
    return f"{threshold}%" if automation["disk_min_free_unit"] == "percent" else f"{threshold} GB"


class SeedingRulesEngine:
    def __init__(self):
        self._flag_cache: Dict[Tuple[str, int], Tuple[bool, Optional[bool]]] = {}

    async def run(self) -> Dict[str, Any]:
        self._flag_cache.clear()
        client = await get_qbittorrent_client()
        if not client:
            return {"status": "skipped", "reason": "qBittorrent not configured"}

        defaults = await get_global_seed_defaults()
        self._defaults = defaults
        automation = defaults["automation"]

        # VPN kill switch and forwarded-port sync run first, before per-torrent rules.
        await self._apply_vpn_safety(client, automation)

        # Kinora's seeding limits are qBittorrent's global limits. Writing them each cycle
        # sets them on startup and puts back a change made in qBittorrent's own settings.
        try:
            await syncGlobalLimits(client, defaults)
        except Exception as e:
            logger.warning(f"Could not write the global seeding limits into qBittorrent: {e}")

        # A metadata-only torrent of the mesh malware check has no data and is removed by
        # that check, so no rule acts on it. A torrent mesh seed help re-added points at
        # library files, so no rule, cleanup or recovery acts on it either. Seed help pauses
        # and stops it by its own rule, and never deletes its files.
        torrents = [
            t
            for t in await client.get_torrents()
            if METADATA_CHECK_TAG not in (t.tags or []) and SEED_HELP_TAG not in (t.tags or [])
        ]
        if not torrents:
            return {"status": "success", "evaluated": 0}

        pool = await get_pool()
        # Single statements on the pool, so no connection is held while qBittorrent is asked or told to act.
        conn = pool
        hashes = [t.hash for t in torrents]
        history_map = await self._load_history(conn, hashes)
        indexer_rules = await self._load_indexer_rules(conn)
        rule_states = await self._load_rule_states(conn, hashes)

        # Local wall-clock time so the off-peak window and day-of-week honor the
        # server timezone (TZ env), matching what the settings UI states. Rule
        # timers use elapsed differences, so the timezone choice does not affect them.
        now_dt = datetime.now()
        hour = now_dt.hour
        weekday = now_dt.weekday()  # 0 = Monday

        # Global off-peak alternative-speed handling (once per cycle).
        await self._apply_offpeak_alt_speed(client, automation, hour, weekday)

        disk_low = self._check_disk_low(torrents, automation)

        actions = {"paused": 0, "resumed": 0, "cleaned": 0, "recovered": 0}

        # Ask the mesh node to scrape downloads that stalled with no peers, for dead torrent
        # reports. This runs before the rules so a torrent auto-recovery removes in this
        # cycle has its tracker list read while it is still in qBittorrent.
        try:
            from app.services.mesh.publish import noteStalledTorrents

            removingSoon = await self._recovery_due(conn, torrents, history_map, rule_states, automation, now_dt)
            await noteStalledTorrents(conn, client, torrents, removingSoon)
        except Exception as e:
            logger.warning(f"Could not check stalled downloads for the mesh: {e}")

        for torrent in torrents:
            ctx = history_map.get(torrent.hash)
            try:
                await self._evaluate(
                    conn,
                    client,
                    torrent,
                    ctx,
                    automation,
                    indexer_rules,
                    rule_states,
                    now_dt,
                    hour,
                    weekday,
                    torrent.hash in disk_low,
                    actions,
                )
            except Exception as e:
                logger.warning(f"Seeding rule error for {torrent.hash[:8]}: {e}")

        # Prune rule-state rows for torrents no longer present.
        await conn.execute("DELETE FROM torrent_rule_state WHERE torrent_hash <> ALL($1)", hashes)
        await conn.execute(
            "DELETE FROM raised_conditions WHERE starts_with(key, $1) AND key <> ALL($2::text[])",
            notifications.DOWNLOAD_STALLED_PREFIX,
            [f"{notifications.DOWNLOAD_STALLED_PREFIX}{torrentHash}" for torrentHash in hashes],
        )

        return {"status": "success", "evaluated": len(torrents), **actions}

    # ------------------------------------------------------------------
    # VPN safety
    # ------------------------------------------------------------------
    async def _apply_vpn_safety(self, client, automation: Dict[str, Any]) -> None:
        """Open static forwarded ports, sync the forwarded port and enforce the kill switch when enabled."""
        try:
            from app.services.gluetun import (
                applyConfiguredPorts,
                get_gluetun_client,
                get_kinora_public_ip,
                qbittorrentPort,
                testReachability,
            )

            gluetun = await get_gluetun_client()
            if not gluetun:
                return

            # Runs every cycle regardless of the sync toggle, since gluetun drops these ports
            # whenever the tunnel reconnects and the port is closed until they are sent again.
            openPorts = await applyConfiguredPorts(gluetun, automation)

            if automation["vpn_port_sync_enabled"]:
                await self._sync_forwarded_port(client, gluetun, qbittorrentPort(openPorts, automation))

            if automation["vpn_kill_switch_enabled"]:
                vpn_status = await gluetun.get_vpn_status()
                pub = await gluetun.get_public_ip()
                client_ip = pub.get("public_ip") if pub else None
                kinora_ip = await get_kinora_public_ip()
                leak = (vpn_status != "running") or bool(client_ip and kinora_ip and client_ip == kinora_ip)
                await self._enforce_kill_switch(client, leak)
        except Exception as e:
            logger.warning(f"VPN safety check failed: {e}")
            return

        # Whether the provider really forwards the open ports, for the settings pages. Runs after
        # the safety checks and on its own, so a failed test never holds them back.
        try:
            await testReachability(
                gluetun, openPorts if openPorts is not None else await gluetun.get_forwarded_ports()
            )
        except Exception as e:
            logger.warning(f"Testing whether the forwarded ports are reachable failed: {e}")

    async def _sync_forwarded_port(self, client, gluetun, staticPort: Optional[int]) -> None:
        """Match qBittorrent's listen port to the VPN forwarded port, notify on drift."""
        # A static port set in Kinora and open in gluetun is qBittorrent's. Otherwise the
        # provider assigned the port.
        port = staticPort or await gluetun.get_forwarded_port()
        if not port:
            return
        prefs = await client.get_preferences()
        current = prefs.get("listen_port")
        if current != port:
            await client.set_preferences({"listen_port": port})
            logger.info(f"Synced qBittorrent listen port to VPN forwarded port {port}")
            await create_notification(
                type=notifications.PORT_DRIFT,
                title="VPN forwarded port changed",
                message=f"qBittorrent's listen port was synced to {port}.",
                severity=SEVERITY_INFO,
                data={"port": port, "previous": current},
                dedup_window_seconds=600,
            )

    async def _enforce_kill_switch(self, client, leak: bool) -> None:
        """
        Pause all active torrents on a VPN leak/down, resume when healthy. State is
        derived from a tag (durable) rather than cache, so a cache flush can never
        leave torrents stuck paused.
        """
        torrents = await client.get_torrents()
        tagged = [t for t in torrents if VPNKILL_TAG in (t.tags or [])]

        if leak:
            paused = 0
            for t in torrents:
                if METADATA_CHECK_TAG in (t.tags or []) or SEED_HELP_PENDING_TAG in (t.tags or []):
                    # Stopped without the kill switch tag, so a restored VPN never resumes it
                    # into a real download. The malware check and seed help remove it after
                    # their timeouts, without its files.
                    await client.pause_torrent(t.hash)
                    continue
                if VPNKILL_TAG not in (t.tags or []) and t.state in (
                    TorrentState.DOWNLOADING,
                    TorrentState.SEEDING,
                    TorrentState.QUEUED,
                ):
                    await client.pause_torrent(t.hash)
                    await client.set_tags(t.hash, [VPNKILL_TAG])
                    paused += 1
            if paused > 0:
                await self._vpn_alert(SEVERITY_ERROR, f"VPN unsafe: paused {paused} torrent(s)")
                await create_notification(
                    type=notifications.VPN_KILLSWITCH,
                    title="VPN kill switch engaged",
                    message=f"The VPN tunnel is down or leaking. Paused {paused} torrent(s).",
                    severity=SEVERITY_ERROR,
                    dedup_window_seconds=300,
                )
                logger.warning(f"VPN kill switch engaged: paused {paused} torrents")
        elif tagged:
            for t in tagged:
                await client.resume_torrent(t.hash)
                await client.remove_tags(t.hash, [VPNKILL_TAG])
            await self._vpn_alert(SEVERITY_SUCCESS, "VPN restored: resumed paused torrents")
            await create_notification(
                type=notifications.VPN_RESTORED,
                title="VPN restored",
                message=f"The VPN tunnel is healthy again. Resumed {len(tagged)} torrent(s).",
                severity=SEVERITY_SUCCESS,
            )
            logger.info("VPN kill switch released: resumed torrents")

    async def _vpn_alert(self, severity: str, message: str) -> None:
        try:
            from app.core.webtransport import webtransport_manager

            await webtransport_manager.send_vpn_alert(None, severity, message)
        except Exception as e:
            logger.debug(f"VPN alert push failed: {e}")

    # ------------------------------------------------------------------
    # Loaders
    # ------------------------------------------------------------------
    async def _load_history(self, conn, hashes) -> Dict[str, Dict[str, Any]]:
        if not hashes:
            return {}
        rows = await conn.fetch(
            "SELECT torrent_hash, media_id, media_type, indexer, torrent_title, status "
            "FROM download_history WHERE torrent_hash = ANY($1)",
            hashes,
        )
        return {r["torrent_hash"]: dict(r) for r in rows}

    async def _load_indexer_rules(self, conn) -> Dict[str, Dict[str, Any]]:
        rows = await conn.fetch(
            "SELECT indexer, min_ratio, min_seed_minutes FROM indexer_seed_rules WHERE enabled = TRUE"
        )
        return {
            r["indexer"].lower(): {
                "min_ratio": r["min_ratio"],
                "min_seed_seconds": r["min_seed_minutes"] * 60,
            }
            for r in rows
        }

    async def _load_rule_states(self, conn, hashes) -> Dict[str, Dict[str, Any]]:
        if not hashes:
            return {}
        rows = await conn.fetch(
            "SELECT torrent_hash, no_peers_since, stalled_since FROM torrent_rule_state WHERE torrent_hash = ANY($1)",
            hashes,
        )
        return {
            r["torrent_hash"]: {
                "no_peers_since": r["no_peers_since"],
                "stalled_since": r["stalled_since"],
            }
            for r in rows
        }

    async def _set_timer(self, conn, torrent_hash: str, column: str, value) -> None:
        await conn.execute(
            f"""
            INSERT INTO torrent_rule_state (torrent_hash, {column}, updated_at)
            VALUES ($1, $2, NOW())
            ON CONFLICT (torrent_hash) DO UPDATE SET {column} = $2, updated_at = NOW()
            """,
            torrent_hash,
            value,
        )

    async def _get_media_flags(
        self, conn, media_type: Optional[str], media_id: Optional[int]
    ) -> Tuple[bool, Optional[bool]]:
        """Return (seed_then_cleanup, auto_recovery) profile flags for a media item."""
        if not media_type or not media_id:
            return (False, None)
        key = (media_type, media_id)
        if key in self._flag_cache:
            return self._flag_cache[key]

        table = media_types.itemTable(media_type)
        result: Tuple[bool, Optional[bool]] = (False, None)
        if table:
            row = await conn.fetchrow(
                f"""
                SELECT mp.seed_then_cleanup, mp.auto_recovery
                FROM {table} m
                LEFT JOIN media_profiles mp ON m.media_profile_id = mp.id
                WHERE m.id = $1
                """,
                media_id,
            )
            if row:
                result = (bool(row["seed_then_cleanup"]), row["auto_recovery"])
        self._flag_cache[key] = result
        return result

    # ------------------------------------------------------------------
    # Off-peak / disk
    # ------------------------------------------------------------------
    def _offpeak_restrict(self, automation: Dict[str, Any], hour: int, weekday: int) -> bool:
        """True when the current hour is inside the off-peak window, where the throttle
        or pause action applies. The window is defined directly by the user."""
        if not automation["offpeak_enabled"]:
            return False
        days = automation["offpeak_days"]
        if days and weekday not in days:
            return False  # schedule does not apply today
        return hour_in_window(hour, automation["offpeak_start_hour"], automation["offpeak_end_hour"])

    def _check_disk_low(self, torrents, automation: Dict[str, Any]) -> set:
        """
        Hashes of the unfinished torrents whose save path sits on a filesystem below the
        minimum free space. Each distinct filesystem is measured once. A save path the
        backend cannot see is never counted as low.
        """
        if not automation["disk_pause_enabled"]:
            return set()
        lowByDevice: Dict[int, bool] = {}
        low = set()
        for torrent in torrents:
            if torrent.progress >= 1.0 or not torrent.save_path:
                continue
            try:
                device = os.stat(torrent.save_path).st_dev
            except OSError:
                continue
            if device not in lowByDevice:
                lowByDevice[device] = not hasFreeSpace(torrent.save_path, automation)
            if lowByDevice[device]:
                low.add(torrent.hash)
        return low

    async def _apply_offpeak_alt_speed(self, client, automation, hour, weekday):
        if not automation["offpeak_enabled"] or automation["offpeak_action"] != "alt_speed":
            return
        want_alt = self._offpeak_restrict(automation, hour, weekday)
        try:
            transfer = await client.get_transfer_info()
            current_alt = bool(transfer.get("use_alt_speed_limits", False))
            if want_alt != current_alt:
                await client.toggle_alternative_speed_limits()
        except Exception as e:
            logger.debug(f"Off-peak alt-speed toggle failed: {e}")

    # ------------------------------------------------------------------
    # Per-torrent evaluation
    # ------------------------------------------------------------------
    async def _evaluate(
        self,
        conn,
        client,
        torrent,
        ctx,
        automation,
        indexer_rules,
        rule_states,
        now_dt,
        hour,
        weekday,
        disk_low,
        actions,
    ):
        tags = torrent.tags or []
        rule_paused = AUTOPAUSE_TAG in tags
        indexer = (ctx or {}).get("indexer")
        state = rule_states.get(torrent.hash, {})

        seed_then_cleanup, profile_auto_recovery = await self._get_media_flags(
            conn, (ctx or {}).get("media_type"), (ctx or {}).get("media_id")
        )

        # Hit-and-run protection status.
        hr = indexer_rules.get(indexer.lower()) if indexer else None
        hr_met = True
        if hr:
            hr_met = torrent.ratio >= hr["min_ratio"] and torrent.seeding_time >= hr["min_seed_seconds"]

        is_complete = torrent.progress >= 1.0 or torrent.state == TorrentState.SEEDING
        hr_unmet = bool(hr) and not hr_met
        rare = is_complete and isRare(torrent, automation)

        # Share limit hold. While the indexer's minimum is unmet, or a finished torrent is rare,
        # qBittorrent's own limits stay unlimited so it cannot pause or remove the torrent. Once
        # neither applies, the normal limits apply again.
        held = SEED_HOLD_TAG in tags
        if (hr_unmet or rare) and not held:
            await hold_share_limits(client, torrent.hash)
        elif held and not hr_unmet and not rare and rareHoldEnds(torrent, automation):
            await self._release_seed_hold(conn, client, torrent, ctx)

        # ---- Downloading torrents: auto-recovery + disk-aware pause ----
        if not is_complete:
            # Auto-recovery deletes the torrent, so it only runs on torrents Kinora added.
            auto_recovery = ctx is not None and _auto_recovery_on(profile_auto_recovery, automation)
            if auto_recovery:
                if await self._handle_stall(conn, client, torrent, ctx, automation, state, now_dt):
                    actions["recovered"] += 1
                    return
            elif ctx is not None and ctx.get("status") in media_status.IN_CLIENT_STATUSES:
                if await self._stallOverdue(conn, torrent, automation, state, now_dt):
                    await self._announceStall(conn, torrent, ctx)

            # Disk-aware pausing of active downloads (pause only, never delete).
            if disk_low and torrent.state == TorrentState.DOWNLOADING and not rule_paused:
                await client.pause_torrent(torrent.hash)
                await client.set_tags(torrent.hash, [AUTOPAUSE_TAG])
                actions["paused"] += 1
            elif not disk_low and rule_paused and torrent.state == TorrentState.PAUSED:
                await client.resume_torrent(torrent.hash)
                await client.remove_tags(torrent.hash, [AUTOPAUSE_TAG])
                actions["resumed"] += 1
            return

        # ---- Complete torrents: preservation, cleanup, pause/resume ----
        if not hr_met or rare:
            # Never stop a protected torrent. Resume it if a rule paused it.
            if torrent.state == TorrentState.PAUSED and rule_paused:
                await client.resume_torrent(torrent.hash)
                await client.remove_tags(torrent.hash, [AUTOPAUSE_TAG])
                actions["resumed"] += 1
            return

        # Seed-then-cleanup once goals and tracker minimums are met (opt-in only). Only a
        # torrent Kinora added and imported, with no file waiting in the manual import
        # queue, is deleted with its files.
        cleanup_enabled = seed_then_cleanup or automation["seed_then_cleanup_enabled"]
        if (
            cleanup_enabled
            and hr_met
            and goal_met(torrent, getattr(self, "_defaults", {}) or {})
            and await self._cleanup_allowed(conn, torrent.hash, ctx)
        ):
            await client.delete_torrent(torrent.hash, delete_files=True)
            await conn.execute(
                "UPDATE download_history SET status = 'removed', import_retry_started_at = NULL, updated_at = NOW() "
                "WHERE torrent_hash = $1",
                torrent.hash,
            )
            await conn.execute("DELETE FROM torrent_rule_state WHERE torrent_hash = $1", torrent.hash)
            actions["cleaned"] += 1
            return

        # Determine whether any rule wants this torrent paused now.
        wants_pause = False

        if automation["offpeak_action"] == "pause" and self._offpeak_restrict(automation, hour, weekday):
            wants_pause = True

        if automation["active_peer_pause_enabled"]:
            if torrent.num_incomplete == 0:
                since = state.get("no_peers_since")
                if since is None:
                    await self._set_timer(conn, torrent.hash, "no_peers_since", now_dt)
                    since = now_dt
                elapsed_min = (now_dt - since).total_seconds() / 60.0
                pauseAfter = automation["active_peer_pause_minutes"]
                if rule_paused and elapsed_min >= pauseAfter + PEER_CHECK_INTERVAL_MINUTES:
                    # Moves the timer back so the torrent runs for the check window before the
                    # no-leecher limit is reached again.
                    since = now_dt - timedelta(minutes=pauseAfter - PEER_CHECK_MINUTES)
                    await self._set_timer(conn, torrent.hash, "no_peers_since", since)
                    elapsed_min = pauseAfter - PEER_CHECK_MINUTES
                if elapsed_min >= pauseAfter:
                    wants_pause = True
            elif state.get("no_peers_since") is not None:
                await self._set_timer(conn, torrent.hash, "no_peers_since", None)

        if wants_pause and torrent.state == TorrentState.SEEDING:
            await client.pause_torrent(torrent.hash)
            await client.set_tags(torrent.hash, [AUTOPAUSE_TAG])
            actions["paused"] += 1
        elif not wants_pause and rule_paused and torrent.state == TorrentState.PAUSED:
            await client.resume_torrent(torrent.hash)
            await client.remove_tags(torrent.hash, [AUTOPAUSE_TAG])
            actions["resumed"] += 1

    async def _cleanup_allowed(self, conn, torrent_hash: str, ctx) -> bool:
        """Whether seed-then-cleanup may delete a torrent, which Kinora must have added and imported in full."""
        if ctx is None or ctx.get("status") not in media_status.COMPLETED_STATUSES:
            return False
        pendingImport = await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM import_queue WHERE torrent_hash = $1 AND status = 'pending')",
            torrent_hash,
        )
        return not pendingImport

    async def _release_seed_hold(self, conn, client, torrent, ctx) -> None:
        """Apply the profile or global share limits a seed hold kept off, and remove the hold tag."""
        from types import SimpleNamespace

        profile = None
        media_type = (ctx or {}).get("media_type")
        table = media_types.itemTable(media_type)
        if table and (ctx or {}).get("media_id"):
            row = await conn.fetchrow(
                f"""
                SELECT mp.seed_ratio_limit, mp.seed_time_limit, mp.inactive_seed_time_limit
                FROM {table} m
                JOIN media_profiles mp ON m.media_profile_id = mp.id
                WHERE m.id = $1
                """,
                ctx["media_id"],
            )
            if row:
                profile = SimpleNamespace(**dict(row))
        ratio, seeding_time, inactive = resolve_share_limits(getattr(self, "_defaults", {}) or {}, profile)
        await client.set_share_limits(
            torrent.hash,
            ratio_limit=ratio,
            seeding_time_limit=seeding_time,
            inactive_seeding_time_limit=inactive,
        )
        await client.remove_tags(torrent.hash, [SEED_HOLD_TAG])
        logger.info(f"Seeding minimum met for {torrent.hash[:8]}, normal share limits applied")

    async def _recovery_due(self, conn, torrents, history_map, rule_states, automation, now_dt) -> List[str]:
        """
        Hashes of the downloads auto-recovery removes in this cycle if they are still stalled.
        Uses the same switch and stall timer as _handle_stall.
        """
        due = []
        for torrent in torrents:
            since = rule_states.get(torrent.hash, {}).get("stalled_since")
            if since is None or not stallTimeoutPassed(since, automation, now_dt):
                continue
            ctx = history_map.get(torrent.hash)
            if ctx is None:
                continue
            _, profile_auto_recovery = await self._get_media_flags(
                conn, (ctx or {}).get("media_type"), (ctx or {}).get("media_id")
            )
            if _auto_recovery_on(profile_auto_recovery, automation):
                due.append(torrent.hash)
        return due

    async def _announceStall(self, conn, torrent, ctx) -> None:
        """Tell whoever manages downloads once that a download stopped receiving data. The torrent is left alone."""
        # A torrent still waiting for its file list is given up by the validation monitor.
        if "validating" in (torrent.tags or []) or torrent.state == TorrentState.ERROR:
            return
        from app.services import failed_downloads

        title = await failed_downloads.itemTitle(conn, ctx.get("media_type"), ctx.get("media_id"))
        await notifications.raiseCondition(
            conn,
            f"{notifications.DOWNLOAD_STALLED_PREFIX}{torrent.hash}",
            f"The download of {title or torrent.name} has stalled",
            f"{torrent.name} has no seeds and stopped at {torrent.progress * 100:.0f}%. "
            "It keeps waiting for seeds, and the Downloads page can try the next release instead.",
            data={
                "media_type": ctx.get("media_type"),
                "media_id": ctx.get("media_id"),
                "torrent_hash": torrent.hash,
            },
        )

    async def _stallOverdue(self, conn, torrent, automation, state, now_dt) -> bool:
        """Track since when a download is stalled or errored, and return whether that reached the stall timeout."""
        # Only genuinely stuck downloads count as stalled. A torrent paused by the
        # disk-low or VPN kill-switch rules, or one waiting in the queue, also has
        # zero speed but must never be treated as stalled and auto-removed.
        stalled = torrent.state == TorrentState.ERROR or (
            torrent.state == TorrentState.DOWNLOADING and torrent.num_complete == 0 and torrent.download_speed == 0
        )

        if not stalled:
            if state.get("stalled_since") is not None:
                await self._set_timer(conn, torrent.hash, "stalled_since", None)
                await notifications.clearCondition(conn, f"{notifications.DOWNLOAD_STALLED_PREFIX}{torrent.hash}")
            return False

        since = state.get("stalled_since")
        if since is None:
            await self._set_timer(conn, torrent.hash, "stalled_since", now_dt)
            return False

        return stallTimeoutPassed(since, automation, now_dt)

    async def _handle_stall(self, conn, client, torrent, ctx, automation, state, now_dt) -> bool:
        """
        Track a stalled/errored download and, once the timeout passes, blocklist the
        release, delete the torrent and move the media item out of downloading, so the
        wanted search downloads another release when it has no file. Auto-recovery is
        opt-in (per-profile or global setting). Returns True on recovery.
        """
        if not await self._stallOverdue(conn, torrent, automation, state, now_dt):
            return False

        media_type = (ctx or {}).get("media_type")
        media_id = (ctx or {}).get("media_id")
        title = (ctx or {}).get("torrent_title") or torrent.name

        # Blocklist the failing release so the re-search skips it.
        if media_types.itemTable(media_type) and media_id:
            try:
                await conn.execute(
                    """
                    INSERT INTO blocklist (media_type, media_id, release_title, reason)
                    SELECT $1::varchar, $2::integer, $3::varchar, $4::varchar
                    WHERE NOT EXISTS (
                        SELECT 1 FROM blocklist
                        WHERE media_type = $1 AND media_id = $2 AND release_title = $3
                    )
                    """,
                    media_type,
                    media_id,
                    title,
                    "Auto-recovery: download stalled",
                )
            except Exception as e:
                logger.warning(f"Could not blocklist the stalled release {title}. {e}")

        await client.delete_torrent(torrent.hash, delete_files=True)
        await conn.execute(
            """
            UPDATE download_history
            SET status = 'failed', error_message = 'Auto-recovery: download stalled',
                import_retry_started_at = NULL, updated_at = NOW()
            WHERE torrent_hash = $1
            """,
            torrent.hash,
        )
        # The item returns to completed when it has a file, such as during an upgrade or for
        # other episodes of a show, and to wanted otherwise, once no other download is active.
        await media_status.releaseDownloadingStatus(conn, media_type, media_id)
        await conn.execute("DELETE FROM torrent_rule_state WHERE torrent_hash = $1", torrent.hash)
        await create_notification(
            type=notifications.AUTO_RECOVERY,
            title="Download auto-recovered",
            message=f"'{title}' stalled and was blocklisted and re-queued for a new release.",
            severity=SEVERITY_WARNING,
            data={"media_type": media_type, "media_id": media_id},
        )
        logger.info(f"Auto-recovered stalled download {torrent.hash[:8]} ({title})")
        return True


seeding_rules_engine = SeedingRulesEngine()


async def run_seeding_rules() -> Dict[str, Any]:
    return await seeding_rules_engine.run()
