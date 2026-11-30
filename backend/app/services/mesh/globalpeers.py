"""
Mesh peers for downloads from the global mesh, run by the peers task beside the invite version.

Both toggles take invite_global to add the global mesh, see reports.globalMode. Nothing here
runs while the mesh or the global switch is off.

Using global peers. The profile picks the release first, and the mesh only adds sources:
- only a download whose release privacy allows in the global mesh and whose torrent is known
  not to carry the private flag is looked up, since the lookup names its hash and a private
  tracker's torrent must never get a peer from outside its swarm
- the invite version adds members first. A global lookup is queued only while the torrent's
  connection cap still has room after them, and asks for no more providers than that room
- the mesh node runs it under a throwaway key, see globalnet.peerLookup, and returns the
  providers that agreed, with their qBittorrent ports
- providers are added with addPeers while there is room, fastest first by the speed each
  address sent at before, the same order the invite version uses. Only addresses that pass
  addresses.isPublicHost are handed to qBittorrent. One that sent nothing for
  SILENT_SECONDS since it was added, or since it last sent, is not added again to that torrent
- peers are only ever added. Nothing here bans a peer, and no member is dropped to make room

Serving strangers:
- mesh_global_provide lists the torrents this instance seeds that privacy allows in the global
  mesh and that are known not to carry the private flag, with qBittorrent's port. Seed help
  torrents stay invite only and are never listed. The node checks privacy again before it
  announces any of them and refreshes the announcements, see globalnet
- past PROVIDE_MAX torrents the ones with the most demand are listed, see demandRank
- for every stranger the node admitted, see globalserve, the bytes moved both ways are read
  from qBittorrent's peer list by IP and port, for the fairness the node orders waiters by
- with automatic limits, each pass measures the upload this instance's own activity leaves
  free and writes the caps for the node, see measureServing and globalserve.automaticCaps
- while strangers and no invite member download a torrent, its upload limit is held at the
  upload cap in effect, see globalserve.capsFor. No cap holds no limit. The previous limit is
  stored first and put back once no stranger
  downloaded it for HOLD_SECONDS, when an invite member starts downloading it, and when serving
  strangers is turned off. A limit someone changed in the meantime is left as they set it.
  Every way qBittorrent says no limit, zero or minus one, counts as zero, see serve._limit
- the upload slot raise stays invite only
"""

import datetime
import json
import logging
import time
from collections import OrderedDict
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import asyncpg

from app.services.mesh import addresses, globalrecords, globalserve, hostload, privacy, records, reports
from app.core.clock import utcNowNaive

logger = logging.getLogger("kinora.mesh")

# Torrents whose private flag is read per pass at most, for the provide list and for lookups.
PRIVATE_CHECKS_PER_PASS = 40
# Hashes this instance announces at most.
PROVIDE_MAX = 2000
# Torrents known to carry no private flag, kept so their flag is not read again. A torrent's
# private flag never changes, so a torrent read once as public stays public.
KNOWN_PUBLIC_MAX = 50000
_knownPublic: "OrderedDict[str, None]" = OrderedDict()

# A torrent is looked up again this often while it still has room, and asks for at most this many providers.
REASK_SECONDS = 300
WANT_MAX = 16
LOOKUPS_PER_PASS = 20

# A provider that sent nothing for this long is not added again to that torrent.
SILENT_SECONDS = 300
SPEED_ALPHA = 0.3

# A held upload limit is put back once no stranger downloaded the torrent for this long.
HOLD_SECONDS = 120


def _epoch(moment: datetime.datetime) -> float:
    return moment.replace(tzinfo=datetime.timezone.utc).timestamp()


