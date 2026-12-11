"""
Worker pool autoscaler that grows only for tasks that wait.

The periodic monitors are sent together, many at once every half minute, and each finishes
in milliseconds. Celery's own autoscaler adds a process for every message held, so each burst
grows the pool to its maximum, and since it shrinks only after no message arrived for its
keepalive, the next burst comes first and the pool never shrinks. Every idle process holds a
full copy of the application.

Here a process is added only for a task that has waited GROW_AFTER_SECONDS without a free
process, so a burst the running processes clear at once adds none, while long tasks that keep
the pool busy still grow it. The pool shrinks once it has not been full for SHRINK_AFTER_SECONDS.
"""

from time import monotonic
from typing import Dict, Optional

from celery.worker import state
from celery.worker.autoscale import Autoscaler

# How often the worker's event loop asks for a scaling decision.
CHECK_SECONDS = 1.0
# How long a task waits for a free process before one is added for it.
GROW_AFTER_SECONDS = 1.0
# How long the pool stays below full before idle processes are removed.
SHRINK_AFTER_SECONDS = 60.0


class WaitingWorkAutoscaler(Autoscaler):
    def __init__(self, *args, **kwargs):
        # The event loop calls maybe_scale every keepalive seconds, so keepalive sets the check
        # interval here. Shrinking has its own delay below.
        kwargs["keepalive"] = CHECK_SECONDS
        super().__init__(*args, **kwargs)
        self._waitingSince: Dict[str, float] = {}
        self._lastFull: Optional[float] = None

    @property
    def qty(self) -> int:
        """Processes the current work needs. Running tasks, plus tasks that have waited too long."""
        now = monotonic()
        running = len(state.active_requests)
        waiting: Dict[str, float] = {}
        for request in list(state.reserved_requests):
            if request.time_start is None:
                waiting[request.id] = self._waitingSince.get(request.id, now)
        self._waitingSince = waiting
        late = sum(1 for since in waiting.values() if now - since >= GROW_AFTER_SECONDS)
        needed = running + late
        if needed >= self.processes:
            self._lastFull = now
        return needed

    def scale_down(self, n: int) -> None:
        last = max(self._last_scale_up or 0.0, self._lastFull or 0.0)
        if monotonic() - last > SHRINK_AFTER_SECONDS:
            self._shrink(n)
