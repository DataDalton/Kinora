"""
Release facts shared between the members of an invite mesh.

A member shares what its own index holds as release.bundle records, many releases under
one signature. Each entry carries only the info hash, the title, the size, the site name
from releases.mesh_source, the seeders and leechers the site listed, and when this
instance last saw it there. Never a link, an uploader name or anything from a private
source. Only releases privacy allows in that mesh go into a mesh's bundles, and the mesh
node checks every entry again right before sending.

The mesh node publishes them three ways:
- a bootstrap pass covers the whole shareable index in hash order, a bundle at a time with
  a pause between, when this instance joins a mesh or turns release sharing on there, and
  again from time to time so a release is republished before its bundle expires
- new releases go out in small bundles shortly after they are indexed
- the seeder refresh publishes release.seeders bundles with what the public trackers
  report for the torrents the mesh shared, so an entry stays useful after its sources stop
  listing it

Receiving. Each entry is kept as one mesh_release_facts row per mesh, member and torrent,
from that member's newest bundle. A torrent this instance has not indexed itself gets a
releases row made from those facts, so searches find it:
- indexer is "Mesh", mesh_origin_site the site the member named, and origin_sites stays
  empty, so the safety templates treat it as the lowest trust tier. The site a member names
  is never trusted, since any member may be malicious
- the magnet is the info hash with the title and the well-known public trackers
- mesh_source stays empty, so the row is never shared as this instance's own observation
- the moment this instance indexes the torrent from a source of its own, release_index
  replaces the row with its own data. A row this instance indexed is never changed by a fact
Kinora's validation and malware checks still run when such a release is downloaded.

Merging the facts several members sent about one torrent:
- the title and size come from the pair most members agree on, then the pair seen first,
  so a single member cannot rename a torrent others list correctly
- the site shown is from the earliest fact of that pair
- the seeders and leechers come from the newest fact
- last_seen_at is the newest time any member saw it
Facts expire with their bundle, a member that leaves, is removed or asks to be forgotten
takes its facts along, and a row with no facts left is deleted.

Seeder refresh results never change what a row's sources listed. They go into the
tracker_ columns, a newer result replacing an older one, and searches use them while the use
switch is on. Another member's results reach only rows made from that mesh's facts. This
instance's own results reach any row holding the hash.
"""

import asyncio
import calendar
import datetime
import json
import logging
import urllib.parse
from typing import Any, Dict, Iterable, List, Optional, Tuple

import asyncpg

from app.services.mesh import privacy, records, rendezvous, reports
from app.services.mesh.records import Record
from app.core.clock import utcNow

logger = logging.getLogger("kinora.mesh")

# The indexer name rows made from facts carry.
MESH_INDEXER = "Mesh"

# Trackers a magnet made from a fact lists, the well-known public ones.
PUBLIC_TRACKERS = tuple(rendezvous.DEFAULT_TRACKERS)

# Facts one member may have stored in one mesh. Entries past this are dropped.
MAX_FACTS_PER_MEMBER = 500_000

# A local release is shared while it was seen within this many days, or while the seeder
# refresh found seeders within that time.
FRESH_DAYS = 30

# A release whose newest own bundle expires within this many days is published again.
RENEW_BEFORE_DAYS = 5

# Room left in a bundle for the record envelope around the entries, in bytes.
ENVELOPE_ROOM = 1024

# Hashes merged into release rows per query.
REFRESH_CHUNK = 5000

# Expired facts deleted per statement.
CLEANUP_BATCH = 5000

# Longest column values on releases, so a member's text always fits.
_COLUMN_LIMITS = {
    "quality": 20,
    "codec": 20,
    "source": 30,
    "audio": 50,
    "audio_channels": 20,
    "hdr": 30,
    "edition": 50,
    "language": 10,
    "release_group": 100,
    "audio_format": 20,
    "audio_bitrate": 10,
    "quality_tier": 30,
    "artist": 500,
    "album": 500,
}


def _utc(seconds: int) -> datetime.datetime:
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).replace(tzinfo=None)


def _epoch(moment: datetime.datetime) -> int:
    return calendar.timegm(moment.timetuple())


