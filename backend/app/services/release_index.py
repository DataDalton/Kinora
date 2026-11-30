"""
Local release index.

Persists every torrent release the app ever sees (searches, RSS pulls, catalog
syncs) into the releases table and answers searches from it. The index is a side
effect of normal operation, so it grows toward covering everything anyone here
looks for without any dedicated crawling.

All write paths are best effort and never raise: losing an index write must never
break a search or a download.

Rows can also come from mesh members' release facts, see app.services.mesh.facts. Such a
row has mesh_origin_key set, is found by searches only while the mesh and its use switch
are on, and is replaced by this instance's own row the moment a source of its own lists
the torrent.
"""

import hashlib
import re
from functools import lru_cache
from typing import Dict, List, Optional

from app.services import media_types
from app.db import get_pool
from app.services.indexers.base import TorrentRelease
from app.services.mesh.privacy import indexerSharesIn, sharingPolicy
from app.services.release_language import detectLanguage

# Columns written on insert, in the order used by _releaseToRow.
_INSERT_COLUMNS = [
    "dedupe_key",
    "info_hash",
    "title",
    "normalized_title",
    "indexer",
    "category",
    "detail_url",
    "magnet_link",
    "torrent_url",
    "size",
    "size_string",
    "seeders",
    "leechers",
    "upload_date",
    "uploader",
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
    "uploader_badge",
    "origin_sites",
    "mesh_source",
    "seed_sources",
]

# The seed_sources parameter maps each source in the batch that listed the release to
# whether it showed seeders. The stored column maps each source currently showing seeders
# to the Unix time its run of such listings began, which reports.deadHashes compares with
# a dead report's time.
_SEED_SOURCES_PARAM = f"${_INSERT_COLUMNS.index('seed_sources') + 1}::jsonb"
_NOW_EPOCH = "EXTRACT(EPOCH FROM NOW())::bigint"
_INSERT_VALUES = [f"${i + 1}" for i in range(len(_INSERT_COLUMNS))]
_INSERT_VALUES[_INSERT_COLUMNS.index("seed_sources")] = f"""(
    SELECT COALESCE(jsonb_object_agg(s.key, {_NOW_EPOCH}), '{{}}'::jsonb)
    FROM jsonb_each({_SEED_SOURCES_PARAM}) s WHERE s.value = 'true'::jsonb
)"""

_UPSERT_SQL = f"""
    INSERT INTO releases ({", ".join(_INSERT_COLUMNS)})
    VALUES ({", ".join(_INSERT_VALUES)})
    ON CONFLICT (dedupe_key) DO UPDATE SET
        -- Sources not in this batch keep their entry. A source with seeders keeps the start of
        -- its run or starts one now, and a source without seeders is dropped.
        seed_sources = (
            SELECT COALESCE(jsonb_object_agg(e.key, e.value), '{{}}'::jsonb) FROM (
                SELECT o.key, o.value FROM jsonb_each(COALESCE(releases.seed_sources, '{{}}'::jsonb)) o
                WHERE NOT ({_SEED_SOURCES_PARAM} ? o.key)
                UNION ALL
                SELECT n.key, COALESCE(releases.seed_sources -> n.key, to_jsonb({_NOW_EPOCH}))
                FROM jsonb_each({_SEED_SOURCES_PARAM}) n WHERE n.value = 'true'::jsonb
            ) e
        ),
        seeders = EXCLUDED.seeders,
        leechers = EXCLUDED.leechers,
        magnet_link = COALESCE(EXCLUDED.magnet_link, releases.magnet_link),
        torrent_url = COALESCE(EXCLUDED.torrent_url, releases.torrent_url),
        info_hash = COALESCE(EXCLUDED.info_hash, releases.info_hash),
        detail_url = COALESCE(EXCLUDED.detail_url, releases.detail_url),
        size = COALESCE(EXCLUDED.size, releases.size),
        size_string = COALESCE(EXCLUDED.size_string, releases.size_string),
        upload_date = COALESCE(EXCLUDED.upload_date, releases.upload_date),
        uploader = COALESCE(EXCLUDED.uploader, releases.uploader),
        category = COALESCE(EXCLUDED.category, releases.category),
        uploader_badge = COALESCE(EXCLUDED.uploader_badge, releases.uploader_badge),
        origin_sites = CASE
            WHEN EXCLUDED.origin_sites IS NULL OR cardinality(EXCLUDED.origin_sites) = 0 THEN releases.origin_sites
            ELSE EXCLUDED.origin_sites
        END,
        -- The first shareable source is kept, so a later private listing never replaces it.
        mesh_source = COALESCE(releases.mesh_source, EXCLUDED.mesh_source),
        last_seen_at = NOW()
"""


