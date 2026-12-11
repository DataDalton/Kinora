"""Music library features through the API: playlists with sharing, smart and automatic playlists, M3U import
and export, likes, ratings and play counts, audio analysis with ReplayGain, lyrics, mood mixes, radio,
soundtrack links, the folder view and the music party queue.

The audio files are sine tones ffmpeg writes into a temporary music root folder. Every title starts
with Wtmu, so assertions can pick this library out of rows other tests left in the session database.
"""

import shutil
import subprocess
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Iterable, Optional

import httpx
import pytest

from app.services import music_analysis, music_soundtracks, profiles
from tests.integration.api.librarySupport import insertRow
from tests.integration.api.watchSupport import account, setProgress  # noqa: F401

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")

PLAY = ["music.play", "playback.party_host"]
MANAGE = ["music.manage", "playback.party_host"]
ROCK = "Wtmu Rock"
SYNCED_LYRICS = "[00:01.00]Line one\n[00:02.50]Line two"


def writeTone(path, frequency: int, volume: str, lyrics: Optional[str] = None) -> None:
    args = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency={frequency}:sample_rate=44100"]
    args += ["-t", "6", "-af", f"volume={volume}", "-c:a", "flac"]
    if lyrics:
        args += ["-metadata", f"LYRICS={lyrics}"]
    subprocess.run(args + [str(path)], check=True, capture_output=True)


@pytest.fixture(scope="module")
async def library(pool, tmp_path_factory):
    """A music root folder with one artist, a clean album of three tones, an explicit album and a soundtrack."""
    root = tmp_path_factory.mktemp("wtmu-music")
    albumFolder = root / "Wtmu Artist" / "Wtmu Album"
    explicitFolder = root / "Wtmu Artist" / "Wtmu Explicit"
    soundtrackFolder = root / "Wtmu Film OST"
    for folder in (albumFolder, explicitFolder, soundtrackFolder):
        folder.mkdir(parents=True)
    paths = {
        "quiet": albumFolder / "01 Wtmu Quiet.flac",
        "loud": albumFolder / "02 Wtmu Loud.flac",
        "third": albumFolder / "03 Wtmu Third.flac",
        "explicit": explicitFolder / "01 Wtmu Rude.flac",
        "theme": soundtrackFolder / "01 Wtmu Theme.flac",
    }
    writeTone(paths["quiet"], 440, "-12dB")
    writeTone(paths["loud"], 660, "0dB", lyrics=SYNCED_LYRICS)
    writeTone(paths["third"], 550, "-6dB")
    writeTone(paths["explicit"], 330, "-6dB")
    writeTone(paths["theme"], 220, "-6dB")
    (albumFolder / "01 Wtmu Quiet.lrc").write_text("[ti:Quiet]\nPlain words\nMore words", encoding="utf-8")

    ids = {"root": root}
    ids["rootFolder"] = await insertRow(
        pool, "root_folders", media_type="music", name="Wtmu Music", root_path=str(root), download_path=str(root)
    )
    ids["artist"] = await insertRow(
        pool, "artists", name="Wtmu Artist", monitored=True, has_files=True, deezer_id=990077001
    )
    ids["otherArtist"] = await insertRow(pool, "artists", name="Wtmu Composer", monitored=True, has_files=True)
    common = {"status": "downloaded", "monitored": True, "has_file": True}
    ids["album"] = await insertRow(
        pool,
        "albums",
        title="Wtmu Album",
        genres=[{"name": ROCK}],
        artist_id=ids["artist"],
        artist_name="Wtmu Artist",
        release_date=datetime(1994, 3, 1),
        cover_medium="https://cdn.example/wtmu.jpg",
        **common,
    )
    ids["explicitAlbum"] = await insertRow(
        pool,
        "albums",
        title="Wtmu Explicit",
        genres=[{"name": ROCK}],
        artist_id=ids["artist"],
        artist_name="Wtmu Artist",
        release_date=datetime(2001, 1, 1),
        **common,
    )
    ids["soundtrackAlbum"] = await insertRow(
        pool,
        "albums",
        title="Wtmu Film (Original Motion Picture Soundtrack)",
        genres=[{"name": "Films/Games"}],
        artist_id=ids["otherArtist"],
        artist_name="Wtmu Composer",
        release_date=datetime(2019, 6, 1),
        **common,
    )
    ids["movie"] = await insertRow(
        pool,
        "movies",
        title="Wtmu Film",
        release_date=datetime(2019, 5, 1),
        has_file=False,
        status="downloaded",
        monitored=True,
    )
    ids["tracks"] = {}
    for position, key in enumerate(("quiet", "loud", "third"), start=1):
        ids["tracks"][key] = await insertRow(
            pool,
            "tracks",
            title=f"Wtmu {key.title()}",
            album_id=ids["album"],
            artist_name="Wtmu Artist",
            track_position=position,
            disk_number=1,
            duration=6,
            has_file=True,
            file_path=str(paths[key]),
            file_size=paths[key].stat().st_size,
        )
    ids["tracks"]["explicit"] = await insertRow(
        pool,
        "tracks",
        title="Wtmu Rude",
        album_id=ids["explicitAlbum"],
        artist_name="Wtmu Artist",
        track_position=1,
        duration=6,
        explicit_lyrics=True,
        has_file=True,
        file_path=str(paths["explicit"]),
        file_size=paths["explicit"].stat().st_size,
    )
    ids["tracks"]["theme"] = await insertRow(
        pool,
        "tracks",
        title="Wtmu Theme",
        album_id=ids["soundtrackAlbum"],
        artist_name="Wtmu Composer",
        track_position=1,
        duration=6,
        has_file=True,
        file_path=str(paths["theme"]),
        file_size=paths["theme"].stat().st_size,
    )
    ids["paths"] = paths
    profiles.clearRatingTable()
    yield ids
    await pool.execute("DELETE FROM watch_parties WHERE title LIKE 'Wtmu%'")
    await pool.execute("DELETE FROM playlists WHERE name LIKE 'Wtmu%'")
    await pool.execute(
        "DELETE FROM albums WHERE id = ANY($1::int[])", [ids["album"], ids["explicitAlbum"], ids["soundtrackAlbum"]]
    )
    await pool.execute("DELETE FROM artists WHERE id = ANY($1::int[])", [ids["artist"], ids["otherArtist"]])
    await pool.execute("DELETE FROM movies WHERE id = $1", ids["movie"])
    await pool.execute("DELETE FROM root_folders WHERE id = $1", ids["rootFolder"])
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
async def friend(pool):
    """A second account with one profile and a sign-in session."""
    from app.core.sessions import createSession

    userId = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('wtmu-friend', NULL, true) RETURNING id"
    )
    async with pool.acquire() as conn:
        sessionId = await createSession(conn, userId, "Mozilla/5.0 (Windows NT 10.0) Chrome/140.0", "127.0.0.1")
        profileId = await profiles.createDefaultProfile(conn, userId, "wtmu-friend")
    yield {"id": userId, "sessionId": sessionId, "profileId": profileId}
    await pool.execute("DELETE FROM users WHERE id = $1", userId)


