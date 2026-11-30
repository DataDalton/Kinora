"""
Serving strangers of the global mesh, the mesh node's side.

A node whose download from the global mesh found this instance as a provider asks it with gask
whether it may download that torrent, see protocol. The node answers from ServeGate:
- only torrents in mesh_global_provide qualify. The peers task lists there only torrents this
  instance seeds that privacy allows in the global mesh, see globalpeers, and the node checks
  privacy again before announcing them
- the asker is admitted for ADMIT_SECONDS, renewed when it asks again, and the answer carries
  qBittorrent's port so the asker adds this instance as a peer of that torrent
- strangers get at most max_peers per torrent and at most max_torrents torrents at once, the
  global_serve settings. Members of invite meshes downloading the same torrent take their room
  first, so a torrent members download admits that many fewer strangers. Nobody already
  admitted is ever dropped to make room. A stranger whose place was taken keeps the rest of its
  time and is only not renewed when that runs out
- a full torrent answers busy with a retry time. Strangers waiting for a torrent are ordered by
  fairness, what each gave this instance on that torrent less what it took, measured from
  qBittorrent's peer list by the peers task, and then by when each first asked. The fairer a
  waiter, the sooner it is told to come back, and the first free place goes to the fairest

Admissions go to mesh_global_serving, where the peers task reads them to measure what moved and
to hold the torrent's upload limit at the global cap while only strangers download it.

The caps come from global_serve_limits:
- auto, the default, gives strangers only upload this instance's own activity is not using. The
  peers task measures it each pass, see automaticCaps, and writes the caps to
  global_serve_measure, which the node reads. A measurement older than MEASURE_FRESH_SECONDS
  falls back to STALE_CAPS, so a stopped peers task leaves strangers only a trickle
- custom takes the three caps as set. A null cap is no limit, and the connection caps then
  stop at PEER_CEILING and TORRENT_CEILING, the bounds the database allows
"""

import datetime
import json
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

import asyncpg

# Seconds one admission lasts, and seconds a waiter stays on the list without asking again.
ADMIT_SECONDS = 600
WAIT_SECONDS = 180

# Retry times given to waiters, by their place in the order, in seconds.
RETRY_FIRST_SECONDS = 15
RETRY_STEP_SECONDS = 30
RETRY_MAX_SECONDS = 900

# Waiters kept per torrent, and torrents with waiters kept in all.
WAITERS_PER_TORRENT = 64
WAITING_TORRENTS = 256

# Bytes of balance that count as one point of fairness.
BALANCE_UNIT = 1024 * 1024


@dataclass
class Admission:
    host: str
    port: Optional[int]
    since: float
    until: float


@dataclass
class Caps:
    maxPeers: int = 4
    maxTorrents: int = 3


# Bounds of the three custom caps, the same as the database checks.
CAP_BOUNDS = {
    "global_serve_max_peers": (1, 16),
    "global_serve_max_torrents": (1, 20),
    "global_serve_upload_kib": (16, 102400),
}
# Connection ceilings that hold even when a custom cap is left blank.
PEER_CEILING = CAP_BOUNDS["global_serve_max_peers"][1]
TORRENT_CEILING = CAP_BOUNDS["global_serve_max_torrents"][1]
UPLOAD_KIB_FLOOR, UPLOAD_KIB_CEILING = CAP_BOUNDS["global_serve_upload_kib"]

