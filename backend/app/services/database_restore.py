"""
Restoring a database backup.

A restore never works on the live database. The dump is loaded into a second database, brought up
to this version's migrations and checked there, and only then takes the live one's name in a single
transaction. Any failure before that point leaves everything as it was. A backup of the live data
is stored first, so a restore can itself be undone.

A downloaded backup carries the key its saved passwords were encrypted with. When that is another
server's key, every stored secret is encrypted again with this server's key, so nothing has to be
typed in again on a new machine.

After the swap the cache and queued jobs describe data that is gone, so they are cleared, and the
backend and the workers restart to open fresh connections.
"""

import asyncio
import logging
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from typing import Any, BinaryIO, Dict, List, Optional, Tuple

import asyncpg
import orjson
from cryptography.fernet import Fernet, InvalidToken

from app.core.cache import getCacheClient
from app.core.config import isRunningInDocker, settings
from app.core.security import cipherFor
from app.services import backup_file, database_backup
from app.services.database_backup import BackupError

logger = logging.getLogger(__name__)

BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# The database a restore is prepared in, and the name the old one has until it is dropped.
LOADING_SUFFIX = "_restore"
REPLACED_SUFFIX = "_replaced"
MAINTENANCE_DATABASE = "postgres"

# Phases a restore passes through, shown while it runs.
PHASE_SAVING = "saving"
PHASE_LOADING = "loading"
PHASE_UPDATING = "updating"
PHASE_SWITCHING = "switching"
PHASE_DONE = "done"
PHASE_FAILED = "failed"

STATUS_PREFIX = "kinora:restore:status:"
RUNNING_KEY = "kinora:restore:running"
STATUS_SECONDS = 3600
# A running restore renews its lock well inside this time, so a crash frees it soon after.
LOCK_SECONDS = 60
# Seconds between ending the live database's connections while the names are exchanged.
DISCONNECT_INTERVAL_SECONDS = 0.1
# Seconds a page has to read the finished status before the server restarts.
RESTART_DELAY_SECONDS = 2.0
# Seconds the workers have to say which jobs they run.
WORKER_ANSWER_SECONDS = 2.0

# Cache entries that outlive a restore. The bindings tell the job queue where its messages go.
KEPT_CACHE_PREFIXES = ("_kombu.binding.", "kinora:restore:")

COPY_BYTES = 1024 * 1024
# A stored secret, as Fernet writes it.
_tokenPattern = re.compile(r"gAAAAA[A-Za-z0-9_\-]{60,}={0,2}")
_secretColumnTypes = ("text", "character varying", "json", "jsonb", "ARRAY")

_running: set = set()


@dataclass(frozen=True)
class OpenedBackup:
    """A backup ready to restore. secretKey is None for a backup stored on this server."""

    zipPath: str
    secretKey: Optional[str]


def openBackup(source: BinaryIO, password: str, workDir: str) -> OpenedBackup:
    """Decrypt an uploaded backup into workDir and check that it holds a database."""
    zipPath = os.path.join(workDir, "backup.zip")
    try:
        backup_file.decryptFile(source, zipPath, password)
    except backup_file.BackupFileError as e:
        raise BackupError(str(e)) from e
    return checkZip(zipPath)


def checkZip(zipPath: str) -> OpenedBackup:
    try:
        with zipfile.ZipFile(zipPath) as archive:
            names = archive.namelist()
            if database_backup.DUMP_ENTRY not in names:
                raise BackupError("The backup holds no database")
            key = None
            if database_backup.SECRET_KEY_ENTRY in names:
                key = archive.read(database_backup.SECRET_KEY_ENTRY).decode("utf-8")
    except (zipfile.BadZipFile, OSError, UnicodeDecodeError) as e:
        raise BackupError(f"The backup could not be read. {e}") from e
    return OpenedBackup(zipPath, key)


# Working on a database by name, on the server the settings point at


