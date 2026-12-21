"""
Invite meshes, their members, and the signed records that define them.

A mesh is created by one instance, its owner. The owner's key is the trust anchor and is
what an invite names. Membership is defined only by signed records, so every member can
rebuild and check the same member list from the records alone:
- member.add and member.revoke, written by an admin, the owner or a co-owner
- mesh.coowner, written by the owner to name or remove a co-owner, or by a co-owner to step down
- key.rotate, written by a member's old key with a proof from its new key, which moves the
  membership and every role to the new key
- key.revoke, written by a member about its own key, which ends that key for good
- forget, written by a member, which asks the others to delete what it wrote

Owner and co-owner rules:
- the owner names and removes co-owners. Nobody else can.
- a co-owner has the owner's powers over admins and members. It can remove admins and sign
  their members' memberships again. It can never remove the owner or another co-owner, and
  can only step down itself.
- when the owner revokes its own key, the co-owner named first takes over as owner and as
  trust anchor, and signs every membership again so new members can check them from it.
  A lost owner key that is never revoked leaves the co-owners with every power except
  naming co-owners.
- a rotation keeps the trust anchor. The records the old key signed before the rotation
  stay valid, so the chain from the anchor key still checks.
- a key replaced by a rotation never changes membership again. Once this instance applied
  the rotation, it refuses every membership record the old key signed, whatever created time
  the record claims, so a leaked old key or an old backup cannot backdate one. The rotating
  instance signs the memberships, removals and co-owners the old key vouched for again with
  its new key, so a member that receives the old ones after the rotation still ends up with
  the same member list, see keys.rotateKey.

An invite code carries what a new instance needs to make its first connection: the mesh id
and name, the anchor key, the inviting admin's own address, and a one-time secret. The new
instance learns the other members through sync once it joined. The inviting instance
stores only a digest of the secret. When the new instance connects and presents the
secret, the admin signs a member.add record for its key.
"""

import base64
import datetime
import hashlib
import json
import secrets
from typing import Any, Dict, List, Optional, Tuple

import asyncpg

from app.services.mesh import (
    addresses,
    coords,
    convergence,
    facts,
    insight,
    peers,
    records,
    reports,
    searchcache,
    serve,
    work,
)
from app.services.mesh.identity import Identity
from app.services.mesh.records import Record, RecordError
from app.core.clock import utcNow, utcNowNaive

# The mesh node writes a heartbeat this often, so a heartbeat older than a few of these
# means it is not running.
NODE_STALE_SECONDS = 90

INVITE_PREFIX = "kinora-mesh:"
INVITE_VERSION = 1
# Members an invite may list as first connection points. Invites list only the inviting
# admin, and older invites listed several members.
INVITE_MAX_ADDRESSES = 8

# Refusal for a record its author asked members to forget. The node does not log it.
FORGOTTEN_ERROR = "author asked members to forget this record"

# Refusal for a membership record from a key that a rotation this instance applied replaced.
ROTATED_ERROR = "the author key was replaced by a rotation"

# Membership kinds a key replaced by a rotation can no longer sign. Only key.revoke stays, so
# the old key can still end itself when it leaks after the rotation.
ROTATION_BOUND_KINDS = records.MEMBERSHIP_KINDS - {"key.revoke"}

# Refusals that can pass once the membership records in the same batch are applied.
MEMBERSHIP_ERRORS = (
    "author is not a member",
    "only an admin can change membership",
    "co-owners must be current members",
)


# Activity log limits. Routine lines about records sent, received or refused are kept for a
# shorter time and in smaller numbers than system events and kept private lines, which say
# what this instance did and what it held back. Each class is kept within its age in days
# and its row count, whichever removes more.
ACTIVITY_ROUTINE_EVENTS = ("received", "sent", "rejected")
ACTIVITY_KEPT_EVENTS = ("system", "kept_private")
ACTIVITY_ROUTINE_DAYS = 14
ACTIVITY_ROUTINE_MAX_ROWS = 20_000
ACTIVITY_KEPT_DAYS = 90
ACTIVITY_KEPT_MAX_ROWS = 5_000
ACTIVITY_CLASSES = (
    (ACTIVITY_ROUTINE_EVENTS, ACTIVITY_ROUTINE_DAYS, ACTIVITY_ROUTINE_MAX_ROWS),
    (ACTIVITY_KEPT_EVENTS, ACTIVITY_KEPT_DAYS, ACTIVITY_KEPT_MAX_ROWS),
)


async def trimActivityBatch(conn: asyncpg.Connection, events: tuple, days: int, maxRows: int, batch: int) -> int:
    """
    Delete up to batch activity lines of the given events, the ones past the age limit first
    and then the oldest past the row limit. Returns the lines deleted.
    """
    deleted = await conn.fetchval(
        """
        WITH doomed AS (
            SELECT id FROM mesh_activity
            WHERE event = ANY($1::text[]) AND created_at < (NOW() AT TIME ZONE 'UTC') - make_interval(days => $2)
            ORDER BY created_at LIMIT $3
        ), gone AS (DELETE FROM mesh_activity a USING doomed d WHERE a.id = d.id RETURNING 1)
        SELECT COUNT(*) FROM gone
        """,
        list(events),
        days,
        batch,
    )
    if deleted >= batch:
        return deleted
    extra = await conn.fetchval(
        """
        WITH doomed AS (
            SELECT id FROM mesh_activity WHERE event = ANY($1::text[])
            ORDER BY created_at DESC, id DESC OFFSET $2 LIMIT $3
        ), gone AS (DELETE FROM mesh_activity a USING doomed d WHERE a.id = d.id RETURNING 1)
        SELECT COUNT(*) FROM gone
        """,
        list(events),
        maxRows,
        batch - deleted,
    )
    return deleted + extra


class MeshError(ValueError):
    """A mesh operation was refused, with a message fit for the settings page."""


def _utc(seconds: int) -> datetime.datetime:
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).replace(tzinfo=None)


def tokenHash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


