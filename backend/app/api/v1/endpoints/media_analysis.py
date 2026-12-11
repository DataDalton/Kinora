"""
Media analysis routes under /media-analysis, for admins.

GET /status reports whether media analysis is on, what the background work governor allows
now, the files waiting for analysis and thumbnails, and the last pass.
POST /run starts a pass of video and music analysis now, whether media analysis is on or not.
GET /{mediaType}/{mediaId} lists the video files of a movie, show, anime, episode or anime
episode with every stored marker, the thumbnail sheet layout and the analysis state.
POST /{mediaType}/{mediaId} analyzes the item now, whether media analysis is on or not, and
makes its thumbnails again. Both still wait while live playback needs the room.
"""

from typing import Any, Dict, List, Literal

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, status

from app.api.v1.endpoints.auth import require_permission
from app.db import get_db
from app.schemas.user import UserWithPermissions
from app.core.cache import getCacheClient
from app.services.background import governor
from app.services.media_analysis import settings, store

router = APIRouter()

AnalyzedType = Literal["movie", "show", "anime", "episode", "anime_episode"]
PERMISSION = "system.settings"


def _stateSummary(state: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "analyzedAt": state.get("analyzed_at"),
        "error": state.get("error"),
        "peers": state.get("peer_count") or 0,
        "stale": bool(state.get("stale")),
        "thumbnailsRequestedAt": state.get("thumbnails_requested_at"),
        "thumbnailsError": state.get("thumbnails_error"),
    }


@router.get("/status")
async def analysisStatus(
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission(PERMISSION)),
) -> Dict[str, Any]:
    from app.tasks.jobs import lastTaskRun
    from app.tasks.media_analysis import BACKLOG_JOB_KEY

    try:
        client = await getCacheClient()
    except Exception:
        client = None
    decision = await governor.current(client, conn)
    try:
        lastRun = await lastTaskRun(BACKLOG_JOB_KEY)
    except Exception:
        lastRun = None
    return {
        "enabled": await settings.analysisEnabled(conn),
        "background": decision.publicState(),
        **await store.backlog(conn),
        "lastRun": lastRun,
    }


@router.post("/run", status_code=status.HTTP_202_ACCEPTED)
async def runNow(
    currentUser: UserWithPermissions = Depends(require_permission(PERMISSION)),
) -> Dict[str, Any]:
    from app.tasks import media_analysis as videoTasks
    from app.tasks import music_analysis as musicTasks

    videoTasks.queuePassNow()
    musicTasks.queuePassNow()
    return {"queued": True}


@router.get("/{mediaType}/{mediaId}")
async def itemAnalysis(
    mediaType: AnalyzedType,
    mediaId: int,
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission(PERMISSION)),
) -> Dict[str, Any]:
    files = await store.filesOfItem(conn, mediaType, mediaId)
    states = await store.analysisState(conn, [info.id for info in files])
    listed: List[Dict[str, Any]] = []
    for info in files:
        sheets = await store.thumbnailsFor(conn, info.id)
        listed.append(
            {
                "fileId": info.id,
                "path": info.path,
                "markers": await store.markersFor(conn, info.id),
                "thumbnails": (
                    {
                        "interval": sheets["interval_seconds"],
                        "columns": sheets["columns"],
                        "rows": sheets["rows"],
                        "tileWidth": sheets["tile_width"],
                        "tileHeight": sheets["tile_height"],
                        "sheetCount": sheets["sheet_count"],
                        "createdAt": sheets["created_at"],
                    }
                    if sheets
                    else None
                ),
                "analysis": _stateSummary(states.get(info.id) or {}),
            }
        )
    return {"mediaType": mediaType, "mediaId": mediaId, "files": listed}


@router.post("/{mediaType}/{mediaId}", status_code=status.HTTP_202_ACCEPTED)
async def analyzeNow(
    mediaType: AnalyzedType,
    mediaId: int,
    conn: asyncpg.Connection = Depends(get_db),
    currentUser: UserWithPermissions = Depends(require_permission(PERMISSION)),
) -> Dict[str, Any]:
    files = await store.filesOfItem(conn, mediaType, mediaId)
    if not files:
        raise HTTPException(status_code=404, detail="This item has no video file to analyze.")
    from app.tasks.media_analysis import queueItemAnalysis

    queueItemAnalysis(mediaType, mediaId)
    return {"queued": True, "files": len(files)}
