"""Subtitle formats, track keys, fonts, sidecar names, the profile style, session track fields and the registrations."""

import os

import pytest

from app.api.v1.endpoints.playback import EXTERNAL_SUBTITLE_BASE, subtitleRecords, subtitleTrack
from app.services.subtitles import style, tracks
from app.stream import commands


@pytest.mark.parametrize(
    "codec, expected",
    [
        ("subrip", "text"),
        ("webvtt", "text"),
        ("mov_text", "text"),
        ("ass", "ass"),
        ("SSA", "ass"),
        ("hdmv_pgs_subtitle", "pgs"),
        ("pgssub", "pgs"),
        ("dvd_subtitle", "vobsub"),
        ("dvb_subtitle", "other"),
        (None, "other"),
    ],
)
def test_formats(codec, expected):
    assert tracks.subtitleFormat({"codec": codec}) == expected


def test_track_keys_use_the_stream_index_or_the_file_name():
    assert tracks.trackKey({"index": 3}) == "s:3"
    assert tracks.trackKey({"external": True, "path": "/media/Film/Film.en.srt", "index": None}) == "f:Film.en.srt"
    assert tracks.trackKey({"external": True, "path": None}) is None


def test_font_attachments_by_codec_mimetype_or_extension():
    streams = [
        {"index": 0, "type": "video"},
        {"index": 4, "type": "attachment", "codec": "ttf", "filename": "Body.ttf", "mimetype": None},
        {"index": 5, "type": "attachment", "codec": None, "filename": "Title.otf", "mimetype": None},
        {"index": 6, "type": "attachment", "codec": None, "filename": "x", "mimetype": "application/vnd.ms-opentype"},
        {"index": 7, "type": "attachment", "codec": "mjpeg", "filename": "cover.jpg", "mimetype": "image/jpeg"},
    ]
    assert tracks.fontAttachments(streams) == [
        {"index": 4, "name": "Body.ttf", "mimetype": "font/ttf"},
        {"index": 5, "name": "Title.otf", "mimetype": "font/otf"},
        {"index": 6, "name": "x", "mimetype": "font/otf"},
    ]


def test_sidecar_names(tmp_path):
    video = str(tmp_path / "Film (2020).mkv")
    assert tracks.sidecarPath(video, "en") == str(tmp_path / "Film (2020).en.srt")
    assert tracks.sidecarPath(video, "fr", forced=True) == str(tmp_path / "Film (2020).fr.forced.srt")
    assert tracks.sidecarPath(video, "de", hearingImpaired=True) == str(tmp_path / "Film (2020).de.sdh.srt")
    assert tracks.sidecarPath(video, "en", synced=True) == str(tmp_path / "Film (2020).en.synced.srt")
    (tmp_path / "Film (2020).en.srt").write_text("x")
    (tmp_path / "Film (2020).en.2.srt").write_text("x")
    assert tracks.sidecarPath(video, "en") == str(tmp_path / "Film (2020).en.3.srt")
    (tmp_path / "Film (2020).en.synced.srt").write_text("x")
    assert tracks.sidecarPath(video, "en", synced=True, unique=False) == str(tmp_path / "Film (2020).en.synced.srt")


def test_numbered_sidecar_names_keep_their_language():
    from app.services.media_files import parseSidecarName

    assert parseSidecarName(".en.3")["language"] == "en"
    assert parseSidecarName(".fr.forced.synced") == {
        "language": "fr",
        "forced": True,
        "hearingImpaired": False,
        "default": False,
    }


def test_profile_style_defaults_and_merges():
    assert style.profileStyle({"subtitle_style": None}) == style.DEFAULT_STYLE
    stored = {"size": "huge", "color": "#FFCC00", "background": "sparkles"}
    assert style.profileStyle({"subtitle_style": stored}) == {
        "size": "huge",
        "color": "#ffcc00",
        "background": "shadow",
        "position": "bottom",
        "font": "default",
        "sizePercent": None,
        "positionPercent": None,
        "horizontalPercent": None,
        "boxColor": "#000000",
        "boxOpacity": 75,
    }
    assert style.profileStyle({"subtitle_style": '{"position": "raised"}'})["position"] == "raised"
    merged = style.mergedStyle({"size": "large", "color": "#000000"}, {"color": None, "background": "box"})
    assert merged == {
        "size": "large",
        "color": "#ffffff",
        "background": "box",
        "position": "bottom",
        "font": "default",
        "sizePercent": None,
        "positionPercent": None,
        "horizontalPercent": None,
        "boxColor": "#000000",
        "boxOpacity": 75,
    }


def test_profile_style_free_size_position_and_font():
    stored = {
        "font": "mono",
        "sizePercent": 300,
        "positionPercent": 0,
        "horizontalPercent": 100,
        "boxColor": "#112233",
        "boxOpacity": 0,
    }
    assert style.profileStyle({"subtitle_style": stored}) == {**style.DEFAULT_STYLE, **stored}
    # Values out of range, of the wrong type or unknown fall back to the defaults.
    broken = {
        "font": "comic",
        "sizePercent": 49,
        "positionPercent": True,
        "horizontalPercent": 101,
        "boxColor": "blue",
        "boxOpacity": 101,
    }
    assert style.profileStyle({"subtitle_style": broken}) == style.DEFAULT_STYLE
    assert style.profileStyle({"subtitle_style": {"sizePercent": 301, "positionPercent": 101}}) == style.DEFAULT_STYLE
    assert style.profileStyle({"subtitle_style": {"sizePercent": 120.0}})["sizePercent"] is None
    merged = style.mergedStyle(stored, {"sizePercent": None, "positionPercent": 40, "size": "large"})
    assert (merged["font"], merged["sizePercent"], merged["positionPercent"], merged["size"]) == (
        "mono",
        None,
        40,
        "large",
    )


