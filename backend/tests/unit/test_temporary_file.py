"""A temporary download on a server that offers to open files itself, as the real one does."""

import pytest

from app.core.temporary_file import TemporaryFileResponse


def _scope():
    return {
        "type": "http",
        "method": "POST",
        "headers": [],
        "asgi": {"spec_version": "2.4"},
        "extensions": {"http.response.pathsend": {}},
    }


async def _receive():
    return {"type": "http.disconnect"}


def _temporaryFile(tmp_path):
    folder = tmp_path / "download"
    folder.mkdir()
    (folder / "backup.kinora").write_bytes(b"backup")
    return folder, TemporaryFileResponse(str(folder / "backup.kinora"), str(folder), filename="backup.kinora")


async def test_the_bytes_are_sent_before_the_folder_goes(tmp_path):
    folder, response = _temporaryFile(tmp_path)
    sent = []

    async def send(message):
        sent.append(message)

    await response(_scope(), _receive, send)
    assert "http.response.pathsend" not in [m["type"] for m in sent]
    assert b"".join(m.get("body", b"") for m in sent) == b"backup"
    assert not folder.exists()


async def test_the_folder_goes_when_the_client_leaves(tmp_path):
    folder, response = _temporaryFile(tmp_path)

    async def send(message):
        raise OSError("gone")

    with pytest.raises(Exception):
        await response(_scope(), _receive, send)
    assert not folder.exists()
