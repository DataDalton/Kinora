"""
Backing up, replacing and ending this instance's mesh key.

The key part of a backup, see backup, which encrypts it with the settings under one password:
- backupPayload holds the private key, the instance name, and each mesh with the addresses of
  its members, so a fresh install can reconnect to its meshes without new invites
- installIdentity makes such a payload this instance's key and queues the reconnects
- _deriveKey turns the password into the encryption key with Argon2id, and refuses settings
  outside the bounds below, so a crafted file cannot make the derivation take unbounded
  memory or time

Rotation writes key.rotate in every mesh, signed by the old key with the new key's proof,
then makes the new key current. The old key is kept as the retired key for a while, only so
the mesh node can reach members that have not seen the rotation yet and pass it on.

Members refuse every membership record the old key signs once they applied the rotation, see
membership. So the new key signs again, in the same transaction, the memberships, removals and
co-owner namings the old key wrote that still hold, and a member that receives the old records
after the rotation still builds the same member list from the new ones.

The old key also signs a key.revoke for each mesh at rotation time, kept in
mesh_key_revocations without being published. revokeRetiredKeys publishes them, so the old key
can be ended when it leaks later, even once its private key was wiped after RETIRED_KEEP_DAYS.

Self-revoke writes key.revoke in every mesh and gives the instance a new key that belongs to
no mesh. The old key is kept as the retired key for a while, only so the mesh node can pass
the revocation to members that have not seen it. Joining again needs new invites.
"""

import base64
import datetime
from typing import Any, Dict, List, Optional, Tuple

import asyncpg
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.services.mesh import membership, records
from app.services.mesh.identity import Identity, publicKeyHex
from app.core.clock import utcNowNaive

MIN_PASSPHRASE_LENGTH = 12

# Argon2id settings for new backups, from the RFC 9106 second recommended option.
ARGON2_MEMORY_KIB = 64 * 1024
ARGON2_ITERATIONS = 3
ARGON2_LANES = 4
# Largest settings an imported file may ask for.
ARGON2_MAX_MEMORY_KIB = 1024 * 1024
ARGON2_MAX_ITERATIONS = 10
ARGON2_MAX_LANES = 16

# Member addresses kept per mesh in a backup.
BACKUP_MAX_PEERS = 8

# How long a retired key is kept for reaching members that missed a rotation or a revocation.
RETIRED_KEEP_DAYS = 30

_RAW = serialization.Encoding.Raw
_RAW_PRIVATE = serialization.PrivateFormat.Raw


class MeshKeyError(ValueError):
    """A key operation was refused, with a message fit for the settings page."""


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(text: Any) -> bytes:
    if not isinstance(text, str):
        raise MeshKeyError("The backup file is damaged")
    try:
        return base64.b64decode(text, validate=True)
    except ValueError as e:
        raise MeshKeyError("The backup file is damaged") from e


def _deriveKey(passphrase: str, kdf: Dict[str, Any]) -> bytes:
    salt = _unb64(kdf.get("salt"))
    secret = passphrase.encode("utf-8")
    if kdf.get("name") == "argon2id":
        from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

        memory, iterations, lanes = kdf.get("memory_kib"), kdf.get("iterations"), kdf.get("lanes")
        if not all(isinstance(v, int) and not isinstance(v, bool) for v in (memory, iterations, lanes)):
            raise MeshKeyError("The backup file is damaged")
        if not (8 * lanes <= memory <= ARGON2_MAX_MEMORY_KIB and 1 <= iterations <= ARGON2_MAX_ITERATIONS):
            raise MeshKeyError("The backup file asks for key settings outside the allowed range")
        if not 1 <= lanes <= ARGON2_MAX_LANES:
            raise MeshKeyError("The backup file asks for key settings outside the allowed range")
        return Argon2id(salt=salt, length=32, iterations=iterations, lanes=lanes, memory_cost=memory).derive(secret)
    raise MeshKeyError("The backup file uses a key derivation this version does not know")


