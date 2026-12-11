"""
Night prep copies, shown as prepared copies, in the stream service.

The service runs several night prep workers that take prepare and remove requests from
Dragonfly, see app.services.night_prep.plan for their shape. A worker starts a copy only after
it claimed a slot of the background work governor, see app.stream.background, so the governor
decides how many are made at once. A copy is converted like a device download, on a compute
pool worker when the pool picks one and otherwise here, at the lowest priority and stopped
with SIGSTOP while the governor pauses background work for live playback. It encodes on the
GPU only while the governor leaves an encoder session free for viewers, and gives its session
up, continuing on the CPU, when every session is taken while viewers convert. It is written
into a temporary file renamed into prepared/{key}.mp4 when complete, so playback never opens
half a copy. The folder is left out of the stream cache cap, since night prep keeps it under
its own cap with remove requests.

The names of the copies on disk are listed at PRESENT_KEY when the service starts and kept up
to date, so the pass drops rows of copies that are gone, such as after the cache volume was
replaced.
"""

import asyncio
import json
import logging
import os
import shutil
import time
import uuid
from typing import Any, Dict, List, Optional

from app.services.background import governor
from app.services.night_prep import plan
from app.services.pool.scheduler import KIND_NIGHT_PREP
from app.stream.offline import OfflineWorker

logger = logging.getLogger("kinora.stream")

POLL_SECONDS = 5.0
COPY_EXTENSION = plan.COPY_EXTENSION


