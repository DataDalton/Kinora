"""
Work the members of a mesh split between them, so each piece is done by about one member.

Each member publishes a mesh.work record saying what it takes part in, and republishes it
daily and whenever its choices change, so a member that goes away drops out once its record
expires and a member that turns a split off is left out at once.

Proactive indexing split. Every member taking part lists the top titles of each type, see
app.services.proactive. A title goes to one member by highest random weight: among the
members whose list for that type is at least as long as the title's rank, the one whose key
gives the largest SHA-256 of the title key and the key. Every member computes the same owner
from the same records, a member leaving moves only its own titles, and the owner's results
reach the others through its release bundles. A member searches a title when it owns it in
some mesh it takes part in, or when it takes part in none.

RSS polling split. Only the built-in feeds take part, never a custom indexer's feed, which
may carry a passkey. A member takes part with the feeds whose site shares in that mesh while
release facts are shared and used there, since the new releases reach the others through the
instant push. Time is cut into fixed slots, and in each slot every feed goes to one member,
rotating through the sorted keys of the members polling it. A member skips a feed only when
another member owns it in the current slot and is fresh, and polls it itself when:
- no other member taking part covers it, or the member owns it in any mesh
- the owner's RSS task has not reported a run within its interval plus a grace period
- the slot has run longer than the owner's interval plus the grace period and the owner has
  not reported polling that feed since the slot began

Every switch does nothing while the mesh is off. Private trackers and custom feeds never
appear in any record, and the mesh node checks the sites a record names again before sending.
"""

import datetime
import hashlib
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

import asyncpg

from app.services.mesh import privacy, records, reports
from app.services.mesh.records import Record
from app.core.clock import utcNowNaive

logger = logging.getLogger("kinora.mesh")


# Each built-in feed and the site it belongs to, in the order the RSS task polls them.
FEED_SITES = {
    "1337x:movies": "1337x",
    "1337x:tv": "1337x",
    "1337x:anime": "1337x",
    "1337x:music": "1337x",
    "YTS": "YTS",
    "Nyaa": "Nyaa",
}

# Length of one RSS slot. A member whose RSS interval is longer does not take part.
SLOT_SECONDS = 1800

# Added to a member's RSS interval before its feeds count as stale.
STALE_GRACE_SECONDS = 300

# A mesh.work record is republished when older than this, even unchanged.
ROLES_RENEW_SECONDS = 86400

# Shortest gap between two rss.poll records, so a short RSS interval does not pass the daily limit.
RSS_REPORT_MIN_SECONDS = 240


def feedId(indexerName: str, category: Optional[str]) -> Optional[str]:
    """The feed id of a built-in feed, or None for a feed that never takes part."""
    name = f"{indexerName}:{category}" if category else indexerName
    return name if name in FEED_SITES else None


def _utc(seconds: float) -> datetime.datetime:
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).replace(tzinfo=None)


def _epoch(moment: datetime.datetime) -> int:
    return int(moment.replace(tzinfo=datetime.timezone.utc).timestamp())


def _zeroCounts() -> Dict[str, int]:
    return {t: 0 for t in records.PROACTIVE_TYPES}


async def rssMinutes(conn: asyncpg.Connection) -> int:
    """The RSS interval the dispatcher runs the feed check on."""
    from app.tasks import jobs

    return await jobs.intervalMinutes(conn, "rss_monitor")


async def localProactiveCounts(conn: asyncpg.Connection) -> Dict[str, int]:
    """How many titles of each type the local proactive list holds, all zero while it is off."""
    from app.services import proactive

    settings = await proactive.loadSettings(conn)
    if not settings["enabled"]:
        return _zeroCounts()
    return {t: min(int(settings["counts"][t]), records.PROACTIVE_MAX_COUNT) for t in records.PROACTIVE_TYPES}


@dataclass
class Context:
    settings: Dict[str, Any]
    overrides: Dict[int, Dict[str, bool]]
    policy: Dict[str, Any]
    proactive: Dict[str, int]
    every: int


