"""The Watch detail page's extras. The detail carries the tagline, picture and sound badges, file duration and
what the More menu may offer, media info lists a file's tracks, moments list the profile's bookmarks and the
account's clips of a title, manual collections take and drop single titles, the browse pages filter by keyword,
and a movie keeps its own audio and subtitle choice."""

import os

import pytest

from app.services import media_files
from tests.integration.api.librarySupport import insertRow
from tests.integration.api.watchSupport import PLAY_ALL, VIEW_ALL, account, library, watchApi

__all__ = ["account", "library"]

ALL = VIEW_ALL + PLAY_ALL
MANAGE_ALL = ["movies.manage", "shows.manage", "anime.manage", "music.manage"]

STREAMS = [
    {"type": "video", "index": 0, "codec": "hevc", "width": 3840, "height": 1600, "profile": "Main 10",
     "bitDepth": 10, "fps": 23.976, "bitRate": 24000000, "default": True},
    {"type": "audio", "index": 1, "codec": "eac3", "language": "en", "title": "English", "channels": 6,
     "channelLayout": "5.1(side)", "profile": "Dolby Digital Plus + Dolby Atmos", "default": True},
    {"type": "audio", "index": 2, "codec": "aac", "language": "de", "title": "Deutsch", "channels": 2,
     "channelLayout": "stereo", "default": False},
    {"type": "subtitle", "index": 3, "codec": "subrip", "language": "en", "title": "English (CC)",
     "forced": False, "hearingImpaired": True, "default": False, "external": False},
]  # fmt: skip


@pytest.fixture
async def filedMovie(pool, tmp_path):
    """A movie whose recorded file exists, with a current probe that has 4K Dolby Vision and Atmos 5.1."""
    path = str(tmp_path / "Wtst Filed Movie.mkv")
    with open(path, "wb") as handle:
        handle.write(b"\0" * 64)
    movieId = await insertRow(
        pool,
        "movies",
        title="Wtst Filed Movie",
        tagline="Wtst every day counts.",
        writers=[{"id": 7, "name": "Wtst Writer"}],
        keywords=["wtstkeyword"],
        status="downloaded",
        monitored=True,
        has_file=True,
        file_path=path,
        runtime=120,
    )
    fileId = await insertRow(
        pool,
        "media_files",
        media_type="movie",
        media_id=movieId,
        file_path=path,
        file_name=os.path.basename(path),
        file_size=64,
        container="MKV",
        resolution="3840x1600",
        codec="HEVC",
        hdr=True,
        hdr_type="DV",
        dv_profile=8,
        audio_codec="EAC3",
        audio_channels="5.1",
        duration_seconds=7200.0,
        bit_rate=25000000,
        streams=STREAMS,
        chapters=[],
        probe_version=media_files.PROBE_VERSION,
    )
    yield {"id": movieId, "fileId": fileId, "path": path}
    await pool.execute("DELETE FROM playback_clips WHERE media_type = 'movie' AND media_id = $1", movieId)
    await pool.execute("DELETE FROM playback_bookmarks WHERE media_type = 'movie' AND media_id = $1", movieId)
    await pool.execute("DELETE FROM media_files WHERE id = $1", fileId)
    await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


async def test_the_detail_carries_tagline_badges_duration_and_actions(pool, library, account, filedMovie):
    async with watchApi(pool, account, ALL + MANAGE_ALL + ["playback.download_device", "system.settings"]) as api:
        detail = (await api.get(f"/watch/item/movie/{filedMovie['id']}")).json()
    assert detail["tagline"] == "Wtst every day counts."
    assert detail["badges"] == ["4K", "Dolby Vision", "Atmos", "5.1"]
    assert detail["duration"] == 7200.0
    assert detail["writers"] == [{"id": 7, "name": "Wtst Writer", "character": None, "profilePath": None}]
    assert detail["actions"] == {
        "canDelete": True,
        "canDownload": True,
        "canAnalyze": True,
        "canEditCollections": True,
    }

    async with watchApi(pool, account, ALL) as api:
        plain = (await api.get(f"/watch/item/movie/{filedMovie['id']}")).json()
        show = (await api.get(f"/watch/item/show/{library['show']}")).json()
    assert plain["actions"] == {
        "canDelete": False,
        "canDownload": False,
        "canAnalyze": False,
        "canEditCollections": False,
    }
    assert show["badges"] == [] and show["tagline"] is None and "actions" in show


async def test_a_kids_profile_gets_no_more_menu_actions(pool, library, account):
    granted = ALL + MANAGE_ALL + ["playback.download_device", "system.settings"]
    async with watchApi(pool, account, granted, profileId=account["kidsId"]) as api:
        detail = (await api.get(f"/watch/item/movie/{library['movieNew']}")).json()
    assert detail["actions"] == {
        "canDelete": False,
        "canDownload": False,
        "canAnalyze": False,
        "canEditCollections": False,
    }


