"""
Admin database access and backup/restore.

Read-only browsing of the PostgreSQL tables, the current database connection details, and the
backups with their download and restore. Every endpoint requires the system.admin permission,
except the progress of a restore, which is read by its unguessable id while accounts are replaced.
Table and column names are always validated against the live schema before use, so there is no SQL
injection surface in the browser.
"""

import asyncio
import datetime
import decimal
import functools
import json
import os
import shutil
import tempfile
import uuid
from typing import Any, Dict, List, Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File, Form, status
from pydantic import BaseModel, Field

from app.db import get_db, get_statement_db
from app.db.listing import MAX_OFFSET, containsPattern
from app.core.config import settings
from app.core.temporary_file import TemporaryFileResponse
from app.api.v1.endpoints.auth import require_admin
from app.schemas.user import PASSWORD_MAX_LENGTH, PASSWORD_MIN_LENGTH, UserWithPermissions
from app.services import database_backup, database_restore

router = APIRouter()


def _json_safe(value: Any) -> Any:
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
        return [_json_safe(v) for v in value]
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    return str(value)


async def _list_table_names(conn: asyncpg.Connection) -> List[str]:
    """All base table names in the public schema."""
    rows = await conn.fetch(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' "
        "ORDER BY table_name"
    )
    return [r["table_name"] for r in rows]


async def _column_names(conn: asyncpg.Connection, table: str) -> List[str]:
    """Ordered column names for a public-schema table."""
    rows = await conn.fetch(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = $1 ORDER BY ordinal_position",
        table,
    )
    return [r["column_name"] for r in rows]


@router.get("/database/info")
async def database_info(
    current_user: UserWithPermissions = Depends(require_admin),
):
    """
    Current database connection details, so an admin can connect with an external tool.
    The password is the live value (generated or default). Connect from this machine on
    the localhost-bound port, or from your server's address if you exposed it.
    """
    return {
        "host": settings.POSTGRES_HOST,
        "port": settings.POSTGRES_PORT,
        "database": settings.POSTGRES_DB,
        "user": settings.POSTGRES_USER,
        "password": settings.POSTGRES_PASSWORD,
        "connection_string": (
            f"postgresql://{settings.POSTGRES_USER}:{settings.POSTGRES_PASSWORD}"
            f"@localhost:{settings.POSTGRES_PORT}/{settings.POSTGRES_DB}"
        ),
    }


@functools.cache
def _alembic_head_revision() -> Optional[str]:
    """
    The latest migration revision defined in the app, read from the alembic scripts. Reading
    them parses every migration, and they only change with a new release, so the result is kept
    for the life of the process.
    """
    try:
        import app as app_pkg
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        alembic_dir = os.path.join(os.path.dirname(app_pkg.__file__), "alembic")
        cfg = Config()
        cfg.set_main_option("script_location", alembic_dir)
        return ScriptDirectory.from_config(cfg).get_current_head()
    except Exception:
        return None