def magnetFor(infoHash: str, title: Optional[str]) -> str:
    parts = [f"xt=urn:btih:{infoHash}"]
    if title:
        parts.append("dn=" + urllib.parse.quote(title, safe=""))
    parts.extend("tr=" + urllib.parse.quote(tracker, safe="") for tracker in PUBLIC_TRACKERS)
    return "magnet:?" + "&".join(parts)


# Building bundles


def _cleanTitle(title: Optional[str]) -> Optional[str]:
    text = "".join(c if c.isprintable() else " " for c in (title or "")).strip()
    return text[: records.MAX_TITLE_CHARS] or None


def _count(value: Any) -> int:
    return min(max(int(value or 0), 0), records.MAX_PEER_COUNT)


def releaseEntry(row: Any, created: int) -> Optional[Dict[str, Any]]:
    """The bundle entry for a releases row, or None when the row cannot make a valid one."""
    infoHash = (row["info_hash"] or "").lower()
    title = _cleanTitle(row["title"])
    site = row["mesh_source"]
    if not records.isInfoHash(infoHash) or not title or not records._isSite(site):
        return None
    size = row["size"]
    seen = min(_epoch(row["last_seen_at"]), created)
    if seen < created - records.BUNDLE_SEEN_MAX_AGE_DAYS * records.DAY_SECONDS:
        return None
    return {
        "hash": infoHash,
        "title": title,
        "size": size if isinstance(size, int) and 0 <= size <= records.MAX_RELEASE_SIZE else None,
        "site": site,
        "seeders": _count(row["seeders"]),
        "leechers": _count(row["leechers"]),
        "seen": seen,
    }


def packEntries(entries: List[Dict[str, Any]], maxBytes: int, maxEntries: int) -> List[List[Dict[str, Any]]]:
    """Group entries into bundles whose canonical body fits maxBytes less the envelope room, in order."""
    budget = maxBytes - ENVELOPE_ROOM
    bundles: List[List[Dict[str, Any]]] = []
    current: List[Dict[str, Any]] = []
    used = 0
    for entry in entries:
        cost = len(records.canonical(entry).encode("utf-8")) + 1
        if current and (used + cost > budget or len(current) >= maxEntries):
            bundles.append(current)
            current, used = [], 0
        current.append(entry)
        used += cost
    if current:
        bundles.append(current)
    return bundles


_UNPUBLISHED_SQL = """
    SELECT r.info_hash, r.title, r.size, r.mesh_source, r.seeders, r.leechers, r.last_seen_at, r.first_seen_at
    FROM releases r
    WHERE r.info_hash IS NOT NULL AND r.mesh_origin_key IS NULL AND NOT r.private_torrent
      AND r.mesh_source = ANY($3::text[])
      AND (
          r.last_seen_at > (NOW() AT TIME ZONE 'UTC') - make_interval(days => $4)
          OR (r.tracker_seeders > 0 AND r.tracker_seen_at > (NOW() AT TIME ZONE 'UTC') - make_interval(days => $4))
      )
      AND NOT EXISTS (
          SELECT 1 FROM mesh_release_facts f
          WHERE f.mesh_id = $1 AND f.author_key = $2 AND f.info_hash = r.info_hash
            AND f.expires_at > (NOW() AT TIME ZONE 'UTC') + make_interval(days => $5)
      )
"""


async def unpublishedByHash(
    conn: asyncpg.Connection, meshId: int, selfKey: str, sources: List[str], after: str, limit: int
) -> List[Any]:
    """Shareable fresh releases after a hash that this instance has no current bundle entry for in a mesh, in hash order."""
    return await conn.fetch(
        _UNPUBLISHED_SQL + " AND r.info_hash > $6 ORDER BY r.info_hash LIMIT $7",
        meshId,
        selfKey,
        sources,
        FRESH_DAYS,
        RENEW_BEFORE_DAYS,
        after,
        limit,
    )


