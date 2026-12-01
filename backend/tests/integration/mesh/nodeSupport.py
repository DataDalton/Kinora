"""In-process mesh nodes for the node tests, each with its own throwaway database.

The application reaches its database through app.db.get_pool and app.db.connection.getDirectDsn,
which are process wide. Several nodes run in one process here, so both are replaced with versions
that read the database of the node whose task is running from a context variable. Every task a
node starts, including the handlers of its listening socket, inherits that context, and code
running outside any node falls through to the session database as before. Log records are
sorted to nodes the same way.
"""

import asyncio
import contextvars
import logging
import secrets
import ssl
import sys
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional

import asyncpg

from app.db import connection
from app.services.mesh import protocol
from app.services.mesh.identity import Identity
from tests.conftest import REDIS_INDEX, testDatabaseUrl

# Loopback ports the node tests may listen on. They sit below the ephemeral range, so no outgoing
# connection of this container can hold one when a node starts listening on it. Each session takes
# the block of its claimed Dragonfly index, which no parallel session shares.
PORT_BLOCK_SIZE = 100
PORT_RANGE = range(30000 + REDIS_INDEX * PORT_BLOCK_SIZE, 30000 + (REDIS_INDEX + 1) * PORT_BLOCK_SIZE)
EPHEMERAL_RANGE_PATH = "/proc/sys/net/ipv4/ip_local_port_range"
# The logger every mesh node module writes to.
MESH_LOGGER = "kinora.mesh"


@dataclass
class NodeDatabase:
    name: str
    pool: asyncpg.Pool
    dsn: str


currentDatabase: contextvars.ContextVar[Optional[NodeDatabase]] = contextvars.ContextVar(
    "currentDatabase", default=None
)


def installContextualDatabase(monkeypatch) -> None:
    """Point every reference to get_pool and getDirectDsn at versions that follow currentDatabase."""
    originalPool = connection.getPool
    originalDsn = connection.getDirectDsn

    async def contextualPool():
        database = currentDatabase.get()
        if database is not None:
            return database.pool
        return await originalPool()

    def contextualDsn():
        database = currentDatabase.get()
        if database is not None:
            return database.dsn
        return originalDsn()

    replacements = {id(originalPool): contextualPool, id(originalDsn): contextualDsn}
    for moduleName, module in list(sys.modules.items()):
        if module is None or not (moduleName == "app" or moduleName.startswith("app.")):
            continue
        for attribute, value in list(vars(module).items()):
            replacement = replacements.get(id(value))
            if replacement is not None:
                monkeypatch.setattr(module, attribute, replacement)


class NodeLog(logging.Handler):
    """Keeps the log lines written while a given node's context is current."""

    def __init__(self, database: NodeDatabase):
        super().__init__(logging.DEBUG)
        self.database = database
        self.lines: List[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        if currentDatabase.get() is self.database:
            self.lines.append(record.getMessage())

    def text(self, start: int = 0) -> str:
        return "\n".join(self.lines[start:])


async def setupCodecs(conn: asyncpg.Connection) -> None:
    await connection._setupConnection(conn)


def inEphemeralRange(port: int) -> bool:
    """True when outgoing connections of this container may take the port as their local port."""
    try:
        with open(EPHEMERAL_RANGE_PATH) as source:
            low, high = (int(value) for value in source.read().split())
    except OSError, ValueError:
        return False
    return low <= port <= high


class InProcessNode:
    """One mesh node running as tasks in this process against its own database."""

    def __init__(self, label: str, database: str, port: int, identity: Identity, **options: Any):
        assert port in PORT_RANGE, f"node port {port} is outside the test range"
        assert not inEphemeralRange(port), f"node port {port} is inside this container's ephemeral port range"
        self.label = label
        self.databaseName = database
        self.port = port
        self.identity = identity
        self.options = options
        self.database: Optional[NodeDatabase] = None
        self.conn: Optional[asyncpg.Connection] = None
        self.log: Optional[NodeLog] = None
        self.node = None
        self.task: Optional[asyncio.Task] = None
        self.previousLevel = logging.NOTSET

    async def open(self) -> None:
        dsn = testDatabaseUrl(self.databaseName)
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=8, init=setupCodecs)
        self.database = NodeDatabase(self.databaseName, pool, dsn)
        self.conn = await asyncpg.connect(dsn)
        await setupCodecs(self.conn)
        self.log = NodeLog(self.database)
        meshLogger = logging.getLogger(MESH_LOGGER)
        self.previousLevel = meshLogger.level
        meshLogger.setLevel(logging.INFO)
        meshLogger.addHandler(self.log)
        await self.installIdentity()

    async def installIdentity(self) -> None:
        """Store the identity the way the API does, so the node loads it with loadIdentity."""
        from cryptography.hazmat.primitives import serialization

        from app.core.security import encrypt_value

        raw = self.identity.privateKey.private_bytes(
            serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
        ).hex()
        await self.conn.execute(
            "UPDATE mesh_settings SET enabled = TRUE, display_name = $1, public_key = $2, private_key = $3 "
            "WHERE id = 1",
            self.identity.displayName,
            self.identity.publicKey,
            encrypt_value(raw),
        )

    async def start(self) -> None:
        from app.services.mesh.node import MeshNode

        self.node = MeshNode(listenPort=self.port, publicHost="127.0.0.1", **self.options)
        database = self.database

        async def run():
            currentDatabase.set(database)
            await self.node.run()

        self.task = asyncio.create_task(run(), name=f"mesh node {self.label}")

    async def stop(self) -> None:
        if self.task is None:
            return
        self.node.stopping.set()
        try:
            await asyncio.wait_for(asyncio.shield(self.task), 15)
        except TimeoutError, asyncio.CancelledError:
            self.task.cancel()
        except Exception:
            pass
        for task in list(self.node.tasks):
            task.cancel()
        for peer in list(self.node.peers.values()):
            peer.close("the test stopped the node")
        if self.node.server is not None:
            self.node.server.close()
        self.task = None

    async def close(self) -> None:
        await self.stop()
        if self.log is not None:
            meshLogger = logging.getLogger(MESH_LOGGER)
            meshLogger.removeHandler(self.log)
            meshLogger.setLevel(self.previousLevel)
        if self.conn is not None:
            await self.conn.close()
        if self.database is not None:
            await self.database.pool.close()

    async def servesMesh(self, meshId: int) -> bool:
        """True once the running node answers hellos for the mesh, which it picks up on a lifecycle pass."""
        return self.node is not None and any(served[0] == meshId for served in self.node.servedMeshes)

    def logText(self, start: int = 0) -> str:
        return self.log.text(start) if self.log else ""

    def logLength(self) -> int:
        return len(self.log.lines) if self.log else 0