@lru_cache(maxsize=4096)
def normalizeTitle(title: str) -> str:
    """
    Lowercase a title and collapse punctuation to single spaces for matching.
    Commas between digits are thousands separators ("10,000 BC"), never scene
    separators, so they are removed rather than spaced: "10,000" and "10000"
    normalize to the same form. Dots stay word separators because scene naming
    uses them as spaces ("11.11.11.2011" means "11 11 11 2011").

    Cached because the feed matcher compares every release against every
    monitored item, normalizing the same titles thousands of times per cycle.
    """
    lowered = re.sub(r"(\d),(\d)", r"\1\2", (title or "").lower())
    return re.sub(r"[^a-z0-9]+", " ", lowered).strip()


def dedupeKey(release: TorrentRelease) -> str:
    """
    Stable identity for a release. The info hash when known, otherwise a digest of
    indexer plus detail URL (or title plus size for indexers without detail pages).
    """
    if release.info_hash:
        return release.info_hash.lower()
    basis = f"{release.indexer}|{release.detail_url or ''}|{release.title}|{release.size or 0}"
    return hashlib.sha1(basis.encode("utf-8")).hexdigest()


def _releaseToRow(release: TorrentRelease, shares: bool = False) -> tuple:
    """Map a TorrentRelease onto the insert column order. shares marks its indexer as allowed to share to the mesh."""
    return (
        dedupeKey(release),
        release.info_hash.lower() if release.info_hash else None,
        (release.title or "")[:1000],
        normalizeTitle(release.title)[:1000],
        release.indexer or "unknown",
        release.category,
        release.detail_url,
        release.magnet,
        release.torrent_url,
        release.size,
        release.size_string,
        release.seeders or 0,
        release.leechers or 0,
        release.upload_date,
        release.uploader,
        release.quality,
        release.codec,
        release.source,
        release.audio,
        release.audio_channels,
        release.hdr,
        release.edition,
        release.language,
        release.release_group,
        release.is_proper,
        release.is_repack,
        release.audio_format,
        release.audio_bitrate,
        release.bit_depth,
        release.sample_rate,
        release.quality_tier,
        release.is_lossless,
        release.is_discography,
        release.artist[:500] if release.artist else None,
        release.album[:500] if release.album else None,
        release.year,
        release.uploader_badge,
        list(release.origin_sites or []),
        (release.indexer or "unknown")[:50] if shares else None,
    )


def _rowToRelease(row) -> TorrentRelease:
    """Rebuild a TorrentRelease from a releases table row."""
    return TorrentRelease(
        title=row["title"],
        magnet=row["magnet_link"],
        torrent_url=row["torrent_url"],
        detail_url=row["detail_url"],
        info_hash=row["info_hash"],
        size=row["size"],
        size_string=row["size_string"],
        seeders=row["seeders"],
        leechers=row["leechers"],
        upload_date=row["upload_date"],
        uploader=row["uploader"],
        category=row["category"],
        indexer=row["indexer"],
        quality=row["quality"],
        codec=row["codec"],
        source=row["source"],
        audio=row["audio"],
        audio_channels=row["audio_channels"],
        hdr=row["hdr"],
        edition=row["edition"],
        # Detected again from the name so rows stored by an earlier detector match fresh results
        language=detectLanguage(row["title"]) if row["title"] else row["language"],
        release_group=row["release_group"],
        is_proper=row["is_proper"],
        is_repack=row["is_repack"],
        audio_format=row["audio_format"],
        audio_bitrate=row["audio_bitrate"],
        bit_depth=row["bit_depth"],
        sample_rate=row["sample_rate"],
        quality_tier=row["quality_tier"],
        is_lossless=row["is_lossless"],
        is_discography=row["is_discography"],
        artist=row["artist"],
        album=row["album"],
        year=row["year"],
        uploader_badge=row.get("uploader_badge"),
        origin_sites=list(row.get("origin_sites") or []),
    )


