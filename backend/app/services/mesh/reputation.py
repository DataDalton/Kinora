"""
Uploader and release group reputation computed from what invite mesh members reported.

Nothing is published for it. This instance reads what other members already sent:
- release.confirm. An import is good, wrong content or files validation forbids are bad.
- release.truth. A title whose resolution matched the files is good, one that did not is bad.
- malware. A report is bad, and one this instance's own check of the file list confirmed
  marks the uploader bad on its own.

Each torrent is tied to the uploader and release group this instance's own index saw for
it, and only on the public built-in sites, so a custom indexer or a private tracker never
takes part and a member cannot name an uploader for a torrent. A torrent with any bad report
counts as bad, one with only good reports as good.

An uploader or group is rated once at least MIN_MEMBERS distinct members reported on its
torrents:
- bad, with a confirmed malware report, or with at least BAD_MIN torrents reported bad
- good, with at least GOOD_MIN good torrents and none bad

The rating only suggests. Manual search and the mesh settings show it, and a good uploader
on a site the Trusted uploaders list covers gets a button to add it there. Nothing is ever
added to that list automatically, and the rating never changes how a release is scored.
Members of a mesh whose own choice for reputation is off are left out.
"""

from typing import Any, Dict, Iterable, List, Optional, Tuple

import asyncpg

from app.services.indexers.names import BUILTIN_INDEXERS
from app.services.mesh import insight, reports, usecache

# Built-in sites whose listings name an uploader, and the built-in sites a release group may
# come from. Custom indexers and private trackers never take part.
UPLOADER_SITES = ("1337x", "ext.to", "Nyaa")
GROUP_SITES = BUILTIN_INDEXERS
# Sites whose uploader names the Trusted uploaders list holds, by the column holding them.
TRUSTED_COLUMNS = {"1337x": "leetx_name", "ext.to": "ext_name"}

MIN_MEMBERS = insight.MIN_MEMBERS
GOOD_MIN = 3
BAD_MIN = 2

# Tables whose changes make a kept rating list stale, see usecache. releases and mesh_members
# change all the time for other reasons, so usecache.MAX_SECONDS covers them.
CACHE_TABLES = (
    "mesh_release_confirmations",
    "mesh_release_truth",
    "mesh_malware_reports",
    "mesh_malware_checks",
    "meshes",
    "mesh_join_requests",
    "custom_indexers",
    "trusted_uploaders",
)

# Each signal a received row gives a torrent, per member.
_SIGNALS_SQL = f"""
    SELECT r.info_hash, r.author_key,
           CASE WHEN r.outcome = 'imported' THEN 'good' ELSE 'bad' END AS signal
    FROM mesh_release_confirmations r {insight.ACTIVE_JOIN}
    WHERE r.mesh_id = ANY($1::int[]) AND {insight.ACTIVE_WHERE}
      AND (r.outcome IN ('imported', 'wrong') OR r.reason = 'forbidden')
    UNION ALL
    SELECT r.info_hash, r.author_key, CASE WHEN r.matched THEN 'good' ELSE 'bad' END
    FROM mesh_release_truth r {insight.ACTIVE_JOIN}
    WHERE r.mesh_id = ANY($1::int[]) AND {insight.ACTIVE_WHERE} AND r.matched IS NOT NULL
    UNION ALL
    SELECT r.info_hash, r.author_key,
           CASE WHEN c.state = 'confirmed' THEN 'severe' ELSE 'bad' END
    FROM mesh_malware_reports r {insight.ACTIVE_JOIN}
    LEFT JOIN mesh_malware_checks c ON c.info_hash = r.info_hash
    WHERE r.mesh_id = ANY($1::int[]) AND {insight.ACTIVE_WHERE}
"""


def _level(entry: Dict[str, Any]) -> Optional[str]:
    if len(entry["members"]) < MIN_MEMBERS:
        return None
    if entry["severe"] or entry["bad"] >= BAD_MIN:
        return "bad"
    if entry["good"] >= GOOD_MIN and entry["bad"] == 0:
        return "good"
    return None


async def compute(conn: asyncpg.Connection) -> List[Dict[str, Any]]:
    """Every uploader and release group with a rating, good ones first. Empty while the feature is off."""
    meshIds = await reports.useChoiceMeshes(conn, "reputation")
    if not meshIds:
        return []
    found = await usecache.cached(conn, ("reputation", tuple(meshIds)), CACHE_TABLES, lambda: _compute(conn, meshIds))
    return [dict(e) for e in found]


