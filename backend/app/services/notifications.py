"""
In-app notification service.

Persists notifications to Postgres, pushes them to connected clients over the
WebSocket, and queues Web Push delivery to installed browsers. Producers: auto-recovery, VPN kill-switch, validation failures, and
port-forward drift. Downloads the automatic searches start are announced here too.
"""

import logging
from typing import Any, Dict, Optional

from app.core.clock import utcNowIso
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
REQUEST_DECISION = "request_decision"
APP_UPDATE = "app_update"
VALIDATION_FAILED = "validation_failed"
INDEXER_UNREACHABLE_PREFIX = "indexer_unreachable_"
TEMPLATE_BLOCKED_PREFIX = "template_blocked_"
MESH_PREFIX = "mesh_"
# A release players reported problems with, by file, see library_tie_ins.file_health.
FILE_HEALTH_PREFIX = "file_health_"
# Characters the type column holds. A longer type, such as one ending in a torrent hash, is cut there.
TYPE_LENGTH = 50
REQUEST_NEW = "request_new"
# A download or import that failed and one that stopped receiving data, by torrent hash.
DOWNLOAD_FAILED_PREFIX = "download_failed_"
DOWNLOAD_STALLED_PREFIX = "download_stalled_"
# A disk without room for downloads, by disk or folder, and a root folder that cannot be used, by id.
DISK_LOW_PREFIX = "disk_low_"
DISK_ROOM_PREFIX = "disk_room_"
FOLDER_PROBLEM_PREFIX = "folder_problem_"

NOTIFICATIONS_PATH = "/notifications"
DOWNLOADS_PATH = "/downloads"
REQUESTS_PATH = "/requests"
FOLDERS_PATH = "/settings?section=root-folders"
SYSTEM_STATUS_PATH = "/settings?section=system-status"
HEALTH_PATH = "/settings/health"
# Types about the download client, which open the downloads page.
DOWNLOADS_PAGE_TYPES = frozenset({VPN_KILLSWITCH, VPN_RESTORED, PORT_DRIFT, AUTO_RECOVERY, VALIDATION_FAILED})
DOWNLOADS_PAGE_PREFIXES = (DOWNLOAD_FAILED_PREFIX, DOWNLOAD_STALLED_PREFIX)
FOLDERS_PAGE_PREFIXES = (DISK_LOW_PREFIX, DISK_ROOM_PREFIX, FOLDER_PROBLEM_PREFIX)

# Types that also appear as a toast, and how. Every other type stays in the bell only.
# Downloads have stopped for the first two, so they stay until dismissed and play the
# sound. An automatic download is worth seeing but needs nothing, so it is quiet.
TOAST_POLICY = {
    VPN_KILLSWITCH: {"persistent": True, "sound": True, "media": False},
    VALIDATION_FAILED: {"persistent": True, "sound": True, "media": False},
    NEW_DOWNLOAD: {"persistent": False, "sound": False, "media": True},
    REQUEST_DECISION: {"persistent": False, "sound": False, "media": True},
    REQUEST_NEW: {"persistent": False, "sound": False, "media": True},
}


