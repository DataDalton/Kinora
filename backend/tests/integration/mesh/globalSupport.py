"""Fakes and row builders shared by the global mesh integration tests.

FakeQbittorrent and FakeTransferClient stand in for qBittorrent and never leave the process.
"""

import contextlib
import secrets
import time

from app.services.download_clients.base import TorrentInfo
from app.services.download_clients.qbittorrent import stateFromRaw
from app.services.mesh import globalrecords, records

# Port the fake qBittorrent reports as its listen port.
BT_PORT = 41301

# The weight the mesh node gives a key a full quota.KEY_MATURE_DAYS old.
MATURE = lambda key: 1.0  # noqa: E731


def h40() -> str:
    """A random info hash."""
    return secrets.token_hex(20)


async def insertRelease(
    conn,
    infoHash,
    indexer="YTS",
    meshSource="YTS",
    title="Zq Readable Title 2025 1080p",
    private=False,
    origin=None,
    seeders=5,
):
    """A release row as an indexer search would leave it."""
    await conn.execute(
        "INSERT INTO releases (dedupe_key, info_hash, title, normalized_title, indexer, mesh_source, private_torrent, "
        "mesh_origin_key, size, seeders, leechers, first_seen_at, last_seen_at) "
        "VALUES ($1, $2, $3::text, lower($3::text), $4, $5, $6, $7, 1000, $8, 1, NOW(), NOW())",
        secrets.token_hex(8),
        infoHash,
        title,
        indexer,
        meshSource,
        private,
        origin,
        seeders,
    )


async def addCustomIndexer(conn, name="ZqCustom"):
    """A public custom indexer that shares in private meshes."""
    await conn.execute(
        "INSERT INTO custom_indexers (name, kind, base_url, is_private) VALUES ($1, 'torznab', 'https://example.invalid', FALSE)",
        name,
    )
    await conn.execute("INSERT INTO indexer_sharing (indexer, share) VALUES ($1, TRUE)", name)


async def enableMesh(conn, identity, globalOn=False):
    """Turn the mesh on with this identity's key, and the global switch when asked."""
    await conn.execute(
        "UPDATE mesh_settings SET enabled = TRUE, public_key = $1, global_enabled = $2 WHERE id = 1",
        identity.publicKey,
        globalOn,
    )


def globalRecord(identity, kind, body):
    """A record signed by identity for the global mesh."""
    return records.build(globalrecords.GLOBAL_MESH_UID, kind, identity.publicKey, body, identity.sign)


def hashedRecords(identity, hashes, title, site="YTS"):
    """release.hashed bundles naming each hash under the digest of title."""
    now = int(time.time())
    entries = [
        {
            "hash": infoHash,
            "name": globalrecords.titleDigest(title),
            "size": 1000,
            "site": site,
            "seeders": 5,
            "leechers": 1,
            "seen": now,
        }
        for infoHash in hashes
    ]
    return globalrecords.hashedBundles(identity, entries)


class ConnectionPool:
    """A pool whose every acquire returns the one connection a test holds, so code that acquires sees its rows."""

    def __init__(self, conn):
        self.conn = conn

    @contextlib.asynccontextmanager
    async def acquire(self):
        yield self.conn


class FakeNode:
    """The parts of a mesh node GlobalNetwork reads."""

    def __init__(self, conn, identity):
        from app.services.mesh.vivaldi import Vivaldi

        self.identity = identity
        self.port = 4100
        self.vivaldi = Vivaldi()
        self.pool = ConnectionPool(conn)
        self.networkLost = False
        self.active = True


class FakeQbittorrent:
    """A qBittorrent stand-in holding torrents, peer lists and properties in memory."""

    def __init__(self):
        self.torrents = {}
        self.peerLists = {}
        self.props = {}
        self.prefs = {
            "listen_port": BT_PORT,
            "max_connec_per_torrent": 100,
            "max_uploads_per_torrent": 4,
            "max_uploads": 20,
        }
        self.added = []
        self.limits = []
        self.banned = []
        self.propertyReads = 0

    def torrent(self, infoHash, raw="stalledUP", progress=1.0, upLimit=0, tags=None):
        self.torrents[infoHash] = {"raw": raw, "progress": progress, "up_limit": upLimit, "tags": list(tags or [])}

    def info(self, infoHash):
        entry = self.torrents[infoHash]
        return TorrentInfo(
            hash=infoHash,
            name="t",
            state=stateFromRaw(entry["raw"]),
            progress=entry["progress"],
            download_speed=0,
            upload_speed=0,
            downloaded=0,
            uploaded=0,
            size=1000,
            seeders=1,
            leechers=1,
            ratio=0.0,
            tags=list(entry["tags"]),
            save_path="/downloads",
            up_limit=entry["up_limit"],
            raw_state=entry["raw"],
        )

    async def get_torrents(self, *args, **kwargs):
        return [self.info(infoHash) for infoHash in self.torrents]

    async def get_torrent_peers(self, infoHash):
        return self.peerLists.get(infoHash.lower(), {})

    async def get_torrent_properties(self, infoHash):
        self.propertyReads += 1
        return self.props.get(
            infoHash.lower(), {"is_private": False, "nb_connections": 0, "nb_connections_limit": 100}
        )

    async def get_preferences(self):
        return dict(self.prefs)

    async def add_peers(self, infoHash, peerList):
        self.added.append((infoHash.lower(), list(peerList)))
        return True

    async def ban_peers(self, *args, **kwargs):
        self.banned.append(args)

    async def set_upload_limit(self, infoHash, limit):
        self.limits.append((infoHash, limit))
        self.torrents[infoHash]["up_limit"] = limit


class FakeTransferClient:
    """A download client reporting fixed transfer totals and peer lists, recording every upload limit set."""

    def __init__(self, upBps=0, downBps=0, rateLimit=0, peerLists=None):
        self.info = {"up_info_speed": upBps, "dl_info_speed": downBps, "up_rate_limit": rateLimit}
        self.peerLists = peerLists or {}
        self.limits = []

    async def get_transfer_info(self):
        return self.info

    async def get_torrent_peers(self, infoHash):
        return self.peerLists.get(infoHash.lower(), {})

    async def set_upload_limit(self, infoHash, limit):
        self.limits.append((infoHash, limit))
        return True

    async def get_torrents(self):
        return []

    async def get_preferences(self):
        return {}
