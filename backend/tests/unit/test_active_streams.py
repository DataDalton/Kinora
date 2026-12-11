"""Recorded deletes list what a delete would remove and later remove only files that are still the same."""

import os

from app.services.playback.active_streams import mergePendingEntry, runSnapshotDelete, snapshotDelete


def write(path, text="data"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as handle:
        handle.write(text)
    return str(path)


def test_a_file_snapshot_lists_the_file_and_its_extras(tmp_path):
    video = write(tmp_path / "Movie.mkv")
    subtitle = write(tmp_path / "Movie.en.srt")
    entry = snapshotDelete(video, [subtitle, str(tmp_path / "missing.srt")])
    assert [item[0] for item in entry["files"]] == [video, subtitle]
    assert entry["folders"] == []
    assert runSnapshotDelete(entry) == (2, 0)
    assert not os.path.exists(video) and not os.path.exists(subtitle)


def test_a_file_replaced_at_the_same_path_is_kept(tmp_path):
    video = write(tmp_path / "Movie.mkv", "old")
    entry = snapshotDelete(video)
    os.remove(video)
    write(tmp_path / "Movie.mkv", "a new and longer file")
    assert runSnapshotDelete(entry) == (0, 1)
    assert open(video).read() == "a new and longer file"


def test_a_file_already_gone_is_skipped(tmp_path):
    video = write(tmp_path / "Movie.mkv")
    entry = snapshotDelete(video)
    os.remove(video)
    assert runSnapshotDelete(entry) == (0, 0)


def test_a_folder_snapshot_removes_its_files_and_empty_folders(tmp_path):
    folder = tmp_path / "Show"
    first = write(folder / "Season 1" / "e1.mkv")
    second = write(folder / "Season 2" / "e1.mkv")
    entry = snapshotDelete(str(folder))
    assert sorted(item[0] for item in entry["files"]) == sorted([first, second])
    assert entry["folders"][-1] == str(folder)
    assert runSnapshotDelete(entry) == (2, 0)
    assert not folder.exists()


def test_a_folder_keeps_files_added_after_the_snapshot(tmp_path):
    folder = tmp_path / "Album"
    write(folder / "01.flac")
    entry = snapshotDelete(str(folder))
    added = write(folder / "02.flac")
    assert runSnapshotDelete(entry) == (1, 0)
    assert os.path.exists(added) and folder.exists()


def test_a_later_delete_of_the_same_path_keeps_the_earlier_files(tmp_path):
    first = write(tmp_path / ".Movie.mkv.kinora-played-a")
    second = write(tmp_path / ".Movie.mkv.kinora-played-b")
    import json

    merged = mergePendingEntry(snapshotDelete(second), json.dumps(snapshotDelete(first)))
    assert sorted(item[0] for item in merged["files"]) == sorted([first, second])