# Automatic limits.
# Share of the measured upload capacity open to anyone, so this instance's own uploads always
# have room to grow before strangers are cut back.
HEADROOM_SHARE = 0.8
# Upload capacity assumed before qBittorrent ever showed more, so strangers can be served at all
# and the measured peak can grow past it.
ASSUMED_CAPACITY_BPS = 1024 * 1024
# The measured peak shrinks by this factor each pass, so a capacity seen once fades out.
CAPACITY_DECAY = 0.995
# Share of the spare upload strangers keep while this instance downloads.
DOWNLOAD_SHARE = 0.5
# Download speed at which this instance counts as downloading.
DOWNLOAD_ACTIVE_BPS = 16 * 1024
# Host CPU or disk busy share where strangers start to lose upload, and where they get none.
BUSY_START = 0.7
BUSY_FULL = 0.95
# Below this budget no new stranger is admitted.
MIN_BUDGET_BPS = 32 * 1024
# Upload given to each torrent served, and to each stranger on it, when the budget allows.
TORRENT_SHARE_BPS = 256 * 1024
PEER_SHARE_BPS = 32 * 1024
# How long one measurement counts, a few passes of the peers task.
MEASURE_FRESH_SECONDS = 300
# The caps used while no fresh measurement exists.
STALE_CAPS = {"max_peers": 2, "max_torrents": 1, "upload_kib": 64}


def ceilings() -> Dict[str, int]:
    return {"max_peers": PEER_CEILING, "max_torrents": TORRENT_CEILING, "upload_kib": UPLOAD_KIB_CEILING}


def busyShare(previous: Optional[List[float]], current: Optional[List[float]]) -> Optional[float]:
    """Busy share between two (busy, total) counter samples, or None without two usable samples."""
    if not previous or not current or len(previous) != 2 or len(current) != 2:
        return None
    busy = current[0] - previous[0]
    total = current[1] - previous[1]
    if total <= 0 or busy < 0:
        return None
    return min(1.0, busy / total)


def nextCapacity(previous: Optional[float], totalUpBps: float, rateLimitBps: float) -> float:
    """
    The upload capacity estimate after one pass. It is the highest total upload qBittorrent
    showed, fading by CAPACITY_DECAY, never under ASSUMED_CAPACITY_BPS, and never over a global
    upload limit set in qBittorrent.
    """
    capacity = max(float(totalUpBps), (previous or 0.0) * CAPACITY_DECAY, float(ASSUMED_CAPACITY_BPS))
    if rateLimitBps and rateLimitBps > 0:
        capacity = min(capacity, float(rateLimitBps))
    return capacity


