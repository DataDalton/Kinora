"""
Realtime messages to the browser WebSockets each API process holds.

Every message is published on the REALTIME_CHANNEL Dragonfly channel, and every API process
runs listen(), which forwards what arrives to the sockets it holds. A message sent from a
Celery worker or another API process therefore reaches every open socket. When Dragonfly
cannot be reached the message goes to the sockets of the sending process only.
"""

import asyncio
import json
import logging
import time
from typing import Any, Dict, FrozenSet, Optional, Set, Tuple

from app.core.clock import utcNowIso, utcNowNaive

logger = logging.getLogger(__name__)

REALTIME_CHANNEL = "kinora:realtime"
# Permission a socket's user needs to receive in-app notifications.
NOTIFICATION_PERMISSION = "system.downloads"
# Wait before subscribing again after the Dragonfly connection drops.
RESUBSCRIBE_DELAY_SECONDS = 5
# How long an account's active state and permissions are reused before delivery reads them again.
PERMISSION_CACHE_SECONDS = 10


async def accountPermissions(userId: int) -> Optional[Set[str]]:
    """The expanded permissions of an active account, or None when it is missing or disabled."""
    from app.core.permissions import getUserPermissions
    from app.db import get_pool

    async with (await get_pool()).acquire() as conn:
        if not await conn.fetchval("SELECT is_active FROM users WHERE id = $1", userId):
            return None
        return await getUserPermissions(conn, userId)


