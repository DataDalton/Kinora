"""Music import reads details from tags and names, groups files into albums and matches files to Deezer tracks."""

import os
import subprocess

import pytest

from app.services import music_import, music_tagging


def deezerAlbum(*titles, discs=None, positions=True):
    """A Deezer album payload holding tracks with the given titles."""
    data = []
    for index, title in enumerate(titles):
        entry = {"id": 9500000 + index, "title": title}
        if discs:
            entry["disk_number"] = discs[index]
        if positions:
            entry["track_position"] = index + 1
        data.append(entry)
    return {"id": 9400001, "title": "Album", "tracks": {"data": data}}


def trackList(*titles, discs=None, positions=True):
    """The album/{id}/tracks list of an album holding tracks with the given titles."""
    return deezerAlbum(*titles, discs=discs, positions=positions)["tracks"]["data"]


def scanned(path, **details):
    return {"file_path": path, "file_name": os.path.basename(path), **details}


def test_tag_values_take_the_first_text_and_the_leading_number():
    details = music_import.detailsFromTagMap(
        {
            "artist": ["Track Artist"],
            "albumartist": ["Album Artist"],
            "album": ["The Album"],
            "discnumber": ["2/2"],
            "tracknumber": ["07/12"],
            "title": ["A Song"],
            "date": ["2019-04-05"],
        }
    )
    assert details == {
        "artist": "Track Artist",
        "albumArtist": "Album Artist",
        "album": "The Album",
        "disc": 2,
        "track": 7,
        "title": "A Song",
        "year": 2019,
    }


def test_raw_frame_and_attribute_names_are_read_when_easy_names_are_missing():
    details = music_import.detailsFromTagMap(
        {"tpe1": "Frame Artist", "wm/albumtitle": "Wma Album", "trck": "3", "year": "1999", "tit2": "Frame Title"}
    )
    assert details["artist"] == "Frame Artist"
    assert details["album"] == "Wma Album"
    assert details["track"] == 3
    assert details["year"] == 1999
    assert details["title"] == "Frame Title"


def test_numbers_and_years_without_digits_give_none():
    assert music_import.parseNumber("A1") is None
    assert music_import.parseNumber("0") is None
    assert music_import.parseYear("unknown") is None
    assert music_import.parseYear("20201") is None


def test_the_artist_album_year_track_layout_is_read_from_names():
    details = music_import.parsePathDetails("/music/Artist Name/Some Album (2019)/03 - Song Title.flac")
    assert details["artist"] == "Artist Name"
    assert details["album"] == "Some Album"
    assert details["year"] == 2019
    assert details["track"] == 3
    assert details["disc"] is None
    assert details["title"] == "Song Title"


def test_a_disc_folder_gives_the_disc_and_the_album_comes_from_its_parent():
    details = music_import.parsePathDetails("/music/Artist/Album [2001]/CD2/01. Opening.mp3")
    assert details["disc"] == 2
    assert details["album"] == "Album"
    assert details["artist"] == "Artist"
    assert details["track"] == 1
    assert details["title"] == "Opening"


def test_an_artist_album_folder_and_a_disc_track_file_name_are_split():
    details = music_import.parsePathDetails("/imports/Band - 2005 - Record/1-04 Some_Track.ogg")
    assert details["artist"] == "Band"
    assert details["album"] == "Record"
    assert details["year"] == 2005
    details = music_import.parsePathDetails("/imports/2005 - Band - Record/1-04 Some_Track.ogg")
    assert details["artist"] == "Band"
    assert details["album"] == "Record"
    assert details["year"] == 2005
    assert details["disc"] == 1
    assert details["track"] == 4
    assert details["title"] == "Some Track"


def test_a_file_name_repeating_the_artist_drops_it_from_the_title():
    details = music_import.parsePathDetails("/music/Artist/Album/02 - Artist - Second.flac")
    assert details["title"] == "Second"


def test_a_file_name_without_a_number_is_the_title():
    details = music_import.parsePathDetails("/music/Artist/Album/Interlude.flac")
    assert details["track"] is None
    assert details["title"] == "Interlude"


def test_tags_win_over_names_and_names_fill_missing_tags(tmp_path):
    folder = tmp_path / "Folder Artist" / "Folder Album (2010)"
    folder.mkdir(parents=True)
    path = str(folder / "05 - Folder Title.flac")
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=d=0.1", "-c:a", "flac", path], check=True
    )
    music_tagging.write_tags(path, {"title": "Tag Title", "album": "Tag Album"})
    details = music_import.scanFile(path)
    assert details["title"] == "Tag Title"
    assert details["album"] == "Tag Album"
    assert details["artist"] == "Folder Artist"
    assert details["track"] == 5
    assert details["year"] == 2010
    assert details["file_size"] == os.path.getsize(path)


def test_an_unreadable_file_gives_no_tags(tmp_path):
    path = tmp_path / "broken.flac"
    path.write_bytes(b"not audio")
    assert music_import.readTags(str(path)) == {}