async def logActivity(
    conn: asyncpg.Connection,
    meshId: Optional[int],
    event: str,
    detail: str,
    kind: Optional[str] = None,
    peerKey: Optional[str] = None,
) -> None:
    """
    Add one row to the mesh activity log. The mesh id is read under a key share lock, so a
    mesh deleted at the same moment either waits for the row or is already gone, in which
    case the row keeps no mesh, as the foreign key's ON DELETE SET NULL leaves older rows.
    """
    await conn.execute(
        """
        INSERT INTO mesh_activity (mesh_id, event, kind, peer_key, detail)
        VALUES ((SELECT id FROM meshes WHERE id = $1 FOR KEY SHARE), $2, $3, $4, $5)
        """,
        meshId,
        event,
        kind,
        peerKey,
        detail[:1000],
    )


async def _memberRow(conn: asyncpg.Connection, meshId: int, key: str) -> Optional[asyncpg.Record]:
    return await conn.fetchrow(
        """
        SELECT public_key, display_name, is_admin, is_owner, is_coowner, revoked_at, rotated_to, rotated_seq, forgotten_at,
               host, port
        FROM mesh_members WHERE mesh_id = $1 AND public_key = $2
        """,
        meshId,
        key,
    )


def _standing(
    row: Optional[asyncpg.Record], created: datetime.datetime, seq: int, kind: str
) -> Optional[Dict[str, bool]]:
    """
    The roles a key held when it signed a record of this kind with this created time and seq,
    or None when it held none. A current member holds its roles. A key replaced by a rotation
    held them for records ordered before the rotation record, by created time and then seq,
    apart from membership records, which it holds none for once the rotation is applied, since
    their created time is the author's own claim. A revoked key holds nothing.
    """
    if row is None:
        return None
    if row["revoked_at"] is not None and not (
        row["rotated_to"]
        and kind not in ROTATION_BOUND_KINDS
        and (created, seq) < (row["revoked_at"], row["rotated_seq"] or 0)
    ):
        return None
    owner, coowner = bool(row["is_owner"]), bool(row["is_coowner"])
    return {"admin": bool(row["is_admin"]) or owner or coowner, "owner": owner, "coowner": coowner}


def _active(row: Optional[asyncpg.Record]) -> bool:
    return row is not None and row["revoked_at"] is None


async def _isAdmin(conn: asyncpg.Connection, meshId: int, key: str) -> bool:
    return bool(
        await conn.fetchval(
            "SELECT 1 FROM mesh_members WHERE mesh_id = $1 AND public_key = $2 "
            "AND (is_admin OR is_owner OR is_coowner) AND revoked_at IS NULL",
            meshId,
            key,
        )
    )


async def _isMember(conn: asyncpg.Connection, meshId: int, key: str) -> bool:
    return bool(
        await conn.fetchval(
            "SELECT 1 FROM mesh_members WHERE mesh_id = $1 AND public_key = $2 AND revoked_at IS NULL",
            meshId,
            key,
        )
    )


async def ownerPowers(conn: asyncpg.Connection, meshId: int, key: str) -> Dict[str, bool]:
    """Whether a key is the current owner or a current co-owner of a mesh."""
    row = await conn.fetchrow(
        "SELECT is_owner, is_coowner FROM mesh_members WHERE mesh_id = $1 AND public_key = $2 AND revoked_at IS NULL",
        meshId,
        key,
    )
    return {"owner": bool(row and row["is_owner"]), "coowner": bool(row and row["is_coowner"])}


class StoreCounts:
    """
    What storeRecord counted for its limits, kept across the records of one transaction so an
    author's records are counted once per batch. factsHeld may outlive it, see facts.applyBundle.
    """

    def __init__(self, factsHeld: Optional[Dict[Tuple[int, str], int]] = None) -> None:
        # By author and kind, the records written shortly before they arrived, the older ones,
        # and the time a record must have been written after to count as the first.
        self.daily: Dict[Tuple[str, str], List[Any]] = {}
        self.factsHeld: Dict[Tuple[int, str], int] = {} if factsHeld is None else factsHeld

    def stored(self, record: Record) -> None:
        entry = self.daily.get((record.author, record.kind))
        if entry is not None:
            entry[1 if _utc(record.created) < entry[2] else 0] += 1


async def _withinDailyLimit(conn: asyncpg.Connection, record: Record, counts: Optional[StoreCounts] = None) -> bool:
    """
    Counts the author's records of this kind that arrived in the last day, by arrival time,
    since the created time is the author's own claim. A record written in the day before it
    arrives counts against the kind's daily limit. An older one, which a member catching up on
    a mesh's history receives, counts against the kind's history limit, see KindRule.
    """
    counts = counts or StoreCounts()
    entry = counts.daily.get((record.author, record.kind))
    if entry is None:
        row = await conn.fetchrow(
            """
            SELECT COUNT(*) FILTER (WHERE created_at >= received_at - INTERVAL '1 day') AS fresh,
                   COUNT(*) FILTER (WHERE created_at < received_at - INTERVAL '1 day') AS history,
                   (NOW() AT TIME ZONE 'UTC') - INTERVAL '1 day' AS since
            FROM mesh_records
            WHERE author_key = $1 AND kind = $2 AND received_at > (NOW() AT TIME ZONE 'UTC') - INTERVAL '1 day'
            """,
            record.author,
            record.kind,
        )
        entry = counts.daily[(record.author, record.kind)] = [row["fresh"], row["history"], row["since"]]
    fresh, history, since = entry
    rule = records.KINDS[record.kind]
    if _utc(record.created) < since:
        return history < rule.historyLimit
    return fresh < rule.dailyLimit


async def _withinByteLimit(conn: asyncpg.Connection, record: Record) -> bool:
    """
    Whether the author's stored records stay within records.AUTHOR_BYTES_LIMIT with this one.
    mesh_author_bytes holds each author's total of unexpired records, kept by triggers on
    mesh_records and by the expiry upkeep, see partitions. This instance's own key has no total
    there, so its own records are never refused for size.
    """
    held = await conn.fetchval("SELECT bytes FROM mesh_author_bytes WHERE author_key = $1", record.author)
    return (held or 0) + len(record.payload.encode("utf-8")) <= records.AUTHOR_BYTES_LIMIT


