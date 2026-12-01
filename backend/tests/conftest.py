"""Shared setup for the backend test suite.

Run every backend test from the repository root in Git Bash, with the dev stack up
(docker compose -f docker-compose.jellyfin.yml -f docker-compose.dev.yml up -d):

    MSYS_NO_PATHCONV=1 docker exec -u root -w /app kinora-backend uv sync --frozen --extra dev --inexact
    MSYS_NO_PATHCONV=1 docker exec -w /app -e PYTHONPATH=/app kinora-backend /app/.venv/bin/python -m pytest

The first line installs the test dependencies into the container's virtualenv and is only
needed once per image. Pass tests/unit or tests/integration to run one side.

Before any application module is imported, this file points the settings at a throwaway
database and role that do not exist yet, an in-memory Celery broker, a free Dragonfly
database index and an empty secrets directory. The integration conftest creates that
database and role for the session and drops both at the end. Every outbound connection
other than Postgres, Dragonfly and loopback is refused, and curl_cffi requests raise
unless a test replaces them.
"""

import ipaddress
import os
import secrets
import socket
import tempfile
from urllib.parse import urlsplit, urlunsplit

from app.core.config import settings

# Names shared by every throwaway object this session creates, so a leftover from a
# crashed run is easy to find and drop.
TEST_PREFIX = "kinora_test_"
SESSION_TAG = secrets.token_hex(4)
TEST_ROLE = f"{TEST_PREFIX}{SESSION_TAG}"
TEST_PASSWORD = secrets.token_hex(16)
TEST_DATABASE = f"{TEST_PREFIX}{SESSION_TAG}"

# Dragonfly database indexes the suite may take. The application uses the configured
# index, which is never in this range.
REDIS_TEST_INDEXES = range(15, 1, -1)
REDIS_LOCK_KEY = "kinora-test-session"


def _adminDsn() -> str:
    """Superuser DSN for the maintenance database, used only to create and drop throwaway objects."""
    parts = urlsplit(settings.DATABASE_URL)
    return urlunsplit(parts._replace(path="/postgres"))


ADMIN_DSN = _adminDsn()
POSTGRES_HOST = urlsplit(settings.DATABASE_URL).hostname or "postgres"
POSTGRES_PORT = urlsplit(settings.DATABASE_URL).port or 5432
REDIS_HOST = settings.DRAGONFLY_HOST
REDIS_PORT = settings.DRAGONFLY_PORT
_redisBase = urlsplit(settings.DRAGONFLY_URL)


def testDatabaseUrl(database: str = TEST_DATABASE) -> str:
    """DSN of a throwaway database owned by the session's throwaway role."""
    return f"postgresql://{TEST_ROLE}:{TEST_PASSWORD}@{POSTGRES_HOST}:{POSTGRES_PORT}/{database}"


def _testIndexClient(index: int):
    import redis

    return redis.Redis.from_url(urlunsplit(_redisBase._replace(path=f"/{index}")))


def activeSessionTags() -> set[str]:
    """Tags of the sessions that hold the lock of a Dragonfly index in the test range, which are the running ones."""
    tags = set()
    for index in REDIS_TEST_INDEXES:
        client = _testIndexClient(index)
        try:
            owner = client.get(REDIS_LOCK_KEY)
        finally:
            client.close()
        if owner:
            tags.add(owner.decode())
    return tags


def _clearStaleIndexes() -> None:
    """
    Empty each index in the test range that holds keys but no lock. Those keys belong to a session
    that was killed before it released its index, whose lock has since expired, and an index with
    keys in it is never claimed again.
    """
    for index in REDIS_TEST_INDEXES:
        client = _testIndexClient(index)
        try:
            if client.dbsize() > 0 and client.get(REDIS_LOCK_KEY) is None:
                client.flushdb()
        finally:
            client.close()


def _takeRedisIndex() -> int:
    """Claim the first empty Dragonfly index in the test range with a lock key, so parallel sessions never share one."""
    _clearStaleIndexes()
    for index in REDIS_TEST_INDEXES:
        client = _testIndexClient(index)
        try:
            if client.set(REDIS_LOCK_KEY, SESSION_TAG, nx=True, ex=6 * 3600) and client.dbsize() == 1:
                return index
            if client.get(REDIS_LOCK_KEY) == SESSION_TAG.encode():
                client.delete(REDIS_LOCK_KEY)
        finally:
            client.close()
    raise RuntimeError("no free Dragonfly index in the test range")


REDIS_INDEX = _takeRedisIndex()
REDIS_URL = urlunsplit(_redisBase._replace(path=f"/{REDIS_INDEX}"))

