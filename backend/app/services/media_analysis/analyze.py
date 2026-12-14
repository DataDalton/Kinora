"""
Analysis of one file and the scheduled pass over the library.

analyzeFile finds the markers of one file:
1. Named chapters give markers directly.
2. For an episode with other episodes of its season in the library, the whole audio track is
   fingerprinted once, and the opening and closing regions are stored so later episodes can be
   compared without reading this file again. The nearest MAX_PEERS episodes by number are the
   peers, read from their stored regions or fingerprinted now. The intro and credits come from
   what the file shares with them, and the recap from clips of the RECAP_EARLIER episodes
   before it.
3. Credits still missing are looked for in black frames and silence of the closing region.
Earlier analyses of the peers that had fewer peers to compare with are marked stale, so the
next pass looks at them again with this file included.

runPass is the automatic pass, started by the dispatcher and soon after new files arrive. It
collects finished thumbnail sheets, then, while media analysis is on and the background work
governor gives it slots, asks the stream service for the sheets of files that lack them,
keeping no more requests queued than the governor has slots, and analyzes files newest first,
as many at once as the governor allows, until its time budget is spent. Each round of the pass
also measures the loudness of a batch of audio tracks under the same slots, see
app.services.media_analysis.loudness, so markers and loudness both advance while either has a
backlog.
"""

import asyncio
import logging
import os
import time
import uuid
from typing import Any, Dict, List, Optional

from app.services import media_files
from app.services.background import governor
from app.services.media_analysis import blackframes, fingerprints, loudness, markers, settings, store, thumbnails
from app.services.media_analysis.markers import Marker
from app.services.media_analysis.store import FileInfo
from app.services.pool.scheduler import KIND_ANALYSIS

logger = logging.getLogger(__name__)

MAX_PEERS = 4
RECAP_EARLIER = 2
PASS_BATCH = 20
# A pass's request the stream service has not started by then is dropped, and a later pass asks again.
SCHEDULED_REQUEST_SECONDS = 2 * 3600
ON_DEMAND_REQUEST_SECONDS = 12 * 3600
PRUNE_MARKER_KEY = "mediaanalysis:lastprune"
PRUNE_INTERVAL_SECONDS = 24 * 3600