@asynccontextmanager
async def musicApi(pool, person, permissions: Iterable[str], profileId: Optional[int] = None, today=None):
    """A client signed in to the person's session, listening as profileId."""
    from app.api.v1.endpoints.auth import get_current_user
    from app.api.v1.endpoints.music_library_features import MusicClock, musicClock
    from app.core.clock import utcNowNaive
    from app.core.permissions import expandPermissions
    from app.main import app
    from app.schemas.user import UserWithPermissions

    await pool.execute(
        "UPDATE user_sessions SET profile_id = $2 WHERE id = $1::uuid",
        person["sessionId"],
        profileId or person["profileId"],
    )
    now = datetime.now(timezone.utc)
    current = UserWithPermissions(
        id=person["id"],
        username="wtmu",
        is_active=True,
        permissions=sorted(expandPermissions(set(permissions))),
        created_at=now,
        updated_at=now,
    )
    current.sessionId = person["sessionId"]

    async def currentUser():
        return current

    app.dependency_overrides[get_current_user] = currentUser
    app.dependency_overrides[musicClock] = lambda: MusicClock(now=utcNowNaive(), today=today or date.today())
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://kinora.test/api/v1"
        ) as client:
            yield client
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(musicClock, None)


@asynccontextmanager
async def guestApi(token: str):
    from app.main import app

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://kinora.test/api/v1",
        headers={"X-Party-Guest": token},
    ) as client:
        yield client


def trackIdsOf(tracks):
    return [entry["track"]["id"] if "track" in entry else entry["id"] for entry in tracks]


# Playlists


async def test_manual_playlist_add_reorder_move_remove(pool, library, account):
    tracks = library["tracks"]
    async with musicApi(pool, account, PLAY) as client:
        created = await client.post(
            "/music/playlists", json={"name": "Wtmu Mix", "trackIds": [tracks["loud"], tracks["quiet"]]}
        )
        assert created.status_code == 201, created.text
        playlist = created.json()
        assert playlist["isOwner"] and playlist["canEdit"] and playlist["visibility"] == "private"
        assert trackIdsOf(playlist["tracks"]) == [tracks["loud"], tracks["quiet"]]
        playlistId = playlist["id"]

        added = await client.post(f"/music/playlists/{playlistId}/tracks", json={"albumId": library["album"]})
        assert added.json() == {"added": 1, "skipped": 2}
        again = await client.post(
            f"/music/playlists/{playlistId}/tracks", json={"trackIds": [tracks["quiet"]], "skipDuplicates": False}
        )
        assert again.json()["added"] == 1

        detail = (await client.get(f"/music/playlists/{playlistId}")).json()
        assert trackIdsOf(detail["tracks"]) == [tracks["loud"], tracks["quiet"], tracks["third"], tracks["quiet"]]
        assert detail["trackCount"] == 4 and detail["durationSeconds"] == 24
        entries = [entry["entryId"] for entry in detail["tracks"]]

        reordered = await client.put(f"/music/playlists/{playlistId}/order", json={"entryIds": entries[::-1]})
        assert reordered.status_code == 204
        incomplete = await client.put(f"/music/playlists/{playlistId}/order", json={"entryIds": entries[:2]})
        assert incomplete.status_code == 409
        moved = await client.post(f"/music/playlists/{playlistId}/move", json={"entryId": entries[0], "toIndex": 0})
        assert moved.status_code == 204
        detail = (await client.get(f"/music/playlists/{playlistId}")).json()
        assert [entry["entryId"] for entry in detail["tracks"]] == [entries[0], entries[3], entries[2], entries[1]]

        removed = await client.delete(f"/music/playlists/{playlistId}/tracks", params={"entryId": [entries[3]]})
        assert removed.json() == {"removed": 1}
        detail = (await client.get(f"/music/playlists/{playlistId}")).json()
        assert [entry["position"] for entry in detail["tracks"]] == [0, 1, 2]

        renamed = await client.patch(f"/music/playlists/{playlistId}", json={"name": "Wtmu Renamed"})
        assert renamed.json()["name"] == "Wtmu Renamed"
        listing = (await client.get("/music/playlists")).json()
        own = [entry for entry in listing["own"] if entry["id"] == playlistId]
        assert own and own[0]["trackCount"] == 3 and own[0]["coverUrls"] == ["https://cdn.example/wtmu.jpg"]

        assert (await client.delete(f"/music/playlists/{playlistId}")).status_code == 204
        assert (await client.get(f"/music/playlists/{playlistId}")).status_code == 404


