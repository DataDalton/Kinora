"""Record builders, fake indexers, a fake download client and a small mesh setup shared by the shared work, speed and
insight tests. Every fake stays in this process, so no indexer, tracker or download client is reached."""

import contextlib
import json
import secrets
from dataclasses import dataclass, field

from app.services.download_clients.base import TorrentInfo, TorrentState
from app.services.indexers.base import TorrentRelease
from app.services.mesh import membership, records


class FakePool:
    """Stands in for the application pool and hands out the test's own connection, so code that opens a pool
    connection sees the rows the test wrote inside its transaction."""

    def __init__(self, conn):
        self.conn = conn

    @contextlib.asynccontextmanager
    async def acquire(self):
        yield self.conn


def poolFor(conn):
    async def pool():
        return FakePool(conn)

    return pool


def h() -> str:
    """A random version 1 info hash."""
    return secrets.token_hex(20)


def refusal(fn):
    """The RecordError message fn raises, or None when it raises nothing."""
    try:
        fn()
    except records.RecordError as error:
        return str(error)
    return None


def build(identity, uid, kind, body, **kwargs):
    return records.build(uid, kind, identity.publicKey, body, identity.sign, **kwargs)


def resign(identity, payload):
    return payload, identity.sign(payload.encode()).hex()


def rebuild(identity, record, **changes):
    """The record's payload with envelope fields changed and signed again by the same key."""
    value = json.loads(record.payload)
    value.update(changes)
    return resign(identity, records.canonical(value))


async def store(conn, meshId, record):
    async with conn.transaction():
        return await membership.storeRecord(conn, meshId, record, peerKey=record.author)


async def storeRefusal(conn, meshId, record):
    try:
        await store(conn, meshId, record)
    except records.RecordError as error:
        return str(error)
    return None


@dataclass
class MeshWorld:
    """This instance as owner of two meshes, with members added to the first."""

    owner: object
    members: list
    m1: int
    m2: int
    uid: str
    uid2: str
    extra: dict = field(default_factory=dict)


async def makeWorld(conn, owner, members, name, settings=""):
    """Turn the mesh on for owner, create two meshes and add every member to the first."""
    await conn.execute(
        f"UPDATE mesh_settings SET enabled = TRUE, public_key = $1{settings} WHERE id = 1",
        owner.publicKey,
    )
    m1 = await membership.createMesh(conn, owner, f"{name} test")
    m2 = await membership.createMesh(conn, owner, f"{name} second")
    uid = await conn.fetchval("SELECT mesh_uid FROM meshes WHERE id = $1", m1)
    uid2 = await conn.fetchval("SELECT mesh_uid FROM meshes WHERE id = $1", m2)
    for member in members:
        await membership.writeRecord(
            conn, owner, m1, "member.add", {"key": member.publicKey, "name": member.displayName, "admin": False}
        )
    return MeshWorld(owner, list(members), m1, m2, uid, uid2)


class FakeIndexer:
    """A search and RSS source that never leaves the process and counts every call."""

    def __init__(self, name, releases=None, feed=None):
        self.name = name
        self.searchEnabled = True
        self.calls = []
        self.rssCalls = []
        self.releases = releases or {}
        self.feed = feed or []

    async def search(self, query, category=None, limit=100):
        self.calls.append(query)
        return [TorrentRelease(**{**r, "indexer": self.name}) for r in self.releases.get(query, [])]

    async def get_rss(self, category=None):
        self.rssCalls.append(category)
        return [TorrentRelease(**{**r, "indexer": self.name}) for r in self.feed]


def fakeRelease(title, infoHash=None, seeders=12):
    infoHash = infoHash or h()
    return {
        "title": title,
        "info_hash": infoHash,
        "magnet": f"magnet:?xt=urn:btih:{infoHash}",
        "seeders": seeders,
        "size": 1000,
    }


def newFakes():
    return {name: FakeIndexer(name) for name in ("1337x", "YTS", "Nyaa", "ext.to")}


