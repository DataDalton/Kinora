"""
Records of the global mesh, what may be sent there, and what this instance holds for others.

The global mesh is open to anyone, so its records carry less than an invite mesh's:
- only the kinds in GLOBAL_KINDS ever go there. Each one names torrents by info hash and
  carries nothing readable but enumerated values and the names of built-in sites
- a release is described by release.hashed, with the digest of its normalized title in place
  of the title, see titleDigest. Readable titles stay in invite meshes
- a search is described by search.hashed, with the digest of the media type and normalized
  query in place of the query, and only for titles on the popular lists, see globaluse
- membership, backup, peer, serving, shared work, coordinate and notification records never
  go there, since no global kind exists for them
- this instance's own records go only when the global switch is on, the kind's share switch is
  on, and privacy.globalShareableHashes allows every torrent they name, which leaves out private
  trackers, private torrents, custom indexers and anything learned from the mesh

Every record of the global mesh is signed for GLOBAL_MESH_UID, so it can never be stored in or
sent to an invite mesh, whose records name the invite mesh's own id.

Report keys. This instance signs its own global records with a report key of the current epoch,
see reportIdentity, never with its mesh key. Every node starts a new epoch at the same moment,
each multiple of EPOCH_SECONDS since the Unix epoch, and a new report key with it, so the
reports, dead torrents and speeds one instance publishes over the weeks are not tied together
by a key, nor to the key it connects with. The node pushes them under throwaway keys for the
same reason, see globalnet.pushTick. Nothing links one epoch's key to the next, so a report key
starts fresh and gains weight from its age as each node sees it, like any key that never
connected. Such authors reach full weight after one epoch, see quota.AUTHOR_MATURE_DAYS, while
keys that connect still need KEY_MATURE_DAYS. The trade-off is that new reports from a fresh
weekly key count for less at first, and that keys made only to write records mature in one epoch,
so the report thresholds and the local checks of malware and dead reports carry more of the
defence against many fresh keys. The
private half of a past epoch's key is wiped once the epoch ends, and its public half is kept
while a record it signed may still be unexpired, so this instance keeps telling its own rows
from others' and refuses them back from other nodes, see ownKeys. The keys are kept in
mesh_global_epoch_keys, Fernet-encrypted like the mesh key.

checkGlobal is the send boundary. Every path that sends records to a global node runs it on
each record, and a record that fails it is never sent, see globalnet.GlobalPeer.send. The
database paths run outgoingRows first, which adds the privacy checks for this instance's own
records against the settings at that moment.

Records are kept in mesh_global_records by item key, the record's key position followed by its
id, which range reconciliation orders them by, see rangesync. This node holds a record when it
is among the k nodes nearest that key position, see keyspace. Storage is bounded per author, per
relaying key, per block of key positions and in all, see quota. The bytes and records held for
others are counted in mesh_global_store_usage, which storeIncomingBatch reads once per batch and
updates in the same transaction as the rows, under STORE_LOCK. Every other path that removes
held rows adjusts the counters in the same statement, and recountUsage rebuilds them from the
rows.

The table is partitioned by expiry, see partitions. A held row counts only while its expiry is
past the table's expiry mark. removeExpired takes the rows that expired since the mark off the
counters and moves the mark, so dropping a passed partition changes no counter. Rows that
expired and still wait for their partition to go are filtered out by every read.
"""

import asyncio
import datetime
import hashlib
import json
import logging
import time
from typing import Any, Callable, Collection, Dict, Iterable, List, Optional, Sequence, Set, Tuple

import asyncpg
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.services.mesh import keyspace, partitions, privacy, quota, rangesync, records, reports
from app.services.mesh.identity import Identity, publicKeyHex
from app.services.mesh.records import Record, RecordError
from app.core.clock import utcNow

logger = logging.getLogger("kinora.mesh")

GLOBAL_MESH_UID = hashlib.sha256(b"kinora-global-mesh|v1").hexdigest()[:32]

# The info hash every global node announces to public trackers, the same for everyone.
RENDEZVOUS_HASH = hashlib.sha256(b"kinora-global-rendezvous|v1").digest()[:20]

TITLE_CONTEXT = "kinora-global-title|v1|"

# The kinds the global mesh carries, with the share switch in mesh_settings each follows.
GLOBAL_SWITCHES = {
    "malware": "share_malware",
    "dead": "share_dead",
    "release.speed": "share_speed",
    "release.hashed": "share_releases",
    "search.hashed": "share_search_cache",
}
GLOBAL_KINDS = frozenset(GLOBAL_SWITCHES)

# Built-in sites, the only site names a global record may carry.
BUILTIN_SITES = records.SEARCH_SITES

# Text values each global kind may carry outside info hashes and digests.
_ENUM_VALUES = {
    "malware": {"reason": set(records.MALWARE_REASONS)},
    "release.hashed": {"site": set(BUILTIN_SITES)},
    "search.hashed": {"site": set(BUILTIN_SITES)},
}

# Kinds added after the first global version, by the capability a node lists in its ghi when
# it holds them. They go only to nodes that listed the capability, and reconciliation with
# any other node leaves them out on both sides.
CAPABILITY_KINDS = {"search.hashed": "search"}

# A record of this instance is pushed again to the nodes nearest its key position this often.
REPUSH_SECONDS = 6 * 3600

# Seconds one report key signs this instance's global records, see Report keys above.
EPOCH_SECONDS = quota.AUTHOR_MATURE_DAYS * quota.DAY_SECONDS

# The longest lifetime of a global kind, which a past epoch's public key is kept for after the epoch.
GLOBAL_LIFETIME_SECONDS = max(records.KINDS[kind].lifetimeSeconds for kind in GLOBAL_KINDS)