async def test_sharing_and_collaboration(pool, library, account, friend):
    tracks = library["tracks"]
    async with musicApi(pool, account, PLAY) as owner:
        playlist = (
            await owner.post("/music/playlists", json={"name": "Wtmu Shared", "trackIds": [tracks["quiet"]]})
        ).json()
    playlistId = playlist["id"]

    async with musicApi(pool, friend, PLAY) as other:
        assert (await other.get(f"/music/playlists/{playlistId}")).status_code == 404
        assert all(entry["id"] != playlistId for entry in (await other.get("/music/playlists")).json()["shared"])

    async with musicApi(pool, account, PLAY) as owner:
        await owner.patch(f"/music/playlists/{playlistId}", json={"visibility": "shared"})
    async with musicApi(pool, friend, PLAY) as other:
        shared = (await other.get(f"/music/playlists/{playlistId}")).json()
        assert not shared["isOwner"] and not shared["canEdit"] and shared["sharedWith"] is None
        assert any(entry["id"] == playlistId for entry in (await other.get("/music/playlists")).json()["shared"])
        refused = await other.post(f"/music/playlists/{playlistId}/tracks", json={"trackIds": [tracks["loud"]]})
        assert refused.status_code == 403
        assert (await other.patch(f"/music/playlists/{playlistId}", json={"name": "Wtmu Taken"})).status_code == 403

    async with musicApi(pool, account, PLAY) as owner:
        changed = await owner.patch(
            f"/music/playlists/{playlistId}", json={"visibility": "collaborative", "sharedWith": [friend["id"]]}
        )
        assert changed.json()["sharedWith"] == [friend["id"]]
    async with musicApi(pool, friend, PLAY) as other:
        added = await other.post(f"/music/playlists/{playlistId}/tracks", json={"trackIds": [tracks["loud"]]})
        assert added.json()["added"] == 1
        assert (await other.delete(f"/music/playlists/{playlistId}")).status_code == 403

    # Sharing with named users hides the playlist from the rest.
    thirdId = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('wtmu-third', NULL, true) RETURNING id"
    )
    try:
        async with musicApi(pool, account, PLAY) as owner:
            await owner.patch(f"/music/playlists/{playlistId}", json={"sharedWith": [thirdId]})
        async with musicApi(pool, friend, PLAY) as other:
            assert (await other.get(f"/music/playlists/{playlistId}")).status_code == 404
            assert all(entry["id"] != playlistId for entry in (await other.get("/music/playlists")).json()["shared"])
        async with musicApi(pool, account, PLAY, profileId=account["otherId"]) as sibling:
            assert (await sibling.get(f"/music/playlists/{playlistId}")).status_code == 200
    finally:
        await pool.execute("DELETE FROM users WHERE id = $1", thirdId)


async def test_kids_profile_never_sees_explicit_tracks(pool, library, account):
    tracks = library["tracks"]
    async with musicApi(pool, account, PLAY) as client:
        playlist = (
            await client.post(
                "/music/playlists",
                json={
                    "name": "Wtmu Family",
                    "visibility": "shared",
                    "trackIds": [tracks["explicit"], tracks["quiet"]],
                },
            )
        ).json()
        assert trackIdsOf(playlist["tracks"]) == [tracks["explicit"], tracks["quiet"]]
    async with musicApi(pool, account, PLAY, profileId=account["kidsId"]) as kids:
        seen = (await kids.get(f"/music/playlists/{playlist['id']}")).json()
        assert trackIdsOf(seen["tracks"]) == [tracks["quiet"]]
        assert (await kids.get(f"/music/tracks/{tracks['explicit']}/lyrics")).status_code == 404
        smart = (
            await kids.post(
                "/music/playlists/preview",
                json={"rules": {"conditions": [{"field": "artist", "op": "includes", "value": ["Wtmu Artist"]}]}},
            )
        ).json()
        assert tracks["explicit"] not in trackIdsOf(smart["tracks"])
        assert tracks["quiet"] in trackIdsOf(smart["tracks"])


