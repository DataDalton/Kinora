"""
Background work in the stream service, the governor loop and the slots its workers take.

Every STATE_SECONDS the service evaluates the background work governor with its own CPU meter
and publishes the decision, see app.services.background.governor, so the passes and the
settings pages read a fresh one. The thumbnail and prepared copies workers each run RUNNERS
runners. A runner takes the next request of its queue only after it claimed a governor slot,
and the runners of one queue take requests under one lock, so two never take the same request.
Running ffmpeg is stopped with SIGSTOP while the decision has no slots.

Without a fresh decision, such as while the cache server is down, background work pauses
whenever this service converts video for a viewer.
"""

import asyncio
import logging
import time
from typing import Dict, Optional

from app.services.background import governor

logger = logging.getLogger("kinora.stream")

STATE_SECONDS = 2.0
# Runners per queue, enough for the most slots the main server and a few pool workers give.
RUNNERS = governor.MAX_JOBS + 4


class BackgroundWork:
    def __init__(self, service):
        self.service = service
        self.meter = governor.CpuMeter()
        self.decision: Optional[governor.Decision] = None
        self._locks: Dict[str, asyncio.Lock] = {}

    def lock(self, queueKey: str) -> asyncio.Lock:
        if queueKey not in self._locks:
            self._locks[queueKey] = asyncio.Lock()
        return self._locks[queueKey]

    def _fresh(self) -> Optional[governor.Decision]:
        decision = self.decision
        if decision is None or time.time() - decision.at > governor.STATE_STALE_SECONDS:
            return None
        return decision

    @property
    def paused(self) -> bool:
        decision = self._fresh()
        if decision is None:
            return self.service.runningConversions() > 0
        return decision.paused

    @property
    def encoderRoom(self) -> bool:
        decision = self._fresh()
        return decision.encoderRoom if decision is not None else False

    @property
    def gpuYield(self) -> bool:
        decision = self._fresh()
        return decision.gpuYield if decision is not None else False

    async def claim(self, client, kind: str) -> Optional[str]:
        """A governor slot for one job, evaluating the governor first when its decision is old."""
        decision = self._fresh() or await self.evaluate()
        if decision is None or decision.paused:
            return None
        return await governor.claim(client, kind, decision.slots)

    async def evaluate(self) -> Optional[governor.Decision]:
        client = await self.service.optionalClient()
        if client is None:
            return None
        self.decision = await governor.evaluate(client, self.meter)
        return self.decision

    async def loop(self) -> None:
        while True:
            try:
                await self.evaluate()
            except Exception as error:
                logger.debug(f"Could not evaluate the background work governor. {error}")
            await asyncio.sleep(STATE_SECONDS)
