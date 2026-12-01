"""Throwaway Postgres database, role and API client for the integration tests.

The session creates one role and one database named after the session tag, runs alembic
upgrade head on it and drops both at the end, also when tests fail. Migration tests take
extra databases from the scratchDatabase factory, owned by the same role and dropped after
each test. The application pool and cache client are closed before anything is dropped.
"""

import os
import subprocess
import sys
from datetime import datetime, timezone

import psycopg
import pytest
from psycopg import sql

from tests.conftest import (
    ADMIN_DSN,
    SESSION_TAG,
    TEST_DATABASE,
    TEST_PASSWORD,
    TEST_PREFIX,
    TEST_ROLE,
    activeSessionTags,
    testDatabaseUrl,
)

BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def adminExecute(statement: str, *identifiers: str) -> None:
    """Run one statement on the maintenance database as the superuser, with identifiers quoted in place of {}."""
    with psycopg.connect(ADMIN_DSN, autocommit=True) as conn:
        conn.execute(sql.SQL(statement).format(*[sql.Identifier(name) for name in identifiers]))


def adminFetchValue(query: str, *params):
    with psycopg.connect(ADMIN_DSN, autocommit=True) as conn:
        row = conn.execute(query, params).fetchone()
        return row[0] if row else None


def dropDatabase(name: str) -> None:
    adminExecute("DROP DATABASE IF EXISTS {} WITH (FORCE)", name)


def runAlembic(database: str, *arguments: str) -> str:
    """Run alembic against a throwaway database in a subprocess and return its output. Raises on a failed command."""
    environment = dict(os.environ, DATABASE_URL=testDatabaseUrl(database), PYTHONPATH=BACKEND_ROOT)
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *arguments],
        cwd=BACKEND_ROOT,
        env=environment,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"alembic {' '.join(arguments)} failed on {database}\n{result.stdout}\n{result.stderr}")
    return result.stdout + result.stderr


def leftoverCounts() -> tuple[int, int]:
    """Number of databases and roles this session created that still exist."""
    pattern = f"%{SESSION_TAG}%"
    databases = adminFetchValue("SELECT count(*) FROM pg_database WHERE datname LIKE %s", pattern)
    roles = adminFetchValue("SELECT count(*) FROM pg_roles WHERE rolname LIKE %s", pattern)
    return databases, roles


def _dropEverything() -> None:
    with psycopg.connect(ADMIN_DSN, autocommit=True) as conn:
        names = [
            row[0]
            for row in conn.execute("SELECT datname FROM pg_database WHERE datname LIKE %s", (f"%{SESSION_TAG}%",))
        ]
    for name in names:
        dropDatabase(name)
    adminExecute("DROP ROLE IF EXISTS {}", TEST_ROLE)


def sessionTagOf(name: str) -> str:
    """The session tag in the name of a throwaway database or role, the hex right after the prefix."""
    return name[len(TEST_PREFIX) :].split("_", 1)[0]


def _dropStaleSessions() -> None:
    """
    Drop the databases and roles of sessions that no longer run. A session killed before its
    teardown leaves them behind, and it no longer holds a Dragonfly index lock once that lock expires.
    """
    running = activeSessionTags() | {SESSION_TAG}
    pattern = TEST_PREFIX.replace("_", r"\_") + "%"
    with psycopg.connect(ADMIN_DSN, autocommit=True) as conn:
        databases = [
            row[0] for row in conn.execute("SELECT datname FROM pg_database WHERE datname LIKE %s", (pattern,))
        ]
        roles = [row[0] for row in conn.execute("SELECT rolname FROM pg_roles WHERE rolname LIKE %s", (pattern,))]
    for name in databases:
        if sessionTagOf(name) not in running:
            dropDatabase(name)
    for name in roles:
        if sessionTagOf(name) not in running:
            adminExecute("DROP ROLE IF EXISTS {}", name)


@pytest.fixture(scope="session", autouse=True)
def testDatabase():
    """
    Drop what killed sessions left behind, then create the session role and database, migrate it to
    head, and drop both when the session ends.
    """
    _dropStaleSessions()
    _dropEverything()
    adminExecute(f"CREATE ROLE {{}} LOGIN PASSWORD '{TEST_PASSWORD}'", TEST_ROLE)
    try:
        adminExecute("CREATE DATABASE {} OWNER {}", TEST_DATABASE, TEST_ROLE)
        runAlembic(TEST_DATABASE, "upgrade", "head")
        yield TEST_DATABASE
    finally:
        _closeApplicationClients()
        _dropEverything()


def _closeApplicationClients() -> None:
    """Drop any pool left open by a session that stopped early, so the database drop does not wait on it."""
    from app.core import cache
    from app.db import connection

    if connection._pool is not None:
        try:
            connection._pool.terminate()
        except Exception:
            pass
        connection._pool = None
    cache.cacheClient = None


def pytest_sessionfinish(session, exitstatus):
    """Second line of cleanup for a session stopped before fixture teardown ran."""
    try:
        _dropEverything()
    except Exception:
        pass


@pytest.fixture
def scratchDatabase():
    """Factory for extra empty databases owned by the session role. Each one is dropped after the test."""
    created = []

    def make(label: str) -> str:
        name = f"{TEST_DATABASE}_{label}"
        dropDatabase(name)
        adminExecute("CREATE DATABASE {} OWNER {}", name, TEST_ROLE)
        created.append(name)
        return name

    yield make
    for name in created:
        dropDatabase(name)


@pytest.fixture(scope="session")
async def pool(testDatabase):
    """The application's own pool, checked to point at the throwaway database before any test uses it."""
    from app.db import get_pool

    applicationPool = await get_pool()
    current = await applicationPool.fetchval("SELECT current_database()")
    assert current == TEST_DATABASE, f"the application pool reached {current}"
    yield applicationPool
    await _closeAsyncClients()


async def _closeAsyncClients() -> None:
    from app.core.cache import closeCacheClient
    from app.db import close_pool

    await close_pool()
    try:
        await closeCacheClient()
    except Exception:
        pass


@pytest.fixture
async def conn(pool):
    async with pool.acquire() as connection:
        yield connection


@pytest.fixture(scope="session")
async def adminUser(pool):
    """A real user row holding every permission, returned as the schema the auth dependency produces."""
    from app.schemas.user import UserWithPermissions

    userId = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('test-admin', NULL, true) "
        "ON CONFLICT (username) DO UPDATE SET is_active = true RETURNING id"
    )
    from app.core.permissions import expandPermissions

    # system.admin expands to every permission app.core.permissions defines.
    permissions = sorted(expandPermissions({"system.admin"}))
    now = datetime.now(timezone.utc)
    return UserWithPermissions(
        id=userId, username="test-admin", is_active=True, permissions=permissions, created_at=now, updated_at=now
    )


@pytest.fixture
async def apiClient(adminUser):
    """httpx client bound to the FastAPI app in process, signed in as the admin user."""
    import httpx

    from app.api.v1.endpoints.auth import get_current_user
    from app.main import app

    async def currentUser():
        return adminUser

    app.dependency_overrides[get_current_user] = currentUser
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://kinora.test/api/v1") as client:
        yield client
    app.dependency_overrides.pop(get_current_user, None)


@pytest.fixture
async def anonymousClient(pool):
    """httpx client bound to the FastAPI app with no credentials."""
    import httpx

    from app.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://kinora.test/api/v1") as client:
        yield client