async def test_smart_playlist_follows_ratings(pool, library, account):
    tracks = library["tracks"]
    rules = {
        "match": "all",
        "conditions": [
            {"field": "genre", "op": "includes", "value": [ROCK]},
            {"field": "rating", "op": "gte", "value": 4},
        ],
    }
    async with musicApi(pool, account, PLAY) as client:
        bad = await client.post(
            "/music/playlists", json={"name": "Wtmu Bad", "kind": "smart", "rules": {"conditions": []}}
        )
        assert bad.status_code == 400
        created = await client.post(
            "/music/playlists", json={"name": "Wtmu Smart", "kind": "smart", "rules": rules, "sort": "title"}
        )
        assert created.status_code == 201, created.text
        playlistId = created.json()["id"]
        assert created.json()["tracks"] == []
        refused = await client.post(f"/music/playlists/{playlistId}/tracks", json={"trackIds": [tracks["quiet"]]})
        assert refused.status_code == 409

        await client.put(f"/music/ratings/track/{tracks['third']}", json={"rating": 5})
        await client.put(f"/music/ratings/track/{tracks['loud']}", json={"rating": 4, "liked": True})
        detail = (await client.get(f"/music/playlists/{playlistId}")).json()
        assert trackIdsOf(detail["tracks"]) == [tracks["loud"], tracks["third"]]

    # Ratings belong to the profile listening, so another profile sees its own matches.
    async with musicApi(pool, account, PLAY, profileId=account["otherId"]) as other:
        assert (await other.get(f"/music/playlists/{playlistId}")).status_code == 404
        preview = (await other.post("/music/playlists/preview", json={"rules": rules})).json()
        assert preview == {"tracks": [], "total": 0}


async def test_ratings_likes_and_play_counts(pool, library, account):
    tracks = library["tracks"]
    async with musicApi(pool, account, PLAY) as client:
        assert (await client.put("/music/ratings/track/999999999", json={"liked": True})).status_code == 404
        assert (await client.put(f"/music/ratings/track/{tracks['quiet']}", json={"rating": 7})).status_code == 422
        liked = await client.put(f"/music/ratings/track/{tracks['quiet']}", json={"liked": True})
        assert liked.json() == {"liked": True, "rating": None}
        rated = await client.put(f"/music/ratings/track/{tracks['quiet']}", json={"rating": 3})
        assert rated.json() == {"liked": True, "rating": 3}
        await client.put(f"/music/ratings/album/{library['album']}", json={"liked": True, "rating": 5})

        await setProgress(pool, account["profileId"], "track", tracks["quiet"], 6, 6, watched=True, days=1)
        await pool.execute(
            "UPDATE watch_progress SET play_count = 4 WHERE profile_id = $1 AND media_type = 'track' AND media_id = $2",
            account["profileId"],
            tracks["quiet"],
        )
        await setProgress(pool, account["profileId"], "track", tracks["loud"], 6, 6, watched=True, days=2)
        await pool.execute(
            "UPDATE watch_progress SET play_count = 1 WHERE profile_id = $1 AND media_type = 'track' AND media_id = $2",
            account["profileId"],
            tracks["loud"],
        )
        listening = (
            await client.get(
                "/music/listening",
                params={"trackId": [tracks["quiet"], tracks["third"]], "albumId": [library["album"]]},
            )
        ).json()
        assert listening["tracks"][str(tracks["quiet"])]["playCount"] == 4
        assert listening["tracks"][str(tracks["quiet"])]["liked"] is True
        assert listening["tracks"][str(tracks["third"])] == {
            "liked": False,
            "rating": None,
            "playCount": 0,
            "lastPlayedAt": None,
        }
        album = listening["albums"][str(library["album"])]
        assert album["playCount"] == 5 and album["liked"] and album["rating"] == 5 and album["lastPlayedAt"]

        likedTracks = (await client.get("/music/liked/tracks")).json()
        assert tracks["quiet"] in [track["id"] for track in likedTracks["tracks"]]
        assert library["album"] in [
            album["id"] for album in (await client.get("/music/liked/albums")).json()["albums"]
        ]
        recent = (await client.get("/music/recently-played")).json()["tracks"]
        ours = [track["id"] for track in recent if track["title"].startswith("Wtmu")]
        assert ours[:2] == [tracks["quiet"], tracks["loud"]]

        autos = (await client.get("/music/auto-playlists")).json()
        keys = [entry["key"] for entry in autos["playlists"]]
        assert "onRepeat" in keys and "recentlyAdded" in keys and "neverPlayed" in keys
        onRepeat = (await client.get("/music/auto-playlists/onRepeat")).json()
        assert [track["id"] for track in onRepeat["tracks"]] == [tracks["quiet"]]
        neverPlayed = [
            track["id"] for track in (await client.get("/music/auto-playlists/neverPlayed")).json()["tracks"]
        ]
        assert tracks["third"] in neverPlayed and tracks["quiet"] not in neverPlayed
        decade = (await client.get("/music/auto-playlists/decade-1990")).json()
        assert {track["id"] for track in decade["tracks"]} >= {tracks["quiet"], tracks["loud"], tracks["third"]}
        assert decade["name"] == "1990s Mix"
        daily = (await client.get("/music/auto-playlists/daily-wtmu rock")).json()
        assert tracks["third"] in [track["id"] for track in daily["tracks"]]
        assert (await client.get("/music/auto-playlists/nothing")).status_code == 404

        # Clearing the rating and the like removes the row.
        await client.put(f"/music/ratings/track/{tracks['quiet']}", json={"liked": False, "clearRating": True})
        assert not await pool.fetchval(
            "SELECT count(*) FROM music_ratings WHERE profile_id = $1 AND media_type = 'track' AND media_id = $2",
            account["profileId"],
            tracks["quiet"],
        )

    async with musicApi(pool, account, PLAY) as client:
        await client.put(f"/music/ratings/track/{tracks['third']}", json={"liked": True})
        await pool.execute(
            "UPDATE watch_progress SET last_watched_at = $3 WHERE profile_id = $1 AND media_id = $2 AND media_type = 'track'",
            account["profileId"],
            tracks["quiet"],
            datetime.now() - timedelta(days=200),
        )
        forgotten = (await client.get("/music/auto-playlists/forgottenFavourites")).json()
        assert {tracks["quiet"], tracks["third"]} <= {track["id"] for track in forgotten["tracks"]}


