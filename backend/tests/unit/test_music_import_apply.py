"""Placing an imported file never leaves a stray copy behind, and an album's status follows its track files."""

import os
import shutil

import pytest

from app.services import music_import_apply as apply
from app.services.file_manager import FileManager


class FailingUnlinkManager(FileManager):
    """A move across filesystems that copies the file and then fails to remove the original."""

    def organize_file(self, source_path, destination_path, operation="move"):
        os.makedirs(os.path.dirname(destination_path), exist_ok=True)
        shutil.copy2(source_path, destination_path)
        raise PermissionError(f"Cannot remove {source_path}")


@pytest.fixture(autouse=True)
def noJellyfin(monkeypatch):
    monkeypatch.setattr(apply, "queueLibraryUpdate", lambda paths, kind: None)
    from app.services import jellyfin

    monkeypatch.setattr(jellyfin, "queueLibraryUpdate", lambda paths, kind: None)


def writeSource(tmp_path, content=b"audio"):
    source = tmp_path / "in" / "track.flac"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(content)
    return str(source)


def test_a_move_that_fails_after_copying_removes_the_copy_and_its_folders(tmp_path):
    source = writeSource(tmp_path)
    library = tmp_path / "library"
    library.mkdir()
    destination = str(library / "Artist" / "Album" / "01 - Track.flac")
    with pytest.raises(PermissionError):
        apply.placeFile(FailingUnlinkManager(), source, destination, "move")
    assert os.path.exists(source)
    assert os.listdir(library) == []
    # A later attempt finds the path free.
    assert apply.placeFile(FileManager(), source, destination, "move")
    assert os.path.exists(destination) and not os.path.exists(source)


def test_a_move_out_of_a_read_only_folder_is_refused_before_anything_is_placed(tmp_path):
    source = writeSource(tmp_path)
    destination = str(tmp_path / "library" / "01.flac")
    os.chmod(os.path.dirname(source), 0o555)
    try:
        with pytest.raises(PermissionError, match="Import with copy instead"):
            apply.placeFile(FileManager(), source, destination, "move")
        assert not os.path.exists(os.path.dirname(destination))
        # A copy of the same file is allowed.
        assert apply.placeFile(FileManager(), source, destination, "copy")
        assert os.path.exists(source) and os.path.exists(destination)
    finally:
        os.chmod(os.path.dirname(source), 0o755)


def test_a_file_already_at_its_library_path_gives_no_placement(tmp_path):
    source = writeSource(tmp_path)
    assert apply.placeFile(FileManager(), source, source, "move") is None


def test_undoing_a_move_puts_the_file_back_and_removes_created_folders(tmp_path):
    source = writeSource(tmp_path)
    library = tmp_path / "library"
    library.mkdir()
    destination = str(library / "Artist" / "Album" / "01.flac")
    placement = apply.placeFile(FileManager(), source, destination, "move")
    assert apply.undoPlacement(placement) is None
    assert os.path.exists(source) and os.listdir(library) == []


def test_undoing_a_copy_keeps_it_when_the_original_is_gone(tmp_path):
    source = writeSource(tmp_path)
    destination = str(tmp_path / "library" / "01.flac")
    placement = apply.placeFile(FileManager(), source, destination, "copy")
    os.remove(source)
    assert "copy stays" in apply.undoPlacement(placement)
    assert os.path.exists(destination)


@pytest.mark.parametrize(
    "current, present, total, expected",
    [
        ("wanted", 3, 3, "completed"),
        ("wanted", 2, 3, "wanted"),
        ("completed", 2, 3, "wanted"),
        ("downloading", 3, 3, "downloading"),
        ("wanted", 0, 0, "wanted"),
    ],
)
def test_the_album_status_follows_its_track_files(current, present, total, expected):
    assert apply.albumStatus(current, present, total) == expected