async def waitFor(probe: Callable[[], Awaitable[Any]], timeout: float, interval: float = 0.2) -> Any:
    """Poll probe until it returns a truthy value or the timeout passes, returning the last value."""
    deadline = time.monotonic() + timeout
    value = None
    while time.monotonic() < deadline:
        value = await probe()
        if value:
            return value
        await asyncio.sleep(interval)
    return value


async def activityCount(conn: asyncpg.Connection, event: str, contains: str) -> int:
    return await conn.fetchval(
        "SELECT COUNT(*) FROM mesh_activity WHERE event = $1 AND detail LIKE $2", event, f"%{contains}%"
    )


# A raw protocol client that speaks to a node the way a member or stranger would.


async def rawOpen(port: int, context: Optional[ssl.SSLContext] = None):
    return await asyncio.open_connection(
        "127.0.0.1", port, ssl=context or protocol.clientContext(), server_hostname=""
    )


async def sendFrame(writer: asyncio.StreamWriter, message: Dict[str, Any]) -> None:
    writer.write(protocol.encodeFrame(message))
    await writer.drain()


async def rawHello(port: int, meshUid: str, version: int = protocol.PROTOCOL_VERSION):
    reader, writer = await rawOpen(port)
    nonce = secrets.token_hex(32)
    await sendFrame(writer, {"t": "hello", "v": version, "nonce": nonce, "tag": protocol.helloTag(meshUid, nonce)})
    writer.helloNonce = nonce
    return reader, writer


async def rawAuth(port: int, identity: Identity, meshUid: str, token: Optional[str] = None, badSignature=False):
    """Hello, challenge and auth as identity. Returns the reader, the writer and the node's reply."""
    reader, writer = await rawHello(port, meshUid)
    challenge = await protocol.readFrame(reader)
    if challenge["t"] != "challenge":
        return reader, writer, challenge
    binding = protocol.peerBinding(writer)
    signed = identity.sign(
        protocol.authMessage(meshUid, writer.helloNonce, challenge["nonce"], challenge["key"], binding)
    )
    if badSignature:
        signed = bytes(64)
    await sendFrame(
        writer,
        {
            "t": "auth",
            "v": protocol.PROTOCOL_VERSION,
            "mesh": meshUid,
            "key": identity.publicKey,
            "name": identity.displayName,
            "sig": signed.hex(),
            "token": token,
        },
    )
    reply = await protocol.readFrame(reader)
    return reader, writer, reply


async def closedWithin(reader: asyncio.StreamReader, timeout: float) -> bool:
    """True when the node closes the connection within timeout, reading and ignoring frames meanwhile."""
    deadline = time.monotonic() + timeout
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            data = await asyncio.wait_for(reader.read(65536), remaining)
            if not data:
                return True
    except TimeoutError:
        return False
    except ConnectionError, OSError, ssl.SSLError:
        return True


async def silentClose(reader: asyncio.StreamReader, timeout: float) -> bool:
    """True when the node closes within timeout without sending a single byte."""
    try:
        data = await asyncio.wait_for(reader.read(65536), timeout)
    except TimeoutError:
        return False
    except ConnectionError, OSError, ssl.SSLError:
        return True
    return data == b""


def closeWriter(writer: asyncio.StreamWriter) -> None:
    try:
        writer.close()
    except Exception:
        pass