async def _checkUnknownKindLimits(conn: asyncpg.Connection, record: Record) -> None:
    """
    Refuse a record of a kind this version does not know once its author holds too many
    unexpired bytes of such records across all meshes, or sent too many in the last day by
    arrival time.
    """
    row = await conn.fetchrow(
        """
        SELECT COALESCE(SUM(octet_length(payload)), 0) AS bytes,
               COUNT(*) FILTER (WHERE received_at > (NOW() AT TIME ZONE 'UTC') - INTERVAL '1 day') AS recent
        FROM mesh_records
        WHERE author_key = $1 AND kind <> ALL($2::text[]) AND expires_at > (NOW() AT TIME ZONE 'UTC')
        """,
        record.author,
        sorted(records.KINDS),
    )
    if row["bytes"] + len(record.payload.encode("utf-8")) > records.UNKNOWN_KIND_AUTHOR_BYTES:
        raise RecordError("author passed the storage limit for record kinds this version does not know")
    if row["recent"] >= records.UNKNOWN_KIND_DAILY_LIMIT:
        raise RecordError("author passed the daily limit for record kinds this version does not know")


async def _checkAuthority(
    conn: asyncpg.Connection,
    meshId: int,
    mesh: asyncpg.Record,
    record: Record,
    row: Optional[asyncpg.Record],
    standing: Optional[Dict[str, bool]],
) -> None:
    """Refuse a record its author may not write, by the rules in the module docstring."""
    kind, body = record.kind, record.body
    if kind == "member.add":
        # The anchor key signs its own membership first, before it has a row.
        founding = row is None and record.author == mesh["owner_key"] and body["key"] == record.author
        if not founding and not (standing and standing["admin"]):
            raise RecordError("only an admin can change membership")
        target = await _memberRow(conn, meshId, body["key"])
        if target is not None and target["rotated_to"]:
            raise RecordError("that key was replaced by a rotation")
        if _active(target) and (target["is_owner"] or target["is_coowner"]) and not body["admin"]:
            raise RecordError("the owner and co-owners stay admins")
    elif kind == "member.revoke":
        if not (standing and standing["admin"]):
            raise RecordError("only an admin can change membership")
        target = await _memberRow(conn, meshId, body["key"])
        if (target is None and body["key"] == mesh["owner_key"]) or (_active(target) and target["is_owner"]):
            raise RecordError("the mesh owner cannot be revoked")
        if _active(target) and target["is_coowner"] and not standing["owner"]:
            raise RecordError("only the owner can remove a co-owner")
    elif kind == "mesh.coowner":
        stepDown = record.author == body["key"] and not body["active"] and standing and standing["coowner"]
        if not stepDown:
            if not (standing and standing["owner"]):
                raise RecordError("only the owner can name co-owners")
            target = await _memberRow(conn, meshId, body["key"])
            if not _active(target):
                raise RecordError("co-owners must be current members")
            if target["is_owner"]:
                raise RecordError("the owner cannot also be a co-owner")
    elif kind == "key.rotate":
        if not _active(row):
            raise RecordError("author is not a member")
        if body["new"] == record.author:
            raise RecordError("a key cannot rotate to itself")
        if await _memberRow(conn, meshId, body["new"]) is not None:
            raise RecordError("the new key is already known in the mesh")
        if not records.verifyRotationProof(record.author, body["new"], body["proof"]):
            raise RecordError("the new key's proof does not verify")
    elif kind in ("key.revoke", "forget"):
        if row is None:
            raise RecordError("author is not a member")
    elif standing is None:
        raise RecordError("author is not a member")


async def storeRecord(
    conn: asyncpg.Connection,
    meshId: int,
    record: Record,
    peerKey: Optional[str] = None,
    events: Optional[List[Dict[str, Any]]] = None,
    counts: Optional[StoreCounts] = None,
) -> bool:
    """
    Check a parsed record against the mesh's membership and apply it. Returns True when it
    was new and accepted, False when it was already stored. Raises RecordError when refused.
    Runs inside the caller's transaction. Membership changes it caused are appended to
    events when given, for notifications. A caller storing many records in one transaction
    passes the same counts for each.
    """
    mesh = await conn.fetchrow("SELECT id, mesh_uid, owner_key FROM meshes WHERE id = $1", meshId)
    if not mesh or record.meshUid != mesh["mesh_uid"]:
        raise RecordError("record belongs to another mesh")
    if await conn.fetchval(
        "SELECT 1 FROM mesh_records WHERE mesh_id = $1 AND record_id = $2", meshId, record.recordId
    ):
        return False

    created = _utc(record.created)
    row = await _memberRow(conn, meshId, record.author)
    if (
        row is not None
        and row["forgotten_at"] is not None
        and created <= row["forgotten_at"]
        and record.kind not in records.MEMBERSHIP_KINDS
    ):
        raise RecordError(FORGOTTEN_ERROR)
    if row is not None and row["rotated_to"] and record.kind in ROTATION_BOUND_KINDS:
        raise RecordError(ROTATED_ERROR)
    standing = _standing(row, created, record.seq, record.kind)
    if row is not None and row["revoked_at"] is not None and standing is None:
        # A key replaced by a rotation may still revoke itself, for when it leaked later.
        if not (record.kind == "key.revoke" and row["rotated_to"]):
            raise RecordError("author has been revoked")

    if record.kind in records.GLOBAL_ONLY_KINDS:
        raise RecordError(f"{record.kind} belongs to the global mesh only")
    if record.known:
        await _checkAuthority(conn, meshId, mesh, record, row, standing)
    elif standing is None:
        raise RecordError("author is not a member")

    if not record.known:
        await _checkUnknownKindLimits(conn, record)
    elif not await _withinDailyLimit(conn, record, counts):
        raise RecordError(f"author passed the daily limit for {record.kind}")
    elif record.kind not in records.MEMBERSHIP_KINDS and not await _withinByteLimit(conn, record):
        raise RecordError("author passed the storage limit for its records")

    await conn.execute(
        """
        INSERT INTO mesh_records
            (mesh_id, record_id, kind, author_key, seq, payload, signature, created_at, expires_at)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
        """,
        meshId,
        record.recordId,
        record.kind,
        record.author,
        record.seq,
        record.payload,
        record.signature,
        created,
        _utc(record.expires),
    )
    if not record.known:
        if peerKey:
            await logActivity(
                conn,
                meshId,
                "received",
                f"Stored a {record.kind} record from a member to relay. This Kinora version does not use that kind",
                record.kind,
                peerKey,
            )
        return True
    await _apply(conn, mesh, record, row, events if events is not None else [], counts)
    if counts is not None:
        if record.kind in records.MEMBERSHIP_KINDS:
            # A membership record may have deleted records of its author or another member.
            counts.daily.clear()
        else:
            counts.stored(record)
    if peerKey and record.kind not in records.QUIET_KINDS:
        detail = (
            reports.describe(record, received=True)
            or facts.describe(record, received=True)
            or searchcache.describe(record, received=True)
            or work.describe(record, received=True)
            or convergence.describe(record, received=True)
            or insight.describe(record, received=True)
            or peers.describe(record, received=True)
            or serve.describe(record, received=True)
            or _backup().describe(record, received=True)
            or _describeMembership(record)
        )
        await logActivity(conn, meshId, "received", detail, record.kind, peerKey)
    return True


