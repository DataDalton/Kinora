"""
The mesh health view, read only.

Everything here comes from what the mesh node and the peers task already keep, so the view
causes no network traffic:
- which members the node is connected to now, and the ping time of each link, from the
  keepalive pings, see node._writeLinks
- the ping, probe and download speeds measured per member, see peers
- what this instance uploaded to and downloaded from each member, see serve.balances
- the unexpired records held per kind, and how many of them this instance wrote
- the network coordinates of this instance, of members from their node.coord records and of
  the global nodes connected now, see coords, for the latency map

The records held per kind are counted over every stored record, so that count is kept for
RECORDS_CACHE_SECONDS, see usecache, and the rest is read on every request.

Latency is the measured ping time. The coordinates estimate the latency between any two nodes
without measuring every pair, and each member's estimate from this instance is shown beside
its measured ping time.
"""

from typing import Any, Dict, List, Optional

import asyncpg

from app.services.mesh import coords, serve, usecache
from app.services.mesh.vivaldi import estimate
from app.core.clock import utcNowNaive

# A link the node reported within this many seconds counts as connected now, a few of its
# link state writes, so a stopped node shows nobody connected.
LINK_FRESH_SECONDS = 120

# A member seen within this long counts as online, the same window the mesh list uses.
ONLINE_SECONDS = 300

# Seconds the records per kind are kept before they are counted again.
RECORDS_CACHE_SECONDS = 60.0


