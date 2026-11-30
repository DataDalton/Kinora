"""Helpers for the step 18 review tests.

Each review module runs on a database of its own, migrated to head and dropped when the module
ends, because several of its checks commit through more than one connection. The helpers open
connections and pools on that database and route the application's get_pool to it.
"""

import secrets
import socket
import sys

import asyncpg
import orjson

from app.services.mesh import globalrecords, records
from tests.conftest import TEST_DATABASE, testDatabaseUrl
from tests.integration.conftest import adminExecute, dropDatabase, runAlembic


def h40() -> str:
    """A random info hash."""
    return secrets.token_hex(20)


def freePort() -> int:
    """A loopback port nothing listens on at the moment of the call."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


async def setCodecs(conn: asyncpg.Connection) -> None:
    for typeName in ("jsonb", "json"):
        await conn.set_type_codec(
            typeName, encoder=lambda v: orjson.dumps(v).decode(), decoder=orjson.loads, schema="pg_catalog"
        )


async def connectTo(database: str, timeZone: str = None) -> asyncpg.Connection:
    """A plain connection to a throwaway database with the application's JSON codecs."""
    conn = await asyncpg.connect(testDatabaseUrl(database))
    await setCodecs(conn)
    if timeZone:
        await conn.execute(f"SET TIME ZONE '{timeZone}'")
    return conn


async def makePool(database: str, maxSize: int = 6) -> asyncpg.Pool:
    return await asyncpg.create_pool(testDatabaseUrl(database), min_size=1, max_size=maxSize, init=setCodecs)


def createDatabase(label: str, revision: str = "head") -> str:
    """Create an empty database owned by the session role and migrate it to revision."""
    name = f"{TEST_DATABASE}_rv{label}"
    dropDatabase(name)
    from tests.conftest import TEST_ROLE

    adminExecute("CREATE DATABASE {} OWNER {}", name, TEST_ROLE)
    runAlembic(name, "upgrade", revision)
    return name


def routeGetPool(monkeypatch, pool) -> None:
    """Make every loaded application module that imported get_pool return pool instead of the session pool."""
    from app.db import connection

    async def poolOf():
        return pool

    targets = {connection.getPool}
    for name, module in list(sys.modules.items()):
        if not name.startswith("app.") or module is None:
            continue
        for attribute in ("get_pool", "getPool"):
            if getattr(module, attribute, None) in targets:
                monkeypatch.setattr(module, attribute, poolOf)


class CountingPool:
    """A pool stand-in that opens a fresh connection per acquire and counts how many are held at once."""

    def __init__(self, database: str):
        self.database = database
        self.held = 0
        self.most = 0

    def acquire(self):
        pool = self

        class Held:
            async def __aenter__(self):
                self.conn = await connectTo(pool.database)
                pool.held += 1
                pool.most = max(pool.most, pool.held)
                return self.conn

            async def __aexit__(self, *exc):
                pool.held -= 1
                await self.conn.close()

        return Held()


class OneConnectionPool:
    """A pool stand-in that hands out the same connection, for code that only needs pool.acquire."""

    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        conn = self.conn

        class Held:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *exc):
                return False

        return Held()


class CountingConnection:
    """Forwards to a connection and counts its statements, the array arguments they carry and sums over records."""

    def __init__(self, conn):
        self._conn = conn
        self.statements = 0
        self.arrays = []
        self.recordSums = 0

    def _note(self, query, args):
        self.statements += 1
        text = " ".join(str(query).split()).upper()
        if "SUM(" in text and "FROM MESH_GLOBAL_RECORDS" in text:
            self.recordSums += 1
        for arg in args:
            if isinstance(arg, (list, tuple)):
                self.arrays.append(len(arg))

    def __getattr__(self, name):
        attribute = getattr(self._conn, name)
        if name in ("fetch", "fetchrow", "fetchval", "execute", "executemany"):

            async def counted(query, *args, **kwargs):
                self._note(query, args)
                return await attribute(query, *args, **kwargs)

            return counted
        return attribute


def globalRecord(identity, kind="malware", body=None, lifetimeSeconds=None):
    """A global mesh record signed by identity. The default is a malware report on a random hash."""
    return records.build(
        globalrecords.GLOBAL_MESH_UID,
        kind,
        identity.publicKey,
        body or {"info_hash": h40(), "reason": "executable"},
        identity.sign,
        lifetimeSeconds=lifetimeSeconds,
    )


def dropReviewDatabase(name: str) -> None:
    dropDatabase(name)