def _describeMembership(record: Record) -> str:
    body = record.body
    if record.kind == "mesh.coowner":
        return f"A member {'named' if body['active'] else 'removed'} co-owner {body['key'][:12]}"
    if record.kind == "key.rotate":
        return f"Member {record.author[:12]} moved to a new key {body['new'][:12]}"
    if record.kind == "key.revoke":
        return f"Member {record.author[:12]} ended its key"
    if record.kind == "forget":
        return f"Member {record.author[:12]} asked to be forgotten. Its records were deleted"
    return f"Received {record.kind} from a member"


async def _apply(
    conn: asyncpg.Connection,
    mesh: asyncpg.Record,
    record: Record,
    authorRow: Optional[asyncpg.Record],
    events: List[Dict[str, Any]],
    counts: Optional[StoreCounts] = None,
) -> None:
    meshId = mesh["id"]
    body = record.body
    created = _utc(record.created)
    if record.kind == "member.add":
        existing = await _memberRow(conn, meshId, body["key"])
        if existing and existing["rotated_to"]:
            return
        # A key revoked by a later record stays revoked when an older add arrives afterward.
        if existing and existing["revoked_at"] and existing["revoked_at"] >= created:
            return
        founding = existing is None and body["key"] == mesh["owner_key"] and record.author == body["key"]
        await conn.execute(
            """
            INSERT INTO mesh_members (mesh_id, public_key, display_name, is_admin, is_owner)
            VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (mesh_id, public_key) DO UPDATE SET
                display_name = EXCLUDED.display_name,
                is_admin = EXCLUDED.is_admin OR mesh_members.is_owner OR mesh_members.is_coowner,
                revoked_at = NULL
            """,
            meshId,
            body["key"],
            body["name"],
            body["admin"] or founding,
            founding,
        )
        if existing is None or existing["revoked_at"] is not None:
            events.append({"event": "joined", "key": body["key"], "name": body["name"], "created": record.created})
    elif record.kind == "member.revoke":
        existing = await _memberRow(conn, meshId, body["key"])
        await conn.execute(
            """
            INSERT INTO mesh_members (mesh_id, public_key, revoked_at) VALUES ($1, $2, $3)
            ON CONFLICT (mesh_id, public_key) DO UPDATE SET
                revoked_at = GREATEST(COALESCE(mesh_members.revoked_at, EXCLUDED.revoked_at), EXCLUDED.revoked_at),
                rotated_to = NULL, host = NULL, port = NULL
            """,
            meshId,
            body["key"],
            created,
        )
        if _active(existing):
            events.append({"event": "removed", "key": body["key"], "name": existing["display_name"]})
        await _removeAuthorFacts(conn, meshId, body["key"])
    elif record.kind == "mesh.coowner":
        # The newest record about a key decides, whatever order the records arrive in.
        newer = await conn.fetchval(
            """
            SELECT 1 FROM mesh_records
            WHERE mesh_id = $1 AND kind = 'mesh.coowner' AND record_id <> $2 AND expires_at > (NOW() AT TIME ZONE 'UTC')
              AND payload::jsonb -> 'body' ->> 'key' = $3 AND (created_at, seq) > ($4::timestamp, $5::bigint)
            """,
            meshId,
            record.recordId,
            body["key"],
            created,
            record.seq,
        )
        if not newer:
            await conn.execute(
                """
                UPDATE mesh_members SET is_coowner = $3, is_admin = is_admin OR $3
                WHERE mesh_id = $1 AND public_key = $2 AND revoked_at IS NULL AND NOT is_owner
                """,
                meshId,
                body["key"],
                body["active"],
            )
    elif record.kind == "key.rotate":
        await conn.execute(
            """
            INSERT INTO mesh_members (mesh_id, public_key, display_name, is_admin, is_owner, is_coowner, host, port)
            SELECT mesh_id, $3, display_name, is_admin, is_owner, is_coowner, host, port
            FROM mesh_members WHERE mesh_id = $1 AND public_key = $2
            ON CONFLICT (mesh_id, public_key) DO NOTHING
            """,
            meshId,
            record.author,
            body["new"],
        )
        await conn.execute(
            "UPDATE mesh_members SET revoked_at = $3, rotated_to = $4, rotated_seq = $5, host = NULL, port = NULL "
            "WHERE mesh_id = $1 AND public_key = $2",
            meshId,
            record.author,
            created,
            body["new"],
            record.seq,
        )
        events.append({"event": "rotated", "key": record.author, "new": body["new"]})
    elif record.kind == "key.revoke":
        wasActiveOwner = _active(authorRow) and authorRow["is_owner"]
        await conn.execute(
            "UPDATE mesh_members SET revoked_at = LEAST(COALESCE(revoked_at, $3), $3), rotated_to = NULL, "
            "host = NULL, port = NULL WHERE mesh_id = $1 AND public_key = $2",
            meshId,
            record.author,
            created,
        )
        await _removeAuthorFacts(conn, meshId, record.author)
        events.append(
            {
                "event": "revoked_self",
                "key": record.author,
                "name": authorRow["display_name"] if authorRow else None,
                "admin": bool(authorRow and (authorRow["is_admin"] or authorRow["is_owner"])),
            }
        )
        if wasActiveOwner:
            successor = await _firstCoowner(conn, meshId)
            if successor:
                await conn.execute(
                    "UPDATE mesh_members SET is_owner = TRUE, is_coowner = FALSE, is_admin = TRUE "
                    "WHERE mesh_id = $1 AND public_key = $2",
                    meshId,
                    successor,
                )
                await conn.execute("UPDATE meshes SET owner_key = $2 WHERE id = $1", meshId, successor)
                events.append({"event": "succession", "key": successor, "previous": record.author})
    elif record.kind == "forget":
        await _forget(conn, meshId, record.author, created)
        events.append({"event": "forgot", "key": record.author})
    elif record.kind == "address":
        await conn.execute(
            """
            UPDATE mesh_members SET host = $3, port = $4, address_seq = $5
            WHERE mesh_id = $1 AND public_key = $2 AND address_seq < $5 AND revoked_at IS NULL
              AND forgotten_at IS NULL
            """,
            meshId,
            record.author,
            body["host"],
            body["port"],
            record.seq,
        )
    elif record.kind == "release.bundle":
        await facts.applyBundle(conn, meshId, record, counts.factsHeld if counts is not None else None)
    elif record.kind == "release.seeders":
        await facts.applySeeders(conn, meshId, record)
    elif record.kind in reports.FEATURES:
        await reports.applyReport(conn, meshId, record)
    elif record.kind == "search.cache":
        await searchcache.applyRecord(conn, meshId, record)
    elif record.kind in records.WORK_KINDS:
        await work.applyRecord(conn, meshId, record)
    elif record.kind in records.PEER_KINDS:
        await peers.applyRecord(conn, meshId, record)
    elif record.kind in records.SERVE_KINDS:
        await serve.applyRecord(conn, meshId, record)
    elif record.kind in ("release.confirm", "release.speed"):
        await convergence.applyRecord(conn, meshId, record)
    elif record.kind in records.INSIGHT_KINDS:
        await insight.applyRecord(conn, meshId, record)
    elif record.kind in records.BACKUP_KINDS:
        await _backup().applyRecord(conn, meshId, record)
    elif record.kind in records.COORD_KINDS:
        await coords.applyRecord(conn, record)


