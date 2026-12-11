"""
HDR, Dolby Vision and quality end to end. Samples are made with ffmpeg in temp folders, one
movie folder each since a movie plays every video in its folder as a version, the
Dolby Vision profile 5 one with tests.helpers.dolby_vision. Sessions come from the API with a
chosen client address, and the stream service runs in process on the CPU. Covers the profile
settings, remote caps with an adaptive ladder whose rungs ffprobe reads at their own sizes,
the shared remote budget, Dolby Vision profile 5 converted with its RPU applied to SDR and to
HDR10, the preview endpoint and the remote bandwidth setting.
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
from app.services import ffmpeg_hardware as fh
from app.services.ffmpeg_hardware import HardwareInfo
from app.services.playback import limits, quality
from app.stream.main import buildAsgiApp
from app.stream.service import StreamService
from tests.helpers import dolby_vision
from tests.integration.api.librarySupport import insertRow

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")

PLAY_ALL = ["movies.play", "shows.play", "anime.play", "music.play", "playback.transcode"]
REMOTE = "8.8.8.8"
SDR_SCREEN = {
    "videoCodecs": ["h264"],
    "audioCodecs": ["aac", "opus"],
    "containers": ["mp4"],
    "mse": True,
    "hdr": {"hdr10": False, "hlg": False, "dolbyVision": False},
    "maxHeight": 2160,
}
HDR_SCREEN = {**SDR_SCREEN, "videoCodecs": ["h264", "hevc"], "hdr": {"hdr10": True, "hlg": True, "dolbyVision": False}}


def run(*args):
    subprocess.run(args, check=True, capture_output=True)


def ffprobe(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-of", "json", path], check=True, capture_output=True, text=True
    )
    return next(stream for stream in json.loads(result.stdout)["streams"] if stream["codec_type"] == "video")


def rgbFrame(path, width, height, extra=()):
    """The first frame of a file as rows of RGB pixels."""
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", path, *extra, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        check=True,
        capture_output=True,
    ).stdout
    assert len(raw) == width * height * 3
    return lambda x, y: tuple(raw[(y * width + x) * 3 : (y * width + x) * 3 + 3])


def vulkanWorks():
    return subprocess.run(fh.dolbyVisionTestCommand("0"), capture_output=True).returncode == 0


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    root = tmp_path_factory.mktemp("quality-media")
    for name in ("sdr", "hdr", "dv5"):
        (root / name).mkdir()
    paths = {}
    paths["sdr"] = str(root / "sdr" / "Sharp.mp4")
    run(
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=24",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-ac", "2", "-t", "6",
        "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "16M", "-g", "48", "-pix_fmt", "yuv420p",
        "-c:a", "aac", paths["sdr"],
    )  # fmt: skip
    paths["hdr"] = str(root / "hdr" / "Bright.mp4")
    run(
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", fh.HDR_SOURCE.replace("320x240", "640x360").replace("rate=1", "rate=24"),
        "-t", "3", "-c:v", "libx265", "-x265-params", "log-level=error:colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc",
        "-tag:v", "hvc1", paths["hdr"],
    )  # fmt: skip
    paths["dv5"] = dolby_vision.makeProfile5Sample(str(root / "dv5"), frames=72)
    return paths


@pytest.fixture(scope="module")
async def library(pool, media):
    ids = {}
    for key in media:
        ids[key] = await insertRow(
            pool, "movies", title=f"Quality {key}", status="downloaded", monitored=True, has_file=True,
            file_path=media[key],
        )  # fmt: skip
    yield ids
    await pool.execute("DELETE FROM movies WHERE id = ANY($1::int[])", list(ids.values()))
    await pool.execute("DELETE FROM media_files WHERE file_path = ANY($1::text[])", list(media.values()))


@pytest.fixture
async def viewer(pool):
    from app.core.sessions import createSession
    from app.services.profiles import createDefaultProfile

    userId = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('quality-viewer', NULL, true) RETURNING id"
    )
    async with pool.acquire() as conn:
        sessionId = await createSession(conn, userId, "Mozilla/5.0 Chrome/140.0", "127.0.0.1")
        profileId = await createDefaultProfile(conn, userId, "quality-viewer")
    yield {"id": userId, "sessionId": sessionId, "profileId": profileId}
    await pool.execute("DELETE FROM users WHERE id = $1", userId)


@asynccontextmanager
async def apiAs(user, permissions, address="127.0.0.1"):
    from app.api.v1.endpoints.auth import get_current_user, optionalCurrentUser
    from app.core.permissions import expandPermissions
    from app.main import app
    from app.schemas.user import UserWithPermissions

    now = datetime.now(timezone.utc)
    current = UserWithPermissions(
        id=user["id"],
        username="quality-viewer",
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
        transport = httpx.ASGITransport(app=app, client=(address, 40000))
        async with httpx.AsyncClient(transport=transport, base_url="http://kinora.test/api/v1", timeout=120) as client:
            yield client
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(optionalCurrentUser, None)


def streamHardware(dolbyVision=False):
    return HardwareInfo(
        kind="cpu",
        encoders={"libx264", "libx265"},
        decoders={"h264", "hevc"},
        filters={"scale", "format", "zscale", "tonemap"},
        toneMapFilter="zscale+tonemap",
        dolbyVisionFilter=fh.DOLBY_VISION_SOFTWARE if dolbyVision else None,
        vulkanDevice="0" if dolbyVision else None,
    )


@asynccontextmanager
async def streamService(folder, hardware, published=None):
    """
    The stream service in process, with its hardware published for the API as the real service
    does. published replaces what the API reads, so it can plan GPU codecs the CPU here encodes.
    """
    client = await getCacheClient()
    await client.set(limits.STREAM_HARDWARE_KEY, json.dumps((published or hardware).toDict()))
    service = StreamService(str(folder / "cache"), 1024**3, clientFactory=getCacheClient, hardwareInfo=hardware)
    service.prepareCache()
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=buildAsgiApp(service)), base_url="http://kinora.test", timeout=180
        ) as stream:
            yield stream
    finally:
        await service.shutdown()
        await client.delete(limits.STREAM_HARDWARE_KEY, quality.REMOTE_BITRATES_KEY)


async def startSession(api, mediaId, capabilities=SDR_SCREEN, **extra):
    response = await api.post(
        "/playback/sessions",
        json={"mediaType": "movie", "mediaId": mediaId, "capabilities": capabilities, **extra},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def stopSession(api, session):
    await api.post(f"/playback/sessions/{session['playSessionId']}/stop", json={})


async def variantFile(stream, session, variant, folder):
    """The init segment and first segment of one variant joined into a file."""
    base = session["streamUrl"].split("?", 1)[0].rsplit("/", 1)[0]
    token = session["streamUrl"].split("t=", 1)[1]
    playlist = await stream.get(f"{base}/{variant}/index.m3u8?t={token}")
    assert playlist.status_code == 200, playlist.text
    names = [line for line in playlist.text.splitlines() if line and not line.startswith("#")]
    path = os.path.join(folder, f"{variant}.mp4")
    with open(path, "wb") as output:
        for name in ["init.mp4?t=" + token, names[0]]:
            response = await stream.get(f"{base}/{variant}/{name}")
            assert response.status_code == 200, response.text
            output.write(response.content)
    return path


async def setProfile(pool, viewer, **columns):
    assignments = ", ".join(f"{column} = ${index + 2}" for index, column in enumerate(columns))
    await pool.execute(
        f"UPDATE viewer_profiles SET {assignments} WHERE id = $1", viewer["profileId"], *columns.values()
    )


async def test_profile_picture_settings_round_trip(viewer):
    async with apiAs(viewer, PLAY_ALL) as api:
        profile = (await api.get("/profiles/active")).json()
        assert (profile["hdrMode"], profile["toneMapping"], profile["maxQuality"], profile["remoteMaxQuality"]) == (
            "auto",
            "auto",
            "original",
            "original",
        )
        changed = await api.patch(
            f"/profiles/{viewer['profileId']}",
            json={"hdrMode": "alwaysSdr", "toneMapping": "mobius", "maxQuality": "1080", "remoteMaxQuality": "480"},
        )
        assert changed.status_code == 200, changed.text
        body = changed.json()
        assert (body["hdrMode"], body["toneMapping"], body["maxQuality"], body["remoteMaxQuality"]) == (
            "alwaysSdr",
            "mobius",
            "1080",
            "480",
        )
        for bad in ({"hdrMode": "never"}, {"maxQuality": "900"}, {"toneMapping": None}):
            assert (await api.patch(f"/profiles/{viewer['profileId']}", json=bad)).status_code == 422


async def test_remote_cap_converts_with_a_ladder_of_shared_rungs(pool, library, viewer, tmp_path):
    await setProfile(pool, viewer, remote_max_quality="720")
    async with streamService(tmp_path, streamHardware()) as stream:
        async with apiAs(viewer, PLAY_ALL) as api:
            local = await startSession(api, library["sdr"])
            assert local["method"] == "direct" and local["quality"]["cap"] is None
            assert local["quality"]["remote"] is False
            await stopSession(api, local)
        async with apiAs(viewer, PLAY_ALL, REMOTE) as api:
            session = await startSession(api, library["sdr"])
            info = session["quality"]
            assert session["method"] == "transcode", session["reasons"]
            assert info["remote"] is True and info["cap"]["source"] == "remote"
            assert info["cap"]["reasons"] == ["quality-viewer plays at most 720p away from home."]
            assert [(rung["name"], rung["height"]) for rung in info["rungs"]] == [("v", 720), ("r1", 480)]
            assert info["source"]["height"] == 1080
            master = await stream.get(session["streamUrl"])
            variants = [line for line in master.text.splitlines() if line and not line.startswith("#")]
            assert [line.split("/")[0] for line in variants] == ["v", "r1"]
            assert ffprobe(await variantFile(stream, session, "r1", tmp_path))["height"] == 480
            assert ffprobe(await variantFile(stream, session, "v", tmp_path))["height"] == 720
            other = await startSession(api, library["sdr"])
            rung = await stream.get(other["streamUrl"].replace("master.m3u8", "r1/index.m3u8"))
            assert rung.status_code == 200
            await stopSession(api, session)
            await stopSession(api, other)
    await setProfile(pool, viewer, remote_max_quality="original")


async def test_remote_sessions_share_the_bandwidth_budget(pool, library, viewer, tmp_path):
    await pool.execute(
        "INSERT INTO app_settings (key, value, value_type, category, is_encrypted) VALUES ($1, '10', 'string', 'playback', FALSE) "
        "ON CONFLICT (key) DO UPDATE SET value = '10'",
        quality.REMOTE_BANDWIDTH_KEY,
    )
    try:
        async with streamService(tmp_path, streamHardware()):
            async with apiAs(viewer, PLAY_ALL, REMOTE) as api:
                first = await startSession(api, library["sdr"])
                assert first["quality"]["cap"]["source"] == "bandwidth"
                assert first["quality"]["cap"]["maxBitrate"] == 10_000_000
                second = await startSession(api, library["sdr"])
                assert 5_000_000 <= second["quality"]["cap"]["maxBitrate"] < 10_000_000
                await stopSession(api, first)
                await stopSession(api, second)
                third = await startSession(api, library["sdr"])
                assert third["quality"]["cap"]["maxBitrate"] == 10_000_000
                await stopSession(api, third)
    finally:
        await pool.execute("DELETE FROM app_settings WHERE key = $1", quality.REMOTE_BANDWIDTH_KEY)


async def test_always_sdr_tone_maps_on_an_hdr_screen_and_the_player_can_override_it(pool, library, viewer, tmp_path):
    await setProfile(pool, viewer, hdr_mode="alwaysSdr", tone_mapping="reinhard")
    try:
        async with streamService(tmp_path, streamHardware()) as stream:
            async with apiAs(viewer, PLAY_ALL) as api:
                session = await startSession(api, library["hdr"], HDR_SCREEN)
                assert session["method"] == "transcode" and session["quality"]["toneMap"]
                assert session["quality"]["toneMapMethod"] == "reinhard"
                video = ffprobe(await variantFile(stream, session, "v", tmp_path))
                assert video["color_transfer"] == "bt709"
                await stopSession(api, session)
                kept = await startSession(api, library["hdr"], HDR_SCREEN, hdrMode="auto")
                assert kept["method"] == "direct"
                await stopSession(api, kept)
    finally:
        await setProfile(pool, viewer, hdr_mode="auto", tone_mapping="auto")


@pytest.mark.skipif(not vulkanWorks(), reason="libplacebo has no Vulkan device here")
async def test_dolby_vision_profile_5_converts_with_its_rpu_applied(library, viewer, tmp_path):
    published = streamHardware(dolbyVision=True)
    published.kind, published.encoders = "nvidia", {"hevc_nvenc", "h264_nvenc"}
    async with streamService(tmp_path, streamHardware(dolbyVision=True), published) as stream:
        async with apiAs(viewer, PLAY_ALL) as api:
            sdr = await startSession(api, library["dv5"])
            assert sdr["method"] == "transcode" and sdr["quality"]["dolbyVisionReshape"]
            assert sdr["quality"]["source"]["dolbyVisionProfile"] == 5
            path = await variantFile(stream, sdr, "v", tmp_path)
            assert ffprobe(path)["codec_name"] == "h264"
            pixel = rgbFrame(path, 640, 360)
            barWidth = 640 // 7
            red, green, blue = (pixel(index * barWidth + barWidth // 2, 90) for index in (1, 2, 3))
            assert red[0] > 120 and red[0] > 3 * max(red[1], red[2]), red
            assert green[1] > 120 and green[1] > 3 * max(green[0], green[2]), green
            assert blue[2] > 120 and blue[2] > 2 * max(blue[0], blue[1]), blue
            await stopSession(api, sdr)

            hdr10 = await startSession(api, library["dv5"], HDR_SCREEN)
            assert "This screen can't show Dolby Vision, so the video is converted to HDR10." in hdr10["reasons"]
            (tmp_path / "hdr10").mkdir()
            video = ffprobe(await variantFile(stream, hdr10, "v", tmp_path / "hdr10"))
            assert video["codec_name"] == "hevc" and video["color_transfer"] == "smpte2084"
            assert video["pix_fmt"] == "yuv420p10le"
            await stopSession(api, hdr10)


@pytest.mark.skipif(not vulkanWorks(), reason="libplacebo has no Vulkan device here")
async def test_preview_shows_plain_and_tone_mapped_halves(library, viewer, tmp_path):
    async with apiAs(viewer, PLAY_ALL) as api:
        # Sessions probe the files, so their rows exist. They end at once so they hold no conversion slot.
        for key in ("hdr", "dv5"):
            await stopSession(api, await startSession(api, library[key]))
        files = (await api.get("/playback/hdr-files")).json()
        byTitle = {entry["title"]: entry for entry in files}
        assert byTitle["Quality dv5"]["dolbyVisionProfile"] == 5 and byTitle["Quality hdr"]["hdrType"] == "HDR10"
        assert "Quality sdr" not in byTitle
        response = await api.get(
            "/playback/hdr-preview", params={"fileId": byTitle["Quality dv5"]["fileId"], "position": 1}
        )
        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == "image/png"
        path = tmp_path / "preview.png"
        path.write_bytes(response.content)
        pixel = rgbFrame(str(path), 1280, 360)
        barWidth = 640 // 7
        plain, mapped = pixel(barWidth + barWidth // 2, 90), pixel(640 + barWidth + barWidth // 2, 90)
        assert mapped[0] > 3 * max(mapped[1], mapped[2]), mapped
        assert not plain[0] > 3 * max(plain[1], plain[2]), plain
        curve = await api.get(
            "/playback/hdr-preview",
            params={"fileId": byTitle["Quality hdr"]["fileId"], "toneMapping": "bt.2390"},
        )
        assert curve.status_code == 200 and curve.headers["x-tone-mapping"] == "bt.2390"
        sdrFile = await api.get("/playback/hdr-preview", params={"fileId": 0})
        assert sdrFile.status_code == 404
    async with apiAs(viewer, ["music.play"]) as api:
        assert (await api.get("/playback/hdr-files")).json() == []


async def test_options_and_the_remote_bandwidth_setting(viewer):
    client = await getCacheClient()
    await client.set(limits.STREAM_HARDWARE_KEY, json.dumps(streamHardware(dolbyVision=True).toDict()))
    try:
        async with apiAs(viewer, PLAY_ALL) as api:
            options = (await api.get("/playback/quality-options")).json()
        assert [mode["value"] for mode in options["hdrModes"]] == ["auto", "alwaysSdr", "preferHdr"]
        assert [entry["value"] for entry in options["toneMappings"]] == ["auto", "hable", "mobius", "reinhard"]
        assert options["toneMappings"][0]["description"] == "Hable on this server"
        assert options["dolbyVision"] == fh.DOLBY_VISION_SOFTWARE
        assert [level["label"] for level in options["qualityLevels"]][:3] == ["Original", "4K", "1440p"]
    finally:
        await client.delete(limits.STREAM_HARDWARE_KEY)
    async with apiAs(viewer, ["system.admin"]) as api:
        assert (await api.put(f"/settings/{quality.REMOTE_BANDWIDTH_KEY}", json={"value": "-3"})).status_code == 400
        saved = await api.put(f"/settings/{quality.REMOTE_BANDWIDTH_KEY}", json={"value": " 25 "})
        assert saved.status_code == 200, saved.text
        assert (await api.get(f"/settings/{quality.REMOTE_BANDWIDTH_KEY}")).json()["value"] == "25"
        assert (await api.put(f"/settings/{quality.REMOTE_BANDWIDTH_KEY}", json={"value": "0"})).status_code == 200
