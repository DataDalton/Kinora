"""
Records the answers the Android TV app reads into its test fixtures, and checks their shape.

Every answer comes from the real endpoints with real sign-ins. A TV signs in through the device
link flow approved from a phone, the account has three profiles, a small Watch library, a
collection, a request, and an episode whose file is generated with ffmpeg and carries text, ASS
and PGS subtitles, a font, chapters, markers and seek thumbnails. Rows are inserted with fixed
ids from a reserved range, so a new recording only changes the values that differ per run:
tokens, codes, play session ids, file ids, font versions, stream tokens, the coming soon
weekday, and the times of sign-in and request rows.

The JSON goes to the folder named by KINORA_ANDROID_FIXTURES, by default the Android core test
resources of this repository. Without that folder, as inside the backend container where only
backend/ is mounted, nothing is written and the shapes are still checked. To record from the
container, point KINORA_ANDROID_FIXTURES at a folder in it and copy that folder out with
docker cp.
"""

import json
import os
import shutil
from datetime import date, datetime, time, timedelta

import httpx
import pytest

from app.core import device_links as links
from app.core import lan_tls
from app.core.cache import getCacheClient
from app.core.security import get_password_hash
from app.services import media_extras, media_files, profiles
from app.services.media_analysis import store as analysisStore
from app.services.media_analysis import thumbnails as analysisThumbnails
from app.services.watch import rows as watchRows
from tests.integration.api.subtitleMedia import pgsDisplaySets, run, srtText
from tests.integration.api.watchSupport import ACTION, DRAMA, ROCK, setProgress
from tests.integration.conftest import BACKEND_ROOT

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")

FIXTURES_DIR = os.environ.get("KINORA_ANDROID_FIXTURES") or os.path.join(
    os.path.dirname(BACKEND_ROOT), "android", "core", "src", "test", "resources", "fixtures"
)

PASSWORD = "android fixture password"
ORIGIN = "http://kinora.test"
TV_AGENT = "okhttp/5.5.1"
PHONE_AGENT = "Mozilla/5.0 (Linux; Android 16; Pixel 9) AppleWebKit/537.36 Chrome/142.0 Mobile Safari/537.36"
TV_NAME = "NVIDIA SHIELD Android TV"
OTHER_PIN = "1234"
FONT_BYTES = b"font bytes the fixture only lists"
CREATED = datetime(2026, 12, 1, 18, 22, 41)

# Fixed ids far above what the sequences of the session database reach.
BASE = 9_100_000
IDS = {
    "user": BASE + 7,
    "profile": BASE + 10,
    "other": BASE + 11,
    "kid": BASE + 12,
    "movieNew": BASE + 40,
    "movieOld": BASE + 41,
    "show": BASE + 77,
    "episodes": [BASE + 901, BASE + 902, BASE + 903, BASE + 904],
    "special": BASE + 950,
    "anime": BASE + 31,
    "animeEpisode": BASE + 3001,
    "artist": BASE + 21,
    "album": BASE + 12,
    "tracks": [BASE + 501, BASE + 502],
    "collection": BASE + 5,
    "seasonal": BASE + 6,
    "sessionFile": BASE + 800,
    "files": [BASE + 801, BASE + 802, BASE + 803, BASE + 804],
    # A second version of the newer movie and of the episode with a file.
    "movieVersion": BASE + 805,
    "episodeVersion": BASE + 806,
}

# What the TV app reports, in the shape PlaybackApi sends.
TV_CAPABILITIES = {
    "videoCodecs": ["h264", "hevc", "vp9", "av1"],
    "audioCodecs": ["aac", "mp3", "opus", "flac", "ac3", "eac3"],
    "containers": ["mp4", "mkv", "webm", "ts"],
    "nativeHls": True,
    "mse": False,
    "hdr": {"hdr10": False, "hlg": False, "dolbyVision": False},
    "hdrDecode": {"hdr10": True, "hlg": True, "dolbyVision": False},
    "maxHeight": 2160,
    "maxAudioChannels": 6,
    "flacStreams": True,
}


