"""
Database rows of the compute pool and night prep settings.

The pool key is made on first use with the mesh key's code and kept Fernet encrypted in
pool_settings like the mesh key in mesh_settings. Pairing codes are stored by hash only and
live for CODE_MINUTES.
"""

import datetime
import json
from typing import Any, Dict, List, Optional, Tuple

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.core.clock import utcNowNaive
from app.services.pool import link

CODE_MINUTES = 15
NAME_MAX = 64
DEFAULT_NIGHT_PREP_GB = 50

_WORKER_COLUMNS = """
    id, public_key, name, enabled, hardware, benchmark, benchmarked_at, version, address,
    paired_at, last_seen_at
"""


def _json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def workerRow(row) -> Dict[str, Any]:
    data = dict(row)
    data["hardware"] = _json(data.get("hardware"))
    data["benchmark"] = _json(data.get("benchmark"))
    return data


def cleanName(name: Any) -> str:
    text = " ".join(str(name or "").split())[:NAME_MAX]
    return text or "Worker"


async def relayKey(conn) -> Ed25519PrivateKey:
    """The pool key, made and stored on first use."""
    from app.core.security import decrypt_value, encrypt_value

    async with conn.transaction():
        row = await conn.fetchrow("SELECT private_key FROM pool_settings WHERE id = 1 FOR UPDATE")
        if row and row["private_key"]:
            return link.keyFromHex(decrypt_value(row["private_key"]))
        key = link.newKey()
        await conn.execute(
            """
            INSERT INTO pool_settings (id, public_key, private_key) VALUES (1, $1, $2)
            ON CONFLICT (id) DO UPDATE SET public_key = $1, private_key = $2,
                updated_at = (now() AT TIME ZONE 'UTC')
            """,
            link.publicHex(key),
            encrypt_value(link.keyToHex(key)),
        )
        return key


# Pairing codes


async def createPairingCode(conn, userId: Optional[int]) -> Tuple[str, datetime.datetime]:
    code = link.newPairingCode()
    expiresAt = utcNowNaive() + datetime.timedelta(minutes=CODE_MINUTES)
    await conn.execute(
        "DELETE FROM pool_pairing_codes WHERE expires_at < (now() AT TIME ZONE 'UTC') - interval '1 day'"
    )
    await conn.execute(
        "INSERT INTO pool_pairing_codes (code_hash, created_by, expires_at) VALUES ($1, $2, $3)",
        link.codeHash(code),
        userId,
        expiresAt,
    )
    return code, expiresAt


async def activeCodeHashes(conn) -> List[str]:
    rows = await conn.fetch(
        "SELECT code_hash FROM pool_pairing_codes WHERE used_at IS NULL AND expires_at > (now() AT TIME ZONE 'UTC')"
    )
    return [row["code_hash"] for row in rows]


async def consumeCode(conn, codeHash: str) -> bool:
    """Mark a code used. False when it was used or expired in the meantime."""
    row = await conn.fetchrow(
        """
        UPDATE pool_pairing_codes SET used_at = (now() AT TIME ZONE 'UTC')
        WHERE code_hash = $1 AND used_at IS NULL AND expires_at > (now() AT TIME ZONE 'UTC')
        RETURNING id
        """,
        codeHash,
    )
    return row is not None


# Workers


async def pairWorker(conn, codeHash: str, publicKey: str, name: str, info: Dict[str, Any]) -> Optional[int]:
    """
    Use a code and store the worker it paired. A machine pairing again with the same key keeps
    its row and settings. None when the code was used or expired in the meantime.
    """
    async with conn.transaction():
        if not await consumeCode(conn, codeHash):
            return None
        return await conn.fetchval(
            """
            INSERT INTO pool_workers (public_key, name, hardware, version, address, last_seen_at)
            VALUES ($1, $2, $3::text::jsonb, $4, $5, (now() AT TIME ZONE 'UTC'))
            ON CONFLICT (public_key) DO UPDATE SET hardware = EXCLUDED.hardware, version = EXCLUDED.version,
                address = EXCLUDED.address, last_seen_at = EXCLUDED.last_seen_at
            RETURNING id
            """,
            publicKey,
            cleanName(name),
            json.dumps(info.get("hardware")) if info.get("hardware") else None,
            str(info.get("version") or "")[:32] or None,
            str(info.get("address") or "")[:128] or None,
        )