class WebTransportManager:
    """
    Connection manager for the realtime WebSockets of this process. Messages are addressed to
    one user, to every user holding a permission, or to everyone. Each delivery checks the
    account's current active state and permissions, read from the database at most once per
    PERMISSION_CACHE_SECONDS per user.
    """

    def __init__(self):
        self.active_sessions: Dict[str, Any] = {}
        self.user_sessions: Dict[int, Set[str]] = {}
        # userId to (monotonic read time, permissions or None for a missing or disabled account).
        self.permissionCache: Dict[int, Tuple[float, Optional[FrozenSet[str]]]] = {}

    async def readPermissions(self, userId: int) -> Optional[FrozenSet[str]]:
        """Read an account's permissions from the database and cache them. None for a missing or disabled account."""
        permissions = await accountPermissions(userId)
        value = frozenset(permissions) if permissions is not None else None
        self.permissionCache[userId] = (time.monotonic(), value)
        return value

    async def currentPermissions(self, userId: int) -> Optional[FrozenSet[str]]:
        """An account's permissions from the cache while fresh, otherwise read again."""
        cached = self.permissionCache.get(userId)
        if cached is not None and time.monotonic() - cached[0] < PERMISSION_CACHE_SECONDS:
            return cached[1]
        return await self.readPermissions(userId)

    async def connect(self, session_id: str, user_id: int, session) -> bool:
        """
        Register a WebSocket for a user when the account exists and is active. A socket for a
        missing or disabled account is closed and not registered. Returns whether it was
        registered.
        """
        try:
            permissions = await self.readPermissions(user_id)
        except Exception as e:
            logger.warning(f"Could not read the account of realtime user {user_id}. {e}")
            permissions = None
        if permissions is None:
            await session.close(code=1008, reason="Account is disabled")
            return False

        self.active_sessions[session_id] = {
            "user_id": user_id,
            "session": session,
            "connected_at": utcNowNaive(),
        }

        if user_id not in self.user_sessions:
            self.user_sessions[user_id] = set()
        self.user_sessions[user_id].add(session_id)
        return True

    async def disconnect(self, session_id: str) -> None:
        """
        Remove a WebSocket session. The user's cached permissions go with their last session.
        """
        if session_id in self.active_sessions:
            user_id = self.active_sessions[session_id]["user_id"]
            del self.active_sessions[session_id]

            if user_id in self.user_sessions:
                self.user_sessions[user_id].discard(session_id)
                if not self.user_sessions[user_id]:
                    del self.user_sessions[user_id]
                    self.permissionCache.pop(user_id, None)

    async def closeSession(self, sessionId: str, reason: str) -> None:
        """Close a socket whose account was disabled or removed and forget the session."""
        sessionData = self.active_sessions.get(sessionId)
        if sessionData is None:
            return
        try:
            await sessionData["session"].close(code=1008, reason=reason)
        except Exception as e:
            logger.debug(f"Realtime session {sessionId} was already closed. {e}")
        await self.disconnect(sessionId)

    async def deliverLocal(self, envelope: Dict[str, Any]) -> int:
        """
        Send a published envelope to the matching sockets of this process as one text frame each.
        A socket goes only to an active account holding the envelope's permission, checked at
        delivery. Sockets of disabled accounts are closed and sockets that fail are dropped.
        Returns the number of sockets written to.
        """
        userId = envelope.get("userId")
        permission = envelope.get("permission")
        messageJson = json.dumps(envelope["message"])
        sessionIds = list(self.user_sessions.get(userId, ())) if userId is not None else list(self.active_sessions)
        delivered = 0
        failed = []
        disabled = []
        for sessionId in sessionIds:
            sessionData = self.active_sessions.get(sessionId)
            if sessionData is None:
                continue
            try:
                permissions = await self.currentPermissions(sessionData["user_id"])
            except Exception as e:
                logger.warning(f"Could not read the account of realtime user {sessionData['user_id']}. {e}")
                continue
            if permissions is None:
                disabled.append(sessionId)
                continue
            if permission is not None and permission not in permissions:
                continue
            try:
                await sessionData["session"].send_text(messageJson)
                delivered += 1
            except Exception as e:
                logger.debug(f"Dropping realtime session {sessionId} after a failed send. {e}")
                failed.append(sessionId)
        for sessionId in failed:
            await self.disconnect(sessionId)
        for sessionId in disabled:
            await self.closeSession(sessionId, "Account is disabled")
        return delivered

    async def publish(
        self, message: Dict[str, Any], userId: Optional[int] = None, permission: Optional[str] = None
    ) -> None:
        """Publish a message to every API process, or deliver it here when Dragonfly is unreachable."""
        envelope = {"userId": userId, "permission": permission, "message": message}
        from app.core.cache import getCacheClient

        try:
            client = await getCacheClient()
            if client is not None:
                await client.publish(REALTIME_CHANNEL, json.dumps(envelope))
                return
        except Exception as e:
            logger.debug(f"Realtime publish failed, delivering to this process only. {e}")
        await self.deliverLocal(envelope)

    async def listen(self) -> None:
        """
        Forward every message published on REALTIME_CHANNEL to this process's sockets until
        cancelled. A dropped Dragonfly connection is subscribed again after a short wait.
        """
        from app.core.cache import getCacheClient

        while True:
            pubsub = None
            try:
                client = await getCacheClient()
                if client is None:
                    await asyncio.sleep(RESUBSCRIBE_DELAY_SECONDS)
                    continue
                pubsub = client.pubsub()
                await pubsub.subscribe(REALTIME_CHANNEL)
                async for item in pubsub.listen():
                    if item.get("type") != "message":
                        continue
                    try:
                        envelope = json.loads(item["data"])
                    except TypeError, ValueError:
                        continue
                    if isinstance(envelope, dict) and isinstance(envelope.get("message"), dict):
                        await self.deliverLocal(envelope)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.warning(f"Realtime subscription to Dragonfly dropped, subscribing again. {e}")
                await asyncio.sleep(RESUBSCRIBE_DELAY_SECONDS)
            finally:
                if pubsub is not None:
                    try:
                        await pubsub.aclose()
                    except Exception:
                        pass

    async def send_to_user(self, user_id: int, message: Dict[str, Any]) -> None:
        """
        Send message to all sessions of a specific user, in any API process
        """
        await self.publish(message, userId=user_id)

    async def broadcast(self, message: Dict[str, Any], permission: Optional[str] = None) -> None:
        """
        Send message to every session in every API process, or only to users holding permission
        """
        await self.publish(message, permission=permission)

    async def deliverDownloadMessage(self, userId: Optional[int], message: Dict[str, Any]) -> None:
        """
        Send a download activity message to one user, or with no user to every user allowed to
        see downloads. Background tasks pass no user, since they hold no sockets of their own.
        """
        if userId is None:
            await self.broadcast(message, permission=NOTIFICATION_PERMISSION)
        else:
            await self.send_to_user(userId, message)

    async def broadcast_notification(self, notification: Dict[str, Any]) -> None:
        """
        Push a persisted in-app notification to every user allowed to read notifications
        """
        await self.broadcast(
            {"type": "notification", "notification": notification, "timestamp": utcNowIso()},
            permission=NOTIFICATION_PERMISSION,
        )

    async def send_download_update(
        self, user_id: Optional[int], torrent_hash: str, progress: float, speed: int
    ) -> None:
        """
        Send download progress update to user
        """
        await self.deliverDownloadMessage(
            user_id,
            {
                "type": "download_progress",
                "torrent_hash": torrent_hash,
                "progress": progress,
                "download_speed": speed,
                "timestamp": utcNowIso(),
            },
        )

    async def send_media_added(self, user_id: int, media_type: str, media_id: int, title: str) -> None:
        """
        Notify user that media was added to library
        """
        await self.send_to_user(
            user_id,
            {
                "type": "media_added",
                "media_type": media_type,
                "media_id": media_id,
                "title": title,
                "timestamp": utcNowIso(),
            },
        )

    async def send_search_complete(self, user_id: int, query: str, results_count: int) -> None:
        """
        Notify user that search is complete
        """
        await self.send_to_user(
            user_id,
            {
                "type": "search_complete",
                "query": query,
                "results_count": results_count,
                "timestamp": utcNowIso(),
            },
        )

    async def send_validation_update(
        self,
        user_id: Optional[int],
        torrent_hash: str,
        step: str,
        report: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        Send a torrent validation step update to user
        """
        await self.deliverDownloadMessage(
            user_id,
            {
                "type": "validation_update",
                "torrent_hash": torrent_hash,
                "step": step,
                "report": report,
                "timestamp": utcNowIso(),
            },
        )

    async def send_vpn_alert(
        self,
        user_id: Optional[int],
        severity: str,
        message: str,
    ) -> None:
        """
        Send a VPN connection-safety alert to user
        """
        await self.deliverDownloadMessage(
            user_id,
            {
                "type": "vpn_alert",
                "severity": severity,
                "message": message,
                "timestamp": utcNowIso(),
            },
        )

    async def send_notification(self, user_id: int, notification: Dict[str, Any]) -> None:
        """
        Push a persisted in-app notification to one user, when that user may read notifications
        """
        await self.publish(
            {"type": "notification", "notification": notification, "timestamp": utcNowIso()},
            userId=user_id,
            permission=NOTIFICATION_PERMISSION,
        )

    async def send_download_complete(self, user_id: Optional[int], media_id: int, media_type: str, title: str) -> None:
        """
        Notify user that download completed
        """
        await self.deliverDownloadMessage(
            user_id,
            {
                "type": "download_complete",
                "media_id": media_id,
                "media_type": media_type,
                "title": title,
                "timestamp": utcNowIso(),
            },
        )

    async def send_rss_update(self, user_id: Optional[int], new_releases_count: int) -> None:
        """
        Notify user of new RSS releases
        """
        await self.deliverDownloadMessage(
            user_id,
            {
                "type": "rss_update",
                "new_releases": new_releases_count,
                "timestamp": utcNowIso(),
            },
        )

    async def send_transcoding_progress(
        self,
        user_id: int,
        job_id: int,
        progress: float,
        fps: float,
        speed: str,
        frame: int,
        bitrate: str,
    ) -> None:
        """
        Send transcoding progress update to user
        """
        await self.send_to_user(
            user_id,
            {
                "type": "transcoding_progress",
                "job_id": job_id,
                "progress": progress,
                "fps": fps,
                "speed": speed,
                "frame": frame,
                "bitrate": bitrate,
                "timestamp": utcNowIso(),
            },
        )

    async def send_transcoding_complete(
        self,
        user_id: int,
        job_id: int,
        media_title: str,
        success: bool,
        error_message: str = None,
    ) -> None:
        """
        Notify user that transcoding completed
        """
        await self.send_to_user(
            user_id,
            {
                "type": "transcoding_complete",
                "job_id": job_id,
                "media_title": media_title,
                "success": success,
                "error_message": error_message,
                "timestamp": utcNowIso(),
            },
        )

    def get_active_users(self) -> Set[int]:
        """
        Get set of currently connected user IDs
        """
        return set(self.user_sessions.keys())

    def get_session_count(self) -> int:
        """
        Get total number of active sessions
        """
        return len(self.active_sessions)

    def get_user_session_count(self, user_id: int) -> int:
        """
        Get number of active sessions for a user
        """
        return len(self.user_sessions.get(user_id, set()))


webtransport_manager = WebTransportManager()