async def backupPayload(conn: asyncpg.Connection, identity: Identity) -> Dict[str, Any]:
    """What a backup holds, the key, the instance name and each confirmed mesh with member addresses."""
    meshes: List[Dict[str, Any]] = []
    rows = await conn.fetch(
        """
        SELECT m.id, m.mesh_uid, m.name, m.owner_key FROM meshes m
        JOIN mesh_members me ON me.mesh_id = m.id AND me.public_key = $1 AND me.revoked_at IS NULL
        WHERE m.leave_requested_at IS NULL AND NOT EXISTS (SELECT 1 FROM mesh_join_requests j WHERE j.mesh_id = m.id)
        ORDER BY m.id
        """,
        identity.publicKey,
    )
    for row in rows:
        peers = await conn.fetch(
            """
            SELECT public_key, host, port FROM mesh_members
            WHERE mesh_id = $1 AND revoked_at IS NULL AND public_key <> $2 AND host IS NOT NULL AND port IS NOT NULL
            ORDER BY is_owner DESC, is_coowner DESC, is_admin DESC, last_seen_at DESC NULLS LAST LIMIT $3
            """,
            row["id"],
            identity.publicKey,
            BACKUP_MAX_PEERS,
        )
        meshes.append(
            {
                "mesh": row["mesh_uid"],
                "name": row["name"],
                "owner": row["owner_key"],
                "peers": [{"key": p["public_key"], "host": p["host"], "port": p["port"]} for p in peers],
            }
        )
    return {
        "private_key": identity.privateKey.private_bytes(_RAW, _RAW_PRIVATE, serialization.NoEncryption()).hex(),
        "display_name": identity.displayName,
        "meshes": meshes,
    }


async def installIdentity(conn: asyncpg.Connection, payload: Dict[str, Any], publicKey: str) -> int:
    """
    Make a decrypted key backup payload this instance's mesh key and queue a reconnect to each
    mesh it lists, inside the caller's transaction. Returns the meshes queued.
    """
    from app.core.security import encrypt_value

    privateKey = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(payload["private_key"]))
    if publicKeyHex(privateKey.public_key()) != publicKey:
        raise MeshKeyError("The backup file is damaged")
    displayName = payload.get("display_name")
    if displayName is not None and not records._isName(displayName):
        displayName = None
    restored = 0
    async with conn.transaction():
        await conn.execute(
            "UPDATE mesh_settings SET public_key = $1, private_key = $2, display_name = COALESCE($3, display_name), "
            "retired_public_key = NULL, retired_private_key = NULL, retired_at = NULL, retired_reason = NULL, "
            "updated_at = (NOW() AT TIME ZONE 'UTC') WHERE id = 1",
            publicKey,
            encrypt_value(payload["private_key"]),
            displayName,
        )
        for mesh in payload.get("meshes") or []:
            if not isinstance(mesh, dict):
                continue
            peers = [
                p
                for p in (mesh.get("peers") or [])[:BACKUP_MAX_PEERS]
                if isinstance(p, dict)
                and records._isKey(p.get("key"))
                and isinstance(p.get("host"), str)
                and records._isHost(p["host"])
                and records._isPort(p.get("port"))
            ]
            uid, owner = mesh.get("mesh"), mesh.get("owner")
            if not (isinstance(uid, str) and len(uid) == 32 and records._isKey(owner) and peers):
                continue
            meshId = await conn.fetchval(
                "INSERT INTO meshes (mesh_uid, name, owner_key) VALUES ($1, $2, $3) RETURNING id",
                uid,
                str(mesh.get("name") or "Mesh")[:100],
                owner,
            )
            # An empty secret reconnects as the member this key already is, with no invite.
            await conn.execute(
                "INSERT INTO mesh_join_requests (mesh_id, token, peers) VALUES ($1, '', $2)", meshId, peers
            )
            restored += 1
        await membership.logActivity(
            conn, None, "system", f"Imported a mesh key backup. Reconnecting to {restored} mesh(es)"
        )
        await membership.syncRunFlag(conn)
    return restored


async def _activeMeshIds(conn: asyncpg.Connection, key: str) -> List[int]:
    rows = await conn.fetch(
        """
        SELECT m.id FROM meshes m
        JOIN mesh_members me ON me.mesh_id = m.id AND me.public_key = $1 AND me.revoked_at IS NULL
        WHERE NOT EXISTS (SELECT 1 FROM mesh_join_requests j WHERE j.mesh_id = m.id)
        ORDER BY m.id
        """,
        key,
    )
    return [r["id"] for r in rows]


async def _storeKeys(conn: asyncpg.Connection, current: Ed25519PrivateKey, retired: Identity, reason: str) -> str:
    from app.core.security import encrypt_value

    publicKey = publicKeyHex(current.public_key())
    await conn.execute(
        """
        UPDATE mesh_settings SET public_key = $1, private_key = $2, retired_public_key = $3,
            retired_private_key = $4, retired_at = (NOW() AT TIME ZONE 'UTC'), retired_reason = $5, updated_at = (NOW() AT TIME ZONE 'UTC')
        WHERE id = 1
        """,
        publicKey,
        encrypt_value(current.private_bytes(_RAW, _RAW_PRIVATE, serialization.NoEncryption()).hex()),
        retired.publicKey,
        encrypt_value(retired.privateKey.private_bytes(_RAW, _RAW_PRIVATE, serialization.NoEncryption()).hex()),
        reason,
    )
    return publicKey


