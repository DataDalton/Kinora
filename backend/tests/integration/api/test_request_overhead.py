"""Per-request database overhead: the pool's reset on release and optional sign-in without a token."""

import pytest

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_the_application_pool_skips_the_reset_query(pool):
    from app.db import connection

    assert pool._reset is connection._resetPooledConnection


async def test_a_connection_released_inside_a_transaction_is_rolled_back(pool):
    from app.db import connection

    async with pool.acquire() as conn:
        await conn.execute("BEGIN")
        assert conn.is_in_transaction()
        await connection._resetPooledConnection(conn)
        assert not conn.is_in_transaction()


async def test_a_released_connection_without_a_transaction_sends_nothing(pool):
    from app.db import connection

    sent = []

    class Recorder:
        def is_in_transaction(self):
            return False

        async def execute(self, query, *args):
            sent.append(query)

    await connection._resetPooledConnection(Recorder())
    assert sent == []


async def test_optional_sign_in_without_a_token_takes_no_connection(monkeypatch):
    from app.api.v1.endpoints import auth

    def refuse(*args):
        raise AssertionError("a connection was taken without a token")

    monkeypatch.setattr(auth, "requestDb", refuse)
    assert await auth.optionalCurrentUser(None) is None
