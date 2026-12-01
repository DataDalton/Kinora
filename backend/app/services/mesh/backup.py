"""
One encrypted backup of the mesh key, its meshes and the settings, under one password.

The owner makes a backup on this instance with a password only the owner knows. Kinora reads
the settings in BACKUP_TABLES, leaves every secret out, compresses them, and encrypts them here
with AES-256-GCM under a key derived from the password with Argon2id, see keys. The password is
never stored or sent. One backup makes two texts under the same password and serial:
- the backup file the owner keeps, which always holds the mesh key with its meshes and member
  addresses, see keys.backupPayload, and the settings
- the copy members of private meshes hold, with the settings, and the mesh key only when
  backup_include_key is on
Members only ever hold the ciphertext, and the header they can read names only the owner key,
the serial and the derivation settings, all authenticated with the ciphertext.

Secrets are left out rather than encrypted, so a weak password never exposes them:
- app settings Kinora stores encrypted, and any setting whose name says it is a key, password,
  token or secret
- download client passwords and custom indexer credentials
- fields of JSON settings with such names, such as the gluetun API key
- a URL whose query carries such a parameter is left out whole
After a restore they are entered again. A restore never clears a secret already present, since
a JSON setting is merged into the one there and a column left out is never written.

Placement. With backup on, the mesh node sends the newest copy to copiesFor members that
hold backups in an invite mesh where backup is on, see protocol for bput, bheld, bget, bblob and
bdrop. Members that held an older version are preferred, so they replace it. A new backup
replaces the older one everywhere it was held. Holders keep it for HELD_KEEP_DAYS and the owner's
node refreshes it every REFRESH_DAYS while connected. Turning backup off asks every holder to
delete it.

Holding. A member with backuphold on holds at most one backup per member key, up to
BACKUP_MAX_BLOB characters each and backup_hold_cap_kb in all. It deletes a member's backup when
that member asks, leaves or is removed, when it expires, and when holding is turned off.

Restore is one flow. importBackup opens the backup file with its password. On an instance in no
mesh it installs the mesh key from the file, queues a reconnect to each of its meshes and asks
the members for their copy, which is newer than the file when a backup was made after it. A
member can also save the copy it holds as a file and hand it over, and that file is opened the
same way. Then preview shows every setting the newest copy would add or change, and restore
applies exactly that only after confirmation. It never deletes anything, and rows and columns the
backup does not hold stay as they are.

Rows are matched by the columns that name them on any install, never by id. A column that
points at a row of another table by id, such as the transcoding profile of a transcoding rule,
is held as that row's name instead and turned back into the id found here when the restore
writes it, see TableSpec.refs. A row whose named row is missing here is skipped and reported.

The global meshes never carry any of this. Every query here is limited to invite meshes.
"""

import asyncio
import datetime
import hashlib
import json
import logging
import math
import os
import re
import time
import urllib.parse
import zlib
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import asyncpg
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.services.mesh import keys, protocol, records, reports
from app.services.mesh.records import Record, RecordError
from app.core.clock import utcNowNaive

logger = logging.getLogger("kinora.mesh")

FORMAT = "kinora-settings-backup"
VERSION = 1
MIN_PASSWORD_LENGTH = keys.MIN_PASSPHRASE_LENGTH

# A held backup is kept this long after it was last stored or refreshed, and the owner's node
# refreshes it once this old.
HELD_KEEP_DAYS = 180
REFRESH_DAYS = 30

# Seconds a bput waits for its bheld before it may go out again, and seconds before a member
# that refused one is asked again.
PUT_RETRY_SECONDS = 300
REFUSED_RETRY_SECONDS = 6 * 3600

# Members that hold this instance's backup at once, picked by copiesFor. COPIES_MAX matches
# the bound the backup_copies column checks.
COPIES_TARGET = 3
COPIES_MAX = 8

# Seconds between bget messages to one member while a fetch is requested.
FETCH_RETRY_SECONDS = 120

# A backup.hold record is republished once it is this close to expiring.
HOLD_RENEW_DAYS = 2

# Largest plaintext a backup may inflate to, so a crafted backup cannot take unbounded memory.
MAX_PLAINTEXT_BYTES = 16 * 1024 * 1024

# Names that mark a secret in a setting key, a JSON field or a URL query parameter.
SECRET_NAME = re.compile(r"api_?key|apikey|password|passwd|passkey|secret|token|private_key|credential|cookie", re.I)

_COMMON = ("id", "created_at", "updated_at")


class BackupError(ValueError):
    """A backup operation was refused, with a message fit for the settings page."""


class _RowSkipped(Exception):
    """One row of a restore cannot be written here, such as a rule whose named profile is missing."""


@dataclass(frozen=True)
class TableSpec:
    table: str
    label: str
    # The columns that name a row on any instance, since ids differ between installs.
    keys: Tuple[str, ...]
    exclude: Tuple[str, ...] = _COMMON
    # When set, only these columns besides the keys are kept.
    include: Optional[Tuple[str, ...]] = None
    where: Optional[str] = None
    # Whether a row missing here may be added, false for single row settings.
    insert: bool = True
    # Columns holding the id of a row in another table, as (column, table, name column, held as).
    # The backup holds the named row's name under the held as field in place of the id.
    refs: Tuple[Tuple[str, str, str, str], ...] = ()


MESH_CHOICE_COLUMNS = tuple(
    reports.FEATURE_COLUMNS
    + list(reports.MODES.values())
    + list(reports.SERVE_SWITCHES.values())
    + reports.SEED_HELP_COLUMNS
    + ["search_cache_hours", "search_cache_manual"]
)