class NightPrepWorker(OfflineWorker):
    poolKind = KIND_NIGHT_PREP

    def __init__(self, service, primary: Optional["NightPrepWorker"] = None):
        super().__init__(service)
        self.folder = os.path.join(service.cacheDir, plan.FOLDER)
        self.listed = False
        # The worker that lists the copies on disk at start. The others wait for its list.
        self.primary = primary

    def copyPath(self, key: str) -> str:
        return os.path.join(self.folder, f"{key}{COPY_EXTENSION}")

    def mustWait(self, request: Dict[str, Any]) -> bool:
        return self.service.background.paused

    def mayUseGpuEncoder(self) -> bool:
        return self.service.background.encoderRoom

    def mustGiveUpGpu(self) -> bool:
        return self.service.background.gpuYield

    async def loop(self) -> None:
        while True:
            await asyncio.sleep(POLL_SECONDS)
            try:
                if not self.listed:
                    self.listed = await self.listPresent() if self.primary is None else self.primary.listed
                    if not self.listed:
                        continue
                await self.takeOne()
            except Exception:
                logger.exception("Taking a prepared copy request failed")

    async def listPresent(self) -> bool:
        client = await self.service.optionalClient()
        if client is None:
            return False
        names = [name for name in self.listFolder() if name.endswith(COPY_EXTENSION)]
        # A copy that was in the making when the service stopped left its progress entry, which
        # would keep the pass from queueing another copy. Nothing is in the making at start.
        await client.delete(plan.PROGRESS_KEY)
        await client.delete(plan.PRESENT_KEY)
        # The empty name keeps the set in place when the folder is empty, so the pass sees the list.
        await client.sadd(plan.PRESENT_KEY, "", *names)
        return True

    def listFolder(self) -> List[str]:
        try:
            return os.listdir(self.folder)
        except OSError:
            return []

    async def takeOne(self) -> Optional[Dict[str, Any]]:
        client = await self.service.optionalClient()
        if client is None:
            return None
        async with self.service.background.lock(plan.QUEUE_KEY):
            raw = await client.lindex(plan.QUEUE_KEY, 0)
            if not raw:
                return None
            try:
                request = json.loads(raw)
            except ValueError:
                await client.lpop(plan.QUEUE_KEY)
                return None
            if request.get("type") == plan.REQUEST_REMOVE:
                await client.lpop(plan.QUEUE_KEY)
                removed = await asyncio.to_thread(self.removeNames, request.get("names") or [])
                for name in removed:
                    await client.srem(plan.PRESENT_KEY, name)
                return None
            if request.get("type") != plan.REQUEST_PREPARE or not request.get("key"):
                await client.lpop(plan.QUEUE_KEY)
                return None
            if self.mustWait(request):
                return None
            claimId = await self.service.background.claim(client, KIND_NIGHT_PREP)
            if claimId is None:
                return None
            await client.lpop(plan.QUEUE_KEY)
            # The progress entry marks the copy as in the making before the lock is let go.
            self.fraction = 0.0
            await self._report(client, request)
        outcome = await governor.holding(client, claimId, self.prepareCopy(request, client))
        # The name is listed before the result is, so a pass that stores the result always finds
        # the copy present. Until the result is stored the progress entry or the result marks the
        # name as a copy in the making rather than an orphan.
        if outcome.get("status") == "done":
            await client.sadd(plan.PRESENT_KEY, os.path.basename(outcome["path"]))
        await client.hset(plan.RESULTS_KEY, request["key"], json.dumps({"request": request, "outcome": outcome}))
        await client.hdel(plan.PROGRESS_KEY, request["key"])
        return outcome

    async def _report(self, client, request: Dict[str, Any]) -> None:
        try:
            await client.hset(
                plan.PROGRESS_KEY,
                request["key"],
                json.dumps(
                    {
                        "fileId": request.get("fileId"),
                        "fraction": self.fraction,
                        "estimateBytes": request.get("estimateBytes") or 0,
                        "at": time.time(),
                    }
                ),
            )
        except Exception as error:
            logger.debug(f"Could not report prepared copy progress. {error}")

    async def prepareCopy(self, request: Dict[str, Any], client=None) -> Dict[str, Any]:
        """Write one copy. Returns its outcome, never raises."""
        started = time.monotonic()
        self.current = request
        self.fraction = 0.0
        key = request["key"]
        outcome: Dict[str, Any] = {"key": key, "fileId": request.get("fileId")}
        os.makedirs(self.folder, exist_ok=True)
        temporary = os.path.join(self.folder, f"{key}.{uuid.uuid4().hex}.tmp")
        os.makedirs(temporary)
        try:
            info = os.stat(request["path"])
            if info.st_size != request.get("size") or info.st_mtime_ns != request.get("mtimeNs"):
                raise RuntimeError("The file changed after the request.")
            output = os.path.join(temporary, f"copy{COPY_EXTENSION}")
            if client is not None:
                await self._report(client, request)
            error = await self._convert(request, output, client)
            if error:
                raise RuntimeError(error)
            target = self.copyPath(key)
            os.replace(output, target)
            outcome.update(
                status="done",
                path=target,
                sizeBytes=os.path.getsize(target),
                machine=self.machine,
                seconds=round(time.monotonic() - started, 2),
            )
            logger.info(
                f"Prepared a copy of file {request.get('fileId')} in {outcome['seconds']} seconds on "
                f"{self.machine or 'the main server'}"
            )
            return outcome
        except Exception as failure:
            outcome.update(status="failed", error=str(failure) or failure.__class__.__name__)
            outcome["seconds"] = round(time.monotonic() - started, 2)
            logger.warning(f"The prepared copy of file {request.get('fileId')} failed. {outcome['error']}")
            return outcome
        finally:
            self.current = None
            await asyncio.to_thread(self._removeFolder, temporary)

    @staticmethod
    def _removeFolder(folder: str) -> None:
        shutil.rmtree(folder, ignore_errors=True)

    def removeNames(self, names: List[str]) -> List[str]:
        """Remove copies by file name, only inside the prepared folder. Returns the names removed."""
        removed = []
        folder = os.path.realpath(self.folder)
        for name in names:
            if not isinstance(name, str) or os.path.basename(name) != name:
                continue
            real = os.path.realpath(os.path.join(folder, name))
            if os.path.dirname(real) != folder or not real.endswith(COPY_EXTENSION):
                continue
            if real in self.service.playingPaths():
                logger.info(f"Kept the prepared copy {os.path.basename(real)} until its playback ends")
                continue
            try:
                os.remove(real)
                removed.append(os.path.basename(real))
            except FileNotFoundError:
                removed.append(os.path.basename(real))
            except OSError as error:
                logger.warning(f"Could not remove the prepared copy {real}. {error}")
        return removed

    def clearTemporary(self) -> None:
        for name in self.listFolder():
            if name.endswith(".tmp"):
                self._removeFolder(os.path.join(self.folder, name))
