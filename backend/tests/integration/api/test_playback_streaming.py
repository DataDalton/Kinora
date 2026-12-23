"""
Play sessions end to end. Sample files are generated with ffmpeg in a temp folder, the API
creates sessions for library rows pointing at them, and the stream service app runs in
process on the same Dragonfly index. Covers direct play byte ranges, remuxed and converted
HLS that ffprobe reads, tone mapping, WebVTT from embedded and sidecar subtitles, progress
and stop with the stream token, 410 after stop or revocation, permission refusals, the
conversion limit, and a delete deferred while a file plays.
"""

import json
import os
import shutil
import subprocess
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import httpx
import pytest

from app.core.cache import getCacheClient
from app.services.ffmpeg_hardware import HardwareInfo
from app.services.playback import active_streams, records, segments
from app.services.watch_progress import itemKey
from app.stream.main import buildAsgiApp
from app.stream.service import StreamService
from tests.integration.api.librarySupport import insertRow

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")

PLAY_ALL = ["movies.play", "shows.play", "anime.play", "music.play", "playback.transcode"]
CHROME = {
    "videoCodecs": ["h264", "vp9", "av1"],
    "audioCodecs": ["aac", "mp3", "opus", "flac"],
    "containers": ["mp4", "webm"],
    "nativeHls": False,
    "mse": True,
    "hdr": {"hdr10": False, "hlg": False, "dolbyVision": False},
    "maxHeight": 1080,
    "maxAudioChannels": 2,
}
SUBRIP = "1\n00:00:01,000 --> 00:00:04,000\nHello from the sidecar\n\n2\n00:00:05,000 --> 00:00:08,000\nSecond line\n"
EMBEDDED = "1\n00:00:01,000 --> 00:00:03,000\nEmbedded words\n"


def run(*args):
    subprocess.run(args, check=True, capture_output=True)


