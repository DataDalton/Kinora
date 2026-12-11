"""
Device messages a browser sends over its realtime socket.

    {"type": "device_hello", "deviceId", "name", "kind", "capabilities"}
    {"type": "device_heartbeat", "deviceId"}
    {"type": "device_state", "deviceId", "state": {...}}
    {"type": "device_goodbye", "deviceId"}

A socket may hold MAX_DEVICES_PER_SOCKET devices and send SOCKET_MESSAGE_LIMIT device
messages per SOCKET_WINDOW_SECONDS. Messages past the limit are dropped. Heartbeats and state
updates for a device this socket did not register, or whose record expired, are answered with
device_unknown so the browser says hello again. A device registered from a sign-in session of
kind tv, such as one approved through device sign-in, is listed as a TV whatever kind its hello
names. The session kind is read once per socket, at its first hello. The account's sockets hear about changes
through remote_devices_changed and remote_device_state messages.
"""

import json
import logging
import time
from typing import Any, Dict, Iterable, Optional

from pydantic import ValidationError

from app.services.remote import presence

logger = logging.getLogger(__name__)

DEVICE_MESSAGE_TYPES = frozenset({"device_hello", "device_heartbeat", "device_state", "device_goodbye"})
MAX_DEVICES_PER_SOCKET = 4
SOCKET_MESSAGE_LIMIT = 60
SOCKET_WINDOW_SECONDS = 10


def isDeviceMessage(message: Any) -> bool:
    return isinstance(message, dict) and message.get("type") in DEVICE_MESSAGE_TYPES


def withinSocketBudget(sessionData: Dict[str, Any]) -> bool:
    """Count one device message on a socket. False once the socket used its budget for the window."""
    now = time.monotonic()
    windowStart, count = sessionData.get("remoteBudget", (now, 0))
    if now - windowStart >= SOCKET_WINDOW_SECONDS:
        windowStart, count = now, 0
    count += 1
    sessionData["remoteBudget"] = (windowStart, count)
    return count <= SOCKET_MESSAGE_LIMIT


async def reply(websocket, message: Dict[str, Any]) -> None:
    try:
        await websocket.send_text(json.dumps(message))
    except Exception as e:
        logger.debug(f"Could not answer a device message. {e}")


async def socketSessionKind(sessionData: Dict[str, Any]) -> Optional[str]:
    """The kind of the sign-in session a socket belongs to, read at its first hello and kept on the socket."""
    if "authSessionKind" in sessionData:
        return sessionData["authSessionKind"]
    authSessionId = sessionData.get("auth_session_id")
    kind: Optional[str] = None
    if authSessionId:
        from app.core.sessions import loadSessionKind
        from app.db import get_pool

        try:
            async with (await get_pool()).acquire() as conn:
                kind = await loadSessionKind(conn, authSessionId)
        except Exception as e:
            logger.debug(f"Could not read the kind of sign-in session {authSessionId}. {e}")
            return None
    sessionData["authSessionKind"] = kind
    return kind


async def announceChange(userId: int) -> None:
    from app.core.webtransport import webtransport_manager

    await webtransport_manager.send_to_user(userId, {"type": "remote_devices_changed"})


async def handleDeviceMessage(manager, socketId: str, websocket, message: Dict[str, Any]) -> None:
    """Act on one device message from a registered socket."""
    sessionData = manager.active_sessions.get(socketId)
    if sessionData is None or not withinSocketBudget(sessionData):
        return
    userId = sessionData["user_id"]
    authSessionId: Optional[str] = sessionData.get("auth_session_id")
    kind = message.get("type")
    deviceId = message.get("deviceId")

    try:
        if kind == "device_hello":
            try:
                hello = presence.DeviceHello.model_validate(message)
            except ValidationError:
                return
            if hello.kind != "tv" and await socketSessionKind(sessionData) == "tv":
                hello = hello.model_copy(update={"kind": "tv"})
            if not manager.attachDevice(socketId, hello.deviceId, MAX_DEVICES_PER_SOCKET):
                await reply(websocket, {"type": "device_refused", "deviceId": hello.deviceId})
                return
            record = await presence.registerDevice(userId, hello, socketId, authSessionId)
            if record is None:
                manager.detachDevice(socketId, hello.deviceId)
                await reply(websocket, {"type": "device_refused", "deviceId": hello.deviceId})
                return
            await reply(
                websocket,
                {
                    "type": "device_registered",
                    "deviceId": hello.deviceId,
                    "heartbeatSeconds": presence.HEARTBEAT_SECONDS,
                },
            )
            await announceChange(userId)
            return

        if not isinstance(deviceId, str) or deviceId not in manager.socketDevices(socketId):
            if isinstance(deviceId, str) and len(deviceId) <= 64:
                await reply(websocket, {"type": "device_unknown", "deviceId": deviceId})
            return

        if kind == "device_heartbeat":
            if not await presence.refreshDevice(userId, deviceId, authSessionId):
                await reply(websocket, {"type": "device_unknown", "deviceId": deviceId})
        elif kind == "device_state":
            try:
                state = presence.DeviceState.model_validate(message.get("state") or {})
            except ValidationError:
                return
            record = await presence.updateDeviceState(userId, deviceId, state)
            if record is None:
                await reply(websocket, {"type": "device_unknown", "deviceId": deviceId})
                return
            await manager.send_to_user(
                userId, {"type": "remote_device_state", "device": presence.publicDevice(record)}
            )
        elif kind == "device_goodbye":
            manager.detachDevice(socketId, deviceId)
            if await presence.removeDevice(userId, deviceId, socketId):
                await announceChange(userId)
    except Exception as e:
        logger.warning(f"Could not handle a {kind} message. {e}")


async def socketClosed(userId: int, socketId: str, deviceIds: Iterable[str]) -> None:
    """Remove the devices a closed socket registered and tell the account's other sockets."""
    removed = False
    for deviceId in deviceIds:
        try:
            removed = await presence.removeDevice(userId, deviceId, socketId) or removed
        except Exception as e:
            logger.debug(f"Could not remove device {deviceId} of a closed socket. {e}")
    if removed:
        try:
            await announceChange(userId)
        except Exception as e:
            logger.debug(f"Could not announce removed devices. {e}")


async def authSessionsRevoked(authSessionIds: Iterable[str]) -> None:
    """Remove the devices of revoked sign-in sessions and tell their accounts."""
    for userId in await presence.removeAuthSessionDevices(authSessionIds):
        await announceChange(userId)
