"""
Live figures of the stream service for the transcode dashboard.

Every STATS_SECONDS the service checks whether a dashboard is open (activity.WATCHED_KEY).
Only then does it read the host load, its sessions' state and the cache size, store them
in activity.LIVE_STATS_KEY, add a load point to activity.LOAD_HISTORY_KEY and publish them on the realtime channel to accounts holding
activity.ACTIVITY_PERMISSION. While no dashboard is open it makes that one check and reads
nothing else.

Bytes sent per session are counted from the length of every answer the service gives, so
a session's bandwidth is what it was sent between two samples.
"""

import asyncio
import json
import logging
import os
import time
from typing import TYPE_CHECKING, Any, Dict, Optional

from app.services.playback import activity, encoder_sessions
from app.services.playback.host_load import HostSampler

if TYPE_CHECKING:
    from app.stream.service import PlaySession, StreamResponse, StreamService

logger = logging.getLogger("kinora.stream")

STATS_SECONDS = 3
# Seconds the stored figures outlive the sample that wrote them.
STATS_TTL_SECONDS = 15
# Load points kept for the Activity page's charts, one per sample.
LOAD_HISTORY_POINTS = activity.LOAD_HISTORY_SECONDS // STATS_SECONDS
# The cache folder is walked at most this often for its size.
CACHE_SIZE_SECONDS = 30


def responseBytes(response: "StreamResponse") -> int:
    """The bytes an answer sends, from its content-length header or its body."""
    if response.headOnly or response.status >= 400:
        return 0
    for name, value in response.headers:
        if name.lower() == "content-length":
            try:
                return int(value)
            except ValueError:
                return 0
    if response.fileRange is not None:
        start, end = response.fileRange
        return end - start + 1
    if response.filePath:
        # Segments, init segments and subtitles are sent from a file without a content-length header.
        try:
            return os.path.getsize(response.filePath)
        except OSError:
            return 0
    return len(response.body or b"")


def folderSize(path: str) -> int:
    total = 0
    for root, _dirs, names in os.walk(path):
        for name in names:
            try:
                total += os.stat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


class LiveStats:
    def __init__(self, service: "StreamService", sampler: Optional[HostSampler] = None):
        self.service = service
        self.sampler = sampler or HostSampler()
        # Bytes sent per play session since the session started, and the totals of the last sample.
        self.bytesSent: Dict[str, int] = {}
        self.lastBytes: Dict[str, int] = {}
        self.lastSampleAt: Optional[float] = None
        self.cacheBytes: Optional[int] = None
        self.cacheReadAt = 0.0

    def countResponse(self, path: str, response: "StreamResponse") -> None:
        """Add the bytes of an answer to the play session named in its path."""
        parts = [part for part in path.split("/") if part]
        if len(parts) < 3 or parts[0] != "stream" or parts[1] not in self.service.sessions:
            return
        size = responseBytes(response)
        if size:
            self.bytesSent[parts[1]] = self.bytesSent.get(parts[1], 0) + size

    async def run(self) -> None:
        while True:
            await asyncio.sleep(STATS_SECONDS)
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Publishing the live playback figures failed")

    async def tick(self) -> bool:
        """Publish one sample when a dashboard is open. Returns whether it published."""
        client = await self.service.optionalClient()
        if client is None:
            return False
        if not await activity.isWatched(client):
            if self.lastSampleAt is not None:
                self.sampler.reset()
                self.lastSampleAt = None
                self.lastBytes = {}
            return False
        stats = await self.collect(client)
        stats["loadPoint"] = activity.loadPoint(stats)
        payload = json.dumps(stats)
        await client.set(activity.LIVE_STATS_KEY, payload, ex=STATS_TTL_SECONDS)
        await activity.saveLoadPoint(client, stats["loadPoint"], LOAD_HISTORY_POINTS)
        from app.core.webtransport import REALTIME_CHANNEL

        envelope = {
            "userId": None,
            "permission": activity.ACTIVITY_PERMISSION,
            "message": {"type": activity.STATS_MESSAGE, "stats": stats},
        }
        await client.publish(REALTIME_CHANNEL, json.dumps(envelope))
        return True

    async def collect(self, client) -> Dict[str, Any]:
        now = time.time()
        elapsed = now - self.lastSampleAt if self.lastSampleAt is not None else None
        self.lastSampleAt = now
        live = set(self.service.sessions)
        self.bytesSent = {key: value for key, value in self.bytesSent.items() if key in live}
        sessions = {}
        for playSessionId, session in list(self.service.sessions.items()):
            sent = self.bytesSent.get(playSessionId, 0)
            previous = self.lastBytes.get(playSessionId)
            rate = None
            if elapsed and previous is not None:
                rate = max(0, sent - previous) / elapsed
            sessions[playSessionId] = self.sessionStats(session, sent, rate)
        self.lastBytes = {key: self.bytesSent.get(key, 0) for key in live}
        hw = self.service._hardware
        return {
            "at": now,
            "host": await self.sampler.sample(),
            "encoderSlots": {
                "used": await encoder_sessions.activeSessions(client),
                "limit": hw.encoderSessionLimit if hw is not None else None,
                "gpu": hw.kind if hw is not None else None,
            },
            "runningConversions": self.service.runningConversions(),
            "cache": {"usedBytes": await self.cacheSize(), "maxBytes": self.service.maxCacheBytes},
            "sessions": sessions,
        }

    def sessionStats(self, session: "PlaySession", sent: int, rate: Optional[float]) -> Dict[str, Any]:
        rendition = session.rendition
        job = session.job
        state = "idle"
        if job is not None:
            state = "done" if job.done else "paused" if job.paused else "converting"
        converting = rendition is not None and rendition.converting
        starts = rendition.starts if rendition is not None else []
        return {
            "bytesSent": sent,
            "bytesPerSecond": round(rate, 1) if rate is not None else None,
            "encoder": rendition.encode if converting else None,
            "hardware": rendition.hw.kind if rendition is not None else None,
            "rendition": rendition.key[:12] if rendition is not None else None,
            "sharedWith": len(rendition.sessions) if rendition is not None else 1,
            "ffmpeg": state if rendition is not None else None,
            "ffmpegRuns": len(rendition.jobs) if rendition is not None else 0,
            "segment": session.lastSegment if rendition is not None else None,
            "segmentStart": starts[session.lastSegment] if 0 <= session.lastSegment < len(starts) else None,
            "lastRequestSecondsAgo": round(time.monotonic() - session.lastRequestAt, 1),
        }

    async def cacheSize(self) -> Optional[int]:
        if self.cacheBytes is None or time.monotonic() - self.cacheReadAt > CACHE_SIZE_SECONDS:
            self.cacheReadAt = time.monotonic()
            self.cacheBytes = await asyncio.to_thread(folderSize, self.service.cacheDir)
        return self.cacheBytes
