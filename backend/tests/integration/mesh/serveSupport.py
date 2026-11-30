"""Shared pieces of the serving, seed help, fold in, backup and health tests.

A fake qBittorrent that never leaves the process, helpers that build and store signed records,
and the meshWorld fixture with this instance owning two private meshes and four members in the
first. Test modules import the fixtures they use, so pytest finds them there.
"""

import contextlib
import os
import secrets
import sys
from dataclasses import dataclass
from typing import List

import pytest

from app.services.download_clients.base import TorrentInfo
from app.services.download_clients.qbittorrent import stateFromRaw
from app.services.mesh import membership, records
from app.services.mesh.identity import Identity
from app.services.mesh.protocol import ProtocolError
from tests.helpers.mesh import makeIdentity

# Serving, raised slots, the have list, mesh peers and the shared facts default to on. The
# serving tests start with each of them off and turn on what a test needs.
SERVE_SWITCHES_OFF = (
    "UPDATE mesh_settings SET serve_mode = 'off', raise_upload_slots = FALSE, have_mode = 'off', peers_mode = 'off', "
    "share_confirmations = FALSE, share_speed = FALSE, share_truth = FALSE, share_title_matches = FALSE, "
    "share_subtitles = FALSE, seed_help_mode = 'off', seed_help_rare = FALSE WHERE id = 1"
)


class FakeQb:
    """
    A qBittorrent stand-in kept in memory. It renames files on disk the way libtorrent does when
    the old file exists, and rechecks by comparing the files at the save path with the swarm's
    content. It deletes nothing on disk, and banning a peer fails the test.
    """

    def __init__(self):
        self.swarm = {}
        self.torrents = {}
        self.peerLists = {}
        self.props = {}
        self.prefs = {
            "listen_port": 51413,
            "max_connec_per_torrent": 100,
            "max_uploads_per_torrent": 4,
            "max_uploads": 20,
        }
        self.added = []
        self.deleted = []
        self.prefChanges = []
        self.limits = []
        self.renames = []
        self.magnets = []
        self.filesAdded = []
        self.paused = []
        self.resumed = []

    def addSwarm(self, infoHash, files, private=False):
        self.swarm[infoHash] = {"files": files, "private": private}

    def torrent(
        self,
        infoHash,
        raw="stalledUP",
        progress=1.0,
        size=1000,
        tags=None,
        upLimit=0,
        uploaded=0,
        uploadSpeed=0,
        savePath="/downloads",
    ):
        self.torrents[infoHash] = {
            "raw": raw,
            "progress": progress,
            "size": size,
            "tags": list(tags or []),
            "up_limit": upLimit,
            "uploaded": uploaded,
            "upload_speed": uploadSpeed,
            "save_path": savePath,
            "names": None,
            "skipped": set(),
            "downloaded": 0,
            "download_speed": 0,
        }

    def info(self, infoHash):
        t = self.torrents[infoHash]
        return TorrentInfo(
            hash=infoHash,
            name="t",
            state=stateFromRaw(t["raw"]),
            progress=t["progress"],
            download_speed=t["download_speed"],
            upload_speed=t["upload_speed"],
            downloaded=t["downloaded"],
            uploaded=t["uploaded"],
            size=t["size"],
            seeders=1,
            leechers=1,
            ratio=0.0,
            tags=list(t["tags"]),
            save_path=t["save_path"],
            up_limit=t["up_limit"],
            raw_state=t["raw"],
        )

    def infoByHash(self):
        return {x: self.info(x) for x in self.torrents}

    async def get_torrents(self, *args, **kwargs):
        return [self.info(x) for x in self.torrents]

    async def get_torrent(self, infoHash):
        return self.info(infoHash.lower()) if infoHash.lower() in self.torrents else None

    async def webapi_version(self):
        return (2, 11, 2)

    async def add_torrent(self, magnet, tags=None, known_hash=None, stop_condition=None, **kwargs):
        self.magnets.append((magnet, list(tags or []), stop_condition))
        self.torrent(known_hash, raw="metaDL", progress=0.0, size=0, tags=tags)
        return known_hash

    def deliverMetadata(self, infoHash):
        t = self.torrents[infoHash]
        files = self.swarm[infoHash]["files"]
        t["names"] = [n for n, _c in files]
        t["size"] = sum(len(c) for _n, c in files)
        t["raw"] = "stoppedDL"

    async def get_torrent_files(self, infoHash):
        t = self.torrents[infoHash]
        files = self.swarm[infoHash]["files"]
        return [{"index": i, "name": t["names"][i], "size": len(c)} for i, (_n, c) in enumerate(files)]

    async def get_torrent_properties(self, infoHash):
        if infoHash in self.props:
            return self.props[infoHash]
        private = self.swarm.get(infoHash, {}).get("private", False)
        return {"is_private": private, "nb_connections": 0, "nb_connections_limit": 100}

    async def export_torrent(self, infoHash):
        return b"d4:hash40:" + infoHash.encode() + b"e"

    async def pause_torrent(self, infoHash):
        t = self.torrents[infoHash.lower()]
        self.paused.append(infoHash.lower())
        t["raw"] = "stoppedUP" if t["progress"] >= 1 else "stoppedDL"
        t["download_speed"] = 0

    async def resume_torrent(self, infoHash):
        t = self.torrents[infoHash.lower()]
        self.resumed.append(infoHash.lower())
        t["raw"] = "stalledUP" if t["progress"] >= 1 else "downloading"

    async def delete_torrent(self, infoHash, delete_files=False):
        self.deleted.append((infoHash.lower(), delete_files))
        self.torrents.pop(infoHash.lower(), None)

    async def add_torrent_file(self, fileBytes, save_path, tags=None, stopped=True):
        infoHash = fileBytes[10:50].decode()
        self.filesAdded.append((infoHash, save_path, list(tags or []), stopped))
        self.torrent(
            infoHash, raw="stoppedDL" if stopped else "downloading", progress=0.0, tags=tags, savePath=save_path
        )
        files = self.swarm[infoHash]["files"]
        self.torrents[infoHash]["names"] = [n for n, _c in files]
        self.torrents[infoHash]["size"] = sum(len(c) for _n, c in files)

    async def set_download_limit(self, infoHash, limit):
        self.limits.append(("down", infoHash.lower(), limit))

    async def set_upload_limit(self, infoHash, limit):
        self.limits.append(("up", infoHash.lower(), limit))
        self.torrents[infoHash.lower()]["up_limit"] = limit

    async def rename_file(self, infoHash, oldPath, newPath):
        t = self.torrents[infoHash.lower()]
        index = t["names"].index(oldPath)
        old = os.path.join(t["save_path"], oldPath)
        if os.path.exists(old):
            os.makedirs(os.path.dirname(os.path.join(t["save_path"], newPath)), exist_ok=True)
            os.replace(old, os.path.join(t["save_path"], newPath))
        t["names"][index] = newPath
        self.renames.append((infoHash.lower(), oldPath, newPath))

    async def set_file_priority(self, infoHash, indexes, priority):
        if priority == 0:
            self.torrents[infoHash.lower()]["skipped"].update(indexes)

    async def recheck_torrent(self, infoHash):
        self.torrents[infoHash.lower()]["raw"] = "checkingDL"

    def finishCheck(self, infoHash):
        t = self.torrents[infoHash]
        files = self.swarm[infoHash]["files"]
        wanted = matched = 0
        for i, (_n, content) in enumerate(files):
            if i in t["skipped"]:
                continue
            wanted += len(content)
            path = os.path.join(t["save_path"], t["names"][i])
            try:
                with open(path, "rb") as f:
                    if f.read() == content:
                        matched += len(content)
            except OSError:
                pass
        t["progress"] = matched / wanted if wanted else 0.0
        t["raw"] = "stoppedUP" if t["progress"] >= 1 else "stoppedDL"

    async def remove_tags(self, infoHash, tags):
        t = self.torrents[infoHash.lower()]
        t["tags"] = [x for x in t["tags"] if x not in tags]

    async def get_preferences(self):
        return dict(self.prefs)

    async def set_preferences(self, prefs):
        self.prefChanges.append(dict(prefs))
        self.prefs.update(prefs)

    async def get_torrent_peers(self, infoHash):
        return self.peerLists.get(infoHash.lower(), {})

    async def add_peers(self, infoHash, peerList):
        self.added.append((infoHash.lower(), list(peerList)))
        return True

    async def ban_peers(self, *args, **kwargs):
        raise AssertionError("a peer was banned")


