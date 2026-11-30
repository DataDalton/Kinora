"""
Mesh expiry partitions upkeep.

Runs one pass of app.services.mesh.partitions every hour, whether the mesh is on or off, so the
weekly partitions of mesh_records and mesh_global_records are always created ahead, the weeks
that passed are dropped and expired rows leave the storage counters. The mesh node runs the
same pass from its cleanup, and a session advisory lock per table keeps two passes from working
on one table at once.
"""

from app.tasks.celery_app import celery_app, runAsync
from app.tasks.jobs import runRecorded


@celery_app.task(name="app.tasks.mesh_partitions.keep_mesh_partitions")
def keep_mesh_partitions():
    """Keep the expiry partitions of the mesh record tables."""
    return runAsync(runRecorded("mesh_partitions", _run()))


async def _run():
    from app.db import get_pool
    from app.services.mesh import partitions

    pool = await get_pool()
    async with pool.acquire() as conn:
        kept = await partitions.keepAll(conn)
    return {"tables": kept}