# M3U


async def test_m3u_import_and_export(pool, library, account):
    tracks = library["tracks"]
    paths = library["paths"]
    content = "\n".join(
        [
            "#EXTM3U",
            "#EXTINF:6,Wtmu Artist - Wtmu Loud",
            str(paths["loud"]),
            "#EXTINF:6,Someone - Whatever",
            "D:\\Elsewhere\\Wtmu Album\\01 Wtmu Quiet.flac",
            "#EXTINF:6,Wtmu Artist - Wtmu Third",
            "/nowhere/unknown.flac",
            "#EXTINF:6,Nobody - Missing Song",
            "/nowhere/missing.flac",
        ]
    )
    async with musicApi(pool, account, PLAY) as client:
        imported = await client.post("/music/playlists/import", json={"name": "Wtmu Imported", "content": content})
        assert imported.status_code == 201, imported.text
        result = imported.json()
        assert result["matched"] == 3
        assert result["unmatched"] == [
            {"line": 9, "path": "/nowhere/missing.flac", "artist": "Nobody", "title": "Missing Song"}
        ]
        playlistId = result["playlist"]["id"]
        detail = (await client.get(f"/music/playlists/{playlistId}")).json()
        assert trackIdsOf(detail["tracks"]) == [tracks["loud"], tracks["quiet"], tracks["third"]]

        exported = await client.get(f"/music/playlists/{playlistId}/export")
        assert exported.status_code == 200
        assert 'filename="Wtmu Imported.m3u8"' in exported.headers["content-disposition"]
        lines = exported.text.splitlines()
        assert lines[0] == "#EXTM3U"
        assert lines[2:4] == ["#EXTINF:6,Wtmu Artist - Wtmu Loud", str(paths["loud"])]
        relative = (await client.get(f"/music/playlists/{playlistId}/export", params={"pathStyle": "relative"})).text
        assert "Wtmu Artist/Wtmu Album/02 Wtmu Loud.flac" in relative.splitlines()

        empty = await client.post("/music/playlists/import", json={"name": "Wtmu Empty", "content": "#EXTM3U\n"})
        assert empty.status_code == 400


# Analysis, ReplayGain and lyrics


async def test_loudness_analysis_and_replay_gain(pool, library, account):
    tracks = library["tracks"]
    async with pool.acquire() as conn:
        albumTracks = await music_analysis.tracksOf(conn, "album", library["album"])
    assert [track["id"] for track in albumTracks] == [tracks["quiet"], tracks["loud"], tracks["third"]]
    for track in albumTracks:
        result = await music_analysis.analyzeTrack(pool, track, withFeatures=False)
        assert result["status"] == "analyzed", result
    rows = {
        row["track_id"]: dict(row)
        for row in await pool.fetch(
            "SELECT * FROM track_analysis WHERE track_id = ANY($1::int[])", [track["id"] for track in albumTracks]
        )
    }
    quiet, loud = rows[tracks["quiet"]], rows[tracks["loud"]]
    assert loud["loudness"] - quiet["loudness"] == pytest.approx(12.0, abs=0.5)
    assert quiet["track_gain"] - loud["track_gain"] == pytest.approx(12.0, abs=0.5)
    assert quiet["track_gain"] == pytest.approx(-18.0 - quiet["loudness"], abs=0.01)
    assert 0 < quiet["track_peak"] < loud["track_peak"] <= 1.01
    assert loud["loudness_version"] == music_analysis.LOUDNESS_VERSION and loud["features_version"] == 0
    album = await pool.fetchrow("SELECT * FROM album_loudness WHERE album_id = $1", library["album"])
    assert album["track_count"] == 3 and quiet["loudness"] < album["loudness"] < loud["loudness"]

    async with pool.acquire() as conn:
        pending = [track["id"] for track in await music_analysis.candidates(conn, 1000, withFeatures=False)]
    assert tracks["quiet"] not in pending and tracks["explicit"] in pending

    async with musicApi(pool, account, PLAY) as client:
        assert (await client.get("/music/preferences")).json() == {"replayGainMode": "track"}
        gain = (await client.get(f"/music/tracks/{tracks['quiet']}/gain")).json()
        assert gain["mode"] == "track" and gain["gainDb"] == pytest.approx(quiet["track_gain"], abs=0.01)
        assert (await client.put("/music/preferences", json={"replayGainMode": "album"})).json() == {
            "replayGainMode": "album"
        }
        assert (await client.put("/music/preferences", json={"replayGainMode": "loud"})).status_code == 422
        gain = (await client.get(f"/music/tracks/{tracks['quiet']}/gain")).json()
        assert gain["mode"] == "album" and gain["gainDb"] == pytest.approx(album["album_gain"], abs=0.01)
        await client.put("/music/preferences", json={"replayGainMode": "off"})
        assert (await client.get(f"/music/tracks/{tracks['quiet']}/gain")).json()["gainDb"] is None
        analysis = (await client.get(f"/music/tracks/{tracks['loud']}/analysis")).json()
        assert analysis["analyzed"] and not analysis["featuresAnalyzed"]
        await client.put("/music/preferences", json={"replayGainMode": "track"})

    async with musicApi(pool, account, MANAGE) as admin:
        status = (await admin.get("/music/analysis/status")).json()
        assert status["loudness"] >= 3 and "featuresAvailable" in status
    async with musicApi(pool, account, PLAY) as client:
        assert (await client.get("/music/analysis/status")).status_code == 403