def notificationUrl(notificationType: str, data: Optional[Dict[str, Any]]) -> str:
    """The page a notification opens. Its media item first, then the page its type belongs to."""
    data = data or {}
    # A download problem is dealt with on the downloads page, and a new request on the requests page.
    if notificationType.startswith(DOWNLOADS_PAGE_PREFIXES):
        return DOWNLOADS_PATH
    if notificationType == REQUEST_NEW:
        return REQUESTS_PATH
    if notificationType.startswith(FOLDERS_PAGE_PREFIXES):
        return FOLDERS_PATH
    itemPath = media_types.itemPath(data.get("media_type"), data.get("media_id"))
    if itemPath:
        return itemPath
    if notificationType in DOWNLOADS_PAGE_TYPES:
        return DOWNLOADS_PATH
    if notificationType == REQUEST_DECISION:
        return REQUESTS_PATH
    if notificationType == APP_UPDATE:
        return SYSTEM_STATUS_PATH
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
    conn=None,
) -> Optional[Dict[str, Any]]:
    """
    Create a notification (persist + push). When dedup_window_seconds is set, a
    notification of the same type created within that window is skipped so a
    recurring condition does not spam the list. A caller that holds a connection passes
    it as conn, so storing the notification takes no second one.
    """
    type = type[:TYPE_LENGTH]
    try:
        db = conn if conn is not None else await get_pool()
        if dedup_window_seconds:
            existing = await db.fetchval(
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

        row = await db.fetchrow(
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

    await _queueWebPush(notification, conn)

    return notification


async def raiseCondition(
    conn,
    key: str,
    title: str,
    message: str,
    severity: str = SEVERITY_WARNING,
    data: Optional[Dict[str, Any]] = None,
    detail: Optional[int] = None,
) -> bool:
    """
    Announce a problem that lasts, such as a full disk, once until clearCondition ends it. key
    names the problem and is the notification's type. detail is a number the check that ends it
    needs, such as the bytes a download asked for. Returns whether this call announced it.
    """
    try:
        raised = await conn.fetchval(
            "INSERT INTO raised_conditions (key, detail) VALUES ($1, $2) ON CONFLICT (key) DO NOTHING RETURNING key",
            key,
            detail,
        )
        if raised is None:
            return False
        await create_notification(key, title, message, severity, data, conn=conn)
        return True
    except Exception as e:
        logger.warning(f"Could not announce {key}. {e}")
        return False


async def clearCondition(conn, key: str) -> None:
    """End a raised problem, so it is announced again when it comes back."""
    await conn.execute("DELETE FROM raised_conditions WHERE key = $1", key)


async def notifyUser(
    userId: int,
    noticeId: int,
    type: str,
    title: str,
    message: Optional[str] = None,
    severity: str = SEVERITY_INFO,
    data: Optional[Dict[str, Any]] = None,
    conn=None,
) -> Dict[str, Any]:
    """
    Send a notice to one user. The stored list is shared by everyone who manages
    downloads, so a personal notice is not stored there. It goes to the user's open pages
    as a toast and to their devices as a push. noticeId tells one notice of a type from
    another, so two open tabs show it once. Never raises.
    """
    payload = {**(data or {}), "recipient_user_id": userId}
    notification = {
        # Negative, so it never collides with the id of a stored notification.
        "id": -abs(int(noticeId)),
        "type": type,
        "severity": severity,
        "title": title,
        "message": message,
        "data": payload,
        "read": False,
        "created_at": utcNowIso(),
        "url": notificationUrl(type, payload),
        "toast": TOAST_POLICY.get(type),
    }
    try:
        from app.core.webtransport import webtransport_manager

        await webtransport_manager.send_to_user(
            userId, {"type": "notification", "notification": notification, "timestamp": utcNowIso()}
        )
    except Exception as e:
        logger.debug(f"Failed to push the notice to user {userId}. {e}")
    await _queueWebPush(notification, conn)
    return notification


async def announceDownload(conn, mediaType: str, mediaId: int, torrentHash: str, upgrade: bool = False) -> None:
    """
    Announce a download an automatic or queued search started, the way the RSS monitor
    announces its own. The title names the item, and the message is the release. Never raises.
    """
    try:
        mediaTypeInfo = media_types.BY_KEY.get(mediaType)
        if mediaTypeInfo is None:
            return
        posterColumn = "COALESCE(cover_medium, cover)" if mediaType == "album" else "poster_path"
        item = await conn.fetchrow(
            f"SELECT title, {posterColumn} AS poster FROM {mediaTypeInfo.table} WHERE id = $1", mediaId
        )
        release = await conn.fetchval(
            "SELECT torrent_title FROM download_history WHERE torrent_hash = $1", torrentHash
        )
        if not item:
            return
        verb = "Downloading a better version of" if upgrade else "Downloading"
        await create_notification(
            type=NEW_DOWNLOAD,
            title=f"{verb} {item['title']}",
            message=release,
            severity=SEVERITY_INFO,
            data={"media_type": mediaType, "media_id": mediaId, "poster": item["poster"]},
            conn=conn,
        )
    except Exception as e:
        logger.warning(f"Could not announce the download of {mediaType} {mediaId}. {e}")


async def _queueWebPush(notification: Dict[str, Any], conn=None) -> None:
    """
    Hand the notification to the Web Push worker task. Skipped when no device has push
    enabled, so instances without subscriptions never enqueue anything. The check reads
    through conn when the caller holds one.
    """
    try:
        from app.services.web_push import hasEnabledSubscriptions

        if not await hasEnabledSubscriptions(conn if conn is not None else await get_pool()):
            return

        from app.tasks.push_delivery import deliverPushNotification

        deliverPushNotification.delay(notification)
    except Exception as e:
        logger.debug(f"Failed to queue Web Push for notification {notification.get('id')}. {e}")