def titleDigest(title: Optional[str]) -> Optional[str]:
    """The digest of a normalized title that global release facts carry in place of the title."""
    from app.services.release_matching import normalize

    normalized = normalize(title)
    if not normalized:
        return None
    return hashlib.sha256((TITLE_CONTEXT + normalized).encode("utf-8")).hexdigest()


def recordHashes(record: Record) -> List[str]:
    """The keys a global record is placed by, the info hashes it names or its search digest."""
    if record.kind == "release.hashed":
        return [entry["hash"] for entry in record.body["entries"]]
    if record.kind == "search.hashed":
        return [record.body["key"]]
    return [record.body["info_hash"]]


def privacyHashes(record: Record) -> List[str]:
    """The info hashes privacy checks for a record of this instance, the torrents it names."""
    if record.kind == "search.hashed":
        return list(record.body["hashes"])
    return recordHashes(record)


def excludedKinds(caps: Iterable[str]) -> List[str]:
    """The kinds a node with these capabilities does not hold, which never go to it."""
    held = set(caps)
    return sorted(kind for kind, cap in CAPABILITY_KINDS.items() if cap not in held)


def itemsForCaps(items: Sequence[Dict[str, str]], caps: Iterable[str]) -> List[Dict[str, str]]:
    """The record items a node with these capabilities holds, leaving out the kinds it does not."""
    excluded = set(excludedKinds(caps))
    if not excluded:
        return list(items)
    kept = []
    for item in items:
        try:
            kind = json.loads(item["payload"]).get("kind")
        except ValueError, AttributeError:
            continue
        if kind not in excluded:
            kept.append(item)
    return kept


def _isHex(value: str) -> bool:
    return all(c in "0123456789abcdef" for c in value) and len(value) in (40, 64)


def _textSafe(kind: str, body: Any, path: str = "") -> bool:
    """Every text value is an info hash, a digest, or one of the kind's enumerated values."""
    if isinstance(body, dict):
        return all(isinstance(k, str) and _textSafe(kind, v, k) for k, v in body.items())
    if isinstance(body, list):
        return all(_textSafe(kind, v, path) for v in body)
    if isinstance(body, str):
        return _isHex(body) or body in _ENUM_VALUES.get(kind, {}).get(path, ())
    return body is None or isinstance(body, (int, bool))


_ENVELOPE_KEYS = ("v", "mesh", "kind", "author", "seq", "created", "expires", "body")


def _signedFields(record: Record) -> Dict[str, Any]:
    """
    The body of a record's signed payload and its envelope fields this version does not know,
    unknown fields included, which Record.body leaves out.
    """
    try:
        payload = json.loads(record.payload)
    except TypeError, ValueError:
        return {}
    if not isinstance(payload, dict):
        return {}
    signed = {k: v for k, v in payload.items() if k not in _ENVELOPE_KEYS}
    if isinstance(payload.get("body"), dict):
        signed.update(payload["body"])
    return signed


def checkGlobal(record: Record) -> int:
    """
    Check a record may travel in the global mesh, and return its key position, the lowest
    position of the torrents it names. Raises RecordError.
    """
    if record.meshUid != GLOBAL_MESH_UID:
        raise RecordError("record belongs to another mesh")
    if record.kind not in GLOBAL_KINDS or not record.known:
        raise RecordError(f"{record.kind} records do not go to the global mesh")
    # The fields of the signed payload this version does not know are checked too, so they carry no text either.
    if not _textSafe(record.kind, record.body) or not _textSafe(record.kind, _signedFields(record)):
        raise RecordError("record carries text the global mesh does not allow")
    positions = [keyspace.keyPosition(h) for h in recordHashes(record)]
    if len({keyspace.bundleGroup(p) for p in positions}) != 1:
        raise RecordError("record names torrents too far apart in the keyspace")
    return min(positions)


def itemKeyFor(record: Record) -> str:
    """The item key a record sorts by in range reconciliation, its lowest key position and its id."""
    position = min(keyspace.keyPosition(h) for h in recordHashes(record))
    return rangesync.itemKey(keyspace.positionHex(position), record.recordId)


def positionOfItem(itemKey: str) -> int:
    return int(itemKey[:64], 16)


def checkOutgoingItems(items: Sequence[Dict[str, str]]) -> List[Record]:
    """Parse and check every record about to go to a global node. Raises RecordError on the first that fails."""
    checked = []
    for item in items:
        record = records.parse(item["payload"], item["signature"])
        checkGlobal(record)
        checked.append(record)
    return checked


def intervalBounds(start: int, end: int) -> Tuple[str, str]:
    """The item key interval [lo, hi) covering key positions [start, end), an empty hi for the end of the space."""
    lo = keyspace.positionHex(start) + "0" * 64
    hi = "" if end >= keyspace.SPACE_END else keyspace.positionHex(end) + "0" * 64
    return lo, hi


def intervalOf(lo: str, hi: str) -> Tuple[int, int]:
    """The key positions [start, end) an item key interval [lo, hi) spans."""
    start = positionOfItem(lo)
    if not hi:
        return start, keyspace.SPACE_END
    end = positionOfItem(hi)
    # An interval that ends inside one position's items still takes that position.
    return start, end + 1 if hi[64:].strip("0") else end


def _utc(seconds: int) -> datetime.datetime:
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).replace(tzinfo=None)


# Settings

# Bounds of global_store_cap_mb, the same as the ck_mesh_settings_global_cap check.
STORE_CAP_MB_MIN = 16
STORE_CAP_MB_MAX = 10240


async def globalSettings(conn: asyncpg.Connection) -> Dict[str, Any]:
    columns = ", ".join(sorted(set(GLOBAL_SWITCHES.values())))
    row = await conn.fetchrow(
        f"SELECT enabled, global_enabled, global_store_cap_mb, public_key, {columns} FROM mesh_settings WHERE id = 1"
    )
    return dict(row) if row else {"enabled": False, "global_enabled": False}


