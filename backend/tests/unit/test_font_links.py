"""Font links stay the same through a token window, change with the file and the user, and carry a font token."""

import os

from app.core.stream_tokens import verifyStreamToken
from app.services.playback import fonts

FONTS = [{"index": 4, "name": "A.ttf", "mimetype": "font/ttf"}]


def test_tokens_in_one_window_are_equal_and_the_next_window_changes_them():
    window = fonts.FONT_TOKEN_WINDOW_SECONDS
    start = 1_000 * window
    early = fonts.fontLinks(7, 3, "v1", FONTS, now=start + 1)
    late = fonts.fontLinks(7, 3, "v1", FONTS, now=start + window - 1)
    nextWindow = fonts.fontLinks(7, 3, "v1", FONTS, now=start + window)
    assert early == late
    assert early != nextWindow
    assert fonts.fontTokenExpiry(start + window - 1) - (start + window - 1) > window - 2


def test_links_name_the_file_attachment_and_version_and_differ_per_user():
    [link] = fonts.fontLinks(7, 3, "abc", FONTS)
    assert link["url"].startswith("/stream/fonts/3/4?v=abc&t=")
    assert link["name"] == "A.ttf" and link["mimetype"] == "font/ttf"
    claims = verifyStreamToken(link["url"].split("t=", 1)[1])
    assert claims["k"] == fonts.FONT_TOKEN_KIND and claims["u"] == 7 and claims["f"] == 3
    assert fonts.fontLinks(8, 3, "abc", FONTS) != [link]


def test_the_version_follows_the_file(tmp_path):
    path = tmp_path / "film.mkv"
    path.write_bytes(b"one")
    first = fonts.fileVersion(str(path))
    assert fonts.fileVersion(str(path)) == first
    path.write_bytes(b"longer contents")
    os.utime(path, ns=(1, 2))
    assert fonts.fileVersion(str(path)) != first
    assert fonts.fileVersion(str(tmp_path / "missing.mkv"), 10) != fonts.fileVersion(str(tmp_path / "gone.mkv"), 11)