async def upsertReleases(releases: List[TorrentRelease]) -> int:
    """
    Persist releases into the index, refreshing seed counts and last_seen_at for
    ones already known. Deduplicates within the batch. Best effort, returns the
    number of rows written, 0 on any failure.
    """
    if not releases:
        return 0

    rows = {}
    seedSources: Dict[str, Dict[str, bool]] = {}
    try:
        pool = await get_pool()
        async with pool.acquire() as conn:
            policy = await sharingPolicy(conn)
            for release in releases:
                if not release or not release.title:
                    continue
                # Last occurrence wins within a batch so a row with a resolved magnet
                # replaces an earlier bare one.
                key = dedupeKey(release)
                rows[key] = _releaseToRow(release, indexerSharesIn(policy, release.indexer, None))
                # Every source in the batch is kept, so two sites listing one torrent are both seen.
                sources = seedSources.setdefault(key, {})
                if release.info_hash:
                    sources[(release.indexer or "unknown")[:50]] = (release.seeders or 0) > 0
            if not rows:
                return 0
            async with conn.transaction():
                # A row made from mesh members' facts gives way to this instance's own observation.
                await conn.execute(
                    "DELETE FROM releases WHERE dedupe_key = ANY($1::text[]) AND mesh_origin_key IS NOT NULL",
                    list(rows),
                )
                await conn.executemany(_UPSERT_SQL, [row + (seedSources[key],) for key, row in rows.items()])
        return len(rows)
    except Exception as e:
        print(f"Release index write failed ({len(rows)} rows): {e}")
        return 0


async def addOriginSites(indexer: str, detailUrl: str, sites: List[str]) -> None:
    """
    Store the full site list read from a release's detail page on its index rows, so later
    searches judge the release by every site it is on. Best effort, never raises.
    """
    if not detailUrl or not sites:
        return
    try:
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE releases SET origin_sites = $3 WHERE indexer = $1 AND detail_url = $2",
                indexer,
                detailUrl,
                list(sites),
            )
    except Exception as e:
        print(f"Could not store the sites for {detailUrl}: {e}")


def _mediaTypeFilter(media_type: Optional[str]):
    """
    SQL fragment and params restricting rows to the slice of the index the given
    media type would search, mirroring the indexer selection in the search engine.
    """
    if media_type == "anime":
        return "AND (indexer = 'Nyaa' OR category = 'anime')", []
    if media_types.profilePrefix(media_type) == "music":
        return "AND (category = 'music' OR audio_format IS NOT NULL)", []
    if media_type in ("movie", "show"):
        return "AND (category IS DISTINCT FROM 'music')", []
    return "", []


