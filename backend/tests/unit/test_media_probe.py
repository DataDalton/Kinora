"""Parsing of ffprobe output into the player's probe fields, sidecar subtitle names and keyframe storage.

The fixtures in tests/fixtures/probe are ffprobe JSON recorded from HEVC files ffmpeg wrote
with HDR10 and HLG signalling, two audio tracks, two subtitle tracks and two chapters. ffmpeg
cannot write Dolby Vision, so the two DV fixtures are the HDR10 recording with the DOVI
configuration record ffprobe prints for such files added to the video stream, and the
profile 5 one with its colour fields removed as profile 5 files carry none.
"""

import json
import os
from pathlib import Path

import pytest

from app.services import matroska_cues, media_files
from app.services.metadata_extractor import MetadataExtractor, hdrDetails, streamEntry

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "probe"


def parsed(name: str) -> dict:
    data = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return MetadataExtractor()._parse_ffprobe_output(data, f"/library/{data['format']['filename']}")


def byType(metadata: dict, kind: str) -> list:
    return [stream for stream in metadata["streams"] if stream["type"] == kind]


def test_hdr10_file_lists_every_stream_with_its_flags():
    metadata = parsed("hdr10_multitrack.json")
    assert metadata["hdr_type"] == "HDR10"
    assert metadata["dv_profile"] is None and metadata["dv_bl_compat_id"] is None
    assert metadata["fps"] == pytest.approx(23.976, abs=0.001)

    [video] = byType(metadata, "video")
    assert video["codec"] == "hevc" and video["profile"] == "Main 10"
    assert (video["width"], video["height"], video["bitDepth"]) == (320, 240, 10)
    assert video["colorTransfer"] == "smpte2084" and video["colorPrimaries"] == "bt2020"
    assert video["pixFmt"] == "yuv420p10le" and video["external"] is False

    main, commentary = byType(metadata, "audio")
    assert (main["language"], main["default"], main["channels"], main["channelLayout"]) == ("en", True, 6, "5.1")
    assert main["sampleRate"] == 44100
    assert (commentary["language"], commentary["title"], commentary["default"]) == ("ja", "Commentary", False)
    assert commentary["channels"] == 1

    forced, sdh = byType(metadata, "subtitle")
    assert (forced["language"], forced["forced"], forced["default"], forced["hearingImpaired"]) == (
        "en",
        True,
        False,
        False,
    )
    assert (sdh["language"], sdh["forced"], sdh["default"], sdh["hearingImpaired"]) == ("fr", False, True, True)
    assert [stream["index"] for stream in metadata["streams"]] == [0, 1, 2, 3, 4]


def test_chapters_are_read_in_seconds_with_their_titles():
    metadata = parsed("hdr10_multitrack.json")
    assert metadata["chapters"] == [
        {"start": 0.0, "end": 1.0, "title": "Opening"},
        {"start": 1.0, "end": 2.0, "title": "Credits"},
    ]


def test_existing_summary_fields_stay():
    metadata = parsed("hdr10_multitrack.json")
    assert metadata["video"]["dynamic_range"] == "HDR10"
    assert metadata["video"]["codec"] == "hevc"
    assert [audio["language"] for audio in metadata["audio"]] == ["eng", "jpn"]
    assert [sub["language"] for sub in metadata["subtitles"]] == ["eng", "fre"]
    assert metadata["duration"] > 0 and metadata["bit_rate"] > 0
    assert metadata["file_name"] == "hdr10.mkv"


def test_hlg_file_is_hlg():
    metadata = parsed("hlg.json")
    assert metadata["hdr_type"] == "HLG"
    assert metadata["video"]["dynamic_range"] == "HLG"


def test_dolby_vision_profile_8_1_keeps_its_hdr10_compatible_base_layer():
    metadata = parsed("dv_profile81.json")
    assert (metadata["hdr_type"], metadata["dv_profile"], metadata["dv_bl_compat_id"]) == ("DV", 8, 1)
    assert metadata["video"]["dynamic_range"] == "DV HDR"
    attrs = media_files.attrs_from_metadata("/library/dv_p81.mkv", metadata, False)
    assert attrs["hdr"] is True and attrs["hdr_type"] == "DV" and attrs["dv_profile"] == 8