def _dsn(database: str) -> str:
    return (
        f"postgresql://{settings.POSTGRES_USER}:{settings.POSTGRES_PASSWORD}"
        f"@{settings.POSTGRES_HOST}:{settings.POSTGRES_PORT}/{database}"
    )


async def _connect(database: str) -> asyncpg.Connection:
    return await asyncpg.connect(_dsn(database), ssl=False)


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


async def _dropDatabase(maintenance: asyncpg.Connection, name: str) -> None:
    await maintenance.execute(f"DROP DATABASE IF EXISTS {_quoted(name)} WITH (FORCE)")


def _loadDump(zipPath: str, database: str) -> None:
    """Pipe the dump from the zip into psql, stopping at the first error."""
    arguments = ["psql", *database_backup.serverArgs(), "-d", database, "-q", "-v", "ON_ERROR_STOP=1"]
    environment = {**database_backup.pgEnv(), "PGOPTIONS": "-c synchronous_commit=off"}
    with tempfile.TemporaryFile() as errors:
        try:
            process = subprocess.Popen(
                arguments, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=errors, env=environment
            )
        except FileNotFoundError as e:
            raise BackupError("psql is not available in this environment") from e
        try:
            with zipfile.ZipFile(zipPath) as archive, archive.open(database_backup.DUMP_ENTRY) as dump:
                shutil.copyfileobj(dump, process.stdin, COPY_BYTES)
        except BrokenPipeError:
            pass
        except (zipfile.BadZipFile, OSError) as e:
            process.kill()
            process.wait()
            raise BackupError(f"The backup could not be read. {e}") from e
        finally:
            try:
                process.stdin.close()
            except BrokenPipeError:
                pass
        if process.wait() != 0:
            errors.seek(0)
            raise BackupError(f"The backup could not be loaded. {errors.read(500).decode('utf-8', 'replace')}")


def _knownRevision(revision: str) -> bool:
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from alembic.util import CommandError

    config = Config()
    config.set_main_option("script_location", os.path.join(BACKEND_ROOT, "app", "alembic"))
    try:
        return ScriptDirectory.from_config(config).get_revision(revision) is not None
    except CommandError:
        return False


def _migrate(database: str) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_ROOT,
        env={**os.environ, "DATABASE_URL": _dsn(database)},
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        logger.error(f"Updating the restored database failed. {result.stderr}")
        raise BackupError("The backup could not be updated to this version of Kinora")


async def _checkLoaded(database: str) -> None:
    """Refuse a dump that is not a Kinora database this version can update."""
    conn = await _connect(database)
    try:
        try:
            revision = await conn.fetchval("SELECT version_num FROM alembic_version LIMIT 1")
            accounts = await conn.fetchval("SELECT COUNT(*) FROM users")
        except asyncpg.UndefinedTableError as e:
            raise BackupError("The backup is not from Kinora") from e
    finally:
        await conn.close()
    if not revision or not await asyncio.to_thread(_knownRevision, revision):
        raise BackupError("The backup was made by a newer Kinora. Update this server first")
    if not accounts:
        raise BackupError("The backup holds no accounts, so nobody could sign in after restoring it")


def _swapTokens(text: str, old: Fernet, new: Fernet) -> str:
    def replace(match: re.Match) -> str:
        try:
            return new.encrypt(old.decrypt(match.group(0).encode())).decode()
        except InvalidToken:
            return match.group(0)

    return _tokenPattern.sub(replace, text)