async def searchLocal(
    query: str,
    media_type: Optional[str] = None,
    limit: int = 100,
    max_age_days: Optional[int] = None,
    quality: Optional[str] = None,
) -> List[TorrentRelease]:
    """
    Search the local index. Every normalized query token must appear as a whole
    word in the normalized title, so the token "1" from a title like "+1" matches
    " 1 " but never the 1 inside "1080p". The trigram index accelerates the regex
    matches.

    quality filters on the parsed resolution column rather than title text, so a
    2160p filter also returns releases titled "4K" or "UHD", which ingest parsing
    already normalized. Results are ordered by seed count as last recorded.
    Returns [] on any failure.

    While the mesh and its release facts use switch are on, rows known only from mesh
    members are included, and a seeder refresh newer than a row's last listing supplies
    its seeders and keeps it inside max_age_days while the trackers still list seeders.
    """
    tokens = normalizeTitle(query).split()
    if not tokens:
        return []

    conditions = []
    params: list = []
    for token in tokens:
        # Tokens are [a-z0-9]+ after normalization, so no regex escaping needed.
        # \m and \M are Postgres word boundaries.
        params.append(rf"\m{token}\M")
        conditions.append(f"normalized_title ~ ${len(params)}")

    typeClause, typeParams = _mediaTypeFilter(media_type)
    params.extend(typeParams)

    qualityClause = ""
    if quality:
        params.append(quality)
        qualityClause = f"AND quality = ${len(params)}"

    try:
        pool = await get_pool()
        async with pool.acquire() as conn:
            useMesh = await _meshFactsOn(conn)
            # A seeder refresh result counts when it is newer than the row's own listing.
            trackerNewer = "(tracker_seen_at IS NOT NULL AND tracker_seen_at > last_seen_at)"
            meshClause = "" if useMesh else "AND mesh_origin_key IS NULL"
            seedersOrder = f"CASE WHEN {trackerNewer} THEN tracker_seeders ELSE seeders END" if useMesh else "seeders"
            ageClause = ""
            if max_age_days is not None:
                params.append(max_age_days)
                seen = (
                    "GREATEST(last_seen_at, CASE WHEN tracker_seeders > 0 THEN tracker_seen_at END)"
                    if useMesh
                    else "last_seen_at"
                )
                ageClause = f"AND {seen} > NOW() - (${len(params)} * INTERVAL '1 day')"
            params.append(limit)
            sql = f"""
                SELECT * FROM releases
                WHERE {" AND ".join(conditions)}
                {typeClause}
                {qualityClause}
                {ageClause}
                {meshClause}
                ORDER BY {seedersOrder} DESC, last_seen_at DESC
                LIMIT ${len(params)}
            """
            rows = await conn.fetch(sql, *params)
            origins = await _meshOrigins(conn, rows) if useMesh else {}
        releases = []
        for row in rows:
            release = _rowToRelease(row)
            # Index freshness rides along in raw_data so response formatting can
            # show when a cached row was last confirmed on its indexer.
            release.raw_data = {
                "last_seen_at": row["last_seen_at"].isoformat() if row["last_seen_at"] else None,
                "from_index": True,
            }
            if useMesh and row["tracker_seen_at"] and row["tracker_seen_at"] > row["last_seen_at"]:
                release.seeders = row["tracker_seeders"] or 0
                release.leechers = row["tracker_leechers"] or 0
                release.raw_data["tracker_seen_at"] = row["tracker_seen_at"].isoformat()
            if row["mesh_origin_key"]:
                release.raw_data["mesh"] = {
                    "site": row["mesh_origin_site"],
                    "members": row["mesh_origin_members"] or 1,
                    **origins.get((row["mesh_origin_mesh"], row["mesh_origin_key"]), {}),
                }
            releases.append(release)
        return releases
    except Exception as e:
        print(f"Release index search failed for '{query}': {e}")
        return []