async def test_media_info_lists_the_file_and_its_tracks(pool, library, account, filedMovie):
    async with watchApi(pool, account, ALL + ["movies.manage"]) as api:
        answer = await api.get(f"/watch/media-info/movie/{filedMovie['id']}")
    assert answer.status_code == 200, answer.text
    info = answer.json()
    assert info["mediaType"] == "movie" and info["id"] == filedMovie["id"]
    first = info["files"][0]
    assert first["path"] == filedMovie["path"] and first["fileName"] == "Wtst Filed Movie.mkv"
    assert first["container"] == "MKV" and first["size"] == 64 and first["bitrate"] == 25000000
    assert first["video"]["codec"] == "HEVC" and first["video"]["resolution"] == "4K"
    assert first["video"]["hdr"] == "Dolby Vision" and first["video"]["dolbyVisionProfile"] == 8
    assert [track["language"] for track in first["audioTracks"]] == ["en", "de"]
    assert first["audioTracks"][0]["channelLayout"] == "5.1" and first["audioTracks"][1]["channelLayout"] == "Stereo"
    assert first["subtitleTracks"] == [
        {
            "index": 3,
            "language": "en",
            "title": "English (CC)",
            "codec": "SUBRIP",
            "forced": False,
            "hearingImpaired": True,
            "default": False,
            "external": False,
        }
    ]

    # Accounts that may not manage the library see the file name without the path.
    async with watchApi(pool, account, ALL) as api:
        info = (await api.get(f"/watch/media-info/movie/{filedMovie['id']}")).json()
        assert info["files"][0]["path"] is None and info["files"][0]["fileName"] == "Wtst Filed Movie.mkv"
        assert (await api.get("/watch/media-info/movie/987654321")).status_code == 404
    async with watchApi(pool, account, ["shows.view"]) as api:
        assert (await api.get(f"/watch/media-info/movie/{filedMovie['id']}")).status_code == 403


async def test_moments_list_bookmarks_and_clips_of_the_title(pool, library, account, filedMovie):
    other = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('wtst-clip-friend', NULL, true) RETURNING id"
    )
    try:
        await insertRow(
            pool,
            "playback_bookmarks",
            profile_id=account["profileId"],
            media_type="movie",
            media_id=filedMovie["id"],
            position=300.0,
            note="Wtst late",
        )
        await insertRow(
            pool,
            "playback_bookmarks",
            profile_id=account["profileId"],
            media_type="movie",
            media_id=filedMovie["id"],
            position=60.0,
            note="Wtst early",
        )
        # Another profile's bookmark stays out.
        await insertRow(
            pool,
            "playback_bookmarks",
            profile_id=account["otherId"],
            media_type="movie",
            media_id=filedMovie["id"],
            position=90.0,
        )
        common = {
            "media_type": "movie",
            "media_id": filedMovie["id"],
            "media_file_id": filedMovie["fileId"],
            "start_seconds": 10.0,
            "duration_seconds": 20.0,
        }
        mine = await insertRow(
            pool,
            "playback_clips",
            user_id=account["id"],
            title="Wtst mine",
            status="ready",
            rendition_key="wtst-mine",
            **common,
        )
        shared = await insertRow(
            pool,
            "playback_clips",
            user_id=other,
            title="Wtst shared",
            status="ready",
            rendition_key="wtst-shared",
            **common,
        )
        hidden = await insertRow(
            pool,
            "playback_clips",
            user_id=other,
            title="Wtst private",
            status="ready",
            rendition_key="wtst-private",
            **common,
        )
        await pool.execute(
            "INSERT INTO playback_clip_shares (clip_id, user_id) VALUES ($1, $2)", shared, account["id"]
        )

        async with watchApi(pool, account, ALL) as api:
            answer = await api.get(f"/watch/item/movie/{filedMovie['id']}/moments")
            empty = (await api.get(f"/watch/item/show/{library['show']}/moments")).json()
        assert answer.status_code == 200, answer.text
        moments = answer.json()
        assert [entry["note"] for entry in moments["bookmarks"]] == ["Wtst early", "Wtst late"]
        assert moments["bookmarks"][0]["title"] == "Wtst Filed Movie"
        clipIds = {clip["id"] for clip in moments["clips"]}
        assert clipIds == {mine, shared} and hidden not in clipIds
        assert empty == {"bookmarks": [], "clips": []}

        async with watchApi(pool, account, VIEW_ALL) as api:
            assert (await api.get(f"/watch/item/movie/{filedMovie['id']}/moments")).status_code == 403
    finally:
        await pool.execute("DELETE FROM playback_clips WHERE user_id = $1", other)
        await pool.execute("DELETE FROM users WHERE id = $1", other)