async def _removeAuthorFacts(conn: asyncpg.Connection, meshId: int, authorKey: str) -> None:
    """Delete every fact a member published in a mesh, after a removal, a self-revoke or a forget request."""
    await facts.removeAuthor(conn, meshId, authorKey)
    await work.removeAuthor(conn, meshId, authorKey)
    await convergence.removeAuthor(conn, meshId, authorKey)
    await serve.removeAuthor(conn, meshId, authorKey)
    await peers.removeAuthor(conn, meshId, authorKey)
    await insight.removeAuthor(conn, meshId, authorKey)
    await _backup().removeAuthor(conn, meshId, authorKey)
    await coords.removeAuthor(conn, meshId, authorKey)


def _backup():
    """The backup module, imported when first used since it imports keys, which imports this module."""
    from app.services.mesh import backup

    return backup


async def _firstCoowner(conn: asyncpg.Connection, meshId: int) -> Optional[str]:
    """The current co-owner whose naming record is the oldest, which takes over when the owner revokes its key."""
    return await conn.fetchval(
        """
        SELECT mm.public_key FROM mesh_members mm
        JOIN mesh_records r ON r.mesh_id = mm.mesh_id AND r.kind = 'mesh.coowner' AND r.expires_at > (NOW() AT TIME ZONE 'UTC')
         AND r.payload::jsonb -> 'body' ->> 'key' = mm.public_key
         AND (r.payload::jsonb -> 'body' ->> 'active')::boolean
        WHERE mm.mesh_id = $1 AND mm.is_coowner AND mm.revoked_at IS NULL
        ORDER BY r.created_at, r.seq, mm.public_key LIMIT 1
        """,
        meshId,
    )


async def _forget(conn: asyncpg.Connection, meshId: int, author: str, created: datetime.datetime) -> None:
    """Delete what a key wrote in a mesh up to its forget record, apart from the membership records."""
    await conn.execute(
        "UPDATE mesh_members SET forgotten_at = GREATEST(COALESCE(forgotten_at, $3), $3), host = NULL, port = NULL "
        "WHERE mesh_id = $1 AND public_key = $2",
        meshId,
        author,
        created,
    )
    await conn.execute(
        "DELETE FROM mesh_records WHERE mesh_id = $1 AND author_key = $2 AND created_at <= $3 "
        "AND kind <> ALL($4::text[])",
        meshId,
        author,
        created,
        sorted(records.MEMBERSHIP_KINDS),
    )
    for table in ("mesh_malware_reports", "mesh_dead_reports", "mesh_indexer_reports"):
        await conn.execute(f"DELETE FROM {table} WHERE mesh_id = $1 AND author_key = $2", meshId, author)
    await _removeAuthorFacts(conn, meshId, author)
    # What this instance measured about the member goes too, since it asked to be forgotten,
    # and so does any settings backup held for it.
    await peers.removeMeasurements(conn, author)
    await _backup().dropHeld(conn, author)


async def writeRecord(
    conn: asyncpg.Connection,
    identity: Identity,
    meshId: int,
    kind: str,
    body: Dict[str, Any],
    events: Optional[List[Dict[str, Any]]] = None,
) -> Record:
    """Sign a record as this instance and store it, inside the caller's transaction."""
    meshUid = await conn.fetchval("SELECT mesh_uid FROM meshes WHERE id = $1", meshId)
    record = records.build(meshUid, kind, identity.publicKey, body, identity.sign)
    await storeRecord(conn, meshId, record, events=events)
    return record


