"""
Low priority ffmpeg runs for media analysis.

Every analysis run is niced to ANALYSIS_NICENESS and capped to ANALYSIS_THREADS threads, so it
takes what the machine has left after playback, conversions and imports. A run given a compute
pool job kind is background work. It goes to a worker when the pool picks one, and runs here
when none is picked or the worker hands it back, see app.services.pool.client. Here it is
stopped with SIGSTOP while the background work governor pauses background work for live
playback and continued with SIGCONT once it allows it again, and only its running time counts
toward its timeout.
"""

import asyncio
import logging
import os
import signal
from dataclasses import dataclass
from typing import List, Optional

logger = logging.getLogger(__name__)

FFMPEG = "ffmpeg"
# Lowest scheduling priority there is, below the stream service's conversions.
ANALYSIS_NICENESS = 19
ANALYSIS_THREADS = 2
# How often a background run checks whether it must pause.
WATCH_SECONDS = 1.0


class AnalysisProcessError(RuntimeError):
    """An analysis ffmpeg run failed or timed out."""


@dataclass
class ProcessResult:
    returncode: int
    stdout: bytes
    stderr: bytes

    def errorLine(self) -> str:
        lines = self.stderr.decode("utf-8", "replace").strip().splitlines()
        return lines[-1] if lines else f"ffmpeg exited with code {self.returncode}"


def lowerPriority(pid: int, niceness: int = ANALYSIS_NICENESS) -> None:
    try:
        os.setpriority(os.PRIO_PROCESS, pid, niceness)
    except (OSError, AttributeError) as error:
        logger.debug(f"Could not lower the priority of process {pid}. {error}")


async def runLowPriority(
    args: List[str], timeout: float, niceness: int = ANALYSIS_NICENESS, kind: Optional[str] = None
) -> ProcessResult:
    """Run a command at low priority and collect its output. Raises AnalysisProcessError on a timeout."""
    if kind is not None:
        remote = await runOnPool(args, timeout, kind)
        if remote is not None:
            return remote
    try:
        process = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as error:
        raise AnalysisProcessError(f"{args[0]} could not start. {error}")
    lowerPriority(process.pid, niceness)
    try:
        if kind is None:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout)
        else:
            stdout, stderr = await _communicateYielding(process, timeout)
    except (asyncio.TimeoutError, asyncio.CancelledError) as error:
        _signal(process, signal.SIGCONT)
        process.kill()
        await process.wait()
        if isinstance(error, asyncio.CancelledError):
            raise
        raise AnalysisProcessError(f"{os.path.basename(args[0])} took longer than {int(timeout)} seconds")
    return ProcessResult(process.returncode, stdout, stderr)


def _signal(process: asyncio.subprocess.Process, number: int) -> None:
    try:
        process.send_signal(number)
    except ProcessLookupError:
        pass


async def _communicateYielding(process: asyncio.subprocess.Process, timeout: float):
    """Collect the output of a background run, pausing it while the governor says so. Raises TimeoutError."""
    from app.services.background import governor

    output = asyncio.ensure_future(process.communicate())
    running = 0.0
    paused = False
    try:
        while True:
            done, _ = await asyncio.wait({output}, timeout=WATCH_SECONDS)
            if done:
                return output.result()
            try:
                mustPause = await governor.pausedNow()
            except Exception:
                mustPause = False
            if mustPause and not paused:
                _signal(process, signal.SIGSTOP)
                paused = True
            elif not mustPause and paused:
                _signal(process, signal.SIGCONT)
                paused = False
            if not paused:
                running += WATCH_SECONDS
            if running > timeout:
                raise asyncio.TimeoutError()
    finally:
        if not output.done():
            output.cancel()


async def runOnPool(args: List[str], timeout: float, kind: str) -> Optional[ProcessResult]:
    """The result of the command on a compute pool worker, or None when it runs here."""
    from app.services.pool import client as poolClient

    target = await poolClient.choose(kind)
    if target is None:
        return None
    result = await target.run(args, kind=kind, timeout=timeout)
    if result.handedBack:
        logger.info(f"{target.name} handed a {kind} job back. {result.reason}")
        return None
    if result.returncode is None:
        raise AnalysisProcessError(result.reason or f"{os.path.basename(args[0])} did not finish on {target.name}")
    return ProcessResult(result.returncode, result.stdout, result.stderr)


def threadArgs(threads: Optional[int] = ANALYSIS_THREADS) -> List[str]:
    return ["-threads", str(threads), "-filter_threads", str(threads)] if threads else []
