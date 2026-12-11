"""
Files in use by the player, and deletes that wait for playback to end.

Every play session registers its file in Dragonfly. playback:streams:{path} is a sorted set
of the play session ids streaming that path, scored by when the entry expires, and
playback:streamfiles is the set of paths with entries. The API registers a file when a
session starts and removes it when the session stops, the stream service refreshes it while
it serves the session, and an entry whose play session record is gone no longer counts.

A delete or replacement of a file that is being played is recorded in the
playback:pendingdeletes hash instead of running. The entry lists every file the delete would
have removed with its inode, size and modification time, and the folders it would have
removed. The sweep job runs it once nothing under the path is played anymore, and removes
only files that are still the same ones, so a file placed at the same path later is kept.

The registry functions take a Dragonfly client, so the stream service uses them with its own
connection. The delete helpers use the application's client and remove files at once when
Dragonfly cannot be reached, since nothing can be streaming then.
"""

import json
import logging
import os
import shutil
import time
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

STREAM_FILES_KEY = "playback:streamfiles"
PENDING_DELETES_KEY = "playback:pendingdeletes"
# Extra seconds a path's set outlives its newest entry.
STREAM_KEY_GRACE_SECONDS = 60


def streamsKey(path: str) -> str:
    return f"playback:streams:{path}"


def _sessionKey(playSessionId: str) -> str:
    return f"playback:session:{playSessionId}"


def _normalize(path: str) -> str:
    return os.path.normpath(path)


# Registry


async def registerStream(client, path: str, playSessionId: str, ttlSeconds: int) -> None:
    """Record that a play session streams path for the next ttlSeconds."""
    path = _normalize(path)
    key = streamsKey(path)
    pipe = client.pipeline()
    pipe.zadd(key, {playSessionId: time.time() + ttlSeconds})
    pipe.expire(key, int(ttlSeconds) + STREAM_KEY_GRACE_SECONDS)
    pipe.sadd(STREAM_FILES_KEY, path)
    await pipe.execute()


# Extends the record KEYS[1] by ARGV[1] seconds and, when it still exists, the sign-in index
# KEYS[4] when ARGV[2] is 1, then registers the session ARGV[4] as streaming the path ARGV[6]
# until the time ARGV[3], with the path's set KEYS[2] kept ARGV[5] seconds. Returns 0 without
# registering anything when the record is gone, so an ended session never shows as streaming.
_TOUCH_SCRIPT = """
if redis.call('expire', KEYS[1], ARGV[1]) == 0 then
    return 0
end
if ARGV[2] == '1' then
    redis.call('expire', KEYS[4], ARGV[1])
end
redis.call('zadd', KEYS[2], ARGV[3], ARGV[4])
redis.call('expire', KEYS[2], ARGV[5])
redis.call('sadd', KEYS[3], ARGV[6])
return 1
"""


async def touchAndRegister(
    client, recordKey: str, indexKey: Optional[str], path: str, playSessionId: str, ttlSeconds: int
) -> bool:
    """
    Extend a live record and its sign-in index, and register its stream, in one round trip.
    Returns False, registering nothing, when the record is gone.
    """
    path = _normalize(path)
    result = await client.eval(
        _TOUCH_SCRIPT,
        4,
        recordKey,
        streamsKey(path),
        STREAM_FILES_KEY,
        indexKey or recordKey,
        int(ttlSeconds),
        "1" if indexKey else "0",
        repr(time.time() + ttlSeconds),
        playSessionId,
        int(ttlSeconds) + STREAM_KEY_GRACE_SECONDS,
        path,
    )
    return bool(int(result or 0))


# Removes the play session ids in ARGV[2] on from the path's set, then takes the path ARGV[1]
# out of the file set when its set is empty. One script, so a session registered between the
# removal and the emptiness check keeps its path in the file set.
_REMOVE_SCRIPT = """
for index = 2, #ARGV do
    redis.call('zrem', KEYS[1], ARGV[index])
end
if redis.call('zcard', KEYS[1]) == 0 then
    redis.call('srem', KEYS[2], ARGV[1])
end
return 1
"""


async def _removeEntries(client, path: str, playSessionIds: List[str]) -> None:
    await client.eval(_REMOVE_SCRIPT, 2, streamsKey(path), STREAM_FILES_KEY, path, *playSessionIds)


async def unregisterStream(client, path: str, playSessionId: str) -> None:
    await _removeEntries(client, _normalize(path), [playSessionId])