def writeFixture(name: str, data) -> None:
    """Write one answer as name.json when the fixtures folder exists, two space indents, keys in server order."""
    if not os.path.isdir(FIXTURES_DIR):
        return
    with open(os.path.join(FIXTURES_DIR, f"{name}.json"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def record(name: str, response: httpx.Response, status: int = 200):
    assert response.status_code == status, f"{name}: {response.status_code} {response.text}"
    data = response.json()
    writeFixture(name, data)
    return data


def ours(cards):
    """The cards of the recorded library. Other modules may leave rows in the shared session database."""
    return [card for card in cards if str(card.get("title", "")).startswith("Wtst")]


def keysOf(data) -> set:
    return set(data)


CARD_KEYS = {
    "mediaType",
    "id",
    "title",
    "subtitle",
    "year",
    "posterPath",
    "backdropPath",
    "stillPath",
    "frameUrl",
    "progress",
    "playable",
    "badge",
}
PROFILE_KEYS = {
    "id",
    "name",
    "avatar",
    "color",
    "hasPin",
    "isKids",
    "maxAge",
    "dailyMinutes",
    "bedtimeStart",
    "bedtimeEnd",
    "autoplayNext",
    "autoSkipIntro",
    "autoSkipCredits",
    "stillWatchingAfter",
    "hdrMode",
    "toneMapping",
    "maxQuality",
    "remoteMaxQuality",
    "startInWatchMode",
    "ambientMode",
    "spoilerFree",
    "cinemaTrailers",
    "audioLanguage",
    "subtitleLanguage",
    "subtitleStyle",
    "playerSettings",
    "eqPresets",
    "isDefault",
    "active",
    "createdAt",
    "updatedAt",
}


def clientFor(userAgent: str, address: str) -> httpx.AsyncClient:
    from app.main import app

    transport = httpx.ASGITransport(app=app, client=(address, 50000))
    return httpx.AsyncClient(transport=transport, base_url=f"{ORIGIN}/api/v1", headers={"User-Agent": userAgent})


def bearer(tokens: dict) -> dict:
    token = tokens.get("access_token") or tokens.get("accessToken")
    return {"Authorization": f"Bearer {token}"}


async def clearPollSlot(deviceCode: str) -> None:
    client = await getCacheClient()
    await client.delete(links.pollCodeKey(links.hashDeviceCode(deviceCode)))


async def login(client: httpx.AsyncClient) -> dict:
    response = await client.post("/auth/login", data={"username": "watch-viewer", "password": PASSWORD})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    """
    An episode file with an embedded SubRip, ASS and PGS track, a font attachment and three
    chapters, with a SubRip sidecar beside it.
    """
    root = tmp_path_factory.mktemp("android-fixture-media")
    work = root / "work"
    work.mkdir()
    (work / "a.srt").write_text(srtText([(1.0, 3.0), (5.0, 7.0)]), encoding="utf-8")
    run("-i", str(work / "a.srt"), str(work / "a.ass"))
    (work / "a.sup").write_bytes(pgsDisplaySets([(1.0, 3.0)]))
    (work / "Body.ttf").write_bytes(FONT_BYTES)
    (work / "chapters.txt").write_text(
        ";FFMETADATA1\n"
        "[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=20000\ntitle=Opening\n"
        "[CHAPTER]\nTIMEBASE=1/1000\nSTART=20000\nEND=50000\ntitle=Part one\n"
        "[CHAPTER]\nTIMEBASE=1/1000\nSTART=50000\nEND=60000\ntitle=Credits\n",
        encoding="utf-8",
    )
    season = root / "Wtst Show One" / "Season 1"
    season.mkdir(parents=True)
    path = season / "Wtst Show One S01E02.mkv"
    run(
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=320x240:rate=24",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=48000",
        "-i",
        str(work / "a.srt"),
        "-i",
        str(work / "a.ass"),
        "-i",
        str(work / "a.sup"),
        "-i",
        str(work / "chapters.txt"),
        "-t",
        "60",
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-map",
        "2:s",
        "-map",
        "3:s",
        "-map",
        "4:s",
        "-map_chapters",
        "5",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-g",
        "48",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-ac",
        "2",
        "-c:s:0",
        "srt",
        "-c:s:1",
        "ass",
        "-c:s:2",
        "copy",
        "-metadata:s:a:0",
        "language=eng",
        "-metadata:s:s:0",
        "language=eng",
        "-metadata:s:s:1",
        "language=jpn",
        "-metadata:s:s:1",
        "title=Signs",
        "-disposition:s:1",
        "forced",
        "-metadata:s:s:2",
        "language=eng",
        "-disposition:s:2",
        "hearing_impaired",
        "-attach",
        str(work / "Body.ttf"),
        "-metadata:s:t:0",
        "mimetype=application/x-truetype-font",
        str(path),
    )
    shutil.copyfile(work / "a.srt", season / "Wtst Show One S01E02.en.srt")
    # Version files hold placeholder bytes. Their stored probes describe them.
    episodeVersion = season / "Wtst Show One S01E02 - v2.mkv"
    episodeVersion.write_bytes(b"\0" * 4096)
    movieFolder = root / "Wtst Alpha Action (1995)"
    movieFolder.mkdir()
    movie = movieFolder / "Wtst Alpha Action (1995).mkv"
    movieVersion = movieFolder / "Wtst Alpha Action (1995) - Extended.mkv"
    movie.write_bytes(b"\0" * 8192)
    movieVersion.write_bytes(b"\0" * 16384)
    # Extras, a trailer and a featurette of the movie, a deleted scene of season 1 and a featurette
    # about the second episode in a group of the show.
    extras = [
        movieFolder / "Wtst Alpha Action (1995)-trailer.mkv",
        movieFolder / "Featurettes" / "Making of.mkv",
        season / "Wtst Show One S01E02-deleted.mkv",
        root / "Wtst Show One" / "Featurettes" / "Wtst Recon" / "Inside Wtst Episode 2.mkv",
    ]
    for extra in extras:
        extra.parent.mkdir(parents=True, exist_ok=True)
        extra.write_bytes(b"\0" * 1024)
    yield {
        "episode": str(path),
        "episodeVersion": str(episodeVersion),
        "movie": str(movie),
        "movieVersion": str(movieVersion),
    }
    shutil.rmtree(root, ignore_errors=True)


async def insert(pool, table: str, **values) -> None:
    columns = list(values)
    placeholders = ", ".join(f"${i + 1}" for i in range(len(columns)))
    await pool.execute(f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})", *values.values())


# Stored probes of the placeholder version files: picture size, video codec and HDR type by file name.
VERSION_PROBES = {
    "Wtst Alpha Action (1995).mkv": (1280, 720, "h264", None),
    "Wtst Alpha Action (1995) - Extended.mkv": (1920, 1080, "h264", None),
    "Wtst Show One S01E02 - v2.mkv": (160, 120, "h264", None),
}


async def placeholderVersion(pool, fileId: int, path: str, ownerType: str, ownerId: int) -> None:
    """Insert or replace the current stored probe of a placeholder version file."""
    width, height, codec, hdrType = VERSION_PROBES[os.path.basename(path)]
    streams = [
        {"type": "video", "index": 0, "codec": codec, "width": width, "height": height, "pixFmt": "yuv420p"},
        {"type": "audio", "index": 1, "codec": "aac", "channels": 2, "language": "en", "default": True},
    ]
    await pool.execute("DELETE FROM media_files WHERE id = $1", fileId)
    await insert(
        pool,
        "media_files",
        id=fileId,
        media_type=ownerType,
        media_id=ownerId,
        file_path=path,
        file_name=os.path.basename(path),
        file_size=os.path.getsize(path),
        container="MKV",
        resolution=f"{width}x{height}",
        codec=codec.upper(),
        hdr_type=hdrType,
        audio_codec="AAC",
        audio_channels="stereo",
        duration_seconds=6060.0,
        streams=json.dumps(streams),
        chapters="[]",
        probe_version=media_files.PROBE_VERSION,
    )


@pytest.fixture(scope="module")
async def world(pool, media):
    """The account, its profiles and the Watch library, all with fixed ids, removed at the end."""
    today = date.today()
    common = {"status": "downloaded", "monitored": True}
    await insert(
        pool,
        "users",
        id=IDS["user"],
        username="watch-viewer",
        hashed_password=get_password_hash(PASSWORD),
        is_active=True,
        created_at=CREATED,
        updated_at=CREATED,
    )
    await pool.execute(
        "INSERT INTO user_groups (user_id, group_id) SELECT $1, id FROM permission_groups WHERE name = 'requester'",
        IDS["user"],
    )
    await insert(
        pool, "viewer_profiles", id=IDS["profile"], user_id=IDS["user"], name="watch-viewer", created_at=CREATED
    )
    await insert(
        pool,
        "viewer_profiles",
        id=IDS["other"],
        user_id=IDS["user"],
        name="Other",
        avatar="rocket",
        color="#22c55e",
        pin_hash=await profiles.hashPin(OTHER_PIN),
        bedtime_start=time(21, 0),
        bedtime_end=time(6, 30),
        auto_skip_intro=True,
        hdr_mode="preferHdr",
        tone_mapping="bt.2390",
        max_quality="2160",
        remote_max_quality="1080",
        start_in_watch_mode=True,
        audio_language="eng",
        subtitle_language="eng",
        subtitle_style=json.dumps({"size": "large", "color": "#ffff00", "background": "box", "position": "raised"}),
        created_at=CREATED + timedelta(seconds=1),
    )
    await insert(
        pool,
        "viewer_profiles",
        id=IDS["kid"],
        user_id=IDS["user"],
        name="Kid",
        avatar="cat",
        color="#f59e0b",
        is_kids=True,
        max_age=12,
        daily_minutes=90,
        created_at=CREATED + timedelta(seconds=2),
    )
    await pool.execute(
        "UPDATE viewer_profiles SET updated_at = created_at WHERE user_id = $1",
        IDS["user"],
    )

    await insert(
        pool,
        "movies",
        id=IDS["movieNew"],
        title="Wtst Alpha Action",
        file_path=media["movie"],
        overview="A heist at Christmas.",
        genres=[ACTION],
        keywords=["christmas", "heist"],
        studios=["Wtst Studio"],
        directors=[{"id": 1, "name": "Wtst Director"}],
        top_cast=[{"id": 2, "name": "Wtst Actor", "character": "Hero", "profilePath": "/actor.jpg"}],
        trailer_key="wtstTrailer",
        certifications={"US": "PG"},
        release_date=datetime(1995, 5, 1),
        has_file=True,
        runtime=101,
        rating=8.1,
        poster_path="/new.jpg",
        backdrop_path="/newb.jpg",
        **common,
    )
    await insert(
        pool,
        "movies",
        id=IDS["movieOld"],
        title="Wtst Beta Action",
        overview="An older heist.",
        genres=[ACTION],
        certifications={"US": "PG"},
        release_date=datetime(1990, 5, 1),
        has_file=True,
        runtime=96,
        rating=6.0,
        poster_path="/old.jpg",
        backdrop_path="/oldb.jpg",
        **common,
    )
    await insert(
        pool,
        "shows",
        id=IDS["show"],
        title="Wtst Show One",
        overview="A drama.",
        genres=[DRAMA],
        certifications={"US": "TV-PG"},
        first_air_date=datetime(2020, 1, 1),
        episode_run_time=[45],
        rating=7.5,
        poster_path="/show.jpg",
        backdrop_path="/showb.jpg",
        **common,
    )
    for number, episodeId in enumerate(IDS["episodes"], 1):
        upcoming = number == 4
        await insert(
            pool,
            "episodes",
            id=episodeId,
            show_id=IDS["show"],
            season_number=1,
            episode_number=number,
            title=f"Wtst Episode {number}",
            overview="The second one." if number == 2 else None,
            has_file=not upcoming,
            monitored=True,
            air_date=today + timedelta(days=2) if upcoming else date(2020, 1, 1) + timedelta(days=7 * (number - 1)),
            still_path=f"/still{number}.jpg",
            runtime=45,
            file_path=media["episode"] if number == 2 else None,
        )
    await insert(
        pool,
        "episodes",
        id=IDS["special"],
        show_id=IDS["show"],
        season_number=0,
        episode_number=1,
        has_file=False,
        monitored=False,
    )
    await insert(
        pool,
        "anime",
        id=IDS["anime"],
        title="Wtst Anime",
        genres=[{"name": ACTION}],
        certifications={"US": "TV-PG"},
        is_adult=False,
        season_year=2015,
        duration=24,
        has_file=True,
        poster_path="https://s4.anilist.co/file/anime.jpg",
        **common,
    )
    await insert(
        pool,
        "anime_episodes",
        id=IDS["animeEpisode"],
        anime_id=IDS["anime"],
        episode_number=1,
        has_file=True,
        monitored=True,
    )
    await insert(pool, "artists", id=IDS["artist"], name="Wtst Artist", monitored=True, has_files=True)
    await insert(
        pool,
        "albums",
        id=IDS["album"],
        title="Wtst Album Clean",
        genres=[{"name": ROCK}],
        artist_id=IDS["artist"],
        artist_name="Wtst Artist",
        release_date=datetime(2018, 1, 1),
        cover_xl="https://cdn.example/clean.jpg",
        has_file=True,
        duration=600,
        **common,
    )
    for number, trackId in enumerate(IDS["tracks"], 1):
        await insert(
            pool,
            "tracks",
            id=trackId,
            title=f"Wtst Track {number}",
            album_id=IDS["album"],
            artist_name="Wtst Artist",
            track_position=number,
            disk_number=1,
            duration=300,
            has_file=True,
        )
    fileRows = [
        ("movie", IDS["movieNew"], "/wtst-android/new.mkv", 1),
        ("movie", IDS["movieOld"], "/wtst-android/old.mkv", 40),
        ("anime", IDS["anime"], "/wtst-android/anime-e1.mkv", 3),
        ("album", IDS["album"], "/wtst-android/track1.flac", 4),
    ]
    for fileId, (mediaType, mediaId, path, days) in zip(IDS["files"], fileRows):
        await insert(
            pool,
            "media_files",
            id=fileId,
            media_type=mediaType,
            media_id=mediaId,
            file_path=path,
            file_name=path.rsplit("/", 1)[-1],
            created_at=datetime.now() - timedelta(days=days),
        )
    # The episode's file row exists before the first session, so the probe keeps this id.
    await insert(
        pool,
        "media_files",
        id=IDS["sessionFile"],
        media_type="show",
        media_id=IDS["show"],
        file_path=media["episode"],
        file_name=os.path.basename(media["episode"]),
    )
    # Probed now so the show's detail lists the episode's versions.
    await media_files.probeAndStore(pool, "show", IDS["show"], media["episode"], False)
    await pool.execute(
        "UPDATE media_files SET file_path = $2, file_name = $3 WHERE id = $1",
        IDS["files"][0],
        media["movie"],
        os.path.basename(media["movie"]),
    )
    for fileId, path, ownerType, ownerId in (
        (IDS["files"][0], media["movie"], "movie", IDS["movieNew"]),
        (IDS["movieVersion"], media["movieVersion"], "movie", IDS["movieNew"]),
        (IDS["episodeVersion"], media["episodeVersion"], "show", IDS["show"]),
    ):
        await placeholderVersion(pool, fileId, path, ownerType, ownerId)
    await insert(pool, "collections", id=IDS["collection"], name="Wtst Pinned", kind="manual")
    await insert(
        pool,
        "collection_items",
        collection_id=IDS["collection"],
        media_type="movie",
        media_id=IDS["movieNew"],
        sort_order=1,
    )
    await insert(
        pool,
        "collection_items",
        collection_id=IDS["collection"],
        media_type="movie",
        media_id=IDS["movieOld"],
        sort_order=2,
    )
    await insert(
        pool,
        "collections",
        id=IDS["seasonal"],
        name="Wtst Holidays",
        description="Seasonal picks",
        kind="seasonal",
        sort="rating",
        # The window spans the whole year, so the collection lists on any day the recording runs.
        seasonal_start="01-01",
        seasonal_end="12-31",
        rules={"match": "all", "conditions": [{"field": "genre", "op": "includes", "value": [ACTION]}]},
    )
    # Rule collections list the items a refresh stored for them.
    for order, movieId in enumerate((IDS["movieNew"], IDS["movieOld"]), 1):
        await insert(
            pool,
            "collection_items",
            collection_id=IDS["seasonal"],
            media_type="movie",
            media_id=movieId,
            sort_order=order,
        )
    await pool.execute(
        "INSERT INTO profile_pinned_collections (profile_id, collection_id, position) VALUES ($1, $2, 0)",
        IDS["profile"],
        IDS["collection"],
    )
    async with pool.acquire() as conn:
        await media_extras.indexOwner(conn, "movie", IDS["movieNew"])
        await media_extras.indexOwner(conn, "show", IDS["show"])
    await setProgress(pool, IDS["profile"], "movie", IDS["movieNew"], 600, 6000)
    await setProgress(pool, IDS["profile"], "episode", IDS["episodes"][0], 2700, 2700, watched=True, days=1)
    profiles.clearRatingTable()
    watchRows.clearLibraryGenreCache()
    yield IDS
    await pool.execute("DELETE FROM media_requests WHERE user_id = $1", IDS["user"])
    await pool.execute("DELETE FROM users WHERE id = $1", IDS["user"])
    await pool.execute("DELETE FROM collections WHERE id = ANY($1::int[])", [IDS["collection"], IDS["seasonal"]])
    await pool.execute(
        "DELETE FROM media_files WHERE id = ANY($1::int[])",
        [*IDS["files"], IDS["sessionFile"], IDS["movieVersion"], IDS["episodeVersion"]],
    )
    await pool.execute("DELETE FROM show_preferences WHERE profile_id = $1", IDS["profile"])
    await pool.execute("DELETE FROM tracks WHERE album_id = $1", IDS["album"])
    await pool.execute("DELETE FROM albums WHERE id = $1", IDS["album"])
    await pool.execute("DELETE FROM artists WHERE id = $1", IDS["artist"])
    await pool.execute("DELETE FROM anime_episodes WHERE anime_id = $1", IDS["anime"])
    await pool.execute("DELETE FROM anime WHERE id = $1", IDS["anime"])
    await pool.execute("DELETE FROM episodes WHERE show_id = $1", IDS["show"])
    await pool.execute("DELETE FROM shows WHERE id = $1", IDS["show"])
    await pool.execute("DELETE FROM movies WHERE id = ANY($1::int[])", [IDS["movieNew"], IDS["movieOld"]])
    client = await getCacheClient()
    if client is not None:
        for pattern in (f"*profile-pin:{IDS['user']}:*", f"profile:watchtime:{IDS['kid']}:*"):
            async for key in client.scan_iter(pattern):
                await client.delete(key)
    profiles.clearRatingTable()
    watchRows.clearLibraryGenreCache()


@pytest.fixture
async def tv(world):
    async with clientFor(TV_AGENT, "10.77.0.2") as client:
        yield client


@pytest.fixture
async def phone(world):
    async with clientFor(PHONE_AGENT, "10.77.0.3") as client:
        yield client


@pytest.fixture
async def requestedTitle(pool, world):
    """The library's own movie carries the provider id the search returns, and one other title has a pending request."""
    await pool.execute("UPDATE movies SET tmdb_id = 880001 WHERE id = $1", IDS["movieNew"])
    await insert(
        pool,
        "media_requests",
        user_id=IDS["user"],
        media_type="movie",
        external_id=880002,
        title="Wtst Requested",
        poster_path="/r.jpg",
        year=2001,
        status="pending",
    )
    yield
    await pool.execute("DELETE FROM media_requests WHERE user_id = $1", IDS["user"])
    await pool.execute("UPDATE movies SET tmdb_id = NULL WHERE id = $1", IDS["movieNew"])


FIXTURE_ROOT_PEM = (
    "-----BEGIN CERTIFICATE-----\n"
    "MIIBPzCB56ADAgECAgEBMAoGCCqGSM49BAMCMB4xHDAaBgNVBAMME0tpbm9yYSBG\n"
    "aXh0dXJlIFJvb3QwHhcNMjYwMTAxMDAwMDAwWhcNMzUxMjMwMDAwMDAwWjAeMRww\n"
    "GgYDVQQDDBNLaW5vcmEgRml4dHVyZSBSb290MFkwEwYHKoZIzj0CAQYIKoZIzj0D\n"
    "AQcDQgAEpdInkjblROaaC7ynTB9A01/zLYbkTrPDSiIdPSGTvLAdBWdZOSZoqEo9\n"
    "RsmorfwG2vFq5CpYjBlSil7G1Uh0OaMWMBQwEgYDVR0TAQH/BAgwBgEB/wIBATAK\n"
    "BggqhkjOPQQDAgNHADBEAiBEIR2vTd3Cgx2VO7EdtPEBPjLJKJYU7Yh3jQgbQw4Y\n"
    "bAIgDPVOGgrFmpPXP33iHYRj7DrSd38vhoLsJ5GEDpNTpMQ=\n"
    "-----END CERTIFICATE-----\n"
)


@pytest.fixture
def fixtureRoot(monkeypatch):
    """A fixed root certificate standing in for Caddy's, so the recorded answers stay the same between runs."""
    root = lan_tls.parseRootCertificate(FIXTURE_ROOT_PEM)

    async def current(now=None):
        return root

    monkeypatch.setattr(lan_tls, "rootCertificate", current)
    return root


async def test_sign_in_answers(tv, phone, world, fixtureRoot):
    status = record("registration_status", await tv.get("/auth/registration-status"))
    assert keysOf(status) == {"enabled"}

    started = record("device_start", await tv.post("/auth/device/start", json={"deviceName": TV_NAME}))
    assert keysOf(started) == {
        "deviceCode",
        "userCode",
        "deviceName",
        "verificationUrl",
        "verificationUrlComplete",
        "qrCode",
        "expiresIn",
        "interval",
    }
    assert started["deviceName"] == TV_NAME and started["qrCode"].startswith("data:image/png;base64,")
    deviceCode = started["deviceCode"]

    await clearPollSlot(deviceCode)
    pending = record("device_poll_pending", await tv.post("/auth/device/poll", json={"deviceCode": deviceCode}))
    assert pending == {
        "status": "pending",
        "interval": links.POLL_INTERVAL_SECONDS,
        "accessToken": None,
        "refreshToken": None,
        "serverId": None,
        "localAddresses": None,
        "publicAddress": None,
        "rootCertificate": None,
        "rootCertificateSha256": None,
    }
    slow = record("device_poll_slow_down", await tv.post("/auth/device/poll", json={"deviceCode": deviceCode}))
    assert slow["status"] == "slow_down"

    phoneTokens = await login(phone)
    approved = await phone.post(f"/auth/device/{started['userCode']}/approve", headers=bearer(phoneTokens))
    assert approved.status_code == 200, approved.text
    await clearPollSlot(deviceCode)
    picked = record("device_poll_approved", await tv.post("/auth/device/poll", json={"deviceCode": deviceCode}))
    assert picked["status"] == "approved" and picked["accessToken"] and picked["refreshToken"]
    assert picked["rootCertificate"] == fixtureRoot.pem and picked["rootCertificateSha256"] == fixtureRoot.sha256
    await clearPollSlot(deviceCode)
    expired = record("device_poll_expired", await tv.post("/auth/device/poll", json={"deviceCode": deviceCode}))
    assert expired["status"] == "expired" and expired["accessToken"] is None

    me = record("auth_me", await tv.get("/auth/me", headers=bearer(picked)))
    assert me["id"] == IDS["user"] and me["username"] == "watch-viewer" and me["canRequestMedia"] is True

    refreshed = record("auth_refresh", await tv.post("/auth/refresh", json={"refresh_token": picked["refreshToken"]}))
    assert keysOf(refreshed) == {"access_token", "refresh_token", "token_type"}
    refused = record(
        "auth_refresh_refused", await tv.post("/auth/refresh", json={"refresh_token": "not-a-token"}), status=401
    )
    assert keysOf(refused) == {"detail"}


async def test_profile_answers(tv, world):
    tokens = await login(tv)
    headers = bearer(tokens)
    listed = record("profiles", await tv.get("/profiles", headers=headers))
    assert [profile["id"] for profile in listed] == [IDS["profile"], IDS["other"], IDS["kid"]]
    assert all(keysOf(profile) == PROFILE_KEYS for profile in listed)
    assert listed[1]["hasPin"] is True and listed[1]["bedtimeStart"] == "21:00"

    client = await getCacheClient()
    await client.set(profiles.watchTimeKey(IDS["profile"], date.today().isoformat()), 42 * 60 + 5)
    await client.set(profiles.watchTimeKey(IDS["kid"], date.today().isoformat()), 95 * 60)

    active = record("profiles_active", await tv.get("/profiles/active", headers=headers))
    assert keysOf(active) == PROFILE_KEYS | {"chosen", "profileCount", "minutesWatchedToday", "blockedReason"}
    assert active["id"] == IDS["profile"] and active["chosen"] is False and active["profileCount"] == 3
    assert active["minutesWatchedToday"] == 42

    url = f"/profiles/{IDS['other']}/select"
    wrong = record("profile_wrong_pin", await tv.post(url, json={"pin": "0000"}, headers=headers), status=403)
    assert keysOf(wrong) == {"detail"}
    selected = record("profiles_select", await tv.post(url, json={"pin": OTHER_PIN}, headers=headers))
    assert selected["id"] == IDS["other"] and selected["active"] is True and keysOf(selected) == PROFILE_KEYS

    kids = await tv.post(f"/profiles/{IDS['kid']}/select", json={}, headers=headers)
    assert kids.status_code == 200, kids.text
    kidsActive = record("profiles_active_kids", await tv.get("/profiles/active", headers=headers))
    assert kidsActive["isKids"] is True and kidsActive["chosen"] is True
    assert kidsActive["blockedReason"] == "Kid has used up today's watch time. It resets at midnight."


async def test_watch_answers(tv, world, requestedTitle, monkeypatch):
    from app.services.metadata.anilist import anilist_service
    from app.services.metadata.deezer import deezer_service
    from app.services.metadata.tmdb import tmdb_service

    async def searchMovie(query, year=None):
        return [
            {"id": 880001, "title": "Wtst Alpha Action", "release_date": "1995-05-01"},
            {"id": 880002, "title": "Wtst Requested", "release_date": "2001-01-01", "poster_path": "/r.jpg"},
            {"id": 880003, "title": "Wtst Brand New", "release_date": "2024-02-02", "overview": "New one"},
        ]

    async def searchTv(query, year=None):
        return [{"id": 880004, "name": "Wtst Series", "first_air_date": "2019-04-04", "poster_path": "/s.jpg"}]

    async def searchAnime(query, year=None):
        return []

    async def searchAlbum(query, limit=25):
        return [{"id": 770001, "title": "Wtst Record", "artist": {"name": "Wtst Band"}, "release_date": "2019-03-03"}]

    monkeypatch.setattr(tmdb_service, "search_movie", searchMovie)
    monkeypatch.setattr(tmdb_service, "search_tv", searchTv)
    monkeypatch.setattr(anilist_service, "search_anime", searchAnime)
    monkeypatch.setattr(deezer_service, "search_album", searchAlbum)

    tokens = await login(tv)
    headers = bearer(tokens)

    home = (await tv.get("/watch/home", headers=headers)).json()
    rows = []
    for row in home["rows"]:
        cards = ours(row["items"])
        if cards:
            rows.append({**row, "items": cards})
    writeFixture("watch_home", {**home, "rows": rows})
    ids = [row["id"] for row in rows]
    assert ids[:2] == ["continue", "nextup"] and f"collection:{IDS['collection']}" in ids
    assert all(keysOf(card) - {"show"} == CARD_KEYS for row in rows for card in row["items"])
    nextUp = rows[1]["items"][0]
    assert nextUp["id"] == IDS["episodes"][1] and nextUp["show"]["id"] == IDS["show"]

    page = record(
        "watch_row_genre",
        await tv.get(f"/watch/rows/genre:{ACTION}", params={"offset": 0, "limit": 2}, headers=headers),
    )
    assert keysOf(page) == {"items", "more"} and len(page["items"]) == 2 and page["more"] is True

    movie = record("watch_item_movie", await tv.get(f"/watch/item/movie/{IDS['movieNew']}", headers=headers))
    assert movie["progress"] == {"position": 600.0, "duration": 6000.0, "watched": False}
    assert {"id": IDS["collection"], "name": "Wtst Pinned"} in movie["collections"]
    assert movie["topCast"][0]["character"] == "Hero" and movie["trailerKey"] == "wtstTrailer"
    assert [entry["fileId"] for entry in movie["versions"]] == [IDS["files"][0], IDS["movieVersion"]]
    assert movie["versions"][1]["edition"] == "Extended" and movie["versions"][0]["recorded"] is True
    assert [(extra["kind"], extra["title"]) for extra in movie["extras"]] == [
        ("trailer", "Wtst Alpha Action (1995)"),
        ("featurette", "Making of"),
    ]
    assert movie["trailerExtraId"] == movie["extras"][0]["id"]
    versions = record(
        "playback_versions",
        await tv.post(
            "/playback/versions",
            json={"mediaType": "movie", "mediaId": IDS["movieNew"], "capabilities": TV_CAPABILITIES},
            headers=headers,
        ),
    )
    assert versions["defaultFileId"] == IDS["movieVersion"] and versions["rememberedFileId"] is None
    choice = record(
        "playback_version_choice",
        await tv.put(
            f"/playback/versions/movie/{IDS['movieNew']}/choice", json={"fileId": IDS["files"][0]}, headers=headers
        ),
    )
    assert choice["rememberedFileId"] == IDS["files"][0] and choice["remembered"]["resolution"] == "720p"
    forgotten = await tv.put(
        f"/playback/versions/movie/{IDS['movieNew']}/choice", json={"fileId": None}, headers=headers
    )
    assert forgotten.json()["remembered"] is None
    show = record("watch_item_show", await tv.get(f"/watch/item/show/{IDS['show']}", headers=headers))
    assert [season["seasonNumber"] for season in show["seasons"]] == [1, 0]
    assert show["next"]["id"] == IDS["episodes"][1]
    withFile = next(episode for episode in show["seasons"][0]["episodes"] if episode["id"] == IDS["episodes"][1])
    assert [entry["fileId"] for entry in withFile["versions"]] == [IDS["sessionFile"], IDS["episodeVersion"]]
    assert show["versions"] == []
    assert [(extra["title"], extra["group"], extra["seasonNumber"]) for extra in show["extras"]] == [
        ("Inside Wtst Episode 2", "Wtst Recon", None),
        ("Wtst Show One S01E02", None, 1),
    ]
    assert [extra["title"] for extra in show["seasons"][0]["extras"]] == ["Wtst Show One S01E02"]
    assert [extra["title"] for extra in withFile["extras"]] == ["Inside Wtst Episode 2"]
    anime = record("watch_item_anime", await tv.get(f"/watch/item/anime/{IDS['anime']}", headers=headers))
    assert anime["seasons"][0]["episodes"][0]["mediaType"] == "anime_episode"
    album = record("watch_item_album", await tv.get(f"/watch/item/album/{IDS['album']}", headers=headers))
    assert [track["id"] for track in album["tracks"]] == IDS["tracks"]
    summary = record(
        "watch_item_summary",
        await tv.get(f"/watch/item/movie/{IDS['movieNew']}", params={"fields": "summary"}, headers=headers),
    )
    assert keysOf(summary) == {
        "mediaType",
        "id",
        "title",
        "overview",
        "year",
        "backdropPath",
        "posterPath",
        "logoPath",
    }

    found = (await tv.get("/watch/search", params={"q": "Wtst Alpha"}, headers=headers)).json()
    found = {**found, "library": ours(found["library"])}
    writeFixture("watch_search", found)
    assert found["library"][0]["id"] == IDS["movieNew"]
    requestable = {(entry["mediaType"], entry["externalId"]): entry for entry in found["requestable"]}
    assert ("movie", 880001) not in requestable and requestable[("movie", 880002)]["requestStatus"] == "pending"
    tooLong = record(
        "validation_error", await tv.get("/watch/search", params={"q": "x" * 101}, headers=headers), status=422
    )
    assert tooLong["detail"][0]["loc"] == ["query", "q"]

    # The server draws an unfinished episode at random when there is one. The app's tests read the second
    # episode, so the draw repeats until it lands there and every recording holds the same answer.
    for _attempt in range(50):
        drawn = await tv.get("/watch/random", params={"scope": "show", "value": IDS["show"]}, headers=headers)
        if drawn.status_code != 200 or drawn.json()["id"] == IDS["episodes"][1]:
            break
    picked = record("watch_random", drawn)
    assert picked["id"] == IDS["episodes"][1]
    assert picked["mediaType"] == "episode" and picked["show"]["id"] == IDS["show"]
    # Shuffle plays every item of the genre, the movie in progress included.
    shuffled = (await tv.get("/watch/shuffle", params={"scope": "genre", "value": ACTION}, headers=headers)).json()
    # The draw comes back in random order. The app's tests expect the anime episode first, so the
    # recording keeps the items sorted by type and id.
    shuffled = {**shuffled, "items": sorted(ours(shuffled["items"]), key=lambda card: (card["mediaType"], card["id"]))}
    writeFixture("watch_shuffle", shuffled)
    assert sorted((card["mediaType"], card["id"]) for card in shuffled["items"]) == [
        ("anime_episode", IDS["animeEpisode"]),
        ("movie", IDS["movieNew"]),
        ("movie", IDS["movieOld"]),
    ]

    collections = (await tv.get("/watch/collections", params={"all": "true"}, headers=headers)).json()
    collections = {
        **collections,
        "collections": [c for c in collections["collections"] if c["name"].startswith("Wtst")],
    }
    writeFixture("watch_collections", collections)
    assert [entry["id"] for entry in collections["collections"]] == [IDS["collection"], IDS["seasonal"]]
    items = record(
        "watch_collection_items",
        await tv.get(
            f"/watch/collections/{IDS['collection']}/items", params={"offset": 0, "limit": 1}, headers=headers
        ),
    )
    assert items["collection"]["id"] == IDS["collection"] and len(items["items"]) == 1 and items["more"] is True

    created = record(
        "request",
        await tv.post(
            "/requests/",
            json={
                "mediaType": "movie",
                "externalId": 880003,
                "title": "Wtst Brand New",
                "year": 2024,
                "overview": "New one",
            },
            headers=headers,
        ),
        status=201,
    )
    assert created["status"] == "pending" and created["userId"] == IDS["user"]


async def test_playback_session_answer(tv, pool, world, media):
    tokens = await login(tv)
    headers = bearer(tokens)
    episodeId = IDS["episodes"][1]
    await pool.execute(
        "INSERT INTO media_markers (media_file_id, kind, start_seconds, end_seconds, confidence, source) "
        "VALUES ($1, 'intro', 5, 20, 0.9, 'fingerprint'), ($1, 'credits', 50, 60, 0.9, 'fingerprint')",
        IDS["sessionFile"],
    )
    layout = analysisThumbnails.layoutFor(60, 320, 240)
    await analysisStore.saveThumbnails(
        pool,
        IDS["sessionFile"],
        layout,
        1,
        analysisThumbnails.keyForPath(IDS["sessionFile"], media["episode"]),
        os.path.getsize(media["episode"]),
    )
    body = {"mediaType": "episode", "mediaId": episodeId, "startPosition": 12.5, "capabilities": TV_CAPABILITIES}
    first = await tv.post("/playback/sessions", json=body, headers=headers)
    assert first.status_code == 200, first.text
    assTrack = next(track for track in first.json()["subtitleTracks"] if track["format"] == "ass")
    saved = record(
        "subtitle_offset",
        await tv.put(
            "/subtitles/offset",
            json={
                "mediaType": "episode",
                "mediaId": episodeId,
                "fileId": first.json()["fileId"],
                "track": assTrack["index"],
                "offsetMs": 250,
                "playSessionId": first.json()["playSessionId"],
            },
            headers=headers,
        ),
    )
    assert saved["offsetMs"] == 250 and saved["trackKey"] == assTrack["trackKey"]
    await tv.post(f"/playback/sessions/{first.json()['playSessionId']}/stop", json={"position": 12.5}, headers=headers)

    textTrack = next(track for track in first.json()["subtitleTracks"] if track["external"])
    session = record(
        "playback_session",
        await tv.post("/playback/sessions", json={**body, "subtitleStreamIndex": textTrack["index"]}, headers=headers),
    )
    try:
        assert session["fileId"] == IDS["sessionFile"] and session["method"] == "direct"
        assert session["media"]["mediaId"] == episodeId
        formats = [(track["format"], track["external"]) for track in session["subtitleTracks"]]
        assert formats == [("text", False), ("ass", False), ("pgs", False), ("text", True)]
        assert next(track for track in session["subtitleTracks"] if track["format"] == "ass")["offsetMs"] == 250
        assert session["selectedSubtitleIndex"] == textTrack["index"]
        assert [font["name"] for font in session["fonts"]] == ["Body.ttf"] and session["fontsUrl"]
        assert [chapter["title"] for chapter in session["chapters"]] == ["Opening", "Part one", "Credits"]
        assert [marker["kind"] for marker in session["markers"]] == ["intro", "credits"]
        assert session["thumbnails"]["sheets"] and session["next"]["mediaId"] == IDS["episodes"][2]
        assert session["showPreferences"]["showId"] == IDS["show"]
        assert [entry["fileId"] for entry in session["versions"]] == [IDS["sessionFile"], IDS["episodeVersion"]]
    finally:
        await tv.post(f"/playback/sessions/{session['playSessionId']}/stop", json={"position": 12.5}, headers=headers)


async def test_discovery_answers(tv, world):
    """The answers of Pick something, Up Later, the year in review, bookmarks and clips the TV pages read."""
    tokens = await login(tv)
    headers = bearer(tokens)

    options = record("picker_options", await tv.get("/watch/picker/options", headers=headers))
    assert {"types", "genres", "moods", "keywords"} <= keysOf(options)
    picked = record("picker", await tv.get("/watch/picker", params={"offset": 0, "limit": 2}, headers=headers))
    assert keysOf(picked) == {"items", "more"}

    added = await tv.post("/watch/later", json={"mediaType": "movie", "id": IDS["movieNew"]}, headers=headers)
    assert added.status_code == 201, added.text
    try:
        later = (await tv.get("/watch/later", headers=headers)).json()
        later = {**later, "entries": [entry for entry in later["entries"] if entry["mediaId"] == IDS["movieNew"]]}
        writeFixture("watch_later", later)
        assert len(later["entries"]) == 1 and later["entries"][0]["card"]["id"] == IDS["movieNew"]
        state = record(
            "watch_later_state",
            await tv.get("/watch/later/state", params={"mediaType": "movie", "id": IDS["movieNew"]}, headers=headers),
        )
        assert state["listed"] is True
    finally:
        await tv.request(
            "DELETE", "/watch/later", params={"mediaType": "movie", "id": IDS["movieNew"]}, headers=headers
        )

    plans = record("watch_catchup", await tv.get("/watch/catchup", headers=headers))
    assert "plans" in plans
    review = record("watch_review", await tv.get("/watch/review", headers=headers))
    assert {"year", "hoursWatched", "topMovies", "months", "years"} <= keysOf(review)

    mark = await tv.post(
        "/playback/bookmarks",
        json={"mediaType": "movie", "mediaId": IDS["movieNew"], "position": 42.0, "note": "Wtst moment"},
        headers=headers,
    )
    assert mark.status_code == 201, mark.text
    try:
        recent = (
            await tv.get("/playback/bookmarks/recent", params={"offset": 0, "limit": 50}, headers=headers)
        ).json()
        recent = {**recent, "bookmarks": [entry for entry in recent["bookmarks"] if entry["id"] == mark.json()["id"]]}
        writeFixture("bookmarks_recent", recent)
        assert recent["bookmarks"][0]["note"] == "Wtst moment" and recent["bookmarks"][0]["position"] == 42.0
    finally:
        await tv.delete(f"/playback/bookmarks/{mark.json()['id']}", headers=headers)

    clips = record("clips", await tv.get("/playback/clips", headers=headers))
    assert {"mine", "shared", "maxSeconds", "canCreate"} <= keysOf(clips)


async def test_browse_answers(tv, world, requestedTitle, monkeypatch):
    """The browse pages with the new filters, a banner summary, and a search narrowed to one type."""
    from app.services.metadata.tmdb import tmdb_service

    async def searchMovie(query, year=None):
        return [{"id": 880003, "title": "Wtst Brand New", "release_date": "2024-02-02", "overview": "New one"}]

    async def noResults(*args, **kwargs):
        raise AssertionError("a movie search asked another provider")

    monkeypatch.setattr(tmdb_service, "search_movie", searchMovie)
    monkeypatch.setattr(tmdb_service, "search_tv", noResults)
    tokens = await login(tv)
    headers = bearer(tokens)

    page = (
        await tv.get(
            "/watch/browse/movies",
            params={"sort": "title", "watch": "unwatched", "minRating": 5, "offset": 0, "limit": 60},
            headers=headers,
        )
    ).json()
    writeFixture("watch_browse_movies", {**page, "items": ours(page["items"])})
    assert {"items", "more", "total"} <= keysOf(page)
    assert [card["id"] for card in ours(page["items"])] == [IDS["movieOld"]]

    options = record("watch_browse_movies_options", await tv.get("/watch/browse/movies/options", headers=headers))
    assert {"genres", "decades", "ageRatings"} <= keysOf(options)

    summary = (await tv.get("/watch/browse/shows/summary", headers=headers)).json()
    # The counts and images cover the whole session database, so the recording keeps their shape only.
    writeFixture("watch_browse_shows_summary", {"stats": summary["stats"], "images": summary["images"][:4]})
    assert keysOf(summary) == {"stats", "images"} and "shows" in summary["stats"]

    found = record(
        "watch_search_movies", await tv.get("/watch/search", params={"q": "Wtst", "type": "movie"}, headers=headers)
    )
    assert all(card["mediaType"] == "movie" for card in found["library"])
    assert all(result["mediaType"] == "movie" for result in found["requestable"])


async def test_detail_answers(tv, world):
    """The answers of the detail page's sections and More menus: media info, moments, track choices and the planner."""
    tokens = await login(tv)
    headers = bearer(tokens)

    info = record(
        "watch_media_info_movie", await tv.get(f"/watch/media-info/movie/{IDS['movieNew']}", headers=headers)
    )
    assert [file["fileId"] for file in info["files"]] == [IDS["files"][0], IDS["movieVersion"]]
    assert {"fileName", "path", "container", "size", "badges", "video", "audioTracks", "subtitleTracks"} <= keysOf(
        info["files"][0]
    )
    episodeInfo = record(
        "watch_media_info_episode", await tv.get(f"/watch/media-info/episode/{IDS['episodes'][1]}", headers=headers)
    )
    assert episodeInfo["mediaType"] == "episode" and episodeInfo["files"][0]["subtitleTracks"]

    mark = await tv.post(
        "/playback/bookmarks",
        json={"mediaType": "movie", "mediaId": IDS["movieNew"], "position": 61.5, "note": "Wtst detail moment"},
        headers=headers,
    )
    assert mark.status_code == 201, mark.text
    try:
        moments = (await tv.get(f"/watch/item/movie/{IDS['movieNew']}/moments", headers=headers)).json()
        moments = {
            "bookmarks": [entry for entry in moments["bookmarks"] if entry["id"] == mark.json()["id"]],
            "clips": [],
        }
        writeFixture("watch_moments_movie", moments)
        assert moments["bookmarks"][0]["note"] == "Wtst detail moment"
    finally:
        await tv.delete(f"/playback/bookmarks/{mark.json()['id']}", headers=headers)

    moviePreferences = record(
        "show_preferences_movie", await tv.get(f"/playback/show-preferences/movie/{IDS['movieNew']}", headers=headers)
    )
    assert moviePreferences["showType"] == "movie" and moviePreferences["autoplayNext"] is None
    saved = await tv.put(
        f"/playback/show-preferences/show/{IDS['show']}",
        json={"autoplayNext": False, "audioLanguage": "eng", "subtitle": {"enabled": True, "language": "eng"}},
        headers=headers,
    )
    try:
        stored = record("show_preferences_show", saved)
        assert stored["autoplayNext"] is False and stored["subtitle"]["language"] == "en"
    finally:
        await tv.put(
            f"/playback/show-preferences/show/{IDS['show']}",
            json={"autoplayNext": None, "audioLanguage": None, "subtitle": None},
            headers=headers,
        )

    plan = record("watch_catchup_show", await tv.get(f"/watch/catchup/show/{IDS['show']}", headers=headers))
    assert {"planned", "premiere", "episodesLeft", "done"} <= keysOf(plan)
    soundtracks = await tv.get(f"/music/soundtracks/movie/{IDS['movieNew']}", headers=headers)
    if soundtracks.status_code == 200:
        writeFixture("music_soundtracks_movie", soundtracks.json())
        assert "albums" in soundtracks.json()


async def test_player_extras_answers(tv, world, media, monkeypatch):
    """The answers of the TV player's stats, cinema mode, online subtitles, party pages and arriving downloads."""
    from app.services.subtitles import search as subtitle_search
    from app.services.subtitles import sync as subtitle_sync
    from app.tasks import subtitle_sync as syncTasks
    from tests.integration.api.subtitleMedia import srtText
    from tests.integration.api.test_subtitles import FakeSubtitle

    tokens = await login(tv)
    headers = bearer(tokens)
    movieId = IDS["movieNew"]

    body = {"mediaType": "movie", "mediaId": movieId, "capabilities": TV_CAPABILITIES}
    started = await tv.post("/playback/sessions", json=body, headers=headers)
    assert started.status_code == 200, started.text
    playSessionId = started.json()["playSessionId"]
    folder = os.path.dirname(media["movie"])
    before = set(os.listdir(folder))
    try:
        stats = record(
            "playback_session_stats", await tv.get(f"/playback/sessions/{playSessionId}/stats", headers=headers)
        )
        assert stats["playSessionId"] == playSessionId and {"method", "video", "output"} <= keysOf(stats)

        def listSubtitles(video, language, providers, configs):
            return [FakeSubtitle(language, "wtst-best", "Wtst.Alpha.Action.1995.1080p", {"title", "year"})]

        def downloadContent(subtitle, providers, configs):
            subtitle.set_content(srtText([(2.0, 4.0)]).encode("utf-8"))

        monkeypatch.setattr(subtitle_search, "listSubtitles", listSubtitles)
        monkeypatch.setattr(subtitle_search, "downloadContent", downloadContent)
        found = record(
            "subtitles_search",
            await tv.get(
                "/subtitles/search",
                params={"mediaType": "movie", "mediaId": movieId, "language": "fr"},
                headers=headers,
            ),
        )
        result = found["results"][0]
        assert result["releaseName"] == "Wtst.Alpha.Action.1995.1080p" and result["language"] == "fr"
        downloaded = await tv.post(
            "/subtitles/download",
            json={"mediaType": "movie", "mediaId": movieId, "resultId": result["id"], "playSessionId": playSessionId},
            headers=headers,
        )
        track = record("subtitles_download", downloaded)
        assert track["language"] == "fr" and track["external"] is True

        monkeypatch.setattr(subtitle_sync, "available", lambda: True)
        monkeypatch.setattr(syncTasks.sync_subtitle, "delay", lambda jobId: None)
        # The episode's own SubRip sidecar is the text track the sync aligns.
        await tv.post(f"/playback/sessions/{playSessionId}/stop", json={"position": 0}, headers=headers)
        episodeBody = {"mediaType": "episode", "mediaId": IDS["episodes"][1], "capabilities": TV_CAPABILITIES}
        again = await tv.post("/playback/sessions", json=episodeBody, headers=headers)
        assert again.status_code == 200, again.text
        playSessionId = again.json()["playSessionId"]
        sidecar = next(entry for entry in again.json()["subtitleTracks"] if entry["external"])
        sync = record(
            "subtitles_sync_start",
            await tv.post(
                "/subtitles/sync",
                json={
                    "mediaType": "episode",
                    "mediaId": IDS["episodes"][1],
                    "fileId": again.json()["fileId"],
                    "playSessionId": playSessionId,
                    "track": sidecar["index"],
                },
                headers=headers,
            ),
            status=202,
        )
        assert sync["status"] == "queued" and sync["taskId"]
        waiting = record("subtitles_sync_status", await tv.get(f"/subtitles/sync/{sync['taskId']}", headers=headers))
        assert waiting == {"status": "queued", "progress": 0.0, "track": None, "error": None}
    finally:
        await tv.post(f"/playback/sessions/{playSessionId}/stop", json={"position": 0}, headers=headers)
        # The downloaded subtitle is removed so the movie keeps the tracks the other fixtures list.
        for name in set(os.listdir(folder)) - before:
            os.remove(os.path.join(folder, name))

    changed = await tv.patch(f"/profiles/{IDS['profile']}", json={"cinemaTrailers": 2}, headers=headers)
    assert changed.status_code == 200, changed.text
    try:
        cinema = record("playback_cinema", await tv.get(f"/playback/cinema/{IDS['movieOld']}", headers=headers))
        assert [entry["trailerKey"] for entry in cinema["trailers"]] == ["wtstTrailer"]
    finally:
        await tv.patch(f"/profiles/{IDS['profile']}", json={"cinemaTrailers": 0}, headers=headers)

    arriving = record("library_arriving", await tv.get("/library-tie-ins/arriving", headers=headers))
    assert {"entries", "playWhileDownloading"} <= keysOf(arriving)

    # The same body the TV player's start dialog sends.
    created = await tv.post(
        "/parties",
        json={
            "mediaType": "episode",
            "mediaId": IDS["episodes"][0],
            "allowGuests": True,
            "guestControl": False,
            "quality": None,
            "endWhenHostLeaves": True,
            "position": 0.0,
            "queueEpisodes": "season",
            "queueCount": 2,
        },
        headers=headers,
    )
    assert created.status_code in (200, 201), created.text
    partyId = record("party_created", created, status=created.status_code)["party"]["id"]
    try:
        queue = record("party_queue", await tv.get(f"/parties/{partyId}/queue", headers=headers))
        assert queue["isHost"] is True and [entry["mediaId"] for entry in queue["queue"]] == IDS["episodes"][1:3]
        link = record("party_invite_link", await tv.get(f"/parties/{partyId}/invite-link", headers=headers))
        assert link["inviteUrl"] and link["qrCode"].startswith("data:image/")
        invitable = record("party_invitable", await tv.get(f"/parties/{partyId}/invitable", headers=headers))
        assert "users" in invitable
        joins = record("party_joins", await tv.get(f"/parties/{partyId}/joins", headers=headers))
        assert "joins" in joins
        reactions = record(
            "party_reactions_movie", await tv.get(f"/parties/reactions/movie/{movieId}", headers=headers)
        )
        assert {"reactions", "canHost", "showReactions"} <= keysOf(reactions)
        replay = record(
            "party_reaction_replay", await tv.put("/parties/reaction-replay", json={"enabled": True}, headers=headers)
        )
        assert replay == {"showReactions": True}
        hosting = record("party_list_hosting", await tv.get("/parties", headers=headers))
        assert any(entry["id"] == partyId and entry["isHost"] for entry in hosting["parties"])
        added = await tv.post(
            f"/parties/{partyId}/queue", json={"items": [{"mediaType": "movie", "mediaId": movieId}]}, headers=headers
        )
        assert added.status_code in (200, 201, 204), added.text
        moved = record(
            "party_moved",
            await tv.post(
                f"/parties/{partyId}/move", json={"mediaType": "movie", "mediaId": movieId}, headers=headers
            ),
        )
        assert moved["party"]["mediaType"] == "movie" and moved["party"]["mediaId"] == movieId
    finally:
        await tv.put("/parties/reaction-replay", json={"enabled": False}, headers=headers)
        await tv.post(f"/parties/{partyId}/end", headers=headers)


async def test_album_listening_answers(tv, world):
    """The answers of an album page's listening panel and its Add to playlist dialog."""
    tokens = await login(tv)
    headers = bearer(tokens)
    albumId = IDS["album"]

    listening = record("music_listening_album", await tv.get(f"/music/listening?albumId={albumId}", headers=headers))
    assert set(listening) == {"tracks", "albums"}
    liked = await tv.put(f"/music/ratings/album/{albumId}", json={"liked": True, "rating": 4}, headers=headers)
    try:
        answer = record("music_rating_album", liked)
        assert answer["liked"] is True and answer["rating"] == 4
        rated = (await tv.get(f"/music/listening?albumId={albumId}", headers=headers)).json()
        writeFixture("music_listening_album_rated", rated)
        assert rated["albums"][str(albumId)]["liked"] is True
    finally:
        await tv.put(f"/music/ratings/album/{albumId}", json={"liked": False, "clearRating": True}, headers=headers)

    created = await tv.post(
        "/music/playlists",
        json={"name": "Wtst album playlist", "kind": "manual", "visibility": "private"},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    playlistId = created.json()["id"]
    try:
        playlists = (await tv.get("/music/playlists", headers=headers)).json()
        own = [entry for entry in playlists["own"] if entry["id"] == playlistId]
        writeFixture("music_playlists_editable", {"own": own, "shared": []})
        assert own[0]["canEdit"] is True and own[0]["kind"] == "manual"
        added = record(
            "music_playlist_add_album",
            await tv.post(f"/music/playlists/{playlistId}/tracks", json={"albumId": albumId}, headers=headers),
        )
        assert added["added"] == len(IDS["tracks"]) and added["skipped"] == 0
    finally:
        await tv.delete(f"/music/playlists/{playlistId}", headers=headers)
