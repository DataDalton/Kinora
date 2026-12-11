"""
Which machine runs a job.

Every machine has a benchmark, see benchmark, with frames per second for each video encoder it
has and a decode rate for analysis work. A job kind says which number counts:
- video kinds, live conversion, night prep and device downloads, count the encoder of the
  target codec, the GPU one when the machine has it and the CPU one otherwise. A machine that
  can only encode HEVC or AV1 on the CPU does not take those kinds, since software HEVC and AV1
  are too slow for them
- the bitrate measurement counts the CPU H.264 encoder, which the measurement uses
- analysis kinds, thumbnails, intro and credits detection and music analysis, count the
  decode rate

A machine's score is its number divided by one plus the jobs it runs now. The main server
keeps a job unless a worker's score beats its own by REMOTE_ADVANTAGE, since sending the
source over the network costs something too. GPU kinds go to machines that encode the codec
on a GPU first, whatever the scores of machines that would encode on the CPU. Without a
benchmark of the main server every job stays on it.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

KIND_LIVE = "live"
KIND_NIGHT_PREP = "nightPrep"
KIND_OFFLINE = "offline"
KIND_THUMBNAILS = "thumbnails"
KIND_ANALYSIS = "analysis"
KIND_MUSIC = "music"
KIND_MEASURE = "measure"

VIDEO_KINDS = frozenset({KIND_LIVE, KIND_NIGHT_PREP, KIND_OFFLINE})
GPU_KINDS = VIDEO_KINDS
DECODE_KINDS = frozenset({KIND_THUMBNAILS, KIND_ANALYSIS, KIND_MUSIC})
KINDS = VIDEO_KINDS | DECODE_KINDS | {KIND_MEASURE}
# Codecs whose software encoder is fast enough for pool video jobs.
CPU_ENCODED_CODECS = frozenset({"h264"})

KIND_LABELS = {
    KIND_LIVE: "Live conversion",
    KIND_NIGHT_PREP: "Prepared copy",
    KIND_OFFLINE: "Device download",
    KIND_THUMBNAILS: "Thumbnails",
    KIND_ANALYSIS: "Intro and credits",
    KIND_MUSIC: "Music analysis",
    KIND_MEASURE: "Bitrate measurement",
}

# How much better a worker's score must be than the main server's before a job leaves it.
REMOTE_ADVANTAGE = 1.2


@dataclass
class Machine:
    """A machine as the scheduler sees it. workerId is None for the main server."""

    workerId: Optional[int]
    name: str
    benchmark: Optional[Dict[str, Any]]
    load: int = 0
    available: bool = True
    hardware: Optional[Dict[str, Any]] = field(default=None)

    @property
    def isServer(self) -> bool:
        return self.workerId is None


def encoderRate(benchmark: Optional[Dict[str, Any]], codec: str) -> Dict[str, float]:
    """The gpu and cpu frames per second a benchmark measured for a codec."""
    video = (benchmark or {}).get("video") or {}
    entry = video.get(codec) or {}
    return {
        "gpu": float(entry.get("gpu") or 0.0),
        "cpu": float(entry.get("cpu") or 0.0) if codec in CPU_ENCODED_CODECS else 0.0,
    }


def capacity(machine: Machine, kind: str, codec: Optional[str] = None) -> float:
    """The number a machine's score starts from for a job kind, 0 when it cannot take the kind."""
    benchmark = machine.benchmark
    if not benchmark:
        return 0.0
    if kind in VIDEO_KINDS:
        rate = encoderRate(benchmark, codec or "h264")
        return rate["gpu"] or rate["cpu"]
    if kind == KIND_MEASURE:
        return encoderRate(benchmark, "h264")["cpu"]
    return float(benchmark.get("decodeFps") or 0.0)


def encodesOnGpu(machine: Machine, kind: str, codec: Optional[str]) -> bool:
    return kind in GPU_KINDS and encoderRate(machine.benchmark, codec or "h264")["gpu"] > 0


def score(machine: Machine, kind: str, codec: Optional[str] = None) -> float:
    return capacity(machine, kind, codec) / (1 + max(0, machine.load))


def choose(machines: Iterable[Machine], kind: str, codec: Optional[str] = None) -> Optional[Machine]:
    """
    The worker a job goes to, or None when the main server keeps it. machines holds the main
    server, with workerId None, and every worker.
    """
    listed: List[Machine] = list(machines)
    server = next((machine for machine in listed if machine.isServer), None)
    if server is None or not server.benchmark:
        return None
    workers = [
        machine
        for machine in listed
        if not machine.isServer and machine.available and capacity(machine, kind, codec) > 0
    ]
    if not workers:
        return None
    gpuFirst = kind in GPU_KINDS
    serverGpu = encodesOnGpu(server, kind, codec)

    def rank(machine: Machine):
        return (encodesOnGpu(machine, kind, codec) if gpuFirst else False, score(machine, kind, codec))

    best = max(workers, key=rank)
    bestGpu = encodesOnGpu(best, kind, codec)
    if gpuFirst and serverGpu and not bestGpu:
        return None
    if gpuFirst and bestGpu and not serverGpu:
        return best
    if score(best, kind, codec) >= score(server, kind, codec) * REMOTE_ADVANTAGE:
        return best
    return None


def hasRoom(machines: Iterable[Machine], kind: str = KIND_LIVE, codec: Optional[str] = None) -> bool:
    """Whether some available worker could take one more job of a kind without queueing behind others."""
    for machine in machines:
        if machine.isServer or not machine.available:
            continue
        if capacity(machine, kind, codec) > 0 and machine.load == 0:
            return True
    return False
