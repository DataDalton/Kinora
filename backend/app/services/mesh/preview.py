"""
What this instance would share with its meshes, for the preview card in Settings, Mesh.

For each record kind it counts what the node would send right now, by the same rules the
node applies at the send boundary, and what it would keep back, with a few entries as
examples. Each entry shows only a hash prefix, a site name and the kind. It also counts the
releases a report may name, by site, so the preview says something before the mesh is on
and before any report was written, and the sent and kept private lines of the activity log.

With a mesh given, that mesh's own sharing choices apply. Without one, every mesh this
instance serves counts, each with its own choices.

Release facts are counted in bundles and entries: the bundles this instance wrote that are
current, the ones the node would keep back now because a release in them may no longer be
shared, the releases still waiting for a bundle and roughly how many bundles they make, and
the entries received from members. The seeder refresh is counted the same way.

The shared work is counted per split: what this instance would take part with now, the
members taking part with it, its current records, and for the search cache the finished
searches still waiting to go out. A search shows only a prefix of its keyed digest and the
site, never the query.

Release truth, title matches and subtitle facts are counted per kind: the records this
instance wrote that the node would send now, the ones it would keep back, what members sent
and how many went out, see insight.preview.
"""

import json
import math
from typing import Any, Dict, List, Optional

import asyncpg

from app.services.mesh import facts, insight, peers, privacy, publish, records, reports, searchcache, work

SAMPLE_SIZE = 5
HASH_PREFIX = 8

# Entries assumed per release bundle for the estimate of bundles still to send, until this
# instance wrote some to measure.
ESTIMATED_BUNDLE_ENTRIES = 250


def _entry(kind: str, infoHash: Optional[str], site: Optional[str]) -> Dict[str, Any]:
    return {"kind": kind, "hash": (infoHash or "")[:HASH_PREFIX] or None, "site": site}