def ffprobe(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def toneMapFilter():
    filters = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
    names = {line.split()[1] for line in filters.splitlines() if len(line.split()) > 2}
    if {"zscale", "tonemap"} <= names:
        return "zscale+tonemap"
    return None


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    """Sample files, each in its own movie folder."""
    root = tmp_path_factory.mktemp("playback-media")
    paths = {}
    lavfi = [
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=320x240:rate=24",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=48000",
        "-ac",
        "2",
    ]
    keyframes = ["-g", "48", "-keyint_min", "48", "-sc_threshold", "0"]

    folder = root / "direct"
    folder.mkdir()
    paths["mp4"] = str(folder / "Direct.mp4")
    run(
        "ffmpeg",
        "-v",
        "error",
        *lavfi,
        "-t",
        "12",
        "-c:v",
        "libx264",
        *keyframes,
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-movflags",
        "+faststart",
        paths["mp4"],
    )

    folder = root / "remux"
    folder.mkdir()
    subtitle = root / "embedded.srt"
    subtitle.write_text(EMBEDDED, encoding="utf-8")
    assSource = root / "embedded.ass"
    run("ffmpeg", "-v", "error", "-i", str(subtitle), str(assSource))
    paths["mkv"] = str(folder / "Remux.mkv")
    run(
        "ffmpeg",
        "-v",
        "error",
        *lavfi,
        "-i",
        str(subtitle),
        "-i",
        str(assSource),
        "-t",
        "20",
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-map",
        "1:a",
        "-map",
        "2:s",
        "-map",
        "3:s",
        "-c:v",
        "libx264",
        *keyframes,
        "-pix_fmt",
        "yuv420p",
        "-c:a:0",
        "aac",
        "-c:a:1",
        "ac3",
        "-c:s:0",
        "srt",
        "-c:s:1",
        "ass",
        paths["mkv"],
    )
    (folder / "Remux.en.srt").write_text(SUBRIP, encoding="utf-8")

    folder = root / "audio"
    folder.mkdir()
    paths["ac3"] = str(folder / "Audio.mkv")
    run(
        "ffmpeg",
        "-v",
        "error",
        *lavfi,
        "-t",
        "12",
        "-c:v",
        "libx264",
        *keyframes,
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "ac3",
        paths["ac3"],
    )

    folder = root / "hdr"
    folder.mkdir()
    paths["hdr"] = str(folder / "Hdr.mkv")
    run(
        "ffmpeg",
        "-v",
        "error",
        *lavfi,
        "-t",
        "8",
        "-vf",
        "setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc,format=yuv420p10le",
        "-c:v",
        "libx265",
        "-x265-params",
        "log-level=error:keyint=48",
        "-c:a",
        "aac",
        paths["hdr"],
    )

    folder = root / "deleted"
    folder.mkdir()
    paths["deleted"] = str(folder / "Deleted.mp4")
    shutil.copyfile(paths["mp4"], paths["deleted"])

    folder = root / "album"
    folder.mkdir()
    paths["track"] = str(folder / "01 Track.flac")
    run(
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=44100",
        "-t",
        "15",
        "-c:a",
        "flac",
        paths["track"],
    )
    paths["track2"] = str(folder / "02 Track.flac")
    shutil.copyfile(paths["track"], paths["track2"])
    yield paths
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture(scope="module")
async def library(pool, media):
    """Movie rows for every sample video and an album with two tracks."""
    ids = {}
    for key in ("mp4", "mkv", "ac3", "hdr", "deleted"):
        ids[key] = await insertRow(
            pool,
            "movies",
            title=f"Playback {key}",
            status="downloaded",
            monitored=True,
            has_file=True,
            file_path=media[key],
            poster_path="/poster.jpg",
            backdrop_path="/backdrop.jpg",
        )
    albumId = await insertRow(
        pool, "albums", title="Playback Album", monitored=True, status="downloaded", has_file=True
    )
    ids["track"] = await insertRow(
        pool,
        "tracks",
        title="First",
        album_id=albumId,
        track_position=1,
        has_file=True,
        monitored=True,
        file_path=media["track"],
        artist_name="Artist",
    )
    ids["track2"] = await insertRow(
        pool,
        "tracks",
        title="Second",
        album_id=albumId,
        track_position=2,
        has_file=True,
        monitored=True,
        file_path=media["track2"],
        artist_name="Artist",
    )
    yield ids
    await pool.execute("DELETE FROM tracks WHERE album_id = $1", albumId)
    await pool.execute("DELETE FROM albums WHERE id = $1", albumId)
    await pool.execute(
        "DELETE FROM movies WHERE id = ANY($1::int[])", [ids[key] for key in ("mp4", "mkv", "ac3", "hdr", "deleted")]
    )
    await pool.execute("DELETE FROM media_files WHERE file_path = ANY($1::text[])", list(media.values()))


@pytest.fixture
async def viewer(pool):
    """A user with a sign-in session row and its default profile, which the session watches as."""
    from app.core.sessions import createSession
    from app.services.profiles import createDefaultProfile

    userId = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('playback-viewer', NULL, true) RETURNING id"
    )
    async with pool.acquire() as conn:
        sessionId = await createSession(conn, userId, "Mozilla/5.0 (Windows NT 10.0) Chrome/140.0", "127.0.0.1")
        profileId = await createDefaultProfile(conn, userId, "playback-viewer")
    yield {"id": userId, "sessionId": sessionId, "profileId": profileId}
    await pool.execute("DELETE FROM users WHERE id = $1", userId)


@asynccontextmanager
async def apiAs(user, permissions):
    from app.api.v1.endpoints.auth import get_current_user, optionalCurrentUser
    from app.core.permissions import expandPermissions
    from app.main import app
    from app.schemas.user import UserWithPermissions

    now = datetime.now(timezone.utc)
    current = UserWithPermissions(
        id=user["id"],
        username="playback-viewer",
        is_active=True,
        permissions=sorted(expandPermissions(set(permissions))),
        created_at=now,
        updated_at=now,
    )
    current.sessionId = user.get("sessionId")

    async def currentUser():
        return current

    app.dependency_overrides[get_current_user] = currentUser
    app.dependency_overrides[optionalCurrentUser] = currentUser
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://kinora.test/api/v1"
        ) as client:
            yield client
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(optionalCurrentUser, None)


