"""
Mesh peer intros and download speed.

Runs one pass of app.services.mesh.peers each minute. A pass publishes the qBittorrent address,
the have list and the serving choice where they are shared, measures the members' download
speed and the fairness balance from qBittorrent's peer lists, asks members who has a download,
adds members that have a downloading torrent as its peers, raises upload slots for members
downloading from this instance, runs seed help, and shares the speed of finished downloads.
While the mesh is off it only puts back raised upload values and pauses and guards the
torrents seed help started, reading only those torrents from qBittorrent, see
serve.windDownOff. A cache lock with a random token keeps two passes from running at once,
lives as long as the task's time limit, and is deleted only by the pass that holds it.
"""

from app.tasks.celery_app import MESH_TASK_TIME_LIMIT, acquirePassLock, celery_app, releasePassLock, runAsync
from app.tasks.jobs import runRecorded

LOCK_KEY = "lock:mesh_peers"
LOCK_SECONDS = MESH_TASK_TIME_LIMIT


@celery_app.task(name="app.tasks.mesh_peers.run_mesh_peers")
def run_mesh_peers():
    """Add mesh members as peers to downloads and keep their speeds."""
    return runAsync(runRecorded("mesh_peers", _run()))


async def _run():
    from app.core.cache import getCacheClient
    from app.db import get_pool
    from app.services.download_clients.qbittorrent import get_qbittorrent_client
    from app.services.mesh import peers, reports, seedhelp, serve

    pool = await get_pool()
    async with pool.acquire() as conn:
        meshOn = bool((await reports.featureSettings(conn)).get("enabled"))
        if not meshOn:
            # Raised upload values are put back and re-added torrents paused even while the mesh is off.
            if not await serve.hasRaises(conn) and not await seedhelp.hasRows(conn):
                return {"status": "off"}
    client = await get_qbittorrent_client()
    if client is None:
        return {"status": "skipped", "reason": "qBittorrent not configured"}

    cache = None
    token = None
    try:
        cache = await getCacheClient()
    except Exception:
        cache = None
    if cache is not None:
        try:
            token = await acquirePassLock(cache, LOCK_KEY, LOCK_SECONDS)
            if token is None:
                return {"status": "skipped", "reason": "another pass is running"}
        except Exception:
            cache = None
    try:
        async with pool.acquire() as conn:
            settings = await reports.featureSettings(conn)
            if not settings.get("enabled"):
                return await serve.windDownOff(conn, client, settings, {})
            return await peers.runOnce(conn, client)
    finally:
        if cache is not None and token is not None:
            try:
                await releasePassLock(cache, LOCK_KEY, token)
            except Exception:
                pass