async def _privateFlags(
    conn: asyncpg.Connection, client: Any, hashes: Iterable[str], budget: List[int]
) -> Dict[str, Optional[bool]]:
    """
    The private flag of each torrent as qBittorrent reports it, None when unknown or past the
    budget. A torrent once read as public is answered from _knownPublic without asking again.
    """
    flags: Dict[str, Optional[bool]] = {}
    for infoHash in hashes:
        if infoHash in _knownPublic:
            _knownPublic.move_to_end(infoHash)
            flags[infoHash] = False
            continue
        if budget[0] <= 0:
            flags[infoHash] = None
            continue
        budget[0] -= 1
        try:
            flag = (await client.get_torrent_properties(infoHash)).get("is_private")
        except Exception:
            flag = None
        if flag is True:
            await privacy.markPrivateTorrent(conn, infoHash)
        elif flag is False:
            _knownPublic[infoHash] = None
            while len(_knownPublic) > KNOWN_PUBLIC_MAX:
                _knownPublic.popitem(last=False)
        flags[infoHash] = flag if isinstance(flag, bool) else None
    return flags


async def demandRank(conn: asyncpg.Connection, torrents: Dict[str, Any], listed: Set[str]) -> Dict[str, Tuple]:
    """
    A sort key per hash, most wanted first. Strangers this instance serves the torrent to now
    come first, then the leechers of its swarm and those connected here, its upload speed, then
    whether it is listed already so the list does not churn, then the size of its swarm.
    """
    served = {
        r["info_hash"]: int(r["count"])
        for r in await conn.fetch(
            "SELECT info_hash, COUNT(*) AS count FROM mesh_global_serving "
            "WHERE expires_at > (NOW() AT TIME ZONE 'UTC') GROUP BY info_hash"
        )
    }
    rank: Dict[str, Tuple] = {}
    for infoHash, torrent in torrents.items():
        leechers = max(int(getattr(torrent, "num_incomplete", 0) or 0), 0)
        connected = max(int(getattr(torrent, "leechers", 0) or 0), 0)
        upload = max(int(getattr(torrent, "upload_speed", 0) or 0), 0)
        swarm = leechers + max(int(getattr(torrent, "num_complete", 0) or 0), 0)
        rank[infoHash] = (
            -served.get(infoHash, 0),
            -(leechers + connected),
            -upload,
            infoHash not in listed,
            -swarm,
            infoHash,
        )
    return rank


# Serving


async def refreshProvide(
    conn: asyncpg.Connection, client: Any, torrents: List[Any], serveOn: bool, policy: Dict[str, Any], btPort: Any
) -> Dict[str, int]:
    """
    Replace the hashes this instance announces to the global mesh with the torrents it seeds
    that privacy allows there and that are known public. Clears the list while serving
    strangers is off. Returns the hashes listed and added.
    """
    from app.services.download_clients.base import TorrentState
    from app.services.download_clients.qbittorrent import SEED_HELP_TAG
    from app.services.mesh.peers import isInternal

    if not serveOn or not isinstance(btPort, int) or not 0 < btPort < 65536:
        await conn.execute("DELETE FROM mesh_global_provide")
        return {"listed": 0, "added": 0}
    byHash = {
        t.hash.lower(): t
        for t in torrents
        if t.state == TorrentState.SEEDING
        and (t.progress or 0) >= 1
        and not isInternal(t)
        and SEED_HELP_TAG not in (t.tags or [])
        and records.isInfoHash((t.hash or "").lower())
    }
    allowed = await privacy.globalShareableHashes(conn, sorted(byHash), policy, globalrecords.BUILTIN_SITES)
    listed = {r["info_hash"] for r in await conn.fetch("SELECT info_hash FROM mesh_global_provide")}
    rank = await demandRank(conn, {h: byHash[h] for h in allowed}, listed)
    ordered = sorted(allowed, key=lambda h: rank[h])
    # The private flag is read for the most wanted torrents not listed yet first.
    fresh = [h for h in ordered if h not in listed]
    flags = await _privateFlags(conn, client, fresh, [PRIVATE_CHECKS_PER_PASS])
    keep = [h for h in ordered if h in listed or flags.get(h) is False][:PROVIDE_MAX]
    await conn.execute("DELETE FROM mesh_global_provide WHERE NOT (info_hash = ANY($1::text[]))", keep)
    if keep:
        await conn.execute(
            """
            INSERT INTO mesh_global_provide (info_hash, bt_port) SELECT h, $2 FROM unnest($1::text[]) AS h
            ON CONFLICT (info_hash) DO UPDATE SET bt_port = EXCLUDED.bt_port
            """,
            keep,
            btPort,
        )
    return {"listed": len(keep), "added": len([h for h in keep if h not in listed])}