@router.get("/database/overview")
async def database_overview(
    current_user: UserWithPermissions = Depends(require_admin),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    High level database facts: server version, on-disk size, table count, and the
    Alembic migration revision the schema is on versus the latest defined revision.
    """
    postgres_version = await conn.fetchval("SHOW server_version")
    # One size reading, since each walks the database's files on disk.
    size = await conn.fetchrow(
        "SELECT size, pg_size_pretty(size) AS pretty FROM (SELECT pg_database_size(current_database()) AS size) s"
    )
    size_bytes, size_pretty = size["size"], size["pretty"]
    table_count = await conn.fetchval(
        "SELECT count(*) FROM pg_class c "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind = 'r'"
    )

    current_revision = None
    try:
        current_revision = await conn.fetchval("SELECT version_num FROM alembic_version LIMIT 1")
    except Exception:
        current_revision = None

    head_revision = _alembic_head_revision()

    return {
        "postgres_version": postgres_version,
        "database_size": size_pretty,
        "database_size_bytes": size_bytes,
        "table_count": table_count,
        "alembic_current": current_revision,
        "alembic_head": head_revision,
        "up_to_date": bool(head_revision is not None and current_revision == head_revision),
    }


@router.get("/database/tables")
async def list_tables(
    current_user: UserWithPermissions = Depends(require_admin),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    List all tables with row count and on-disk size. Counts come from the
    planner statistics in one catalog query rather than a COUNT(*) per table,
    which scans large tables on every page load. Tables never analyzed yet
    (reltuples = -1) fall back to an exact count.
    """
    rows = await conn.fetch("""
        SELECT c.relname AS table_name,
               c.reltuples::bigint AS estimated_rows,
               pg_total_relation_size(c.oid) AS size_bytes,
               pg_size_pretty(pg_total_relation_size(c.oid)) AS size_pretty
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind = 'r'
        ORDER BY c.relname
        """)
    tables = []
    for r in rows:
        name = r["table_name"]
        count = r["estimated_rows"]
        if count < 0:
            # Table names come from the system catalog, quote them for the count query.
            quoted = '"' + name.replace('"', '""') + '"'
            count = await conn.fetchval(f"SELECT COUNT(*) FROM {quoted}")
        tables.append(
            {
                "name": name,
                "row_count": count,
                "size_bytes": r["size_bytes"],
                "size_pretty": r["size_pretty"],
            }
        )
    return {"tables": tables}


@router.get("/database/tables/{table}")
async def table_rows(
    table: str,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0, le=MAX_OFFSET),
    order_by: Optional[str] = None,
    order_dir: str = Query("asc", pattern="^(?i)(asc|desc)$"),
    search: Optional[str] = Query(None, max_length=200),
    filters: Optional[str] = Query(None, max_length=2000),
    with_total: bool = Query(True),
    current_user: UserWithPermissions = Depends(require_admin),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Paginated rows of a single table (read-only). The table, order-by, and filter
    columns are validated against the live schema and quoted, so names cannot
    inject SQL, and every value is a bind parameter.

    search matches case-insensitively against every column (values are compared
    as text, so numbers, dates, and JSON all match). filters is a JSON object of
    column name to value, each matched the same way and combined with AND.
    total reflects the filtered count so pagination follows the filtered set.
    With with_total false the count query is skipped and total is null, used by
    infinite scrolling to count once on the first page rather than per page.
    """
    valid_tables = await _list_table_names(conn)
    if table not in valid_tables:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Table not found")

    columns = await _column_names(conn, table)
    quoted_table = f'"{table}"'

    # Without an ORDER BY, PostgreSQL gives no row-order guarantee, so pages could
    # repeat or skip rows as the table changes. Default to the first column (the
    # primary key in this schema) for stable pagination.
    if order_by:
        if order_by not in columns:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown order column")
        direction = "DESC" if order_dir.lower() == "desc" else "ASC"
        order_clause = f' ORDER BY "{order_by}" {direction}'
    else:
        order_clause = f' ORDER BY "{columns[0]}"' if columns else ""

    where_parts: List[str] = []
    params: List[Any] = []

    if search and search.strip():
        params.append(containsPattern(search.strip()))
        placeholder = f"${len(params)}"
        any_column = " OR ".join(f'CAST("{c}" AS TEXT) ILIKE {placeholder}' for c in columns)
        where_parts.append(f"({any_column})")

    if filters:
        try:
            parsed_filters = json.loads(filters)
        except json.JSONDecodeError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="filters must be JSON")
        if not isinstance(parsed_filters, dict):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="filters must be a JSON object of column to value",
            )
        for column, value in parsed_filters.items():
            if column not in columns:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unknown filter column: {column}")
            if value is None or str(value).strip() == "":
                continue
            params.append(containsPattern(str(value).strip()))
            where_parts.append(f'CAST("{column}" AS TEXT) ILIKE ${len(params)}')

    where_clause = f" WHERE {' AND '.join(where_parts)}" if where_parts else ""

    total = None
    if with_total:
        total = await conn.fetchval(f"SELECT count(*) FROM {quoted_table}{where_clause}", *params)

    params.append(limit)
    limit_placeholder = f"${len(params)}"
    params.append(offset)
    offset_placeholder = f"${len(params)}"
    rows = await conn.fetch(
        f"SELECT * FROM {quoted_table}{where_clause}{order_clause} "
        f"LIMIT {limit_placeholder} OFFSET {offset_placeholder}",
        *params,
    )

    return {
        "table": table,
        "columns": columns,
        "rows": [{k: _json_safe(v) for k, v in dict(r).items()} for r in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


class BackupSettingsUpdate(BaseModel):
    enabled: Optional[bool] = None
    keep: Optional[int] = None


async def _backupOverview(conn: asyncpg.Connection) -> Dict[str, Any]:
    return {
        **await database_backup.loadSettings(conn),
        "keep_choices": list(database_backup.KEEP_CHOICES),
        "folder": database_backup.backupDir(),
        "backups": database_backup.listBackups(),
    }


@router.get("/backups")
async def list_backups(
    current_user: UserWithPermissions = Depends(require_admin),
    conn: asyncpg.Connection = Depends(get_db),
):
    """The scheduled backup settings and the stored backups, newest first."""
    return await _backupOverview(conn)


@router.put("/backups/settings")
async def update_backup_settings(
    body: BackupSettingsUpdate,
    current_user: UserWithPermissions = Depends(require_admin),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Turn scheduled backups on or off and set how many are kept. Older backups are removed at once."""
    try:
        saved = await database_backup.saveSettings(conn, body.enabled, body.keep)
    except database_backup.BackupError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    if body.keep is not None:
        database_backup.pruneBackups(saved["keep"])
    return await _backupOverview(conn)


@router.post("/backups", status_code=status.HTTP_201_CREATED)
async def create_backup(
    current_user: UserWithPermissions = Depends(require_admin),
    conn: asyncpg.Pool = Depends(get_statement_db),
):
    """Write a backup now into the backup folder. No connection is held while pg_dump runs."""
    try:
        created = await database_backup.createBackup(conn)
    except database_backup.BackupError as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))
    return {**created, **await _backupOverview(conn)}