async def loadContext(conn: asyncpg.Connection) -> Context:
    return Context(
        settings=await reports.featureSettings(conn),
        overrides=await reports.kindOverrides(conn),
        policy=await privacy.sharingPolicy(conn),
        proactive=await localProactiveCounts(conn),
        every=await rssMinutes(conn),
    )


def rssFeedsIn(context: Context, meshId: int, slotSeconds: int = SLOT_SECONDS) -> List[str]:
    """The built-in feeds this instance takes part with in a mesh's RSS split."""
    settings, overrides = context.settings, context.overrides
    if not reports.shareSwitchIn(settings, overrides, "rss.poll", meshId):
        return []
    if not reports.shareSwitchIn(settings, overrides, "release.bundle", meshId):
        return []
    if not reports.featureOn(settings, "release.bundle", use=True):
        return []
    if context.every * 60 > slotSeconds:
        return []
    return [f for f, site in FEED_SITES.items() if privacy.indexerStatusShares(context.policy, site, meshId)]


def rolesBody(context: Context, meshId: int, slotSeconds: int = SLOT_SECONDS) -> Dict[str, Any]:
    proactiveOn = reports.shareSwitchIn(context.settings, context.overrides, "proactive", meshId)
    return {
        "proactive": dict(context.proactive) if proactiveOn else _zeroCounts(),
        "rss": rssFeedsIn(context, meshId, slotSeconds),
        "every": context.every,
    }


async def publishRoles(
    conn: asyncpg.Connection, identity: Any, renewSeconds: float = ROLES_RENEW_SECONDS, slotSeconds: int = SLOT_SECONDS
) -> int:
    """Write a mesh.work record in each mesh where this instance's choices changed or its record is due for renewal."""
    from app.services.mesh import membership, publish

    context = await loadContext(conn)
    selfKey = context.settings.get("public_key")
    if not context.settings.get("enabled") or identity is None or identity.publicKey != selfKey:
        return 0
    written = 0
    for meshId in await publish._activeMeshes(conn, selfKey):
        body = rolesBody(context, meshId, slotSeconds)
        current = await conn.fetchrow(
            "SELECT proactive, rss_feeds, rss_every, record_created_at FROM mesh_work_roles "
            "WHERE mesh_id = $1 AND author_key = $2 AND expires_at > (NOW() AT TIME ZONE 'UTC')",
            meshId,
            selfKey,
        )
        if current is not None:
            same = (
                dict(current["proactive"]) == body["proactive"]
                and list(current["rss_feeds"]) == body["rss"]
                and current["rss_every"] == body["every"]
            )
            age = (utcNowNaive() - current["record_created_at"]).total_seconds()
            if same and age < renewSeconds:
                continue
        try:
            async with conn.transaction():
                await membership.writeRecord(conn, identity, meshId, "mesh.work", body)
                await membership.logActivity(conn, meshId, "sent", describeBody(body, received=False), "mesh.work")
            written += 1
        except records.RecordError as e:
            logger.warning(f"Could not share the shared work choices in mesh {meshId}. {e}")
    return written