BACKUP_TABLES: Tuple[TableSpec, ...] = (
    TableSpec("app_settings", "App settings", ("key",), where="NOT is_encrypted AND key NOT LIKE '%\\_state'"),
    TableSpec("media_profiles", "Media profiles", ("name",)),
    TableSpec(
        "root_folders",
        "Root folders",
        ("media_type", "root_path"),
        exclude=_COMMON
        + ("total_space_bytes", "free_space_bytes", "last_health_check", "health_status", "health_message"),
    ),
    TableSpec("folder_selection_settings", "Folder selection", ("media_type",)),
    TableSpec(
        "download_clients",
        "Download clients",
        ("name",),
        exclude=_COMMON + ("encrypted_password", "test_status", "last_tested"),
    ),
    TableSpec(
        "custom_indexers",
        "Custom indexers",
        ("name",),
        exclude=_COMMON + ("credentials", "last_test_at", "last_test_ok", "last_test_message"),
    ),
    TableSpec("indexer_sharing", "Indexer sharing", ("indexer",), exclude=("updated_at",)),
    TableSpec("indexer_seed_rules", "Indexer seeding rules", ("indexer",)),
    TableSpec("trusted_uploaders", "Trusted uploaders", ("display_name",)),
    TableSpec(
        "proactive_settings",
        "Proactive indexing",
        ("id",),
        include=("enabled", "movie_count", "show_count", "anime_count", "artist_count", "album_count", "track_count"),
        insert=False,
    ),
    TableSpec("mesh_settings", "Mesh choices", ("id",), include=MESH_CHOICE_COLUMNS, insert=False),
    TableSpec("transcoding_profiles", "Transcoding profiles", ("name",)),
    TableSpec(
        "transcoding_rules",
        "Transcoding rules",
        ("name",),
        refs=(("profile_id", "transcoding_profiles", "name", "profile_name"),),
    ),
)

# What the settings page lists as left out of every backup.
LEFT_OUT = [
    "Download client passwords",
    "Custom indexer credentials",
    "API keys, tokens and other app settings Kinora stores encrypted",
    "Library contents, history and the activity log",
]


def _utc(seconds: float) -> datetime.datetime:
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).replace(tzinfo=None)


# Leaving secrets out


class _Dropped(Exception):
    """A value that cannot be kept without its secret part."""


def _scrubUrl(value: str) -> str:
    """The URL as it is, or _Dropped when its query carries a secret parameter."""
    if "://" not in value or "?" not in value:
        return value
    try:
        query = urllib.parse.urlsplit(value).query
    except ValueError:
        return value
    if any(SECRET_NAME.search(name) for name, _value in urllib.parse.parse_qsl(query, keep_blank_values=True)):
        raise _Dropped()
    return value


def scrub(value: Any) -> Any:
    """The value with secret fields of JSON objects left out. Raises _Dropped for a URL with a secret."""
    if isinstance(value, dict):
        kept = {}
        for name, item in value.items():
            if SECRET_NAME.search(str(name)):
                continue
            try:
                kept[name] = scrub(item)
            except _Dropped:
                continue
        return kept
    if isinstance(value, list):
        return [scrub(item) for item in value]
    if isinstance(value, str):
        return _scrubUrl(value)
    return value


