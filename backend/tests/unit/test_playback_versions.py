"""Versions of a movie or episode: episode version discovery, labels, the automatic choice and the remembered one."""

import os

from app.services import media_files
from app.services.playback import decision as playbackDecision
from app.services.playback import versions


def videoRow(fileId, width, height, *, codec="h264", hdrType=None, audio=None, name=None, size=None):
    audioStream = audio or {"type": "audio", "index": 1, "codec": "aac", "channels": 2, "default": True}
    return {
        "id": fileId,
        "file_path": f"/library/{name or f'Movie {fileId}.mkv'}",
        "file_name": name or f"Movie {fileId}.mkv",
        "file_size": size,
        "resolution": f"{width}x{height}",
        "hdr_type": hdrType,
        "streams": [
            {"type": "video", "index": 0, "codec": codec, "width": width, "height": height},
            audioStream,
        ],
    }


def copied(audioAction="copy"):
    return playbackDecision.PlaybackDecision(
        method="direct", streamType="file", videoAction="copy", audioAction=audioAction
    )


def converted():
    return playbackDecision.PlaybackDecision(method="transcode", streamType="hls", videoAction="convert")


def test_editions_are_read_from_the_file_name():
    assert versions.editionOf("Heat (1995) - Director's Cut [Bluray-1080p].mkv") == "Director's Cut"
    assert versions.editionOf("Heat.1995.EXTENDED.2160p.UHD.BluRay.mkv") == "Extended"
    assert versions.editionOf("Heat (1995) {edition-IMAX}.mkv") == "IMAX"
    assert versions.editionOf("Heat (1995) - Theatrical.mkv") == "Theatrical"
    assert versions.editionOf("Heat (1995) Remastered 1080p.mkv") == "Remastered"
    assert versions.editionOf("Heat (1995) [Bluray-1080p].mkv") is None
    assert versions.editionOf(None) is None


def test_audio_labels_name_the_codec_layout_and_object_format():
    truehd = {"type": "audio", "codec": "truehd", "channels": 8, "profile": "Dolby TrueHD + Dolby Atmos"}
    dtsMa = {"type": "audio", "codec": "dts", "channels": 6, "profile": "DTS-HD MA"}
    stereo = {"type": "audio", "codec": "aac", "channels": 2}
    assert versions.audioLabel({"streams": [truehd]}) == "TrueHD 7.1 Atmos"
    assert versions.audioLabel({"streams": [dtsMa]}) == "DTS-HD MA 5.1"
    assert versions.audioLabel({"streams": [stereo]}) == "AAC Stereo"
    assert versions.audioLabel({"streams": []}) is None


def test_a_version_is_described_from_its_probe_and_name():
    atmos = {"type": "audio", "index": 1, "codec": "truehd", "channels": 8, "profile": "Atmos", "default": True}
    row = videoRow(
        7,
        3840,
        1600,
        codec="hevc",
        hdrType="DV",
        audio=atmos,
        name="Heat (1995) - Extended.mkv",
        size=int(58.2 * 1024**3),
    )
    described = versions.describe(row, recorded=True)
    assert described == {
        "fileId": 7,
        "label": "4K Dolby Vision · TrueHD 7.1 Atmos · Extended · 58.2 GB",
        "resolution": "4K",
        "hdr": "Dolby Vision",
        "audio": "TrueHD 7.1 Atmos",
        "edition": "Extended",
        "sizeBytes": int(58.2 * 1024**3),
        "recorded": True,
    }
    small = versions.describe(videoRow(8, 1280, 720, size=700 * 1024**2), recorded=False)
    assert small["label"] == "720p · AAC Stereo · 700 MB"


def test_a_single_file_lists_no_versions():
    assert versions.describeAll([videoRow(1, 1920, 1080)]) == []
    listed = versions.describeAll([videoRow(1, 1920, 1080), videoRow(2, 3840, 2160)])
    assert [entry["recorded"] for entry in listed] == [True, False]


def test_the_best_version_the_device_plays_without_converting_wins():
    recorded = videoRow(1, 1920, 1080)
    larger = videoRow(2, 3840, 2160, codec="hevc")
    middle = videoRow(3, 1280, 720)
    plays = {1: copied(), 2: converted(), 3: copied()}
    assert versions.chooseAutomatic([recorded, larger, middle], lambda row: plays[row["id"]])["id"] == 1

    plays = {1: copied(), 2: copied(), 3: copied()}
    assert versions.chooseAutomatic([recorded, larger, middle], lambda row: plays[row["id"]])["id"] == 2