async def noteRssRun(conn: asyncpg.Connection, polled: Dict[str, int], skipped: Dict[str, str]) -> None:
    """Record an RSS run, the built-in feeds it polled with their item counts, and the ones it left to a member."""
    if not await conn.fetchval("SELECT enabled FROM mesh_settings WHERE id = 1"):
        return
    feeds = [f for f in polled if f in FEED_SITES]
    async with conn.transaction():
        if feeds:
            await conn.execute(
                """
                INSERT INTO rss_feed_polls (feed, polled_at, items)
                SELECT f, (NOW() AT TIME ZONE 'UTC'), n FROM unnest($1::text[], $2::int[]) AS t(f, n)
                ON CONFLICT (feed) DO UPDATE SET polled_at = EXCLUDED.polled_at, items = EXCLUDED.items
                """,
                feeds,
                [min(max(int(polled[f]), 0), records.MAX_POLL_ITEMS) for f in feeds],
            )
        left = [f for f in skipped if f in FEED_SITES]
        if left:
            await conn.execute(
                """
                INSERT INTO rss_feed_polls (feed, skipped_at, skipped_for)
                SELECT f, (NOW() AT TIME ZONE 'UTC'), k FROM unnest($1::text[], $2::text[]) AS t(f, k)
                ON CONFLICT (feed) DO UPDATE SET skipped_at = EXCLUDED.skipped_at, skipped_for = EXCLUDED.skipped_for
                """,
                left,
                [skipped[f] for f in left],
            )
        await conn.execute("UPDATE mesh_settings SET rss_ran_at = (NOW() AT TIME ZONE 'UTC') WHERE id = 1")


async def publishRssPolls(
    conn: asyncpg.Connection,
    identity: Any,
    minGapSeconds: float = RSS_REPORT_MIN_SECONDS,
    slotSeconds: int = SLOT_SECONDS,
) -> int:
    """
    Report the newest RSS run and the feeds polled since the previous report, as one rss.poll
    record in each mesh where this instance takes part in the RSS split. Runs closer together
    than minGapSeconds go out as one report.
    """
    from app.services.mesh import membership, publish

    state = await conn.fetchrow("SELECT rss_ran_at, rss_reported_at FROM mesh_settings WHERE id = 1")
    if not state or state["rss_ran_at"] is None:
        return 0
    ran, reported = state["rss_ran_at"], state["rss_reported_at"]
    if reported is not None and ran <= reported:
        return 0
    if reported is not None and (utcNowNaive() - reported).total_seconds() < minGapSeconds:
        return 0
    context = await loadContext(conn)
    selfKey = context.settings.get("public_key")
    if not context.settings.get("enabled") or identity is None or identity.publicKey != selfKey:
        return 0
    since = reported or (ran - datetime.timedelta(days=records.POLL_MAX_AGE_DAYS) + datetime.timedelta(minutes=1))
    polls = await conn.fetch(
        "SELECT feed, polled_at, items FROM rss_feed_polls WHERE polled_at > $1 AND polled_at <= $2 ORDER BY feed",
        since,
        ran,
    )
    written = 0
    for meshId in await publish._activeMeshes(conn, selfKey):
        taking = set(rssFeedsIn(context, meshId, slotSeconds))
        if not taking:
            continue
        feeds = [
            {"feed": p["feed"], "at": _epoch(p["polled_at"]), "count": int(p["items"])}
            for p in polls
            if p["feed"] in taking
        ]
        try:
            async with conn.transaction():
                await membership.writeRecord(conn, identity, meshId, "rss.poll", {"ran": _epoch(ran), "feeds": feeds})
            written += 1
        except records.RecordError as e:
            logger.warning(f"Could not report the RSS run in mesh {meshId}. {e}")
    await conn.execute("UPDATE mesh_settings SET rss_reported_at = $1 WHERE id = 1", ran)
    return written


def recordSites(kind: str, body: Dict[str, Any]) -> List[Optional[str]]:
    """The sites a shared work record this instance wrote names, for the check at the send boundary."""
    if kind == "mesh.work":
        return [FEED_SITES.get(f) for f in body.get("rss") or []]
    if kind == "rss.poll":
        return [FEED_SITES.get(e.get("feed")) for e in body.get("feeds") or [] if isinstance(e, dict)]
    if kind == "search.cache":
        from app.services.mesh import searchcache

        return searchcache.recordSites(body)
    return []


def ownRecordAllowed(policy: Dict[str, Any], meshId: int, kind: str, body: Dict[str, Any]) -> bool:
    """Whether every site a shared work record names is a built-in site that shares in the mesh."""
    return all(
        site in records.SEARCH_SITES and privacy.indexerStatusShares(policy, site, meshId)
        for site in recordSites(kind, body)
    )


