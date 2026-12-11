"""
Play on another device, under /remote.

GET /devices lists the account's open players and Watch mode tabs with what each is playing.
POST /devices/{deviceId}/command sends one of them a command over its realtime socket. Both
only ever read and address devices of the signed-in account, and devices registered with a
sign-in session that has since been revoked are left out and removed.
"""

import logging
from typing import Any, Dict, List

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Path, status
from fastapi.responses import JSONResponse

from app.api.v1.endpoints.auth import get_current_user
from app.api.v1.endpoints.playback import requirePlay
from app.core.auth_cache import getCachedAuthState
from app.core.sessions import isSessionActive
from app.db import get_db
from app.schemas.user import UserWithPermissions
from app.services.remote import commands, presence

logger = logging.getLogger(__name__)

router = APIRouter()


async def activeDeviceRecords(conn: asyncpg.Connection, user: UserWithPermissions) -> List[Dict[str, Any]]:
    """The account's device records whose sign-in session is still active. The others are removed."""
    records = await presence.listDeviceRecords(user.id)
    states: Dict[str, bool] = {}
    active = []
    for record in records:
        authSessionId = record.get("authSessionId")
        if authSessionId:
            if authSessionId not in states:
                _, cachedState = await getCachedAuthState(user.username, authSessionId)
                states[authSessionId] = await isSessionActive(conn, authSessionId, user.id, cachedState)
            if not states[authSessionId]:
                await presence.removeDevice(user.id, record["deviceId"])
                continue
        active.append(record)
    return active


@router.get("/devices")
async def listDevices(
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    """The account's devices, most recently updated first."""
    records = await activeDeviceRecords(conn, currentUser)
    records.sort(key=lambda record: record.get("updatedAt") or 0, reverse=True)
    return [presence.publicDevice(record) for record in records]


@router.post("/devices/{deviceId}/command", status_code=status.HTTP_202_ACCEPTED)
async def sendCommand(
    body: commands.RemoteCommand,
    deviceId: str = Path(..., pattern=presence.DEVICE_ID_PATTERN),
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Send a command to one of the account's devices. 404 when the account has no such device."""
    records = {record["deviceId"]: record for record in await activeDeviceRecords(conn, currentUser)}
    target = records.get(deviceId)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="That device is no longer available.")
    if body.command == "load":
        requirePlay(currentUser, body.mediaType)
    try:
        await commands.countCommand(currentUser.id)
    except commands.CommandRateLimited as limited:
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content={"detail": "Too many remote commands. Wait a moment and try again."},
            headers={"Retry-After": str(limited.retryAfter)},
        )
    sender = records.get(body.fromDeviceId) if body.fromDeviceId else None
    await commands.deliverCommand(currentUser.id, deviceId, body, sender["name"] if sender else None)
    return {"sent": True, "deviceId": deviceId}