def test_files_group_into_albums_by_album_artist_and_title():
    files = [
        scanned("/a/CD2/01.flac", album_artist="Artist", artist="Guest", album="Album", disc=2, track=1),
        scanned("/a/CD1/02.flac", album_artist="Artist", artist="Artist", album="Album", disc=1, track=2),
        scanned("/a/CD1/01.flac", album_artist="artist", artist="Artist", album="ALBUM", disc=1, track=1, year=2000),
        scanned("/b/01.flac", artist="Other", album="Other Album", track=1),
        scanned("/loose/x.flac", title="Loose"),
    ]
    albums = music_import.groupAlbums(files)
    assert len(albums) == 3
    byTitle = {album["album"]: album for album in albums}
    first = byTitle["Album"]
    assert [f["file_path"] for f in first["files"]] == ["/a/CD1/01.flac", "/a/CD1/02.flac", "/a/CD2/01.flac"]
    assert first["artist"] == "Artist"
    assert first["year"] == 2000
    assert first["folder"] == "/a"
    assert byTitle[None]["folder"] == "/loose"
    assert len({album["key"] for album in albums}) == 3


def test_files_match_tracks_by_disc_and_track_number():
    tracks = music_import.deezerTracks(trackList("One", "Two", "Three", discs=[1, 1, 2]))
    files = [scanned("/a/1.flac", disc=1, track=1), scanned("/a/2.flac", disc=2, track=1, title="Three")]
    matched, leftover = music_import.matchFilesToTracks(files, tracks)
    assert [(f["file_path"], t["title"]) for f, t in matched] == [("/a/1.flac", "One"), ("/a/2.flac", "Three")]
    assert leftover == []


def test_a_number_match_with_a_far_off_title_falls_back_to_the_title():
    # Deezer lists both discs as one, so disc 2 track 1 holds the fourth title.
    tracks = music_import.deezerTracks(trackList("Alpha", "Bravo", "Charlie", "Delta"))
    files = [scanned("/a/1.flac", disc=1, track=1, title="Delta (Remastered)")]
    matched, leftover = music_import.matchFilesToTracks(files, tracks)
    assert [t["title"] for _f, t in matched] == ["Delta"]
    assert leftover == []


def test_files_without_numbers_match_by_title_and_each_track_is_used_once():
    tracks = music_import.deezerTracks(trackList("Morning Song", "Evening Song"))
    files = [
        scanned("/a/a.flac", title="Evening Song"),
        scanned("/a/b.flac", title="evening song"),
        scanned("/a/c.flac", title="Something Else"),
    ]
    matched, leftover = music_import.matchFilesToTracks(files, tracks)
    assert [(f["file_path"], t["title"]) for f, t in matched] == [("/a/a.flac", "Evening Song")]
    assert [f["file_path"] for f in leftover] == ["/a/b.flac", "/a/c.flac"]


def test_tracks_without_positions_take_their_place_per_disc():
    tracks = music_import.deezerTracks(trackList("A", "B", "C", discs=[1, 1, 2], positions=False))
    assert [(t["disc"], t["position"]) for t in tracks] == [(1, 1), (1, 2), (2, 1)]


def test_titles_compare_without_brackets_case_and_punctuation():
    assert music_import.titleSimilarity("Song (Live)", "song") == 1.0
    assert music_import.titleSimilarity("Rock & Roll", "Rock and Roll") == 1.0
    assert music_import.titleSimilarity("The Wall", "Wall") == 1.0
    assert music_import.titleSimilarity("Song", None) == 0.0


def test_candidates_score_title_artist_and_track_count():
    album = {"artist": "The Band", "album": "Great Record", "files": [{}] * 10}
    exact = {"id": 1, "title": "Great Record", "artist": {"name": "Band"}, "nb_tracks": 10}
    otherArtist = {"id": 2, "title": "Great Record", "artist": {"name": "Someone"}, "nb_tracks": 10}
    otherCount = {"id": 3, "title": "Great Record (Deluxe)", "artist": {"name": "The Band"}, "nb_tracks": 20}
    scores = [music_import.scoreCandidate(album, entry) for entry in (exact, otherArtist, otherCount)]
    assert scores[0] == pytest.approx(1.0)
    assert scores[0] > scores[2] > scores[1]
    assert music_import.isConfidentMatch(album, exact, scores[0])
    assert music_import.isConfidentMatch(album, otherCount, scores[2])
    # The same title by another artist is never the match on its own.
    assert not music_import.isConfidentMatch(album, otherArtist, scores[1])


