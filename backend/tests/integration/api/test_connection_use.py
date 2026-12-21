"""Requests share a small pool without waiting for each other forever, and hold no connection during slow work."""

import asyncio
from contextlib import asynccontextmanager

import httpx
import pytest
from fastapi import Depends, FastAPI

from app.api.v1.endpoints import search as searchEndpoint
from app.api.v1.endpoints.auth import get_current_user
from app.core.security import create_access_token
from app.db import connection, get_db
from tests.helpers.connectionNesting import recordConnectionNesting
from app.services.watch import rows as watchRows
from tests.integration.api.watchSupport import (  # noqa: F401
    PLAY_ALL,
    VIEW_ALL,
    account,
    library,
    watchApi,
)

SMALL_POOL = 3


@asynccontextmanager
async def smallPool(size: int, acquireTimeout: float = 20.0):
    """Swap the application's pool for one of the given size."""

    class TestPool(connection.BoundedPool):
        __slots__ = ()

    TestPool.acquireTimeout = acquireTimeout
    original = connection._pool
    small = await connection.asyncpg.create_pool(
        connection.getDsn(),
        min_size=1,
        max_size=size,
        statement_cache_size=0,
        ssl=False,
        init=connection._setupConnection,
        reset=connection._resetPooledConnection,
    )
    small.__class__ = TestPool
    connection._pool = small
    try:
        yield small
    finally:
        connection._pool = original
        small.terminate()


async def test_more_homes_than_connections_all_answer(pool, library, account):  # noqa: F811
    async with watchApi(pool, account, VIEW_ALL + PLAY_ALL) as client:
        alone = (await client.get("/watch/home")).json()
        async with smallPool(SMALL_POOL):
            homes = [client.get("/watch/home") for _ in range(SMALL_POOL * 4)]
            async with asyncio.timeout(60):
                answers = await asyncio.gather(*homes)
    assert [answer.status_code for answer in answers] == [200] * len(answers)
    assert all(answer.json() == alone for answer in answers)


async def test_homes_together_leave_connections_for_other_requests(pool, library, account, monkeypatch):  # noqa: F811
    running, most = 0, 0
    original = watchRows.watchCollections.pinnedCollections

    async def counted(conn, viewer):
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(0.05)
        try:
            return await original(conn, viewer)
        finally:
            running -= 1

    monkeypatch.setattr(watchRows, "HOME_PROCESS_QUERIES", 2)
    monkeypatch.setattr(watchRows, "_processLimit", None)
    monkeypatch.setattr(watchRows.watchCollections, "pinnedCollections", counted)
    async with watchApi(pool, account, VIEW_ALL + PLAY_ALL) as client:
        answers = await asyncio.gather(*(client.get("/watch/home") for _ in range(6)))
    assert all(answer.status_code == 200 for answer in answers)
    assert 1 <= most <= 2


async def test_a_request_without_a_free_connection_answers_503(pool, library, account):  # noqa: F811
    async with watchApi(pool, account, VIEW_ALL) as client:
        async with smallPool(1, acquireTimeout=0.2) as small:
            async with small.acquire():
                answer = await client.get("/watch/browse/movies")
            assert answer.status_code == 503 and answer.headers["Retry-After"]
            assert (await client.get("/watch/browse/movies")).status_code == 200


async def test_the_provider_search_holds_no_connection(pool, library, account, monkeypatch):  # noqa: F811
    asked = []

    async def searchMovies(query):
        # The only connection of the pool is free while the provider answers.
        asked.append(await connection._pool.fetchval("SELECT 1"))
        return []

    monkeypatch.setattr(searchEndpoint, "_searchMovies", searchMovies)
    async with watchApi(pool, account, VIEW_ALL + ["movies.request"]) as client:
        async with smallPool(1, acquireTimeout=5):
            answer = await client.get("/watch/search", params={"q": "Wtst", "type": "movie"})
    assert answer.status_code == 200 and asked == [1]
    assert answer.json()["library"]


async def test_a_lease_takes_a_new_connection_after_slow_work(pool):
    async with smallPool(1, acquireTimeout=5) as small:
        async with small.acquire() as conn:
            lease = connection.ConnectionLease(conn)
            async with lease.released() as free:
                assert await free.fetchval("SELECT 1") == 1
            assert await lease.conn.fetchval("SELECT 2") == 2
            await lease.release()
            await lease.release()
        with pytest.raises(connection.PoolTimeout):
            async with small.acquire():
                async with small.acquire(timeout=0.1):
                    pass


def signedIn(account) -> dict:
    """A real bearer token for the account's session, so get_current_user runs as it does in production."""
    token = create_access_token({"sub": "watch-viewer", "user_id": account["id"], "sid": str(account["sessionId"])})
    return {"Authorization": f"Bearer {token}"}


async def test_a_signed_in_request_holds_no_connection_while_a_provider_answers(
    pool, library, account, monkeypatch  # noqa: F811
):
    from app.main import app

    with recordConnectionNesting() as recorder:

        async def searchMovies(query):
            recorder.note("httpWhileHeld", "tmdb")
            return [{"id": 1, "title": "Wtst", "popularity": 1}]

        monkeypatch.setattr(searchEndpoint, "_searchMovies", searchMovies)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://kinora.test") as client:
            answer = await client.get(
                "/api/v1/search/", params={"query": "Wtst", "media_type": "movie"}, headers=signedIn(account)
            )
    assert answer.status_code == 200, answer.text
    assert [item["title"] for item in answer.json()] == ["Wtst"]
    assert recorder.findings == [], recorder.describe()


async def test_the_signed_in_user_reads_through_the_connection_the_request_holds(pool, account):  # noqa: F811
    probe = FastAPI()

    @probe.get("/connection-first")
    async def connectionFirst(conn=Depends(get_db), user=Depends(get_current_user)):
        return {"user": user.id, "value": await conn.fetchval("SELECT 1")}

    @probe.get("/user-first")
    async def userFirst(user=Depends(get_current_user), conn=Depends(get_db)):
        return {"user": user.id, "value": await conn.fetchval("SELECT 1")}

    @probe.get("/user-only")
    async def userOnly(user=Depends(get_current_user)):
        recorder.note("httpWhileHeld", "provider")
        return {"user": user.id, "value": 1}

    with recordConnectionNesting() as recorder:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=probe), base_url="http://kinora.test"
        ) as client:
            answers = [
                await client.get(path, headers=signedIn(account))
                for path in ("/connection-first", "/user-first", "/user-only")
            ]
    assert [answer.status_code for answer in answers] == [200] * 3
    assert [answer.json()["value"] for answer in answers] == [1] * 3
    assert recorder.findings == [], recorder.describe()


async def test_a_subtitle_delay_saved_through_the_pool_is_shared_on_one_connection(pool, monkeypatch):
    from app.services.library_tie_ins import release_files
    from app.services.mesh import insight, offsets

    async def sharingOn(conn, kind):
        return True

    async def releaseOfFile(conn, fileId):
        return {"info_hash": "a" * 40, "file_size": 1000}

    async def loadIdentity(conn=None):
        return None

    async def publish(conn, identity, kind, body):
        # The real one opens a transaction, which the pool itself cannot do.
        async with conn.transaction():
            return await conn.fetchval("SELECT 1")

    monkeypatch.setattr(release_files, "releaseOfFile", releaseOfFile)
    for name, fake in (("sharingOn", sharingOn), ("loadIdentity", loadIdentity), ("publish", publish)):
        monkeypatch.setattr(insight, name, fake)
    assert await offsets.noteOffset(pool, 1, {"index": 2, "language": "eng"}, 900) == 1