async def test_missing_file_is_recorded(pool, library):
    result = await music_analysis.analyzeTrack(
        pool,
        {
            "id": library["tracks"]["theme"],
            "file_path": "/nowhere/wtmu.flac",
            "file_size": 1,
            "duration": 6,
            "album_id": None,
        },
        withFeatures=False,
    )
    assert result == {"status": "error", "trackId": library["tracks"]["theme"], "error": "File not found"}
    row = await pool.fetchrow(
        "SELECT attempts, error FROM track_analysis WHERE track_id = $1", library["tracks"]["theme"]
    )
    assert row["attempts"] == 1 and row["error"] == "File not found"
    await pool.execute("DELETE FROM track_analysis WHERE track_id = $1", library["tracks"]["theme"])


@pytest.mark.skipif(not music_analysis.featuresAvailable(), reason="librosa is not installed in this image")
async def test_feature_analysis_with_librosa(pool, library):
    track = {
        "id": library["tracks"]["third"],
        "file_path": str(library["paths"]["third"]),
        "file_size": library["paths"]["third"].stat().st_size,
        "duration": 6,
        "album_id": library["album"],
    }
    result = await music_analysis.analyzeTrack(pool, track, withFeatures=True)
    assert result["status"] == "analyzed", result
    row = await pool.fetchrow("SELECT * FROM track_analysis WHERE track_id = $1", track["id"])
    assert row["features_version"] == music_analysis.FEATURES_VERSION
    assert 0.0 <= row["energy"] <= 1.0 and 0.0 <= row["danceability"] <= 1.0
    # A 550 Hz tone sits closest to C sharp.
    assert row["musical_key"] == 1


async def test_lyrics_from_sidecar_and_tags(pool, library, account):
    tracks = library["tracks"]
    async with musicApi(pool, account, PLAY) as client:
        sidecar = (await client.get(f"/music/tracks/{tracks['quiet']}/lyrics")).json()
        assert sidecar == {
            "source": "sidecar",
            "synced": False,
            "lines": [{"time": None, "text": "Plain words"}, {"time": None, "text": "More words"}],
        }
        embedded = (await client.get(f"/music/tracks/{tracks['loud']}/lyrics")).json()
        assert embedded == {
            "source": "embedded",
            "synced": True,
            "lines": [{"time": 1.0, "text": "Line one"}, {"time": 2.5, "text": "Line two"}],
        }
        none = (await client.get(f"/music/tracks/{tracks['third']}/lyrics")).json()
        assert none == {"source": None, "synced": False, "lines": []}
        assert (await client.get("/music/tracks/999999999/lyrics")).status_code == 404


# Moods and radio


async def test_mood_mix_and_radio(pool, library, account, monkeypatch):
    from app.services.metadata.deezer import deezer_service

    tracks = library["tracks"]
    values = {
        "quiet": (80.0, 0.2, 0.3, 9, "minor"),
        "loud": (128.0, 0.85, 0.8, 0, "major"),
        "third": (126.0, 0.8, 0.75, 7, "major"),
        "theme": (125.0, 0.82, 0.78, 0, "major"),
    }
    for key, (tempo, energy, danceability, musicalKey, mode) in values.items():
        await pool.execute(
            """
            INSERT INTO track_analysis (track_id, file_path, tempo, energy, danceability, musical_key, key_mode, moods,
                                        loudness_version, features_version)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, 0, 1)
            ON CONFLICT (track_id) DO UPDATE SET tempo = EXCLUDED.tempo, energy = EXCLUDED.energy,
                danceability = EXCLUDED.danceability, musical_key = EXCLUDED.musical_key, key_mode = EXCLUDED.key_mode,
                moods = EXCLUDED.moods, features_version = 1
            """,
            tracks[key],
            str(library["paths"][key]),
            tempo,
            energy,
            danceability,
            musicalKey,
            mode,
            music_analysis.moodsFor(tempo, energy, danceability, mode),
        )
    requested = []

    async def related(artistId, limit=20):
        requested.append(artistId)
        return [{"id": 1, "name": "Wtmu Composer"}]

    monkeypatch.setattr(deezer_service, "get_related_artists", related)
    async with musicApi(pool, account, PLAY) as client:
        calm = (await client.get("/music/moods/calm")).json()
        assert [track["id"] for track in calm["tracks"] if track["title"].startswith("Wtmu")] == [tracks["quiet"]]
        party = [track["id"] for track in (await client.get("/music/moods/party")).json()["tracks"]]
        assert {tracks["loud"], tracks["third"], tracks["theme"]} <= set(party)
        assert (await client.get("/music/moods/sleepy")).status_code == 404
        moods = {
            entry["key"]: entry["trackCount"] for entry in (await client.get("/music/auto-playlists")).json()["moods"]
        }
        assert moods["calm"] >= 1 and set(moods) == {"calm", "focus", "workout", "party"}

        radio = (await client.get("/music/radio", params={"trackId": tracks["loud"], "length": 10})).json()
        assert radio["name"] == "Wtmu Loud Radio"
        ids = [track["id"] for track in radio["tracks"]]
        assert ids[0] == tracks["loud"] and len(ids) == len(set(ids))
        ours = [trackId for trackId in ids if trackId in tracks.values()]
        # The energetic related track and the same artist's similar track rank above the calm one.
        assert ours.index(tracks["theme"]) < ours.index(tracks["quiet"]) if tracks["quiet"] in ours else True
        assert requested == [990077001]
        artistRadio = (await client.get("/music/radio", params={"artistId": library["artist"]})).json()
        assert artistRadio["name"] == "Wtmu Artist Radio" and artistRadio["tracks"]
        assert (await client.get("/music/radio")).status_code == 400
        assert (await client.get("/music/radio", params={"trackId": 999999999})).status_code == 404

    async with musicApi(pool, account, PLAY, profileId=account["kidsId"]) as kids:
        radio = (await kids.get("/music/radio", params={"artistId": library["artist"]})).json()
        assert tracks["explicit"] not in [track["id"] for track in radio["tracks"]]