async def workerByKey(conn, publicKey: str) -> Optional[Dict[str, Any]]:
    row = await conn.fetchrow(f"SELECT {_WORKER_COLUMNS} FROM pool_workers WHERE public_key = $1", publicKey)
    return workerRow(row) if row else None


async def listWorkers(conn) -> List[Dict[str, Any]]:
    rows = await conn.fetch(f"SELECT {_WORKER_COLUMNS} FROM pool_workers ORDER BY paired_at, id")
    return [workerRow(row) for row in rows]


async def updateWorker(
    conn, workerId: int, *, name: Optional[str] = None, enabled: Optional[bool] = None
) -> Optional[Dict[str, Any]]:
    """Change a worker's name or switch."""
    row = await conn.fetchrow(
        f"""
        UPDATE pool_workers SET name = COALESCE($2, name), enabled = COALESCE($3, enabled)
        WHERE id = $1 RETURNING {_WORKER_COLUMNS}
        """,
        workerId,
        cleanName(name) if name is not None else None,
        enabled,
    )
    return workerRow(row) if row else None


async def removeWorker(conn, workerId: int) -> bool:
    return await conn.fetchval("DELETE FROM pool_workers WHERE id = $1 RETURNING id", workerId) is not None


async def markSeen(conn, workerId: int, info: Dict[str, Any]) -> None:
    await conn.execute(
        """
        UPDATE pool_workers SET last_seen_at = (now() AT TIME ZONE 'UTC'),
            hardware = COALESCE($2::text::jsonb, hardware), version = COALESCE($3, version),
            address = COALESCE($4, address)
        WHERE id = $1
        """,
        workerId,
        json.dumps(info["hardware"]) if info.get("hardware") else None,
        str(info.get("version") or "")[:32] or None,
        str(info.get("address") or "")[:128] or None,
    )


async def saveWorkerBenchmark(conn, workerId: int, result: Dict[str, Any]) -> None:
    await conn.execute(
        "UPDATE pool_workers SET benchmark = $2::text::jsonb, benchmarked_at = (now() AT TIME ZONE 'UTC') WHERE id = $1",
        workerId,
        json.dumps(result),
    )


async def serverBenchmark(conn) -> Optional[Dict[str, Any]]:
    return _json(await conn.fetchval("SELECT server_benchmark FROM pool_settings WHERE id = 1"))


async def serverBenchmarkRow(conn) -> Dict[str, Any]:
    row = await conn.fetchrow("SELECT server_benchmark, server_benchmarked_at FROM pool_settings WHERE id = 1")
    if row is None:
        return {"benchmark": None, "benchmarkedAt": None}
    return {"benchmark": _json(row["server_benchmark"]), "benchmarkedAt": row["server_benchmarked_at"]}


async def saveServerBenchmark(conn, result: Dict[str, Any]) -> None:
    await conn.execute(
        """
        UPDATE pool_settings SET server_benchmark = $1::text::jsonb,
            server_benchmarked_at = (now() AT TIME ZONE 'UTC'), updated_at = (now() AT TIME ZONE 'UTC')
        WHERE id = 1
        """,
        json.dumps(result),
    )


async def saveServerGpuName(conn, name: str) -> None:
    """Rename the GPU in the stored benchmark. The measured rates and their date stay."""
    await conn.execute(
        """
        UPDATE pool_settings SET server_benchmark = jsonb_set(server_benchmark, '{gpu}', to_jsonb($1::text)),
            updated_at = (now() AT TIME ZONE 'UTC')
        WHERE id = 1 AND server_benchmark IS NOT NULL
        """,
        name,
    )


# Night prep settings


async def nightPrepSettings(conn) -> Dict[str, Any]:
    row = await conn.fetchrow("SELECT night_prep_enabled, night_prep_max_bytes FROM pool_settings WHERE id = 1")
    if row is None:
        return {"enabled": False, "maxBytes": DEFAULT_NIGHT_PREP_GB * 1024**3}
    return {"enabled": row["night_prep_enabled"], "maxBytes": row["night_prep_max_bytes"]}


async def saveNightPrepSettings(
    conn, *, enabled: Optional[bool] = None, maxBytes: Optional[int] = None
) -> Dict[str, Any]:
    await conn.execute(
        """
        UPDATE pool_settings SET night_prep_enabled = COALESCE($1, night_prep_enabled),
            night_prep_max_bytes = COALESCE($2, night_prep_max_bytes), updated_at = (now() AT TIME ZONE 'UTC')
        WHERE id = 1
        """,
        enabled,
        maxBytes,
    )
    return await nightPrepSettings(conn)