async def liveStreams(client, path: str) -> List[str]:
    """
    The play sessions streaming path now. Expired entries and entries whose session record
    is gone are removed, and the path leaves the file set once it has none.
    """
    path = _normalize(path)
    key = streamsKey(path)
    await client.zremrangebyscore(key, "-inf", time.time())
    members = list(await client.zrange(key, 0, -1))
    dead: List[str] = []
    if members:
        exists = await _recordsExist(client, members)
        dead = [member for member, alive in zip(members, exists) if not alive]
        members = [member for member, alive in zip(members, exists) if alive]
    if dead or not members:
        await _removeEntries(client, path, dead)
    return members


async def _recordsExist(client, playSessionIds: List[str]) -> List[bool]:
    pipe = client.pipeline()
    for playSessionId in playSessionIds:
        pipe.exists(_sessionKey(playSessionId))
    return [bool(result) for result in await pipe.execute()]


def _isUnder(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


async def streamingPaths(client, path: str) -> List[str]:
    """The streamed files at path, or inside it when path is a folder."""
    target = _normalize(path)
    candidates = [member for member in await client.smembers(STREAM_FILES_KEY) if _isUnder(member, target)]
    return [candidate for candidate in candidates if await liveStreams(client, candidate)]


# Deferred deletes


def _fileIdentity(path: str) -> Optional[List[Any]]:
    try:
        info = os.lstat(path)
    except OSError:
        return None
    return [path, info.st_ino, info.st_size, info.st_mtime_ns]


def snapshotDelete(path: str, extraFiles: Iterable[str] = ()) -> Dict[str, Any]:
    """
    What deleting path removes. A file lists itself, a folder lists every file in it and its
    folders deepest first. extraFiles are removed with it, such as subtitles beside a file.
    """
    files: List[List[Any]] = []
    folders: List[str] = []
    if os.path.isdir(path) and not os.path.islink(path):
        for root, dirNames, fileNames in os.walk(path, topdown=False):
            linkedFolders = [name for name in dirNames if os.path.islink(os.path.join(root, name))]
            for name in fileNames + linkedFolders:
                identity = _fileIdentity(os.path.join(root, name))
                if identity:
                    files.append(identity)
            folders.append(root)
    else:
        identity = _fileIdentity(path)
        if identity:
            files.append(identity)
    for extra in extraFiles:
        identity = _fileIdentity(extra)
        if identity:
            files.append(identity)
    return {"path": path, "files": files, "folders": folders, "queuedAt": time.time()}


def runSnapshotDelete(entry: Dict[str, Any]) -> Tuple[int, int]:
    """
    Remove the files of a recorded delete that are still the same files, then its folders
    that are empty. Returns the number of files removed and the number kept because they
    changed.
    """
    removed = kept = 0
    for path, inode, size, mtime in entry.get("files") or []:
        current = _fileIdentity(path)
        if current is None:
            continue
        if current[1:] != [inode, size, mtime]:
            kept += 1
            continue
        try:
            os.remove(path)
            removed += 1
        except OSError as error:
            logger.warning(f"Could not remove {path} after playback ended. {error}")
    for folder in entry.get("folders") or []:
        try:
            os.rmdir(folder)
        except OSError:
            pass
    return removed, kept


def mergePendingEntry(entry: Dict[str, Any], existing: Optional[str]) -> Dict[str, Any]:
    """entry with the files and folders of an earlier recorded delete of the same path added."""
    if not existing:
        return entry
    try:
        previous = json.loads(existing)
        known = {item[0] for item in entry["files"]}
        entry["files"] += [item for item in previous.get("files") or [] if item[0] not in known]
        entry["folders"] += [folder for folder in previous.get("folders") or [] if folder not in entry["folders"]]
    except ValueError, KeyError, TypeError:
        pass
    return entry


async def recordPendingDelete(client, path: str, entry: Dict[str, Any]) -> None:
    existing = await client.hget(PENDING_DELETES_KEY, _normalize(path))
    await client.hset(PENDING_DELETES_KEY, _normalize(path), json.dumps(mergePendingEntry(entry, existing)))


async def pendingDeletes(client) -> Dict[str, Dict[str, Any]]:
    raw = await client.hgetall(PENDING_DELETES_KEY)
    result = {}
    for path, value in (raw or {}).items():
        try:
            result[path] = json.loads(value)
        except ValueError:
            await client.hdel(PENDING_DELETES_KEY, path)
    return result


async def sweepPendingDeletes(client) -> Dict[str, int]:
    """Run every recorded delete whose files are no longer played. Returns counts for the job log."""
    ran = waiting = removed = kept = 0
    for path, entry in (await pendingDeletes(client)).items():
        paths = {item[0] for item in entry.get("files") or []} | {path}
        if any([await streamingPaths(client, candidate) for candidate in paths]):
            waiting += 1
            continue
        fileCount, keptCount = runSnapshotDelete(entry)
        await client.hdel(PENDING_DELETES_KEY, path)
        ran += 1
        removed += fileCount
        kept += keptCount
        logger.info(f"Removed {fileCount} files of {path} after playback of it ended")
    return {"ran": ran, "waiting": waiting, "removed": removed, "kept": kept}


async def _cacheClient():
    from app.core.cache import getCacheClient

    try:
        return await getCacheClient()
    except Exception:
        return None


async def isPlaying(path: Optional[str]) -> bool:
    """Whether a file, or any file inside a folder, is being played now."""
    if not path:
        return False
    client = await _cacheClient()
    if client is None:
        return False
    try:
        return bool(await streamingPaths(client, path))
    except Exception as error:
        logger.warning(f"Could not check whether {path} is being played. {error}")
        return False


async def deferDeleteIfPlaying(path: Optional[str], extraFiles: Iterable[str] = ()) -> bool:
    """
    Record the delete of path and extraFiles for later when something in it is being played,
    returning True. Returns False when nothing is played, and the caller deletes as before.
    """
    if not path or not await isPlaying(path):
        return False
    client = await _cacheClient()
    try:
        entry = snapshotDelete(path, extraFiles)
        await recordPendingDelete(client, path, entry)
    except Exception as error:
        logger.warning(f"Could not record the delete of {path} for after playback. {error}")
        return False
    logger.info(f"{path} is being played, so it is removed once playback ends")
    return True


async def removePath(path: str, extraFiles: Iterable[str] = ()) -> bool:
    """
    Remove a file or a folder tree with extraFiles, or record the removal for when playback
    of it ends. Returns True when it was removed now.
    """
    extras = list(extraFiles)
    if await deferDeleteIfPlaying(path, extras):
        return False
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    elif os.path.lexists(path):
        os.remove(path)
    for extra in extras:
        if os.path.lexists(extra):
            os.remove(extra)
    return True


# Synchronous versions for code that runs outside an event loop.


def _syncClient():
    try:
        import redis

        from app.core.config import settings

        return redis.Redis.from_url(settings.DRAGONFLY_URL, decode_responses=True, socket_timeout=5)
    except Exception:
        return None


def _syncStreamingPaths(client, path: str) -> List[str]:
    target = _normalize(path)
    found = []
    for candidate in client.smembers(STREAM_FILES_KEY):
        if not _isUnder(candidate, target):
            continue
        key = streamsKey(candidate)
        client.zremrangebyscore(key, "-inf", time.time())
        members = client.zrange(key, 0, -1)
        if any(client.exists(_sessionKey(member)) for member in members):
            found.append(candidate)
    return found


def deferDeleteIfPlayingSync(path: Optional[str], extraFiles: Iterable[str] = ()) -> bool:
    """deferDeleteIfPlaying for synchronous callers."""
    if not path:
        return False
    client = _syncClient()
    if client is None:
        return False
    try:
        if not _syncStreamingPaths(client, path):
            return False
        key = _normalize(path)
        entry = mergePendingEntry(snapshotDelete(path, extraFiles), client.hget(PENDING_DELETES_KEY, key))
        client.hset(PENDING_DELETES_KEY, key, json.dumps(entry))
    except Exception as error:
        logger.warning(f"Could not check whether {path} is being played. {error}")
        return False
    finally:
        try:
            client.close()
        except Exception:
            pass
    logger.info(f"{path} is being played, so it is removed once playback ends")
    return True


def keepAsideIfPlayingSync(path: Optional[str]) -> Optional[str]:
    """
    Before a file that is being played is replaced or removed, hardlink it to a hidden name in
    its folder and record the delete of that name for when playback of path ends. The caller
    then replaces or removes path as before, and the played data stays on disk until the
    stream ends. Returns the hidden name, or None when nothing plays path or the link failed.
    """
    if not path or not os.path.isfile(path):
        return None
    client = _syncClient()
    if client is None:
        return None
    keepPath = None
    try:
        if not _syncStreamingPaths(client, path):
            return None
        folder, name = os.path.split(path)
        keepPath = os.path.join(folder, f".{name}.kinora-played-{uuid.uuid4().hex}")
        os.link(path, keepPath)
        key = _normalize(path)
        entry = mergePendingEntry(snapshotDelete(keepPath), client.hget(PENDING_DELETES_KEY, key))
        client.hset(PENDING_DELETES_KEY, key, json.dumps(entry))
    except Exception as error:
        logger.warning(f"Could not keep {path} until its playback ends. {error}")
        if keepPath and os.path.lexists(keepPath):
            try:
                os.remove(keepPath)
            except OSError:
                pass
        return None
    finally:
        try:
            client.close()
        except Exception:
            pass
    logger.info(f"{path} is being played, so its current file is kept as {keepPath} until playback ends")
    return keepPath
