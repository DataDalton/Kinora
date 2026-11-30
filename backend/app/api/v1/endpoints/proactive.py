"""Proactive indexing settings and this month's progress, shown in Settings, Indexers."""

from typing import Dict

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from app.api.v1.endpoints.auth import require_permission
from app.db import get_db
from app.services import proactive

router = APIRouter()

PERMISSION = "system.settings"


@router.get("")
async def proactive_status(
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    result = await proactive.status(conn)
    from app.services.mesh import work

    split = await work.proactiveSplit(conn)
    result["mesh_members"] = split.members() if split else None
    return result


class ProactiveUpdate(BaseModel):
    enabled: bool
    counts: Dict[str, int]


@router.put("")
async def update_proactive(
    body: ProactiveUpdate,
    current_user=Depends(require_permission(PERMISSION)),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Turn proactive indexing on or off and set how many titles of each type it lists."""
    for kind, count in body.counts.items():
        if kind not in proactive.MAX_COUNTS:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{kind[:32]} is not a list type")
        if not 0 <= count <= proactive.MAX_COUNTS[kind]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"The {kind} list holds between 0 and {proactive.MAX_COUNTS[kind]} titles",
            )
    current = (await proactive.loadSettings(conn))["counts"]
    await proactive.saveSettings(conn, body.enabled, {**current, **body.counts})
    return {"success": True}