async def reencryptSecrets(conn: asyncpg.Connection, oldKey: str, newKey: str) -> int:
    """
    Encrypt every stored secret with another key. Secrets are found by their form in every text
    and JSON column, so one saved by any feature is covered. Returns how many values changed.
    """
    if oldKey == newKey:
        return 0
    old, new = cipherFor(oldKey), cipherFor(newKey)
    columns = await conn.fetch(
        """
        SELECT c.table_name, c.column_name, format_type(a.atttypid, a.atttypmod) AS type
        FROM information_schema.columns c
        JOIN pg_class t ON t.relname = c.table_name AND t.relnamespace = 'public'::regnamespace AND t.relkind = 'r'
        JOIN pg_attribute a ON a.attrelid = t.oid AND a.attname = c.column_name
        WHERE c.table_schema = 'public' AND c.is_generated = 'NEVER' AND c.data_type = ANY($1)
        ORDER BY c.table_name, c.ordinal_position
        """,
        list(_secretColumnTypes),
    )
    changed = 0
    async with conn.transaction():
        # Triggers would treat the rewritten rows as edits.
        await conn.execute("SET LOCAL session_replication_role = replica")
        for column in columns:
            table, name = _quoted(column["table_name"]), _quoted(column["column_name"])
            rows = await conn.fetch(
                f"SELECT ctid::text AS place, {name}::text AS value FROM {table} WHERE {name}::text LIKE '%gAAAAA%'"
            )
            updates = []
            for row in rows:
                value = _swapTokens(row["value"], old, new)
                if value != row["value"]:
                    updates.append((row["place"], value))
            if updates:
                await conn.executemany(
                    f"UPDATE {table} SET {name} = $2::text::{column['type']} WHERE ctid = $1::text::tid", updates
                )
                changed += len(updates)
    return changed


async def _prepare(database: str, backup: OpenedBackup) -> None:
    """Secrets and statistics of the updated database, the last steps before it goes live."""
    conn = await _connect(database)
    try:
        if backup.secretKey is not None:
            await reencryptSecrets(conn, backup.secretKey, settings.SECRET_KEY)
        await conn.execute("ANALYZE")
    finally:
        await conn.close()


async def swapDatabases(live: str, loading: str, replaced: str) -> None:
    """
    Give the loaded database the live one's name in one transaction, so there is always a database
    under that name. A rename waits for the other connections to end and keeps new ones waiting, so
    the connections still open are ended from a second connection until it goes through.
    """
    renaming = await _connect(MAINTENANCE_DATABASE)
    ending = await _connect(MAINTENANCE_DATABASE)

    async def endConnections() -> None:
        while True:
            await ending.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = ANY($1::text[])",
                [live, loading],
            )
            await asyncio.sleep(DISCONNECT_INTERVAL_SECONDS)

    task = asyncio.create_task(endConnections())
    try:
        async with renaming.transaction():
            await renaming.execute(f"ALTER DATABASE {_quoted(live)} RENAME TO {_quoted(replaced)}")
            await renaming.execute(f"ALTER DATABASE {_quoted(loading)} RENAME TO {_quoted(live)}")
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await ending.close()
        await renaming.close()


async def replaceDatabase(live: str, backup: OpenedBackup, onPhase) -> None:
    """Load, update, check and swap in a backup. The live database is untouched until the swap."""
    loading, replaced = live + LOADING_SUFFIX, live + REPLACED_SUFFIX
    maintenance = await _connect(MAINTENANCE_DATABASE)
    try:
        # Left over from a restore that was cut off.
        await _dropDatabase(maintenance, loading)
        await _dropDatabase(maintenance, replaced)
        await maintenance.execute(f"CREATE DATABASE {_quoted(loading)} TEMPLATE template0")
        try:
            await onPhase(PHASE_LOADING)
            await asyncio.to_thread(_loadDump, backup.zipPath, loading)
            await _checkLoaded(loading)
            await onPhase(PHASE_UPDATING)
            await asyncio.to_thread(_migrate, loading)
            await _prepare(loading, backup)
            await onPhase(PHASE_SWITCHING)
            await swapDatabases(live, loading, replaced)
        except BaseException:
            await _dropDatabase(maintenance, loading)
            raise
        await _dropDatabase(maintenance, replaced)
    except asyncpg.PostgresError as e:
        raise BackupError(f"The database refused the restore. {e}") from e
    finally:
        await maintenance.close()


# Running a restore in the background


async def _setStatus(jobId: str, phase: str, error: Optional[str] = None) -> None:
    client = await getCacheClient()
    if client is not None:
        value = orjson.dumps({"phase": phase, "error": error}).decode()
        await client.set(f"{STATUS_PREFIX}{jobId}", value, ex=STATUS_SECONDS)


