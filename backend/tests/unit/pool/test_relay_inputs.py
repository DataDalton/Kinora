"""Which files the relay opens for a job, only files inside the library that still match what the caller saw."""

import os

import pytest

from app.services.pool import relay as relayModule


def entry(path):
    info = os.stat(path)
    return {"path": str(path), "size": info.st_size, "mtimeNs": info.st_mtime_ns}


@pytest.fixture
def library(tmp_path, monkeypatch):
    root = tmp_path / "library"
    root.mkdir()
    monkeypatch.setattr(relayModule, "INPUT_ROOTS", (os.path.realpath(root),))
    return root


def test_inputs_inside_the_library_open(library):
    movie = library / "Movie.mkv"
    movie.write_bytes(b"movie")
    descriptors = relayModule.Relay(detectServer=False)._openInputs([entry(movie)])
    try:
        assert os.pread(descriptors[0], 5, 0) == b"movie"
    finally:
        for descriptor in descriptors:
            os.close(descriptor)


def test_inputs_outside_the_library_are_refused(library, tmp_path):
    secret = tmp_path / "secret.key"
    secret.write_bytes(b"key")
    link = library / "Linked.mkv"
    os.symlink(secret, link)
    relay = relayModule.Relay(detectServer=False)
    for path in (str(secret), str(library / ".." / "secret.key"), str(link), "secret.key"):
        with pytest.raises(ValueError):
            relay._openInputs([dict(entry(secret), path=path)])


def test_an_input_that_changed_is_refused_and_nothing_stays_open(library):
    first, second = library / "One.mkv", library / "Two.mkv"
    first.write_bytes(b"one")
    second.write_bytes(b"two")
    before = len(os.listdir("/proc/self/fd"))
    changed = dict(entry(second), size=99)
    with pytest.raises(ValueError):
        relayModule.Relay(detectServer=False)._openInputs([entry(first), changed])
    assert len(os.listdir("/proc/self/fd")) == before