async def inviteDownloads(conn: asyncpg.Connection, freshSeconds: float = 300) -> Set[str]:
    """The torrents invite members download from this instance now, by fetch message or by upload to them."""
    rows = await conn.fetch(
        """
        SELECT info_hash FROM mesh_fetch_in WHERE received_at > (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $1)
        UNION
        SELECT info_hash FROM mesh_live_transfers WHERE direction = 'up' AND updated_at > (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $1)
        """,
        float(freshSeconds),
    )
    return {r["info_hash"] for r in rows}


def matchAddress(peerList: Dict[str, Dict[str, Any]], host: str, port: Optional[int]) -> Optional[Dict[str, int]]:
    """The entry of qBittorrent's peer list for one address by IP and port, with its speeds and counters."""
    for entry in peerList.values():
        if not isinstance(entry, dict):
            continue
        entryHost = str(entry.get("ip") or "").lower().strip("[]")
        try:
            entryPort = int(entry.get("port") or 0)
        except TypeError, ValueError:
            continue
        if entryHost == host.lower() and (port is None or entryPort == port):
            return {
                "dl_speed": max(int(entry.get("dl_speed") or 0), 0),
                "up_speed": max(int(entry.get("up_speed") or 0), 0),
                "downloaded": max(int(entry.get("downloaded") or 0), 0),
                "uploaded": max(int(entry.get("uploaded") or 0), 0),
            }
    return None


async def _restoreLimit(conn: asyncpg.Connection, client: Any, row: Any, torrents: Dict[str, Any]) -> str:
    from app.services.mesh.serve import _limit

    torrent = torrents.get(row["info_hash"])
    outcome = "gone"
    if torrent is not None:
        if _limit(torrent.up_limit) != _limit(row["applied"]):
            # Someone set another limit while it was held, and that limit stays.
            outcome = "changed"
        else:
            await client.set_upload_limit(torrent.hash, _limit(row["previous"]))
            outcome = "restored"
    await conn.execute("DELETE FROM mesh_global_serve_limits WHERE info_hash = $1", row["info_hash"])
    return outcome


async def restoreLimits(
    conn: asyncpg.Connection, client: Any, torrents: Dict[str, Any], keep: Iterable[str] = ()
) -> List[str]:
    """Put back every held upload limit except those in keep. Returns the hashes handled."""
    keepSet = set(keep)
    done = []
    for row in await conn.fetch("SELECT info_hash, previous, applied, needed_at FROM mesh_global_serve_limits"):
        if row["info_hash"] in keepSet:
            continue
        try:
            await _restoreLimit(conn, client, row, torrents)
        except Exception as e:
            logger.info(f"Could not restore the upload limit of {row['info_hash'][:8]}. {e}")
            continue
        done.append(row["info_hash"])
    return done


