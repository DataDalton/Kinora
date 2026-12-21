"""The pools register their JSON codecs once per connection, never on every checkout."""

import asyncpg

from app.db import connection


async def test_codecs_register_when_a_connection_opens(monkeypatch):
    calls = []

    async def fakeCreatePool(dsn, **options):
        calls.append(options)
        return asyncpg.Pool.__new__(asyncpg.Pool)

    monkeypatch.setattr(connection.asyncpg, "create_pool", fakeCreatePool)
    monkeypatch.setattr(connection, "getDsn", lambda: "postgresql://test")
    monkeypatch.setattr(connection, "getDirectDsn", lambda: "postgresql://test")
    try:
        assert type(await connection.initPool()) is connection.BoundedPool
        assert type(await connection.initPool(connection.ApiPool)) is connection.ApiPool
        await connection.initDirectPool(maxSize=2, statementTimeoutSeconds=5, applicationName="test")
    finally:
        connection._pool = None

    for options in calls:
        # A setup hook runs on every checkout and clears the type cache each time.
        assert "setup" not in options
        assert options["init"] is connection._setupConnection
