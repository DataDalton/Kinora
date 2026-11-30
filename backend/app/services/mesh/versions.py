"""
Protocol major versions seen on other members' hellos.

Members on different majors do not talk at all, see protocol. When a hello fails over the major,
the member's major is kept in mesh_members.peer_major, so the mesh page can say how many members
need to update Kinora to keep syncing. Both directions count:
- a member refused this node's hello and named its own major in the error, see
  protocol.refusedMajor. The member is the one this node dialled
- this node refused a member's hello of another major. The hello names no key, so the member is
  the one whose published address the connection came from, when exactly one member of that
  mesh has it

The mark is cleared once the member connects on this node's major.
"""

import asyncpg


async def recordPeerMajor(conn: asyncpg.Connection, meshId: int, publicKey: str, major: int) -> None:
    """Note the major version a member's refused hello named."""
    await conn.execute(
        "UPDATE mesh_members SET peer_major = $3, peer_major_at = (NOW() AT TIME ZONE 'UTC') "
        "WHERE mesh_id = $1 AND public_key = $2 AND revoked_at IS NULL",
        meshId,
        publicKey,
        major,
    )


async def recordPeerMajorAt(conn: asyncpg.Connection, meshId: int, host: str, selfKey: str, major: int) -> None:
    """Note the major of a refused inbound hello for the one member of the mesh published at host."""
    keys = await conn.fetch(
        "SELECT public_key FROM mesh_members WHERE mesh_id = $1 AND host = $2 AND revoked_at IS NULL "
        "AND public_key <> $3 LIMIT 2",
        meshId,
        host,
        selfKey,
    )
    if len(keys) == 1:
        await recordPeerMajor(conn, meshId, keys[0]["public_key"], major)


async def clearPeerMajor(conn: asyncpg.Connection, meshId: int, publicKey: str) -> None:
    """Forget the other major of a member that just connected on this node's major."""
    await conn.execute(
        "UPDATE mesh_members SET peer_major = NULL, peer_major_at = NULL "
        "WHERE mesh_id = $1 AND public_key = $2 AND peer_major IS NOT NULL",
        meshId,
        publicKey,
    )


async def membersNeedingUpdate(conn: asyncpg.Connection, meshId: int) -> int:
    """Members of the mesh whose last refused hello named another major version."""
    return await conn.fetchval(
        "SELECT COUNT(*) FROM mesh_members WHERE mesh_id = $1 AND revoked_at IS NULL AND peer_major IS NOT NULL",
        meshId,
    )