@pytest.fixture
async def stream(tmp_path):
    """The stream service app in process, converting on the CPU."""
    service = StreamService(
        str(tmp_path / "cache"),
        1024**3,
        clientFactory=getCacheClient,
        hardwareInfo=HardwareInfo(
            kind="cpu",
            encoders={"libx264"},
            decoders={"h264", "hevc"},
            filters={"scale", "format", "zscale", "tonemap"},
            toneMapFilter=toneMapFilter(),
        ),
    )
    service.prepareCache()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=buildAsgiApp(service)), base_url="http://kinora.test", timeout=120
    ) as client:
        client.service = service
        yield client
    await service.shutdown()


async def startSession(api, mediaType, mediaId, capabilities=CHROME, **extra):
    response = await api.post(
        "/playback/sessions", json={"mediaType": mediaType, "mediaId": mediaId, "capabilities": capabilities, **extra}
    )
    assert response.status_code == 200, response.text
    return response.json()


def relative(url):
    return url.split("?", 1)[0]


def token(url):
    return url.split("t=", 1)[1]


async def hlsSegments(stream, session):
    """The init segment and every media segment of a session, fetched through the playlists."""
    master = await stream.get(session["streamUrl"])
    assert master.status_code == 200, master.text
    assert master.headers["content-type"] == "application/vnd.apple.mpegurl"
    base = relative(session["streamUrl"]).rsplit("/", 1)[0]
    variant = next(line for line in master.text.splitlines() if line and not line.startswith("#"))
    assert variant.endswith(token(session["streamUrl"]))
    playlist = await stream.get(f"{base}/{variant}")
    assert playlist.status_code == 200
    variantBase = f"{base}/{variant.split('/', 1)[0]}"
    lines = playlist.text.splitlines()
    initName = next(line for line in lines if line.startswith("#EXT-X-MAP")).split('"')[1]
    names = [line for line in lines if line and not line.startswith("#")]
    return variantBase, initName, names, playlist.text


async def fetchAll(stream, variantBase, initName, names, folder, order=None):
    init = await stream.get(f"{variantBase}/{initName}")
    assert init.status_code == 200, init.text
    pieces = {}
    for position in order or range(len(names)):
        response = await stream.get(f"{variantBase}/{names[position]}")
        assert response.status_code == 200, response.text
        pieces[position] = response.content
    path = os.path.join(folder, "joined.mp4")
    with open(path, "wb") as output:
        output.write(init.content)
        for position in sorted(pieces):
            output.write(pieces[position])
    return path


async def test_direct_play_serves_byte_ranges(pool, library, media, viewer, stream):
    async with apiAs(viewer, PLAY_ALL) as api:
        session = await startSession(api, "movie", library["mp4"])
    assert session["method"] == "direct"
    assert session["streamType"] == "file"
    assert session["streamUrl"].startswith(f"/stream/{session['playSessionId']}/file?t=")
    assert session["media"]["title"] == "Playback mp4"
    assert session["media"]["posterUrl"] == "https://image.tmdb.org/t/p/w500/poster.jpg"
    assert session["video"]["codec"] == "h264"
    assert session["audioTracks"][0]["codec"] == "aac"

    original = open(media["mp4"], "rb").read()
    part = await stream.get(session["streamUrl"], headers={"Range": "bytes=100-199"})
    assert part.status_code == 206
    assert part.headers["content-range"] == f"bytes 100-199/{len(original)}"
    assert part.content == original[100:200]
    tail = await stream.get(session["streamUrl"], headers={"Range": "bytes=-50"})
    assert tail.content == original[-50:]
    whole = await stream.get(session["streamUrl"])
    assert whole.status_code == 200 and whole.content == original
    assert whole.headers["accept-ranges"] == "bytes"
    assert whole.headers["content-type"] == "video/mp4"
    head = await stream.head(session["streamUrl"])
    assert head.status_code == 200 and head.content == b""
    outside = await stream.get(session["streamUrl"], headers={"Range": f"bytes={len(original)}-"})
    assert outside.status_code == 416

    stored = await pool.fetchval("SELECT capabilities FROM user_sessions WHERE id = $1", viewer["sessionId"])
    stored = json.loads(stored) if isinstance(stored, str) else stored
    assert stored["videoCodecs"] == CHROME["videoCodecs"]


