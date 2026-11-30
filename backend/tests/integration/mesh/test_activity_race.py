"""The mesh activity log while the mesh it names is deleted at the same moment."""

import asyncio
import secrets

from app.services.mesh import membership


async def _newMesh(pool) -> int:
    async with pool.acquire() as conn:
        return await conn.fetchval(
            "INSERT INTO meshes (mesh_uid, name, owner_key) VALUES ($1, 'Race mesh', $2) RETURNING id",
            secrets.token_hex(16),
            secrets.token_hex(32),
        )


async def _cleanup(pool, detail: str) -> None:
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM mesh_activity WHERE detail = $1", detail)


async def test_a_row_written_during_a_delete_waits_and_keeps_no_mesh(pool):
    meshId = await _newMesh(pool)
    detail = f"race check {secrets.token_hex(4)}"
    try:
        async with pool.acquire() as deleter, pool.acquire() as writer:
            transaction = deleter.transaction()
            await transaction.start()
            await deleter.execute("DELETE FROM meshes WHERE id = $1", meshId)
            # The write waits on the row lock the uncommitted delete holds.
            write = asyncio.create_task(membership.logActivity(writer, meshId, "rejected", detail))
            await asyncio.sleep(0.3)
            assert not write.done()
            await transaction.commit()
            await asyncio.wait_for(write, timeout=10)
            row = await writer.fetchrow("SELECT mesh_id FROM mesh_activity WHERE detail = $1", detail)
            assert row is not None and row["mesh_id"] is None
    finally:
        await _cleanup(pool, detail)


async def test_a_row_written_before_a_delete_keeps_its_mesh_until_the_delete(pool):
    meshId = await _newMesh(pool)
    detail = f"race check {secrets.token_hex(4)}"
    try:
        async with pool.acquire() as writer, pool.acquire() as deleter:
            transaction = writer.transaction()
            await transaction.start()
            await membership.logActivity(writer, meshId, "rejected", detail)
            # The delete waits for the writer, whose key share lock keeps the mesh in place.
            delete = asyncio.create_task(deleter.execute("DELETE FROM meshes WHERE id = $1", meshId))
            await asyncio.sleep(0.3)
            assert not delete.done()
            await transaction.commit()
            await asyncio.wait_for(delete, timeout=10)
            row = await deleter.fetchrow("SELECT mesh_id FROM mesh_activity WHERE detail = $1", detail)
            assert row is not None and row["mesh_id"] is None
    finally:
        await _cleanup(pool, detail)


async def test_a_row_for_a_deleted_mesh_is_written_without_a_mesh(pool):
    meshId = await _newMesh(pool)
    detail = f"race check {secrets.token_hex(4)}"
    try:
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM meshes WHERE id = $1", meshId)
            await membership.logActivity(conn, meshId, "rejected", detail)
            assert await conn.fetchval("SELECT mesh_id FROM mesh_activity WHERE detail = $1", detail) is None
    finally:
        await _cleanup(pool, detail)


async def test_a_row_for_a_live_mesh_keeps_it(pool):
    meshId = await _newMesh(pool)
    detail = f"race check {secrets.token_hex(4)}"
    try:
        async with pool.acquire() as conn:
            await membership.logActivity(conn, meshId, "rejected", detail)
            assert await conn.fetchval("SELECT mesh_id FROM mesh_activity WHERE detail = $1", detail) == meshId
    finally:
        await _cleanup(pool, detail)
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM meshes WHERE id = $1", meshId)