async def sharePreview(conn: asyncpg.Connection, meshId: Optional[int] = None) -> Dict[str, Any]:
    settings = await reports.featureSettings(conn)
    overrides = await reports.kindOverrides(conn)
    policy = await privacy.sharingPolicy(conn)
    selfKey = settings.get("public_key")
    meshIds = [meshId] if meshId is not None else await publish._activeMeshes(conn, selfKey)
    kinds = list(reports.FEATURES)

    own = (
        await conn.fetch(
            """
            SELECT mesh_id, kind, payload FROM mesh_records
            WHERE author_key = $1 AND expires_at > (NOW() AT TIME ZONE 'UTC') AND kind = ANY($2::text[]) AND mesh_id = ANY($3::int[])
            ORDER BY created_at DESC
            """,
            selfKey,
            kinds,
            meshIds,
        )
        if selfKey and meshIds
        else []
    )
    perKind: Dict[str, Dict[str, Any]] = {
        kind: {"share": [], "kept": [], "shareSubjects": set(), "keptSubjects": set()} for kind in kinds
    }
    bodies = [json.loads(row["payload"]).get("body") or {} for row in own]
    releases = await privacy.outgoingReleases(conn, [body.get("info_hash") for body in bodies])
    for row, body in zip(own, bodies):
        infoHash, site = body.get("info_hash"), body.get("site")
        if infoHash:
            allowed = privacy.releaseSharesIn(releases, infoHash, policy, row["mesh_id"])
            site = releases[infoHash.lower()]["site"] if allowed else None
        else:
            allowed = privacy.indexerStatusShares(policy, site, row["mesh_id"])
        allowed = allowed and reports.shareSwitchIn(settings, overrides, row["kind"], row["mesh_id"])
        bucket = perKind[row["kind"]]
        subject = infoHash or site
        target, subjects = ("share", "shareSubjects") if allowed else ("kept", "keptSubjects")
        if subject not in bucket[subjects]:
            bucket[subjects].add(subject)
            if len(bucket[target]) < SAMPLE_SIZE:
                bucket[target].append(_entry(row["kind"], infoHash, site))

    logged = await conn.fetch(
        """
        SELECT kind, event, COUNT(*) AS n FROM mesh_activity
        WHERE event IN ('sent', 'kept_private') AND kind = ANY($1::text[])
          AND ($2::int IS NULL OR mesh_id = $2 OR mesh_id IS NULL)
        GROUP BY kind, event
        """,
        kinds,
        meshId,
    )
    counts = {(r["kind"], r["event"]): r["n"] for r in logged}

    kindEntries: List[Dict[str, Any]] = []
    for kind in kinds:
        bucket = perKind[kind]
        shareOn = any(reports.shareSwitchIn(settings, overrides, kind, m) for m in meshIds) if meshIds else False
        if meshId is None and not meshIds:
            shareOn = reports.shareSwitchAnywhere(settings, overrides, kind)
        kindEntries.append(
            {
                "kind": kind,
                "label": reports.kindLabel(kind),
                "share": shareOn,
                "global_share": bool(settings.get(reports.FEATURES[kind][0])),
                "would_share": len(bucket["shareSubjects"]),
                "kept_private": len(bucket["keptSubjects"]),
                "sample": bucket["share"],
                "kept_sample": bucket["kept"],
                "sent": counts.get((kind, "sent"), 0),
                "kept_private_logged": counts.get((kind, "kept_private"), 0),
            }
        )

    sites = await conn.fetch("""
        SELECT mesh_source AS site, COUNT(*) AS n FROM releases
        WHERE info_hash IS NOT NULL AND NOT private_torrent AND mesh_source IS NOT NULL AND mesh_origin_key IS NULL
        GROUP BY mesh_source ORDER BY COUNT(*) DESC
        """)
    bySite = [
        {"site": r["site"], "count": r["n"]} for r in sites if privacy.indexerSharesIn(policy, r["site"], meshId)
    ]
    sample = []
    if bySite:
        rows = await conn.fetch(
            """
            SELECT info_hash, mesh_source FROM releases
            WHERE info_hash IS NOT NULL AND NOT private_torrent AND mesh_source = ANY($1::text[])
            ORDER BY last_seen_at DESC NULLS LAST LIMIT $2
            """,
            [s["site"] for s in bySite],
            SAMPLE_SIZE,
        )
        sample = [_entry("release", r["info_hash"], r["mesh_source"]) for r in rows]

    return {
        "enabled": bool(settings.get("enabled")),
        "mesh_id": meshId,
        "meshes": len(meshIds),
        "kinds": kindEntries,
        "releases": {"count": sum(s["count"] for s in bySite), "by_site": bySite, "sample": sample},
        "release_facts": await _releaseFactsPreview(conn, settings, overrides, policy, selfKey, meshId, meshIds),
        "work": await _workPreview(conn, settings, overrides, policy, selfKey, meshId, meshIds),
        "downloads": await peers.preview(conn, settings, overrides, policy, selfKey, meshIds),
        "insight": await insight.preview(conn, settings, overrides, policy, selfKey, meshIds),
    }


_SHAREABLE_HASH_SQL = """
    EXISTS (
        SELECT 1 FROM releases rl
        WHERE rl.info_hash = f.info_hash AND rl.mesh_origin_key IS NULL AND NOT rl.private_torrent
          AND rl.mesh_source = ANY($3::text[])
    )
    AND NOT EXISTS (SELECT 1 FROM releases rp WHERE rp.info_hash = f.info_hash AND rp.private_torrent)
"""