async def test_stream_links_are_checked(library, viewer, stream):
    async with apiAs(viewer, PLAY_ALL) as api:
        session = await startSession(api, "movie", library["mp4"])
        other = await startSession(api, "movie", library["mp4"])
    path = relative(session["streamUrl"])
    assert (await stream.get(path)).status_code == 401
    assert (await stream.get(f"{path}?t=forged.token")).status_code == 401
    assert (await stream.get(f"{path}?t={token(other['streamUrl'])}")).status_code == 403
    assert (await stream.get(f"/stream/not-a-session/file?t={token(session['streamUrl'])}")).status_code == 404


async def test_remux_follows_keyframes_and_ffprobe_reads_it(library, media, viewer, stream, tmp_path):
    async with apiAs(viewer, PLAY_ALL) as api:
        session = await startSession(api, "movie", library["mkv"], startPosition=0)
    assert session["method"] == "remux", session["reasons"]
    assert any("MKV" in reason for reason in session["reasons"])
    variantBase, initName, names, playlist = await hlsSegments(stream, session)
    lengths = [float(line[8:-1]) for line in playlist.splitlines() if line.startswith("#EXTINF")]
    # The fixture puts a keyframe every two seconds across twenty seconds.
    expected = segments.segmentDurations(segments.keyframeSegmentStarts(range(0, 20, 2), 20.0), 20.0)
    assert lengths == pytest.approx(expected, abs=0.1)
    joined = await fetchAll(stream, variantBase, initName, names, tmp_path)
    probe = ffprobe(joined)
    codecs = sorted(stream["codec_name"] for stream in probe["streams"])
    assert codecs == ["aac", "h264"]
    assert abs(float(probe["format"]["duration"]) - 20) < 0.6


async def test_seeking_restarts_ffmpeg_at_the_segment(library, viewer, stream, tmp_path):
    async with apiAs(viewer, PLAY_ALL) as api:
        session = await startSession(api, "movie", library["mkv"], startPosition=0)
    variantBase, initName, names, _ = await hlsSegments(stream, session)
    third = await stream.get(f"{variantBase}/{names[2]}")
    assert third.status_code == 200
    init = await stream.get(f"{variantBase}/{initName}")
    path = tmp_path / "third.mp4"
    path.write_bytes(init.content + third.content)
    packets = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "packet=pts_time",
            "-of",
            "csv=p=0",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    thirdStart = segments.keyframeSegmentStarts(range(0, 20, 2), 20.0)[2]
    assert abs(min(float(value) for value in packets) - thirdStart) < 0.2
    first = await stream.get(f"{variantBase}/{names[0]}")
    assert first.status_code == 200


