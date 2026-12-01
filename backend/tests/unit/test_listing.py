"""LIKE patterns built for title search match wildcards and the escape character literally."""

from app.db.listing import containsPattern, escapeLike


def test_wildcards_and_the_escape_character_are_escaped():
    assert escapeLike(r"100%_done\\") == r"100\%\_done\\\\"


def test_contains_pattern_wraps_the_escaped_text():
    assert containsPattern("a_b") == r"%a\_b%"
