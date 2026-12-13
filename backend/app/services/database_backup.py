"""
Database backups.

A backup is one zip holding a pg_dump of the database, the portable settings and a
manifest, the same contents as the full export in Settings. The scheduled job writes one
a day into BACKUP_ROOT, inside Kinora's data folder, and keeps the newest copies up to
the kept count. A backup can be downloaded, restored or removed by an administrator.
"""

import asyncio
import datetime
import decimal
import json
import os
import re
import tempfile
import uuid
import zipfile
from typing import Any, Dict, List, Optional

from app.core.clock import utcNow, utcNowIso
from app.core.config import settings

ENABLED_SETTING = "database_backup_enabled"
KEEP_SETTING = "database_backup_keep"
DEFAULT_ENABLED = True
DEFAULT_KEEP = 7
# The kept counts offered in Settings.
KEEP_CHOICES = (3, 7, 14, 30)

# Settings tables in the portable settings export. The database dump carries everything.
SETTINGS_TABLES = ["app_settings", "media_profiles", "root_folders"]

# pg_dump flags shared by every dump, so a restore drops and recreates each object.
DUMP_FLAGS = ["--no-owner", "--no-acl", "--clean", "--if-exists"]

FILE_PREFIX = "kinora-backup-"
_namePattern = re.compile(r"^kinora-backup-\d{8}-\d{6}\.zip$")


class BackupError(Exception):
    """A dump, restore or file step failed. The message is safe to show an administrator."""


