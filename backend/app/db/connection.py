"""
Database connection pool management with PgBouncer support.

Connections go through PgBouncer (port 6432) in transaction pooling mode
for maximum performance. Migrations run directly against PostgreSQL.
"""

from typing import Optional, AsyncGenerator, Union
from contextlib import asynccontextmanager
import asyncpg
import orjson
import os

from fastapi import Depends
from starlette.requests import HTTPConnection

_pool: Optional[asyncpg.Pool] = None

# Longest wait for a free pool connection in the API process, where a person waits for the answer.
API_ACQUIRE_TIMEOUT_SECONDS = 30.0
# Longest wait in every other process, where jobs queue for the pool behind long work.
WORKER_ACQUIRE_TIMEOUT_SECONDS = 600.0


class PoolTimeout(TimeoutError):
    """No database connection became free in time. The API answers it with 503."""


class BoundedPool(asyncpg.Pool):
    """
    A pool that gives up on a connection after acquireTimeout seconds. Every way of taking a
    connection goes through _acquire, so none of them waits without an end.
    """

    __slots__ = ()
    acquireTimeout = WORKER_ACQUIRE_TIMEOUT_SECONDS

    async def _acquire(self, timeout):
        limit = self.acquireTimeout if timeout is None else timeout
        try:
            return await super()._acquire(limit)
        except TimeoutError as error:
            raise PoolTimeout(f"No database connection became free within {limit:g} seconds") from error


class ApiPool(BoundedPool):
    """The API process's pool, which gives up sooner."""

    __slots__ = ()
    acquireTimeout = API_ACQUIRE_TIMEOUT_SECONDS


def getDsn() -> str:
    """Build DSN pointing to PgBouncer (port 6432), not PostgreSQL directly.

    Reads through settings so the password resolves from the secrets file when present
    (Docker) and PgBouncer host/port reflect the environment auto-detection.
    """
    from app.core.config import settings

    return (
        f"postgresql://{settings.POSTGRES_USER}:{settings.POSTGRES_PASSWORD}"
        f"@{settings.PGBOUNCER_HOST}:{settings.PGBOUNCER_PORT}/{settings.POSTGRES_DB}"
    )


def getDirectDsn() -> str:
    """Build DSN for direct PostgreSQL connection (for migrations).

    Reads through settings, which computes DATABASE_URL from the secrets-file password.
    """
    from app.core.config import settings

    return settings.DATABASE_URL


async def initPool(poolClass: type = BoundedPool) -> asyncpg.Pool:
    """Initialize connection pool to PgBouncer.

    Pool settings are minimal since PgBouncer handles connection management.
    PgBouncer in transaction mode returns connections after each transaction,
    so we use statementCacheSize=0 to avoid prepared statement issues.
    poolClass sets how long a caller waits for a connection.
    """
    global _pool
    dsn = getDsn()

    pool = await asyncpg.create_pool(
        dsn,
        min_size=5,
        max_size=20,
        command_timeout=60,
        # Disable prepared statements - required for transaction pooling mode
        statement_cache_size=0,
        # Disable SSL - PgBouncer handles connections without SSL locally
        ssl=False,
        init=_setupConnection,
        reset=_resetPooledConnection,
    )
    # create_pool has no option for the pool class. The subclasses add no fields.
    pool.__class__ = poolClass
    _pool = pool
    return _pool


async def _resetPooledConnection(conn: asyncpg.Connection) -> None:
    """Roll back a transaction left open before a connection goes back to the pool.

    asyncpg's default reset sends a query on every release to clear session state such as
    advisory locks, cursors, LISTEN and SET values. Through PgBouncer in transaction mode no
    session state outlives a transaction, since the next transaction may run on another server
    connection, and work that needs it uses connectDirect. Skipping that query saves a round
    trip to the database on every request.
    """
    if conn.is_in_transaction():
        await conn.execute("ROLLBACK")


async def initDirectPool(
    maxSize: int, statementTimeoutSeconds: int, applicationName: str, commandTimeout: float = 60
) -> asyncpg.Pool:
    """Initialize this process's pool directly against PostgreSQL instead of PgBouncer.

    For a process whose load must stay apart from the application's PgBouncer pool, such
    as the mesh node. Its connections never take a PgBouncer server slot from the API or
    the workers, the size limit bounds how many queries it runs at once, and the statement
    timeout ends any single query that runs too long. get_pool returns this pool afterward.
    """
    global _pool
    _pool = await asyncpg.create_pool(
        getDirectDsn(),
        min_size=1,
        max_size=maxSize,
        command_timeout=commandTimeout,
        ssl=False,
        init=_setupConnection,
        server_settings={
            "application_name": applicationName,
            "statement_timeout": str(statementTimeoutSeconds * 1000),
            # A transaction left open by a stuck task is ended so it cannot hold locks.
            "idle_in_transaction_session_timeout": str(statementTimeoutSeconds * 2000),
        },
    )
    return _pool


