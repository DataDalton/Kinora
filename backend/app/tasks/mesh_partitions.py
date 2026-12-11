"""
Mesh expiry partitions upkeep.

Runs one pass of app.services.mesh.partitions every hour, whether the mesh is on or off, so the
weekly partitions of mesh_records and mesh_global_records are always created ahead, the weeks
that passed are dropped and expired rows leave the storage counters. The mesh node runs the
same pass from its cleanup, and a session advisory lock per table keeps two passes from working
on one table at once. The pass runs on its own direct connection to PostgreSQL. PgBouncer in
transaction mode can send the lock and the unlock to different server connections, which would
leave the lock held and make every later pass skip the table.
"""

from app.db.connection import connectDirect
from app.tasks.celery_app import celery_app, runAsync
from app.tasks.jobs import runRecorded


@celery_app.task(name="app.tasks.mesh_partitions.keep_mesh_partitions")
def keep_mesh_partitions():
    """Keep the expiry partitions of the mesh record tables."""
    return runAsync(runRecorded("mesh_partitions", _run()))


# Seconds one upkeep statement may run before PostgreSQL ends it.
STATEMENT_TIMEOUT_SECONDS = 300


async def _run():
    from app.services.mesh import partitions

    conn = await connectDirect("kinora-mesh-partitions", STATEMENT_TIMEOUT_SECONDS)
    try:
        kept = await partitions.keepAll(conn)
    finally:
        await conn.close()
    return {"tables": kept}
