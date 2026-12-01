"""Fakes and helpers shared by the API and task tests.

FakeDownloadClient stands in for qBittorrent. It is installed as the cached client of the
qBittorrent module, so every caller of get_qbittorrent_client receives it and the real
download client is never reached. runTask calls a Celery task in a worker thread, the way
a worker would, with its own pool and cache client that are closed when it returns.
"""

import re
import threading
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

import pytest

from app.services.download_clients.base import TorrentInfo, TorrentState

_BTIH = re.compile(r"btih:([0-9a-fA-F]{40})")


def makeTorrent(infoHash: str, name: str, **fields) -> TorrentInfo:
    """A TorrentInfo with every required field filled, overridden by fields."""
    values = dict(
        hash=infoHash,
        name=name,
        state=TorrentState.DOWNLOADING,
        progress=0.5,
        download_speed=1000,
        upload_speed=100,
        downloaded=500,
        uploaded=50,
        size=1000,
        seeders=5,
        leechers=2,
        ratio=0.1,
        tags=["kinora"],
    )
    values.update(fields)
    return TorrentInfo(**values)


class FakeDownloadClient:
    """In-memory download client. Every method call is recorded in calls as (name, args, kwargs)."""

    client_type = "qbittorrent"
    name = "Fake qBittorrent"

    def __init__(self, torrents: Optional[List[TorrentInfo]] = None, files: Optional[Dict[str, list]] = None):
        self.torrents: Dict[str, TorrentInfo] = {t.hash: t for t in torrents or []}
        self.files: Dict[str, list] = dict(files or {})
        self.calls: List[tuple] = []
        self.transfer = {"dl_info_speed": 2048, "up_info_speed": 512, "connection_status": "connected"}

    def _record(self, method: str, *args, **kwargs) -> None:
        self.calls.append((method, args, kwargs))

    def called(self, method: str) -> List[tuple]:
        return [call for call in self.calls if call[0] == method]

    async def test_connection(self) -> bool:
        return True

    async def add_torrent(
        self, torrent, save_path=None, category=None, tags=None, paused=False, known_hash=None
    ) -> str:
        self._record("add_torrent", torrent, save_path=save_path, category=category, tags=tags, paused=paused)
        match = _BTIH.search(torrent or "")
        infoHash = match.group(1).lower() if match else f"{len(self.torrents) + 1:040x}"
        self.torrents[infoHash] = makeTorrent(
            infoHash, "Added torrent", state=TorrentState.PAUSED, progress=0.0, category=category, tags=tags
        )
        self.files.setdefault(infoHash, [{"index": 0, "name": "Added/added.mkv", "size": 900_000_000}])
        return infoHash

    async def get_torrents(self, *args, **kwargs) -> List[TorrentInfo]:
        return list(self.torrents.values())

    async def get_torrent(self, infoHash: str) -> Optional[TorrentInfo]:
        return self.torrents.get(infoHash)

    async def get_torrent_files(self, infoHash: str) -> List[Dict[str, Any]]:
        return list(self.files.get(infoHash, []))

    async def get_transfer_info(self) -> Dict[str, Any]:
        return dict(self.transfer)

    async def is_private_torrent(self, infoHash: str) -> bool:
        return False

    def __getattr__(self, method: str):
        # Control methods such as pause_torrent or set_tags only need to be recorded.
        if method.startswith("_"):
            raise AttributeError(method)

        async def recorder(*args, **kwargs):
            self._record(method, *args, **kwargs)
            return True

        return recorder


@pytest.fixture
def fakeClient(monkeypatch):
    """A FakeDownloadClient installed as the cached qBittorrent client."""
    from app.services.download_clients import qbittorrent

    client = FakeDownloadClient()
    monkeypatch.setattr(qbittorrent, "qbittorrent_client", client)
    return client


@asynccontextmanager
async def restoredRow(pool, table: str, keyColumn: str = "id", keyValue: Any = 1):
    """Put one row back exactly as it was after the block, for endpoints that commit through the app pool."""
    before = await pool.fetchrow(f"SELECT * FROM {table} WHERE {keyColumn} = $1", keyValue)
    try:
        yield dict(before) if before else None
    finally:
        if before is not None:
            columns = [column for column in before.keys() if column != keyColumn]
            assignments = ", ".join(f"{column} = ${i + 2}" for i, column in enumerate(columns))
            await pool.execute(
                f"UPDATE {table} SET {assignments} WHERE {keyColumn} = $1",
                keyValue,
                *(before[column] for column in columns),
            )


def runTask(task, *args, timeout: float = 120, **kwargs):
    """
    Call a Celery task in a worker thread with a small pool and a cache client of its own, then close both.

    The task runs its coroutine on celery_app's own loop, so the session pool and cache client,
    which belong to the test loop, are set aside for the call and put back afterwards.
    """
    from app.core import cache
    from app.db import connection
    import importlib

    # app.tasks exports the Celery instance under the module's own name, so the module is looked up directly.
    celeryModule = importlib.import_module("app.tasks.celery_app")

    savedPool, savedCache = connection._pool, cache.cacheClient
    outcome: Dict[str, Any] = {}

    def work():
        import asyncio

        import asyncpg

        cache.cacheClient = None
        # The task's loop is created here so its pool can be a small one. A worker's full size
        # pool per task would hold more connections than the tests need.
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        celeryModule._celeryLoop = loop

        async def smallPool():
            return await asyncpg.create_pool(
                connection.getDsn(),
                min_size=1,
                max_size=4,
                statement_cache_size=0,
                init=connection._setupConnection,
            )

        connection._pool = loop.run_until_complete(smallPool())
        try:
            outcome["value"] = task(*args, **kwargs)
        except BaseException as error:
            outcome["error"] = error
        finally:
            loop = celeryModule._celeryLoop
            if loop is not None and not loop.is_closed():
                if connection._pool is not None:
                    loop.run_until_complete(connection._pool.close())
                if cache.cacheClient is not None:
                    loop.run_until_complete(cache.cacheClient.aclose())
                loop.close()
            celeryModule._celeryLoop = None
            connection._pool = savedPool
            cache.cacheClient = savedCache

    worker = threading.Thread(target=work, name="celery-task")
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        raise TimeoutError(f"{task.name} did not finish")
    if "error" in outcome:
        raise outcome["error"]
    return outcome["value"]


async def insertMovie(pool, title: str, tmdbId: int, profileId: Optional[int] = None, **fields) -> int:
    """A monitored movie with no file, returning its id. The caller deletes it."""
    values = {
        "title": title,
        "tmdb_id": tmdbId,
        "media_profile_id": profileId,
        "status": "wanted",
        "monitored": True,
        "has_file": False,
    }
    values.update(fields)
    columns = list(values)
    placeholders = ", ".join(f"${i + 1}" for i in range(len(columns)))
    return await pool.fetchval(
        f"INSERT INTO movies ({', '.join(columns)}) VALUES ({placeholders}) RETURNING id", *values.values()
    )


@pytest.fixture
async def systemAdminClient(adminUser):
    """
    httpx client signed in with every permission system.admin implies, including those defined only in
    app.core.permissions such as system.downloads, the way a real administrator resolves them.
    """
    import httpx

    from app.api.v1.endpoints.auth import get_current_user
    from app.core.permissions import expandPermissions
    from app.main import app

    administrator = adminUser.model_copy(update={"permissions": sorted(expandPermissions({"system.admin"}))})

    async def currentUser():
        return administrator

    app.dependency_overrides[get_current_user] = currentUser
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://kinora.test/api/v1") as client:
        yield client
    app.dependency_overrides.pop(get_current_user, None)