async def _resignAsNewKey(conn: asyncpg.Connection, newIdentity: Identity, meshId: int, oldKey: str) -> int:
    """
    Sign again as the new key the membership records the old key wrote that still hold in a
    mesh: the member.add of each current member, the member.revoke of each key still removed,
    and the mesh.coowner naming of each current co-owner. A member the old key added that has
    since rotated is followed along its rotations, and its current key is added, since a new
    member refuses the old key's records once it applied the rotation and could not reach the
    current key through them. Returns the records written.
    """
    added = await conn.fetch(
        """
        WITH RECURSIVE chain AS (
            SELECT mm.public_key, mm.rotated_to, 0 AS depth
            FROM mesh_records r
            JOIN mesh_members mm ON mm.mesh_id = r.mesh_id AND mm.public_key = r.payload::jsonb -> 'body' ->> 'key'
            WHERE r.mesh_id = $1 AND r.author_key = $2 AND r.kind = 'member.add'
            UNION
            SELECT next.public_key, next.rotated_to, chain.depth + 1
            FROM chain JOIN mesh_members next ON next.mesh_id = $1 AND next.public_key = chain.rotated_to
            WHERE chain.depth < 64
        )
        SELECT DISTINCT mm.public_key, mm.display_name, mm.is_admin, mm.is_owner, mm.is_coowner
        FROM chain JOIN mesh_members mm ON mm.mesh_id = $1 AND mm.public_key = chain.public_key
        WHERE mm.revoked_at IS NULL AND mm.public_key NOT IN ($2, $3)
        ORDER BY mm.public_key
        """,
        meshId,
        oldKey,
        newIdentity.publicKey,
    )
    removed = await conn.fetch(
        """
        SELECT DISTINCT mm.public_key FROM mesh_records r
        JOIN mesh_members mm ON mm.mesh_id = r.mesh_id AND mm.public_key = r.payload::jsonb -> 'body' ->> 'key'
        WHERE r.mesh_id = $1 AND r.author_key = $2 AND r.kind = 'member.revoke'
          AND mm.revoked_at IS NOT NULL AND mm.rotated_to IS NULL
        ORDER BY mm.public_key
        """,
        meshId,
        oldKey,
    )
    named = await conn.fetch(
        """
        SELECT DISTINCT mm.public_key FROM mesh_records r
        JOIN mesh_members mm ON mm.mesh_id = r.mesh_id AND mm.public_key = r.payload::jsonb -> 'body' ->> 'key'
        WHERE r.mesh_id = $1 AND r.author_key = $2 AND r.kind = 'mesh.coowner'
          AND mm.is_coowner AND mm.revoked_at IS NULL
        ORDER BY mm.public_key
        """,
        meshId,
        oldKey,
    )
    for row in added:
        await membership.writeRecord(
            conn,
            newIdentity,
            meshId,
            "member.add",
            {
                "key": row["public_key"],
                "name": row["display_name"] or "Kinora",
                "admin": bool(row["is_admin"] or row["is_owner"] or row["is_coowner"]),
            },
        )
    for row in removed:
        await membership.writeRecord(conn, newIdentity, meshId, "member.revoke", {"key": row["public_key"]})
    for row in named:
        await membership.writeRecord(
            conn, newIdentity, meshId, "mesh.coowner", {"key": row["public_key"], "active": True}
        )
    return len(added) + len(removed) + len(named)


async def _keepRevocation(conn: asyncpg.Connection, oldIdentity: Identity, meshId: int) -> None:
    """Sign a key.revoke for the old key in a mesh and keep it unpublished, for revokeRetiredKeys."""
    meshUid = await conn.fetchval("SELECT mesh_uid FROM meshes WHERE id = $1", meshId)
    record = records.build(meshUid, "key.revoke", oldIdentity.publicKey, {}, oldIdentity.sign)
    await conn.execute(
        """
        INSERT INTO mesh_key_revocations (mesh_id, public_key, payload, signature) VALUES ($1, $2, $3, $4)
        ON CONFLICT (mesh_id, public_key) DO NOTHING
        """,
        meshId,
        oldIdentity.publicKey,
        record.payload,
        record.signature,
    )