async def _releaseFactsPreview(
    conn: asyncpg.Connection,
    settings: Dict[str, Any],
    overrides: Dict[int, Dict[str, bool]],
    policy: Dict[str, Any],
    selfKey: Optional[str],
    meshId: Optional[int],
    meshIds: List[int],
) -> Dict[str, Any]:
    """Bundles and entries for the release facts and the seeder refresh, summed over the meshes counted."""
    totals = {
        "bundles": 0,
        "entries": 0,
        "kept_bundles": 0,
        "kept_entries": 0,
        "pending": 0,
        "received": 0,
        "seeder_bundles": 0,
        "seeder_entries": 0,
    }
    sample: List[Dict[str, Any]] = []
    for mesh in meshIds if selfKey else []:
        sources = await privacy.shareableSources(conn, policy, mesh)
        row = await conn.fetchrow(
            f"""
            SELECT
                (SELECT COUNT(*) FROM mesh_records WHERE mesh_id = $1 AND author_key = $2
                   AND kind = 'release.bundle' AND expires_at > (NOW() AT TIME ZONE 'UTC')) AS bundles,
                (SELECT COUNT(*) FROM mesh_release_facts f WHERE f.mesh_id = $1 AND f.author_key = $2
                   AND f.expires_at > (NOW() AT TIME ZONE 'UTC')) AS entries,
                (SELECT COUNT(*) FROM mesh_release_facts f WHERE f.mesh_id = $1 AND f.author_key = $2
                   AND f.expires_at > (NOW() AT TIME ZONE 'UTC') AND NOT ({_SHAREABLE_HASH_SQL})) AS kept_entries,
                (SELECT COUNT(DISTINCT (f.record_created_at, f.record_seq)) FROM mesh_release_facts f
                   WHERE f.mesh_id = $1 AND f.author_key = $2 AND f.expires_at > (NOW() AT TIME ZONE 'UTC')
                     AND NOT ({_SHAREABLE_HASH_SQL})) AS kept_bundles,
                (SELECT COUNT(*) FROM mesh_release_facts f WHERE f.mesh_id = $1 AND f.author_key <> $2
                   AND f.expires_at > (NOW() AT TIME ZONE 'UTC')) AS received,
                (SELECT COUNT(*) FROM mesh_records WHERE mesh_id = $1 AND author_key = $2
                   AND kind = 'release.seeders' AND expires_at > (NOW() AT TIME ZONE 'UTC')) AS seeder_bundles,
                (SELECT COALESCE(SUM(jsonb_array_length(payload::jsonb -> 'body' -> 'entries')), 0)
                   FROM mesh_records WHERE mesh_id = $1 AND author_key = $2
                   AND kind = 'release.seeders' AND expires_at > (NOW() AT TIME ZONE 'UTC')) AS seeder_entries
            """,
            mesh,
            selfKey,
            sources,
        )
        for key in totals:
            if key != "pending":
                totals[key] += int(row[key] or 0)
        if reports.shareSwitchIn(settings, overrides, "release.bundle", mesh) and sources:
            totals["pending"] += await conn.fetchval(
                f"SELECT COUNT(*) FROM ({facts._UNPUBLISHED_SQL}) waiting",
                mesh,
                selfKey,
                sources,
                facts.FRESH_DAYS,
                facts.RENEW_BEFORE_DAYS,
            )
        if len(sample) < SAMPLE_SIZE:
            rows = await conn.fetch(
                f"""
                SELECT f.info_hash, f.site FROM mesh_release_facts f
                WHERE f.mesh_id = $1 AND f.author_key = $2 AND f.expires_at > (NOW() AT TIME ZONE 'UTC') AND {_SHAREABLE_HASH_SQL}
                ORDER BY f.record_created_at DESC LIMIT $4
                """,
                mesh,
                selfKey,
                sources,
                SAMPLE_SIZE - len(sample),
            )
            sample += [_entry("release.bundle", r["info_hash"], r["site"]) for r in rows]
    if not meshIds:
        # Before any mesh, what a first bootstrap would publish under the global choices.
        sharedSites = [s for s in await _allSources(conn) if privacy.indexerSharesIn(policy, s, None)]
        totals["pending"] = (
            await conn.fetchval(
                """
                SELECT COUNT(*) FROM releases r
                WHERE r.info_hash IS NOT NULL AND r.mesh_origin_key IS NULL AND NOT r.private_torrent
                  AND r.mesh_source = ANY($1::text[])
                  AND (
                      r.last_seen_at > (NOW() AT TIME ZONE 'UTC') - make_interval(days => $2)
                      OR (r.tracker_seeders > 0 AND r.tracker_seen_at > (NOW() AT TIME ZONE 'UTC') - make_interval(days => $2))
                  )
                """,
                sharedSites,
                facts.FRESH_DAYS,
            )
            if sharedSites
            else 0
        )
    perBundle = totals["entries"] / totals["bundles"] if totals["bundles"] else ESTIMATED_BUNDLE_ENTRIES
    perBundle = max(1.0, min(perBundle, float(records.BUNDLE_MAX_ENTRIES)))
    logged = await conn.fetch(
        """
        SELECT kind, COUNT(*) AS n FROM mesh_activity
        WHERE event = 'sent' AND kind = ANY($1::text[]) AND ($2::int IS NULL OR mesh_id = $2 OR mesh_id IS NULL)
        GROUP BY kind
        """,
        sorted(records.BUNDLE_KINDS),
        meshId,
    )
    sent = {r["kind"]: r["n"] for r in logged}

    def shareOn(kind: str) -> bool:
        if meshIds:
            return any(reports.shareSwitchIn(settings, overrides, kind, m) for m in meshIds)
        return reports.shareSwitchAnywhere(settings, overrides, kind)

    return {
        "share": shareOn("release.bundle"),
        "global_share": bool(settings.get(reports.RELEASE_FEATURES["release.bundle"][0])),
        "use": reports.featureOn(settings, "release.bundle", use=True),
        "bundles": totals["bundles"],
        "entries": totals["entries"],
        "kept_bundles": totals["kept_bundles"],
        "kept_entries": totals["kept_entries"],
        "pending": totals["pending"],
        "pending_bundles": math.ceil(totals["pending"] / perBundle) if totals["pending"] else 0,
        "received": totals["received"],
        "sent": sent.get("release.bundle", 0),
        "sample": sample,
        "seeders": {
            "share": shareOn("release.seeders"),
            "global_share": bool(settings.get(reports.RELEASE_FEATURES["release.seeders"][0])),
            "bundles": totals["seeder_bundles"],
            "entries": totals["seeder_entries"],
            "sent": sent.get("release.seeders", 0),
        },
    }