# The mesh runs while this instance is in an invite mesh, joining and leaving ones included, or
# has the global mesh on, unless it is paused. enabled holds the result for every reader.
RUN_WANTED_SQL = "(s.global_enabled OR EXISTS (SELECT 1 FROM meshes WHERE kind = 'invite'))"


async def syncRunFlag(conn: asyncpg.Connection) -> bool:
    """Set enabled from the meshes, the global switch and the pause. Returns whether the mesh runs."""
    await conn.execute(f"""
        WITH wanted AS (SELECT NOT s.paused AND {RUN_WANTED_SQL} AS run FROM mesh_settings s WHERE s.id = 1)
        UPDATE mesh_settings SET enabled = wanted.run, updated_at = (NOW() AT TIME ZONE 'UTC')
        FROM wanted WHERE id = 1 AND enabled IS DISTINCT FROM wanted.run
        """)
    return bool(await conn.fetchval("SELECT enabled FROM mesh_settings WHERE id = 1"))


async def runWanted(conn: asyncpg.Connection) -> bool:
    """Whether the mesh has anything to run, paused or not."""
    return bool(await conn.fetchval(f"SELECT {RUN_WANTED_SQL} FROM mesh_settings s WHERE s.id = 1"))


async def runningNodeAddress(conn: asyncpg.Connection) -> Optional[Dict[str, Any]]:
    """
    The address the mesh node listens on, from its last heartbeat, or None when the node is not
    running or not listening.
    """
    node = await conn.fetchrow("SELECT node_host, node_port, node_seen_at FROM mesh_settings WHERE id = 1")
    if not node or not node["node_host"] or not node["node_port"] or not node["node_seen_at"]:
        return None
    if (utcNowNaive() - node["node_seen_at"]).total_seconds() >= NODE_STALE_SECONDS:
        return None
    return {"host": node["node_host"], "port": node["node_port"]}


async def createMesh(conn: asyncpg.Connection, identity: Identity, name: str) -> int:
    name = (name or "").strip()
    if not name or len(name) > 100:
        raise MeshError("Give the mesh a name of up to 100 characters")
    async with conn.transaction():
        meshId = await conn.fetchval(
            "INSERT INTO meshes (mesh_uid, name, owner_key) VALUES ($1, $2, $3) RETURNING id",
            secrets.token_hex(16),
            name,
            identity.publicKey,
        )
        await writeRecord(
            conn,
            identity,
            meshId,
            "member.add",
            {"key": identity.publicKey, "name": identity.displayName or "Kinora", "admin": True},
        )
        address = await runningNodeAddress(conn)
        if address is not None:
            # The node publishes addresses on its own interval, so the owner's address is written
            # here and an invite can be created right after the mesh.
            await writeRecord(conn, identity, meshId, "address", address)
        await logActivity(conn, meshId, "system", f"Created the mesh {name}")
        await syncRunFlag(conn)
    return meshId


async def createInvite(
    conn: asyncpg.Connection, identity: Identity, meshId: int, expiresHours: int, maxUses: int
) -> str:
    """
    An invite listing only this admin's own address. The joiner learns every other member
    through sync after it joined, so an invite never reveals where the others are.
    """
    if not await _isAdmin(conn, meshId, identity.publicKey):
        raise MeshError("Only a mesh admin can create invites")
    mesh = await conn.fetchrow("SELECT mesh_uid, name, owner_key FROM meshes WHERE id = $1", meshId)
    own = await conn.fetchrow(
        "SELECT host, port FROM mesh_members WHERE mesh_id = $1 AND public_key = $2 AND revoked_at IS NULL",
        meshId,
        identity.publicKey,
    )
    if not own or own["host"] is None or own["port"] is None:
        raise MeshError("This instance has not published its mesh address yet. Check that the mesh port is open")
    token = secrets.token_urlsafe(32)
    expiresAt = utcNowNaive() + datetime.timedelta(hours=expiresHours)
    await conn.execute(
        "INSERT INTO mesh_invites (mesh_id, token_hash, max_uses, expires_at) VALUES ($1, $2, $3, $4)",
        meshId,
        tokenHash(token),
        maxUses,
        expiresAt,
    )
    invite = {
        "v": INVITE_VERSION,
        "mesh": mesh["mesh_uid"],
        "name": mesh["name"],
        "owner": mesh["owner_key"],
        "peers": [{"key": identity.publicKey, "host": own["host"], "port": own["port"]}],
        "token": token,
        "expires": int(expiresAt.replace(tzinfo=datetime.timezone.utc).timestamp()),
    }
    await logActivity(conn, meshId, "system", f"Created an invite for up to {maxUses} instance(s)")
    encoded = base64.urlsafe_b64encode(json.dumps(invite, separators=(",", ":")).encode()).decode().rstrip("=")
    return INVITE_PREFIX + encoded


def decodeInvite(code: str) -> Dict[str, Any]:
    """Read an invite, from this version with one address or from an older one listing several."""
    code = (code or "").strip()
    if not code.startswith(INVITE_PREFIX):
        raise MeshError("That is not a Kinora mesh invite")
    try:
        raw = code[len(INVITE_PREFIX) :]
        invite = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    except ValueError as e:
        raise MeshError("The invite is damaged. Copy the whole code") from e
    if not isinstance(invite, dict) or invite.get("v") != INVITE_VERSION:
        raise MeshError("The invite was made by a different Kinora version")
    valid = (
        isinstance(invite.get("mesh"), str)
        and len(invite["mesh"]) == 32
        and isinstance(invite.get("name"), str)
        and isinstance(invite.get("owner"), str)
        and len(invite["owner"]) == 64
        and isinstance(invite.get("token"), str)
        and isinstance(invite.get("expires"), int)
        and isinstance(invite.get("peers"), list)
        and 0 < len(invite["peers"]) <= INVITE_MAX_ADDRESSES
        and all(
            isinstance(p, dict)
            and isinstance(p.get("key"), str)
            and len(p["key"]) == 64
            and isinstance(p.get("host"), str)
            and isinstance(p.get("port"), int)
            and 1 <= p["port"] <= 65535
            for p in invite["peers"]
        )
    )
    if not valid:
        raise MeshError("The invite is damaged. Copy the whole code")
    if not all(addresses.isPublicHost(p["host"]) for p in invite["peers"]):
        raise MeshError("The invite names an address that is not a public IP address")
    if invite["expires"] < utcNow().timestamp():
        raise MeshError("The invite has expired. Ask for a new one")
    return invite