async def test_converted_video_starts_with_short_segments_cut_on_forced_keyframes(library, viewer, stream, tmp_path):
    async with apiAs(viewer, PLAY_ALL) as api:
        session = await startSession(api, "movie", library["mkv"], startPosition=0, maxHeight=144)
    assert session["method"] == "transcode", session["reasons"]
    variantBase, initName, names, playlist = await hlsSegments(stream, session)
    durations = [
        float(line.split(":", 1)[1].rstrip(",")) for line in playlist.splitlines() if line.startswith("#EXTINF")
    ]
    expectedStarts = segments.convertedSegmentStarts(session["duration"])
    assert expectedStarts[: segments.LEADING_SEGMENTS + 1] == [0.0, 2.0, 4.0, 6.0]
    assert [round(value, 3) for value in durations] == [
        round(value, 3) for value in segments.segmentDurations(expectedStarts, session["duration"])
    ]

    # Runs start past the short segments, inside them and at the start, and every segment
    # still begins on its own keyframe with no keyframe anywhere else.
    order = [4, 1, 0] + [index for index in range(len(names)) if index not in (4, 1, 0)]
    joined = await fetchAll(stream, variantBase, initName, names, tmp_path, order=order)
    output = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-skip_frame",
            "nokey",
            "-show_entries",
            "frame=pts_time",
            "-of",
            "csv=p=0",
            joined,
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    # The output keeps the source's start offset, so keyframes are compared from the first one.
    keyframes = [float(value) - float(output[0]) for value in output]
    assert len(keyframes) == len(expectedStarts), keyframes
    assert all(abs(found - start) < 0.01 for found, start in zip(keyframes, expectedStarts)), keyframes


async def test_audio_track_choice_and_audio_conversion(library, viewer, stream, tmp_path):
    async with apiAs(viewer, PLAY_ALL) as api:
        session = await startSession(api, "movie", library["ac3"])
    assert session["method"] == "audio"
    assert "This device can't play Dolby Digital audio, so the audio is converted to AAC stereo." in session["reasons"]
    variantBase, initName, names, _ = await hlsSegments(stream, session)
    joined = await fetchAll(stream, variantBase, initName, names[:1], tmp_path)
    codecs = sorted(stream["codec_name"] for stream in ffprobe(joined)["streams"])
    assert codecs == ["aac", "h264"]

    async with apiAs(viewer, PLAY_ALL) as api:
        second = await startSession(api, "movie", library["mkv"], audioStreamIndex=2)
    assert second["selectedAudioIndex"] == 2
    assert second["method"] == "audio"


async def test_full_conversion_with_tone_mapping(library, viewer, stream, tmp_path):
    if toneMapFilter() is None:
        pytest.skip("This ffmpeg lacks zscale and tonemap")
    async with apiAs(viewer, PLAY_ALL) as api:
        session = await startSession(api, "movie", library["hdr"])
    assert session["method"] == "transcode", session["reasons"]
    assert session["video"]["hdrType"] == "HDR10"
    assert "This screen can't show HDR10, so the video is converted to standard dynamic range." in session["reasons"]
    variantBase, initName, names, _ = await hlsSegments(stream, session)
    joined = await fetchAll(stream, variantBase, initName, names, tmp_path)
    video = next(item for item in ffprobe(joined)["streams"] if item["codec_type"] == "video")
    assert video["codec_name"] == "h264"
    assert video["pix_fmt"] == "yuv420p"
    assert video.get("color_transfer") == "bt709"


async def test_webvtt_from_embedded_and_sidecar_subtitles(library, viewer, stream):
    async with apiAs(viewer, PLAY_ALL) as api:
        session = await startSession(api, "movie", library["mkv"])
    tracks = {(track["codec"], track["external"]): track for track in session["subtitleTracks"]}
    assert set(tracks) == {("subrip", False), ("ass", False), ("subrip", True)}
    assert tracks[("subrip", True)]["index"] >= 10000
    assert tracks[("subrip", True)]["language"] == "en"
    expected = {
        ("subrip", False): "Embedded words",
        ("ass", False): "Embedded words",
        ("subrip", True): "Hello from the sidecar",
    }
    for key, text in expected.items():
        url = tracks[key]["url"]
        assert url.startswith(f"/stream/{session['playSessionId']}/subs/")
        response = await stream.get(url)
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("text/vtt")
        assert response.text.startswith("WEBVTT")
        assert text in response.text
    again = await stream.get(tracks[("subrip", True)]["url"])
    assert again.status_code == 200