def test_dolby_vision_profile_5_has_no_compatible_base_layer():
    metadata = parsed("dv_profile5.json")
    assert (metadata["hdr_type"], metadata["dv_profile"], metadata["dv_bl_compat_id"]) == ("DV", 5, 0)
    assert byType(metadata, "video")[0]["colorTransfer"] is None


def test_hdr10_plus_dynamic_metadata_in_side_data():
    stream = {
        "codec_type": "video",
        "color_transfer": "smpte2084",
        "side_data_list": [{"side_data_type": "HDR Dynamic Metadata SMPTE2094-40 (HDR10+)"}],
    }
    assert hdrDetails(stream)["hdr_type"] == "HDR10+"
    assert hdrDetails({"codec_type": "video", "color_transfer": "bt709"})["hdr_type"] == "SDR"
    assert hdrDetails(None) == {"hdr_type": None, "dv_profile": None, "dv_bl_compat_id": None}


def test_cover_art_is_an_attachment_and_leaves_no_video():
    data = {
        "format": {"duration": "2.0", "bit_rate": "900000", "size": "1000"},
        "streams": [
            {"index": 0, "codec_type": "audio", "codec_name": "flac", "channels": 2, "bits_per_raw_sample": "24"},
            {
                "index": 1,
                "codec_type": "video",
                "codec_name": "mjpeg",
                "disposition": {"attached_pic": 1},
                "tags": {"comment": "Cover (front)"},
            },
            {"index": 2, "codec_type": "data", "codec_name": "bin_data"},
        ],
    }
    metadata = MetadataExtractor()._parse_ffprobe_output(data, "/music/song.flac")
    assert [stream["type"] for stream in metadata["streams"]] == ["audio", "attachment"]
    assert metadata["streams"][0]["bitDepth"] == 24
    assert metadata["hdr_type"] is None and metadata["fps"] is None


def test_title_words_mark_forced_and_hearing_impaired_subtitles():
    entry = streamEntry({"index": 3, "codec_type": "subtitle", "codec_name": "ass", "tags": {"title": "English SDH"}})
    assert entry["hearingImpaired"] is True and entry["forced"] is False
    entry = streamEntry({"index": 4, "codec_type": "subtitle", "codec_name": "ass", "tags": {"title": "Forced"}})
    assert entry["forced"] is True


def test_matroska_attachment_keeps_its_name_and_type():
    entry = streamEntry(
        {
            "index": 7,
            "codec_type": "attachment",
            "codec_name": "ttf",
            "tags": {"filename": "Font.ttf", "mimetype": "font/ttf"},
        }
    )
    assert (entry["type"], entry["filename"], entry["mimetype"]) == ("attachment", "Font.ttf", "font/ttf")


def test_stream_bit_rate_falls_back_to_the_matroska_statistics_tag():
    entry = streamEntry({"index": 0, "codec_type": "audio", "codec_name": "eac3", "tags": {"BPS": "640000"}})
    assert entry["bitRate"] == 640000


def test_attrs_carry_the_probe_columns_and_version():
    metadata = parsed("hdr10_multitrack.json")
    attrs = media_files.attrs_from_metadata("/library/hdr10.mkv", metadata, False)
    assert attrs["probe_version"] == media_files.PROBE_VERSION
    assert attrs["hdr_type"] == "HDR10" and attrs["video_fps"] == pytest.approx(23.976, abs=0.001)
    assert attrs["duration_seconds"] == metadata["duration"] and attrs["bit_rate"] == metadata["bit_rate"]
    assert len(attrs["streams"]) == 5 and len(attrs["chapters"]) == 2
    assert set(media_files._COLUMNS) <= set(attrs)


def test_metadata_without_streams_is_probed_again_later():
    attrs = media_files.attrs_from_metadata("/library/old.mkv", {"duration": 5.0, "video": {"codec": "h264"}}, False)
    assert attrs["probe_version"] is None and attrs["streams"] is None
    assert attrs["probed_at"] is not None