def newHash() -> str:
    return secrets.token_hex(20)


def build(identity, uid, kind, body, **kwargs):
    return records.build(uid, kind, identity.publicKey, body, identity.sign, **kwargs)


def refusal(fn, errors=(records.RecordError, ProtocolError)):
    """The message of the refusal fn raises, or None when it is accepted."""
    try:
        fn()
    except errors as e:
        return str(e)
    return None


async def store(conn, meshId, record):
    async with conn.transaction():
        return await membership.storeRecord(conn, meshId, record, peerKey=record.author)


async def storeRefusal(conn, meshId, record):
    try:
        await store(conn, meshId, record)
    except records.RecordError as e:
        return str(e)
    return None


def writeFile(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(content)


def readFile(path):
    with open(path, "rb") as f:
        return f.read()


@dataclass
class MeshWorld:
    conn: object
    owner: Identity
    members: List[Identity]
    m1: int
    m2: int
    uid: str

    @property
    def bravo(self):
        return self.members[0]

    @property
    def charlie(self):
        return self.members[1]

    @property
    def delta(self):
        return self.members[2]

    @property
    def echo(self):
        return self.members[3]


@pytest.fixture
async def meshWorld(txConn, allowPrivateAddresses):
    """This instance with the mesh on, owning two private meshes, with four members added to the first."""
    owner = makeIdentity("Alpha")
    members = [makeIdentity(name) for name in ("Bravo", "Charlie", "Delta", "Echo")]
    await txConn.execute("UPDATE mesh_settings SET enabled = TRUE, public_key = $1 WHERE id = 1", owner.publicKey)
    m1 = await membership.createMesh(txConn, owner, "First test mesh")
    m2 = await membership.createMesh(txConn, owner, "Second test mesh")
    uid = await txConn.fetchval("SELECT mesh_uid FROM meshes WHERE id = $1", m1)
    for member in members:
        await membership.writeRecord(
            txConn, owner, m1, "member.add", {"key": member.publicKey, "name": member.displayName, "admin": False}
        )
    return MeshWorld(txConn, owner, members, m1, m2, uid)


class FakePool:
    """Hands out the test connection, so code that opens its own connection sees the rolled back data."""

    def __init__(self, conn):
        self.conn = conn

    @contextlib.asynccontextmanager
    async def acquire(self):
        yield self.conn

    def __getattr__(self, name):
        return getattr(self.conn, name)


@pytest.fixture
def poolOnConn(txConn, monkeypatch):
    """Points every get_pool in the app modules at the test connection for the rest of the test."""
    import app.db as db

    original = db.get_pool
    fake = FakePool(txConn)

    async def fakeGetPool():
        return fake

    for module in list(sys.modules.values()):
        if getattr(module, "__name__", "").startswith("app") and getattr(module, "get_pool", None) is original:
            monkeypatch.setattr(module, "get_pool", fakeGetPool)
    return fake
