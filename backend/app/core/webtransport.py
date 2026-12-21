"""
Realtime messages to the browser WebSockets each API process holds.

Every message is published on the REALTIME_CHANNEL Dragonfly channel, and every API process
runs listen(), which forwards what arrives to the sockets it holds. A message sent from a
Celery worker or another API process therefore reaches every open socket. When Dragonfly
cannot be reached the message goes to the sockets of the sending process only.

One delivery reads the permissions of every account it needs that are not cached in one
query, and writes to its sockets at the same time, each write bounded by SEND_TIMEOUT_SECONDS.
A socket that cannot take a message in that time is closed, so a stalled client never holds
up the messages of everyone else.
"""

import asyncio
import json
import logging
import time
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple

from app.core.clock import utcNowIso, utcNowNaive

logger = logging.getLogger(__name__)

REALTIME_CHANNEL = "kinora:realtime"
# Permission a socket's user needs to receive in-app notifications.
NOTIFICATION_PERMISSION = "system.downloads"
# Wait before subscribing again after the Dragonfly connection drops.
RESUBSCRIBE_DELAY_SECONDS = 5
# How long an account's active state and permissions are reused before delivery reads them again.
PERMISSION_CACHE_SECONDS = 10
# Longest wait for one socket to take a message before it is closed.
SEND_TIMEOUT_SECONDS = 10
# Longest wait for a stalled socket to close.
CLOSE_TIMEOUT_SECONDS = 2


async def accountPermissionsMany(userIds: List[int], conn=None) -> Dict[int, Optional[Set[str]]]:
    """
    The expanded permissions of each account, read in one query. None for an account that is
    missing or disabled. A caller that holds a connection passes it as conn, so the read takes
    no second one.
    """
    from app.core.permissions import expandPermissions
    from app.db import get_pool

    if not userIds:
        return {}
    rows = await (conn if conn is not None else await get_pool()).fetch(
        """
        SELECT u.id, u.is_active,
               array_agg(DISTINCT pgp.permission_name) FILTER (WHERE pgp.permission_name IS NOT NULL) AS names
        FROM users u
        LEFT JOIN user_groups ug ON ug.user_id = u.id
        LEFT JOIN permission_group_permissions pgp ON pgp.group_id = ug.group_id
        WHERE u.id = ANY($1::int[])
        GROUP BY u.id, u.is_active
        """,
        list(userIds),
    )
    found: Dict[int, Optional[Set[str]]] = {userId: None for userId in userIds}
    for row in rows:
        if row["is_active"]:
            found[row["id"]] = expandPermissions(set(row["names"] or []))
    return found