def test_session_track_fields_per_format():
    sessionId, token = "0b6c2c34-4a43-4f53-9a1e-3c3a1f4e8a11", "tok"
    text = {"apiIndex": 2, "index": 2, "codec": "subrip", "language": "en", "hearingImpaired": True}
    ass = {"apiIndex": 3, "index": 3, "codec": "ass", "language": "ja"}
    pgs = {"apiIndex": EXTERNAL_SUBTITLE_BASE, "external": True, "path": "/m/F.en.sup", "codec": "hdmv_pgs_subtitle"}
    vobsub = {"apiIndex": 5, "index": 5, "codec": "dvd_subtitle"}

    entry = subtitleTrack(text, sessionId, token, {"s:2": 250})
    assert entry["format"] == "text" and entry["hearingImpaired"] is True
    assert entry["url"] == entry["vttUrl"] == f"/stream/{sessionId}/subs/2.vtt?t=tok"
    assert entry["assUrl"] is None and entry["supUrl"] is None
    assert entry["trackKey"] == "s:2" and entry["offsetMs"] == 250

    entry = subtitleTrack(ass, sessionId, token)
    assert entry["format"] == "ass"
    assert entry["assUrl"] == f"/stream/{sessionId}/subs/3.ass?t=tok"
    assert entry["vttUrl"] == f"/stream/{sessionId}/subs/3.vtt?t=tok"
    assert entry["offsetMs"] == 0

    entry = subtitleTrack(pgs, sessionId, token)
    assert entry["format"] == "pgs" and entry["vttUrl"] is None
    assert entry["supUrl"] == f"/stream/{sessionId}/subs/{EXTERNAL_SUBTITLE_BASE}.sup?t=tok"
    assert entry["trackKey"] == "f:F.en.sup"

    entry = subtitleTrack(vobsub, sessionId, token)
    assert entry["format"] == "vobsub"
    assert entry["url"] is None and entry["assUrl"] is None and entry["supUrl"] is None

    withoutSession = subtitleTrack(ass)
    assert withoutSession["assUrl"] is None and withoutSession["url"] is None

    grouped = subtitleRecords([text, ass, pgs, vobsub])
    assert set(grouped["subtitles"]) == {"2", "3"}
    assert grouped["imageSubtitles"] == {
        str(EXTERNAL_SUBTITLE_BASE): {"index": None, "path": "/m/F.en.sup", "codec": "hdmv_pgs_subtitle"}
    }


def test_stream_commands():
    assert commands.buildSubtitleCopyCommand("/in.mkv", 4, "/out.sup", "sup")[-8:] == [
        "/in.mkv",
        "-map",
        "0:4",
        "-c:s",
        "copy",
        "-f",
        "sup",
        "/out.sup",
    ]
    args = commands.buildAttachmentCommand("/in.mkv", 7, "/out.font")
    assert args[args.index("-dump_attachment:7") + 1] == "/out.font"
    assert args[-2:] == ["-i", "/in.mkv"]


def test_sync_command_runs_ffsubsync_in_this_interpreter():
    import sys

    from app.services.subtitles import sync

    args = sync.syncCommand("/v.mkv", "/s.srt", "/o.srt")
    assert args[0] == sys.executable
    assert "ffsubsync" in args[2]
    assert args[3:] == ["/v.mkv", "-i", "/s.srt", "-o", "/o.srt"]
    assert sync.extractCommand("/v.mkv", 3, "/x.srt")[-7:] == ["-map", "0:3", "-c:s", "srt", "-f", "srt", "/x.srt"]


def test_registrations():
    from app.core.permissions import DEFAULT_GROUPS, PERMISSIONS
    from app.tasks import jobs
    from app.tasks.celery_app import celery_app

    assert "app.tasks.subtitle_sync" in celery_app.conf.include
    assert "app.tasks.subtitle_sync.sync_subtitle" not in celery_app.conf.task_routes
    job = jobs.JOBS_BY_KEY["subtitle_download"]
    assert job.task == "app.tasks.subtitle_search.download_missing_subtitles"
    assert job.dailyAtHour is not None and job.dispatched
    assert PERMISSIONS["subtitles.download"]["category"] == "playback"
    for group in DEFAULT_GROUPS:
        playing = any(name.endswith((".play", ".manage")) for name in group["permissions"])
        if playing:
            assert "subtitles.download" in group["permissions"], group["name"]


def test_sidecar_written_through_a_temporary_file(tmp_path):
    from app.services.subtitles import search

    video = tmp_path / "Show.S01E01.mkv"
    video.write_bytes(b"")
    path = search.writeSidecar(str(video), b"1\n00:00:01,000 --> 00:00:02,000\nHi\n", "fr", False, True, ".srt")
    assert os.path.basename(path) == "Show.S01E01.fr.sdh.srt"
    assert sorted(os.listdir(tmp_path)) == ["Show.S01E01.fr.sdh.srt", "Show.S01E01.mkv"]
