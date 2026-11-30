"""
Network coordinates kept for the latency estimates and the health view's latency map.

The mesh node holds one Vivaldi coordinate for this instance, see vivaldi, and moves it with
every round trip it measures to a node whose coordinate it knows:
- in invite meshes each member publishes its coordinate in a node.coord record, and the ping
  time of each link moves this node's coordinate toward that member's
- in the global mesh coordinates travel inside the global messages, see globalnet

mesh_coordinates keeps one row per key and source:
- self is this instance's own coordinate, kept so a restart does not start from nothing
- member is a member's coordinate from its newest node.coord record
- global is a global node this instance is connected to, with the measured round trip

A record carries integers only, hundredths of a millisecond for the parts and thousandths for
the error, so its canonical form is exact.
"""

import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

import asyncpg

from app.services.mesh import records
from app.services.mesh.records import Record, RecordError
from app.services.mesh.vivaldi import ERROR_MAX, Coordinate, estimate

# A node.coord record is republished once the coordinate moved this many milliseconds, but
# never sooner than COORD_MIN_GAP_SECONDS after the last one, and at least every
# COORD_RENEW_SECONDS so it does not expire.
COORD_MOVE_MS = 5.0
COORD_MIN_GAP_SECONDS = 1800
COORD_RENEW_SECONDS = 6 * 3600

# Global nodes kept for the latency map.
GLOBAL_MAP_MAX = 64


def toRecordBody(coordinate: Coordinate) -> Dict[str, int]:
    def part(value: float) -> int:
        return max(-records.COORD_MAX, min(records.COORD_MAX, int(round(value * 100))))

    return {
        "x": part(coordinate.vec[0]),
        "y": part(coordinate.vec[1]),
        "h": max(0, part(coordinate.height)),
        "e": max(0, min(records.COORD_ERROR_MAX, int(round(coordinate.error * 1000)))),
    }


def fromRecordBody(body: Dict[str, Any]) -> Coordinate:
    return Coordinate([body["x"] / 100, body["y"] / 100], body["h"] / 100, min(ERROR_MAX, body["e"] / 1000))


def fromRow(row: Any) -> Coordinate:
    return Coordinate([row["x"], row["y"]], row["height"], row["error"])


async def applyRecord(conn: asyncpg.Connection, record: Record) -> None:
    """Keep a member's newest coordinate, inside the transaction that stored its record."""
    coordinate = fromRecordBody(record.body)
    await conn.execute(
        """
        INSERT INTO mesh_coordinates (public_key, source, x, y, height, error, record_seq, updated_at)
        VALUES ($1, 'member', $2, $3, $4, $5, $6, (NOW() AT TIME ZONE 'UTC'))
        ON CONFLICT (public_key, source) DO UPDATE SET
            x = EXCLUDED.x, y = EXCLUDED.y, height = EXCLUDED.height, error = EXCLUDED.error,
            record_seq = EXCLUDED.record_seq, updated_at = (NOW() AT TIME ZONE 'UTC')
        WHERE mesh_coordinates.record_seq IS NULL OR mesh_coordinates.record_seq < EXCLUDED.record_seq
        """,
        record.author,
        coordinate.vec[0],
        coordinate.vec[1],
        coordinate.height,
        coordinate.error,
        record.seq,
    )


async def removeAuthor(conn: asyncpg.Connection, meshId: int, authorKey: str) -> None:
    """Drop a member's coordinate once no other mesh this instance serves still has it as a member."""
    await conn.execute(
        """
        DELETE FROM mesh_coordinates c WHERE c.public_key = $2 AND c.source = 'member'
          AND NOT EXISTS (
              SELECT 1 FROM mesh_members mm
              WHERE mm.public_key = $2 AND mm.mesh_id <> $1 AND mm.revoked_at IS NULL AND mm.forgotten_at IS NULL
          )
        """,
        meshId,
        authorKey,
    )


async def loadOwn(conn: asyncpg.Connection, key: str) -> Optional[Coordinate]:
    row = await conn.fetchrow(
        "SELECT x, y, height, error FROM mesh_coordinates WHERE public_key = $1 AND source = 'self'", key
    )
    return fromRow(row) if row else None