async def unpublishedSince(
    conn: asyncpg.Connection, meshId: int, selfKey: str, sources: List[str], since: datetime.datetime, limit: int
) -> List[Any]:
    """Like unpublishedByHash, for releases first indexed after a time, oldest first."""
    return await conn.fetch(
        _UNPUBLISHED_SQL + " AND r.first_seen_at > $6 ORDER BY r.first_seen_at, r.info_hash LIMIT $7",
        meshId,
        selfKey,
        sources,
        FRESH_DAYS,
        RENEW_BEFORE_DAYS,
        since,
        limit,
    )


async def publishReleases(
    conn: asyncpg.Connection, identity: Any, meshId: int, rows: List[Any], maxBundles: Optional[int] = None
) -> Tuple[int, int, Optional[str]]:
    """
    Write release.bundle records for the rows in one mesh, in the rows' order. Every hash is
    checked against the sharing rules first, so a bug in the caller's query cannot leak a
    private release. Stops early at maxBundles. Returns the bundles and entries written and
    the hash of the last entry written.
    """
    from app.services.mesh import membership

    settings = await reports.featureSettings(conn)
    overrides = await reports.kindOverrides(conn)
    if not reports.shareSwitchIn(settings, overrides, "release.bundle", meshId):
        return 0, 0, None
    policy = await privacy.sharingPolicy(conn)
    allowed = await privacy.shareableHashes(conn, [r["info_hash"] for r in rows], policy, meshId)
    created = int(utcNow().timestamp())
    byHash: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        entry = releaseEntry(row, created) if (row["info_hash"] or "").lower() in allowed else None
        if entry:
            byHash.setdefault(entry["hash"], entry)
    entries = list(byHash.values())
    written = sent = 0
    lastHash = None
    for bundle in packEntries(entries, records.BUNDLE_MAX_BYTES, records.BUNDLE_MAX_ENTRIES):
        if maxBundles is not None and written >= maxBundles:
            break
        async with conn.transaction():
            await membership.writeRecord(conn, identity, meshId, "release.bundle", {"entries": bundle})
            await membership.logActivity(
                conn, meshId, "sent", f"Shared a bundle of {len(bundle)} release facts", "release.bundle"
            )
        written += 1
        sent += len(bundle)
        lastHash = bundle[-1]["hash"]
    return written, sent, lastHash


async def publishSeeders(
    conn: asyncpg.Connection,
    identity: Any,
    meshId: int,
    results: Dict[str, Tuple[int, int]],
    at: int,
) -> Tuple[int, int]:
    """Write release.seeders records for scrape results in one mesh, for the hashes the rules allow there."""
    from app.services.mesh import membership

    settings = await reports.featureSettings(conn)
    overrides = await reports.kindOverrides(conn)
    if not reports.shareSwitchIn(settings, overrides, "release.seeders", meshId) or not results:
        return 0, 0
    policy = await privacy.sharingPolicy(conn)
    allowed = await privacy.seederShareableHashes(conn, list(results), policy, meshId, identity.publicKey)
    entries = [
        {"hash": h, "seeders": _count(s), "leechers": _count(l), "at": at}
        for h, (s, l) in sorted(results.items())
        if h in allowed
    ]
    written = sent = 0
    for bundle in packEntries(entries, records.SEEDERS_MAX_BYTES, records.SEEDERS_MAX_ENTRIES):
        async with conn.transaction():
            await membership.writeRecord(conn, identity, meshId, "release.seeders", {"entries": bundle})
        written += 1
        sent += len(bundle)
    if written:
        async with conn.transaction():
            await membership.logActivity(
                conn,
                meshId,
                "sent",
                f"Shared tracker seeder counts for {sent} torrents in {written} bundle(s)",
                "release.seeders",
            )
    return written, sent


def bundleHashes(payload: str) -> List[str]:
    """The hashes a bundle record's canonical payload names, including the lists of a have record."""
    try:
        body = json.loads(payload)["body"]
        if "entries" not in body:
            return [h for h in (body.get("seeding") or []) + (body.get("downloading") or []) if isinstance(h, str)]
        return [e["hash"] for e in body["entries"] if isinstance(e, dict) and isinstance(e.get("hash"), str)]
    except ValueError, KeyError, TypeError, AttributeError:
        return []