async def serveStrangers(
    conn: asyncpg.Connection,
    client: Any,
    torrents: Dict[str, Any],
    settings: Dict[str, Any],
    serveOn: bool,
    inviteHashes: Set[str],
    downloading: bool = False,
) -> Dict[str, Any]:
    """
    Measure what each admitted stranger moved and hold the upload limit of torrents only strangers
    download at the upload cap. inviteHashes are the torrents invite members download now, which
    are never capped for strangers. With automatic limits the spare upload is measured first.
    """
    from app.services.mesh.serve import _limit

    if not serveOn:
        return {"restored": await restoreLimits(conn, client, torrents), "measured": 0, "limited": []}
    admitted = await conn.fetch(
        "SELECT public_key, info_hash, host, port FROM mesh_global_serving WHERE expires_at > (NOW() AT TIME ZONE 'UTC')"
    )
    byHash: Dict[str, List[Any]] = {}
    for row in admitted:
        byHash.setdefault(row["info_hash"], []).append(row)
    measured = 0
    strangerUp = 0
    for infoHash, rows in byHash.items():
        torrent = torrents.get(infoHash)
        if torrent is None:
            continue
        try:
            peerList = await client.get_torrent_peers(torrent.hash)
        except Exception as e:
            logger.info(f"Could not read the peers of torrent {infoHash[:8]}. {e}")
            continue
        for row in rows:
            entry = matchAddress(peerList or {}, row["host"], row["port"])
            if entry is None:
                continue
            strangerUp += entry["up_speed"]
            await conn.execute(
                "UPDATE mesh_global_serving SET uploaded = $3, downloaded = $4 WHERE public_key = $1 AND info_hash = $2",
                row["public_key"],
                infoHash,
                entry["uploaded"],
                entry["downloaded"],
            )
            measured += 1

    measure = None
    if (settings.get("global_serve_limits") or "auto") == "auto":
        measure = await measureServing(conn, client, strangerUp, downloading, settings.get("global_serve_measure"))
    capKib = globalserve.capsFor({**settings, "global_serve_measure": measure})["upload_kib"]
    if capKib is None:
        # Custom limits with no upload cap hold no limit, and any held one goes back.
        return {
            "measured": measured,
            "limited": [],
            "restored": await restoreLimits(conn, client, torrents),
            "measure": measure,
        }
    cap = int(capKib) * 1024
    held = {r["info_hash"]: r for r in await conn.fetch("SELECT * FROM mesh_global_serve_limits")}
    limited = []
    for infoHash in byHash:
        torrent = torrents.get(infoHash)
        if torrent is None or infoHash in inviteHashes:
            continue
        if infoHash in held:
            await conn.execute(
                "UPDATE mesh_global_serve_limits SET needed_at = (NOW() AT TIME ZONE 'UTC') WHERE info_hash = $1",
                infoHash,
            )
            continue
        previous = _limit(torrent.up_limit)
        if 0 < previous <= cap:
            continue
        try:
            await client.set_upload_limit(torrent.hash, cap)
        except Exception as e:
            logger.info(f"Could not hold the upload limit of {infoHash[:8]} for strangers. {e}")
            continue
        await conn.execute(
            "INSERT INTO mesh_global_serve_limits (info_hash, previous, applied) VALUES ($1, $2, $3) "
            "ON CONFLICT (info_hash) DO NOTHING",
            infoHash,
            previous,
            cap,
        )
        limited.append(infoHash)
    now = utcNowNaive()
    keep = {
        h
        for h, row in held.items()
        if h not in inviteHashes and (h in byHash or (now - row["needed_at"]).total_seconds() < HOLD_SECONDS)
    }
    keep |= set(limited)
    restored = await restoreLimits(conn, client, torrents, keep)
    return {"measured": measured, "limited": limited, "restored": restored, "measure": measure}