async def restoreStatus(jobId: str) -> Optional[Dict[str, Any]]:
    """The phase of a restore, and its error once it failed. None for an unknown one."""
    client = await getCacheClient()
    stored = await client.get(f"{STATUS_PREFIX}{jobId}") if client is not None else None
    return orjson.loads(stored) if stored else None


async def _takeLock(jobId: str) -> bool:
    client = await getCacheClient()
    if client is None:
        raise BackupError("The cache is not reachable, so a restore cannot start")
    return bool(await client.set(RUNNING_KEY, jobId, nx=True, ex=LOCK_SECONDS))


async def _releaseLock() -> None:
    client = await getCacheClient()
    if client is not None:
        await client.delete(RUNNING_KEY)


async def _holdLock() -> None:
    client = await getCacheClient()
    while True:
        await asyncio.sleep(LOCK_SECONDS / 4)
        await client.expire(RUNNING_KEY, LOCK_SECONDS)


async def clearCache() -> None:
    """Remove everything cached or queued for the replaced data."""
    client = await getCacheClient()
    batch: List[str] = []
    async for key in client.scan_iter(count=1000):
        if key.startswith(KEPT_CACHE_PREFIXES):
            continue
        batch.append(key)
        if len(batch) >= 1000:
            await client.unlink(*batch)
            batch = []
    if batch:
        await client.unlink(*batch)


def _stopWorkers() -> None:
    """
    End the running jobs, then the workers. A worker told to stop first finishes the jobs it runs,
    which takes hours for a video conversion, and takes no other work until then. Those jobs also
    belong to the replaced data.
    """
    from app.tasks.celery_app import celery_app

    active = celery_app.control.inspect(timeout=WORKER_ANSWER_SECONDS).active() or {}
    running = [job["id"] for jobs in active.values() for job in jobs]
    if running:
        celery_app.control.revoke(running, terminate=True)
    celery_app.control.shutdown()


async def restartProcesses() -> None:
    """
    Stop the workers and this server, which Docker starts again. Their pooled connections and the
    values they read once at startup belong to the replaced database.
    """
    try:
        await asyncio.to_thread(_stopWorkers)
    except Exception as e:
        logger.warning(f"The workers could not be told to restart. {e}")
    if isRunningInDocker():
        await asyncio.sleep(RESTART_DELAY_SECONDS)
        try:
            os.kill(1, signal.SIGTERM)
        except PermissionError as e:
            logger.warning(f"The server could not restart itself after the restore. {e}")


async def _run(jobId: str, backup: OpenedBackup, workDir: str) -> None:
    holder = asyncio.create_task(_holdLock())
    try:
        from app.db.connection import getPool

        # One more than the kept count, so saving this one never removes the backup being restored.
        pool = await getPool()
        keep = (await database_backup.loadSettings(pool))["keep"]
        await database_backup.createBackup(pool, keep=keep + 1)
        await replaceDatabase(settings.POSTGRES_DB, backup, lambda phase: _setStatus(jobId, phase))
        await clearCache()
        await _setStatus(jobId, PHASE_DONE)
    except Exception as e:
        logger.exception("The restore failed")
        message = str(e) if isinstance(e, BackupError) else "The restore failed. Nothing was changed"
        await _setStatus(jobId, PHASE_FAILED, message)
        return
    finally:
        holder.cancel()
        await _releaseLock()
        shutil.rmtree(workDir, ignore_errors=True)
    await restartProcesses()


async def startRestore(backup: OpenedBackup, workDir: str) -> str:
    """Start a restore in the background and return its id. The restore owns workDir from here on."""
    jobId = secrets.token_urlsafe(24)
    if not await _takeLock(jobId):
        raise BackupError("Another restore is already running")
    await _setStatus(jobId, PHASE_SAVING)
    task = asyncio.create_task(_run(jobId, backup, workDir))
    _running.add(task)
    task.add_done_callback(_running.discard)
    return jobId