async def saveOwn(conn: asyncpg.Connection, key: str, coordinate: Coordinate) -> None:
    await conn.execute("DELETE FROM mesh_coordinates WHERE source = 'self' AND public_key <> $1", key)
    await conn.execute(
        """
        INSERT INTO mesh_coordinates (public_key, source, x, y, height, error, updated_at)
        VALUES ($1, 'self', $2, $3, $4, $5, (NOW() AT TIME ZONE 'UTC'))
        ON CONFLICT (public_key, source) DO UPDATE SET
            x = EXCLUDED.x, y = EXCLUDED.y, height = EXCLUDED.height, error = EXCLUDED.error, updated_at = (NOW() AT TIME ZONE 'UTC')
        """,
        key,
        coordinate.vec[0],
        coordinate.vec[1],
        coordinate.height,
        coordinate.error,
    )


async def memberCoordinates(conn: asyncpg.Connection, keys: Iterable[str]) -> Dict[str, Coordinate]:
    wanted = sorted(set(keys))
    if not wanted:
        return {}
    rows = await conn.fetch(
        "SELECT public_key, x, y, height, error FROM mesh_coordinates WHERE source = 'member' "
        "AND public_key = ANY($1::text[])",
        wanted,
    )
    return {r["public_key"]: fromRow(r) for r in rows}


async def saveGlobal(conn: asyncpg.Connection, entries: List[Tuple[str, Coordinate, Optional[float]]]) -> None:
    """Keep the coordinates of the global nodes connected now, in place of the previous list."""
    entries = entries[:GLOBAL_MAP_MAX]
    async with conn.transaction():
        await conn.execute("DELETE FROM mesh_coordinates WHERE source = 'global'")
        if entries:
            await conn.execute(
                """
                INSERT INTO mesh_coordinates (public_key, source, x, y, height, error, rtt_ms, updated_at)
                SELECT k, 'global', x, y, h, e, r, (NOW() AT TIME ZONE 'UTC')
                FROM unnest($1::text[], $2::float8[], $3::float8[], $4::float8[], $5::float8[], $6::float8[])
                     AS t(k, x, y, h, e, r)
                ON CONFLICT DO NOTHING
                """,
                [e[0] for e in entries],
                [e[1].vec[0] for e in entries],
                [e[1].vec[1] for e in entries],
                [e[1].height for e in entries],
                [e[1].error for e in entries],
                [e[2] for e in entries],
            )


async def clearGlobal(conn: asyncpg.Connection) -> None:
    await conn.execute("DELETE FROM mesh_coordinates WHERE source = 'global'")


def shouldPublish(
    coordinate: Coordinate, last: Optional[Coordinate], lastAt: Optional[float], now: Optional[float] = None
) -> bool:
    """Whether a node.coord record is due, by how far the coordinate moved and when the last one went out."""
    now = time.time() if now is None else now
    if lastAt is not None and now - lastAt < COORD_MIN_GAP_SECONDS:
        return False
    if last is None or lastAt is None:
        return True
    moved = estimate(Coordinate(list(coordinate.vec), 0.0, 0.0), Coordinate(list(last.vec), 0.0, 0.0))
    moved += abs(coordinate.height - last.height)
    return moved >= COORD_MOVE_MS or now - lastAt >= COORD_RENEW_SECONDS


async def publishOwn(conn: asyncpg.Connection, identity: Any, coordinate: Coordinate, meshIds: List[int]) -> int:
    """Write this instance's coordinate in each invite mesh given. Returns the meshes written."""
    from app.services.mesh import membership

    body = toRecordBody(coordinate)
    written = 0
    for meshId in meshIds:
        try:
            async with conn.transaction():
                await membership.writeRecord(conn, identity, meshId, "node.coord", body)
            written += 1
        except RecordError:
            continue
    return written


def view(row: Optional[Any]) -> Optional[Dict[str, float]]:
    """A coordinate as the health view sends it."""
    if row is None:
        return None
    coordinate = row if isinstance(row, Coordinate) else fromRow(row)
    return {
        "x": round(coordinate.vec[0], 2),
        "y": round(coordinate.vec[1], 2),
        "height": round(coordinate.height, 2),
        "error": round(coordinate.error, 3),
    }
