"""
GPU encoder sessions shared by every container that encodes.

Consumer NVIDIA drivers cap how many NVENC encodes run at once on the whole machine, and the
stream service, the transcode worker and the benchmark all encode on the same card. Each
GPU encode claims a slot in the gpu:encodersessions sorted set before it starts, scored by
the time its claim lapses, and renews the claim while it runs, so a process that dies
frees its slot within CLAIM_SECONDS. An encode that finds every slot taken uses a CPU
encoder instead of failing.
"""

import logging
import time
from typing import Optional

logger = logging.getLogger(__name__)

SESSIONS_KEY = "gpu:encodersessions"
CLAIM_SECONDS = 60

# Drops lapsed claims, then adds or renews the claim unless the limit is reached. A limit of
# zero or less means no limit.
_ACQUIRE_SCRIPT = """
redis.call('zremrangebyscore', KEYS[1], '-inf', ARGV[1])
local limit = tonumber(ARGV[3])
if limit > 0 and not redis.call('zscore', KEYS[1], ARGV[2]) and redis.call('zcard', KEYS[1]) >= limit then
    return 0
end
redis.call('zadd', KEYS[1], ARGV[4], ARGV[2])
return 1
"""


async def _client(client):
    if client is not None:
        return client
    from app.core.cache import getCacheClient

    return await getCacheClient()


async def acquire(client, claimId: str, limit: Optional[int]) -> bool:
    """Claim a GPU encoder slot. True when the encode may run on the GPU."""
    client = await _client(client)
    if client is None:
        return True
    now = time.time()
    try:
        return bool(
            await client.eval(_ACQUIRE_SCRIPT, 1, SESSIONS_KEY, now, claimId, int(limit or 0), now + CLAIM_SECONDS)
        )
    except Exception as error:
        logger.warning(f"Could not claim a GPU encoder slot. {error}")
        return True


async def renew(client, claimId: str) -> None:
    client = await _client(client)
    if client is None:
        return
    try:
        await client.zadd(SESSIONS_KEY, {claimId: time.time() + CLAIM_SECONDS}, xx=True)
    except Exception as error:
        logger.debug(f"Could not renew GPU encoder slot {claimId}. {error}")


async def release(client, claimId: str) -> None:
    client = await _client(client)
    if client is None:
        return
    try:
        await client.zrem(SESSIONS_KEY, claimId)
    except Exception as error:
        logger.debug(f"Could not release GPU encoder slot {claimId}. {error}")


async def activeSessions(client=None) -> int:
    """GPU encodes holding a live claim."""
    try:
        client = await _client(client)
        if client is None:
            return 0
        return int(await client.zcount(SESSIONS_KEY, time.time(), "+inf"))
    except Exception:
        return 0