async def keptBackBundles(
    conn: asyncpg.Connection,
    meshId: int,
    bundles: List[Tuple[str, str, List[str]]],
    policy: Dict[str, Any],
    selfKey: str,
) -> set:
    """
    The record ids of bundles this instance wrote that name a torrent the sharing rules no
    longer allow in a mesh. bundles holds the record id, kind and hashes of each, and every
    kind is checked with one query.
    """
    # A have record lists torrents this instance seeds or downloads, which follow the same
    # rule as its release facts.
    releaseHashes = sorted({h for _id, kind, hashes in bundles if kind in ("release.bundle", "have") for h in hashes})
    seederHashes = sorted({h for _id, kind, hashes in bundles if kind == "release.seeders" for h in hashes})
    ownAllowed = await privacy.shareableHashes(conn, releaseHashes, policy, meshId) if releaseHashes else set()
    allowed = {
        "release.bundle": ownAllowed,
        "have": ownAllowed,
        "release.seeders": (
            await privacy.seederShareableHashes(conn, seederHashes, policy, meshId, selfKey) if seederHashes else set()
        ),
    }
    return {recordId for recordId, kind, hashes in bundles if any(h not in allowed[kind] for h in hashes)}


# Receiving


async def _selfKey(conn: asyncpg.Connection) -> str:
    return await conn.fetchval("SELECT public_key FROM mesh_settings WHERE id = 1") or ""


async def _logCapReached(conn: asyncpg.Connection, meshId: int, author: str, dropped: int) -> None:
    from app.services.mesh import membership

    await membership.logActivity(
        conn,
        meshId,
        "rejected",
        f"Dropped {dropped} release facts from a member that reached the limit of "
        f"{MAX_FACTS_PER_MEMBER} stored facts in this mesh",
        kind="release.bundle",
        peerKey=author,
    )


async def applyBundle(
    conn: asyncpg.Connection, meshId: int, record: Record, heldAtMost: Optional[Dict[Tuple[int, str], int]] = None
) -> int:
    """
    Store the facts of a release.bundle that membership.storeRecord accepted, inside its
    transaction, and update the release rows they make. Returns the entries stored.

    heldAtMost keeps, by mesh and member, a count the stored facts never pass. A member's facts
    are counted only when that count leaves no room for the whole bundle.
    """
    selfKey = await _selfKey(conn)
    entries = record.body["entries"]
    hashes = [e["hash"] for e in entries]
    if record.author != selfKey:
        present = {
            r["info_hash"]
            for r in await conn.fetch(
                "SELECT info_hash FROM mesh_release_facts WHERE mesh_id = $1 AND author_key = $2 "
                "AND info_hash = ANY($3::text[])",
                meshId,
                record.author,
                hashes,
            )
        }
        added = len(set(hashes) - present)
        held = heldAtMost.get((meshId, record.author)) if heldAtMost is not None else None
        if added and (held is None or held + added > MAX_FACTS_PER_MEMBER):
            held = await conn.fetchval(
                "SELECT COUNT(*) FROM mesh_release_facts WHERE mesh_id = $1 AND author_key = $2", meshId, record.author
            )
        if added:
            room = max(MAX_FACTS_PER_MEMBER - held, 0)
            kept = []
            for entry in entries:
                if entry["hash"] in present:
                    kept.append(entry)
                elif room > 0:
                    kept.append(entry)
                    room -= 1
            if heldAtMost is not None:
                heldAtMost[(meshId, record.author)] = held + added
            if len(kept) < len(entries):
                # Logged once, by the bundle that reached the limit.
                if held < MAX_FACTS_PER_MEMBER:
                    await _logCapReached(conn, meshId, record.author, len(entries) - len(kept))
                entries = kept
    if not entries:
        return 0
    created = _utc(record.created)
    await conn.execute(
        """
        INSERT INTO mesh_release_facts
            (mesh_id, author_key, info_hash, title, size, site, seeders, leechers, seen_at,
             record_created_at, record_seq, expires_at)
        SELECT $1, $2, e.h, e.t, e.s, e.n, e.se, e.le, e.at, $3, $4, $5
        FROM unnest($6::text[], $7::text[], $8::bigint[], $9::text[], $10::int[], $11::int[], $12::timestamp[])
             AS e(h, t, s, n, se, le, at)
        ON CONFLICT (mesh_id, author_key, info_hash) DO UPDATE SET
            title = EXCLUDED.title, size = EXCLUDED.size, site = EXCLUDED.site,
            seeders = EXCLUDED.seeders, leechers = EXCLUDED.leechers, seen_at = EXCLUDED.seen_at,
            record_created_at = EXCLUDED.record_created_at, record_seq = EXCLUDED.record_seq,
            expires_at = EXCLUDED.expires_at
        WHERE (mesh_release_facts.record_created_at, mesh_release_facts.record_seq)
              < (EXCLUDED.record_created_at, EXCLUDED.record_seq)
        """,
        meshId,
        record.author,
        created,
        record.seq,
        _utc(record.expires),
        [e["hash"] for e in entries],
        [e["title"] for e in entries],
        [e["size"] for e in entries],
        [e["site"] for e in entries],
        [e["seeders"] for e in entries],
        [e["leechers"] for e in entries],
        [_utc(e["seen"]) for e in entries],
    )
    if record.author != selfKey:
        await refreshRows(conn, [e["hash"] for e in entries], selfKey)
    return len(entries)