async def connectDirect(applicationName: str, statementTimeoutSeconds: int) -> asyncpg.Connection:
    """One connection straight to PostgreSQL, outside every pool.

    For work that holds session level state across transactions, such as a session advisory
    lock. PgBouncer in transaction mode may run each transaction on a different server
    connection, so a lock taken through it can be released on the wrong one and stay held.
    """
    conn = await asyncpg.connect(
        getDirectDsn(),
        ssl=False,
        server_settings={
            "application_name": applicationName,
            "statement_timeout": str(statementTimeoutSeconds * 1000),
            "idle_in_transaction_session_timeout": str(statementTimeoutSeconds * 2000),
        },
    )
    await _setupConnection(conn)
    return conn


async def _setupConnection(conn: asyncpg.Connection) -> None:
    """Register the orjson JSON codecs once when the pool opens a connection.

    This runs as the pool's init hook. As a setup hook it would run on every checkout, and
    registering a codec clears the connection's type cache, so every query returning an
    array column would repeat asyncpg's catalog lookup.
    """
    await conn.set_type_codec(
        "jsonb", encoder=lambda v: orjson.dumps(v).decode("utf-8"), decoder=orjson.loads, schema="pg_catalog"
    )
    await conn.set_type_codec(
        "json", encoder=lambda v: orjson.dumps(v).decode("utf-8"), decoder=orjson.loads, schema="pg_catalog"
    )


async def getPool() -> asyncpg.Pool:
    """Return the connection pool, raising if not initialized."""
    global _pool
    if _pool is None:
        _pool = await initPool()
    return _pool


@asynccontextmanager
async def getConnection() -> AsyncGenerator[asyncpg.Connection, None]:
    """Acquire a connection from the pool."""
    pool = await getPool()
    async with pool.acquire() as conn:
        yield conn


async def getDb(request: HTTPConnection) -> AsyncGenerator[asyncpg.Connection, None]:
    """
    FastAPI dependency for database connections. The connection is also kept on the request, so
    dependencies resolved after it, such as the signed-in user, reuse it instead of taking another.
    """
    async with getConnection() as conn:
        request.state.dbConnection = conn
        try:
            yield conn
        finally:
            request.state.dbConnection = None


async def requestDb(request: Optional[HTTPConnection]) -> Union[asyncpg.Connection, asyncpg.Pool]:
    """
    The connection the request already holds, or else the pool, whose single statements each take
    a connection only while they run. Dependencies use it to read without holding a connection for
    the rest of the request. A direct call without a request gets the pool.
    """
    held = getattr(request.state, "dbConnection", None) if request is not None else None
    return held if held is not None else await getPool()


@asynccontextmanager
async def oneConnection(db) -> AsyncGenerator[asyncpg.Connection, None]:
    """
    One connection for work that has to run on a single connection, such as a transaction. db is a
    connection, which is used as it is, or the pool, which lends one for the block only.
    """
    if isinstance(db, asyncpg.Pool):
        async with db.acquire() as conn:
            yield conn
    else:
        yield db


class ConnectionLease:
    """
    A request's pool connection that can go back to the pool while the request does slow work,
    such as a provider call or a file probe. conn is the connection to use now.
    """

    def __init__(self, conn: asyncpg.Connection):
        self.conn = conn

    async def release(self) -> None:
        """Give the connection back early. Releasing one that is already back does nothing."""
        await (await getPool()).release(self.conn)

    async def acquire(self) -> asyncpg.Connection:
        """Take a connection again after release. It goes back when the request ends."""
        self.conn = await (await getPool()).acquire()
        return self.conn

    @asynccontextmanager
    async def released(self) -> AsyncGenerator[asyncpg.Pool, None]:
        """
        Run a block without holding a connection, then take one again as conn. The block gets the
        pool for the short queries it makes.
        """
        await self.release()
        yield await getPool()
        await self.acquire()


async def getLease(conn: asyncpg.Connection = Depends(getDb)) -> AsyncGenerator[ConnectionLease, None]:
    """
    FastAPI dependency for a handler that gives its connection back during slow work. It leases
    the connection the request's other dependencies used, which are done with it by then.
    """
    lease = ConnectionLease(conn)
    try:
        yield lease
    finally:
        await lease.release()


async def closePool() -> None:
    """Close the connection pool on shutdown."""
    global _pool
    if _pool:
        await _pool.close()
        _pool = None


def terminatePool() -> None:
    """End every pool connection at once without waiting, for when the database cannot be reached."""
    global _pool
    if _pool:
        _pool.terminate()
        _pool = None


async def getStatementDb() -> asyncpg.Pool:
    """
    FastAPI dependency for a handler whose queries are single statements with no transaction, lock or
    session setting. Each statement takes a pool connection only while it runs, so the handler holds
    none while it waits on a download client, provider or subprocess.
    """
    return await getPool()


# Aliases for backwards compatibility with existing code
get_pool = getPool
get_db = getDb
init_pool = initPool
close_pool = closePool
get_lease = getLease
get_statement_db = getStatementDb
