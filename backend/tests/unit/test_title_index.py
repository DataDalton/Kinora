"""The title index finds exactly the rows a title by title comparison finds, in the same order."""

import random

from app.services import release_matching
from app.services.release_matching import TitleIndex, titleMatches

TITLES = [
    "Spider-Man",
    "The Matrix",
    "The",
    "It",
    "Up",
    "10,000 BC",
    "Kaiju No. 8",
    "Ocean's Eleven",
    "Fast & Furious",
    "Alien",
    "Aliens",
    "日本",
    "",
    None,
    "Blade Runner 2049",
    "Alien",
]
RELEASES = [
    "Spiderman.2002.1080p.BluRay",
    "Spider Man 2002 720p",
    "The.Matrix.1999.2160p",
    "It 2017 1080p",
    "Up.2009.720p",
    "10000 BC 2008",
    "[Group] Kaiju No. 8 - 05 [1080p]",
    "Oceans.Eleven.2001",
    "Fast and Furious 2009",
    "Aliens.1986.Directors.Cut",
    "日本 2020",
    "",
]


def slow(rows, release):
    return [row for row in rows if titleMatches(release, row["title"])]


def test_index_agrees_with_comparing_every_title():
    rows = [{"id": number, "title": title} for number, title in enumerate(TITLES)]
    index = TitleIndex(rows)
    for release in RELEASES:
        assert index.matches(release) == slow(rows, release), release


def test_index_agrees_on_generated_titles():
    chooser = random.Random(7)
    words = ["star", "war", "wars", "night", "the", "a", "8", "go", "dark", "knight", "man", "iron", "ironman", "of"]
    rows = [{"id": n, "title": " ".join(chooser.choices(words, k=chooser.randint(1, 4)))} for n in range(300)]
    index = TitleIndex(rows)
    for _ in range(300):
        release = ".".join(chooser.choices(words, k=chooser.randint(1, 6))) + ".2020.1080p"
        assert index.matches(release) == slow(rows, release), release


def test_a_release_normalizes_no_library_title(monkeypatch):
    index = TitleIndex([{"id": n, "title": f"title {n}"} for n in range(100)])
    calls = []
    normalize = release_matching.normalize
    monkeypatch.setattr(release_matching, "normalize", lambda text: calls.append(text) or normalize(text))
    assert [row["id"] for row in index.matches("Title.77.1999")] == [77]
    assert calls == ["Title.77.1999"]