async def healthView(conn: asyncpg.Connection, selfKey: Optional[str]) -> Dict[str, Any]:
    """Members with their link, latency and fairness, the records per kind, and each mesh's member counts."""
    links = await conn.fetch(
        """
        SELECT l.mesh_id, l.public_key, l.rtt_ms, l.outbound, l.connected_at FROM mesh_link_state l
        WHERE l.updated_at > (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $1)
        """,
        float(LINK_FRESH_SECONDS),
    )
    members = await conn.fetch(
        """
        SELECT mm.public_key, mm.display_name, mm.last_seen_at, m.id AS mesh_id, m.name AS mesh_name
        FROM mesh_members mm JOIN meshes m ON m.id = mm.mesh_id AND m.is_enabled
        WHERE mm.revoked_at IS NULL AND mm.public_key IS DISTINCT FROM $1
          AND NOT EXISTS (SELECT 1 FROM mesh_join_requests j WHERE j.mesh_id = m.id)
        ORDER BY mm.public_key, m.name
        """,
        selfKey,
    )
    keys = sorted({r["public_key"] for r in members})
    speeds = {
        r["public_key"]: r
        for r in await conn.fetch(
            "SELECT public_key, ping_ms, ping_at, probe_bps, probe_at, down_bps FROM mesh_member_speed "
            "WHERE public_key = ANY($1::text[])",
            keys,
        )
    }
    balances = await serve.balances(conn, keys) if keys else {}
    holding = {
        r["author_key"]
        for r in await conn.fetch(
            "SELECT author_key FROM mesh_backup_holders WHERE holding AND expires_at > (NOW() AT TIME ZONE 'UTC') "
            "AND author_key = ANY($1::text[])",
            keys,
        )
    }
    memberCoords = await coords.memberCoordinates(conn, keys)
    selfCoord = await coords.loadOwn(conn, selfKey) if selfKey else None
    linkByKey: Dict[str, List[Any]] = {}
    for link in links:
        linkByKey.setdefault(link["public_key"], []).append(link)

    now = utcNowNaive()
    byKey: Dict[str, Dict[str, Any]] = {}
    for row in members:
        entry = byKey.get(row["public_key"])
        if entry is None:
            entry = byKey[row["public_key"]] = {
                "public_key": row["public_key"],
                "name": row["display_name"],
                "meshes": [],
                "last_seen_at": row["last_seen_at"],
            }
        entry["meshes"].append(row["mesh_name"])
        if row["last_seen_at"] and (entry["last_seen_at"] is None or row["last_seen_at"] > entry["last_seen_at"]):
            entry["last_seen_at"] = row["last_seen_at"]
        entry["name"] = entry["name"] or row["display_name"]

    result = []
    for key, entry in byKey.items():
        own = linkByKey.get(key, [])
        rtts = [link["rtt_ms"] for link in own if link["rtt_ms"] is not None]
        speed = speeds.get(key)
        coordinate = memberCoords.get(key)
        balance = balances.get(key) or {"uploaded": 0, "downloaded": 0}
        seen = entry["last_seen_at"]
        result.append(
            {
                **entry,
                "connected": bool(own),
                "online": bool(own) or bool(seen and (now - seen).total_seconds() < ONLINE_SECONDS),
                "links": len(own),
                "connected_since": min((link["connected_at"] for link in own), default=None),
                # The link's own ping time first, then the last one the peers task kept.
                "latency_ms": min(rtts) if rtts else (speed["ping_ms"] if speed else None),
                "latency_source": "link" if rtts else ("ping" if speed and speed["ping_ms"] is not None else None),
                "probe_bps": speed["probe_bps"] if speed else None,
                "down_bps": speed["down_bps"] if speed else None,
                "uploaded": int(balance.get("uploaded") or 0),
                "downloaded": int(balance.get("downloaded") or 0),
                "balance": serve.fairnessScore(balance),
                "holds_backups": key in holding,
                "coordinates": coords.view(coordinate),
                "estimated_ms": round(estimate(selfCoord, coordinate), 1) if selfCoord and coordinate else None,
            }
        )
    result.sort(key=lambda m: (not m["connected"], m["latency_ms"] is None, m["latency_ms"] or 0, m["public_key"]))

    async def countKinds() -> List[Dict[str, Any]]:
        rows = await conn.fetch(
            """
            SELECT kind, COUNT(*) AS records, COUNT(*) FILTER (WHERE author_key = $1) AS own,
                   COALESCE(SUM(octet_length(payload)), 0)::bigint AS bytes
            FROM mesh_records WHERE expires_at > (NOW() AT TIME ZONE 'UTC') GROUP BY kind ORDER BY COUNT(*) DESC, kind
            """,
            selfKey,
        )
        return [dict(r) for r in rows]

    kinds = await usecache.cached(conn, ("health.records", selfKey), (), countKinds, RECORDS_CACHE_SECONDS)
    meshes = await conn.fetch(
        """
        SELECT m.id, m.name, m.kind,
               COUNT(mm.id) FILTER (WHERE mm.revoked_at IS NULL AND mm.public_key IS DISTINCT FROM $1) AS members,
               (SELECT COUNT(*) FROM mesh_link_state l
                WHERE l.mesh_id = m.id AND l.updated_at > (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $2)) AS connected
        FROM meshes m LEFT JOIN mesh_members mm ON mm.mesh_id = m.id
        WHERE m.is_enabled GROUP BY m.id ORDER BY m.name
        """,
        selfKey,
        float(LINK_FRESH_SECONDS),
    )
    globalNodes = await conn.fetch(
        """
        SELECT public_key, x, y, height, error, rtt_ms FROM mesh_coordinates
        WHERE source = 'global' AND updated_at > (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $1) ORDER BY public_key
        """,
        float(LINK_FRESH_SECONDS),
    )
    return {
        "members": result,
        "records": [dict(r) for r in kinds],
        "meshes": [dict(r) for r in meshes],
        "fairness_days": serve.FAIRNESS_DAYS,
        "coordinates": {
            "self": coords.view(selfCoord),
            "global": [
                {
                    "public_key": r["public_key"],
                    **coords.view(r),
                    "rtt_ms": r["rtt_ms"],
                    "estimated_ms": round(estimate(selfCoord, coords.fromRow(r)), 1) if selfCoord else None,
                }
                for r in globalNodes
            ],
        },
    }