@contextlib.contextmanager
def patchedSearch(conn, fakes):
    """Point every pool at the test connection and every indexer at the fakes, and make the download client fail."""
    import app.db as db
    import app.services.automation.search_engine as engineModule
    import app.services.release_index as releaseIndex
    import app.services.search_log as searchLog
    import app.tasks.rss_monitor as rssMonitor
    from app.services import indexer_health
    from app.services.indexers.custom import registry as customRegistry

    saved = []

    def setSaved(obj, name, value):
        saved.append((obj, name, getattr(obj, name)))
        setattr(obj, name, value)

    async def noClient(*args, **kwargs):
        raise AssertionError("a download client was asked for")

    async def nothing(*args, **kwargs):
        return None

    engine = engineModule.search_engine
    for module in (db, releaseIndex, searchLog, rssMonitor):
        setSaved(module, "get_pool", poolFor(conn))
    setSaved(engineModule, "get_qbittorrent_client", noClient)
    setSaved(rssMonitor, "get_qbittorrent_client", noClient)
    setSaved(engineModule, "cacheGet", nothing)
    setSaved(engineModule, "cacheSet", nothing)
    setSaved(indexer_health, "record_success", nothing)
    setSaved(indexer_health, "record_failure", nothing)
    setSaved(customRegistry, "ensureLoaded", nothing)
    setSaved(customRegistry, "searchIndexers", lambda scope: [])
    setSaved(customRegistry, "rssIndexers", lambda: [f for f in fakes.values() if getattr(f, "custom", False)])
    setSaved(
        customRegistry,
        "byName",
        lambda name: fakes.get(name) if getattr(fakes.get(name), "custom", False) else None,
    )
    setSaved(engine, "general_indexers", [fakes["1337x"], fakes["YTS"]])
    setSaved(engine, "show_indexers", [fakes["1337x"]])
    setSaved(engine, "anime_indexers", [fakes["Nyaa"]])
    setSaved(engine, "music_indexers", [fakes["1337x"]])
    setSaved(engine, "nyaa_indexer", fakes["Nyaa"])
    setSaved(engine, "_indexer_by_name", lambda name: fakes.get(name))
    setSaved(engineModule, "leetx_indexer", fakes["1337x"])
    setSaved(engineModule, "yts_indexer", fakes["YTS"])
    try:
        yield
    finally:
        for obj, name, value in reversed(saved):
            setattr(obj, name, value)


class FakeClient:
    """A qBittorrent stand-in that never leaves the process and records every addPeers call."""

    def __init__(self):
        self.torrents = []
        self.peerLists = {}
        self.props = {}
        self.prefs = {"listen_port": 51413, "max_connec_per_torrent": 100}
        self.added = []

    async def get_torrents(self, *args, **kwargs):
        return list(self.torrents)

    async def get_torrent_peers(self, infoHash):
        return self.peerLists.get(infoHash.lower(), {})

    async def get_torrent_properties(self, infoHash):
        return self.props.get(
            infoHash.lower(), {"is_private": False, "nb_connections": 0, "nb_connections_limit": 100}
        )

    async def get_preferences(self):
        return dict(self.prefs)

    async def add_peers(self, infoHash, peerList):
        self.added.append((infoHash.lower(), list(peerList)))
        return True

    async def ban_peers(self, *args, **kwargs):
        raise AssertionError("a peer was banned")


def torrent(infoHash, state=TorrentState.DOWNLOADING, progress=0.5, speed=1000, size=10_000_000, tags=None):
    return TorrentInfo(
        hash=infoHash,
        name="t",
        state=state,
        progress=progress,
        download_speed=speed,
        upload_speed=0,
        downloaded=0,
        uploaded=0,
        size=size,
        seeders=1,
        leechers=1,
        ratio=0.0,
        tags=tags or [],
    )


async def addRelease(
    conn,
    infoHash,
    title=None,
    indexer="YTS",
    source="YTS",
    private=False,
    uploader=None,
    group=None,
    word="zqmeshunit",
):
    """Insert an indexed release this instance found on a site."""
    from app.services import release_vocab

    title = title or f"{word} {infoHash[:6]} 2020 1080p WEB-DL x264-GRP"
    await conn.execute(
        "INSERT INTO releases (dedupe_key, info_hash, title, normalized_title, indexer, mesh_source, seeders, "
        "private_torrent, uploader, release_group, quality) VALUES ($1, $1, $2, $2, $3, $4, 10, $5, $6, $7, $8)",
        infoHash,
        title,
        indexer,
        source,
        private,
        uploader,
        group,
        release_vocab.parseVideoTitle(title)["quality"],
    )


@contextlib.contextmanager
def kindsWithout(kinds):
    """Remove record kinds from the known table, as a node running an older version would see them."""
    saved = dict(records.KINDS)
    for kind in kinds:
        del records.KINDS[kind]
    try:
        yield
    finally:
        records.KINDS.clear()
        records.KINDS.update(saved)


@contextlib.contextmanager
def dailyLimit(kind, limit):
    """Lower one kind's daily limit for the duration of the block."""
    import dataclasses

    saved = records.KINDS[kind]
    records.KINDS[kind] = dataclasses.replace(saved, dailyLimit=limit)
    try:
        yield
    finally:
        records.KINDS[kind] = saved