async def measureServing(
    conn: asyncpg.Connection, client: Any, strangerUpBps: int, downloading: bool, previousRaw: Any
) -> Dict[str, Any]:
    """
    Measure the upload this instance leaves free for strangers and store the automatic caps for
    the node. Upload and download speeds come from qBittorrent's transfer totals, and the host
    CPU and disk load from two samples a pass apart.
    """
    try:
        info = await client.get_transfer_info()
    except Exception as e:
        logger.info(f"Could not read qBittorrent's transfer totals. {e}")
        info = {}
    info = info if isinstance(info, dict) else {}
    totalUp = max(int(info.get("up_info_speed") or 0), 0)
    totalDown = max(int(info.get("dl_info_speed") or 0), 0)
    rateLimit = max(int(info.get("up_rate_limit") or 0), 0)
    if isinstance(previousRaw, str):
        try:
            previousRaw = json.loads(previousRaw)
        except ValueError:
            previousRaw = None
    previous = previousRaw if isinstance(previousRaw, dict) else {}
    cpu = hostload.cpuSample()
    disk = hostload.diskSample()
    cpuBusy = globalserve.busyShare(previous.get("cpu_sample"), cpu)
    diskBusy = hostload.diskBusy(previous.get("disk_sample"), disk)
    capacity = globalserve.nextCapacity(previous.get("capacity_bps"), totalUp, rateLimit)
    isDownloading = downloading or totalDown > globalserve.DOWNLOAD_ACTIVE_BPS
    caps = globalserve.automaticCaps(capacity, totalUp, strangerUpBps, isDownloading, cpuBusy, diskBusy)
    measure = {
        "at": time.time(),
        "capacity_bps": int(capacity),
        "total_up_bps": totalUp,
        "stranger_up_bps": int(strangerUpBps),
        "download_bps": totalDown,
        "downloading": isDownloading,
        "cpu_busy": cpuBusy,
        "disk_busy": diskBusy,
        "cpu_sample": cpu,
        "disk_sample": disk,
        **caps,
    }
    await conn.execute("UPDATE mesh_settings SET global_serve_measure = $1::jsonb WHERE id = 1", measure)
    return measure


# Using global peers


async def _trackIntros(conn: asyncpg.Connection, infoHash: str, peerList: Dict[str, Dict[str, Any]]) -> None:
    """Note which providers added to a torrent send data, and mark the ones silent too long."""
    rows = await conn.fetch(
        "SELECT host, port, added_at, data_at, down_bps, silent FROM mesh_global_intros WHERE info_hash = $1", infoHash
    )
    now = utcNowNaive()
    for row in rows:
        entry = matchAddress(peerList, row["host"], row["port"])
        if entry and entry["dl_speed"] > 0:
            speed = (
                entry["dl_speed"]
                if row["down_bps"] is None
                else (SPEED_ALPHA * entry["dl_speed"] + (1 - SPEED_ALPHA) * row["down_bps"])
            )
            await conn.execute(
                "UPDATE mesh_global_intros SET data_at = (NOW() AT TIME ZONE 'UTC'), down_bps = $4, silent = FALSE "
                "WHERE info_hash = $1 AND host = $2 AND port = $3",
                infoHash,
                row["host"],
                row["port"],
                float(speed),
            )
        elif not row["silent"] and (now - (row["data_at"] or row["added_at"])).total_seconds() > SILENT_SECONDS:
            await conn.execute(
                "UPDATE mesh_global_intros SET silent = TRUE WHERE info_hash = $1 AND host = $2 AND port = $3",
                infoHash,
                row["host"],
                row["port"],
            )


def _room(properties: Dict[str, Any], prefs: Dict[str, Any], taken: int) -> int:
    """Room under the torrent's connection cap after the members the invite version just added."""
    from app.services.mesh.peers import _room as inviteRoom

    return max(0, inviteRoom(properties, prefs, WANT_MAX) - taken)


