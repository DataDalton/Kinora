from typing import Optional, Any
import json
import redis.asyncio as redis
from app.core.config import settings

# Cache TTL constants (in seconds)
CACHE_TTL_SHORT = 3600  # 1 hour - for detail pages with potentially changing data (new seasons, episodes)
CACHE_TTL_LONG = 21600  # 6 hours - for trending, popular, discover, search results, charts

# Connections the client opens to Dragonfly at most. Every command in flight holds one, so
# this caps the commands of one process that run at once.
CACHE_MAX_CONNECTIONS = 1024
# Seconds a command waits for a free connection once every one is in use, before it fails.
CACHE_POOL_TIMEOUT_SECONDS = 10

# Dragonfly client (uses redis library for wire protocol compatibility)
cacheClient: Optional[redis.Redis] = None


def cachePool() -> redis.BlockingConnectionPool:
    """
    A connection pool that waits for a free connection when all are in use. The default pool
    fails the command instead, which turns a burst of requests into errors.
    """
    return redis.BlockingConnectionPool.from_url(
        settings.DRAGONFLY_URL,
        encoding="utf-8",
        decode_responses=True,
        max_connections=CACHE_MAX_CONNECTIONS,
        timeout=CACHE_POOL_TIMEOUT_SECONDS,
    )


async def getCacheClient() -> Optional[redis.Redis]:
    """
    Get Dragonfly client instance
    Returns None if connection fails
    """
    global cacheClient

    if cacheClient is None:
        try:
            cacheClient = redis.Redis.from_pool(cachePool())
        except Exception:
            return None

    return cacheClient


async def closeCacheClient():
    """
    Close Dragonfly connection
    """
    global cacheClient

    if cacheClient:
        await cacheClient.aclose()
        cacheClient = None


async def cacheGet(key: str) -> Optional[Any]:
    """
    Get value from cache
    Returns None if Dragonfly is unavailable
    """
    try:
        client = await getCacheClient()
        if not client:
            return None

        value = await client.get(key)

        if value:
            try:
                return json.loads(value)
            except json.JSONDecodeError:
                return value

        return None
    except Exception:
        return None


async def cacheSet(key: str, value: Any, expire: int = 3600) -> bool:
    """
    Set value in cache with expiration time in seconds
    Returns False if Dragonfly is unavailable
    """
    try:
        client = await getCacheClient()
        if not client:
            return False

        if not isinstance(value, str):
            value = json.dumps(value)

        return await client.set(key, value, ex=expire)
    except Exception:
        return False


async def cacheDelete(key: str) -> bool:
    """
    Delete key from cache
    Returns False if Dragonfly is unavailable
    """
    try:
        client = await getCacheClient()
        if not client:
            return False
        return await client.delete(key) > 0
    except Exception:
        return False


async def cacheIncr(key: str) -> Optional[int]:
    """
    Atomically increment an integer key and return the new value
    Returns None if Dragonfly is unavailable
    """
    try:
        client = await getCacheClient()
        if not client:
            return None
        return await client.incr(key)
    except Exception:
        return None


async def cacheExists(key: str) -> bool:
    """
    Check if key exists in cache
    Returns False if Dragonfly is unavailable
    """
    try:
        client = await getCacheClient()
        if not client:
            return False
        return await client.exists(key) > 0
    except Exception:
        return False