async def applySeeders(conn: asyncpg.Connection, meshId: int, record: Record) -> int:
    """
    Put a release.seeders bundle's counts on the release rows holding those hashes, where newer.
    Another member's counts reach only rows made from release facts of this mesh, never a row
    this instance indexed itself. This instance's own counts reach any row holding a hash some
    member of this mesh reported in a release fact. A count dated after its arrival is dated at
    its arrival, so a future date cannot keep it ahead of later counts. Returns rows changed.
    """
    entries = record.body["entries"]
    if record.author == await _selfKey(conn):
        rowScope = "EXISTS (SELECT 1 FROM mesh_release_facts f WHERE f.mesh_id = $1 AND f.info_hash = e.h)"
    else:
        rowScope = "r.mesh_origin_key IS NOT NULL AND r.mesh_origin_mesh = $1"
    result = await conn.execute(
        f"""
        UPDATE releases r SET tracker_seeders = e.se, tracker_leechers = e.le, tracker_seen_at = e.at
        FROM (
            SELECT h, se, le, LEAST(at, (NOW() AT TIME ZONE 'UTC')::timestamp) AS at
            FROM unnest($2::text[], $3::int[], $4::int[], $5::timestamp[]) AS u(h, se, le, at)
        ) AS e
        WHERE r.info_hash = e.h
          AND {rowScope}
          AND (r.tracker_seen_at IS NULL OR r.tracker_seen_at < e.at)
        """,
        meshId,
        [e["hash"] for e in entries],
        [e["seeders"] for e in entries],
        [e["leechers"] for e in entries],
        [_utc(e["at"]) for e in entries],
    )
    return int(result.split()[-1]) if result else 0


def describe(record: Record, received: bool) -> Optional[str]:
    entries = len(record.body.get("entries") or [])
    if record.kind == "release.bundle":
        return (
            f"Received a bundle of {entries} release facts from a member"
            if received
            else f"Shared a bundle of {entries} release facts"
        )
    if record.kind == "release.seeders":
        return (
            f"Received tracker seeder counts for {entries} torrents from a member"
            if received
            else f"Shared tracker seeder counts for {entries} torrents"
        )
    return None


# Release rows made from facts


