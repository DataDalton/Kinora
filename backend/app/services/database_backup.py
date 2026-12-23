"""
Database backups.

A backup is one zip holding a pg_dump of the whole database and a manifest. The scheduled
job writes one a day into BACKUP_ROOT, inside Kinora's data folder, and keeps the newest
copies up to the kept count. The file an administrator downloads is the same zip together
with the key that opens the saved passwords, encrypted under a password, see backup_file.
Restoring either one is in database_restore.
"""

import asyncio
import datetime
import json
import os
import re
import shutil
import tempfile
import zipfile
from typing import Any, Dict, List, Optional

from app.core.clock import utcNow, utcNowIso
from app.core.config import settings
from app.services import backup_file

ENABLED_SETTING = "database_backup_enabled"
KEEP_SETTING = "database_backup_keep"
DEFAULT_ENABLED = True
DEFAULT_KEEP = 7
# The kept counts offered in Settings.
KEEP_CHOICES = (3, 7, 14, 30)

# pg_dump flags shared by every dump, so a restore drops and recreates each object.
DUMP_FLAGS = ["--no-owner", "--no-acl", "--clean", "--if-exists"]

FILE_PREFIX = "kinora-backup-"
# The files inside a backup zip. The key is only in the encrypted download.
DUMP_ENTRY = "database.sql"
MANIFEST_ENTRY = "manifest.json"
SECRET_KEY_ENTRY = "secret_key"
_namePattern = re.compile(r"^kinora-backup-\d{8}-\d{6}\.zip$")


class BackupError(Exception):
    """A dump, restore or file step failed. The message is safe to show an administrator."""


def pgEnv() -> Dict[str, str]:
    """Environment for pg_dump and psql with the current password."""
    env = dict(os.environ)
    env["PGPASSWORD"] = settings.POSTGRES_PASSWORD
    return env


def serverArgs() -> List[str]:
    """pg_dump and psql flags for the direct PostgreSQL connection, without the database."""
    return ["-h", settings.POSTGRES_HOST, "-p", str(settings.POSTGRES_PORT), "-U", settings.POSTGRES_USER]


async def dumpDatabase(path: str) -> None:
    """Write a pg_dump of the database to path. Raises BackupError when pg_dump is missing or fails."""
    try:
        process = await asyncio.create_subprocess_exec(
            "pg_dump",
            *serverArgs(),
            "-d",
            settings.POSTGRES_DB,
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


async def writeBackupZip(conn, zipPath: str) -> None:
    """Write a backup zip with the database dump and a manifest to zipPath."""
    manifest = {
        "app": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "revision": await conn.fetchval("SELECT version_num FROM alembic_version LIMIT 1"),
        "exported_at": utcNowIso(),
        "contents": [DUMP_ENTRY, MANIFEST_ENTRY],
    }
    with tempfile.TemporaryDirectory(prefix="kinora-backup-") as workDir:
        dumpPath = os.path.join(workDir, DUMP_ENTRY)
        await dumpDatabase(dumpPath)
        await asyncio.to_thread(_zipDump, dumpPath, zipPath, manifest)


def _zipDump(dumpPath: str, zipPath: str, manifest: Dict[str, Any]) -> None:
    with zipfile.ZipFile(zipPath, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(dumpPath, DUMP_ENTRY)
        archive.writestr(MANIFEST_ENTRY, json.dumps(manifest, indent=2))


def _encryptWithKey(zipPath: str, workDir: str, password: str) -> str:
    withKey = os.path.join(workDir, "with-key.zip")
    shutil.copyfile(zipPath, withKey)
    with zipfile.ZipFile(withKey, "a", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(SECRET_KEY_ENTRY, settings.SECRET_KEY)
    encrypted = os.path.join(workDir, "backup" + backup_file.FILE_SUFFIX)
    backup_file.encryptFile(withKey, encrypted, password)
    os.remove(withKey)
    return encrypted


async def writeDownload(conn, workDir: str, password: str, name: Optional[str] = None) -> Dict[str, str]:
    """
    Write the encrypted download into workDir, from a stored backup when a name is given and
    from a new one otherwise. Returns its path and the file name to offer.
    """
    if name is not None:
        zipPath = backupPath(name)
        stem = name[: -len(".zip")]
    else:
        zipPath = os.path.join(workDir, "backup.zip")
        stem = f"{FILE_PREFIX}{utcNow().strftime('%Y%m%d-%H%M%S')}"
        await writeBackupZip(conn, zipPath)
    try:
        path = await asyncio.to_thread(_encryptWithKey, zipPath, workDir, password)
    except (OSError, zipfile.BadZipFile) as e:
        raise BackupError(f"Could not write the download. {e}") from e
    return {"path": path, "filename": stem + backup_file.FILE_SUFFIX}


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