def globalOn(settings: Dict[str, Any]) -> bool:
    return bool(settings.get("enabled")) and bool(settings.get("global_enabled"))


def kindShared(settings: Dict[str, Any], kind: str) -> bool:
    """Whether this instance sends its own records of a kind to the global mesh now."""
    return globalOn(settings) and kind in GLOBAL_SWITCHES and bool(settings.get(GLOBAL_SWITCHES[kind]))


def sharedKinds(settings: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Each global kind with whether this instance shares it, for the settings page."""
    return [
        {"kind": kind, "label": reports.kindLabel(kind), "switch": column, "on": bool(settings.get(column))}
        for kind, column in GLOBAL_SWITCHES.items()
    ]


def storageLimits(settings: Dict[str, Any]) -> quota.StorageLimits:
    return quota.StorageLimits(totalBytes=int(settings.get("global_store_cap_mb") or 64) * 1024 * 1024)


# This instance's own records


def currentEpoch(now: Optional[float] = None) -> int:
    """The number of the report key epoch a moment falls in, see EPOCH_SECONDS."""
    return int((time.time() if now is None else now) // EPOCH_SECONDS)


async def reportIdentity(conn: asyncpg.Connection, now: Optional[float] = None) -> Optional[Identity]:
    """
    The report key of the current epoch, made and stored on first use, see Report keys above.
    The private halves of past epochs' keys are wiped here. None when the current epoch's
    private key is gone, which only a clock set back after a later epoch began causes.
    """
    from app.core.security import decrypt_value, encrypt_value

    epoch = currentEpoch(now)
    row = await conn.fetchrow("SELECT private_key FROM mesh_global_epoch_keys WHERE epoch = $1", epoch)
    if row is None:
        privateKey = Ed25519PrivateKey.generate()
        raw = privateKey.private_bytes(
            serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
        ).hex()
        await conn.execute(
            """
            INSERT INTO mesh_global_epoch_keys (epoch, public_key, private_key, keep_until)
            VALUES ($1, $2, $3, $4) ON CONFLICT (epoch) DO NOTHING
            """,
            epoch,
            publicKeyHex(privateKey.public_key()),
            encrypt_value(raw),
            _utc((epoch + 1) * EPOCH_SECONDS + GLOBAL_LIFETIME_SECONDS),
        )
        row = await conn.fetchrow("SELECT private_key FROM mesh_global_epoch_keys WHERE epoch = $1", epoch)
    await conn.execute(
        "UPDATE mesh_global_epoch_keys SET private_key = NULL WHERE epoch < $1 AND private_key IS NOT NULL", epoch
    )
    if row is None or not row["private_key"]:
        return None
    privateKey = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(decrypt_value(row["private_key"])))
    return Identity(publicKeyHex(privateKey.public_key()), privateKey, None)


async def ownKeys(conn: asyncpg.Connection) -> Set[str]:
    """Every key this instance's own global records may be signed by, its mesh key and the kept report keys."""
    rows = await conn.fetch(
        "SELECT public_key FROM mesh_global_epoch_keys UNION SELECT public_key FROM mesh_settings "
        "WHERE id = 1 AND public_key IS NOT NULL"
    )
    return {r["public_key"] for r in rows}


async def removeOldReportKeys(conn: asyncpg.Connection) -> int:
    """Drop the public halves of report keys whose records have all expired. Returns the keys dropped."""
    removed = await conn.fetch(
        "DELETE FROM mesh_global_epoch_keys WHERE keep_until < (NOW() AT TIME ZONE 'UTC') RETURNING epoch"
    )
    return len(removed)


async def _ownHashesAllowed(conn: asyncpg.Connection, hashes: List[str]) -> bool:
    policy = await privacy.sharingPolicy(conn)
    allowed = await privacy.globalShareableHashes(conn, hashes, policy, BUILTIN_SITES)
    return all(h.lower() in allowed for h in hashes)


async def queueOwn(conn: asyncpg.Connection, identity: Any, kind: str, body: Dict[str, Any]) -> int:
    """
    Sign one of this instance's records for the global mesh and keep it for the node to push,
    when the global switch and the kind's share switch are on and privacy allows every torrent
    it names. Returns 1 when written. Never raises.
    """
    try:
        # A savepoint, so a failure here never aborts the caller's transaction.
        async with conn.transaction():
            return await _queueOwn(conn, identity, kind, body)
    except Exception as e:
        logger.warning(f"Could not keep a {kind} record for the global mesh. {type(e).__name__} {e}")
        return 0


async def _queueOwn(conn: asyncpg.Connection, identity: Any, kind: str, body: Dict[str, Any]) -> int:
    settings = await globalSettings(conn)
    if not kindShared(settings, kind):
        return 0
    if identity is None:
        from app.services.mesh.identity import loadIdentity

        identity = await loadIdentity(create=False, conn=conn)
    if identity is None or identity.publicKey != settings.get("public_key"):
        return 0
    signer = await reportIdentity(conn)
    if signer is None:
        return 0
    record = records.build(GLOBAL_MESH_UID, kind, signer.publicKey, body, signer.sign)
    checkGlobal(record)
    hashes = privacyHashes(record)
    if not hashes or not await _ownHashesAllowed(conn, hashes):
        from app.services.mesh import membership

        await membership.logActivity(
            conn,
            None,
            "kept_private",
            f"Did not share a {kind} record with the global mesh because a release it names may not be shared there",
            kind,
        )
        return 0
    if kind != "release.hashed":
        # The same fact already waiting or held is not written twice.
        rows = await conn.fetch(
            "SELECT payload FROM mesh_global_records WHERE own AND kind = $1 AND info_hash = $2 AND expires_at > (NOW() AT TIME ZONE 'UTC')",
            kind,
            recordHashes(record)[0],
        )
        if any(json.loads(r["payload"])["body"] == body for r in rows):
            return 0
    await _insert(conn, record, own=True)
    return 1


async def _insert(conn: asyncpg.Connection, record: Record, own: bool) -> bool:
    """Write one of this instance's own records. Own records count against no storage limit."""
    checkGlobal(record)
    hashes = recordHashes(record)
    inserted = await conn.fetchval(
        """
        INSERT INTO mesh_global_records
            (record_id, item_key, kind, author_key, info_hash, payload, signature, size, own, weight,
             created_at, expires_at)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 1.0, $10, $11)
        ON CONFLICT (record_id, expires_at) DO NOTHING RETURNING id
        """,
        record.recordId,
        itemKeyFor(record),
        record.kind,
        record.author,
        hashes[0] if len(hashes) == 1 else None,
        record.payload,
        record.signature,
        len(record.payload.encode("utf-8")),
        own,
        _utc(record.created),
        _utc(record.expires),
    )
    return inserted is not None


async def ownRowsAllowed(conn: asyncpg.Connection, rows: List[Any]) -> List[Any]:
    """The own rows that may still go out now, by the current switches and privacy."""
    if not rows:
        return []
    settings = await globalSettings(conn)
    policy = await privacy.sharingPolicy(conn)
    hashes = []
    parsed: List[Tuple[Any, Record]] = []
    for row in rows:
        try:
            record = records.parse(row["payload"], row["signature"])
            checkGlobal(record)
        except RecordError:
            continue
        if not kindShared(settings, record.kind):
            continue
        parsed.append((row, record))
        hashes.extend(privacyHashes(record))
    allowed = await privacy.globalShareableHashes(conn, hashes, policy, BUILTIN_SITES)
    return [
        row for row, record in parsed if privacyHashes(record) and all(h in allowed for h in privacyHashes(record))
    ]


async def outgoingRows(conn: asyncpg.Connection, rows: List[Any], selfKey: Optional[str]) -> List[Dict[str, str]]:
    """
    The record items that may go to a global node from rows read out of mesh_global_records.
    Every row passes checkGlobal, and a row this instance wrote, under any of its report keys,
    also passes ownRowsAllowed.
    """
    own = [r for r in rows if r["own"]]
    allowedOwn = {r["record_id"] for r in await ownRowsAllowed(conn, own)}
    allowed = [r for r in rows if not r["own"] or r["record_id"] in allowedOwn]
    return await asyncio.to_thread(_checkedItems, allowed) if allowed else []


def _checkedItems(rows: List[Any]) -> List[Dict[str, str]]:
    """The items of the rows that pass checkGlobal."""
    items = []
    for row in rows:
        try:
            checkGlobal(records.parse(row["payload"], row["signature"]))
        except RecordError:
            continue
        items.append({"payload": row["payload"], "signature": row["signature"]})
    return items


async def ownDue(conn: asyncpg.Connection, limit: int, repushSeconds: float = REPUSH_SECONDS) -> List[Any]:
    """This instance's records never pushed or pushed long enough ago, oldest first."""
    return await conn.fetch(
        """
        SELECT id, record_id, item_key, kind, author_key, own, payload, signature FROM mesh_global_records
        WHERE own AND expires_at > (NOW() AT TIME ZONE 'UTC')
          AND (pushed_at IS NULL OR pushed_at < (NOW() AT TIME ZONE 'UTC') - make_interval(secs => $2))
        ORDER BY pushed_at NULLS FIRST, id LIMIT $1
        """,
        limit,
        float(repushSeconds),
    )


async def markPushed(conn: asyncpg.Connection, ids: List[int]) -> None:
    if ids:
        await conn.execute(
            "UPDATE mesh_global_records SET pushed_at = (NOW() AT TIME ZONE 'UTC') WHERE id = ANY($1::bigint[])", ids
        )


# Records held for others

# The transaction lock every write of held rows and their usage counters takes, so a limit is
# checked and the rows written with no other write in between.
STORE_LOCK = int.from_bytes(hashlib.sha256(b"kinora-global-store|v1").digest()[:8], "big", signed=True)

# Hex digits of an item key that name its block of key positions for the limits per key range.
_RANGE_DIGITS = keyspace.STORE_RANGE_BITS // 4

# The usage counters a held row counts in, as SQL over a row source with the columns of
# mesh_global_records. Each select gives (scope, name, size) for the rows of one counter.
_SCOPE_ROWS = f"""
    SELECT 'total' AS scope, '' AS name, size FROM {{source}}
    UNION ALL SELECT 'author', author_key, size FROM {{source}}
    UNION ALL SELECT 'relay', charged_key, size FROM {{source}} WHERE charged_key IS NOT NULL
    UNION ALL SELECT 'range', substr(item_key, 1, {_RANGE_DIGITS}), size FROM {{source}}
    UNION ALL SELECT 'young', '', size FROM {{source}} WHERE weight < {quota.YOUNG_WEIGHT}
    UNION ALL SELECT 'yrange', substr(item_key, 1, {_RANGE_DIGITS}), size FROM {{source}}
        WHERE weight < {quota.YOUNG_WEIGHT}
"""


def _scopeSql(source: str) -> str:
    return _SCOPE_ROWS.replace("{source}", source)


# The expiry mark of mesh_global_records, see partitions. Held rows count in the usage counters
# only while their expiry is past it.
_MARK_SQL = (
    "COALESCE((SELECT counted_to FROM mesh_expiry_marks WHERE name = 'mesh_global_records'), '-infinity'::timestamp)"
)

# The held rows of a row source that count in the usage counters.
_COUNTED = f"NOT own AND expires_at > {_MARK_SQL}"


def _scopesOf(authorKey: str, chargedKey: Optional[str], itemKey: str, weight: float) -> List[Tuple[str, str]]:
    """The usage counters one held row counts in, the same as _SCOPE_ROWS."""
    part = itemKey[:_RANGE_DIGITS]
    scopes = [("total", ""), ("author", authorKey), ("range", part)]
    if chargedKey is not None:
        scopes.append(("relay", chargedKey))
    if weight < quota.YOUNG_WEIGHT:
        scopes.extend([("young", ""), ("yrange", part)])
    return scopes


async def lockStore(conn: asyncpg.Connection) -> None:
    await conn.execute("SELECT pg_advisory_xact_lock($1)", STORE_LOCK)


def _subtractRemoved(removed: str) -> str:
    """SQL, as a WITH clause tail, that takes the rows of the CTE named removed off the usage counters."""
    return f"""
        counted AS (
            SELECT scope, name, SUM(size) AS bytes, COUNT(*) AS records
            FROM ({_scopeSql(f"(SELECT * FROM {removed} WHERE {_COUNTED}) AS held")}) AS scoped GROUP BY scope, name
        ), adjusted AS (
            UPDATE mesh_global_store_usage u SET bytes = u.bytes - c.bytes, records = u.records - c.records
            FROM counted c WHERE u.scope = c.scope AND u.name = c.name RETURNING 1
        )
    """


async def recountUsage(conn: asyncpg.Connection) -> None:
    """Rebuild the usage counters from the rows held for others."""
    async with conn.transaction():
        await lockStore(conn)
        await conn.execute("DELETE FROM mesh_global_store_usage")
        await conn.execute(f"""
            INSERT INTO mesh_global_store_usage (scope, name, bytes, records)
            SELECT scope, name, SUM(size), COUNT(*)
            FROM ({_scopeSql(f"(SELECT * FROM mesh_global_records WHERE {_COUNTED}) AS held")}) AS scoped
            GROUP BY scope, name
            """)


async def storeIncomingBatch(
    conn: asyncpg.Connection,
    batch: Sequence[Record],
    limits: quota.StorageLimits,
    weightOf: Callable[[str], float],
    holdsKey: Callable[[int], bool],
    ownKeys: Collection[str],
    pusherKey: Optional[str],
    pusherWeight: Optional[float],
) -> List[Tuple[bool, Optional[str]]]:
    """
    Hold records another global node sent, each when this node holds its key position and every
    storage limit has room, see quota. Returns for each record whether it was new, and why it
    was refused when it was. A record signed by one of ownKeys, this instance's keys, is
    refused, since its own records come only from itself.

    A record the pusher did not write counts against the pusher's relay limit too, and with the
    pusher's weight when that is lower. A full shared space makes room by dropping records of
    lighter keys, see _makeRoom. The usage counters are read once, kept in memory while the
    batch is checked, and written back with the rows in one transaction under STORE_LOCK. A
    record already held that comes again with a higher weight keeps the higher one.
    """
    outcomes: List[Optional[Tuple[bool, Optional[str]]]] = [None] * len(batch)
    candidates: List[Tuple[int, Record, int, str]] = []
    for index, record in enumerate(batch):
        try:
            position = checkGlobal(record)
        except RecordError as e:
            outcomes[index] = (False, str(e))
            continue
        if record.author in ownKeys:
            outcomes[index] = (False, "this instance's own records come only from itself")
        elif not holdsKey(position):
            outcomes[index] = (False, "this node does not hold that key position")
        else:
            candidates.append((index, record, position, itemKeyFor(record)))
    if not candidates:
        return outcomes  # type: ignore[return-value]

    async with conn.transaction():
        await lockStore(conn)
        held = {
            r["record_id"]: r
            for r in await conn.fetch(
                "SELECT id, record_id, own, size, author_key, charged_key, item_key, weight FROM mesh_global_records "
                "WHERE record_id = ANY($1::text[])",
                sorted({c[1].recordId for c in candidates}),
            )
        }
        plans = []
        needed: set = set()
        for index, record, position, itemKey in candidates:
            relay = pusherKey if pusherKey is not None and pusherKey != record.author else None
            authorWeight = weightOf(record.author)
            weight = quota.recordWeight(authorWeight, pusherWeight if relay else None)
            plans.append((index, record, itemKey, relay, authorWeight, weight))
            needed.update(_scopesOf(record.author, relay, itemKey, weight))
            needed.update(_scopesOf(record.author, relay, itemKey, quota.KEY_MIN_WEIGHT))
        usage = _Usage(
            await conn.fetch(
                "SELECT u.scope, u.name, u.bytes, u.records FROM mesh_global_store_usage u "
                "JOIN unnest($1::text[], $2::text[]) AS w(scope, name) ON u.scope = w.scope AND u.name = w.name",
                [n[0] for n in needed],
                [n[1] for n in needed],
            )
        )
        rows: List[Tuple[Any, ...]] = []
        seen: set = set()
        for index, record, itemKey, relay, authorWeight, weight in plans:
            existing = held.get(record.recordId)
            if existing is not None or record.recordId in seen:
                if existing is not None and not existing["own"]:
                    await _raiseWeight(conn, usage, existing, weight)
                outcomes[index] = (False, None)
                continue
            size = len(record.payload.encode("utf-8"))
            refusal = quota.storageRefusal(
                limits,
                authorWeight,
                size,
                usage.bytes("author", record.author),
                usage.records("author", record.author),
                pusherWeight if relay else None,
                usage.bytes("relay", relay) if relay else 0,
            )
            if refusal is None:
                refusal = await _makeRoom(conn, usage, limits, itemKey, weight, size)
            if refusal is not None:
                outcomes[index] = (False, refusal)
                continue
            seen.add(record.recordId)
            usage.add(_scopesOf(record.author, relay, itemKey, weight), size, 1)
            hashes = recordHashes(record)
            rows.append(
                (
                    record.recordId,
                    itemKey,
                    record.kind,
                    record.author,
                    hashes[0] if len(hashes) == 1 else None,
                    record.payload,
                    record.signature,
                    size,
                    weight,
                    relay,
                    _utc(record.created),
                    _utc(record.expires),
                )
            )
            outcomes[index] = (True, None)
        if rows:
            # A row at or below the expiry mark would never leave the counters, so it is not written.
            inserted = await conn.fetch(
                f"""
                INSERT INTO mesh_global_records
                    (record_id, item_key, kind, author_key, info_hash, payload, signature, size, own, weight,
                     charged_key, created_at, expires_at)
                SELECT r, k, t, a, h, p, s, z, FALSE, w, c, ca, ea
                FROM unnest($1::text[], $2::text[], $3::text[], $4::text[], $5::text[], $6::text[], $7::text[],
                            $8::int[], $9::float8[], $10::text[], $11::timestamp[], $12::timestamp[])
                    AS x(r, k, t, a, h, p, s, z, w, c, ca, ea)
                WHERE ea > {_MARK_SQL}
                ON CONFLICT (record_id, expires_at) DO NOTHING RETURNING record_id
                """,
                *[list(column) for column in zip(*rows)],
            )
            written = {r["record_id"] for r in inserted}
            for row in rows:
                if row[0] not in written:
                    usage.add(_scopesOf(row[3], row[9], row[1], row[8]), -row[7], -1)
                    outcomes[next(i for i, r in enumerate(batch) if r.recordId == row[0])] = (False, None)
        await usage.save(conn)
    return outcomes  # type: ignore[return-value]


class _Usage:
    """Usage counters read for one batch, with the changes the batch makes, written back by save."""

    def __init__(self, rows: Iterable[Any]) -> None:
        self.values: Dict[Tuple[str, str], List[int]] = {
            (r["scope"], r["name"]): [r["bytes"], r["records"]] for r in rows
        }
        self.changes: Dict[Tuple[str, str], List[int]] = {}

    def bytes(self, scope: str, name: str) -> int:
        return self.values.get((scope, name), [0, 0])[0]

    def records(self, scope: str, name: str) -> int:
        return self.values.get((scope, name), [0, 0])[1]

    def add(self, scopes: Iterable[Tuple[str, str]], size: int, count: int) -> None:
        for scope in scopes:
            for table in (self.values, self.changes):
                entry = table.setdefault(scope, [0, 0])
                entry[0] += size
                entry[1] += count

    async def save(self, conn: asyncpg.Connection) -> None:
        changed = [(s, n, b, r) for (s, n), (b, r) in self.changes.items() if b or r]
        if not changed:
            return
        await conn.execute(
            """
            INSERT INTO mesh_global_store_usage AS u (scope, name, bytes, records)
            SELECT * FROM unnest($1::text[], $2::text[], $3::bigint[], $4::int[])
            ON CONFLICT (scope, name) DO UPDATE SET bytes = u.bytes + EXCLUDED.bytes, records = u.records + EXCLUDED.records
            """,
            [c[0] for c in changed],
            [c[1] for c in changed],
            [c[2] for c in changed],
            [c[3] for c in changed],
        )
        await conn.execute(
            "DELETE FROM mesh_global_store_usage WHERE records <= 0 AND scope IN ('author', 'relay', 'range', 'yrange') "
            "AND (scope, name) IN (SELECT * FROM unnest($1::text[], $2::text[]))",
            [c[0] for c in changed],
            [c[1] for c in changed],
        )
        self.changes = {}


# Weight a record already held must gain before it is counted again with the new weight.
REWEIGH_STEP = 0.1

# Rows read at once while looking for room.
ROOM_PAGE = 200


async def _raiseWeight(conn: asyncpg.Connection, usage: _Usage, row: Any, weight: float) -> None:
    """Count a held record with a higher weight, moving it out of the young counters once it passes YOUNG_WEIGHT."""
    if weight < row["weight"] + REWEIGH_STEP:
        return
    await conn.execute("UPDATE mesh_global_records SET weight = $2 WHERE id = $1", row["id"], weight)
    before = set(_scopesOf(row["author_key"], row["charged_key"], row["item_key"], row["weight"]))
    after = set(_scopesOf(row["author_key"], row["charged_key"], row["item_key"], weight))
    usage.add(before - after, -row["size"], -1)
    usage.add(after - before, row["size"], 1)


async def _makeRoom(
    conn: asyncpg.Connection, usage: _Usage, limits: quota.StorageLimits, itemKey: str, weight: float, size: int
) -> Optional[str]:
    """
    Make room for a record of weight and size in every shared space it takes, see
    StorageLimits.spaces, or say why there is none. Room comes from dropping held rows that
    expired, then rows of lighter weight, the lightest and newest first, only within the space
    that is full. Nothing is dropped unless enough can go.
    """
    part = itemKey[:_RANGE_DIGITS]
    for scope, limit, refusal in limits.spaces(weight < quota.YOUNG_WEIGHT):
        name = part if scope in ("range", "yrange") else ""
        if size > limit:
            return refusal
        over = usage.bytes(scope, name) + size - limit
        if over <= 0:
            continue
        conditions = [_COUNTED, "(weight < $1 OR expires_at <= (NOW() AT TIME ZONE 'UTC'))"]
        if scope in ("young", "yrange"):
            conditions.append(f"weight < {quota.YOUNG_WEIGHT}")
        args: List[Any] = [weight]
        if scope in ("range", "yrange"):
            start, end = keyspace.storeRangeBounds(int(part, 16))
            lo, hi = intervalBounds(start, end)
            args.extend([lo, hi])
            conditions.append("item_key >= $2 AND ($3 = '' OR item_key < $3)")
        chosen: List[Any] = []
        freed = 0
        offset = 0
        while freed < over:
            page = await conn.fetch(
                "SELECT id, size, author_key, charged_key, item_key, weight FROM mesh_global_records "
                f"WHERE {' AND '.join(conditions)} "
                f"ORDER BY (expires_at <= (NOW() AT TIME ZONE 'UTC')) DESC, weight, received_at DESC, id DESC LIMIT {ROOM_PAGE} OFFSET {offset}",
                *args,
            )
            for row in page:
                chosen.append(row)
                freed += row["size"]
                if freed >= over:
                    break
            if len(page) < ROOM_PAGE:
                break
            offset += ROOM_PAGE
        if freed < over:
            return refusal
        await conn.execute("DELETE FROM mesh_global_records WHERE id = ANY($1::bigint[])", [r["id"] for r in chosen])
        for row in chosen:
            usage.add(
                _scopesOf(row["author_key"], row["charged_key"], row["item_key"], row["weight"]), -row["size"], -1
            )
    return None


async def itemsInRange(
    conn: asyncpg.Connection, lo: str, hi: str, limit: int = 500_000, excludeKinds: Sequence[str] = ()
) -> List[str]:
    """The item keys held in [lo, hi), leaving out the kinds the other side does not hold."""
    rows = await conn.fetch(
        """
        SELECT item_key FROM mesh_global_records
        WHERE item_key >= $1 AND ($2 = '' OR item_key < $2) AND expires_at > (NOW() AT TIME ZONE 'UTC') AND kind <> ALL($4::text[])
        ORDER BY item_key LIMIT $3
        """,
        lo,
        hi,
        limit,
        list(excludeKinds),
    )
    return [r["item_key"] for r in rows]


async def rowsByIds(conn: asyncpg.Connection, recordIds: Iterable[str]) -> List[Any]:
    ids = sorted(set(recordIds))
    if not ids:
        return []
    return await conn.fetch(
        "SELECT id, record_id, item_key, kind, author_key, own, payload, signature FROM mesh_global_records "
        "WHERE record_id = ANY($1::text[]) AND expires_at > (NOW() AT TIME ZONE 'UTC') ORDER BY id",
        ids,
    )


async def rowsForHash(conn: asyncpg.Connection, infoHash: str, limit: int) -> List[Any]:
    """
    Records held about one torrent. A bundle names many and sits at the lowest position among
    them, so bundles of the hash's block are searched for the hash in their payload.
    """
    start, end = keyspace.bundleBounds(keyspace.keyPosition(infoHash))
    lo, hi = intervalBounds(start, end)
    return await conn.fetch(
        """
        SELECT id, record_id, item_key, kind, author_key, own, payload, signature FROM mesh_global_records
        WHERE expires_at > (NOW() AT TIME ZONE 'UTC')
          AND (info_hash = $1 OR (info_hash IS NULL AND item_key >= $2 AND ($3 = '' OR item_key < $3)
                                  AND position($1 in payload) > 0))
        ORDER BY created_at DESC LIMIT $4
        """,
        infoHash.lower(),
        lo,
        hi,
        limit,
    )


async def usage(conn: asyncpg.Connection) -> Dict[str, int]:
    """Records and bytes held for others, from the usage counters, and this instance's own."""
    row = await conn.fetchrow("""
        SELECT COALESCE((SELECT records FROM mesh_global_store_usage WHERE scope = 'total' AND name = ''), 0) AS held,
               COALESCE((SELECT bytes FROM mesh_global_store_usage WHERE scope = 'total' AND name = ''), 0) AS held_bytes,
               COUNT(*) AS own, COALESCE(SUM(size), 0)::bigint AS own_bytes
        FROM mesh_global_records WHERE own AND expires_at > (NOW() AT TIME ZONE 'UTC')
        """)
    return {k: int(v or 0) for k, v in dict(row).items()}


async def removeExpired(conn: asyncpg.Connection) -> int:
    """
    Take the held rows that expired since the expiry mark off the usage counters and move the
    mark, see partitions.countOut. The rows go with their weekly partition, and the report keys
    whose records all expired go too. Returns the rows taken off.
    """
    await removeOldReportKeys(conn)
    return await partitions.countOut(conn, partitions.GLOBAL_TABLE)


async def countOutHeld(conn: asyncpg.Connection, mark: datetime.datetime, until: datetime.datetime) -> int:
    """
    Take the held rows whose expiry lies in (mark, until] off the usage counters. Runs under
    STORE_LOCK in the caller's transaction, which moves the mark to until after it. Returns the
    rows taken off, own rows included.
    """
    counted = int(
        await conn.fetchval(
            f"""
            WITH gone AS (SELECT * FROM mesh_global_records WHERE expires_at > $1 AND expires_at <= $2),
            {_subtractRemoved("gone")}
            SELECT COUNT(*) FROM gone
            """,
            mark,
            until,
        )
    )
    await conn.execute(
        "DELETE FROM mesh_global_store_usage WHERE records <= 0 AND scope IN ('author', 'relay', 'range', 'yrange')"
    )
    return counted


async def releaseNotHeld(conn: asyncpg.Connection, held: keyspace.Intervals, overBytes: int) -> int:
    """
    Free space taken by records at key positions this node no longer holds, oldest first, once
    the held records pass the space limit by overBytes. Own records always stay.
    """
    if overBytes <= 0:
        return 0
    bounds = [intervalBounds(start, end) for start, end in held]
    async with conn.transaction():
        await lockStore(conn)
        return int(
            await conn.fetchval(
                f"""
                WITH ordered AS (
                    SELECT id, SUM(size) OVER (ORDER BY received_at, id) AS running FROM mesh_global_records r
                    WHERE NOT own AND NOT EXISTS (
                        SELECT 1 FROM unnest($1::text[], $2::text[]) AS b(lo, hi)
                        WHERE r.item_key >= b.lo AND (b.hi = '' OR r.item_key < b.hi)
                    )
                ), gone AS (
                    DELETE FROM mesh_global_records r USING ordered o
                    WHERE r.id = o.id AND o.running - r.size < $3 RETURNING r.*
                ),
                {_subtractRemoved("gone")}
                SELECT COUNT(*) FROM gone
                """,
                [b[0] for b in bounds],
                [b[1] for b in bounds],
                overBytes,
            )
        )


# Global release facts


async def releaseEntries(conn: asyncpg.Connection, infoHashes: List[str]) -> List[Dict[str, Any]]:
    """
    Global release fact entries for releases this instance indexed, with the title replaced
    by its digest and only the built-in site that shared it. Releases privacy keeps from the
    global mesh are left out.
    """
    policy = await privacy.sharingPolicy(conn)
    allowed = await privacy.globalShareableHashes(conn, infoHashes, policy, BUILTIN_SITES)
    if not allowed:
        return []
    rows = await conn.fetch(
        """
        SELECT DISTINCT ON (info_hash) info_hash, title, size, mesh_source, seeders, leechers,
               COALESCE(last_seen_at, first_seen_at) AS seen
        FROM releases WHERE info_hash = ANY($1::text[]) AND mesh_origin_key IS NULL
        ORDER BY info_hash, COALESCE(last_seen_at, first_seen_at) DESC
        """,
        sorted(allowed),
    )
    entries = []
    for row in rows:
        digest = titleDigest(row["title"])
        if digest is None or row["mesh_source"] not in BUILTIN_SITES:
            continue
        seen = row["seen"]
        entries.append(
            {
                "hash": row["info_hash"],
                "name": digest,
                "size": int(row["size"]) if row["size"] is not None and row["size"] >= 0 else None,
                "site": row["mesh_source"],
                "seeders": max(0, min(records.MAX_PEER_COUNT, int(row["seeders"] or 0))),
                "leechers": max(0, min(records.MAX_PEER_COUNT, int(row["leechers"] or 0))),
                "seen": int(seen.replace(tzinfo=datetime.timezone.utc).timestamp()) if seen else 0,
            }
        )
    return entries


# Release fact entries this instance writes for the global mesh per day at most.
RELEASE_ENTRIES_PER_DAY = 2000


async def queueReleases(conn: asyncpg.Connection, identity: Any, infoHashes: List[str]) -> int:
    """
    Sign release.hashed records for releases this instance indexed and keep them for the node
    to push, when the global switch and release sharing are on. Only releases privacy allows in
    the global mesh go in, a release already sent in an unexpired record is left out, and at
    most RELEASE_ENTRIES_PER_DAY entries are written a day. Returns the entries written. Never
    raises.
    """
    try:
        async with conn.transaction():
            return await _queueReleases(conn, identity, infoHashes)
    except Exception as e:
        logger.warning(f"Could not keep release facts for the global mesh. {type(e).__name__} {e}")
        return 0


async def _queueReleases(conn: asyncpg.Connection, identity: Any, infoHashes: List[str]) -> int:
    settings = await globalSettings(conn)
    if not kindShared(settings, "release.hashed") or identity is None:
        return 0
    if identity.publicKey != settings.get("public_key"):
        return 0
    signer = await reportIdentity(conn)
    if signer is None:
        return 0
    hashes = sorted({h.lower() for h in infoHashes if records.isInfoHash((h or "").lower())})
    if not hashes:
        return 0
    rows = await conn.fetch(
        "SELECT payload FROM mesh_global_records WHERE own AND kind = 'release.hashed' AND expires_at > (NOW() AT TIME ZONE 'UTC')"
    )
    already = set()
    today = 0
    dayStart = utcNow().timestamp() - 86400
    for row in rows:
        payload = json.loads(row["payload"])
        entries = payload["body"]["entries"]
        already.update(e["hash"] for e in entries)
        if payload["created"] > dayStart:
            today += len(entries)
    room = RELEASE_ENTRIES_PER_DAY - today
    fresh = [h for h in hashes if h not in already]
    if room <= 0 or not fresh:
        return 0
    entries = (await releaseEntries(conn, fresh))[:room]
    written = 0
    for record in hashedBundles(signer, entries):
        if await _ownHashesAllowed(conn, recordHashes(record)) and await _insert(conn, record, own=True):
            written += len(record.body["entries"])
    return written


def hashedBundles(identity: Any, entries: List[Dict[str, Any]]) -> List[Record]:
    """
    Sign release.hashed records for entries with identity, the report key for this instance's
    own, one bundle block of the keyspace per record, see keyspace.BUNDLE_BITS, within the size
    and entry limits.
    """
    byGroup: Dict[int, List[Dict[str, Any]]] = {}
    for entry in entries:
        byGroup.setdefault(keyspace.bundleGroup(keyspace.keyPosition(entry["hash"])), []).append(entry)
    built = []
    for _block, group in sorted(byGroup.items()):
        start = 0
        while start < len(group):
            count = min(records.HASHED_MAX_ENTRIES, len(group) - start)
            while True:
                try:
                    record = records.build(
                        GLOBAL_MESH_UID,
                        "release.hashed",
                        identity.publicKey,
                        {"entries": group[start : start + count]},
                        identity.sign,
                    )
                    break
                except RecordError:
                    # The entries do not fit the size limit, so the record takes fewer.
                    if count == 1:
                        raise
                    count = max(1, count // 2)
            built.append(record)
            start += count
    return built
