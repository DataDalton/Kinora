"""The Dragonfly client waits for a free connection during a burst instead of failing commands."""

import asyncio
import uuid

import redis.asyncio as redis

from app.core import cache


async def test_a_burst_past_the_connection_cap_waits_for_free_connections(monkeypatch):
    monkeypatch.setattr(cache, "CACHE_MAX_CONNECTIONS", 3)
    client = redis.Redis.from_pool(cache.cachePool())
    key = f"kinora-test-empty-{uuid.uuid4().hex}"
    try:
        # Each blocking pop holds its connection until its timeout, so most of the burst has to wait.
        results = await asyncio.gather(*(client.blpop([key], timeout=0.05) for _ in range(12)))
        assert results == [None] * 12
    finally:
        await client.aclose()


async def test_the_shared_client_uses_the_waiting_pool(monkeypatch):
    monkeypatch.setattr(cache, "cacheClient", None)
    client = await cache.getCacheClient()
    try:
        assert isinstance(client.connection_pool, redis.BlockingConnectionPool)
        assert client.connection_pool.max_connections == cache.CACHE_MAX_CONNECTIONS
        assert await client.ping()
    finally:
        await client.aclose()
