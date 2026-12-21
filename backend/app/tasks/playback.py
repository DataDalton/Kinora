"""
Deletes that waited for playback, and the history of play sessions.

A delete or replacement of a file that is being played is recorded instead of run. This job
runs each recorded delete once nothing it covers is played anymore.
The history job closes the playback history rows of sessions whose record expired or was
revoked, see app.services.playback.history.
"""

from app.tasks.celery_app import celery_app, runAsync
from app.tasks.jobs import runRecorded


@celery_app.task(name="app.tasks.playback.sweep_pending_deletes")
def sweep_pending_deletes():
    """Remove the files whose delete waited for their playback to end."""
    return runAsync(runRecorded("playback_pending_deletes", _run()))


async def _run():
    from app.core.cache import getCacheClient
    from app.services.playback.active_streams import sweepPendingDeletes

    client = await getCacheClient()
    if client is None:
        return {"ran": 0, "waiting": 0, "removed": 0, "kept": 0}
    return await sweepPendingDeletes(client)


@celery_app.task(name="app.tasks.playback.close_playback_history")
def close_playback_history():
    """Close the history rows of play sessions that ended without a stop call."""
    return runAsync(runRecorded("playback_history_sweep", _closeHistory()))


async def _closeHistory():
    from app.core.cache import getCacheClient
    from app.db import get_pool
    from app.services.playback.history import closeFinished

    client = await getCacheClient()
    if client is None:
        return {"closed": 0, "positionsDropped": 0, "removed": 0}
    # The pool, so closing a session, which takes its own connection, never waits behind a held one.
    return await closeFinished(await get_pool(), client)
