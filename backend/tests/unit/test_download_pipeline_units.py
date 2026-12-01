"""File placement, torrent file listing, finished states and import error classes of the download pipeline."""

import errno
import os

import pytest

from app.services import torrent_contents
from app.services.download_clients.base import TorrentState
from app.services.file_manager import FileManager
from app.services.torrent_validator import ValidationReport, ValidationResult, validationFailed
from app.tasks import download_monitor
from tests.integration.apiSupport import FakeDownloadClient, makeTorrent


def _write(path, content: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def test_a_hardlink_never_replaces_a_different_library_file(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.jellyfin.queueLibraryUpdate", lambda paths, kind: None)
    source = _write(tmp_path / "downloads" / "new.mkv", b"new")
    existing = _write(tmp_path / "library" / "Movie.mkv", b"existing")
    with pytest.raises(FileExistsError):
        FileManager().organize_file(str(source), str(existing), "hardlink")
    assert existing.read_bytes() == b"existing"


def test_organize_file_raises_instead_of_returning_false(tmp_path):
    source = _write(tmp_path / "downloads" / "new.mkv", b"new")
    with pytest.raises(ValueError):
        FileManager().organize_file(str(source), str(tmp_path / "library" / "Movie.mkv"), "symlink")


def test_link_into_library_keeps_an_existing_file_and_lands_beside_it(tmp_path):
    source = _write(tmp_path / "downloads" / "new.mkv", b"new")
    existing = _write(tmp_path / "library" / "Movie.mkv", b"existing")
    landed = FileManager().link_into_library(str(source), str(existing))
    assert landed == str(tmp_path / "library" / "Movie.2.mkv")
    assert existing.read_bytes() == b"existing"
    assert os.path.samefile(landed, source)


def test_link_into_library_copies_when_hardlinks_are_off(tmp_path):
    source = _write(tmp_path / "downloads" / "new.mkv", b"new")
    destination = tmp_path / "library" / "Movie.mkv"
    manager = FileManager(use_hardlinks=False)
    landed = manager.link_into_library(str(source), str(destination))
    assert landed == str(destination)
    assert not os.path.samefile(landed, source)
    assert destination.read_bytes() == b"new"
    # A second import of the same copy is recognised and does not add a numbered duplicate.
    assert manager.link_into_library(str(source), str(destination)) == str(destination)


def test_link_into_library_copies_across_filesystems(tmp_path, monkeypatch):
    source = _write(tmp_path / "downloads" / "new.mkv", b"new")
    destination = tmp_path / "library" / "Movie.mkv"

    def crossDevice(src, dst):
        raise OSError(errno.EXDEV, "Invalid cross-device link")

    monkeypatch.setattr(os, "link", crossDevice)
    assert FileManager().link_into_library(str(source), str(destination)) == str(destination)
    assert destination.read_bytes() == b"new"


def test_link_into_library_raises_other_link_errors(tmp_path, monkeypatch):
    source = _write(tmp_path / "downloads" / "new.mkv", b"new")

    def denied(src, dst):
        raise OSError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(os, "link", denied)
    with pytest.raises(PermissionError):
        FileManager().link_into_library(str(source), str(tmp_path / "library" / "Movie.mkv"))


def _diskFullCopy(src, dst, **kwargs):
    """A copy that writes part of the file and then fails the way a full disk does."""
    with open(dst, "wb") as partial:
        partial.write(b"ne")
    raise OSError(errno.ENOSPC, "No space left on device")


def test_a_failed_copy_leaves_no_partial_file_and_no_numbered_copies(tmp_path, monkeypatch):
    source = _write(tmp_path / "downloads" / "new.mkv", b"new")
    library = tmp_path / "library"
    monkeypatch.setattr("shutil.copy2", _diskFullCopy)
    manager = FileManager(use_hardlinks=False)
    for _attempt in range(2):
        with pytest.raises(OSError):
            manager.link_into_library(str(source), str(library / "Movie.mkv"))
    assert os.listdir(library) == []


def test_a_failed_replacing_copy_keeps_the_old_file(tmp_path, monkeypatch):
    source = _write(tmp_path / "downloads" / "new.mkv", b"new")
    existing = _write(tmp_path / "library" / "Movie.mkv", b"existing")
    monkeypatch.setattr("shutil.copy2", _diskFullCopy)
    with pytest.raises(OSError):
        FileManager(use_hardlinks=False).link_into_library(str(source), str(existing), replace_existing=True)
    assert existing.read_bytes() == b"existing"
    assert os.listdir(existing.parent) == ["Movie.mkv"]


def test_a_replacing_import_puts_the_new_file_in_place(tmp_path):
    source = _write(tmp_path / "downloads" / "new.mkv", b"new")
    existing = _write(tmp_path / "library" / "Movie.mkv", b"existing")
    landed = FileManager().link_into_library(str(source), str(existing), replace_existing=True)
    assert landed == str(existing)
    assert os.path.samefile(landed, source)
    assert os.listdir(existing.parent) == ["Movie.mkv"]


def test_a_different_file_of_the_same_size_and_second_is_not_the_same_file(tmp_path):
    source = _write(tmp_path / "downloads" / "new.mkv", b"aaa")
    other = _write(tmp_path / "library" / "Movie.mkv", b"bbb")
    stamp = os.stat(source).st_mtime_ns
    second = stamp - stamp % 1_000_000_000
    os.utime(source, ns=(second + 100, second + 100))
    os.utime(other, ns=(second + 200, second + 200))
    assert not FileManager.is_same_file(source, other)
    os.utime(other, ns=(second + 100, second + 100))
    assert FileManager.is_same_file(source, other)


async def test_build_context_runs_the_probe_off_the_event_loop(monkeypatch):
    import threading

    from app.services import naming_tokens

    probeThreads = []

    def probe(path):
        probeThreads.append(threading.current_thread())
        return {"quality": "1080p", "video": {}, "audio": []}

    monkeypatch.setattr(naming_tokens.metadata_extractor, "extract_metadata", probe)
    context = await naming_tokens.buildContext(
        naming_tokens.build_movie_context, {"title": "Movie"}, "/library/movie.mkv", "Movie.2021.1080p"
    )
    assert context["Quality Resolution"] == "1080p"
    assert probeThreads and probeThreads[0] is not threading.current_thread()


async def test_a_listed_file_missing_from_disk_is_reported_as_missing(tmp_path):
    _write(tmp_path / "Pack" / "Show.S01E01.mkv", b"1")
    torrent = makeTorrent("a" * 40, "Pack", save_path=str(tmp_path))
    client = FakeDownloadClient(
        files={
            "a"
            * 40: [
                {"index": 0, "name": "Pack/Show.S01E01.mkv", "size": 1},
                {"index": 1, "name": "Pack/Show.S01E02.mkv", "size": 1},
            ]
        }
    )
    files, missing = await torrent_contents.getTorrentFiles(client, torrent)
    assert [f.relativePath for f in files] == ["Pack/Show.S01E01.mkv"]
    assert missing == ["Pack/Show.S01E02.mkv"]
    # A file deselected in the client is never downloaded, so its absence is expected.
    client.files["a" * 40][1]["priority"] = 0
    files, missing = await torrent_contents.getTorrentFiles(client, torrent)
    assert [f.relativePath for f in files] == ["Pack/Show.S01E01.mkv"]
    assert missing == []


@pytest.mark.parametrize(
    "state, progress, finished",
    [
        (TorrentState.SEEDING, 1.0, True),
        (TorrentState.PAUSED, 1.0, True),
        (TorrentState.QUEUED, 1.0, True),
        (TorrentState.CHECKING, 1.0, False),
        (TorrentState.ERROR, 1.0, False),
        (TorrentState.PAUSED, 0.5, False),
        (TorrentState.DOWNLOADING, 0.99, False),
    ],
)
def test_only_finished_states_are_claimed_for_import(state, progress, finished):
    assert download_monitor.isFinished(makeTorrent("b" * 40, "T", state=state, progress=progress)) is finished


def _report(result):
    return ValidationReport(result, [], [], [], 0, 0, 0, "")


def test_validation_failed_leaves_out_passed_and_pending():
    assert not validationFailed(_report(ValidationResult.PASSED))
    assert not validationFailed(_report(ValidationResult.PENDING))
    assert validationFailed(_report(ValidationResult.FAILED_FORBIDDEN))
    assert validationFailed(_report(ValidationResult.FAILED_NO_VALID))
    assert validationFailed(_report(ValidationResult.FAILED_ARCHIVE))


def test_transient_import_errors():
    assert download_monitor._isTransientImportError(torrent_contents.TorrentFilesNotReady(["x"]))
    assert download_monitor._isTransientImportError(OSError(errno.ENOSPC, "No space left on device"))
    assert not download_monitor._isTransientImportError(ValueError("bad naming format"))
    assert not download_monitor._isTransientImportError(KeyError("title"))