async def useGlobalPeers(
    conn: asyncpg.Connection,
    client: Any,
    downloading: List[str],
    peerLists: Dict[str, Dict[str, Dict[str, Any]]],
    policy: Dict[str, Any],
    prefs: Dict[str, Any],
    inviteAdded: Dict[str, List[str]],
    ownAddress: Optional[Tuple[str, int]] = None,
) -> Dict[str, Any]:
    """
    Add the providers the node found for each download, and queue lookups for downloads that
    still have room. Returns the addresses added per hash and the lookups queued.
    """
    from app.services.mesh.peers import peerString

    btPort = prefs.get("listen_port") if isinstance(prefs, dict) else None
    allowed = sorted(await privacy.globalShareableHashes(conn, downloading, policy, globalrecords.BUILTIN_SITES))
    await conn.execute(
        "DELETE FROM mesh_global_lookups WHERE mode = 'peer' AND done_at IS NULL AND NOT (info_hash = ANY($1::text[]))",
        allowed,
    )
    added: Dict[str, List[str]] = {}
    queued = 0
    budget = [PRIVATE_CHECKS_PER_PASS]
    for infoHash in allowed:
        peerList = peerLists.get(infoHash)
        if peerList is None:
            try:
                peerList = await client.get_torrent_peers(infoHash)
            except Exception:
                peerList = {}
        await _trackIntros(conn, infoHash, peerList or {})
        if budget[0] <= 0:
            break
        budget[0] -= 1
        try:
            properties = await client.get_torrent_properties(infoHash)
        except Exception as e:
            logger.info(f"Could not read the properties of torrent {infoHash[:8]}. {e}")
            continue
        # Tracker rules. A private torrent never gets a peer from outside its swarm, and a
        # torrent whose flag is not known yet waits for its metadata.
        if properties.get("is_private") is not False:
            if properties.get("is_private") is True:
                await privacy.markPrivateTorrent(conn, infoHash)
            continue
        room = _room(properties, prefs, len(inviteAdded.get(infoHash, [])))
        done = await conn.fetch(
            "SELECT id, result FROM mesh_global_lookups WHERE mode = 'peer' AND info_hash = $1 AND done_at IS NOT NULL "
            "AND NOT COALESCE(result ? 'used', FALSE) ORDER BY done_at DESC",
            infoHash,
        )
        if done:
            # A result is used once. The row stays until the node clears old lookups, so the next ask waits REASK_SECONDS.
            await conn.execute(
                "UPDATE mesh_global_lookups SET result = COALESCE(result, '{}'::jsonb) || '{\"used\": true}'::jsonb "
                "WHERE id = ANY($1::bigint[])",
                [r["id"] for r in done],
            )
            providers = (done[0]["result"] or {}).get("providers") or []
            chosen = await _choose(conn, infoHash, providers, peerList or {}, room, ownAddress)
            if chosen:
                try:
                    await client.add_peers(infoHash, [peerString(p["host"], p["port"]) for p in chosen])
                except Exception as e:
                    logger.info(f"Could not add global mesh peers to torrent {infoHash[:8]}. {e}")
                    continue
                await conn.execute(
                    """
                    INSERT INTO mesh_global_intros (info_hash, host, port, added_at)
                    SELECT $1, h, p, (NOW() AT TIME ZONE 'UTC') FROM unnest($2::text[], $3::int[]) AS e(h, p)
                    ON CONFLICT (info_hash, host, port) DO NOTHING
                    """,
                    infoHash,
                    [p["host"] for p in chosen],
                    [p["port"] for p in chosen],
                )
                added[infoHash] = [peerString(p["host"], p["port"]) for p in chosen]
                room -= len(chosen)
        if room <= 0 or queued >= LOOKUPS_PER_PASS:
            continue
        recent = await conn.fetchval(
            "SELECT 1 FROM mesh_global_lookups WHERE mode = 'peer' AND info_hash = $1 "
            "AND (done_at IS NULL OR requested_at > (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $2))",
            infoHash,
            float(REASK_SECONDS),
        )
        if recent:
            continue
        await conn.execute(
            "INSERT INTO mesh_global_lookups (info_hash, mode, want, anonymous, port) VALUES ($1, 'peer', $2, TRUE, $3)",
            infoHash,
            min(room, WANT_MAX),
            btPort if isinstance(btPort, int) and 0 < btPort < 65536 else None,
        )
        queued += 1
    return {"added": added, "queued": queued}