async def _compute(conn: asyncpg.Connection, meshIds: List[int]) -> List[Dict[str, Any]]:
    selfKey = await conn.fetchval("SELECT public_key FROM mesh_settings WHERE id = 1")
    signals = await conn.fetch(_SIGNALS_SQL, meshIds, selfKey)
    if not signals:
        return []
    perHash: Dict[str, Dict[str, Any]] = {}
    for row in signals:
        entry = perHash.setdefault(row["info_hash"], {"good": False, "bad": False, "severe": False, "members": set()})
        entry[row["signal"]] = True
        if row["signal"] == "severe":
            entry["bad"] = True
        entry["members"].add(row["author_key"])
    listings = await conn.fetch(
        """
        SELECT r.info_hash, r.indexer, r.uploader, r.release_group FROM releases r
        WHERE r.info_hash = ANY($1::text[]) AND r.mesh_origin_key IS NULL AND NOT r.private_torrent
          AND r.indexer = ANY($2::text[]) AND r.indexer NOT IN (SELECT name FROM custom_indexers)
          AND NOT EXISTS (SELECT 1 FROM releases p WHERE p.info_hash = r.info_hash AND p.private_torrent)
        """,
        sorted(perHash),
        sorted(set(UPLOADER_SITES) | set(GROUP_SITES)),
    )
    subjects: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for row in listings:
        signal = perHash[row["info_hash"]]
        keys = []
        uploader = (row["uploader"] or "").strip()
        if uploader and row["indexer"] in UPLOADER_SITES:
            keys.append(("uploader", row["indexer"], uploader))
        group = (row["release_group"] or "").strip()
        if group and row["indexer"] in GROUP_SITES:
            keys.append(("group", "", group.lower()))
        for key in keys:
            entry = subjects.setdefault(
                key,
                {"name": group if key[0] == "group" else uploader, "hashes": {}, "members": set()},
            )
            entry["hashes"][row["info_hash"]] = signal
    trusted = await _trustedNames(conn)
    result = []
    for (kind, site, _key), entry in subjects.items():
        hashes = entry["hashes"].values()
        summary = {
            "good": sum(1 for s in hashes if s["good"] and not s["bad"]),
            "bad": sum(1 for s in hashes if s["bad"]),
            "severe": any(s["severe"] for s in hashes),
            "members": set().union(*(s["members"] for s in hashes)),
        }
        level = _level(summary)
        if level is None:
            continue
        isTrusted = kind == "uploader" and entry["name"] in trusted.get(site, set())
        result.append(
            {
                "kind": kind,
                "name": entry["name"],
                "site": site or None,
                "level": level,
                "good": summary["good"],
                "bad": summary["bad"],
                "malware_confirmed": summary["severe"],
                "members": len(summary["members"]),
                "trusted": isTrusted,
                "can_add": kind == "uploader" and level == "good" and site in TRUSTED_COLUMNS and not isTrusted,
            }
        )
    result.sort(key=lambda e: (e["level"] != "good", -e["members"], e["kind"], e["name"].lower()))
    return result


async def _trustedNames(conn: asyncpg.Connection) -> Dict[str, set]:
    rows = await conn.fetch("SELECT ext_name, leetx_name FROM trusted_uploaders")
    return {site: {r[column] for r in rows if r[column]} for site, column in TRUSTED_COLUMNS.items()}


def index(entries: Iterable[Dict[str, Any]]) -> Dict[Tuple[str, str, str], Dict[str, Any]]:
    """The ratings by kind, site and name, for looking up search results."""
    return {(e["kind"], e["site"] or "", e["name"].lower() if e["kind"] == "group" else e["name"]): e for e in entries}


def forRelease(
    found: Dict[Tuple[str, str, str], Dict[str, Any]],
    site: Optional[str],
    uploader: Optional[str],
    group: Optional[str],
) -> Optional[Dict[str, Any]]:
    """The uploader and release group ratings for one search result, or None when neither is rated."""
    uploaderEntry = found.get(("uploader", site or "", (uploader or "").strip())) if uploader else None
    groupEntry = found.get(("group", "", (group or "").strip().lower())) if group else None
    if not uploaderEntry and not groupEntry:
        return None
    return {"uploader": uploaderEntry, "group": groupEntry}