async def test_progress_and_stop_with_the_stream_token(library, viewer, stream):
    async with apiAs(viewer, PLAY_ALL) as api:
        session = await startSession(api, "movie", library["mp4"])
    from app.main import app

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://kinora.test/api/v1"
    ) as beacon:
        url = f"/playback/sessions/{session['playSessionId']}/progress?t={token(session['streamUrl'])}"
        response = await beacon.post(
            url, content=json.dumps({"position": 5.5, "paused": False}), headers={"Content-Type": "text/plain"}
        )
        assert response.status_code == 204, response.text
        client = await getCacheClient()
        stored = await client.hgetall(itemKey(viewer["profileId"], "movie", library["mp4"]))
        assert float(stored["position"]) == 5.5
        assert (await stream.get(session["streamUrl"], headers={"Range": "bytes=0-9"})).status_code == 206

        stop = f"/playback/sessions/{session['playSessionId']}/stop?t={token(session['streamUrl'])}"
        assert (
            await beacon.post(stop, content=json.dumps({"position": 6}), headers={"Content-Type": "text/plain"})
        ).status_code == 204
        assert (await stream.get(session["streamUrl"])).status_code == 410
        assert (await beacon.post(url, content=json.dumps({"position": 7, "paused": True}))).status_code == 410
        assert (
            await beacon.post(f"/playback/sessions/{session['playSessionId']}/progress", json={"position": 1})
        ).status_code == 401


async def test_progress_with_the_bearer_token(library, viewer):
    async with apiAs(viewer, PLAY_ALL) as api:
        session = await startSession(api, "movie", library["mp4"])
        response = await api.post(
            f"/playback/sessions/{session['playSessionId']}/progress", json={"position": 3, "paused": True}
        )
        assert response.status_code == 204
        assert (
            await api.post(f"/playback/sessions/{session['playSessionId']}/stop", json={"position": 3})
        ).status_code == 204


async def test_stopping_at_the_credits_finishes_the_item(library, viewer):
    from app.api.v1.endpoints.playback import finishPoint

    credits = {"kind": "credits", "start": 1300.0, "end": 1500.0}
    assert finishPoint([credits], 1500.0) == 1300.0
    assert finishPoint([{**credits, "start": 100.0}], 1500.0) == 1470.0
    assert finishPoint([], 40.0) == 20.0
    assert finishPoint([], 0.0) is None

    client = await getCacheClient()
    key = itemKey(viewer["profileId"], "movie", library["mp4"])
    async with apiAs(viewer, PLAY_ALL) as api:
        for share, done in ((0.4, "0"), (0.6, "1")):
            await client.delete(key)
            session = await startSession(api, "movie", library["mp4"], startPosition=0)
            assert session["duration"] < 60
            position = session["duration"] * share
            await api.post(f"/playback/sessions/{session['playSessionId']}/progress", json={"position": position})
            assert (await client.hget(key, "done")) == "0"
            await api.post(f"/playback/sessions/{session['playSessionId']}/stop", json={"position": position})
            assert (await client.hget(key, "done")) == done
    await client.delete(key)


async def test_a_change_of_quality_at_the_credits_does_not_finish_the_item(library, viewer):
    client = await getCacheClient()
    key = itemKey(viewer["profileId"], "movie", library["mp4"])
    await client.delete(key)
    async with apiAs(viewer, PLAY_ALL) as api:
        first = await startSession(api, "movie", library["mp4"], startPosition=0)
        position = first["duration"] * 0.6
        second = await startSession(api, "movie", library["mp4"], startPosition=position)
        await api.post(f"/playback/sessions/{first['playSessionId']}/stop", json={"position": position})
        assert (await client.hget(key, "done")) == "0"
        await api.post(f"/playback/sessions/{second['playSessionId']}/stop", json={"position": position})
        assert (await client.hget(key, "done")) == "1"
    await client.delete(key)


