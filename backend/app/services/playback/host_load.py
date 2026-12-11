"""
Load of the machine the stream service runs on, for the transcode dashboard.

CPU use per core comes from the difference between two reads of /proc/stat, memory from
/proc/meminfo. NVIDIA cards report utilisation, encoder and decoder utilisation and memory
through nvidia-smi. AMD cards without nvidia-smi report utilisation and memory through the
amdgpu files under /sys/class/drm. A value a card does not report is None.
"""

import asyncio
import glob
import logging
import os
import shutil
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

PROC_STAT = "/proc/stat"
PROC_MEMINFO = "/proc/meminfo"
DRM_CARDS = "/sys/class/drm/card*/device"
NVIDIA_SMI_TIMEOUT_SECONDS = 5
NVIDIA_QUERY = "index,name,utilization.gpu,utilization.encoder,utilization.decoder,memory.used,memory.total"
MEBIBYTE = 1024 * 1024
KIBIBYTE = 1024

# Columns of a cpu line in /proc/stat that count as idle time.
IDLE_COLUMNS = (3, 4)


def readCpuTimes(text: str) -> Dict[str, Tuple[int, int]]:
    """Total and idle jiffies of each cpu line in /proc/stat, keyed by name (cpu, cpu0, cpu1 and so on)."""
    times = {}
    for line in text.splitlines():
        if not line.startswith("cpu"):
            continue
        parts = line.split()
        try:
            values = [int(value) for value in parts[1:]]
        except ValueError:
            continue
        # guest and guest_nice are already counted in user and nice.
        counted = values[:8]
        idle = sum(counted[index] for index in IDLE_COLUMNS if index < len(counted))
        times[parts[0]] = (sum(counted), idle)
    return times


def cpuUsage(
    previous: Dict[str, Tuple[int, int]], current: Dict[str, Tuple[int, int]]
) -> Tuple[Optional[float], List[float]]:
    """Busy percent of the whole CPU and of each core between two reads."""

    def busy(name: str) -> Optional[float]:
        if name not in previous or name not in current:
            return None
        total = current[name][0] - previous[name][0]
        idle = current[name][1] - previous[name][1]
        if total <= 0:
            return 0.0
        return round(max(0.0, min(100.0, 100.0 * (total - idle) / total)), 1)

    cores = sorted((name for name in current if name != "cpu"), key=lambda name: int(name[3:] or 0))
    perCore = [value for value in (busy(name) for name in cores) if value is not None]
    return busy("cpu"), perCore


def readMemory(text: str) -> Dict[str, Optional[int]]:
    """Total and used bytes from /proc/meminfo. Used is the total less what is available."""
    values = {}
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            values[name.strip()] = int(parts[0]) * KIBIBYTE
    total = values.get("MemTotal")
    available = values.get("MemAvailable")
    used = total - available if total is not None and available is not None else None
    return {"totalBytes": total, "usedBytes": used}


def _number(text: str) -> Optional[float]:
    try:
        return float(text.strip())
    except ValueError:
        return None


def parseNvidiaSmi(text: str) -> List[Dict[str, Any]]:
    """GPUs from nvidia-smi --query-gpu=NVIDIA_QUERY --format=csv,noheader,nounits output."""
    gpus = []
    for line in text.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) < 7:
            continue
        memoryUsed = _number(parts[5])
        memoryTotal = _number(parts[6])
        gpus.append(
            {
                "index": int(_number(parts[0]) or 0),
                "name": parts[1],
                "utilization": _number(parts[2]),
                "encoderUtilization": _number(parts[3]),
                "decoderUtilization": _number(parts[4]),
                "memoryUsedBytes": int(memoryUsed * MEBIBYTE) if memoryUsed is not None else None,
                "memoryTotalBytes": int(memoryTotal * MEBIBYTE) if memoryTotal is not None else None,
            }
        )
    return gpus


def _readFile(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return None


def readAmdGpus(pattern: str = DRM_CARDS) -> List[Dict[str, Any]]:
    """AMD cards that report gpu_busy_percent, with their memory when the driver lists it."""
    gpus = []
    for index, device in enumerate(sorted(glob.glob(pattern))):
        busy = _readFile(os.path.join(device, "gpu_busy_percent"))
        if busy is None:
            continue
        used = _readFile(os.path.join(device, "mem_info_vram_used"))
        total = _readFile(os.path.join(device, "mem_info_vram_total"))
        gpus.append(
            {
                "index": index,
                "name": "AMD GPU",
                "utilization": _number(busy),
                "encoderUtilization": None,
                "decoderUtilization": None,
                "memoryUsedBytes": int(used) if used and used.isdigit() else None,
                "memoryTotalBytes": int(total) if total and total.isdigit() else None,
            }
        )
    return gpus


@dataclass
class HostSampler:
    """Reads the host load. Keeps the previous CPU read, so each sample covers the time since the last."""

    procStat: str = PROC_STAT
    procMeminfo: str = PROC_MEMINFO
    nvidiaSmi: Optional[str] = field(default_factory=lambda: shutil.which("nvidia-smi"))
    previousCpu: Optional[Dict[str, Tuple[int, int]]] = None

    def reset(self) -> None:
        self.previousCpu = None

    def _cpuTimes(self) -> Dict[str, Tuple[int, int]]:
        return readCpuTimes(_readFile(self.procStat) or "")

    async def cpu(self) -> Dict[str, Any]:
        """CPU use since the previous call. The first call reads twice a moment apart."""
        if self.previousCpu is None:
            self.previousCpu = await asyncio.to_thread(self._cpuTimes)
            await asyncio.sleep(0.25)
        current = await asyncio.to_thread(self._cpuTimes)
        total, perCore = cpuUsage(self.previousCpu, current)
        self.previousCpu = current
        return {"percent": total, "perCore": perCore, "cores": len(perCore) or os.cpu_count()}

    async def gpus(self) -> List[Dict[str, Any]]:
        if self.nvidiaSmi:
            try:
                process = await asyncio.create_subprocess_exec(
                    self.nvidiaSmi,
                    f"--query-gpu={NVIDIA_QUERY}",
                    "--format=csv,noheader,nounits",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                try:
                    output, _ = await asyncio.wait_for(process.communicate(), NVIDIA_SMI_TIMEOUT_SECONDS)
                except asyncio.TimeoutError:
                    process.kill()
                    await process.wait()
                    logger.debug("nvidia-smi did not answer in time")
                    return []
                if process.returncode == 0:
                    return parseNvidiaSmi(output.decode("utf-8", "replace"))
            except OSError as error:
                logger.debug(f"nvidia-smi could not run. {error}")
        return await asyncio.to_thread(readAmdGpus)

    async def sample(self) -> Dict[str, Any]:
        cpu, gpus = await asyncio.gather(self.cpu(), self.gpus())
        memory = readMemory(await asyncio.to_thread(_readFile, self.procMeminfo) or "")
        return {"cpu": cpu, "memory": memory, "gpus": gpus}