class FingerprintCache:
    """
    Whole-track fingerprints read during one pass, so a file is decoded at most once, also when
    files of the same season are analyzed at the same time.
    """

    def __init__(self):
        self.full: Dict[int, "asyncio.Future[List[int]]"] = {}

    async def whole(self, info: FileInfo) -> List[int]:
        if info.id not in self.full:
            self.full[info.id] = asyncio.ensure_future(
                fingerprints.fingerprint(info.path, fingerprints.audioTrack(info.streams))
            )
        try:
            return await asyncio.shield(self.full[info.id])
        except Exception:
            self.full.pop(info.id, None)
            raise

    async def regions(self, db, info: FileInfo, state: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """The opening and closing fingerprints of a file, stored ones while they match the file."""
        stored = store.storedFingerprints(state, info)
        if stored is not None:
            return stored
        items = await self.whole(info)
        regions = splitRegions(items, info.duration)
        await store.saveFingerprints(db, info, regions["opening"], regions["closing"], regions["closingStart"])
        return regions


def splitRegions(items: List[int], duration: float) -> Dict[str, Any]:
    """The opening and closing regions of a whole-track fingerprint."""
    openingItems = fingerprints.secondsToItems(markers.openingSeconds(duration))
    closingStart = max(0.0, duration - markers.closingSeconds(duration))
    closingIndex = min(len(items), fingerprints.secondsToItems(closingStart))
    return {
        "opening": list(items[:openingItems]),
        "closing": list(items[closingIndex:]),
        "closingStart": fingerprints.itemsToSeconds(closingIndex),
    }


def nearestPeers(season: List[FileInfo], info: FileInfo, limit: int = MAX_PEERS) -> List[FileInfo]:
    others = [member for member in season if member.id != info.id]
    if info.episode is None:
        return others[:limit]
    return sorted(
        others,
        key=lambda member: (abs((member.episode if member.episode is not None else 1e9) - info.episode), member.id),
    )[:limit]


def earlierEpisodes(season: List[FileInfo], info: FileInfo, limit: int = RECAP_EARLIER) -> List[FileInfo]:
    if info.episode is None:
        return []
    earlier = [m for m in season if m.id != info.id and m.episode is not None and m.episode < info.episode]
    return sorted(earlier, key=lambda member: member.episode, reverse=True)[:limit]


async def _meshMarkers(conn, fileId: int) -> None:
    """Fill markers mesh members shared for kinds analysis left open, then share the file's own. Never raises."""
    try:
        from app.services.mesh import markers as meshMarkers

        await meshMarkers.fillFiles(conn, [fileId])
        await meshMarkers.noteAnalyzed(conn, fileId)
    except Exception as error:
        logger.warning(f"Could not exchange the markers of file {fileId} with the mesh. {error}")


async def analyzeFile(pool, info: FileInfo, cache: Optional[FingerprintCache] = None) -> Dict[str, Any]:
    """Find and store the markers of one file. Failures are stored on the file's state and returned."""
    cache = cache or FingerprintCache()
    started = time.monotonic()
    if not await asyncio.to_thread(os.path.isfile, info.path):
        await store.markAnalyzed(pool, info, 0, "File not found")
        return {"status": "missing", "fileId": info.id}
    try:
        found, peerCount, season = await _findMarkers(pool, info, cache)
    except Exception as error:
        reason = str(error) or error.__class__.__name__
        logger.warning(f"Analysis of {info.path} failed. {reason}")
        await store.markAnalyzed(pool, info, 0, reason)
        return {"status": "error", "fileId": info.id, "error": reason}
    async with pool.acquire() as conn:
        async with conn.transaction():
            await store.replaceMarkers(conn, info.id, found)
            await store.markAnalyzed(conn, info, peerCount)
            wanted = min(MAX_PEERS, len(season) - 1)
            states = await store.analysisState(conn, [member.id for member in season if member.id != info.id])
            behind = [
                fileId
                for fileId, state in states.items()
                if state.get("version") == store.ANALYSIS_VERSION and (state.get("peer_count") or 0) < wanted
            ]
            await store.markStale(conn, behind)
        await _meshMarkers(conn, info.id)
    return {
        "status": "analyzed",
        "fileId": info.id,
        "markers": [marker.toDict() for marker in found],
        "peers": peerCount,
        "seconds": round(time.monotonic() - started, 2),
    }


async def _findMarkers(pool, info: FileInfo, cache: FingerprintCache):
    fromChapters = markers.chapterMarkers(info.chapters, info.duration)
    named = {marker.kind for marker in fromChapters}
    season = await store.seasonFiles(pool, info)
    info = next((member for member in season if member.id == info.id), info)
    peers = nearestPeers(season, info)
    found: List[Optional[Marker]] = []
    if peers and not {"intro", "credits", "recap"} <= named:
        states = await store.analysisState(pool, [info.id] + [peer.id for peer in peers])
        own = await cache.regions(pool, info, states.get(info.id))
        peerRegions = []
        for peer in peers:
            if not await asyncio.to_thread(os.path.isfile, peer.path):
                continue
            try:
                peerRegions.append(await cache.regions(pool, peer, states.get(peer.id)))
            except Exception as error:
                logger.info(f"Skipping peer {peer.path} of {info.path}. {error}")
        intro = None
        if "intro" not in named:
            intro = markers.introFromPeers(own["opening"], [region["opening"] for region in peerRegions])
            found.append(intro)
        if "credits" not in named:
            found.append(
                markers.creditsFromPeers(
                    own["closing"], own["closingStart"], [region["closing"] for region in peerRegions], info.duration
                )
            )
        if "recap" not in named:
            earlier = []
            for episode in earlierEpisodes(season, info):
                try:
                    earlier.append(await cache.whole(episode))
                except Exception as error:
                    logger.info(f"Skipping earlier episode {episode.path} of {info.path}. {error}")
            chapterIntro = next((marker for marker in fromChapters if marker.kind == "intro"), None)
            found.append(markers.recapFromEarlier(own["opening"], earlier, intro or chapterIntro))
        peerCount = len(peerRegions)
    else:
        peerCount = 0
    if "credits" not in named and not any(marker is not None and marker.kind == "credits" for marker in found):
        closingStart = max(0.0, info.duration - markers.closingSeconds(info.duration))
        audio = fingerprints.audioTrack(info.streams) if _hasAudio(info) else None
        blacks, silences = await blackframes.detectIntervals(info.path, closingStart, info.duration, audio)
        found.append(markers.creditsFromBlackFrames(blacks, silences, info.duration))
    return markers.combine(fromChapters, found), peerCount, season


def _hasAudio(info: FileInfo) -> bool:
    return any(stream.get("type") == "audio" and not stream.get("external") for stream in info.streams)


# Thumbnails


async def sheetRequest(db, info: FileInfo, notAfterSeconds: float) -> Optional[Dict[str, Any]]:
    """The stream service request for a file's sheets, or None when the file is gone."""
    key = await asyncio.to_thread(thumbnails.keyForPath, info.id, info.path)
    if key is None:
        return None
    video = info.mainVideo()
    layout = thumbnails.layoutFor(info.duration, video.get("width"), video.get("height"))
    keyframes = await media_files.keyframesFor(db, info.id)
    return {
        "type": thumbnails.REQUEST_SHEETS,
        "requestId": uuid.uuid4().hex,
        "fileId": info.id,
        "path": info.path,
        "fileSize": info.fileSize,
        "key": key,
        "duration": info.duration,
        "layout": layout.toDict(),
        "keyframesOnly": thumbnails.keyframesOnly(keyframes, layout.interval),
        "video": {
            "codec": video.get("codec"),
            "pixFmt": video.get("pixFmt"),
            "hdrType": info.hdrType,
            "dvProfile": info.dvProfile,
            "dvCompatId": info.dvCompatId,
        },
        "notAfter": time.time() + notAfterSeconds,
    }


async def requestSheets(db, client, info: FileInfo, notAfterSeconds: float) -> bool:
    request = await sheetRequest(db, info, notAfterSeconds)
    if request is None:
        await store.markThumbnailsFailed(db, info.id, "File not found")
        return False
    await thumbnails.queueRequest(client, request)
    await store.markThumbnailsRequested(db, info.id)
    return True


async def collectSheets(pool, client) -> Dict[str, int]:
    """Store the outcome of every finished sheet request."""
    counts = {"done": 0, "failed": 0}
    for result in await thumbnails.takeResults(client):
        fileId = result.get("fileId")
        if not isinstance(fileId, int):
            continue
        exists = await pool.fetchval("SELECT 1 FROM media_files WHERE id = $1", fileId)
        if not exists:
            continue
        if result.get("status") == "done" and result.get("sheetCount"):
            layout = thumbnails.SheetLayout(**result["layout"])
            await store.saveThumbnails(
                pool, fileId, layout, int(result["sheetCount"]), result["key"], result.get("fileSize")
            )
            counts["done"] += 1
            logger.info(
                f"Thumbnails of file {fileId} took {result.get('seconds')} seconds on the "
                f"{'GPU' if result.get('gpu') else 'CPU'}"
            )
        else:
            await store.markThumbnailsFailed(pool, fileId, str(result.get("error") or "Unknown failure"))
            counts["failed"] += 1
    return counts


async def pruneSheets(pool, client) -> bool:
    """Ask the stream service to drop sheet folders no row names, once per PRUNE_INTERVAL_SECONDS."""
    if not await client.set(PRUNE_MARKER_KEY, str(time.time()), nx=True, ex=PRUNE_INTERVAL_SECONDS):
        return False
    await thumbnails.queueRequest(client, {"type": thumbnails.REQUEST_PRUNE, "keep": await store.thumbnailKeys(pool)})
    return True


# Passes


async def runPass(pool, client, budgetSeconds: float, force: bool = False, decisionOf=None) -> Dict[str, Any]:
    """The automatic pass, see the module docstring. force runs it while media analysis is off."""
    deadline = time.monotonic() + budgetSeconds
    summary: Dict[str, Any] = {"status": "ok", "analyzed": 0, "failed": 0, "requested": 0}
    if client is not None:
        summary["sheets"] = await collectSheets(pool, client)
    async with pool.acquire() as conn:
        enabled = await settings.analysisEnabled(conn)
        decision = await governor.current(client, conn)
    if not enabled and not force:
        summary["status"] = "off"
        return summary
    if decision.paused:
        summary["status"] = "paused for playback"
        return summary
    if client is not None:
        await pruneSheets(pool, client)
        queued = await thumbnails.queuedCount(client)
        if queued < decision.serverSlots:
            for info in await store.thumbnailCandidates(pool, decision.serverSlots - queued):
                if await requestSheets(pool, client, info, SCHEDULED_REQUEST_SECONDS):
                    summary["requested"] += 1
    summary["loudness"] = {"measured": 0, "failed": 0}
    while time.monotonic() < deadline:
        batch = await store.candidates(pool, PASS_BATCH)
        streams = await loudness.candidates(pool, PASS_BATCH)
        if not batch and not streams:
            break
        status = "ok"
        if batch:
            # Whole-track fingerprints are only reused within a season, so a cache per batch stays small.
            cache = FingerprintCache()
            results, status = await governor.runWithSlots(
                client, KIND_ANALYSIS, batch, lambda info: analyzeFile(pool, info, cache), deadline, decisionOf
            )
            for result in results:
                summary["analyzed" if result["status"] == "analyzed" else "failed"] += 1
        if streams and status == "ok":
            results, status = await governor.runWithSlots(
                client, KIND_ANALYSIS, streams, lambda target: loudness.measure(pool, target), deadline, decisionOf
            )
            for result in results:
                summary["loudness"]["measured" if result["status"] == "measured" else "failed"] += 1
        if status == "paused":
            summary["status"] = "paused for playback"
            return summary
        if status == "budget":
            break
    return summary


async def analyzeItem(pool, client, mediaType: str, mediaId: int) -> Dict[str, Any]:
    """
    Analyze every file of one item now, measure the loudness of its audio tracks and ask for its
    sheets, whatever their state.
    """
    files = await store.filesOfItem(pool, mediaType, mediaId)
    cache = FingerprintCache()
    results = []
    for info in files:
        results.append(await analyzeFile(pool, info, cache))
        for target in await loudness.targetsOfFile(pool, info.id):
            await loudness.measure(pool, target)
        if client is not None:
            await requestSheets(pool, client, info, ON_DEMAND_REQUEST_SECONDS)
    return {"status": "ok", "files": len(files), "results": results}