async def test_resume_position_applies_without_a_start(library, viewer):
    from app.services.watch_progress import recordProgress

    await recordProgress(viewer["profileId"], "movie", library["mkv"], 9.0, 20.0)
    async with apiAs(viewer, PLAY_ALL) as api:
        session = await startSession(api, "movie", library["mkv"])
        assert session["startPosition"] == 0
        await recordProgress(viewer["profileId"], "movie", library["mkv"], 9.0, 2000.0)
        explicit = await startSession(api, "movie", library["mkv"], startPosition=4)
        assert explicit["startPosition"] == 4


async def test_revoking_the_sign_in_session_ends_playback(pool, library, viewer, stream):
    from app.core.sessions import revokeSessions

    async with apiAs(viewer, PLAY_ALL) as api:
        session = await startSession(api, "movie", library["mp4"])
    assert (await stream.get(session["streamUrl"], headers={"Range": "bytes=0-9"})).status_code == 206
    async with pool.acquire() as conn:
        await revokeSessions(conn, [viewer["sessionId"]])
    assert (await stream.get(session["streamUrl"], headers={"Range": "bytes=0-9"})).status_code == 410
    await stream.service.checkSessions()
    assert session["playSessionId"] not in stream.service.sessions


async def test_permissions(library, viewer):
    async with apiAs(viewer, ["movies.view"]) as api:
        response = await api.post(
            "/playback/sessions", json={"mediaType": "movie", "mediaId": library["mp4"], "capabilities": CHROME}
        )
        assert response.status_code == 403
        assert response.json()["detail"] == "Your account is not allowed to play movies."
    async with apiAs(viewer, ["movies.play", "shows.play"]) as api:
        assert (await startSession(api, "movie", library["mp4"]))["method"] == "direct"
        refused = await api.post(
            "/playback/sessions", json={"mediaType": "movie", "mediaId": library["mkv"], "capabilities": CHROME}
        )
        assert refused.status_code == 403
        assert "not allowed to convert" in refused.json()["detail"]
    async with apiAs(viewer, PLAY_ALL) as api:
        missing = await api.post(
            "/playback/sessions", json={"mediaType": "movie", "mediaId": 999999, "capabilities": CHROME}
        )
        assert missing.status_code == 404


async def test_conversion_limit(pool, library, viewer):
    await pool.execute(
        "INSERT INTO app_settings (key, value, value_type, is_encrypted, category) VALUES ('playback_max_conversions', '1', 'integer', FALSE, 'playback') "
        "ON CONFLICT (key) DO UPDATE SET value = '1'"
    )
    client = await getCacheClient()
    await client.delete(records.CONVERSIONS_KEY)
    try:
        async with apiAs(viewer, PLAY_ALL) as api:
            first = await startSession(api, "movie", library["hdr"])
            assert first["method"] == "transcode"
            busy = await api.post(
                "/playback/sessions", json={"mediaType": "movie", "mediaId": library["hdr"], "capabilities": CHROME}
            )
            assert busy.status_code == 409
            assert busy.json()["detail"].startswith("Server busy")
            assert (
                await api.post(f"/playback/sessions/{first['playSessionId']}/stop", json={"position": 0})
            ).status_code == 204
            assert (await startSession(api, "movie", library["hdr"]))["method"] == "transcode"
    finally:
        await pool.execute("DELETE FROM app_settings WHERE key = 'playback_max_conversions'")
        await client.delete(records.CONVERSIONS_KEY)