class _TitleParser:
    """The title parsing every built-in indexer uses, without an indexer."""

    def __init__(self) -> None:
        from app.services.indexers.base import BaseIndexer

        class _Parser(BaseIndexer):
            async def search(self, query, category=None, limit=100):
                return []

            async def get_rss(self, category=None):
                return []

            async def test_connection(self):
                return True

        self.parser = _Parser()

    def fields(self, title: str) -> Dict[str, Any]:
        video = self.parser.parse_quality(title)
        music = self.parser.parse_music_quality(title)
        upper = title.upper()
        result: Dict[str, Any] = {
            "category": None,
            "is_proper": "PROPER" in upper,
            "is_repack": "REPACK" in upper,
            "is_lossless": False,
            "is_discography": False,
            "bit_depth": None,
            "sample_rate": None,
            "year": None,
        }
        # A title with an audio format and no video resolution or codec is taken as music.
        if music.get("audio_format") and not video.get("quality") and not video.get("codec"):
            result.update(
                category="music",
                audio_format=music.get("audio_format"),
                audio_bitrate=music.get("audio_bitrate"),
                bit_depth=music.get("bit_depth"),
                sample_rate=music.get("sample_rate"),
                quality_tier=music.get("quality_tier"),
                is_lossless=bool(music.get("is_lossless")),
                is_discography=bool(music.get("is_discography")),
                artist=music.get("artist"),
                album=music.get("album"),
                year=music.get("year") if isinstance(music.get("year"), int) else None,
                release_group=music.get("release_group"),
            )
        else:
            result.update({k: video.get(k) for k in ("quality", "codec", "source", "audio", "audio_channels")})
            result.update({k: video.get(k) for k in ("hdr", "edition", "language", "release_group")})
        for column, limit in _COLUMN_LIMITS.items():
            value = result.get(column)
            result[column] = str(value)[:limit] if value is not None else None
        return result


_parser: Optional[_TitleParser] = None


def _titleFields(title: str) -> Dict[str, Any]:
    global _parser
    if _parser is None:
        _parser = _TitleParser()
    return _parser.fields(title)


_ROW_COLUMNS = [
    "dedupe_key",
    "info_hash",
    "title",
    "normalized_title",
    "indexer",
    "category",
    "magnet_link",
    "size",
    "seeders",
    "leechers",
    "quality",
    "codec",
    "source",
    "audio",
    "audio_channels",
    "hdr",
    "edition",
    "language",
    "release_group",
    "is_proper",
    "is_repack",
    "audio_format",
    "audio_bitrate",
    "bit_depth",
    "sample_rate",
    "quality_tier",
    "is_lossless",
    "is_discography",
    "artist",
    "album",
    "year",
    "origin_sites",
    "last_seen_at",
    "mesh_origin_key",
    "mesh_origin_site",
    "mesh_origin_mesh",
    "mesh_origin_members",
]
_UPDATED = [c for c in _ROW_COLUMNS if c not in ("dedupe_key", "info_hash")]
_ROW_UPSERT_SQL = f"""
    INSERT INTO releases ({", ".join(_ROW_COLUMNS)})
    VALUES ({", ".join(f"${i + 1}" for i in range(len(_ROW_COLUMNS)))})
    ON CONFLICT (dedupe_key) DO UPDATE SET {", ".join(f"{c} = EXCLUDED.{c}" for c in _UPDATED)}
    WHERE releases.mesh_origin_key IS NOT NULL
"""


def mergeFacts(facts: List[Any], now: datetime.datetime) -> Dict[str, Any]:
    """
    One torrent's release row values from its facts, which come from several members. See
    the module docstring for how they are merged.
    """
    groups: Dict[Tuple[str, Optional[int]], Dict[str, Any]] = {}
    for fact in facts:
        group = groups.setdefault((fact["title"], fact["size"]), {"authors": set(), "first": fact["seen_at"]})
        group["authors"].add(fact["author_key"])
        group["first"] = min(group["first"], fact["seen_at"])
    title, size = min(groups, key=lambda pair: (-len(groups[pair]["authors"]), groups[pair]["first"], pair[0]))
    shown = min(
        (f for f in facts if (f["title"], f["size"]) == (title, size)), key=lambda f: (f["seen_at"], f["author_key"])
    )
    newest = max(facts, key=lambda f: (f["seen_at"], f["author_key"]))
    return {
        "title": title,
        "size": size,
        "site": shown["site"],
        "author": shown["author_key"],
        "mesh": shown["mesh_id"],
        "members": len({f["author_key"] for f in facts}),
        "seeders": newest["seeders"],
        "leechers": newest["leechers"],
        "last_seen": min(newest["seen_at"], now),
    }