# Soundtracks and folders


async def test_soundtrack_links(pool, library, account):
    added = await music_soundtracks.linkSoundtracks(pool)
    assert added >= 1
    movieId, albumId = library["movie"], library["soundtrackAlbum"]
    async with musicApi(pool, account, ["music.view"]) as viewer:
        albums = (await viewer.get(f"/music/soundtracks/movie/{movieId}")).json()["albums"]
        assert [album["id"] for album in albums] == [albumId]
        titles = (await viewer.get(f"/music/albums/{albumId}/soundtrack-for")).json()["titles"]
        assert titles == [
            {
                "mediaType": "movie",
                "id": movieId,
                "title": "Wtmu Film",
                "year": 2019,
                "posterPath": None,
                "source": "title",
            }
        ]
        refused = await viewer.delete(f"/music/albums/{albumId}/soundtrack-for/movie/{movieId}")
        assert refused.status_code == 403
    # The movie has no age rating, so a kids profile does not see it named as the album's title.
    async with musicApi(pool, account, ["music.view"], profileId=account["kidsId"]) as kids:
        assert (await kids.get(f"/music/albums/{albumId}/soundtrack-for")).json()["titles"] == []
    async with musicApi(pool, account, MANAGE) as admin:
        assert (await admin.delete(f"/music/albums/{albumId}/soundtrack-for/movie/{movieId}")).status_code == 204
        assert (await admin.get(f"/music/soundtracks/movie/{movieId}")).json()["albums"] == []
        await music_soundtracks.linkSoundtracks(pool)
        assert (await admin.get(f"/music/soundtracks/movie/{movieId}")).json()["albums"] == []
        put = await admin.put(
            f"/music/albums/{library['album']}/soundtrack-for", json={"mediaType": "movie", "mediaId": movieId}
        )
        assert put.status_code == 204
        albums = (await admin.get(f"/music/soundtracks/movie/{movieId}")).json()["albums"]
        assert [album["id"] for album in albums] == [library["album"]]
        missing = await admin.put(
            f"/music/albums/{albumId}/soundtrack-for", json={"mediaType": "show", "mediaId": 999999999}
        )
        assert missing.status_code == 404


async def test_folder_view(pool, library, account):
    root = str(library["root"])
    async with musicApi(pool, account, ["music.view"]) as viewer:
        roots = (await viewer.get("/music/folders")).json()["roots"]
        ours = [entry for entry in roots if entry["path"] == root]
        assert ours and ours[0]["trackCount"] == 5
        top = (await viewer.get("/music/folders/browse", params={"path": root})).json()
        assert [(entry["name"], entry["trackCount"]) for entry in top["folders"]] == [
            ("Wtmu Artist", 4),
            ("Wtmu Film OST", 1),
        ]
        assert top["parent"] is None and top["tracks"] == []
        album = (await viewer.get("/music/folders/browse", params={"path": f"{root}/Wtmu Artist/Wtmu Album/"})).json()
        assert [track["title"] for track in album["tracks"]] == ["Wtmu Quiet", "Wtmu Loud", "Wtmu Third"]
        assert album["parent"] == f"{root}/Wtmu Artist" and album["folders"] == []
        outside = await viewer.get("/music/folders/browse", params={"path": f"{root}/../.."})
        assert outside.status_code == 404
    async with musicApi(pool, account, ["music.view"], profileId=account["kidsId"]) as kids:
        explicit = (
            await kids.get("/music/folders/browse", params={"path": f"{root}/Wtmu Artist/Wtmu Explicit"})
        ).json()
        assert explicit["tracks"] == []
        artist = (await kids.get("/music/folders/browse", params={"path": f"{root}/Wtmu Artist"})).json()
        assert [(entry["name"], entry["trackCount"]) for entry in artist["folders"]] == [("Wtmu Album", 3)]
        top = (await kids.get("/music/folders/browse", params={"path": root})).json()
        assert [(entry["name"], entry["trackCount"]) for entry in top["folders"]] == [
            ("Wtmu Artist", 3),
            ("Wtmu Film OST", 1),
        ]