async def test_manual_collections_take_and_drop_single_titles(pool, library, account):
    manual = await insertRow(pool, "collections", name="Wtst Picks", kind="manual")
    smart = await insertRow(
        pool,
        "collections",
        name="Wtst Smart",
        kind="smart",
        rules={"match": "all", "conditions": [{"field": "genre", "op": "includes", "value": ["Wtst Action"]}]},
    )
    try:
        async with watchApi(pool, account, ALL + ["movies.manage"]) as api:
            added = await api.post(
                f"/watch/collections/{manual}/items", json={"mediaType": "movie", "id": library["movieNew"]}
            )
            assert added.status_code == 200, added.text
            assert added.json()["itemCount"] == 1
            again = await api.post(
                f"/watch/collections/{manual}/items", json={"mediaType": "movie", "id": library["movieNew"]}
            )
            assert again.json()["itemCount"] == 1
            await api.post(
                f"/watch/collections/{manual}/items", json={"mediaType": "movie", "id": library["movieOld"]}
            )
            order = await pool.fetch(
                "SELECT media_id FROM collection_items WHERE collection_id = $1 ORDER BY sort_order", manual
            )
            assert [row["media_id"] for row in order] == [library["movieNew"], library["movieOld"]]

            detail = (await api.get(f"/watch/item/movie/{library['movieNew']}")).json()
            assert {"id": manual, "name": "Wtst Picks"} in detail["collections"]

            # A show needs shows.manage, and rule based collections hold no picked titles.
            refused = await api.post(
                f"/watch/collections/{manual}/items", json={"mediaType": "show", "id": library["show"]}
            )
            assert refused.status_code == 403
            ruled = await api.post(
                f"/watch/collections/{smart}/items", json={"mediaType": "movie", "id": library["movieNew"]}
            )
            assert ruled.status_code == 400
            missing = await api.post(
                f"/watch/collections/{manual}/items", json={"mediaType": "movie", "id": 987654321}
            )
            assert missing.status_code == 404

            removed = await api.delete(f"/watch/collections/{manual}/items/movie/{library['movieNew']}")
            assert removed.status_code == 204
            left = await pool.fetch("SELECT media_id FROM collection_items WHERE collection_id = $1", manual)
            assert [row["media_id"] for row in left] == [library["movieOld"]]

        async with watchApi(pool, account, ALL + ["movies.manage"], profileId=account["kidsId"]) as api:
            kids = await api.post(
                f"/watch/collections/{manual}/items", json={"mediaType": "movie", "id": library["movieNew"]}
            )
            assert kids.status_code == 403
        async with watchApi(pool, account, ALL) as api:
            viewerOnly = await api.delete(f"/watch/collections/{manual}/items/movie/{library['movieOld']}")
            assert viewerOnly.status_code == 403
    finally:
        await pool.execute("DELETE FROM collections WHERE id = ANY($1::int[])", [manual, smart])


async def test_browse_filters_by_keyword(pool, library, account):
    async with watchApi(pool, account, ALL) as api:
        heist = (await api.get("/watch/browse/movies", params={"keyword": "heist"})).json()
        upper = (await api.get("/watch/browse/movies", params={"keyword": " Heist "})).json()
        blank = (await api.get("/watch/browse/movies", params={"keyword": ""})).json()
        albums = (await api.get("/watch/browse/albums", params={"keyword": "heist"})).json()
    titles = [card["title"] for card in heist["items"] if card["title"].startswith("Wtst")]
    assert titles == ["Wtst Alpha Action"]
    assert [card["title"] for card in upper["items"] if card["title"].startswith("Wtst")] == titles
    assert len([card for card in blank["items"] if card["title"].startswith("Wtst")]) > 1
    assert not [card for card in albums["items"] if card["title"].startswith("Wtst")]


async def test_a_movie_keeps_its_own_track_choice(pool, library, account, filedMovie):
    from tests.integration.api.test_profile_playback import apiAs, watchAs

    await watchAs(pool, account, account["profileId"])
    try:
        async with apiAs(account) as api:
            saved = await api.put(
                f"/playback/show-preferences/movie/{filedMovie['id']}",
                json={"audioLanguage": "de", "subtitle": {"enabled": True, "language": "en", "hearingImpaired": True}},
            )
            assert saved.status_code == 200, saved.text
            stored = saved.json()
            assert stored["showType"] == "movie" and stored["showId"] == filedMovie["id"]
            assert stored["audioLanguage"] == "de"
            assert stored["subtitle"] == {"enabled": True, "language": "en", "forced": False, "hearingImpaired": True}
            read = (await api.get(f"/playback/show-preferences/movie/{filedMovie['id']}")).json()
            assert read["audioLanguage"] == "de"

            autoplay = await api.put(
                f"/playback/show-preferences/movie/{filedMovie['id']}", json={"autoplayNext": True}
            )
            assert autoplay.status_code == 400

            cleared = await api.put(
                f"/playback/show-preferences/movie/{filedMovie['id']}", json={"audioLanguage": None, "subtitle": None}
            )
            assert cleared.json()["audioLanguage"] is None and cleared.json()["subtitle"] is None
        rows = await pool.fetchval("SELECT count(*) FROM show_preferences WHERE show_type = 'movie'")
        assert rows == 0
    finally:
        await pool.execute("DELETE FROM show_preferences WHERE show_type = 'movie' AND show_id = $1", filedMovie["id"])
