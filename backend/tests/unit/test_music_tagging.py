"""Tags go into a copy of the library file, so the file a torrent still seeds keeps its bytes."""

import os
import subprocess

import mutagen
import pytest

from app.services import music_tagging
from app.services.music_import import readTags

TAGS = {
    "title": "Opening",
    "artist": "The Band",
    "album": "First Record",
    "date": 2015,
    "track": 3,
    "disc": 1,
    "genre": "Rock",
}
COVER = b"\xff\xd8\xff\xe0cover"
FORMATS = (("flac", "flac"), ("mp3", "libmp3lame"), ("m4a", "aac"), ("opus", "libopus"), ("ogg", "libvorbis"))


def makeAudio(path, codec, seconds="0.5"):
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=d={seconds}",
            "-ac",
            "2",
            "-c:a",
            codec,
            path,
        ],
        check=True,
    )
    return str(path)


@pytest.fixture(params=FORMATS, ids=[name for name, _codec in FORMATS])
def seeded(request, tmp_path):
    """A file as a torrent seeds it, and the library's hardlink of it."""
    extension, codec = request.param
    source = makeAudio(tmp_path / f"seed.{extension}", codec)
    library = str(tmp_path / f"library.{extension}")
    os.link(source, library)
    return source, library


def test_tagging_leaves_the_seeded_file_alone(seeded):
    source, library = seeded
    with open(source, "rb") as handle:
        before = handle.read()
    assert music_tagging.writeTags(library, TAGS, COVER, "Some words") is True
    with open(source, "rb") as handle:
        assert handle.read() == before
    assert not os.path.samefile(source, library)

    details = readTags(library)
    assert (details["title"], details["artist"], details["album"], details["year"]) == (
        "Opening",
        "The Band",
        "First Record",
        2015,
    )
    assert (details["track"], details["disc"], details["albumArtist"]) == (3, 1, "The Band")
    assert music_tagging.sameAudio(source, library)
    assert sorted(os.listdir(os.path.dirname(library))) == sorted(
        [os.path.basename(library), os.path.basename(source)]
    )


def test_a_file_that_already_says_it_all_stays_a_hardlink(seeded, tmp_path):
    source, _library = seeded
    music_tagging.writeTags(source, TAGS, COVER, "Some words")
    link = str(tmp_path / f"again{os.path.splitext(source)[1]}")
    os.link(source, link)
    assert music_tagging.writeTags(link, TAGS, COVER, "Some words") is False
    assert music_tagging.writeTags(link, {}) is False
    assert os.path.samefile(source, link)


def test_a_full_date_and_a_track_total_are_kept(tmp_path):
    path = makeAudio(tmp_path / "a.flac", "flac")
    audio = mutagen.File(path)
    audio["date"], audio["tracknumber"] = "2015-04-02", "03/12"
    audio.save()
    assert music_tagging.writeTags(path, {"date": 2015, "track": 3}) is False
    assert music_tagging.writeTags(path, {"date": 2016, "track": 4}) is True
    assert (mutagen.File(path)["date"], mutagen.File(path)["tracknumber"]) == (["2016"], ["4"])


def test_a_failure_leaves_the_file_and_no_partial_copy(tmp_path, monkeypatch):
    path = makeAudio(tmp_path / "a.flac", "flac")
    with open(path, "rb") as handle:
        before = handle.read()

    def diskFull(*args):
        raise OSError("No space left on device")

    monkeypatch.setattr(music_tagging.os, "replace", diskFull)
    assert music_tagging.writeTags(path, TAGS) is False
    with open(path, "rb") as handle:
        assert handle.read() == before
    assert os.listdir(tmp_path) == ["a.flac"]


def test_different_recordings_are_told_apart(tmp_path):
    first = makeAudio(tmp_path / "a.flac", "flac")
    longer = makeAudio(tmp_path / "b.flac", "flac", "0.7")
    lossy = makeAudio(tmp_path / "c.mp3", "libmp3lame")
    assert not music_tagging.sameAudio(first, longer)
    assert not music_tagging.sameAudio(first, lossy)