# Party queue


async def test_party_queue_with_approval(pool, library, account, friend):
    from app.services.watch_party import parties

    tracks = library["tracks"]
    async with pool.acquire() as conn:
        party, hostMember = await parties.createParty(
            conn,
            account["id"],
            account["profileId"],
            "Host",
            "track",
            tracks["quiet"],
            "Wtmu Party",
            allowGuests=True,
            guestControl=False,
            quality=None,
            maxGuests=4,
            endWhenHostLeaves=False,
            pinHash=None,
        )
        await parties.joinMember(conn, party, friend["id"], "Friend", None)
        guest, token = await parties.addGuest(conn, party, "Guest", None)
    partyId = party["id"]

    async with musicApi(pool, account, PLAY) as host:
        settings = await host.patch(f"/music/party/{partyId}/queue/settings", json={"approvalRequired": True})
        assert settings.json() == {"approvalRequired": True}
        hostAdd = await host.post(f"/music/party/{partyId}/queue", json={"trackIds": [tracks["loud"]]})
        assert [entry["status"] for entry in hostAdd.json()["added"]] == ["queued"]

    async with guestApi(token) as guestClient:
        found = (await guestClient.get("/music/party/guest/search", params={"q": "wtmu third"})).json()["tracks"]
        assert [track["id"] for track in found] == [tracks["third"]]
        assert set(found[0]) == {
            "id",
            "title",
            "artistName",
            "albumTitle",
            "albumId",
            "coverUrl",
            "durationSeconds",
            "explicit",
        }
        added = await guestClient.post("/music/party/guest/queue", json={"trackIds": [tracks["third"]]})
        assert added.status_code == 201
        entry = added.json()["added"][0]
        assert entry["status"] == "pending" and entry["addedBy"] == "Guest"
        view = (await guestClient.get("/music/party/guest/queue")).json()
        assert [item["id"] for item in view["pending"]] == [entry["id"]] and view["pendingCount"] == 1
        tooMany = await guestClient.post("/music/party/guest/queue", json={"trackIds": list(range(1, 12))})
        assert tooMany.status_code == 422

    async with guestApi("not-a-token") as stranger:
        assert (await stranger.get("/music/party/guest/queue")).status_code == 401

    async with musicApi(pool, friend, PLAY) as member:
        memberView = (await member.get(f"/music/party/{partyId}/queue")).json()
        assert memberView["isHost"] is False and memberView["pending"] == [] and memberView["pendingCount"] == 1
        assert (await member.post(f"/music/party/{partyId}/queue/{entry['id']}/approve")).status_code == 403
        assert (await member.delete(f"/music/party/{partyId}/queue/{entry['id']}")).status_code == 403

    async with musicApi(pool, account, PLAY) as host:
        hostView = (await host.get(f"/music/party/{partyId}/queue")).json()
        assert hostView["isHost"] and [item["id"] for item in hostView["pending"]] == [entry["id"]]
        approved = await host.post(f"/music/party/{partyId}/queue/{entry['id']}/approve")
        assert approved.json() == {"id": entry["id"], "status": "queued"}
        assert (await host.post(f"/music/party/{partyId}/queue/{entry['id']}/approve")).status_code == 409
        queue = (await host.get(f"/music/party/{partyId}/queue")).json()["queue"]
        assert [item["track"]["id"] for item in queue] == [tracks["loud"], tracks["third"]]
        reorder = await host.put(
            f"/music/party/{partyId}/queue/order", json={"itemIds": [queue[1]["id"], queue[0]["id"]]}
        )
        assert reorder.status_code == 204

        playing = (await host.post(f"/music/party/{partyId}/queue/next")).json()["nowPlaying"]
        assert playing["track"]["id"] == tracks["third"] and playing["status"] == "playing"
        stored = await pool.fetchrow("SELECT media_id, title FROM watch_parties WHERE id = $1", partyId)
        assert stored["media_id"] == tracks["third"] and stored["title"].startswith("Wtmu Third")
        playing = (await host.post(f"/music/party/{partyId}/queue/next")).json()["nowPlaying"]
        assert playing["track"]["id"] == tracks["loud"]
        assert (await host.post(f"/music/party/{partyId}/queue/next")).json() == {"nowPlaying": None}
        statuses = await pool.fetch("SELECT status FROM party_queue_items WHERE party_id = $1 ORDER BY id", partyId)
        assert [row["status"] for row in statuses] == ["played", "played"]


async def test_party_queue_only_for_music(pool, library, account):
    from app.services.watch_party import parties

    async with pool.acquire() as conn:
        party, _ = await parties.createParty(
            conn,
            account["id"],
            account["profileId"],
            "Host",
            "movie",
            library["movie"],
            "Wtmu Movie Party",
            allowGuests=False,
            guestControl=False,
            quality=None,
            maxGuests=0,
            endWhenHostLeaves=False,
            pinHash=None,
        )
    async with musicApi(pool, account, PLAY) as host:
        assert (await host.get(f"/music/party/{party['id']}/queue")).status_code == 409
        added = await host.post(f"/music/party/{party['id']}/queue", json={"trackIds": [library["tracks"]["quiet"]]})
        assert added.status_code == 409