@pytest.mark.parametrize(
    "suffix, expected",
    [
        (".en.forced", {"language": "en", "forced": True, "hearingImpaired": False, "default": False}),
        (".eng.sdh", {"language": "en", "forced": False, "hearingImpaired": True, "default": False}),
        (".English.default", {"language": "en", "forced": False, "hearingImpaired": False, "default": True}),
        (".hi", {"language": "hi", "forced": False, "hearingImpaired": False, "default": False}),
        (".en.hi", {"language": "en", "forced": False, "hearingImpaired": True, "default": False}),
        (".pt-BR.cc", {"language": "pt", "forced": False, "hearingImpaired": True, "default": False}),
        ("", {"language": None, "forced": False, "hearingImpaired": False, "default": False}),
    ],
)
def test_sidecar_names(suffix, expected):
    assert media_files.parseSidecarName(suffix) == expected


def test_sidecars_follow_the_video_name(tmp_path):
    for name in ("Movie.mkv", "Movie.Extended.mkv", "Movie.en.forced.srt", "Movie.eng.sdh.srt", "Other.srt"):
        (tmp_path / name).write_bytes(b"x")
    (tmp_path / "Movie.idx").write_bytes(b"x")
    (tmp_path / "Movie.sub").write_bytes(b"x")
    sidecars = media_files.sidecarSubtitles(str(tmp_path / "Movie.mkv"))
    names = [os.path.basename(entry["path"]) for entry in sidecars]
    assert names == ["Movie.en.forced.srt", "Movie.eng.sdh.srt", "Movie.idx"]
    forced = sidecars[0]
    assert forced["external"] is True and forced["index"] is None and forced["codec"] == "subrip"
    assert (forced["language"], forced["forced"], forced["hearingImpaired"]) == ("en", True, False)
    assert sidecars[2]["codec"] == "dvd_subtitle"


def test_every_subtitle_belongs_to_the_only_video_in_its_folder(tmp_path):
    (tmp_path / "Episode.S01E01.mkv").write_bytes(b"x")
    (tmp_path / "English.srt").write_bytes(b"x")
    [sidecar] = media_files.sidecarSubtitles(str(tmp_path / "Episode.S01E01.mkv"))
    assert sidecar["language"] == "en"


def test_keyframes_round_trip_through_storage():
    times = [0.0, 2.002, 4.004, 6006.5]
    blob = media_files.encodeKeyframes(times)
    assert media_files.decodeKeyframes(blob) == times
    assert media_files.decodeKeyframes(media_files.encodeKeyframes([])) == []


def test_packet_output_keeps_keyframes_only_in_time_order():
    output = "\n".join(
        [
            "pts_time=4.004000|dts_time=3.920000|flags=K__",
            "pts_time=0.083000|dts_time=0.041000|flags=___",
            "pts_time=0.000000|dts_time=-0.041000|flags=K__",
            "pts_time=N/A|dts_time=8.008000|flags=K_",
            "pts_time=4.004000|dts_time=3.920000|flags=K__",
        ]
    )
    assert media_files.parsePacketKeyframes(output) == [0.0, 4.004, 8.008]


def test_a_file_that_is_not_matroska_has_no_cues(tmp_path):
    path = tmp_path / "broken.mkv"
    path.write_bytes(b"\x00\x01not matroska at all")
    assert matroska_cues.keyframeTimes(str(path)) is None
    empty = tmp_path / "empty.mkv"
    empty.write_bytes(b"")
    assert matroska_cues.keyframeTimes(str(empty)) is None


def test_the_backfill_job_and_task_module_are_registered():
    from app.tasks import jobs
    from app.tasks.celery_app import celery_app

    job = jobs.JOBS_BY_KEY["media_probe_backfill"]
    assert job.task == "app.tasks.media_probe.backfill_media_probes" and job.defaultMinutes
    assert "app.tasks.media_probe" in celery_app.conf.include
