"""The encrypted backup file, for every size around a chunk and every way it can be damaged."""

import io
import os

import pytest

from app.services import backup_file

PASSWORD = "a long password"
CHUNK = 64


@pytest.fixture(autouse=True)
def quickFormat(monkeypatch):
    monkeypatch.setattr(backup_file, "CHUNK_BYTES", CHUNK)
    monkeypatch.setattr(backup_file, "ARGON2_MEMORY_KIB", 64)
    monkeypatch.setattr(backup_file, "ARGON2_ITERATIONS", 1)


def encrypted(tmp_path, content):
    source, target = tmp_path / "plain", tmp_path / "file.kinora"
    source.write_bytes(content)
    backup_file.encryptFile(str(source), str(target), PASSWORD)
    return target.read_bytes()


def opened(tmp_path, data, password=PASSWORD):
    target = tmp_path / "opened"
    backup_file.decryptFile(io.BytesIO(data), str(target), password)
    return target.read_bytes()


@pytest.mark.parametrize("size", [0, 1, CHUNK - 1, CHUNK, CHUNK + 1, CHUNK * 3, CHUNK * 3 + 5])
def test_it_opens_to_the_same_bytes(tmp_path, size):
    content = os.urandom(size)
    assert opened(tmp_path, encrypted(tmp_path, content)) == content


def test_a_wrong_password_or_a_changed_file_is_refused(tmp_path):
    data = encrypted(tmp_path, os.urandom(CHUNK * 3))
    with pytest.raises(backup_file.BackupFileError, match="password"):
        opened(tmp_path, data, "another password")
    body = data.index(b"\n", len(backup_file.MAGIC)) + 1
    step = CHUNK + backup_file.TAG_BYTES
    first, second, third = data[body : body + step], data[body + step : body + 2 * step], data[body + 2 * step :]
    head = data[:body]
    for changed in (
        head + first + second,  # cut short
        head + second + first + third,  # reordered
        head + first + second + bytes([third[0] ^ 1]) + third[1:],
        head.replace(b'"version": 1', b'"version":  1') + first + second + third,
        head,
    ):
        with pytest.raises(backup_file.BackupFileError):
            opened(tmp_path, changed)


@pytest.mark.parametrize("data", [b"", b"SELECT 1;", b"PK\x03\x04", backup_file.MAGIC, backup_file.MAGIC + b"{}\n"])
def test_other_files_are_not_backups(tmp_path, data):
    with pytest.raises(backup_file.BackupFileError, match="not a Kinora backup"):
        opened(tmp_path, data)


def test_a_newer_format_asks_for_an_update(tmp_path):
    data = encrypted(tmp_path, b"content").replace(b'"version": 1', b'"version": 2')
    with pytest.raises(backup_file.BackupFileError, match="newer"):
        opened(tmp_path, data)