async def accountPermissions(userId: int, conn=None) -> Optional[Set[str]]:
    """The expanded permissions of an active account, or None when it is missing or disabled."""
    return (await accountPermissionsMany([userId], conn)).get(userId)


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
        return (await self.readPermissionsMany([userId]))[userId]

    async def readPermissionsMany(self, userIds: List[int]) -> Dict[int, Optional[FrozenSet[str]]]:
        """Read the permissions of several accounts in one query and cache them."""
        read = await accountPermissionsMany(list(userIds))
        now = time.monotonic()
        values: Dict[int, Optional[FrozenSet[str]]] = {}
        for userId in userIds:
            permissions = read.get(userId)
            values[userId] = frozenset(permissions) if permissions is not None else None
            self.permissionCache[userId] = (now, values[userId])
        return values

    async def permissionsOf(self, userIds: List[int]) -> Dict[int, Optional[FrozenSet[str]]]:
        """The permissions of each account, cached ones while fresh and the rest read in one query."""
        now = time.monotonic()
        values: Dict[int, Optional[FrozenSet[str]]] = {}
        stale = []
        for userId in dict.fromkeys(userIds):
            cached = self.permissionCache.get(userId)
            if cached is not None and now - cached[0] < PERMISSION_CACHE_SECONDS:
                values[userId] = cached[1]
            else:
                stale.append(userId)
        if stale:
            values.update(await self.readPermissionsMany(stale))
        return values

    async def connect(self, session_id: str, user_id: int, session, authSessionId: Optional[str] = None) -> bool:
        """
        Register a WebSocket for a user when the account exists and is active. A socket for a
        missing or disabled account is closed and not registered. authSessionId is the sign-in
        session the socket's token belongs to, so revoking that session closes the socket.
        Returns whether it was registered.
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
            "auth_session_id": authSessionId,
            # Ids of the play-on devices this socket registered.
            "devices": set(),
        }

        if user_id not in self.user_sessions:
            self.user_sessions[user_id] = set()
        self.user_sessions[user_id].add(session_id)
        return True

    async def disconnect(self, session_id: str) -> None:
        """
        Remove a WebSocket session. The user's cached permissions go with their last session,
        and the play-on devices the socket registered are removed.
        """
        if session_id in self.active_sessions:
            user_id = self.active_sessions[session_id]["user_id"]
            devices = list(self.active_sessions[session_id].get("devices") or ())
            del self.active_sessions[session_id]

            if user_id in self.user_sessions:
                self.user_sessions[user_id].discard(session_id)
                if not self.user_sessions[user_id]:
                    del self.user_sessions[user_id]
                    self.permissionCache.pop(user_id, None)

            if devices:
                from app.services.remote.messages import socketClosed

                await socketClosed(user_id, session_id, devices)

    def attachDevice(self, sessionId: str, deviceId: str, limit: int) -> bool:
        """Record that a socket registered a play-on device. False when the socket already holds limit others."""
        sessionData = self.active_sessions.get(sessionId)
        if sessionData is None:
            return False
        devices = sessionData.setdefault("devices", set())
        if deviceId not in devices and len(devices) >= limit:
            return False
        devices.add(deviceId)
        return True

    def detachDevice(self, sessionId: str, deviceId: str) -> None:
        sessionData = self.active_sessions.get(sessionId)
        if sessionData is not None:
            sessionData.setdefault("devices", set()).discard(deviceId)

    def socketDevices(self, sessionId: str) -> Set[str]:
        """The play-on device ids a socket registered."""
        sessionData = self.active_sessions.get(sessionId)
        return set(sessionData.get("devices") or ()) if sessionData is not None else set()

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

    async def closeAuthSessionsLocal(self, authSessionIds: List[str]) -> None:
        """Close the sockets of this process opened with a token of one of the given sign-in sessions."""
        targets = set(authSessionIds)
        for sessionId, sessionData in list(self.active_sessions.items()):
            if sessionData.get("auth_session_id") in targets:
                await self.closeSession(sessionId, "Signed out")

    async def closeAuthSessions(self, authSessionIds: List[str]) -> None:
        """Close the sockets of revoked sign-in sessions in every API process."""
        if not authSessionIds:
            return
        from app.core.cache import getCacheClient
        from app.services.remote.messages import authSessionsRevoked

        try:
            await authSessionsRevoked(list(authSessionIds))
        except Exception as e:
            logger.warning(f"Could not remove the play-on devices of revoked sessions. {e}")

        try:
            client = await getCacheClient()
            if client is not None:
                await client.publish(REALTIME_CHANNEL, json.dumps({"closeAuthSessions": list(authSessionIds)}))
                return
        except Exception as e:
            logger.debug(f"Realtime publish failed, closing sockets of this process only. {e}")
        await self.closeAuthSessionsLocal(list(authSessionIds))

    async def deliverLocal(self, envelope: Dict[str, Any]) -> int:
        """
        Send a published envelope to the matching sockets of this process as one text frame each.
        A socket goes only to an active account holding the envelope's permission, checked at
        delivery. An envelope naming a deviceId goes only to sockets of its user that registered
        that device. Sockets of disabled accounts are closed and sockets that fail are dropped.
        Returns the number of sockets written to.
        """
        userId = envelope.get("userId")
        permission = envelope.get("permission")
        deviceId = envelope.get("deviceId")
        if deviceId is not None and userId is None:
            return 0
        sessionIds = list(self.user_sessions.get(userId, ())) if userId is not None else list(self.active_sessions)
        targets = []
        for sessionId in sessionIds:
            sessionData = self.active_sessions.get(sessionId)
            if sessionData is None:
                continue
            if deviceId is not None and deviceId not in (sessionData.get("devices") or ()):
                continue
            targets.append((sessionId, sessionData))
        if not targets:
            return 0
        try:
            permissionsByUser = await self.permissionsOf([sessionData["user_id"] for _id, sessionData in targets])
        except Exception as e:
            logger.warning(f"Could not read the accounts of realtime users. {e}")
            return 0
        messageJson = json.dumps(envelope["message"])
        sending = []
        disabled = []
        for sessionId, sessionData in targets:
            permissions = permissionsByUser.get(sessionData["user_id"])
            if permissions is None:
                disabled.append(sessionId)
            elif permission is None or permission in permissions:
                sending.append((sessionId, sessionData["session"]))
        results = await asyncio.gather(*(self._send(session, messageJson) for _id, session in sending))
        failed = [sessionId for (sessionId, _session), sent in zip(sending, results) if not sent]
        for sessionId in failed:
            await self.disconnect(sessionId)
        for sessionId in disabled:
            await self.closeSession(sessionId, "Account is disabled")
        return len(sending) - len(failed)

    @staticmethod
    async def _send(session, messageJson: str) -> bool:
        """Write one message to a socket. False when it failed or took longer than SEND_TIMEOUT_SECONDS."""
        try:
            await asyncio.wait_for(session.send_text(messageJson), SEND_TIMEOUT_SECONDS)
            return True
        except asyncio.TimeoutError:
            logger.debug("Closing a realtime socket that did not take a message in time")
            try:
                await asyncio.wait_for(session.close(code=1013, reason="Too slow"), CLOSE_TIMEOUT_SECONDS)
            except Exception:
                pass
            return False
        except Exception as e:
            logger.debug(f"Dropping a realtime socket after a failed send. {e}")
            return False

    async def publish(
        self,
        message: Dict[str, Any],
        userId: Optional[int] = None,
        permission: Optional[str] = None,
        deviceId: Optional[str] = None,
    ) -> None:
        """Publish a message to every API process, or deliver it here when Dragonfly is unreachable."""
        envelope = {"userId": userId, "permission": permission, "message": message}
        if deviceId is not None:
            envelope["deviceId"] = deviceId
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
                    if isinstance(envelope, dict) and isinstance(envelope.get("closeAuthSessions"), list):
                        await self.closeAuthSessionsLocal([str(value) for value in envelope["closeAuthSessions"]])
                    elif isinstance(envelope, dict) and isinstance(envelope.get("message"), dict):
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

    async def publishToDevice(self, userId: int, deviceId: str, message: Dict[str, Any]) -> None:
        """Send a message to the sockets of one user that registered deviceId, in any API process."""
        await self.publish(message, userId=userId, deviceId=deviceId)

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
