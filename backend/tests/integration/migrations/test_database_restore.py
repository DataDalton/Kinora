"""Restoring real dumps into real databases, from an older version and from another server's key."""

import asyncio
import json
import subprocess
import zipfile
from urllib.parse import urlsplit

import asyncpg
import pytest

from app.core.config import settings
from app.core.security import cipherFor, decrypt_value
from app.services import database_backup, database_restore
from tests.conftest import ADMIN_DSN
from tests.integration.conftest import adminFetchValue, dropDatabase, runAlembic

OLD_REVISION = "player_settings"
OTHER_KEY = "the secret key of another server"


@pytest.fixture
def superuser(monkeypatch):
    """The restore runs as the database's owner in production, which may create databases."""
    parts = urlsplit(ADMIN_DSN)
    monkeypatch.setattr(settings, "POSTGRES_USER", parts.username)
    monkeypatch.setattr(settings, "POSTGRES_PASSWORD", parts.password)
    monkeypatch.setattr(settings, "POSTGRES_HOST", parts.hostname)
    monkeypatch.setattr(settings, "POSTGRES_PORT", parts.port or 5432)


@pytest.fixture
def databases(scratchDatabase, superuser):
    """A live database at the current version and an older one to back up."""
    live, source = scratchDatabase("live"), scratchDatabase("source")
    runAlembic(live, "upgrade", "head")
    runAlembic(source, "upgrade", OLD_REVISION)
    yield live, source
    for suffix in (database_restore.LOADING_SUFFIX, database_restore.REPLACED_SUFFIX):
        dropDatabase(live + suffix)


async def run(database, *statements):
    conn = await asyncpg.connect(database_restore._dsn(database), ssl=False)
    try:
        for statement, *values in statements:
            await conn.execute(statement, *values)
    finally:
        await conn.close()


async def value(database, query, *values):
    conn = await asyncpg.connect(database_restore._dsn(database), ssl=False)
    try:
        return await conn.fetchval(query, *values)
    finally:
        await conn.close()


def dumpOf(database, tmp_path, extra=""):
    path = tmp_path / f"{database}.zip"
    dump = subprocess.run(
        ["pg_dump", *database_backup.serverArgs(), "-d", database, *database_backup.DUMP_FLAGS],
        env=database_backup.pgEnv(),
        capture_output=True,
        check=True,
    ).stdout
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("database.sql", dump + extra.encode())
        archive.writestr("secret_key", OTHER_KEY)
    return database_restore.checkZip(str(path))


# What a pool raises while the restore ends its connections. A connection cut in the middle of a
# query leaves asyncpg in the state InternalClientError reports.
CUT_OFF = (asyncpg.PostgresError, asyncpg.InterfaceError, asyncpg.InternalClientError, OSError)

ADD_USER = "INSERT INTO users (username, is_active) VALUES ($1, TRUE)"


async def test_an_older_backup_from_another_server_replaces_a_busy_database(databases, tmp_path):
    live, source = databases
    secret = cipherFor(OTHER_KEY).encrypt(b"the saved password").decode()
    foreign = cipherFor("a third key").encrypt(b"unreadable").decode()
    setting = "INSERT INTO app_settings (key, value, value_type, is_encrypted, category) VALUES ($1, $2, 'string', TRUE, 'x')"
    await run(
        source,
        (ADD_USER, "from-backup"),
        (setting, "saved_secret", secret),
        (setting, "lost_secret", foreign),
        (setting, "nested", json.dumps({"login": {"password": secret}, "note": "gAAAAA is not a secret"})),
    )
    await run(live, (ADD_USER, "from-live"))
    backup = dumpOf(source, tmp_path)

    # A pool that keeps asking, as the running app would, and has to come back by itself.
    pool = await asyncpg.create_pool(database_restore._dsn(live), min_size=2, max_size=4, ssl=False)
    stop = asyncio.Event()

    async def keepAsking():
        while not stop.is_set():
            try:
                await pool.fetchval("SELECT COUNT(*) FROM users")
            except CUT_OFF:
                pass
            await asyncio.sleep(0.01)

    asking = [asyncio.create_task(keepAsking()) for _ in range(4)]
    phases = []

    async def note(phase):
        phases.append(phase)

    try:
        await asyncio.wait_for(database_restore.replaceDatabase(live, backup, note), 120)
        assert phases == ["loading", "updating", "switching"]
        for _attempt in range(50):
            try:
                names = [row["username"] for row in await pool.fetch("SELECT username FROM users")]
                break
            except CUT_OFF:
                await asyncio.sleep(0.1)
        assert names == ["from-backup"]
    finally:
        stop.set()
        await asyncio.gather(*asking)
        pool.terminate()

    head = runAlembic(live, "heads").split()[0]
    assert await value(live, "SELECT version_num FROM alembic_version") == head
    read = "SELECT value FROM app_settings WHERE key = $1"
    assert decrypt_value(await value(live, read, "saved_secret")) == "the saved password"
    nested = json.loads(await value(live, read, "nested"))
    assert decrypt_value(nested["login"]["password"]) == "the saved password"
    assert nested["note"] == "gAAAAA is not a secret"
    assert await value(live, read, "lost_secret") == foreign
    assert adminFetchValue("SELECT COUNT(*) FROM pg_database WHERE datname LIKE %s", live + r"\_re%") == 0


async def test_a_backup_that_cannot_be_used_changes_nothing(databases, tmp_path):
    live, source = databases
    await run(live, (ADD_USER, "from-live"))

    async def refused(backup, message):
        async def ignore(_phase):
            pass

        with pytest.raises(database_backup.BackupError, match=message):
            await database_restore.replaceDatabase(live, backup, ignore)
        assert await value(live, "SELECT string_agg(username, ',') FROM users") == "from-live"
        assert adminFetchValue("SELECT COUNT(*) FROM pg_database WHERE datname LIKE %s", live + r"\_re%") == 0

    await refused(dumpOf(source, tmp_path), "no accounts")
    await run(source, (ADD_USER, "from-backup"))
    await refused(dumpOf(source, tmp_path, "\nSELECT broken syntax here;\n"), "could not be loaded")
    await run(source, ("UPDATE alembic_version SET version_num = 'made_by_a_newer_release'",))
    await refused(dumpOf(source, tmp_path), "newer Kinora")
    await run(source, ("DROP TABLE alembic_version",))
    await refused(dumpOf(source, tmp_path), "not from Kinora")