def automaticCaps(
    capacityBps: float,
    totalUpBps: float,
    strangerUpBps: float,
    downloading: bool,
    cpuBusy: Optional[float],
    diskBusy: Optional[float],
) -> Dict[str, Any]:
    """
    The caps strangers get from the upload this instance is not using. Own use is the total
    upload less what strangers take now. The spare is cut while this instance downloads and while
    the host CPU or disk is busy, then split into torrents of TORRENT_SHARE_BPS and strangers of
    PEER_SHARE_BPS each. reasons names every cut applied, for the settings page.
    """
    ownUp = max(0.0, float(totalUpBps) - float(strangerUpBps))
    spare = max(0.0, capacityBps * HEADROOM_SHARE - ownUp)
    reasons: List[str] = []
    if ownUp > 0:
        reasons.append("own_upload")
    factor = 1.0
    if downloading:
        factor *= DOWNLOAD_SHARE
        reasons.append("downloading")
    for name, busy in (("cpu_busy", cpuBusy), ("disk_busy", diskBusy)):
        if busy is not None and busy > BUSY_START:
            factor *= max(0.0, (BUSY_FULL - busy) / (BUSY_FULL - BUSY_START))
            reasons.append(name)
    budget = spare * factor
    if budget < MIN_BUDGET_BPS:
        return {
            "budget_bps": int(budget),
            "own_up_bps": int(ownUp),
            "max_peers": 0,
            "max_torrents": 0,
            "upload_kib": UPLOAD_KIB_FLOOR,
            "reasons": reasons or ["no_spare"],
        }
    torrents = int(min(TORRENT_CEILING, max(1, budget // TORRENT_SHARE_BPS)))
    perTorrent = budget / torrents
    return {
        "budget_bps": int(budget),
        "own_up_bps": int(ownUp),
        "max_peers": int(min(PEER_CEILING, max(1, perTorrent // PEER_SHARE_BPS))),
        "max_torrents": torrents,
        "upload_kib": int(min(UPLOAD_KIB_CEILING, max(UPLOAD_KIB_FLOOR, round(perTorrent / 1024)))),
        "reasons": reasons,
    }


def freshMeasure(raw: Any, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """The stored measurement when it is recent enough to use, else None."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if not isinstance(raw, dict) or not isinstance(raw.get("at"), (int, float)):
        return None
    if (now if now is not None else time.time()) - raw["at"] > MEASURE_FRESH_SECONDS:
        return None
    return raw


def capsFor(settings: Dict[str, Any], now: Optional[float] = None) -> Dict[str, Optional[int]]:
    """
    The caps in effect, as max_peers, max_torrents and upload_kib. An upload_kib of None holds no
    upload limit. Connection caps always stay within the ceilings.
    """
    if (settings.get("global_serve_limits") or "auto") == "custom":
        peers = settings.get("global_serve_max_peers")
        torrents = settings.get("global_serve_max_torrents")
        upload = settings.get("global_serve_upload_kib")
        return {
            "max_peers": min(int(peers), PEER_CEILING) if peers is not None else PEER_CEILING,
            "max_torrents": min(int(torrents), TORRENT_CEILING) if torrents is not None else TORRENT_CEILING,
            "upload_kib": int(upload) if upload is not None else None,
        }
    measure = freshMeasure(settings.get("global_serve_measure"), now)
    source = measure if measure is not None else STALE_CAPS
    return {
        "max_peers": int(min(PEER_CEILING, max(0, source["max_peers"]))),
        "max_torrents": int(min(TORRENT_CEILING, max(0, source["max_torrents"]))),
        "upload_kib": int(source["upload_kib"]),
    }


class ServeGate:
    """Who may download which torrent from this instance now, by the caps, invite members first and fairness."""

    def __init__(self, admitSeconds: float = ADMIT_SECONDS, clock: Callable[[], float] = time.monotonic) -> None:
        self.admitSeconds = admitSeconds
        self.waitSeconds = max(WAIT_SECONDS, admitSeconds / 2)
        self.clock = clock
        self.on = False
        self.caps = Caps()
        # info hash -> qBittorrent port of the torrents served to strangers.
        self.hashes: Dict[str, Optional[int]] = {}
        # info hash -> invite members downloading it now.
        self.invite: Dict[str, int] = {}
        # (key, hash) -> (uploaded to it, downloaded from it), from the peers task.
        self.balances: Dict[Tuple[str, str], Tuple[int, int]] = {}
        self.admitted: Dict[Tuple[str, str], Admission] = {}
        # info hash -> key -> (first asked, last asked, key weight)
        self.waiting: "OrderedDict[str, OrderedDict[str, Tuple[float, float, float]]]" = OrderedDict()
        # (key, hash) -> key weight of each admitted stranger, for ties.
        self.weights: Dict[Tuple[str, str], float] = {}
        self.counts = {"admitted": 0, "renewed": 0, "held": 0, "busy": 0, "refused": 0}

    def update(
        self,
        on: bool,
        caps: Caps,
        hashes: Dict[str, Optional[int]],
        invite: Dict[str, int],
        balances: Dict[Tuple[str, str], Tuple[int, int]],
    ) -> None:
        self.on = on
        self.caps = caps
        self.hashes = dict(hashes) if on else {}
        self.invite = dict(invite)
        self.balances = dict(balances)
        if not on:
            self.admitted.clear()
            self.waiting.clear()
            self.weights.clear()
        for key in [k for k in self.admitted if k[1] not in self.hashes]:
            del self.admitted[key]
            self.weights.pop(key, None)

    def _expire(self, now: float) -> None:
        for key in [k for k, a in self.admitted.items() if a.until <= now]:
            del self.admitted[key]
            self.weights.pop(key, None)
        for infoHash in list(self.waiting):
            waiters = self.waiting[infoHash]
            for key in [k for k, entry in waiters.items() if now - entry[1] > self.waitSeconds]:
                del waiters[key]
            if not waiters:
                del self.waiting[infoHash]

    def score(self, key: str, infoHash: str) -> float:
        """Fairness of a stranger on one torrent, what it gave less what it took, in BALANCE_UNIT bytes."""
        uploaded, downloaded = self.balances.get((key, infoHash), (0, 0))
        return (downloaded - uploaded) / BALANCE_UNIT

    def room(self, infoHash: str) -> int:
        """Places for strangers on a torrent, after the invite members downloading it took theirs."""
        return max(0, self.caps.maxPeers - self.invite.get(infoHash, 0))

    def _order(self, infoHash: str, keys: List[str], first: Dict[str, float], weights: Dict[str, float]) -> List[str]:
        """Fairest first, then the key that counts more, then the one that asked first."""
        return sorted(keys, key=lambda k: (-self.score(k, infoHash), -weights.get(k, 0.0), first.get(k, 0.0), k))

    def decide(self, key: str, infoHash: str, host: str, port: Optional[int], weight: float = 0.0) -> Tuple[str, int]:
        """
        Answer one ask. Returns ("admitted", 0), ("busy", retry seconds) or ("refused", 0) for a
        torrent not served to strangers. weight, the asker's key weight, breaks ties between
        equally fair askers.
        """
        now = self.clock()
        self._expire(now)
        if not self.on or infoHash not in self.hashes:
            self.counts["refused"] += 1
            return "refused", 0
        room = self.room(infoHash)
        here = [k for (k, h) in self.admitted if h == infoHash]
        waiters = self.waiting.setdefault(infoHash, OrderedDict())
        self.waiting.move_to_end(infoHash)
        while len(self.waiting) > WAITING_TORRENTS:
            self.waiting.popitem(last=False)
        firstAsked = {k: v[0] for k, v in waiters.items()}
        weights = {k: v[2] for k, v in waiters.items()}
        for k in here:
            firstAsked.setdefault(k, self.admitted[(k, infoHash)].since)
            weights.setdefault(k, self.weights.get((k, infoHash), 0.0))
        weights[key] = weight

        if (key, infoHash) in self.admitted:
            # A renewal holds while the room still covers the stranger's place among those admitted.
            # One whose place was taken keeps the rest of its time and is only not extended.
            admission = self.admitted[(key, infoHash)]
            ranked = self._order(infoHash, here, firstAsked, weights)
            if ranked.index(key) < room:
                admission.until = now + self.admitSeconds
                self.counts["renewed"] += 1
            else:
                self.counts["held"] += 1
            admission.host, admission.port = host, port
            return "admitted", 0

        active = {h for (_k, h) in self.admitted}
        previous = waiters.get(key)
        waiters[key] = (previous[0] if previous else now, now, weight)
        firstAsked[key] = waiters[key][0]
        while len(waiters) > WAITERS_PER_TORRENT:
            waiters.popitem(last=False)
        if key not in waiters:
            self.counts["busy"] += 1
            return "busy", RETRY_MAX_SECONDS
        ordered = self._order(infoHash, list(waiters), firstAsked, weights)
        free = room - len(here)
        torrentFull = infoHash not in active and len(active) >= self.caps.maxTorrents
        if free > 0 and not torrentFull and key in ordered[:free]:
            del waiters[key]
            self.admitted[(key, infoHash)] = Admission(host, port, now, now + self.admitSeconds)
            self.weights[(key, infoHash)] = weight
            self.counts["admitted"] += 1
            return "admitted", 0
        place = ordered.index(key) - max(free, 0)
        retry = RETRY_FIRST_SECONDS + RETRY_STEP_SECONDS * max(place, 0)
        self.counts["busy"] += 1
        return "busy", int(min(RETRY_MAX_SECONDS, retry))

    def rows(self) -> List[Tuple[str, str, str, Optional[int], float, float]]:
        """The current admissions as (key, hash, host, port, since, until) in wall clock seconds."""
        now = self.clock()
        wall = time.time()
        return [
            (key, infoHash, a.host, a.port, wall - (now - a.since), wall + (a.until - now))
            for (key, infoHash), a in self.admitted.items()
            if a.until > now
        ]

    def summary(self) -> Dict[str, Any]:
        now = self.clock()
        live = [k for k, a in self.admitted.items() if a.until > now]
        return {
            "on": self.on,
            "torrents": len(self.hashes),
            "admitted_now": len(live),
            "torrents_serving": len({h for _k, h in live}),
            "waiting": sum(len(w) for w in self.waiting.values()),
            **{f"asks_{name}": value for name, value in self.counts.items()},
        }


# The database side, read and written by the mesh node


def _utc(seconds: float) -> datetime.datetime:
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).replace(tzinfo=None)


async def loadState(conn: asyncpg.Connection, inviteFreshSeconds: float) -> Dict[str, Any]:
    """
    The serving switch and caps, the torrents served to strangers with qBittorrent's port, the
    invite members downloading each one now, and what each admitted stranger moved.
    """
    from app.services.mesh import reports

    settings = await reports.featureSettings(conn)
    on = reports.globalMode(settings, "serve")
    inEffect = capsFor(settings)
    caps = Caps(maxPeers=int(inEffect["max_peers"]), maxTorrents=int(inEffect["max_torrents"]))
    hashes: Dict[str, Optional[int]] = {}
    invite: Dict[str, int] = {}
    balances: Dict[Tuple[str, str], Tuple[int, int]] = {}
    if on:
        hashes = {
            r["info_hash"]: r["bt_port"]
            for r in await conn.fetch("SELECT info_hash, bt_port FROM mesh_global_provide WHERE bt_port IS NOT NULL")
        }
        rows = await conn.fetch(
            """
            SELECT info_hash, COUNT(DISTINCT public_key) AS members FROM (
                SELECT info_hash, public_key FROM mesh_fetch_in WHERE received_at > (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $1)
                UNION
                SELECT info_hash, public_key FROM mesh_live_transfers
                WHERE direction = 'up' AND updated_at > (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $1)
            ) members GROUP BY info_hash
            """,
            float(inviteFreshSeconds),
        )
        invite = {r["info_hash"]: int(r["members"]) for r in rows}
        balances = {
            (r["public_key"], r["info_hash"]): (int(r["uploaded"]), int(r["downloaded"]))
            for r in await conn.fetch("SELECT public_key, info_hash, uploaded, downloaded FROM mesh_global_serving")
        }
    return {"on": on, "caps": caps, "hashes": hashes, "invite": invite, "balances": balances}


async def saveAdmissions(
    conn: asyncpg.Connection, rows: List[Tuple[str, str, str, Optional[int], float, float]]
) -> None:
    """Replace the admissions the peers task reads. Counters already measured for a stranger stay."""
    async with conn.transaction():
        keep = [(r[0], r[1]) for r in rows]
        await conn.execute(
            "DELETE FROM mesh_global_serving WHERE (public_key, info_hash) NOT IN "
            "(SELECT k, h FROM unnest($1::text[], $2::text[]) AS e(k, h))",
            [k for k, _h in keep],
            [h for _k, h in keep],
        )
        if rows:
            await conn.execute(
                """
                INSERT INTO mesh_global_serving (public_key, info_hash, host, port, admitted_at, expires_at)
                SELECT k, h, a, p, s, u FROM unnest($1::text[], $2::text[], $3::text[], $4::int[],
                                                 $5::timestamp[], $6::timestamp[]) AS e(k, h, a, p, s, u)
                ON CONFLICT (public_key, info_hash) DO UPDATE SET
                    host = EXCLUDED.host, port = EXCLUDED.port, expires_at = EXCLUDED.expires_at
                """,
                [r[0] for r in rows],
                [r[1] for r in rows],
                [r[2] for r in rows],
                [r[3] for r in rows],
                [_utc(r[4]) for r in rows],
                [_utc(r[5]) for r in rows],
            )


async def clear(conn: asyncpg.Connection) -> None:
    await conn.execute("DELETE FROM mesh_global_serving")
