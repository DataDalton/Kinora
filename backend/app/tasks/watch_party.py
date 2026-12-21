"""
Ends watch parties by the rules in app.services.watch_party.activity and parties whose host
can no longer host, see app.services.watch_party.control.sweep. Ending a party removes its
guests' sessions and tells everyone.
"""

from app.tasks.celery_app import celery_app, runAsync
from app.tasks.jobs import runRecorded


@celery_app.task(name="app.tasks.watch_party.sweep_watch_parties")
def sweep_watch_parties():
    """End parties that finished, emptied, went idle, lost their host, or whose host lost access."""
    return runAsync(runRecorded("watch_party_sweep", _run()))


async def _run():
    from app.db import get_pool
    from app.services.watch_party.control import sweep

    # The pool, so the permission checks the sweep makes never wait behind a held connection.
    return await sweep(await get_pool())
