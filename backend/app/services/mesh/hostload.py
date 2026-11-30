"""
Host CPU and disk load as the backend container sees it, for the automatic serving limits.

Both read Linux counters under /proc, which a container shares with its host, so the samples
describe the whole machine. Each reader returns a counter sample and the busy share comes from
two samples taken a pass apart, see globalserve.busyShare. Anything unreadable gives None, and
the serving limits then leave that signal out.
"""

import re
import time
from typing import Dict, List, Optional

# Partitions repeat the activity of their disk, and loop and ram devices are not real disks.
_SKIPPED_DEVICE = re.compile(
    r"^(loop\d+|ram\d+|zram\d+|sr\d+|fd\d+|(sd|vd|xvd|hd)[a-z]+\d+|nvme\d+n\d+p\d+|mmcblk\d+p\d+)$"
)


def cpuSample(path: str = "/proc/stat") -> Optional[List[float]]:
    """[busy, total] jiffies of all CPUs. Idle and I/O wait count as not busy."""
    try:
        with open(path, encoding="ascii") as handle:
            first = handle.readline().split()
    except OSError:
        return None
    if not first or first[0] != "cpu":
        return None
    try:
        values = [float(v) for v in first[1:9]]
    except ValueError:
        return None
    if len(values) < 5:
        return None
    total = sum(values)
    idle = values[3] + values[4]
    return [total - idle, total]


def diskSample(path: str = "/proc/diskstats", now: Optional[float] = None) -> Optional[Dict[str, object]]:
    """Milliseconds each whole disk spent on I/O, with the time of the sample in milliseconds."""
    devices: Dict[str, float] = {}
    try:
        with open(path, encoding="ascii") as handle:
            for line in handle:
                fields = line.split()
                if len(fields) < 13 or _SKIPPED_DEVICE.match(fields[2]):
                    continue
                try:
                    devices[fields[2]] = float(fields[12])
                except ValueError:
                    continue
    except OSError:
        return None
    if not devices:
        return None
    return {"t": (now if now is not None else time.time()) * 1000.0, "devices": devices}


def diskBusy(previous: Optional[Dict[str, object]], current: Optional[Dict[str, object]]) -> Optional[float]:
    """The busiest disk's share of time spent on I/O between two samples."""
    if not isinstance(previous, dict) or not isinstance(current, dict):
        return None
    try:
        elapsed = float(current["t"]) - float(previous["t"])
        before = dict(previous["devices"])
        after = dict(current["devices"])
    except KeyError, TypeError, ValueError:
        return None
    if elapsed <= 0:
        return None
    shares = [
        (float(after[name]) - float(before[name])) / elapsed
        for name in after
        if name in before and float(after[name]) >= float(before[name])
    ]
    if not shares:
        return None
    return min(1.0, max(shares))