def test_hdr_and_audio_break_ties_of_resolution_and_the_recorded_file_wins_full_ties():
    sdr = videoRow(1, 1920, 1080)
    hdr = videoRow(2, 1920, 1080, hdrType="HDR10")
    assert versions.chooseAutomatic([sdr, hdr], lambda row: copied())["id"] == 2

    twin = videoRow(3, 1920, 1080)
    assert versions.chooseAutomatic([sdr, twin], lambda row: copied())["id"] == 1
    # Audio the device can't play counts after picture quality.
    assert (
        versions.chooseAutomatic([sdr, twin], lambda row: copied("convert" if row["id"] == 1 else "copy"))["id"] == 3
    )


def test_when_every_version_converts_the_one_nearest_the_limit_wins_and_refused_ones_come_last():
    large = videoRow(1, 3840, 2160)
    full = videoRow(2, 1920, 1080)
    small = videoRow(3, 1280, 720)
    rows = [large, full, small]
    assert versions.chooseAutomatic(rows, lambda row: converted(), heightLimit=1080)["id"] == 2
    assert versions.chooseAutomatic(rows, lambda row: converted(), heightLimit=720)["id"] == 3
    assert versions.chooseAutomatic(rows, lambda row: converted())["id"] == 1
    refused = {1: None, 2: None, 3: converted()}
    assert versions.chooseAutomatic(rows, lambda row: refused[row["id"]])["id"] == 3
    assert versions.chooseAutomatic(rows, lambda row: None)["id"] == 1


def test_a_remembered_choice_matches_resolution_hdr_and_edition():
    extended = videoRow(1, 3840, 2160, hdrType="HDR10", name="Movie - Extended.mkv")
    theatrical = videoRow(2, 3840, 2160, hdrType="HDR10", name="Movie - Theatrical.mkv")
    plain = videoRow(3, 1920, 1080, name="Movie.mkv")
    stored = versions.rememberChanges(theatrical)
    assert stored == {"version_resolution": "4K", "version_hdr": "HDR10", "version_edition": "Theatrical"}
    assert [row["id"] for row in versions.chooseRemembered([extended, theatrical, plain], stored)] == [2]
    assert versions.describeRemembered(stored) == {"resolution": "4K", "hdr": "HDR10", "edition": "Theatrical"}

    plainStored = versions.rememberChanges(plain)
    assert plainStored == {"version_resolution": "1080p", "version_hdr": "", "version_edition": ""}
    assert [row["id"] for row in versions.chooseRemembered([extended, theatrical, plain], plainStored)] == [3]
    assert versions.describeRemembered(plainStored) == {"resolution": "1080p", "hdr": None, "edition": None}

    forgotten = versions.rememberChanges(None)
    assert versions.rememberedKey(forgotten) is None
    assert versions.chooseRemembered([extended, plain], forgotten) == []
    assert versions.chooseRemembered([extended, plain], {}) == []


def test_episode_keys_come_from_the_importer_parser():
    assert media_files.episodeKey("Show - S01E02 - Title - v2.mkv") == (1, 2)
    assert media_files.episodeKey("Show 1x02.mkv") == (1, 2)
    assert media_files.episodeKey("Show - Extras.mkv") is None


def test_episode_versions_are_the_other_files_of_the_same_episode_in_its_folder(tmp_path):
    names = [
        "Show - S01E01 - Pilot.mkv",
        "Show - S01E01 - Pilot - v2.mkv",
        "Show.S01E01.2160p.WEB.mkv",
        "Show - S01E02 - Second.mkv",
        "Show - S01E02 - Second.en.srt",
        "Show - S02E01 - Later.mkv",
        "Notes.txt",
    ]
    for name in names:
        (tmp_path / name).write_bytes(b"\0")
    directory = str(tmp_path)
    first = os.path.join(directory, names[0])
    second = os.path.join(directory, names[3])

    found = media_files.episodeVersionsIn(directory, os.listdir(directory), [first, second])
    assert found[first] == [first, os.path.join(directory, names[1]), os.path.join(directory, names[2])]
    assert found[second] == [second]

    assert media_files.episodeVersionPathsMany([first, second]) == found
    assert media_files._episodeVersionPaths(second) == [second]
    assert media_files._episodeVersionPaths(os.path.join(directory, "missing S01E05.mkv")) == []


def test_a_recorded_file_of_another_episode_is_never_a_version(tmp_path):
    # Two recorded files that parse to the same numbers stay with their own episodes.
    one = tmp_path / "Show - S01E01 - Part One.mkv"
    two = tmp_path / "Show - S01E01 - Part Two.mkv"
    one.write_bytes(b"\0")
    two.write_bytes(b"\0")
    found = media_files.episodeVersionsIn(str(tmp_path), os.listdir(tmp_path), [str(one), str(two)])
    assert found == {str(one): [str(one)], str(two): [str(two)]}