async def meshArrivals(sites: List[str], since, limit: int = 500) -> List[TorrentRelease]:
    """
    Releases known only from mesh members that a member named one of the sites for and that
    arrived after since, oldest first, for the RSS task when members polled those feeds. They
    are read in pages of limit rows, each after the last row of the one before, until every
    arrival is read. Empty while the release facts use switch is off. Returns [] on any failure.
    """
    if not sites:
        return []
    try:
        pool = await get_pool()
        async with pool.acquire() as conn:
            if not await _meshFactsOn(conn):
                return []
            rows = []
            after = (None, None)
            while True:
                page = await conn.fetch(
                    """
                    SELECT * FROM releases
                    WHERE mesh_origin_key IS NOT NULL AND mesh_origin_site = ANY($1::text[])
                      AND first_seen_at > COALESCE($2::timestamp, NOW() - INTERVAL '1 hour')
                      AND ($4::timestamp IS NULL OR (first_seen_at, id) > ($4::timestamp, $5::int))
                    ORDER BY first_seen_at, id LIMIT $3
                    """,
                    list(sites),
                    since,
                    limit,
                    *after,
                )
                rows.extend(page)
                if len(page) < limit:
                    break
                after = (page[-1]["first_seen_at"], page[-1]["id"])
            origins = await _meshOrigins(conn, rows)
        releases = []
        for row in rows:
            release = _rowToRelease(row)
            release.raw_data = {
                "from_index": True,
                "mesh": {
                    "site": row["mesh_origin_site"],
                    "members": row["mesh_origin_members"] or 1,
                    **origins.get((row["mesh_origin_mesh"], row["mesh_origin_key"]), {}),
                },
            }
            releases.append(release)
        return releases
    except Exception as e:
        print(f"Could not read the releases members found in their feeds: {e}")
        return []


async def _meshFactsOn(conn) -> bool:
    """Whether searches include rows from mesh members' facts and seeder refresh results now."""
    try:
        from app.services.mesh import facts

        return await facts.useOn(conn)
    except Exception as e:
        print(f"Could not read the mesh release facts switch: {e}")
        return False


async def _meshOrigins(conn, rows) -> Dict[tuple, dict]:
    """The mesh and member names for the rows known only from the mesh, by mesh id and member key."""
    pairs = {(r["mesh_origin_mesh"], r["mesh_origin_key"]) for r in rows if r["mesh_origin_key"]}
    if not pairs:
        return {}
    found = await conn.fetch(
        """
        SELECT mm.mesh_id, mm.public_key, mm.display_name, m.name AS mesh_name
        FROM mesh_members mm JOIN meshes m ON m.id = mm.mesh_id
        JOIN unnest($1::int[], $2::text[]) AS p(mesh_id, public_key)
          ON p.mesh_id = mm.mesh_id AND p.public_key = mm.public_key
        """,
        [m for m, _k in pairs],
        [k for _m, k in pairs],
    )
    return {(r["mesh_id"], r["public_key"]): {"member": r["display_name"], "mesh": r["mesh_name"]} for r in found}


async def knownKeys(releases: List[TorrentRelease]) -> Optional[set]:
    """
    Subset of the given releases already present in the index, as dedupe keys.
    Used by feed readers to page until they reach already-seen releases. Returns
    None when the index cannot be consulted, so callers can distinguish "nothing
    known" from "could not check" and stop paging instead of running away.
    """
    keys = [dedupeKey(r) for r in releases if r and r.title]
    if not keys:
        return set()
    try:
        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch("SELECT dedupe_key FROM releases WHERE dedupe_key = ANY($1)", keys)
        return {row["dedupe_key"] for row in rows}
    except Exception:
        return None


async def hasReleasesFromIndexer(indexer: str) -> Optional[bool]:
    """
    Whether the index holds any release from an indexer. Feed readers use this to
    tell a first run (seed a bounded window) from an up-to-date index (page until
    overlap). Returns None when the index cannot be consulted.
    """
    try:
        pool = await get_pool()
        async with pool.acquire() as conn:
            return await conn.fetchval("SELECT EXISTS(SELECT 1 FROM releases WHERE indexer = $1)", indexer)
    except Exception:
        return None


async def getLastSeenMap(releases: List[TorrentRelease]) -> dict:
    """
    Map dedupe key to last_seen_at for the given releases, used to annotate
    responses with index freshness. Returns {} on failure.
    """
    keys = [dedupeKey(r) for r in releases if r and r.title]
    if not keys:
        return {}
    try:
        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT dedupe_key, last_seen_at FROM releases WHERE dedupe_key = ANY($1)",
                keys,
            )
        return {row["dedupe_key"]: row["last_seen_at"] for row in rows}
    except Exception:
        return {}