class BackupDownload(BaseModel):
    password: str = Field(..., min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)
    # A stored backup, or None for a new one of the current data.
    name: Optional[str] = None


@router.post("/backups/download")
async def download_backup(
    body: BackupDownload,
    current_user: UserWithPermissions = Depends(require_admin),
    conn: asyncpg.Pool = Depends(get_statement_db),
):
    """
    A backup as one file encrypted under the password. It also holds the key that opens the saved
    passwords, so it restores on another machine. No connection is held while pg_dump runs.
    """
    workDir = tempfile.mkdtemp(prefix="kinora-download-")
    try:
        made = await database_backup.writeDownload(conn, workDir, body.password, body.name)
    except BaseException as e:
        shutil.rmtree(workDir, ignore_errors=True)
        if isinstance(e, database_backup.BackupError):
            code = status.HTTP_404_NOT_FOUND if str(e) == "Unknown backup" else status.HTTP_500_INTERNAL_SERVER_ERROR
            raise HTTPException(status_code=code, detail=str(e))
        raise
    return TemporaryFileResponse(
        made["path"], workDir, media_type="application/octet-stream", filename=made["filename"]
    )


@router.post("/backups/restore", status_code=status.HTTP_202_ACCEPTED)
async def restore_backup(
    file: Optional[UploadFile] = File(None),
    password: str = Form("", max_length=PASSWORD_MAX_LENGTH),
    name: Optional[str] = Form(None),
    confirm: bool = Form(False),
    current_user: UserWithPermissions = Depends(require_admin),
):
    """
    Start restoring a downloaded backup with its password, or a stored one by name. Everything in
    the database is replaced, so confirm must be true. Returns the id its progress is read by.
    """
    if not confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Restore replaces the current data. Set confirm=true to proceed.",
        )
    if (file is None) == (name is None):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Choose one backup to restore")
    workDir = tempfile.mkdtemp(prefix="kinora-restore-")
    try:
        if file is not None:
            opened = await asyncio.to_thread(database_restore.openBackup, file.file, password, workDir)
        else:
            opened = await asyncio.to_thread(database_restore.checkZip, database_backup.backupPath(name))
        jobId = await database_restore.startRestore(opened, workDir)
    except BaseException as e:
        shutil.rmtree(workDir, ignore_errors=True)
        if isinstance(e, database_backup.BackupError):
            code = status.HTTP_404_NOT_FOUND if str(e) == "Unknown backup" else status.HTTP_400_BAD_REQUEST
            raise HTTPException(status_code=code, detail=str(e))
        raise
    return {"id": jobId}


@router.get("/backups/restore/{jobId}")
async def restore_progress(jobId: str):
    """
    The phase of a restore. It takes no sign-in, since the restore replaces the accounts, and the
    random id is known only to the administrator who started it.
    """
    state = await database_restore.restoreStatus(jobId)
    if state is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown restore")
    return state


@router.delete("/backups/{name}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_backup(
    name: str,
    current_user: UserWithPermissions = Depends(require_admin),
):
    """Remove a stored backup."""
    try:
        database_backup.deleteBackup(name)
    except database_backup.BackupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
