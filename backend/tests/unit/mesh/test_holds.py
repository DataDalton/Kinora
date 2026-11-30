"""Automatic download holds for a fresh malware report, the parts that need no database."""

import re
from types import SimpleNamespace

import pytest

from app.services import media_types
from app.services.mesh import holds

JOINING_COLON = re.compile(r"\w: \w")


@pytest.mark.parametrize("text", [holds.holdReason("Some Title 2025 1080p"), holds._expiredDetail("Some Title")])
def test_hold_wording_follows_the_writing_rules(text):
    assert "—" not in text and "–" not in text and ";" not in text
    assert not JOINING_COLON.search(text)
    assert "download" in text and "grab" not in text.lower()


def test_hold_reason_names_the_title_and_the_bound():
    reason = holds.holdReason("Some Title 2025 1080p")
    assert "Some Title 2025 1080p" in reason
    assert f"{holds.HOLD_MINUTES} minutes" in reason


def test_hold_bound_is_half_an_hour():
    assert holds.HOLD_MINUTES == 30


def test_hash_and_title_of_a_release():
    release = SimpleNamespace(info_hash="ABCDEF" + "0" * 34, title="x" * 400)
    assert holds._hashOf(release) == ("abcdef" + "0" * 34)
    assert len(holds._titleOf(release)) == 300
    assert holds._hashOf(SimpleNamespace()) == ""
    assert holds._titleOf(SimpleNamespace(title=None)) == "an unnamed release"


@pytest.mark.parametrize(
    "infoHash, mediaType, mediaId",
    [
        ("not-a-hash", "movie", 1),
        ("a" * 40, "episode", 1),
        ("a" * 40, "movie", None),
        ("a" * 40, None, 1),
    ],
    ids=["bad hash", "unheld media type", "no media id", "no media type"],
)
async def test_gate_lets_through_what_it_cannot_hold_without_reading_the_database(infoHash, mediaType, mediaId):
    release = SimpleNamespace(info_hash=infoHash, title="t")

    async def neverPrepared(_candidate):
        raise AssertionError("no alternative is prepared")

    chosen = await holds.gate(None, release, [], lambda r: 0, lambda r: 0, mediaType, mediaId, neverPrepared)
    assert chosen is release


def test_every_held_media_type_has_a_library_table():
    assert not hasattr(holds, "ITEM_TABLES")
    tables = {key: media_types.itemTable(key) for key in ("movie", "show", "anime", "album", "music")}
    assert tables == {"movie": "movies", "show": "shows", "anime": "anime", "album": "albums", "music": "albums"}
