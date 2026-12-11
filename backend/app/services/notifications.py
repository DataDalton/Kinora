"""
In-app notification service.

Persists notifications to Postgres, pushes them to connected clients over the
WebSocket, and queues Web Push delivery to installed browsers. Producers: auto-recovery, VPN kill-switch, validation failures, and
port-forward drift.
"""

import logging
from typing import Any, Dict, Optional

from app.db import get_pool
from app.services import media_types

logger = logging.getLogger(__name__)

# Severity levels: info | success | warning | error
SEVERITY_INFO = "info"
SEVERITY_SUCCESS = "success"
SEVERITY_WARNING = "warning"
SEVERITY_ERROR = "error"

# Notification types. Types built from a prefix carry the item they are about, so one
# indexer or one search never collapses another's notification.
NEW_DOWNLOAD = "new_download"
VPN_KILLSWITCH = "vpn_killswitch"
VPN_RESTORED = "vpn_restored"
PORT_DRIFT = "port_drift"
AUTO_RECOVERY = "auto_recovery"
VALIDATION_FAILED = "validation_failed"
INDEXER_UNREACHABLE_PREFIX = "indexer_unreachable_"
TEMPLATE_BLOCKED_PREFIX = "template_blocked_"
MESH_PREFIX = "mesh_"
# A release players reported problems with, by file, see library_tie_ins.file_health.
FILE_HEALTH_PREFIX = "file_health_"

NOTIFICATIONS_PATH = "/notifications"
DOWNLOADS_PATH = "/downloads"
HEALTH_PATH = "/settings/health"
# Types about the download client, which open the downloads page.
DOWNLOADS_PAGE_TYPES = frozenset({VPN_KILLSWITCH, VPN_RESTORED, PORT_DRIFT, AUTO_RECOVERY, VALIDATION_FAILED})

# Types that also appear as a toast, and how. Every other type stays in the bell only.
# Downloads have stopped for the first two, so they stay until dismissed and play the
# sound. An automatic download is worth seeing but needs nothing, so it is quiet.
TOAST_POLICY = {
    VPN_KILLSWITCH: {"persistent": True, "sound": True, "media": False},
    VALIDATION_FAILED: {"persistent": True, "sound": True, "media": False},
    NEW_DOWNLOAD: {"persistent": False, "sound": False, "media": True},
}


def notificationUrl(notificationType: str, data: Optional[Dict[str, Any]]) -> str:
    """The page a notification opens. Its media item first, then the page its type belongs to."""
    data = data or {}
    itemPath = media_types.itemPath(data.get("media_type"), data.get("media_id"))
    if itemPath:
        return itemPath
    if notificationType in DOWNLOADS_PAGE_TYPES:
        return DOWNLOADS_PATH
    if notificationType.startswith(FILE_HEALTH_PREFIX):
        return HEALTH_PATH
    return NOTIFICATIONS_PATH


def _serialize(row: Dict[str, Any]) -> Dict[str, Any]:
    """A stored notification as clients receive it live, with its toast policy."""
    data = dict(row)
    created = data.get("created_at")
    if created is not None and hasattr(created, "isoformat"):
        data["created_at"] = created.isoformat()
    data["toast"] = TOAST_POLICY.get(data.get("type"))
    return data


async def create_notification(
    type: str,
    title: str,
    message: Optional[str] = None,
    severity: str = SEVERITY_INFO,
    data: Optional[Dict[str, Any]] = None,
    dedup_window_seconds: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    """
    Create a notification (persist + push). When dedup_window_seconds is set, a
    notification of the same type created within that window is skipped so a
    recurring condition does not spam the list.
    """
    try:
        pool = await get_pool()
        async with pool.acquire() as conn:
            if dedup_window_seconds:
                existing = await conn.fetchval(
                    """
                    SELECT 1 FROM notifications
                    WHERE type = $1 AND created_at > NOW() - ($2 * INTERVAL '1 second')
                    LIMIT 1
                    """,
                    type,
                    dedup_window_seconds,
                )
                if existing:
                    return None

            row = await conn.fetchrow(
                """
                INSERT INTO notifications (type, severity, title, message, data, url)
                VALUES ($1, $2, $3, $4, $5::jsonb, $6)
                RETURNING *
                """,
                type,
                severity,
                title,
                message,
                # The pool registers a jsonb codec, so the dict is passed directly.
                # json.dumps here would double-encode it into a JSON string scalar.
                data,
                notificationUrl(type, data),
            )
    except Exception as e:
        logger.warning(f"Failed to create notification '{title}': {e}")
        return None

    notification = _serialize(dict(row))

    try:
        from app.core.webtransport import webtransport_manager

        await webtransport_manager.broadcast_notification(notification)
    except Exception as e:
        logger.debug(f"Failed to push notification: {e}")

    await _queueWebPush(notification)

    return notification


async def _queueWebPush(notification: Dict[str, Any]) -> None:
    """
    Hand the notification to the Web Push worker task. Skipped when no device has push
    enabled, so instances without subscriptions never enqueue anything.
    """
    try:
        from app.services.web_push import hasEnabledSubscriptions

        pool = await get_pool()
        async with pool.acquire() as conn:
            if not await hasEnabledSubscriptions(conn):
                return

        from app.tasks.push_delivery import deliverPushNotification

        deliverPushNotification.delay(notification)
    except Exception as e:
        logger.debug(f"Failed to queue Web Push for notification {notification.get('id')}. {e}")