async def test_the_best_candidate_matches_and_the_rest_are_alternatives(monkeypatch):
    from app.services.metadata.deezer import deezer_service

    queries = []

    async def searchAlbum(query, limit=25):
        queries.append(query)
        return [
            {"id": 11, "title": "Other", "artist": {"id": 5, "name": "Artist"}, "nb_tracks": 2},
            {"id": 12, "title": "Album", "artist": {"id": 5, "name": "Artist"}, "nb_tracks": 2},
        ]

    async def getAlbum(albumId):
        return {**deezerAlbum("One", "Two"), "id": albumId, "release_date": "2004-02-03", "cover_medium": "c.jpg"}

    monkeypatch.setattr(deezer_service, "search_album", searchAlbum)

    async def getAlbumTracks(albumId):
        return trackList("One", "Two")

    monkeypatch.setattr(deezer_service, "get_album", getAlbum)
    monkeypatch.setattr(deezer_service, "get_album_tracks", getAlbumTracks)
    album = music_import.albumFromFiles(
        [scanned("/a/1.flac", artist="Artist", album="Album", track=1), scanned("/a/x.flac", title="Stray")]
    )
    result = await music_import.matchAlbum(album)
    assert queries == ["Artist Album"]
    assert result["match"]["deezer_id"] == 12
    assert result["match"]["year"] == 2004
    assert result["match"]["cover"] == "c.jpg"
    assert [alt["deezer_id"] for alt in result["alternatives"]] == [11]
    assert result["matched_track_count"] == 1
    assert result["total_track_count"] == 2
    assert result["unmatched_files"] == ["/a/x.flac"]


async def test_a_failed_lookup_leaves_the_album_unmatched_with_the_reason(monkeypatch):
    from app.services.metadata.deezer import deezer_service

    async def searchAlbum(query, limit=25):
        raise ValueError("unreachable")

    monkeypatch.setattr(deezer_service, "search_album", searchAlbum)
    album = music_import.albumFromFiles([scanned("/a/1.flac", artist="Artist", album="Album")])
    result = await music_import.matchAlbum(album)
    assert result["match"] is None
    assert "unreachable" in result["match_error"]
    assert result["unmatched_files"] == ["/a/1.flac"]


def recordedTracks():
    """A recorded album/{id}/tracks answer of a two disc album, with preview links blanked."""
    import json
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "fixtures" / "deezer_album_tracks_multidisc.json"
    return json.loads(path.read_text(encoding="utf-8"))["data"]


def test_the_recorded_track_list_gives_each_track_its_disc_and_position():
    tracks = music_import.deezerTracks(recordedTracks())
    byNumber = {(track["disc"], track["position"]): track for track in tracks}
    assert {track["disc"] for track in tracks} == {1, 2}
    assert byNumber[(2, 1)]["title"] == "Where Boys Fear To Tread (Remastered 2012)"
    assert byNumber[(2, 1)]["entry"]["isrc"]
    assert byNumber[(1, 14)]["title"] == "Take Me Down (Remastered 2012)"


def test_files_of_two_discs_match_the_recorded_tracks_by_disc():
    tracks = music_import.deezerTracks(recordedTracks())
    files = [
        scanned("/a/CD1/14.flac", disc=1, track=14, title="Take Me Down"),
        scanned("/a/CD2/01.flac", disc=2, track=1, title="Where Boys Fear To Tread"),
    ]
    matched, leftover = music_import.matchFilesToTracks(files, tracks)
    assert [(t["disc"], t["position"]) for _f, t in matched] == [(1, 14), (2, 1)]
    assert leftover == []


def test_a_folder_of_several_track_artists_without_an_album_artist_is_one_compilation():
    files = [
        scanned("/c/Hits/CD1/01.flac", artist="Singer One", album="Hits", disc=1, track=1),
        scanned("/c/Hits/CD1/02.flac", artist="Band Two", album="Hits", disc=1, track=2),
        scanned("/c/Hits/CD2/01.flac", artist="Singer Three", album="Hits", disc=2, track=1),
        scanned("/d/Record/01.flac", artist="Solo", album="Record", track=1),
        scanned("/e/Record/02.flac", artist="Solo", album="Record", track=2),
    ]
    albums = {album["album"]: album for album in music_import.groupAlbums(files)}
    assert len(albums) == 2
    hits = albums["Hits"]
    assert hits["compilation"] and hits["artist"] == music_import.VARIOUS_ARTISTS
    assert len(hits["files"]) == 3
    # One artist's album split over two folders still joins up.
    assert not albums["Record"]["compilation"] and len(albums["Record"]["files"]) == 2


async def test_a_compilation_is_searched_by_its_title_alone(monkeypatch):
    from app.services.metadata.deezer import deezer_service

    queries = []

    async def searchAlbum(query, limit=25):
        queries.append(query)
        return [{"id": 5, "title": "Hits", "artist": {"id": 1, "name": "Various Artists"}, "nb_tracks": 2}]

    monkeypatch.setattr(deezer_service, "search_album", searchAlbum)
    album = music_import.albumFromFiles(
        [scanned("/c/1.flac", artist="A", album="Hits"), scanned("/c/2.flac", artist="B", album="Hits")]
    )
    ranked = await music_import.rankCandidates(album)
    assert queries == ["Hits"]
    assert music_import.isConfidentMatch(album, ranked[0][1], ranked[0][0])