# Receiving


async def applyRecord(conn: asyncpg.Connection, meshId: int, record: Record) -> None:
    """Store a mesh.work or rss.poll record that membership.storeRecord accepted, inside its transaction."""
    body = record.body
    created = _utc(record.created)
    expires = _utc(record.expires)
    if record.kind == "mesh.work":
        await conn.execute(
            """
            INSERT INTO mesh_work_roles
                (mesh_id, author_key, proactive, rss_feeds, rss_every, record_created_at, record_seq, expires_at)
            VALUES ($1, $2, $3::jsonb, $4::text[], $5, $6, $7, $8)
            ON CONFLICT (mesh_id, author_key) DO UPDATE SET
                proactive = EXCLUDED.proactive, rss_feeds = EXCLUDED.rss_feeds, rss_every = EXCLUDED.rss_every,
                record_created_at = EXCLUDED.record_created_at, record_seq = EXCLUDED.record_seq,
                expires_at = EXCLUDED.expires_at
            WHERE (mesh_work_roles.record_created_at, mesh_work_roles.record_seq)
                  < (EXCLUDED.record_created_at, EXCLUDED.record_seq)
            """,
            meshId,
            record.author,
            body["proactive"],
            body["rss"],
            body["every"],
            created,
            record.seq,
            expires,
        )
    elif record.kind == "rss.poll":
        await conn.execute(
            """
            INSERT INTO mesh_rss_runs (mesh_id, author_key, ran_at, expires_at) VALUES ($1, $2, $3, $4)
            ON CONFLICT (mesh_id, author_key) DO UPDATE SET ran_at = EXCLUDED.ran_at, expires_at = EXCLUDED.expires_at
            WHERE mesh_rss_runs.ran_at < EXCLUDED.ran_at
            """,
            meshId,
            record.author,
            _utc(body["ran"]),
            expires,
        )
        feeds = body["feeds"]
        if feeds:
            await conn.execute(
                """
                INSERT INTO mesh_feed_polls (mesh_id, author_key, feed, polled_at, items, expires_at)
                SELECT $1, $2, e.f, e.at, e.n, $3 FROM unnest($4::text[], $5::timestamp[], $6::int[]) AS e(f, at, n)
                ON CONFLICT (mesh_id, author_key, feed) DO UPDATE SET
                    polled_at = EXCLUDED.polled_at, items = EXCLUDED.items, expires_at = EXCLUDED.expires_at
                WHERE mesh_feed_polls.polled_at < EXCLUDED.polled_at
                """,
                meshId,
                record.author,
                expires,
                [e["feed"] for e in feeds],
                [_utc(e["at"]) for e in feeds],
                [e["count"] for e in feeds],
            )


async def removeAuthor(conn: asyncpg.Connection, meshId: int, authorKey: str) -> None:
    """Delete what a member published about its shared work, after a removal, a self-revoke or a forget request."""
    from app.services.mesh import searchcache

    for table in ("mesh_work_roles", "mesh_rss_runs", "mesh_feed_polls"):
        await conn.execute(f"DELETE FROM {table} WHERE mesh_id = $1 AND author_key = $2", meshId, authorKey)
    await searchcache.removeAuthor(conn, meshId, authorKey)


async def removeExpired(conn: asyncpg.Connection) -> None:
    from app.services.mesh import searchcache

    for table in ("mesh_work_roles", "mesh_rss_runs", "mesh_feed_polls"):
        await conn.execute(f"DELETE FROM {table} WHERE expires_at <= (NOW() AT TIME ZONE 'UTC')")
    await searchcache.removeExpired(conn)


def describeBody(body: Dict[str, Any], received: bool) -> str:
    titles = sum(body["proactive"].values())
    feeds = len(body["rss"])
    parts = [
        f"{titles} proactive indexing title(s)" if titles else "no proactive indexing",
        f"{feeds} RSS feed(s)" if feeds else "no RSS feeds",
    ]
    if received:
        return "A member takes part in " + " and ".join(parts)
    return "Shared that this instance takes part in " + " and ".join(parts)