async def _allSources(conn: asyncpg.Connection) -> List[str]:
    rows = await conn.fetch(
        "SELECT DISTINCT mesh_source FROM releases WHERE mesh_source IS NOT NULL AND mesh_origin_key IS NULL"
    )
    return [r["mesh_source"] for r in rows]


async def _workPreview(
    conn: asyncpg.Connection,
    settings: Dict[str, Any],
    overrides: Dict[int, Dict[str, bool]],
    policy: Dict[str, Any],
    selfKey: Optional[str],
    meshId: Optional[int],
    meshIds: List[int],
) -> Dict[str, Any]:
    """The proactive split, the RSS split and the search cache, summed over the meshes counted."""
    context = await work.loadContext(conn)

    def shareOn(kind: str) -> bool:
        if meshIds:
            return any(reports.shareSwitchIn(settings, overrides, kind, m) for m in meshIds)
        return reports.shareSwitchAnywhere(settings, overrides, kind)

    feeds = sorted({f for m in meshIds for f in work.rssFeedsIn(context, m)})
    if not meshIds:
        feeds = [f for f, site in work.FEED_SITES.items() if privacy.indexerStatusShares(policy, site, None)]
    others = await conn.fetchrow(
        """
        SELECT COUNT(DISTINCT w.author_key) FILTER (
                   WHERE EXISTS (SELECT 1 FROM jsonb_each_text(w.proactive) c WHERE c.value::int > 0)
               ) AS proactive,
               COUNT(DISTINCT w.author_key) FILTER (WHERE cardinality(w.rss_feeds) > 0) AS rss
        FROM mesh_work_roles w
        JOIN mesh_members mm ON mm.mesh_id = w.mesh_id AND mm.public_key = w.author_key AND mm.revoked_at IS NULL
        WHERE w.mesh_id = ANY($1::int[]) AND w.author_key <> $2 AND w.expires_at > (NOW() AT TIME ZONE 'UTC')
        """,
        meshIds,
        selfKey or "",
    )
    own = (
        await conn.fetch(
            "SELECT mesh_id, kind, payload FROM mesh_records WHERE author_key = $1 AND expires_at > (NOW() AT TIME ZONE 'UTC') "
            "AND kind = ANY($2::text[]) AND mesh_id = ANY($3::int[]) ORDER BY created_at DESC",
            selfKey,
            sorted(records.WORK_KINDS),
            meshIds,
        )
        if selfKey and meshIds
        else []
    )
    counts = {kind: {"records": 0, "entries": 0, "kept": 0} for kind in records.WORK_KINDS}
    sample: List[Dict[str, Any]] = []
    for row in own:
        body = json.loads(row["payload"]).get("body") or {}
        bucket = counts[row["kind"]]
        allowed = work.ownRecordAllowed(policy, row["mesh_id"], row["kind"], body)
        if row["kind"] in reports.SWITCHES:
            allowed = allowed and reports.shareSwitchIn(settings, overrides, row["kind"], row["mesh_id"])
        bucket["records" if allowed else "kept"] += 1
        if row["kind"] == "search.cache":
            entries = body.get("entries") or []
            bucket["entries"] += len(entries) if allowed else 0
            if allowed:
                for entry in entries[: max(SAMPLE_SIZE - len(sample), 0)]:
                    sample.append(_entry("search.cache", entry.get("key"), entry.get("site")))
    sharedSites = {site for site in records.SEARCH_SITES if privacy.indexerStatusShares(policy, site, meshId)}
    pending = 0
    if shareOn("search.cache") and sharedSites:
        pending = await conn.fetchval(
            "SELECT COUNT(*) FROM search_log WHERE published_at IS NULL AND site = ANY($1::text[]) "
            "AND searched_at > (NOW() AT TIME ZONE 'UTC') - make_interval(hours => $2)",
            sorted(sharedSites),
            searchcache.PUBLISH_MAX_AGE_HOURS,
        )
    received = await conn.fetchval(
        "SELECT COUNT(*) FROM mesh_search_facts WHERE mesh_id = ANY($1::int[]) AND author_key <> $2 "
        "AND expires_at > (NOW() AT TIME ZONE 'UTC')",
        meshIds,
        selfKey or "",
    )
    logged = await conn.fetch(
        """
        SELECT kind, COUNT(*) AS n FROM mesh_activity
        WHERE event = 'sent' AND kind = ANY($1::text[]) AND ($2::int IS NULL OR mesh_id = $2 OR mesh_id IS NULL)
        GROUP BY kind
        """,
        sorted(records.WORK_KINDS),
        meshId,
    )
    sent = {r["kind"]: r["n"] for r in logged}
    return {
        "proactive": {
            "share": shareOn("proactive"),
            "global_share": bool(settings.get("proactive_split")),
            "titles": sum(context.proactive.values()),
            "members": int(others["proactive"] or 0),
            "records": counts["mesh.work"]["records"],
            "sent": sent.get("mesh.work", 0),
        },
        "rss": {
            "share": shareOn("rss.poll"),
            "global_share": bool(settings.get("rss_split")),
            "feeds": feeds,
            "members": int(others["rss"] or 0),
            "records": counts["rss.poll"]["records"],
            "kept": counts["rss.poll"]["kept"],
        },
        "search": {
            "share": shareOn("search.cache"),
            "global_share": bool(settings.get("share_search_cache")),
            "use": reports.featureOn(settings, "search.cache", use=True),
            "records": counts["search.cache"]["records"],
            "entries": counts["search.cache"]["entries"],
            "kept": counts["search.cache"]["kept"],
            "pending": int(pending or 0),
            "received": int(received or 0),
            "sent": sent.get("search.cache", 0),
            "sample": sample,
        },
    }
