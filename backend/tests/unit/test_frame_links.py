"""Frame links name the file, second and version, keep one token through a window, and map seconds to sheet tiles."""

from app.core.stream_tokens import verifyStreamToken
from app.services.ffmpeg_hardware import assumedHardware
from app.services.playback import frames
from app.stream.frames import cropCommand, extractCommand

LAYOUT = {"interval": 10, "columns": 10, "rows": 10, "tileWidth": 320, "tileHeight": 180}


def test_tokens_stay_the_same_through_a_window_and_name_the_user_and_file():
    window = frames.TOKEN_WINDOW_SECONDS
    start = 2_000 * window
    early = frames.frameToken(7, 3, now=start + 1)
    assert early == frames.frameToken(7, 3, now=start + window - 1)
    assert early != frames.frameToken(7, 3, now=start + window)
    assert early != frames.frameToken(8, 3, now=start + 1)
    claims = verifyStreamToken(frames.frameToken(7, 3))
    assert (claims["k"], claims["u"], claims["f"]) == (frames.FRAME_TOKEN_KIND, 7, 3)


def test_reading_a_token_checks_the_file_and_the_kind():
    token = frames.frameToken(7, 3)
    assert frames.readFrameToken(token, 3)["u"] == 7
    for bad, fileId in ((token, 4), ("forged.token", 3), (None, 3)):
        try:
            frames.readFrameToken(bad, fileId)
        except ValueError:
            continue
        raise AssertionError("a token for another file or a forged token is refused")


def test_links_and_seconds():
    assert frames.frameLink(3, 42, "abc", "tok") == "/stream/frames/3/42.webp?v=abc&t=tok"
    assert frames.clampSecond(41.9, 100) == 41
    assert frames.clampSecond(-3, 100) == 0
    assert frames.clampSecond(500, 100.5) == 99
    assert frames.clampSecond(500, None) == 500


def test_seconds_map_to_the_tile_on_the_right_sheet():
    assert frames.tileOf(LAYOUT, 0) == (0, 0, 0)
    assert frames.tileOf(LAYOUT, 19) == (0, 320, 0)
    assert frames.tileOf(LAYOUT, 105) == (0, 0, 180)
    assert frames.tileOf(LAYOUT, 1005) == (1, 0, 0)
    assert frames.tileOf(LAYOUT, 1239) == (1, 3 * 320, 2 * 180)


def test_commands_crop_a_tile_and_seek_before_decoding_one_frame():
    crop = cropCommand("ffmpeg", "/c/0.webp", "/c/out.tmp", 320, 180, 320, 180)
    assert crop[crop.index("-vf") + 1] == "crop=320:180:320:180"
    source = {
        "path": "/media/film.mkv",
        "video": {"codec": "hevc", "pixFmt": "yuv420p10le", "width": 3840, "height": 2160, "hdrType": "HDR10"},
    }
    args = extractCommand("ffmpeg", assumedHardware("nvidia"), source, 95, "/c/out.tmp")
    assert args.index("-ss") < args.index("-i") and args[args.index("-ss") + 1] == "95"
    assert "-hwaccel" not in args, "frames decode on the CPU so playback keeps the GPU"
    chain = args[args.index("-vf") + 1]
    assert "scale=-2:360" in chain and chain.endswith("setsar=1")
    assert args[args.index("-frames:v") + 1] == "1"


def test_cover_frames_come_from_a_share_of_the_episode_and_after_its_opening():
    from app.services.playback.frame_links import COVER_AFTER_OPENING_SECONDS, COVER_SHARE, coverSecond

    assert coverSecond(1000, None) == int(1000 * COVER_SHARE)
    assert coverSecond(1000, 60) == int(1000 * COVER_SHARE), "an intro well before the share changes nothing"
    late = 1000 * COVER_SHARE + 10
    assert coverSecond(1000, late) == int(late + COVER_AFTER_OPENING_SECONDS)
    assert coverSecond(1000, 2000) == 999, "the second stays inside the file"