# A fresh secrets directory keeps generated keys and identity files out of the real one.
SECRETS_DIR = tempfile.mkdtemp(prefix="kinora-test-secrets-")
os.environ["KINORA_SECRETS_DIR"] = SECRETS_DIR
os.environ["DATABASE_URL"] = testDatabaseUrl()
os.environ["CELERY_BROKER_URL"] = "memory://"
os.environ["CELERY_RESULT_BACKEND"] = "cache+memory://"

settings.SECRET_KEY = secrets.token_urlsafe(32)
settings.JWT_SECRET_KEY = secrets.token_urlsafe(32)
settings.POSTGRES_USER = TEST_ROLE
settings.POSTGRES_PASSWORD = TEST_PASSWORD
settings.POSTGRES_DB = TEST_DATABASE
settings.DATABASE_URL = testDatabaseUrl()
# The pool connects straight to Postgres, since PgBouncer has no entry for a throwaway database.
settings.PGBOUNCER_HOST = POSTGRES_HOST
settings.PGBOUNCER_PORT = POSTGRES_PORT
settings.DRAGONFLY_DB = REDIS_INDEX
settings.DRAGONFLY_URL = REDIS_URL
settings.CELERY_BROKER_URL = "memory://"
settings.CELERY_RESULT_BACKEND = "cache+memory://"
settings.TMDB_API_KEY = "test-tmdb-key"
settings.QBITTORRENT_PASSWORD = "test-qbittorrent-password"


class NetworkBlocked(RuntimeError):
    """Raised when a test opens a connection to anything other than Postgres, Dragonfly or loopback."""


def _resolveAllowed() -> set[str]:
    allowed = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
    for host in (POSTGRES_HOST, REDIS_HOST):
        allowed.add(host)
        try:
            allowed.update(info[4][0] for info in socket.getaddrinfo(host, None))
        except OSError:
            pass
    return allowed


ALLOWED_HOSTS = _resolveAllowed()
_realConnect = socket.socket.connect
_realConnectEx = socket.socket.connect_ex
_realGetaddrinfo = socket.getaddrinfo


def _hostAllowed(host) -> bool:
    if host is None:
        return True
    host = host.decode() if isinstance(host, bytes) else str(host)
    return host in ALLOWED_HOSTS or host.startswith("127.")


def _checkAddress(sock, address) -> None:
    if sock.family == getattr(socket, "AF_UNIX", None):
        return
    host = address[0] if isinstance(address, tuple) else address
    if not _hostAllowed(host):
        raise NetworkBlocked(f"tests may not connect to {address!r}")


def _guardedConnect(self, address):
    _checkAddress(self, address)
    return _realConnect(self, address)


def _guardedConnectEx(self, address):
    _checkAddress(self, address)
    return _realConnectEx(self, address)


def _isAddressLiteral(host) -> bool:
    """True for an IP address written out, which resolves without a DNS query."""
    try:
        ipaddress.ip_address(host.decode() if isinstance(host, bytes) else str(host))
        return True
    except ValueError:
        return False


def _guardedGetaddrinfo(host, *args, **kwargs):
    # An address literal resolves locally. The connect guard still refuses it unless it is allowed.
    if not _hostAllowed(host) and not _isAddressLiteral(host):
        raise NetworkBlocked(f"tests may not resolve {host!r}")
    return _realGetaddrinfo(host, *args, **kwargs)


socket.socket.connect = _guardedConnect
socket.socket.connect_ex = _guardedConnectEx
socket.getaddrinfo = _guardedGetaddrinfo


def _blockCurl():
    """curl_cffi opens its sockets inside libcurl, so the socket guard cannot see them. Its request methods raise instead."""
    from curl_cffi import requests as curlRequests

    async def blockedAsync(self, method, url, *args, **kwargs):
        raise NetworkBlocked(f"tests may not send {method} {url}")

    def blockedSync(self, method, url, *args, **kwargs):
        raise NetworkBlocked(f"tests may not send {method} {url}")

    curlRequests.AsyncSession.request = blockedAsync
    curlRequests.Session.request = blockedSync


_blockCurl()


def _releaseRedisIndex() -> None:
    """Empty the claimed Dragonfly index. It was empty when claimed, so everything in it came from this session."""
    import redis

    client = redis.Redis.from_url(REDIS_URL)
    try:
        if client.get(REDIS_LOCK_KEY) == SESSION_TAG.encode():
            client.flushdb()
    finally:
        client.close()


def pytest_sessionfinish(session, exitstatus):
    _releaseRedisIndex()
    import shutil

    shutil.rmtree(SECRETS_DIR, ignore_errors=True)