async def joinMesh(conn: asyncpg.Connection, identity: Identity, code: str) -> int:
    """
    Store a mesh from an invite as pending. The mesh node then connects to the listed peers,
    presents the secret, and receives the signed member.add for this instance. Until then
    the listed peers are only connection hints, not trusted members.
    """
    invite = decodeInvite(code)
    if await conn.fetchval("SELECT 1 FROM meshes WHERE mesh_uid = $1", invite["mesh"]):
        raise MeshError("This instance is already in that mesh")
    async with conn.transaction():
        meshId = await conn.fetchval(
            "INSERT INTO meshes (mesh_uid, name, owner_key) VALUES ($1, $2, $3) RETURNING id",
            invite["mesh"],
            invite["name"][:100],
            invite["owner"],
        )
        await conn.execute(
            "INSERT INTO mesh_join_requests (mesh_id, token, peers) VALUES ($1, $2, $3)",
            meshId,
            invite["token"],
            invite["peers"],
        )
        await logActivity(conn, meshId, "system", f"Joining the mesh {invite['name']}")
        await syncRunFlag(conn)
    return meshId


async def redeemInvite(
    conn: asyncpg.Connection, identity: Identity, meshId: int, token: str, joinerKey: str, joinerName: str
) -> Record:
    """
    Run by the inviting instance's mesh node when a new instance presents an invite secret.
    Signs member.add for the joiner when the secret is valid. Raises MeshError otherwise.
    """
    async with conn.transaction():
        invite = await conn.fetchrow(
            """
            SELECT id FROM mesh_invites
            WHERE mesh_id = $1 AND token_hash = $2 AND revoked_at IS NULL
              AND expires_at > (NOW() AT TIME ZONE 'UTC') AND uses < max_uses
            FOR UPDATE
            """,
            meshId,
            tokenHash(token),
        )
        if not invite:
            raise MeshError("invite is unknown, used up, expired or revoked")
        if not await _isAdmin(conn, meshId, identity.publicKey):
            raise MeshError("this instance is no longer an admin of the mesh")
        name = joinerName if records._isName(joinerName) else "Kinora"
        record = await writeRecord(
            conn, identity, meshId, "member.add", {"key": joinerKey, "name": name, "admin": False}
        )
        await conn.execute("UPDATE mesh_invites SET uses = uses + 1 WHERE id = $1", invite["id"])
        await logActivity(conn, meshId, "system", f"{name} joined with an invite", peerKey=joinerKey)
    return record


async def revokeMember(conn: asyncpg.Connection, identity: Identity, meshId: int, key: str) -> None:
    if not await _isAdmin(conn, meshId, identity.publicKey):
        raise MeshError("Only a mesh admin can remove members")
    if key == identity.publicKey:
        raise MeshError("Leave the mesh instead of removing this instance")
    target = await conn.fetchrow(
        "SELECT is_admin, is_owner, is_coowner FROM mesh_members "
        "WHERE mesh_id = $1 AND public_key = $2 AND revoked_at IS NULL",
        meshId,
        key,
    )
    anchor = await conn.fetchval("SELECT owner_key FROM meshes WHERE id = $1", meshId)
    if (target and target["is_owner"]) or (not target and key == anchor):
        raise MeshError("The mesh owner cannot be removed")
    powers = await ownerPowers(conn, meshId, identity.publicKey)
    if target and target["is_coowner"] and not powers["owner"]:
        raise MeshError("Only the mesh owner can remove a co-owner")
    # Every record from a revoked key is refused, including the member.add records it signed
    # while it was an admin. So removing an admin re-signs those memberships, and only the
    # owner or a co-owner, whose own membership the trust anchor vouches for, can do that.
    removingAdmin = bool(target and (target["is_admin"] or target["is_coowner"]))
    if removingAdmin and not (powers["owner"] or powers["coowner"]):
        raise MeshError("Only the mesh owner or a co-owner can remove an admin")
    async with conn.transaction():
        try:
            if removingAdmin:
                await resignMembersAddedBy(conn, identity, meshId, key)
            await writeRecord(conn, identity, meshId, "member.revoke", {"key": key})
        except RecordError as e:
            raise MeshError(str(e)) from e
        await logActivity(conn, meshId, "system", "Removed a member", peerKey=key)


async def setCoowner(conn: asyncpg.Connection, identity: Identity, meshId: int, key: str, active: bool) -> None:
    """Name a member co-owner, or end that role. Only the owner may, apart from a co-owner stepping down."""
    powers = await ownerPowers(conn, meshId, identity.publicKey)
    if not powers["owner"] and not (key == identity.publicKey and not active and powers["coowner"]):
        raise MeshError("Only the mesh owner can name or remove co-owners")
    async with conn.transaction():
        try:
            await writeRecord(conn, identity, meshId, "mesh.coowner", {"key": key, "active": active})
        except RecordError as e:
            raise MeshError(str(e).capitalize()) from e
        await logActivity(conn, meshId, "system", "Named a co-owner" if active else "Removed a co-owner", peerKey=key)


