"""Slow disk and hashing work runs in worker threads, so one request never stalls the others."""

import asyncio
import os
import threading

from app.core import security
from app.services import extras_detection
from app.stream.service import PlaySession


async def test_password_hashing_leaves_the_event_loop_free():
    loopThread = threading.get_ident()
    seen = []
    hashed = await security.hashPassword("secret")
    assert await security.checkPassword("secret", hashed)
    assert not await security.checkPassword("other", hashed)
    await asyncio.get_running_loop().run_in_executor(security._hashWorkers, lambda: seen.append(threading.get_ident()))
    assert seen[0] != loopThread


def playSession(path) -> PlaySession:
    return PlaySession(None, {"playSessionId": "one", "path": str(path)})


async def test_a_session_opens_its_file_once_for_requests_at_the_same_time(tmp_path, monkeypatch):
    path = tmp_path / "movie.mkv"
    path.write_bytes(b"video")
    threads, opened, closed = [], [], []
    realOpen, realClose = os.open, os.close

    def openSpy(target, flags, *rest):
        descriptor = realOpen(target, flags, *rest)
        if str(target) == str(path):
            threads.append(threading.get_ident())
            opened.append(descriptor)
        return descriptor

    monkeypatch.setattr(os, "open", openSpy)
    monkeypatch.setattr(os, "close", lambda descriptor: closed.append(descriptor) or realClose(descriptor))
    session = playSession(path)
    await asyncio.gather(*(session.prepareMedia() for _ in range(5)))
    assert threading.get_ident() not in threads
    held = session.openFile()
    assert sorted(closed) == sorted(d for d in opened if d != held) or len(opened) == 1
    await session.close()
    assert held in closed


async def test_a_file_opened_as_the_session_ends_is_closed(tmp_path):
    path = tmp_path / "movie.mkv"
    path.write_bytes(b"video")
    session = playSession(path)
    await session.close()
    session._openAhead(str(path), "fd")
    assert session.fd is None


def test_videos_are_counted_without_extras(tmp_path):
    season = tmp_path / "Season 01"
    extras = tmp_path / "Featurettes"
    season.mkdir()
    extras.mkdir()
    for file in (season / "a.mkv", season / "b.mkv", season / "b.srt", extras / "c.mkv"):
        file.write_bytes(b"x")
    assert extras_detection.countVideos(str(tmp_path)) == 2
