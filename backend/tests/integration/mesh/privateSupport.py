"""Helpers shared by the private mesh integration tests."""

import contextlib

from app.services.mesh import membership, records


async def isRefused(coroutine) -> bool:
    """True when the awaited call raises one of the mesh refusal errors."""
    try:
        await coroutine
    except records.RecordError, membership.MeshError, ValueError:
        return True
    return False


async def meshWithAddress(conn, owner, name="Test mesh", host="5.6.7.8", port=5078):
    """A mesh owned by owner with the owner's address record stored. Returns the mesh id and its uid."""
    meshId = await membership.createMesh(conn, owner, name)
    uid = await conn.fetchval("SELECT mesh_uid FROM meshes WHERE id = $1", meshId)
    await membership.storeRecord(
        conn, meshId, records.build(uid, "address", owner.publicKey, {"host": host, "port": port}, owner.sign)
    )
    return meshId, uid


class FakePool:
    """Hands out one test connection, so code that acquires from a pool sees the open transaction."""

    def __init__(self, conn):
        self.conn = conn

    @contextlib.asynccontextmanager
    async def acquire(self):
        yield self.conn


def usePool(monkeypatch, conn, *modules):
    """Make app.db.get_pool, and get_pool imported into each module given, return a FakePool over conn."""
    import app.db

    async def fakeGetPool():
        return FakePool(conn)

    monkeypatch.setattr(app.db, "get_pool", fakeGetPool)
    for module in modules:
        monkeypatch.setattr(module, "get_pool", fakeGetPool)
