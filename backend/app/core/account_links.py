"""
One-time account links an administrator makes and hands to someone, by copy and paste.

An invite link opens the register page and creates an account even while registration
is closed. The account joins the groups chosen for the invite, or the self-registration
group when none were chosen. A reset link opens a page that sets a new password for one
account and signs out every device signed in with the old one.

The token is shown once when the link is made. Only its SHA-256 is stored, so a database
copy cannot be turned back into a working link. A link works once and stops at its expiry.
"""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import asyncpg

INVITE = "invite"
RESET = "reset"

# Hours an invite stays usable, offered when it is made.
INVITE_HOURS_CHOICES = (24, 72, 168, 720)
DEFAULT_INVITE_HOURS = 168
# Hours a reset link stays usable.
RESET_HOURS = 24

INVITE_PATH = "/register?invite="
RESET_PATH = "/reset-password?token="


def tokenHash(token: str) -> str:
    return hashlib.sha256((token or "").encode()).hexdigest()


async def createLink(
    conn: asyncpg.Connection,
    kind: str,
    createdBy: int,
    hours: int,
    userId: Optional[int] = None,
    groupIds: Optional[List[int]] = None,
    note: Optional[str] = None,
) -> Dict[str, Any]:
    """Store a new link and return it with its token, which is never readable again."""
    token = secrets.token_urlsafe(32)
    expiresAt = datetime.now(timezone.utc) + timedelta(hours=hours)
    if kind == RESET:
        # A new reset link replaces any earlier one for the same account.
        await conn.execute(
            "DELETE FROM account_links WHERE kind = 'reset' AND user_id = $1 AND used_at IS NULL", userId
        )
    row = await conn.fetchrow(
        """
        INSERT INTO account_links (kind, token_hash, user_id, group_ids, note, created_by, expires_at)
        VALUES ($1, $2, $3, $4, $5, $6, $7)
        RETURNING id, kind, user_id, group_ids, note, created_at, expires_at
        """,
        kind,
        tokenHash(token),
        userId,
        list(dict.fromkeys(groupIds or [])),
        note,
        createdBy,
        expiresAt,
    )
    path = (INVITE_PATH if kind == INVITE else RESET_PATH) + token
    return {**dict(row), "token": token, "path": path}


async def findUsable(conn: asyncpg.Connection, kind: str, token: str) -> Optional[asyncpg.Record]:
    """The unused, unexpired link of this kind for a token, or None."""
    if not token:
        return None
    return await conn.fetchrow(
        """
        SELECT * FROM account_links
        WHERE kind = $1 AND token_hash = $2 AND used_at IS NULL AND expires_at > NOW()
        """,
        kind,
        tokenHash(token),
    )


async def spend(conn: asyncpg.Connection, linkId: int, usedBy: Optional[int]) -> bool:
    """Mark a link used. Returns False when another request spent it first."""
    spent = await conn.fetchval(
        "UPDATE account_links SET used_at = NOW(), used_by = $2 WHERE id = $1 AND used_at IS NULL RETURNING id",
        linkId,
        usedBy,
    )
    return spent is not None


async def pendingInvites(conn: asyncpg.Connection) -> List[Dict[str, Any]]:
    """Invites not used yet and not expired, newest first, with the names of their groups."""
    rows = await conn.fetch("""
        SELECT l.id, l.note, l.group_ids, l.created_at, l.expires_at, u.username AS created_by,
               COALESCE((SELECT array_agg(g.name ORDER BY g.name) FROM permission_groups g
                         WHERE g.id = ANY(l.group_ids)), '{}') AS group_names
        FROM account_links l
        LEFT JOIN users u ON u.id = l.created_by
        WHERE l.kind = 'invite' AND l.used_at IS NULL AND l.expires_at > NOW()
        ORDER BY l.created_at DESC
        """)
    return [dict(row) for row in rows]


async def revoke(conn: asyncpg.Connection, linkId: int) -> bool:
    deleted = await conn.fetchval("DELETE FROM account_links WHERE id = $1 AND used_at IS NULL RETURNING id", linkId)
    return deleted is not None