def describe(record: Record, received: bool) -> Optional[str]:
    if record.kind == "mesh.work":
        return describeBody(record.body, received)
    if record.kind == "rss.poll":
        feeds = len(record.body["feeds"])
        return f"A member polled {feeds} RSS feed(s)" if received else f"Reported polling {feeds} RSS feed(s)"
    return None


# Proactive indexing split


def _weight(titleKey: str, memberKey: str) -> str:
    return hashlib.sha256(f"{titleKey}|{memberKey}".encode("utf-8")).hexdigest()


@dataclass
class ProactiveSplit:
    """The members taking part in the proactive split of each mesh this instance takes part in."""

    selfKey: str
    selfCounts: Dict[str, int]
    # Per mesh, the counts of each other member taking part, by key.
    meshes: Dict[int, Dict[str, Dict[str, int]]] = field(default_factory=dict)

    def owners(self, titleKey: str, mediaType: str, rank: int) -> Dict[int, str]:
        """The owning member of a title in each mesh."""
        result = {}
        for meshId, members in self.meshes.items():
            eligible = [k for k, counts in members.items() if int(counts.get(mediaType, 0)) >= rank]
            if int(self.selfCounts.get(mediaType, 0)) >= rank:
                eligible.append(self.selfKey)
            if eligible:
                result[meshId] = max(eligible, key=lambda k: _weight(titleKey, k))
        return result

    def isMine(self, titleKey: str, mediaType: str, rank: int) -> bool:
        if not self.meshes:
            return True
        owners = self.owners(titleKey, mediaType, rank)
        return not owners or self.selfKey in owners.values()

    def members(self) -> int:
        return len({k for members in self.meshes.values() for k in members}) + 1


async def proactiveSplit(conn: asyncpg.Connection) -> Optional[ProactiveSplit]:
    """
    The split for this instance's proactive list, or None while it takes part in no mesh's
    split, in which case it searches every title itself.
    """
    from app.services.mesh import publish

    context = await loadContext(conn)
    selfKey = context.settings.get("public_key")
    if not context.settings.get("enabled") or not selfKey or not any(context.proactive.values()):
        return None
    meshIds = [
        m
        for m in await publish._activeMeshes(conn, selfKey)
        if reports.shareSwitchIn(context.settings, context.overrides, "proactive", m)
    ]
    if not meshIds:
        return None
    split = ProactiveSplit(selfKey, dict(context.proactive), {m: {} for m in meshIds})
    rows = await conn.fetch(
        """
        SELECT w.mesh_id, w.author_key, w.proactive FROM mesh_work_roles w
        JOIN mesh_members mm ON mm.mesh_id = w.mesh_id AND mm.public_key = w.author_key AND mm.revoked_at IS NULL
        WHERE w.mesh_id = ANY($1::int[]) AND w.author_key <> $2 AND w.expires_at > (NOW() AT TIME ZONE 'UTC')
        """,
        meshIds,
        selfKey,
    )
    for row in rows:
        counts = dict(row["proactive"])
        if any(int(v) > 0 for v in counts.values()):
            split.meshes[row["mesh_id"]][row["author_key"]] = counts
    return split


# RSS split


def assignedMember(feed: str, slot: int, participants: Iterable[str]) -> str:
    """The member that owns a feed in a slot, rotating through the sorted keys each slot."""
    order = sorted(set(participants))
    offset = int(hashlib.sha256(feed.encode("utf-8")).hexdigest()[:8], 16)
    return order[(slot + offset) % len(order)]


@dataclass
class RssPlan:
    """Which built-in feeds the RSS task polls in this run, and which it leaves to a member."""

    poll: List[str]
    # Feed to the key of the member that owns it now, for feeds left to a member.
    skipped: Dict[str, str]
    # Feed to the reason it is polled although the split covers it, for the log.
    fallback: Dict[str, str]