async def resignMembersAddedBy(conn: asyncpg.Connection, identity: Identity, meshId: int, adminKey: str) -> int:
    """
    Sign member.add again, as this owner or co-owner, for every current member that adminKey
    added, following a member that rotated since to its current key.
    """
    rows = await conn.fetch(
        """
        WITH RECURSIVE chain AS (
            SELECT mm.public_key, mm.rotated_to, 0 AS depth
            FROM mesh_records r
            JOIN mesh_members mm ON mm.mesh_id = r.mesh_id AND mm.public_key = r.payload::jsonb -> 'body' ->> 'key'
            WHERE r.mesh_id = $1 AND r.kind = 'member.add' AND r.author_key = $2
              AND r.expires_at > (NOW() AT TIME ZONE 'UTC')
            UNION
            SELECT next.public_key, next.rotated_to, chain.depth + 1
            FROM chain JOIN mesh_members next ON next.mesh_id = $1 AND next.public_key = chain.rotated_to
            WHERE chain.depth < 64
        )
        SELECT DISTINCT mm.public_key, mm.display_name, mm.is_admin, mm.is_owner, mm.is_coowner
        FROM chain JOIN mesh_members mm ON mm.mesh_id = $1 AND mm.public_key = chain.public_key
        WHERE mm.revoked_at IS NULL AND mm.public_key <> $2
        """,
        meshId,
        adminKey,
    )
    for row in rows:
        await writeRecord(
            conn,
            identity,
            meshId,
            "member.add",
            {
                "key": row["public_key"],
                "name": row["display_name"] or "Kinora",
                "admin": bool(row["is_admin"] or row["is_owner"] or row["is_coowner"]),
            },
        )
    return len(rows)


async def resignAfterRevocation(
    conn: asyncpg.Connection, identity: Identity, meshId: int, revokedKey: str, ownerChanged: bool = False
) -> int:
    """
    Keep the memberships a revoked key vouched for checkable. Run by the owner and the
    co-owners when a member's key.revoke arrives. When this instance took over as owner, it
    signs every membership and co-owner record again, since the old anchor no longer counts.
    When the owner changed and this instance is not the new one, the new owner does it.
    Returns the number of records written.
    """
    powers = await ownerPowers(conn, meshId, identity.publicKey)
    if not powers["owner"] and not powers["coowner"]:
        return 0
    anchor = await conn.fetchval("SELECT owner_key FROM meshes WHERE id = $1", meshId)
    if ownerChanged and anchor != identity.publicKey:
        return 0
    written = 0
    if powers["owner"] and anchor == identity.publicKey:
        selfSigned = await conn.fetchval(
            """
            SELECT 1 FROM mesh_records WHERE mesh_id = $1 AND kind = 'member.add' AND author_key = $2
              AND expires_at > (NOW() AT TIME ZONE 'UTC') AND payload::jsonb -> 'body' ->> 'key' = $2
            """,
            meshId,
            identity.publicKey,
        )
        if not selfSigned:
            # This instance became the anchor, so it signs its own membership and then every other one.
            await writeRecord(
                conn,
                identity,
                meshId,
                "member.add",
                {"key": identity.publicKey, "name": identity.displayName or "Kinora", "admin": True},
            )
            others = await conn.fetch(
                "SELECT public_key, display_name, is_admin, is_coowner FROM mesh_members "
                "WHERE mesh_id = $1 AND revoked_at IS NULL AND public_key <> $2 ORDER BY added_at",
                meshId,
                identity.publicKey,
            )
            for row in others:
                await writeRecord(
                    conn,
                    identity,
                    meshId,
                    "member.add",
                    {
                        "key": row["public_key"],
                        "name": row["display_name"] or "Kinora",
                        "admin": bool(row["is_admin"] or row["is_coowner"]),
                    },
                )
            for row in others:
                if row["is_coowner"]:
                    await writeRecord(
                        conn, identity, meshId, "mesh.coowner", {"key": row["public_key"], "active": True}
                    )
            return 1 + len(others) + sum(1 for r in others if r["is_coowner"])
    written += await resignMembersAddedBy(conn, identity, meshId, revokedKey)
    if powers["owner"]:
        coowners = await conn.fetch(
            """
            SELECT DISTINCT mm.public_key FROM mesh_members mm
            JOIN mesh_records r ON r.mesh_id = mm.mesh_id AND r.kind = 'mesh.coowner' AND r.author_key = $2
             AND r.expires_at > (NOW() AT TIME ZONE 'UTC') AND r.payload::jsonb -> 'body' ->> 'key' = mm.public_key
            WHERE mm.mesh_id = $1 AND mm.is_coowner AND mm.revoked_at IS NULL
            """,
            meshId,
            revokedKey,
        )
        for row in coowners:
            await writeRecord(conn, identity, meshId, "mesh.coowner", {"key": row["public_key"], "active": True})
            written += 1
    return written


async def leaveMesh(
    conn: asyncpg.Connection, meshId: int, forget: bool = False, identity: Optional[Identity] = None
) -> bool:
    """
    Forget a mesh locally. Other members keep their copy until an admin removes this key.
    With forget, this instance first signs a forget record asking them to delete what it
    wrote, and the mesh node deletes the mesh once the request had time to reach them.
    Returns True when the forget request was written.
    """
    name = await conn.fetchval("SELECT name FROM meshes WHERE id = $1", meshId)
    if forget and identity is not None and await _isMember(conn, meshId, identity.publicKey):
        pending = await conn.fetchval("SELECT 1 FROM mesh_join_requests WHERE mesh_id = $1", meshId)
        if not pending:
            async with conn.transaction():
                await writeRecord(conn, identity, meshId, "forget", {})
                await conn.execute(
                    "UPDATE meshes SET leave_requested_at = (NOW() AT TIME ZONE 'UTC') WHERE id = $1", meshId
                )
                await logActivity(
                    conn,
                    meshId,
                    "system",
                    f"Leaving the mesh {name}. Asked the members to forget this instance's records",
                )
            return True
    async with conn.transaction():
        await conn.execute("DELETE FROM meshes WHERE id = $1", meshId)
        # The mesh's facts went with it, so the release rows they made are fixed or removed.
        await facts.removeOrphanRows(conn)
        await logActivity(conn, None, "system", f"Left the mesh {name}")
        await syncRunFlag(conn)
    return False


async def memberList(conn: asyncpg.Connection, meshId: int) -> List[Dict[str, Any]]:
    rows = await conn.fetch(
        """
        SELECT public_key, display_name, is_admin, is_owner, is_coowner, host, port, last_seen_at, revoked_at,
               rotated_to
        FROM mesh_members WHERE mesh_id = $1
        ORDER BY revoked_at IS NOT NULL, is_owner DESC, is_coowner DESC, is_admin DESC, display_name
        """,
        meshId,
    )
    return [dict(r) for r in rows]
