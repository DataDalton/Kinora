"""
Notifications for invite mesh events.

Every notification type starts with mesh_, which the mesh push category in web_push matches,
so a user can turn them off in the notification preferences like every other category.
Each type also names the mesh and the member it is about, and create_notification skips a
type already created within its window, so one event notifies once however many records
or connections repeat it.

Events:
- a member joined, on the inviting instance and on every member that receives the member.add
- a member was removed, or ended its own key
- this instance was removed
- a join attempt failed
- an invite was used up

Only invite meshes exist so far, and a global mesh will not raise these.
"""

import logging
from typing import Any, Dict, List, Optional

import asyncpg

from app.services.notifications import SEVERITY_INFO, SEVERITY_WARNING, create_notification

logger = logging.getLogger("kinora.mesh")

DAY_SECONDS = 86400
JOIN_FAILED_WINDOW_SECONDS = 6 * 3600


def _who(name: Optional[str], key: str) -> str:
    return name or f"Instance {key[:8]}"


async def _notify(
    conn: asyncpg.Connection, type: str, title: str, message: str, severity: str, window: int, data: Dict[str, Any]
) -> bool:
    created = await create_notification(
        type=type[:50],
        title=title,
        message=message,
        severity=severity,
        data=data,
        dedup_window_seconds=window,
        conn=conn,
    )
    return created is not None


async def memberEvents(conn: asyncpg.Connection, meshId: int, selfKey: str, events: List[Dict[str, Any]]) -> int:
    """
    Notify the membership changes storeRecord reported. A member that joined before this
    instance did is left out, so catching up on a mesh's history raises nothing.
    """
    if not events:
        return 0
    mesh = await conn.fetchrow("SELECT name FROM meshes WHERE id = $1", meshId)
    if not mesh:
        return 0
    joinedAt = await conn.fetchval(
        """
        SELECT EXTRACT(EPOCH FROM MIN(created_at))::bigint FROM mesh_records
        WHERE mesh_id = $1 AND kind = 'member.add' AND payload::jsonb -> 'body' ->> 'key' = $2
        """,
        meshId,
        selfKey,
    )
    sent = 0
    for event in events:
        key = event.get("key") or ""
        data = {"mesh_id": meshId, "public_key": key}
        if event["event"] == "joined":
            if key == selfKey or joinedAt is None or event.get("created", 0) < joinedAt:
                continue
            sent += await _notify(
                conn,
                f"mesh_joined_{meshId}_{key[:12]}",
                f"{_who(event.get('name'), key)} joined {mesh['name']}",
                "A new instance joined the mesh with an invite.",
                SEVERITY_INFO,
                DAY_SECONDS,
                data,
            )
        elif event["event"] in ("removed", "revoked_self"):
            if key == selfKey:
                sent += await _notify(
                    conn,
                    f"mesh_self_removed_{meshId}",
                    f"This instance was removed from {mesh['name']}",
                    "It no longer shares with that mesh. Joining again needs a new invite.",
                    SEVERITY_WARNING,
                    DAY_SECONDS,
                    data,
                )
                continue
            ended = event["event"] == "revoked_self"
            sent += await _notify(
                conn,
                f"mesh_removed_{meshId}_{key[:12]}",
                f"{_who(event.get('name'), key)} {'ended its key in' if ended else 'was removed from'} {mesh['name']}",
                (
                    "Records it signs from now on are refused."
                    if ended
                    else "An admin removed it, and its records no longer count."
                ),
                SEVERITY_INFO,
                DAY_SECONDS,
                data,
            )
    return sent


async def joinFailed(conn: asyncpg.Connection, meshId: int, reason: str) -> bool:
    name = await conn.fetchval("SELECT name FROM meshes WHERE id = $1", meshId)
    if name is None:
        return False
    return await _notify(
        conn,
        f"mesh_join_failed_{meshId}",
        f"Could not join {name}",
        f"Kinora keeps trying. {reason}"[:500],
        SEVERITY_WARNING,
        JOIN_FAILED_WINDOW_SECONDS,
        {"mesh_id": meshId},
    )


async def inviteUsedUp(conn: asyncpg.Connection, meshId: int, inviteId: int) -> bool:
    name = await conn.fetchval("SELECT name FROM meshes WHERE id = $1", meshId)
    if name is None:
        return False
    return await _notify(
        conn,
        f"mesh_invite_used_{inviteId}",
        f"An invite to {name} was used up",
        "Every use of the invite was taken. Create a new one to invite more instances.",
        SEVERITY_INFO,
        DAY_SECONDS,
        {"mesh_id": meshId, "invite_id": inviteId},
    )