def _releaseRows(byHash: Dict[str, List[Any]], now: datetime.datetime) -> List[Tuple[Any, ...]]:
    """The release row of each torrent in _ROW_COLUMNS order, from the facts members shared about it."""
    from app.services.release_index import normalizeTitle

    rows = []
    for infoHash, hashFacts in byHash.items():
        merged = mergeFacts(hashFacts, now)
        values = {
            "dedupe_key": infoHash,
            "info_hash": infoHash,
            "title": merged["title"],
            "normalized_title": normalizeTitle(merged["title"])[:1000],
            "indexer": MESH_INDEXER,
            "magnet_link": magnetFor(infoHash, merged["title"]),
            "size": merged["size"],
            "seeders": merged["seeders"],
            "leechers": merged["leechers"],
            "origin_sites": [],
            "last_seen_at": merged["last_seen"],
            "mesh_origin_key": merged["author"],
            "mesh_origin_site": merged["site"],
            "mesh_origin_mesh": merged["mesh"],
            "mesh_origin_members": merged["members"],
            **_titleFields(merged["title"]),
        }
        rows.append(tuple(values.get(c) for c in _ROW_COLUMNS))
    return rows


async def refreshRows(conn: asyncpg.Connection, hashes: Iterable[str], selfKey: Optional[str] = None) -> None:
    """
    Make the release rows for torrents known from members' facts match those facts. A
    torrent this instance indexed itself is left alone, and one with no facts left has its
    row deleted.
    """
    if selfKey is None:
        selfKey = await _selfKey(conn)
    unique = sorted({h for h in hashes if records.isInfoHash(h)})
    for start in range(0, len(unique), REFRESH_CHUNK):
        chunk = unique[start : start + REFRESH_CHUNK]
        facts = await conn.fetch(
            """
            SELECT mesh_id, author_key, info_hash, title, size, site, seeders, leechers, seen_at
            FROM mesh_release_facts
            WHERE info_hash = ANY($1::text[]) AND author_key <> $2 AND expires_at > (NOW() AT TIME ZONE 'UTC')
            """,
            chunk,
            selfKey,
        )
        local = {
            r["info_hash"]
            for r in await conn.fetch(
                "SELECT info_hash FROM releases WHERE info_hash = ANY($1::text[]) AND mesh_origin_key IS NULL", chunk
            )
        }
        byHash: Dict[str, List[Any]] = {}
        for fact in facts:
            byHash.setdefault(fact["info_hash"], []).append(fact)
        # A torrent this instance indexed itself keeps only its own row.
        gone = [h for h in chunk if h not in byHash or h in local]
        if gone:
            await conn.execute(
                "DELETE FROM releases WHERE dedupe_key = ANY($1::text[]) AND mesh_origin_key IS NOT NULL", gone
            )
        now = await conn.fetchval("SELECT (NOW() AT TIME ZONE 'UTC')")
        merging = {h: hashFacts for h, hashFacts in byHash.items() if h not in local}
        # Reading fields out of a chunk of titles is long work, so it runs in a worker thread.
        rows = await asyncio.to_thread(_releaseRows, merging, now) if merging else []
        if rows:
            await conn.executemany(_ROW_UPSERT_SQL, rows)


async def removeAuthor(conn: asyncpg.Connection, meshId: int, authorKey: str) -> int:
    """Delete one member's facts in a mesh, after a removal, a self-revoke or a forget request, and fix the rows they made."""
    gone = await conn.fetch(
        "DELETE FROM mesh_release_facts WHERE mesh_id = $1 AND author_key = $2 RETURNING info_hash", meshId, authorKey
    )
    if gone:
        await refreshRows(conn, [r["info_hash"] for r in gone])
    return len(gone)


async def removeOrphanRows(conn: asyncpg.Connection) -> int:
    """Fix the rows whose shown fact is gone, after a mesh was left or facts expired. Returns the rows checked."""
    checked = 0
    selfKey = await _selfKey(conn)
    while True:
        rows = await conn.fetch(
            """
            SELECT r.info_hash FROM releases r
            WHERE r.mesh_origin_key IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM mesh_release_facts f
                WHERE f.mesh_id = r.mesh_origin_mesh AND f.author_key = r.mesh_origin_key
                  AND f.info_hash = r.info_hash AND f.expires_at > (NOW() AT TIME ZONE 'UTC')
            )
            LIMIT $1
            """,
            CLEANUP_BATCH,
        )
        if not rows:
            return checked
        await refreshRows(conn, [r["info_hash"] for r in rows], selfKey)
        checked += len(rows)
        if len(rows) < CLEANUP_BATCH:
            return checked