async def test_tracks_play_and_name_the_next_track(library, viewer, stream, tmp_path):
    async with apiAs(viewer, PLAY_ALL) as api:
        direct = await startSession(api, "track", library["track"])
        assert direct["method"] == "direct"
        assert direct["video"] is None
        assert direct["next"] == {
            "mediaType": "track",
            "mediaId": library["track2"],
            "title": "Second",
            "imageUrl": None,
        }
        assert direct["media"]["subtitle"] == "Artist, Playback Album"
        noFlac = dict(CHROME, audioCodecs=["aac", "mp3"])
        converted = await startSession(api, "track", library["track"], capabilities=noFlac)
    assert converted["method"] == "audio"
    variantBase, initName, names, _ = await hlsSegments(stream, converted)
    joined = await fetchAll(stream, variantBase, initName, names, tmp_path)
    probe = ffprobe(joined)
    assert [item["codec_name"] for item in probe["streams"]] == ["aac"]
    assert abs(float(probe["format"]["duration"]) - 15) < 0.5


async def test_a_file_being_played_is_deleted_after_playback(library, media, viewer, stream):
    async with apiAs(viewer, PLAY_ALL) as api:
        session = await startSession(api, "movie", library["deleted"])
        assert (await stream.get(session["streamUrl"], headers={"Range": "bytes=0-9"})).status_code == 206
        assert await active_streams.isPlaying(media["deleted"])
        assert await active_streams.removePath(media["deleted"]) is False
        assert os.path.exists(media["deleted"])
        client = await getCacheClient()
        assert (await active_streams.sweepPendingDeletes(client))["waiting"] >= 1
        assert os.path.exists(media["deleted"])
        assert (await stream.get(session["streamUrl"], headers={"Range": "bytes=0-9"})).status_code == 206
        assert (
            await api.post(f"/playback/sessions/{session['playSessionId']}/stop", json={"position": 1})
        ).status_code == 204
    await active_streams.sweepPendingDeletes(client)
    assert not os.path.exists(media["deleted"])


async def test_sessions_of_the_same_conversion_share_ffmpeg_and_segments(pool, library, viewer, stream):
    await pool.execute(
        "INSERT INTO app_settings (key, value, value_type, is_encrypted, category) VALUES ('playback_max_conversions', '0', 'string', FALSE, 'playback') "
        "ON CONFLICT (key) DO UPDATE SET value = '0'"
    )
    try:
        async with apiAs(viewer, PLAY_ALL) as api:
            first = await startSession(api, "movie", library["hdr"], startPosition=0)
            second = await startSession(api, "movie", library["hdr"], startPosition=0)
            assert first["method"] == second["method"] == "transcode"
            firstBase, firstInit, firstNames, _ = await hlsSegments(stream, first)
            secondBase, secondInit, secondNames, _ = await hlsSegments(stream, second)
            one = await stream.get(f"{firstBase}/{firstNames[0]}")
            two = await stream.get(f"{secondBase}/{secondNames[0]}")
            assert one.status_code == two.status_code == 200 and one.content == two.content
            assert (await stream.get(f"{firstBase}/{firstInit}")).content == (
                await stream.get(f"{secondBase}/{secondInit}")
            ).content
            renditions = list(stream.service.renditions.values())
            assert len(renditions) == 1 and len(renditions[0].jobs) == 1
            assert len(renditions[0].sessions) == 2

            for session in (first, second):
                stop = await api.post(f"/playback/sessions/{session['playSessionId']}/stop", json={"position": 0})
                assert stop.status_code == 204
            await stream.service.checkSessions()
            assert stream.service.renditions == {}

            later = await startSession(api, "movie", library["hdr"], startPosition=0)
            laterBase, _init, laterNames, _ = await hlsSegments(stream, later)
            again = await stream.get(f"{laterBase}/{laterNames[0]}")
            assert again.status_code == 200 and again.content == one.content
            rendition = next(iter(stream.service.renditions.values()))
            assert rendition.jobs == [], "a cached segment plays without starting ffmpeg"
            await api.post(f"/playback/sessions/{later['playSessionId']}/stop", json={"position": 0})
    finally:
        await pool.execute("DELETE FROM app_settings WHERE key = 'playback_max_conversions'")