async def rssPlan(
    conn: asyncpg.Connection,
    feeds: Iterable[str] = tuple(FEED_SITES),
    now: Optional[float] = None,
    slotSeconds: int = SLOT_SECONDS,
    graceSeconds: int = STALE_GRACE_SECONDS,
) -> RssPlan:
    """Decide which feeds to poll now. Every feed is polled while this instance takes part in no split."""
    from app.services.mesh import publish

    feeds = list(feeds)
    plan = RssPlan(poll=[], skipped={}, fallback={})
    now = time.time() if now is None else now
    context = await loadContext(conn)
    selfKey = context.settings.get("public_key")
    meshIds = await publish._activeMeshes(conn, selfKey) if context.settings.get("enabled") else []
    taking = {m: set(rssFeedsIn(context, m, slotSeconds)) for m in meshIds}
    taking = {m: f for m, f in taking.items() if f}
    if not taking:
        plan.poll = feeds
        return plan
    slot = int(now // slotSeconds)
    slotStart = _utc(slot * slotSeconds)
    moment = _utc(now)
    roles = await conn.fetch(
        """
        SELECT w.mesh_id, w.author_key, w.rss_feeds, w.rss_every, r.ran_at FROM mesh_work_roles w
        JOIN mesh_members mm ON mm.mesh_id = w.mesh_id AND mm.public_key = w.author_key AND mm.revoked_at IS NULL
        LEFT JOIN mesh_rss_runs r ON r.mesh_id = w.mesh_id AND r.author_key = w.author_key AND r.expires_at > (NOW() AT TIME ZONE 'UTC')
        WHERE w.mesh_id = ANY($1::int[]) AND w.expires_at > (NOW() AT TIME ZONE 'UTC')
        """,
        list(taking),
    )
    polls = await conn.fetch(
        "SELECT mesh_id, author_key, feed, polled_at FROM mesh_feed_polls "
        "WHERE mesh_id = ANY($1::int[]) AND expires_at > (NOW() AT TIME ZONE 'UTC')",
        list(taking),
    )
    lastPoll = {(p["mesh_id"], p["author_key"], p["feed"]): p["polled_at"] for p in polls}
    byMesh: Dict[int, Dict[str, Any]] = {}
    for row in roles:
        byMesh.setdefault(row["mesh_id"], {})[row["author_key"]] = row

    for feed in feeds:
        owned = False
        leaveTo: Optional[str] = None
        reason: Optional[str] = None
        for meshId, mine in taking.items():
            if feed not in mine:
                continue
            members = byMesh.get(meshId, {})
            selfRow = members.get(selfKey)
            selfIn = selfRow is not None and feed in selfRow["rss_feeds"]
            others = [k for k, r in members.items() if k != selfKey and feed in r["rss_feeds"]]
            if not others:
                continue
            owner = assignedMember(feed, slot, others + ([selfKey] if selfIn else []))
            if owner == selfKey:
                owned = True
                break
            row = members[owner]
            patience = datetime.timedelta(seconds=int(row["rss_every"]) * 60 + graceSeconds)
            if row["ran_at"] is None or row["ran_at"] < moment - patience:
                reason = reason or "its owner has not reported an RSS run lately"
                continue
            polled = lastPoll.get((meshId, owner, feed))
            if moment - slotStart > patience and (polled is None or polled < slotStart):
                reason = reason or "its owner has not polled it this slot"
                continue
            leaveTo = leaveTo or owner
        if owned or leaveTo is None:
            plan.poll.append(feed)
            if not owned and reason:
                plan.fallback[feed] = reason
        else:
            plan.skipped[feed] = leaveTo
    return plan


def skippedSites(plan: RssPlan) -> List[str]:
    """The sites whose feeds a run left to members, for the releases that arrive from them."""
    return sorted({FEED_SITES[f] for f in plan.skipped if f in FEED_SITES})