def jsonSafe(value: Any) -> Any:
    """A database value as something JSON can hold."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    if isinstance(value, (list, tuple)):
        return [jsonSafe(v) for v in value]
    if isinstance(value, dict):
        return {k: jsonSafe(v) for k, v in value.items()}
    return str(value)


def pgEnv() -> Dict[str, str]:
    """Environment for pg_dump and psql with the current password."""
    env = dict(os.environ)
    env["PGPASSWORD"] = settings.POSTGRES_PASSWORD
    return env


def directConnArgs() -> List[str]:
    """pg_dump and psql connection flags for the direct PostgreSQL connection."""
    return [
        "-h",
        settings.POSTGRES_HOST,
        "-p",
        str(settings.POSTGRES_PORT),
        "-U",
        settings.POSTGRES_USER,
        "-d",
        settings.POSTGRES_DB,
    ]


async def dumpDatabase(path: str) -> None:
    """Write a pg_dump of the database to path. Raises BackupError when pg_dump is missing or fails."""
    try:
        process = await asyncio.create_subprocess_exec(
            "pg_dump",
            *directConnArgs(),
            *DUMP_FLAGS,
            "-f",
            path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=pgEnv(),
        )
    except FileNotFoundError:
        raise BackupError("pg_dump is not available in this environment")
    _, stderr = await process.communicate()
    if process.returncode != 0:
        raise BackupError(f"pg_dump failed: {stderr.decode('utf-8', 'replace')[:500]}")


async def restoreDatabase(sql: bytes) -> None:
    """Apply a plain SQL dump with psql, stopping at the first error. Raises BackupError on failure."""
    try:
        process = await asyncio.create_subprocess_exec(
            "psql",
            *directConnArgs(),
            "-v",
            "ON_ERROR_STOP=1",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=pgEnv(),
        )
    except FileNotFoundError:
        raise BackupError("psql is not available in this environment")
    _, stderr = await process.communicate(input=sql)
    if process.returncode != 0:
        raise BackupError(f"Restore failed: {stderr.decode('utf-8', 'replace')[:500]}")


async def collectSettings(conn) -> Dict[str, Any]:
    """The portable settings tables as a plain dict of table to rows."""
    rows = await conn.fetch(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
    )
    existing = {row["table_name"] for row in rows}
    data: Dict[str, Any] = {}
    for table in SETTINGS_TABLES:
        if table in existing:
            tableRows = await conn.fetch(f'SELECT * FROM "{table}"')
            data[table] = [{k: jsonSafe(v) for k, v in dict(r).items()} for r in tableRows]
    return data


async def writeBackupZip(conn, zipPath: str) -> None:
    """Write a backup zip with the database dump, the settings and a manifest to zipPath."""
    settingsPayload = {"kind": "kinora-settings", "exported_at": utcNowIso(), "data": await collectSettings(conn)}
    manifest = {
        "app": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "exported_at": utcNowIso(),
        "contents": ["database.sql", "settings.json", "manifest.json"],
    }
    with tempfile.TemporaryDirectory(prefix="kinora-backup-") as workDir:
        dumpPath = os.path.join(workDir, "database.sql")
        await dumpDatabase(dumpPath)
        with zipfile.ZipFile(zipPath, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(dumpPath, "database.sql")
            archive.writestr("settings.json", json.dumps(settingsPayload, indent=2))
            archive.writestr("manifest.json", json.dumps(manifest, indent=2))


def backupDir() -> str:
    return settings.BACKUP_ROOT


def _parseBool(raw: Any, default: bool) -> bool:
    if raw is None:
        return default
    return str(raw).strip().lower() in ("true", "1", "yes", "on")


def _parseKeep(raw: Any) -> int:
    try:
        keep = int(raw)
    except TypeError, ValueError:
        return DEFAULT_KEEP
    return keep if keep in KEEP_CHOICES else DEFAULT_KEEP


async def loadSettings(conn) -> Dict[str, Any]:
    """Whether scheduled backups run and how many are kept."""
    rows = await conn.fetch("SELECT key, value FROM app_settings WHERE key = ANY($1)", [ENABLED_SETTING, KEEP_SETTING])
    values = {row["key"]: row["value"] for row in rows}
    return {
        "enabled": _parseBool(values.get(ENABLED_SETTING), DEFAULT_ENABLED),
        "keep": _parseKeep(values.get(KEEP_SETTING)),
    }


async def saveSettings(conn, enabled: Optional[bool], keep: Optional[int]) -> Dict[str, Any]:
    """Store the scheduled backup settings. keep must be one of KEEP_CHOICES."""
    if keep is not None and keep not in KEEP_CHOICES:
        raise BackupError(f"Keep must be one of {', '.join(str(c) for c in KEEP_CHOICES)}")
    for key, value, kind in (
        (ENABLED_SETTING, None if enabled is None else ("true" if enabled else "false"), "boolean"),
        (KEEP_SETTING, None if keep is None else str(keep), "integer"),
    ):
        if value is None:
            continue
        await conn.execute(
            """
            INSERT INTO app_settings (key, value, value_type, is_encrypted, category, description)
            VALUES ($1, $2, $3, FALSE, 'backup', $4)
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()
            """,
            key,
            value,
            kind,
            "Daily database backups" if key == ENABLED_SETTING else "Database backups kept",
        )
    return await loadSettings(conn)


def isBackupName(name: str) -> bool:
    return bool(_namePattern.match(name or ""))


def backupPath(name: str) -> str:
    """The path of a stored backup. Raises BackupError for a name that is not a backup file."""
    if not isBackupName(name):
        raise BackupError("Unknown backup")
    path = os.path.join(backupDir(), name)
    if not os.path.isfile(path):
        raise BackupError("Unknown backup")
    return path


def listBackups() -> List[Dict[str, Any]]:
    """Stored backups, newest first, with their size and creation time."""
    folder = backupDir()
    if not os.path.isdir(folder):
        return []
    backups = []
    for name in os.listdir(folder):
        if not isBackupName(name):
            continue
        stat = os.stat(os.path.join(folder, name))
        created = datetime.datetime.strptime(name[len(FILE_PREFIX) : -len(".zip")], "%Y%m%d-%H%M%S")
        backups.append(
            {
                "name": name,
                "size": stat.st_size,
                "created_at": created.replace(tzinfo=datetime.timezone.utc).isoformat(),
            }
        )
    return sorted(backups, key=lambda b: b["name"], reverse=True)


def pruneBackups(keep: int) -> List[str]:
    """Remove the stored backups beyond the newest keep. Returns the names removed."""
    removed = []
    for backup in listBackups()[keep:]:
        try:
            os.remove(os.path.join(backupDir(), backup["name"]))
            removed.append(backup["name"])
        except OSError:
            pass
    return removed


async def createBackup(conn, keep: Optional[int] = None) -> Dict[str, Any]:
    """
    Write a new backup into the backup folder, then remove the oldest beyond keep. The zip
    is written under a temporary name and renamed when complete, so a failed backup never
    leaves a partial file that looks finished.
    """
    folder = backupDir()
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as e:
        raise BackupError(f"Could not create the backup folder {folder}. {e}")
    name = f"{FILE_PREFIX}{utcNow().strftime('%Y%m%d-%H%M%S')}.zip"
    finalPath = os.path.join(folder, name)
    partialPath = finalPath + ".partial"
    try:
        await writeBackupZip(conn, partialPath)
        os.replace(partialPath, finalPath)
    except BackupError:
        _removeQuietly(partialPath)
        raise
    except OSError as e:
        _removeQuietly(partialPath)
        raise BackupError(f"Could not write the backup. {e}")
    if keep is None:
        keep = (await loadSettings(conn))["keep"]
    pruneBackups(keep)
    return {"name": name, "size": os.path.getsize(finalPath)}


async def restoreBackup(name: str) -> None:
    """Restore the database from a stored backup's dump."""
    path = backupPath(name)
    try:
        with zipfile.ZipFile(path) as archive:
            sql = archive.read("database.sql")
    except (KeyError, zipfile.BadZipFile, OSError) as e:
        raise BackupError(f"The backup could not be read. {e}")
    await restoreDatabase(sql)


def deleteBackup(name: str) -> None:
    path = backupPath(name)
    try:
        os.remove(path)
    except OSError as e:
        raise BackupError(f"Could not remove the backup. {e}")


def _removeQuietly(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass
