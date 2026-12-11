"""Episodes in parts play and count as one item, for library parts named " - ptN" and for specials held by extras."""

from app.services import episode_parts


def row(fileId, path, duration=600.0, **extra):
    return {"id": fileId, "file_path": path, "duration_seconds": duration, **extra}


LIBRARY = [
    row(1, "/tv/Show/Season 02/Show - S02E19 - pt2.mkv", 900.0),
    row(2, "/tv/Show/Season 02/Show - S02E19 - pt1.mkv", 600.0),
    row(3, "/tv/Show/Season 02/Show - S02E19 - 720p.mkv"),
]
SPECIAL = [
    row(7, "/tv/Show/Featurettes/Spark of Rebellion - Part 1.mkv", part=1, partGroup="special:episode:9"),
    row(8, "/tv/Show/Featurettes/Spark of Rebellion - Part 2.mkv", part=2, partGroup="special:episode:9"),
]


def test_both_kinds_of_parts_order_and_chain():
    assert [entry["id"] for entry in episode_parts.partsOf(LIBRARY, LIBRARY[0])] == [2, 1]
    assert episode_parts.partsOf(LIBRARY, LIBRARY[2]) == []
    assert episode_parts.firstPart(SPECIAL, SPECIAL[1])["id"] == 7
    assert episode_parts.nextPartFileId(SPECIAL, SPECIAL[0]) == 8
    assert episode_parts.nextPartFileId(SPECIAL, SPECIAL[1]) is None
    assert [entry["id"] for entry in episode_parts.withoutLaterParts(LIBRARY + SPECIAL)] == [2, 3, 7]


def test_progress_adds_up_across_parts_and_only_the_last_part_ends_the_episode():
    parts = episode_parts.partsOf(LIBRARY, LIBRARY[0])
    first = episode_parts.span(parts, parts[0])
    last = episode_parts.span(parts, parts[1])
    assert first == {"partOffset": 0.0, "partsDuration": 1500.0, "lastPart": False}
    assert episode_parts.combinedReport(first, 590.0, 600.0, True) == (590.0, 1500.0, False)
    assert episode_parts.combinedReport(last, 100.0, 900.0, True) == (700.0, 1500.0, True)
    assert episode_parts.combinedReport({}, 100.0, 900.0, True) == (100.0, 900.0, True)
    assert episode_parts.span(parts, row(5, "/elsewhere.mkv")) is None
    assert episode_parts.span([row(1, "/a - pt1.mkv", None)], row(1, "/a - pt1.mkv", None)) is None


def test_a_position_across_parts_resumes_in_its_part():
    parts = episode_parts.partsOf(LIBRARY, LIBRARY[0])
    assert episode_parts.locate(parts, 120.0) == (parts[0], 120.0)
    assert episode_parts.locate(parts, 700.0) == (parts[1], 100.0)
    assert episode_parts.locate(parts, 5000.0) == (parts[1], 4400.0)