async def rotateKey(
    conn: asyncpg.Connection, identity: Identity, newKey: Optional[Ed25519PrivateKey] = None
) -> Dict[str, Any]:
    """
    Move this instance to a new key in every mesh it belongs to. In each mesh the old key writes
    key.rotate, the new key signs again what the old key vouched for, and the old key signs a
    key.revoke that is kept for later. Returns the new key, the mesh count and the records
    signed again.
    """
    newKey = newKey or Ed25519PrivateKey.generate()
    newPublic = publicKeyHex(newKey.public_key())
    newIdentity = Identity(newPublic, newKey, identity.displayName)
    proof = newKey.sign(records.rotationStatement(identity.publicKey, newPublic)).hex()
    resigned = 0
    async with conn.transaction():
        meshIds = await _activeMeshIds(conn, identity.publicKey)
        for meshId in meshIds:
            try:
                await membership.writeRecord(conn, identity, meshId, "key.rotate", {"new": newPublic, "proof": proof})
                resigned += await _resignAsNewKey(conn, newIdentity, meshId, identity.publicKey)
                await _keepRevocation(conn, identity, meshId)
            except records.RecordError as e:
                raise MeshKeyError(f"Could not rotate the key in mesh {meshId}. {e}") from e
        await _storeKeys(conn, newKey, identity, "rotated")
        await membership.logActivity(
            conn,
            None,
            "system",
            f"Moved this instance to a new mesh key {newPublic[:12]} in {len(meshIds)} mesh(es) "
            f"and signed {resigned} membership record(s) again with it",
        )
    return {"public_key": newPublic, "meshes": len(meshIds), "resigned": resigned}


async def pendingRevocations(conn: asyncpg.Connection) -> int:
    """Kept key.revoke records of keys this instance rotated away from that are not published yet."""
    return await conn.fetchval("SELECT COUNT(*) FROM mesh_key_revocations WHERE published_at IS NULL")


async def revokeRetiredKeys(conn: asyncpg.Connection) -> Dict[str, Any]:
    """
    Publish every kept key.revoke of a key this instance rotated away from, so members end the
    old key for good, for an old key that leaked. Works after the old private key was wiped,
    since each record was signed at rotation time. Returns the keys and meshes ended.
    """
    rows = await conn.fetch(
        "SELECT mesh_id, public_key, payload, signature FROM mesh_key_revocations WHERE published_at IS NULL "
        "ORDER BY mesh_id, public_key"
    )
    async with conn.transaction():
        for row in rows:
            try:
                record = records.parse(row["payload"], row["signature"])
                await membership.storeRecord(conn, row["mesh_id"], record)
            except records.RecordError as e:
                raise MeshKeyError(
                    f"Could not end the old key {row['public_key'][:12]} in mesh {row['mesh_id']}. {e}"
                ) from e
            await conn.execute(
                "UPDATE mesh_key_revocations SET published_at = (NOW() AT TIME ZONE 'UTC') WHERE mesh_id = $1 AND public_key = $2",
                row["mesh_id"],
                row["public_key"],
            )
        endedKeys = len({r["public_key"] for r in rows})
        if endedKeys:
            await membership.logActivity(
                conn, None, "system", f"Ended {endedKeys} old mesh key(s) this instance rotated away from"
            )
    return {"keys": endedKeys, "meshes": len({r["mesh_id"] for r in rows})}


async def revokeKey(conn: asyncpg.Connection, identity: Identity) -> Dict[str, Any]:
    """
    End this instance's key in every mesh and give it a new key that belongs to none. The kept
    key.revoke records of keys it rotated away from earlier are published too, since a leak of
    the current key may reach the older ones.
    """
    newKey = Ed25519PrivateKey.generate()
    events: List[Dict[str, Any]] = []
    async with conn.transaction():
        await revokeRetiredKeys(conn)
        meshIds = await _activeMeshIds(conn, identity.publicKey)
        for meshId in meshIds:
            try:
                await membership.writeRecord(conn, identity, meshId, "key.revoke", {}, events=events)
            except records.RecordError as e:
                raise MeshKeyError(f"Could not end the key in mesh {meshId}. {e}") from e
        newPublic = await _storeKeys(conn, newKey, identity, "revoked")
        await membership.logActivity(
            conn,
            None,
            "system",
            f"Ended the mesh key {identity.publicKey[:12]} in {len(meshIds)} mesh(es). "
            "This instance needs new invites to join again",
        )
    return {"public_key": newPublic, "meshes": len(meshIds)}


async def loadRetiredIdentity(conn: asyncpg.Connection) -> Optional[Tuple[Identity, str]]:
    """The retired key and why it was retired, while it is kept for reaching members. None after that."""
    from app.core.security import decrypt_value

    row = await conn.fetchrow(
        "SELECT retired_public_key, retired_private_key, retired_at, retired_reason, display_name "
        "FROM mesh_settings WHERE id = 1"
    )
    if not row or not row["retired_private_key"] or not row["retired_at"]:
        return None
    if row["retired_at"] < utcNowNaive() - datetime.timedelta(days=RETIRED_KEEP_DAYS):
        await conn.execute(
            "UPDATE mesh_settings SET retired_private_key = NULL WHERE id = 1 AND retired_at = $1", row["retired_at"]
        )
        return None
    privateKey = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(decrypt_value(row["retired_private_key"])))
    return Identity(publicKeyHex(privateKey.public_key()), privateKey, row["display_name"]), row["retired_reason"]