async def removeExpired(conn: asyncpg.Connection) -> int:
    """Delete expired facts in batches and fix the rows they made. Returns the facts deleted."""
    removed = 0
    selfKey = await _selfKey(conn)
    while True:
        gone = await conn.fetch(
            """
            DELETE FROM mesh_release_facts f USING (
                SELECT mesh_id, author_key, info_hash FROM mesh_release_facts
                WHERE expires_at <= (NOW() AT TIME ZONE 'UTC') ORDER BY expires_at LIMIT $1
            ) e
            WHERE f.mesh_id = e.mesh_id AND f.author_key = e.author_key AND f.info_hash = e.info_hash
            RETURNING f.info_hash
            """,
            CLEANUP_BATCH,
        )
        if gone:
            await refreshRows(conn, [r["info_hash"] for r in gone], selfKey)
        removed += len(gone)
        if len(gone) < CLEANUP_BATCH:
            return removed


# Seeder refresh


def hashRange(selfKey: str, participants: Iterable[str]) -> Tuple[str, Optional[str]]:
    """
    The slice of the hash space this instance scrapes, as a lowest hash prefix and an
    exclusive highest one, None for the end. The sorted keys of the members taking part
    split the space by the first eight hex digits into equal ranges, so members that see the
    same participants never overlap.
    """
    keys = sorted(set(participants) | {selfKey})
    index, count = keys.index(selfKey), len(keys)
    space = 16**8
    low = format(index * space // count, "08x")
    high = None if index == count - 1 else format((index + 1) * space // count, "08x")
    return low, high


async def dueForRefresh(
    conn: asyncpg.Connection, meshId: int, low: str, high: Optional[str], periodSeconds: float, limit: int
) -> List[str]:
    """
    Version 1 hashes the mesh shared in one hash range that no member refreshed and this
    instance did not try within the period, oldest refresh first. The facts of the mesh in the
    range are read first, through idx_mesh_release_facts_mesh_hash, and only their releases
    are looked at, so the releases outside the range or the mesh are never read.
    """
    rows = await conn.fetch(
        """
        WITH shared AS (
            SELECT DISTINCT f.info_hash FROM mesh_release_facts f
            WHERE f.mesh_id = $1 AND f.info_hash >= $2 AND ($3::text IS NULL OR f.info_hash < $3)
              AND length(f.info_hash) = 40 AND f.expires_at > (NOW() AT TIME ZONE 'UTC')
        )
        SELECT r.info_hash FROM shared s JOIN releases r ON r.info_hash = s.info_hash
        WHERE NOT r.private_torrent
          AND (r.tracker_seen_at IS NULL OR r.tracker_seen_at < (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $4))
          AND (r.tracker_checked_at IS NULL OR r.tracker_checked_at < (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $4))
        ORDER BY r.tracker_seen_at NULLS FIRST, r.info_hash
        LIMIT $5
        """,
        meshId,
        low,
        high,
        float(periodSeconds),
        limit,
    )
    return list(dict.fromkeys(r["info_hash"] for r in rows))


async def markChecked(conn: asyncpg.Connection, hashes: List[str], seeded: List[str]) -> None:
    """Record that this instance asked the trackers, and when they listed seeders, for dead report checks."""
    await conn.execute(
        "UPDATE releases SET tracker_checked_at = (NOW() AT TIME ZONE 'UTC') WHERE info_hash = ANY($1::text[])", hashes
    )
    if seeded:
        await conn.execute(
            "UPDATE releases SET scrape_seeded_at = (NOW() AT TIME ZONE 'UTC') WHERE info_hash = ANY($1::text[])",
            seeded,
        )


async def useOn(conn: asyncpg.Connection) -> bool:
    """Whether searches use release facts and seeder refresh results now."""
    return reports.featureOn(await reports.featureSettings(conn), "release.bundle", use=True)