async def _choose(
    conn: asyncpg.Connection,
    infoHash: str,
    providers: List[Dict[str, Any]],
    peerList: Dict[str, Dict[str, Any]],
    room: int,
    ownAddress: Optional[Tuple[str, int]],
) -> List[Dict[str, Any]]:
    """The providers to add, fastest first by what each address sent before, within the room."""
    if room <= 0 or not providers:
        return []
    intros = {
        (r["host"], r["port"]): r
        for r in await conn.fetch("SELECT host, port, silent FROM mesh_global_intros WHERE info_hash = $1", infoHash)
    }
    speeds = {
        (r["host"], r["port"]): r["down_bps"]
        for r in await conn.fetch(
            "SELECT host, port, MAX(down_bps) AS down_bps FROM mesh_global_intros WHERE down_bps IS NOT NULL "
            "GROUP BY host, port"
        )
    }
    wanted = []
    seen = set()
    for order, provider in enumerate(providers):
        address = (str(provider.get("host") or ""), int(provider.get("port") or 0))
        if not addresses.isPublicHost(address[0]) or not 0 < address[1] < 65536:
            continue
        if address in seen or address == ownAddress:
            continue
        seen.add(address)
        if (intros.get(address) or {}).get("silent") or matchAddress(peerList, address[0], address[1]):
            continue
        wanted.append((-(speeds.get(address) or 0.0), order, {"host": address[0], "port": address[1]}))
    wanted.sort(key=lambda e: (e[0], e[1]))
    return [entry[2] for entry in wanted[:room]]


async def windDown(conn: asyncpg.Connection, client: Any, torrents: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Undo serving strangers and stop asking the global mesh, once the mesh, the global switch or both modes are off."""
    await conn.execute("DELETE FROM mesh_global_provide")
    await conn.execute("DELETE FROM mesh_global_lookups WHERE mode = 'peer'")
    done: Dict[str, Any] = {}
    if await conn.fetchval("SELECT 1 FROM mesh_global_serve_limits LIMIT 1"):
        if torrents is None:
            torrents = {t.hash.lower(): t for t in await client.get_torrents()}
        done["restored"] = await restoreLimits(conn, client, torrents)
    return done


async def runPass(
    conn: asyncpg.Connection,
    client: Any,
    torrents: List[Any],
    downloading: List[str],
    peerLists: Dict[str, Dict[str, Dict[str, Any]]],
    settings: Dict[str, Any],
    policy: Dict[str, Any],
    inviteAdded: Dict[str, List[str]],
    inviteHashes: Set[str],
) -> Dict[str, Any]:
    """One pass of the global side of mesh peers, serving strangers and adding global providers."""
    serveOn = reports.globalMode(settings, "serve")
    peersOn = reports.globalMode(settings, "peers")
    byHash = {t.hash.lower(): t for t in torrents if t.hash}
    if not serveOn and not peersOn:
        return await windDown(conn, client, byHash)
    try:
        prefs = await client.get_preferences()
    except Exception:
        prefs = {}
    prefs = prefs if isinstance(prefs, dict) else {}
    result: Dict[str, Any] = {}
    result["provide"] = await refreshProvide(conn, client, torrents, serveOn, policy, prefs.get("listen_port"))
    result["serving"] = await serveStrangers(
        conn, client, byHash, settings, serveOn, inviteHashes, downloading=bool(downloading)
    )
    if peersOn:
        host = await conn.fetchval("SELECT node_host FROM mesh_settings WHERE id = 1")
        own = (host, prefs.get("listen_port")) if host else None
        result["peers"] = await useGlobalPeers(conn, client, downloading, peerLists, policy, prefs, inviteAdded, own)
    else:
        await conn.execute("DELETE FROM mesh_global_lookups WHERE mode = 'peer'")
    return result
