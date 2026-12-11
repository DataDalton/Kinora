"""
Memory admission for live conversions.

Every ffmpeg conversion holds decoded frames, encoder lookahead and a GPU context, and the
GPU driver needs kernel memory to open that context. Once the machine runs out of memory,
opening the context fails and the conversion never starts. A new conversion therefore
starts only while the free memory covers one more conversion plus a reserve kept for the
system and the driver.

The cost of one conversion is learned from the conversions that ran recently, apart for
runs that had every CPU thread and runs that shared them. A conversion grows for its first
seconds while its encoder fills its buffers, so only one that has run past that point
teaches the estimate, see StreamService.conversionResidents. Until one has, the default
applies. A conversion still smaller than the estimate counts as the estimate, since it will
grow to it, and admissions not yet backed by a process count the same way.
"""

from typing import List, Optional, Tuple

MEMINFO_PATH = "/proc/meminfo"
CGROUP_MAX_PATH = "/sys/fs/cgroup/memory.max"
CGROUP_CURRENT_PATH = "/sys/fs/cgroup/memory.current"
CGROUP_STAT_PATH = "/sys/fs/cgroup/memory.stat"

# Cost of one conversion while none runs to measure, between a 1080p and a 4K source.
DEFAULT_CONVERSION_BYTES = 768 * 1024 * 1024
# Memory kept free for the system and the GPU driver, a share of the total with a floor.
RESERVE_SHARE = 0.1
RESERVE_FLOOR_BYTES = 512 * 1024 * 1024


def readMemInfo(path: str = MEMINFO_PATH) -> Optional[Tuple[int, int]]:
    """MemTotal and MemAvailable in bytes, or None when the file can't be read."""
    values = {}
    try:
        with open(path) as handle:
            for line in handle:
                name, _, rest = line.partition(":")
                if name in ("MemTotal", "MemAvailable"):
                    values[name] = int(rest.split()[0]) * 1024
    except OSError, ValueError, IndexError:
        return None
    if "MemTotal" not in values or "MemAvailable" not in values:
        return None
    return values["MemTotal"], values["MemAvailable"]


def cgroupRoom(
    maxPath: str = CGROUP_MAX_PATH, currentPath: str = CGROUP_CURRENT_PATH, statPath: str = CGROUP_STAT_PATH
) -> Optional[Tuple[int, int]]:
    """
    The container's memory limit and the bytes left under it, or None when it has no limit.
    The inactive file cache counts as free, since the kernel drops it before refusing memory.
    """
    try:
        with open(maxPath) as handle:
            limit = handle.read().strip()
        if limit == "max":
            return None
        with open(currentPath) as handle:
            current = int(handle.read().strip())
    except OSError, ValueError:
        return None
    reclaimable = 0
    try:
        with open(statPath) as handle:
            for line in handle:
                name, _, value = line.partition(" ")
                if name == "inactive_file":
                    reclaimable = int(value)
                    break
    except OSError, ValueError:
        reclaimable = 0
    return int(limit), max(0, int(limit) - max(0, current - reclaimable))


def residentBytes(pid: int) -> Optional[int]:
    """Resident memory of a process in bytes, or None once it has exited."""
    try:
        with open(f"/proc/{pid}/status") as handle:
            for line in handle:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024
    except OSError, ValueError, IndexError:
        return None
    return None


def reserveBytes(totalBytes: int) -> int:
    return max(RESERVE_FLOOR_BYTES, int(totalBytes * RESERVE_SHARE))


def conversionEstimate(learned: Optional[int] = None) -> int:
    """
    Bytes one more conversion is expected to take. learned is the largest size a recent
    conversion of the same kind settled at, and the default applies before one has. The
    conversions running already show in the free memory, so their own sizes don't enter it.
    """
    return learned or DEFAULT_CONVERSION_BYTES


def roomFor(
    availableBytes: int, totalBytes: int, residents: List[int], pending: int = 0, learned: Optional[int] = None
) -> bool:
    """
    Whether one more conversion fits. residents holds the resident size of every running
    conversion, and pending counts admissions whose process has not started yet. With none
    running or starting, one always fits, since refusing it would stop conversions for good.
    """
    if not residents and pending == 0:
        return True
    estimate = conversionEstimate(learned)
    unallocated = sum(max(0, estimate - size) for size in residents) + pending * estimate
    return availableBytes - unallocated - estimate >= reserveBytes(totalBytes)


def currentFigures() -> Optional[Tuple[int, int]]:
    """
    Total and free memory in bytes. Under a container limit the smaller of the limit and the
    machine counts, for the total as well as the free memory. None when they can't be read.
    """
    info = readMemInfo()
    if info is None:
        return None
    total, available = info
    container = cgroupRoom()
    if container is not None:
        limit, room = container
        total, available = min(total, limit), min(available, room)
    return total, available


def hasRoom(residents: List[int], pending: int = 0, learned: Optional[int] = None) -> bool:
    """roomFor with the machine's own memory figures. True when they can't be read."""
    figures = currentFigures()
    if figures is None:
        return True
    total, available = figures
    return roomFor(available, total, residents, pending, learned)


def describe(residents: List[int], pending: int = 0, learned: Optional[int] = None) -> str:
    """The figures behind an admission, for the log."""
    figures = currentFigures()
    if figures is None:
        return "memory figures unreadable"
    total, available = figures
    mib = 1024 * 1024
    return (
        f"{available // mib} MiB free of {total // mib} MiB, {len(residents)} conversions running and "
        f"{pending} starting at {conversionEstimate(learned) // mib} MiB each, "
        f"{reserveBytes(total) // mib} MiB kept free"
    )