def scrubRow(spec: TableSpec, row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The columns of a row a backup may hold, or None for a row that is a secret itself."""
    if spec.table == "app_settings" and SECRET_NAME.search(str(row.get("key") or "")):
        return None
    kept: Dict[str, Any] = {}
    for column, value in row.items():
        if column in spec.exclude and column not in spec.keys:
            continue
        if spec.include is not None and column not in spec.include and column not in spec.keys:
            continue
        try:
            kept[column] = scrub(value)
        except _Dropped:
            if column in spec.keys:
                return None
    return kept


async def _tableExists(conn: asyncpg.Connection, table: str) -> bool:
    return bool(await conn.fetchval("SELECT to_regclass($1) IS NOT NULL", f"public.{table}"))


async def _refNames(conn: asyncpg.Connection, table: str, nameColumn: str) -> Dict[Any, Any]:
    """The name of every row of a table by its id."""
    rows = await conn.fetch(f'SELECT id, "{nameColumn}" AS name FROM "{table}"')
    return {r["id"]: r["name"] for r in rows}


async def _readRows(conn: asyncpg.Connection, spec: TableSpec) -> List[Dict[str, Any]]:
    where = f" WHERE {spec.where}" if spec.where else ""
    rows = await conn.fetch(f'SELECT to_jsonb(t)::text AS row FROM "{spec.table}" t{where}')
    names = {ref[0]: await _refNames(conn, ref[1], ref[2]) for ref in spec.refs}
    kept = []
    for row in rows:
        scrubbed = scrubRow(spec, json.loads(row["row"]))
        if scrubbed is None:
            continue
        for column, _table, _nameColumn, heldAs in spec.refs:
            if column in scrubbed:
                scrubbed[heldAs] = names[column].get(scrubbed.pop(column))
        kept.append(scrubbed)
    return kept


async def collectSettings(conn: asyncpg.Connection) -> Dict[str, List[Dict[str, Any]]]:
    """Every row of BACKUP_TABLES with its secrets left out, by table."""
    tables: Dict[str, List[Dict[str, Any]]] = {}
    for spec in BACKUP_TABLES:
        if await _tableExists(conn, spec.table):
            tables[spec.table] = await _readRows(conn, spec)
    return tables


# Encryption


def _header(envelope: Dict[str, Any]) -> bytes:
    return records.canonical({k: v for k, v in envelope.items() if k != "ciphertext"}).encode("utf-8")


def encrypt(payload: Dict[str, Any], ownerKey: str, password: str, serial: Optional[int] = None) -> str:
    """The backup text for a payload, encrypted under the password."""
    if len(password or "") < MIN_PASSWORD_LENGTH:
        raise BackupError(f"Use a password of at least {MIN_PASSWORD_LENGTH} characters")
    kdf = {
        "name": "argon2id",
        "salt": keys._b64(os.urandom(16)),
        "memory_kib": keys.ARGON2_MEMORY_KIB,
        "iterations": keys.ARGON2_ITERATIONS,
        "lanes": keys.ARGON2_LANES,
    }
    nonce = os.urandom(12)
    envelope: Dict[str, Any] = {
        "format": FORMAT,
        "version": VERSION,
        "owner": ownerKey,
        "serial": serial if serial is not None else int(time.time() * 1000),
        "made": int(time.time()),
        "kdf": kdf,
        "cipher": {"name": "aes-256-gcm", "nonce": keys._b64(nonce)},
    }
    plaintext = zlib.compress(json.dumps(payload, separators=(",", ":")).encode("utf-8"), 9)
    key = keys._deriveKey(password, kdf)
    envelope["ciphertext"] = keys._b64(AESGCM(key).encrypt(nonce, plaintext, _header(envelope)))
    return records.canonical(envelope)


def readHeader(text: Any) -> Dict[str, Any]:
    """The readable header of a backup, checked for shape only. Raises BackupError."""
    if not isinstance(text, str) or not 0 < len(text) <= protocol.BACKUP_MAX_BLOB:
        raise BackupError("That is not a Kinora backup, or it is too large")
    try:
        envelope = json.loads(text)
    except ValueError as e:
        raise BackupError("That is not a Kinora backup") from e
    if not isinstance(envelope, dict) or envelope.get("format") != FORMAT:
        raise BackupError("That is not a Kinora backup")
    if envelope.get("version") != VERSION:
        raise BackupError("The backup was made by a different Kinora version")
    if set(envelope) != {"format", "version", "owner", "serial", "made", "kdf", "cipher", "ciphertext"}:
        raise BackupError("The backup file is damaged")
    if not records._isKey(envelope["owner"]) or not protocol._isSerial(envelope["serial"]):
        raise BackupError("The backup file is damaged")
    if not records._isTime(envelope["made"]):
        raise BackupError("The backup file is damaged")
    cipher = envelope["cipher"]
    if not isinstance(cipher, dict) or cipher.get("name") != "aes-256-gcm" or not isinstance(envelope["kdf"], dict):
        raise BackupError("The backup file is damaged")
    return envelope


def decrypt(text: str, password: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """The header and payload of a backup. Raises BackupError for a wrong password or a changed file."""
    envelope = readHeader(text)
    try:
        nonce = keys._unb64(envelope["cipher"].get("nonce"))
        ciphertext = keys._unb64(envelope["ciphertext"])
        if len(nonce) != 12:
            raise BackupError("The backup file is damaged")
        key = keys._deriveKey(password or "", envelope["kdf"])
    except keys.MeshKeyError as e:
        raise BackupError(str(e)) from e
    try:
        packed = AESGCM(key).decrypt(nonce, ciphertext, _header(envelope))
    except InvalidTag as e:
        raise BackupError("The password is wrong or the backup was changed") from e
    inflater = zlib.decompressobj()
    try:
        plaintext = inflater.decompress(packed, MAX_PLAINTEXT_BYTES + 1)
        payload = json.loads(plaintext)
    except (zlib.error, ValueError) as e:
        raise BackupError("The backup file is damaged") from e
    if len(plaintext) > MAX_PLAINTEXT_BYTES or not isinstance(payload, dict):
        raise BackupError("The backup file is damaged")
    return envelope, payload


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# Making a backup


async def createBackup(conn: asyncpg.Connection, identity: Any, password: str) -> Dict[str, Any]:
    """
    Make the backup file the owner keeps and the copy members hold, in place of the previous
    copy. Both are encrypted under the password and share one serial, so a restore can tell
    whether members hold a newer copy than a file. Returns the file with its name and sizes.
    """
    if identity is None:
        raise BackupError("This instance has no mesh key yet. Create or join a mesh first")
    if len(password or "") < MIN_PASSWORD_LENGTH:
        raise BackupError(f"Use a password of at least {MIN_PASSWORD_LENGTH} characters")
    includeKey = bool(await conn.fetchval("SELECT backup_include_key FROM mesh_settings WHERE id = 1"))
    tables = await collectSettings(conn)
    keyPayload = await keys.backupPayload(conn, identity)
    serial = int(time.time() * 1000)
    fileText = await asyncio.to_thread(
        encrypt, {"tables": tables, "identity": keyPayload}, identity.publicKey, password, serial
    )
    if len(fileText) > protocol.BACKUP_MAX_BLOB:
        raise BackupError("The settings are too large for a backup")
    copyText = fileText
    if not includeKey:
        copyText = await asyncio.to_thread(
            encrypt, {"tables": tables, "identity": None}, identity.publicKey, password, serial
        )
    async with conn.transaction():
        await conn.execute(
            """
            INSERT INTO mesh_backup_own (id, serial, blob, digest, includes_key, created_at)
            VALUES (1, $1, $2, $3, $4, (NOW() AT TIME ZONE 'UTC'))
            ON CONFLICT (id) DO UPDATE SET serial = EXCLUDED.serial, blob = EXCLUDED.blob, digest = EXCLUDED.digest,
                includes_key = EXCLUDED.includes_key, created_at = (NOW() AT TIME ZONE 'UTC')
            """,
            serial,
            copyText,
            digest(copyText),
            includeKey,
        )
        from app.services.mesh import membership

        await membership.logActivity(
            conn,
            None,
            "system",
            "Made an encrypted backup of the mesh key and settings, with a copy for members"
            + (" that holds the mesh key" if includeKey else " that leaves the key out"),
        )
    return {
        "filename": f"kinora-backup-{identity.publicKey[:8]}-{serial}.json",
        "backup": fileText,
        "serial": serial,
        "size": len(copyText),
        "file_size": len(fileText),
        "rows": sum(len(v) for v in tables.values()),
        "includes_key": includeKey,
    }


async def deleteOwn(conn: asyncpg.Connection) -> None:
    """Delete the copy members hold, here. The mesh node then asks every holder to delete it too."""
    await conn.execute("DELETE FROM mesh_backup_own")


# Restoring


async def _columns(conn: asyncpg.Connection, table: str) -> Dict[str, str]:
    rows = await conn.fetch(
        "SELECT column_name, data_type FROM information_schema.columns WHERE table_schema = 'public' AND table_name = $1",
        table,
    )
    return {r["column_name"]: r["data_type"] for r in rows}


def _rowKey(spec: TableSpec, row: Dict[str, Any]) -> Tuple[Any, ...]:
    return tuple(row.get(k) for k in spec.keys)


def deepMerge(current: Any, incoming: Any) -> Any:
    """
    The value a column gets. A JSON object is merged into the one there, field by field and
    level by level, so fields the backup left out, secrets among them, stay as they are.
    """
    if isinstance(current, dict) and isinstance(incoming, dict):
        merged = dict(current)
        for name, value in incoming.items():
            merged[name] = deepMerge(current.get(name), value)
        return merged
    return incoming


async def buildPlan(conn: asyncpg.Connection, payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    What a restore of this payload would add and change here, table by table, and the exact
    values it would write. Rows the payload does not hold and rows that match are left alone.
    """
    tables = payload.get("tables") if isinstance(payload.get("tables"), dict) else {}
    plan: List[Dict[str, Any]] = []
    for spec in BACKUP_TABLES:
        incoming = tables.get(spec.table)
        if not isinstance(incoming, list) or not await _tableExists(conn, spec.table):
            continue
        columns = await _columns(conn, spec.table)
        current = {_rowKey(spec, row): row for row in await _readRows(conn, spec)}
        # Rows the backup cannot name here, such as secrets, are compared against everything.
        everything = await conn.fetch(f'SELECT to_jsonb(t)::text AS row FROM "{spec.table}" t')
        present = {_rowKey(spec, json.loads(r["row"])) for r in everything}
        added, changed, same = [], [], 0
        for raw in incoming:
            row = scrubRow(spec, raw) if isinstance(raw, dict) else None
            if row is None or any(k not in row or row[k] is None for k in spec.keys):
                continue
            heldAs = {ref[3] for ref in spec.refs}
            row = {
                c: v for c, v in row.items() if (c in columns and c not in {r[0] for r in spec.refs}) or c in heldAs
            }
            key = _rowKey(spec, row)
            if key not in current:
                if key in present or not spec.insert:
                    continue
                added.append({"key": list(key), "values": row})
                continue
            existing = current[key]
            values = {}
            for column, value in row.items():
                if column in spec.keys:
                    continue
                target = deepMerge(existing.get(column), value) if columns.get(column) == "jsonb" else value
                if target != existing.get(column):
                    values[column] = target
            if values:
                # The backup's own value is written, merged at apply time into the full value there.
                written = {c: row[c] for c in values}
                changed.append({"key": list(key), "values": written, "before": {c: existing.get(c) for c in values}})
            else:
                same += 1
        if added or changed or same:
            plan.append(
                {
                    "table": spec.table,
                    "label": spec.label,
                    "keys": list(spec.keys),
                    "added": added,
                    "changed": changed,
                    "same": same,
                }
            )
    return {"tables": plan}


async def _identityStep(conn: asyncpg.Connection, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Whether importBackup installs the payload's mesh key and rejoins its meshes, which happens
    only on an instance in no mesh. An instance that already uses the key rejoins the same way.
    """
    identity = payload.get("identity")
    if not isinstance(identity, dict):
        return None
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from app.services.mesh.identity import publicKeyHex

    try:
        privateKey = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(identity["private_key"]))
    except KeyError, TypeError, ValueError:
        return {"public_key": None, "applies": False, "reason": "The mesh key in the backup is damaged"}
    publicKey = publicKeyHex(privateKey.public_key())
    if await conn.fetchval("SELECT COUNT(*) FROM meshes"):
        current = await conn.fetchval("SELECT public_key FROM mesh_settings WHERE id = 1")
        if publicKey == current:
            return {"public_key": publicKey, "applies": False, "reason": "This instance already uses this mesh key"}
        return {
            "public_key": publicKey,
            "applies": False,
            "reason": "This instance belongs to a mesh, so its mesh key is kept. Leave every mesh to use the key in the file",
        }
    meshes = len([m for m in identity.get("meshes") or [] if isinstance(m, dict)])
    return {"public_key": publicKey, "applies": True, "reason": None, "meshes": meshes}


def planDigest(plan: Dict[str, Any]) -> str:
    return hashlib.sha256(records.canonical(plan).encode("utf-8")).hexdigest()


async def importBackup(conn: asyncpg.Connection, text: str, password: str) -> Dict[str, Any]:
    """
    Open a backup file with its password, the first step of a restore. When the file holds a
    mesh key and this instance is in no mesh, the key becomes this instance's key, each mesh in
    the file is queued to reconnect, and the members are asked for their copy, which may be
    newer than the file. No setting is written here, preview and restore do that.
    """
    envelope, payload = await asyncio.to_thread(decrypt, text, password)
    step = await _identityStep(conn, payload)
    if step and step["public_key"] and step["public_key"] != envelope["owner"]:
        raise BackupError("The backup file is damaged")
    installed = None
    if step and step["applies"]:
        async with conn.transaction():
            installed = await keys.installIdentity(conn, payload["identity"], step["public_key"])
            await requestFetch(conn)
    tables = payload.get("tables") if isinstance(payload.get("tables"), dict) else {}
    return {
        "serial": envelope["serial"],
        "made": envelope["made"],
        "owner": envelope["owner"],
        "identity": step,
        # The meshes queued to reconnect when the key was installed, or None when it was not.
        "installed": installed,
        "fetch_requested": installed is not None,
        "rows": sum(len(rows) for rows in tables.values() if isinstance(rows, list)),
    }


async def preview(conn: asyncpg.Connection, text: str, password: str) -> Dict[str, Any]:
    """What a restore of this backup would do, with a digest the confirmation must repeat."""
    envelope, payload = await asyncio.to_thread(decrypt, text, password)
    plan = await buildPlan(conn, payload)
    return {
        "serial": envelope["serial"],
        "made": envelope["made"],
        "owner": envelope["owner"],
        "plan": plan,
        "digest": planDigest(plan),
        "left_out": LEFT_OUT,
    }


async def _applyRow(
    conn: asyncpg.Connection,
    spec: TableSpec,
    columns: Dict[str, str],
    key: List[Any],
    values: Dict[str, Any],
    add: bool,
) -> None:
    keyValues = dict(zip(spec.keys, key))
    values = dict(values)
    for column, table, nameColumn, heldAs in spec.refs:
        if heldAs not in values:
            continue
        name = values.pop(heldAs)
        found = None
        if name is not None:
            found = await conn.fetchval(f'SELECT id FROM "{table}" WHERE "{nameColumn}" = $1', name)
            if found is None:
                raise _RowSkipped(f"{name} is missing here")
        values[column] = found
    if not add:
        match = " AND ".join(f't."{k}" = r."{k}"' for k in spec.keys)
        raw = await conn.fetchval(
            f'SELECT to_jsonb(t)::text FROM "{spec.table}" t, '
            f'jsonb_populate_record(NULL::"{spec.table}", $1::text::jsonb) AS r WHERE {match}',
            json.dumps(keyValues),
        )
        current = json.loads(raw) if raw else {}
        values = {c: deepMerge(current.get(c), v) if columns.get(c) == "jsonb" else v for c, v in values.items()}
    values = {c: v for c, v in values.items() if c not in spec.keys}
    text = json.dumps({**keyValues, **values})
    names = list(values)
    if add:
        listed = ", ".join(f'"{c}"' for c in list(spec.keys) + names)
        await conn.execute(
            f'INSERT INTO "{spec.table}" ({listed}) SELECT {listed} '
            f'FROM jsonb_populate_record(NULL::"{spec.table}", $1::text::jsonb)',
            text,
        )
        return
    assignments = ", ".join(f'"{c}" = r."{c}"' for c in names)
    match = " AND ".join(f't."{k}" = r."{k}"' for k in spec.keys)
    await conn.execute(
        f'UPDATE "{spec.table}" AS t SET {assignments} '
        f'FROM jsonb_populate_record(NULL::"{spec.table}", $1::text::jsonb) AS r WHERE {match}',
        text,
    )


async def restore(conn: asyncpg.Connection, text: str, password: str, confirmedDigest: str) -> Dict[str, Any]:
    """
    Apply what preview showed, only when the plan is still the one confirmed. The mesh key is
    never installed here, importBackup does that. Each row is
    written in its own savepoint, and a row that cannot be written is reported and skipped.
    Nothing is ever deleted.
    """
    _envelope, payload = await asyncio.to_thread(decrypt, text, password)
    plan = await buildPlan(conn, payload)
    if planDigest(plan) != confirmedDigest:
        raise BackupError("The settings changed since the preview. Preview the restore again")
    specs = {spec.table: spec for spec in BACKUP_TABLES}
    added = changed = 0
    skipped: List[str] = []
    async with conn.transaction():
        for entry in plan["tables"]:
            spec = specs[entry["table"]]
            columns = await _columns(conn, spec.table)
            for add, rows in ((True, entry["added"]), (False, entry["changed"])):
                for row in rows:
                    try:
                        async with conn.transaction():
                            await _applyRow(conn, spec, columns, row["key"], row["values"], add)
                    except asyncpg.PostgresError as e:
                        skipped.append(f"{spec.label} {', '.join(str(k) for k in row['key'])}. {type(e).__name__}")
                        continue
                    except _RowSkipped as e:
                        skipped.append(f"{spec.label} {', '.join(str(k) for k in row['key'])}. {e}")
                        continue
                    if add:
                        added += 1
                    else:
                        changed += 1
        from app.services.mesh import membership

        await membership.logActivity(
            conn,
            None,
            "system",
            f"Restored a settings backup. Added {added} and changed {changed} setting row(s)"
            + (f", skipped {len(skipped)}" if skipped else ""),
        )
    return {"added": added, "changed": changed, "skipped": skipped}


# The backup.hold record


async def applyRecord(conn: asyncpg.Connection, meshId: int, record: Record) -> None:
    """Store a backup.hold record that membership.storeRecord accepted, inside its transaction."""
    await conn.execute(
        """
        INSERT INTO mesh_backup_holders (mesh_id, author_key, holding, record_created_at, record_seq, expires_at)
        VALUES ($1, $2, $3, $4, $5, $6)
        ON CONFLICT (mesh_id, author_key) DO UPDATE SET
            holding = EXCLUDED.holding, record_created_at = EXCLUDED.record_created_at,
            record_seq = EXCLUDED.record_seq, expires_at = EXCLUDED.expires_at
        WHERE (mesh_backup_holders.record_created_at, mesh_backup_holders.record_seq)
              < (EXCLUDED.record_created_at, EXCLUDED.record_seq)
        """,
        meshId,
        record.author,
        record.body["holding"],
        _utc(record.created),
        record.seq,
        _utc(record.expires),
    )


def describe(record: Record, received: bool) -> Optional[str]:
    if record.kind != "backup.hold" or not received:
        return None
    if record.body["holding"]:
        return "A member holds encrypted settings backups for members"
    return "A member stopped holding settings backups for members"


def ownRecordAllowed(settings, overrides, meshId: int, kind: str, body: Dict[str, Any]) -> bool:
    """Whether a backup record this instance wrote may go to a mesh now. Never to a global mesh."""
    if kind not in records.BACKUP_KINDS:
        return True
    if meshId not in settings.get("invite_meshes", ()):
        return False
    return not body.get("holding") or reports.backupSwitchIn(settings, overrides, "backuphold", meshId)


async def _inviteMeshes(conn: asyncpg.Connection, selfKey: str) -> List[int]:
    """The enabled invite meshes this instance is a confirmed member of."""
    rows = await conn.fetch(
        """
        SELECT m.id FROM meshes m
        JOIN mesh_members me ON me.mesh_id = m.id AND me.public_key = $1 AND me.revoked_at IS NULL
        WHERE m.is_enabled AND m.kind = 'invite' AND m.leave_requested_at IS NULL
          AND NOT EXISTS (SELECT 1 FROM mesh_join_requests j WHERE j.mesh_id = m.id)
        ORDER BY m.id
        """,
        selfKey,
    )
    return [r["id"] for r in rows]


async def publishHold(conn: asyncpg.Connection, identity: Any, settings, overrides) -> int:
    """
    Publish whether this instance holds backups in each invite mesh, when that changed or the
    record is close to expiring. A mesh it never held in gets no record, and a stop goes out once.
    """
    from app.services.mesh import membership

    if identity is None or not settings.get("enabled"):
        return 0
    renewBefore = utcNowNaive() + datetime.timedelta(days=HOLD_RENEW_DAYS)
    written = 0
    for meshId in await _inviteMeshes(conn, identity.publicKey):
        holding = reports.backupSwitchIn(settings, overrides, "backuphold", meshId)
        last = await conn.fetchrow(
            "SELECT payload, expires_at FROM mesh_records WHERE mesh_id = $1 AND author_key = $2 "
            "AND kind = 'backup.hold' ORDER BY created_at DESC, seq DESC LIMIT 1",
            meshId,
            identity.publicKey,
        )
        lastBody = json.loads(last["payload"]).get("body") if last else None
        if lastBody is None and not holding:
            continue
        if lastBody == {"holding": holding} and (not holding or last["expires_at"] > renewBefore):
            continue
        try:
            async with conn.transaction():
                await membership.writeRecord(conn, identity, meshId, "backup.hold", {"holding": holding})
                await membership.logActivity(
                    conn,
                    meshId,
                    "sent",
                    (
                        "Told members this instance holds encrypted settings backups for them"
                        if holding
                        else "Told members this instance no longer holds settings backups"
                    ),
                    "backup.hold",
                )
            written += 1
        except RecordError as e:
            logger.warning(f"Could not publish the backup holding choice in mesh {meshId}. {e}")
    return written


async def holdingKeys(conn: asyncpg.Connection, meshId: int, selfKey: Optional[str]) -> Set[str]:
    """The current members of an invite mesh whose newest backup.hold record says they hold backups."""
    rows = await conn.fetch(
        """
        SELECT h.author_key FROM mesh_backup_holders h
        JOIN meshes m ON m.id = h.mesh_id AND m.kind = 'invite'
        JOIN mesh_members mm ON mm.mesh_id = h.mesh_id AND mm.public_key = h.author_key AND mm.revoked_at IS NULL
        WHERE h.mesh_id = $1 AND h.holding AND h.expires_at > (NOW() AT TIME ZONE 'UTC') AND h.author_key IS DISTINCT FROM $2
        """,
        meshId,
        selfKey,
    )
    return {r["author_key"] for r in rows}


# The holding side


async def heldBytes(conn: asyncpg.Connection, exceptKey: Optional[str] = None) -> int:
    return int(
        await conn.fetchval(
            "SELECT COALESCE(SUM(size), 0) FROM mesh_backup_held WHERE owner_key IS DISTINCT FROM $1", exceptKey
        )
    )


async def storeHeld(conn: asyncpg.Connection, meshId: int, ownerKey: str, serial: int, blob: str) -> Tuple[bool, str]:
    """
    Keep a member's backup in place of an older one from the same key. Returns whether it is
    held, and why not when it is not. The backup is never decrypted here, and cannot be.
    """
    settings = await reports.featureSettings(conn)
    overrides = await reports.kindOverrides(conn)
    if not reports.backupSwitchIn(settings, overrides, "backuphold", meshId):
        return False, "this member does not hold backups in this mesh"
    if not await conn.fetchval(
        "SELECT 1 FROM mesh_members WHERE mesh_id = $1 AND public_key = $2 AND revoked_at IS NULL", meshId, ownerKey
    ):
        return False, "the sender is not a member"
    try:
        header = readHeader(blob)
    except BackupError as e:
        return False, str(e)[:200]
    if header["owner"] != ownerKey or header["serial"] != serial:
        return False, "the backup names another owner or serial"
    existing = await conn.fetchrow("SELECT serial FROM mesh_backup_held WHERE owner_key = $1", ownerKey)
    if existing and existing["serial"] > serial:
        return False, "a newer backup from this member is held already"
    cap = int(settings.get("backup_hold_cap_kb") or 0) * 1024
    if await heldBytes(conn, ownerKey) + len(blob) > cap:
        return False, "this member has no room left for backups"
    from app.services.mesh import serve

    # Spent only by a backup that is going to be kept, so refused uploads leave the quota alone.
    if not await serve.consumeQuota(conn, ownerKey, "bput", 1, protocol.BPUT_DAILY_MESSAGES):
        return False, "the sender passed its daily backup limit"
    await conn.execute(
        """
        INSERT INTO mesh_backup_held (owner_key, mesh_id, serial, blob, size, stored_at, expires_at)
        VALUES ($1, $2, $3, $4, $5, (NOW() AT TIME ZONE 'UTC'), (NOW() AT TIME ZONE 'UTC') + make_interval(days => $6))
        ON CONFLICT (owner_key) DO UPDATE SET mesh_id = EXCLUDED.mesh_id, serial = EXCLUDED.serial,
            blob = EXCLUDED.blob, size = EXCLUDED.size, stored_at = (NOW() AT TIME ZONE 'UTC'), expires_at = EXCLUDED.expires_at
        """,
        ownerKey,
        meshId,
        serial,
        blob,
        len(blob),
        HELD_KEEP_DAYS,
    )
    return True, ""


async def heldFor(conn: asyncpg.Connection, meshId: int, ownerKey: str) -> Optional[Tuple[int, str]]:
    """The backup held for a member key, when that member asks for it from an invite mesh."""
    from app.services.mesh import serve

    if not await conn.fetchval("SELECT 1 FROM meshes WHERE id = $1 AND kind = 'invite'", meshId):
        return None
    if not await serve.consumeQuota(conn, ownerKey, "bget", 1, protocol.BGET_DAILY_MESSAGES):
        return None
    row = await conn.fetchrow(
        "SELECT serial, blob FROM mesh_backup_held WHERE owner_key = $1 AND expires_at > (NOW() AT TIME ZONE 'UTC')",
        ownerKey,
    )
    return (row["serial"], row["blob"]) if row else None


async def dropHeld(conn: asyncpg.Connection, ownerKey: str) -> bool:
    return (await conn.execute("DELETE FROM mesh_backup_held WHERE owner_key = $1", ownerKey)) != "DELETE 0"


async def pruneHeld(conn: asyncpg.Connection, settings, overrides) -> int:
    """
    Delete held backups that expired, and ones whose owner is no current member of an invite
    mesh where this instance holds backups, such as after holding was turned off.
    """
    meshIds = [
        m for m in settings.get("invite_meshes", ()) if reports.backupSwitchIn(settings, overrides, "backuphold", m)
    ]
    result = await conn.execute(
        """
        DELETE FROM mesh_backup_held h WHERE h.expires_at <= (NOW() AT TIME ZONE 'UTC') OR NOT EXISTS (
            SELECT 1 FROM mesh_members mm JOIN meshes m ON m.id = mm.mesh_id AND m.is_enabled
            WHERE mm.public_key = h.owner_key AND mm.revoked_at IS NULL AND mm.mesh_id = ANY($1::int[])
        )
        """,
        meshIds,
    )
    return int(result.split()[-1])


async def removeAuthor(conn: asyncpg.Connection, meshId: int, authorKey: str) -> None:
    """Delete a member's holding choice in a mesh and the backup held for it through that mesh."""
    await conn.execute("DELETE FROM mesh_backup_holders WHERE mesh_id = $1 AND author_key = $2", meshId, authorKey)
    await conn.execute("DELETE FROM mesh_backup_held WHERE mesh_id = $1 AND owner_key = $2", meshId, authorKey)


async def removeExpired(conn: asyncpg.Connection) -> None:
    await conn.execute("DELETE FROM mesh_backup_holders WHERE expires_at <= (NOW() AT TIME ZONE 'UTC')")
    await conn.execute("DELETE FROM mesh_backup_held WHERE expires_at <= (NOW() AT TIME ZONE 'UTC')")


# The owning side, for the mesh node


async def ownBackup(conn: asyncpg.Connection) -> Optional[asyncpg.Record]:
    return await conn.fetchrow("SELECT serial, blob, created_at FROM mesh_backup_own WHERE id = 1")


async def placements(conn: asyncpg.Connection) -> Dict[str, Dict[str, Any]]:
    rows = await conn.fetch("SELECT holder_key, serial, sent_at, confirmed_at, refused_at FROM mesh_backup_placements")
    return {r["holder_key"]: dict(r) for r in rows}


def copiesFor(available: int) -> int:
    """
    How many members hold the backup, from how many members may hold it. COPIES_TARGET, or every
    one of them when fewer are available, never more than COPIES_MAX and never under one.
    """
    return max(1, min(COPIES_TARGET, COPIES_MAX, int(available)))


def choosePuts(
    serial: int,
    copies: int,
    candidates: Iterable[str],
    placed: Dict[str, Dict[str, Any]],
    now: datetime.datetime,
) -> List[str]:
    """
    The connected holders that get the backup now. Holders that confirmed this serial, and
    ones it went to within PUT_RETRY_SECONDS, count toward copies, connected or not. A
    confirmed holder gets it again once its copy is REFRESH_DAYS old. The rest of the copies
    are filled from the candidates, the ones that held an older serial first so they replace
    it, and none that refused it within REFUSED_RETRY_SECONDS.
    """
    candidates = sorted(set(candidates))

    def age(moment: Optional[datetime.datetime]) -> float:
        return math.inf if moment is None else (now - moment).total_seconds()

    confirmed = {k for k, e in placed.items() if e.get("serial") == serial and e.get("confirmed_at") is not None}
    inFlight = {
        k
        for k, e in placed.items()
        if k not in confirmed
        and e.get("serial") == serial
        and e.get("refused_at") is None
        and age(e.get("sent_at")) < PUT_RETRY_SECONDS
    }
    refused = {k for k, e in placed.items() if age(e.get("refused_at")) < REFUSED_RETRY_SECONDS}
    refresh = [k for k in candidates if k in confirmed and age(placed[k]["confirmed_at"]) >= REFRESH_DAYS * 86400]
    room = max(copies - len(confirmed) - len(inFlight), 0)
    pending = [k for k in candidates if k not in confirmed and k not in inFlight and k not in refused]
    pending.sort(key=lambda k: (0 if k in placed else 1, k))
    return refresh + pending[:room]


def staleHolders(serial: int, copies: int, placed: Dict[str, Dict[str, Any]]) -> List[str]:
    """Holders of an older serial to ask to delete it, once enough holders confirmed the current one."""
    confirmed = [k for k, e in placed.items() if e.get("serial") == serial and e.get("confirmed_at") is not None]
    if len(confirmed) < copies:
        return []
    return sorted(k for k, e in placed.items() if e.get("serial") != serial)


async def notePut(conn: asyncpg.Connection, holderKey: str, serial: int) -> None:
    await conn.execute(
        """
        INSERT INTO mesh_backup_placements (holder_key, serial, sent_at) VALUES ($1, $2, (NOW() AT TIME ZONE 'UTC'))
        ON CONFLICT (holder_key) DO UPDATE SET sent_at = (NOW() AT TIME ZONE 'UTC'), serial = EXCLUDED.serial,
            confirmed_at = CASE WHEN mesh_backup_placements.serial = EXCLUDED.serial
                                THEN mesh_backup_placements.confirmed_at END,
            refused_at = NULL, reason = NULL
        """,
        holderKey,
        serial,
    )


async def noteHeld(conn: asyncpg.Connection, holderKey: str, serial: int, held: bool, reason: Optional[str]) -> bool:
    """Keep a holder's answer to a bput of the current backup. Answers about another serial are dropped."""
    own = await ownBackup(conn)
    if own is None or own["serial"] != serial:
        return False
    if held:
        await conn.execute(
            "UPDATE mesh_backup_placements SET confirmed_at = (NOW() AT TIME ZONE 'UTC'), refused_at = NULL, reason = NULL "
            "WHERE holder_key = $1 AND serial = $2",
            holderKey,
            serial,
        )
    else:
        await conn.execute(
            "UPDATE mesh_backup_placements SET refused_at = (NOW() AT TIME ZONE 'UTC'), reason = $3, confirmed_at = NULL "
            "WHERE holder_key = $1 AND serial = $2",
            holderKey,
            serial,
            (reason or "refused")[:200],
        )
    return True


async def forgetPlacement(conn: asyncpg.Connection, holderKey: str) -> None:
    await conn.execute("DELETE FROM mesh_backup_placements WHERE holder_key = $1", holderKey)


# Fetching a backup back for a restore


async def requestFetch(conn: asyncpg.Connection) -> None:
    await conn.execute(
        "INSERT INTO mesh_backup_fetch (id, requested_at) VALUES (1, (NOW() AT TIME ZONE 'UTC')) "
        "ON CONFLICT (id) DO UPDATE SET requested_at = (NOW() AT TIME ZONE 'UTC')"
    )


async def fetchRequested(conn: asyncpg.Connection) -> bool:
    """Whether a fetch is requested and no backup arrived since the request."""
    row = await conn.fetchrow("SELECT requested_at, fetched_at FROM mesh_backup_fetch WHERE id = 1")
    return bool(row and row["requested_at"] and (row["fetched_at"] is None or row["fetched_at"] < row["requested_at"]))


async def storeFetched(conn: asyncpg.Connection, selfKey: str, holderKey: str, serial: int, blob: str) -> bool:
    """Keep a backup a holder sent back, when it is this instance's own and newer than one fetched already."""
    try:
        header = readHeader(blob)
    except BackupError:
        return False
    if header["owner"] != selfKey or header["serial"] != serial:
        return False
    result = await conn.execute(
        """
        INSERT INTO mesh_backup_fetch (id, serial, blob, holder_key, fetched_at) VALUES (1, $1, $2, $3, (NOW() AT TIME ZONE 'UTC'))
        ON CONFLICT (id) DO UPDATE SET serial = EXCLUDED.serial, blob = EXCLUDED.blob,
            holder_key = EXCLUDED.holder_key, fetched_at = (NOW() AT TIME ZONE 'UTC')
        WHERE mesh_backup_fetch.blob IS NULL OR mesh_backup_fetch.serial <= EXCLUDED.serial
           OR mesh_backup_fetch.fetched_at < mesh_backup_fetch.requested_at
        """,
        serial,
        blob,
        holderKey,
    )
    return result != "INSERT 0 0"


async def fetchedBackup(conn: asyncpg.Connection) -> Optional[str]:
    return await conn.fetchval("SELECT blob FROM mesh_backup_fetch WHERE id = 1")


# The settings page


def _memberName(names: Dict[str, str], key: str) -> str:
    return names.get(key) or f"Instance {key[:8]}"


async def view(conn: asyncpg.Connection) -> Dict[str, Any]:
    """The backup choices, this instance's backup and who holds it, a fetched backup, and the backups held here."""
    from app.services.mesh import reports as r

    settings = await conn.fetchrow(f"SELECT {', '.join(r.BACKUP_COLUMNS)}, public_key FROM mesh_settings WHERE id = 1")
    names = {
        row["public_key"]: row["display_name"]
        for row in await conn.fetch(
            "SELECT DISTINCT ON (public_key) public_key, display_name FROM mesh_members "
            "WHERE revoked_at IS NULL ORDER BY public_key, mesh_id"
        )
    }
    own = await conn.fetchrow("SELECT serial, length(blob) AS size, includes_key, created_at FROM mesh_backup_own")
    placed = await conn.fetch(
        "SELECT holder_key, serial, sent_at, confirmed_at, refused_at, reason FROM mesh_backup_placements "
        "ORDER BY holder_key"
    )
    fetch = await conn.fetchrow(
        "SELECT requested_at, serial, length(blob) AS size, holder_key, fetched_at FROM mesh_backup_fetch WHERE id = 1"
    )
    held = await conn.fetch(
        "SELECT h.owner_key, h.serial, h.size, h.stored_at, h.expires_at, m.name AS mesh_name "
        "FROM mesh_backup_held h LEFT JOIN meshes m ON m.id = h.mesh_id ORDER BY h.stored_at DESC"
    )
    return {
        "settings": {c: settings[c] for c in r.BACKUP_COLUMNS} if settings else {},
        "own": (
            {
                "serial": own["serial"],
                "size": own["size"],
                "includes_key": own["includes_key"],
                "created_at": own["created_at"],
                "holders": [
                    {
                        "public_key": p["holder_key"],
                        "name": _memberName(names, p["holder_key"]),
                        "current": p["serial"] == own["serial"] and p["confirmed_at"] is not None,
                        "confirmed_at": p["confirmed_at"],
                        "refused": p["reason"] if p["refused_at"] else None,
                    }
                    for p in placed
                ],
            }
            if own
            else None
        ),
        "fetch": (
            {
                "requested_at": fetch["requested_at"],
                "fetched_at": fetch["fetched_at"],
                "serial": fetch["serial"],
                "size": fetch["size"],
                "holder": _memberName(names, fetch["holder_key"]) if fetch["holder_key"] else None,
            }
            if fetch
            else None
        ),
        "held": [
            {
                "owner_key": h["owner_key"],
                "name": _memberName(names, h["owner_key"]),
                "mesh_name": h["mesh_name"],
                "serial": h["serial"],
                "size": h["size"],
                "stored_at": h["stored_at"],
                "expires_at": h["expires_at"],
            }
            for h in held
        ],
        "held_bytes": sum(h["size"] for h in held),
        "limits": {
            "max_blob": protocol.BACKUP_MAX_BLOB,
            "min_password": MIN_PASSWORD_LENGTH,
            "keep_days": HELD_KEEP_DAYS,
        },
        "included": [spec.label for spec in BACKUP_TABLES],
        "left_out": LEFT_OUT,
    }


async def heldFile(conn: asyncpg.Connection, ownerKey: str) -> Optional[str]:
    """The encrypted backup held for a member, to hand to that member as a file."""
    return await conn.fetchval("SELECT blob FROM mesh_backup_held WHERE owner_key = $1", ownerKey)
