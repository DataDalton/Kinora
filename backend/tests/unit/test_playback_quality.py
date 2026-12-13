"""HDR modes, Dolby Vision plans, tone mapping curves, quality caps and the adaptive ladder."""

import pytest

from app.core import client_addresses
from app.services import ffmpeg_hardware as fh
from app.services.playback import decision as d
from app.services.playback import quality, segments
from app.services.playback.decision import DeviceCapabilities, decidePlayback, planHdr
from app.stream import service as streamService
from tests.helpers import dolby_vision

CHROME = {
    "videoCodecs": ["h264", "hevc", "av1"],
    "audioCodecs": ["aac", "opus"],
    "containers": ["mp4", "webm"],
    "mse": True,
    "hdr": {"hdr10": False, "hlg": False, "dolbyVision": False},
    "hdrDecode": {"hdr10": True, "hlg": True, "dolbyVision": False},
    "maxHeight": 2160,
}
HDR_SCREEN = {**CHROME, "hdr": {"hdr10": True, "hlg": True, "dolbyVision": False}}


def row(hdrType="SDR", height=1080, bitRate=8_000_000, dvProfile=None, compat=None, codec="hevc", pixFmt=None):
    return {
        "file_path": "/media/film.mp4",
        "hdr_type": hdrType,
        "dv_profile": dvProfile,
        "dv_bl_compat_id": compat,
        "bit_rate": bitRate,
        "duration_seconds": 600,
        "streams": [
            {
                "type": "video",
                "index": 0,
                "codec": codec,
                "width": height * 16 // 9,
                "height": height,
                "pixFmt": pixFmt or ("yuv420p10le" if hdrType != "SDR" else "yuv420p"),
            },
            {"type": "audio", "index": 1, "codec": "aac", "channels": 2},
        ],
    }


def decide(source, caps=CHROME, **options):
    audio = source["streams"][1]
    options.setdefault("hardwareEncodes", {"h264", "hevc", "av1"})
    return decidePlayback(source, audio, None, DeviceCapabilities.fromDict(caps), **options)


# HDR modes


def test_hdr_modes_change_what_the_screen_counts_as():
    caps = DeviceCapabilities.fromDict(CHROME)
    assert caps.withHdrMode("auto") is caps
    preferred = caps.withHdrMode("preferHdr")
    assert preferred.hdr10 and preferred.hlg and not preferred.dolbyVision
    sdr = DeviceCapabilities.fromDict(HDR_SCREEN).withHdrMode("alwaysSdr")
    assert not (sdr.hdr10 or sdr.hlg or sdr.dolbyVision)


def test_always_sdr_tone_maps_on_an_hdr_screen_with_the_profile_reason():
    chosen = decide(row("HDR10"), HDR_SCREEN, hdrMode="alwaysSdr", toneMapMethod="mobius")
    assert chosen.method == d.METHOD_TRANSCODE and chosen.toneMap
    assert chosen.toneMapMethod == "mobius"
    assert "This profile plays HDR video in standard dynamic range, so the video is converted." in chosen.reasons
    assert decide(row("HDR10"), HDR_SCREEN).method == d.METHOD_DIRECT


def test_prefer_hdr_keeps_hdr_the_browser_decodes_on_an_sdr_screen():
    assert decide(row("HDR10"), CHROME).toneMap
    kept = decide(row("HDR10"), CHROME, hdrMode="preferHdr")
    assert kept.method == d.METHOD_DIRECT and not kept.toneMap


def test_the_tone_mapping_curve_is_kept_only_when_tone_mapping():
    assert decide(row("SDR", height=2160), CHROME, maxHeight=1080, toneMapMethod="hable").toneMapMethod is None


# Dolby Vision


def test_profile_5_is_reshaped_to_hdr10_on_an_hdr10_screen():
    caps = DeviceCapabilities.fromDict(HDR_SCREEN)
    plan = planHdr("DV", 5, 0, caps, dolbyVisionReshape=True)
    assert plan.dolbyVisionReshape and not plan.toneMap
    chosen = decide(row("DV", dvProfile=5, compat=0), HDR_SCREEN, dolbyVisionReshape=True)
    assert chosen.method == d.METHOD_TRANSCODE
    assert chosen.dolbyVisionReshape and not chosen.toneMap and chosen.videoCodec in ("hevc", "av1")
    assert "This screen can't show Dolby Vision, so the video is converted to HDR10." in chosen.reasons


def test_profile_5_is_reshaped_and_tone_mapped_on_an_sdr_screen():
    chosen = decide(row("DV", dvProfile=5, compat=0), CHROME, dolbyVisionReshape=True)
    assert chosen.dolbyVisionReshape and chosen.toneMap and chosen.toneMapSource == "DV"


def test_profile_5_without_a_vulkan_device_says_its_colors_are_wrong():
    chosen = decide(row("DV", dvProfile=5, compat=0), CHROME)
    assert chosen.toneMap and not chosen.dolbyVisionReshape
    assert any("wrong colors" in reason for reason in chosen.reasons)


def test_profile_5_reshaped_into_h264_is_tone_mapped():
    caps = {**HDR_SCREEN, "videoCodecs": ["h264"]}
    chosen = decide(row("DV", dvProfile=5, compat=0, codec="hevc"), caps, dolbyVisionReshape=True)
    assert chosen.videoCodec == "h264" and chosen.toneMap and chosen.dolbyVisionReshape


@pytest.mark.parametrize("profile,compat", [(8, 1), (7, 6)])
def test_profiles_7_and_8_strip_the_rpu_on_hdr10_and_tone_map_the_base_layer_on_sdr(profile, compat):
    stripped = planHdr("DV", profile, compat, DeviceCapabilities.fromDict(HDR_SCREEN), dolbyVisionReshape=True)
    assert stripped.stripDolbyVision and not stripped.toneMap and not stripped.dolbyVisionReshape
    mapped = planHdr("DV", profile, compat, DeviceCapabilities.fromDict(CHROME), dolbyVisionReshape=True)
    assert mapped.toneMap and mapped.sourceHdrType == "HDR10" and not mapped.dolbyVisionReshape


def test_hlg_and_hdr10_plus_pass_through_on_hdr_screens_and_tone_map_on_sdr():
    for kind in ("HLG", "HDR10+"):
        assert not planHdr(kind, None, None, DeviceCapabilities.fromDict(HDR_SCREEN)).toneMap
        assert planHdr(kind, None, None, DeviceCapabilities.fromDict(CHROME)).toneMap


# ffmpeg arguments


def softwareDolbyVision(kind="nvidia"):
    hw = fh.assumedHardware(kind)
    hw.toneMapFilter = "lut3d"
    hw.filters |= {"lut3d", "zscale", "tonemap"}
    hw.dolbyVisionFilter = fh.DOLBY_VISION_SOFTWARE
    hw.vulkanDevice = "0"
    return hw


def videoArgs(hw, **options):
    values = dict(
        sourceCodec="hevc",
        sourceHdrType="DV",
        sourcePixFmt="yuv420p10le",
        targetCodec="h264",
        targetHeight=1080,
        targetBitrate=8_000_000,
        toneMap=True,
        keyframeSeconds=6,
        dolbyVisionReshape=True,
    )
    values.update(options)
    return fh.buildVideoArgs(hw, **values)


def test_software_vulkan_dolby_vision_feeds_nvenc_from_system_memory(monkeypatch):
    monkeypatch.setattr(fh, "toneMapLutPath", lambda transfer="", method=None, create=True: f"/luts/{method}.cube")
    args = videoArgs(softwareDolbyVision(), toneMapMethod="reinhard")
    assert args.inputArgs[:4] == ["-init_hw_device", "vulkan=vk:0", "-filter_hw_device", "vk"]
    assert "cu" not in args.inputArgs[args.inputArgs.index("-filter_hw_device") + 1 :][:1]
    chain = args.filterArgs[1].split(",")
    assert chain[:2] == [fh.DOLBY_VISION_TAGS, "scale_cuda=w=-2:h=1080"]
    assert chain[2:4] == ["hwdownload", "format=p010le"]
    assert chain[4] == fh.DOLBY_VISION_TO_HDR10.split(",")[0]
    assert "lut3d=file=/luts/reinhard.cube:interp=tetrahedral" in chain
    assert "hwupload" not in chain and chain[-1] == "format=nv12"
    assert args.encoderArgs[1] == "h264_nvenc"


def test_dolby_vision_to_hdr10_keeps_ten_bits_and_tags_the_output():
    args = videoArgs(softwareDolbyVision(), targetCodec="hevc", toneMap=False)
    chain = args.filterArgs[1].split(",")
    assert chain[-1] == "format=p010le" and "lut3d" not in args.filterArgs[1]
    assert args.encoderArgs[1] == "hevc_nvenc"
    position = args.encoderArgs.index("-color_trc")
    assert args.encoderArgs[position + 1] == "smpte2084"


def test_software_vulkan_dolby_vision_moves_vaapi_encodes_to_the_cpu():
    args = videoArgs(softwareDolbyVision("intel"), targetCodec="hevc", toneMap=False)
    assert args.encoderArgs[1] == "libx265"
    assert args.encoderArgs[args.encoderArgs.index("-dolbyvision") + 1] == "0"


def test_dolby_vision_reshape_needs_a_filter_and_a_dolby_vision_source():
    hw = softwareDolbyVision()
    assert fh.DOLBY_VISION_TO_HDR10 not in videoArgs(hw, sourceHdrType="HDR10").filterArgs[1]
    hw.dolbyVisionFilter = None
    assert fh.DOLBY_VISION_TO_HDR10 not in videoArgs(hw).filterArgs[1]


def test_libplacebo_tone_mapping_names_the_curve_and_leaves_the_rpu_alone():
    hw = fh.assumedHardware("nvidia")
    args = videoArgs(hw, sourceHdrType="HDR10", dolbyVisionReshape=False, toneMapMethod="spline")
    assert "tonemapping=spline" in args.filterArgs[1] and "apply_dolbyvision=0" in args.filterArgs[1]
    fallback = videoArgs(hw, sourceHdrType="HDR10", dolbyVisionReshape=False, toneMapMethod="nonsense")
    assert "tonemapping=bt.2390" in fallback.filterArgs[1]


def test_tone_mapping_curves_by_filter():
    assert fh.toneMapMethods("lut3d")[0] == "hable"
    assert fh.resolveToneMapMethod("lut3d", "bt.2390") == "hable"
    assert fh.resolveToneMapMethod("tonemap_opencl", "bt.2390") == "hable"
    assert fh.resolveToneMapMethod("tonemap_vaapi", "hable") is None


def test_tonemap_opencl_only_names_curves_upstream_ffmpeg_accepts():
    # The values of tonemap_opencl's tonemap option in upstream FFmpeg.
    accepted = {"none", "linear", "gamma", "clip", "reinhard", "hable", "mobius"}
    hw = fh.assumedHardware("intel")
    hw.toneMapFilter = "tonemap_opencl"
    for requested in (None, *fh.ALL_TONE_MAP_METHODS):
        args = videoArgs(hw, sourceHdrType="HDR10", dolbyVisionReshape=False, toneMapMethod=requested)
        chain = next(arg for arg in args.filterArgs if "tonemap_opencl=" in arg)
        curve = chain.split("tonemap_opencl=")[1].split(":tonemap=")[1].split(":")[0]
        assert curve in accepted, requested


def test_each_curve_has_its_own_lookup_table(tmp_path, monkeypatch):
    monkeypatch.setenv("KINORA_TONEMAP_DIR", str(tmp_path))
    assert fh.toneMapLutPath(create=False).endswith(f"tonemap-pq-{fh.TONE_MAP_LUT_SIZE}.cube")
    assert fh.toneMapLutPath(method="mobius", create=False).endswith(f"tonemap-pq-mobius-{fh.TONE_MAP_LUT_SIZE}.cube")
    assert fh.toneMapLutPath("arib-std-b67", "bt.2390", create=False).endswith(
        f"tonemap-hlg-{fh.TONE_MAP_LUT_SIZE}.cube"
    )


def test_hardware_info_keeps_the_dolby_vision_route():
    hw = softwareDolbyVision()
    restored = fh.HardwareInfo.fromDict(hw.toDict())
    assert restored.dolbyVisionFilter == fh.DOLBY_VISION_SOFTWARE and restored.vulkanDevice == "0"
    assert fh.softwareOnly(hw).dolbyVisionFilter == fh.DOLBY_VISION_SOFTWARE


# Quality caps


PROFILE = {"name": "Kim", "max_quality": "original", "remote_max_quality": "720"}


def test_local_addresses(monkeypatch):
    # The gateways come from this container's routes, and a test container's own gateway can be
    # any private address, so the test fixes them.
    monkeypatch.setattr(client_addresses, "dockerGateways", lambda: frozenset({"172.18.0.1"}))
    for address in ("192.168.1.20", "10.0.0.5", "172.20.0.9", "127.0.0.1", "::1", "fe80::1", None):
        assert quality.isLocalAddress(address), address
    assert not quality.isLocalAddress("172.18.0.1")
    assert not quality.isLocalAddress("8.8.8.8")
    assert not quality.isLocalAddress("2606:4700:4700::1111")


def test_remote_caps_apply_only_away_from_home():
    assert quality.sessionLimit(PROFILE, remote=False).source is None
    limit = quality.sessionLimit(PROFILE, remote=True)
    assert (limit.maxHeight, limit.maxBitrate, limit.source) == (720, 6_000_000, quality.SOURCE_REMOTE)
    assert limit.reasons == ["Kim plays at most 720p away from home."]


def test_the_strictest_cap_wins_and_names_its_reason_first():
    limit = quality.sessionLimit({**PROFILE, "max_quality": "1080"}, True, remoteBudget=4_000_000)
    assert limit.maxHeight == 720 and limit.maxBitrate == 4_000_000
    assert limit.source == quality.SOURCE_BANDWIDTH
    assert limit.reasons[0].startswith("The server shares its upload")
    picked = quality.sessionLimit(PROFILE, True, requestedHeight=480)
    assert picked.source == quality.SOURCE_PLAYER and picked.maxHeight == 480


def test_caps_convert_only_sources_above_them():
    limit = quality.sessionLimit(PROFILE, remote=True)
    small = decide(
        row("SDR", height=720, bitRate=3_000_000, codec="h264"), maxHeight=limit.maxHeight, maxBitrate=limit.maxBitrate
    )
    assert small.method == d.METHOD_DIRECT
    large = decide(row("SDR", height=1080, codec="h264"), maxHeight=limit.maxHeight, maxBitrate=limit.maxBitrate)
    assert large.method == d.METHOD_TRANSCODE and large.targetHeight == 720


def test_remote_bandwidth_setting_values():
    assert quality.validateRemoteBandwidth(" 25 ") == "25"
    assert quality.validateRemoteBandwidth("12.5") == "12.5"
    for bad in ("-1", "lots"):
        with pytest.raises(ValueError):
            quality.validateRemoteBandwidth(bad)


class FakePipe:
    def __init__(self, client):
        self.client, self.calls = client, []

    def exists(self, key):
        self.calls.append(key)

    async def execute(self):
        return [int(key in self.client.live) for key in self.calls]


class FakeClient:
    def __init__(self, bitrates, live):
        self.hash, self.live = dict(bitrates), set(live)

    async def hgetall(self, key):
        return dict(self.hash)

    def pipeline(self):
        return FakePipe(self)

    async def hdel(self, key, *names):
        for name in names:
            self.hash.pop(name, None)


class FakeConn:
    def __init__(self, value):
        self.value = value

    async def fetchval(self, query, *args):
        return self.value


async def test_the_remote_budget_is_what_others_leave_and_at_least_an_even_share():
    from app.services.playback import records

    client = FakeClient(
        {"a": "8000000", "b": "4000000", "gone": "9000000"}, {records.sessionKey("a"), records.sessionKey("b")}
    )
    assert await quality.remoteBudget(client, FakeConn("20")) == 8_000_000
    assert "gone" not in client.hash
    assert await quality.remoteBudget(client, FakeConn("12")) == 4_000_000
    assert await quality.remoteBudget(client, FakeConn("0")) is None


# Ladder


def converted(height=1080, targetHeight=None, bitrate=5_000_000):
    chosen = d.PlaybackDecision(method=d.METHOD_TRANSCODE, streamType=d.STREAM_HLS)
    chosen.videoAction, chosen.videoCodec = "convert", "h264"
    chosen.targetHeight, chosen.targetBitrate = targetHeight, bitrate
    return chosen


VIDEO_4K = {"width": 3840, "height": 2160}


def test_remote_conversions_get_up_to_two_lower_rungs():
    limit = quality.sessionLimit({**PROFILE, "remote_max_quality": "2160"}, remote=True, remoteBudget=10_000_000)
    rungs = quality.ladderRungs(converted(targetHeight=None, bitrate=9_000_000), VIDEO_4K, limit)
    assert [(rung["name"], rung["targetHeight"]) for rung in rungs] == [("r1", 1080), ("r2", 720)]
    assert rungs[0]["targetBitrate"] < 9_000_000 and rungs[1]["targetBitrate"] < rungs[0]["targetBitrate"]
    small = quality.ladderRungs(converted(targetHeight=720, bitrate=3_000_000), VIDEO_4K, limit)
    assert [rung["targetHeight"] for rung in small] == [480]


def test_no_ladder_at_home_for_a_picked_quality_or_a_copied_video():
    remote = quality.sessionLimit(PROFILE, remote=True)
    assert quality.ladderRungs(converted(), VIDEO_4K, quality.sessionLimit(PROFILE, remote=False)) == []
    assert quality.ladderRungs(converted(), VIDEO_4K, quality.sessionLimit(PROFILE, True, requestedHeight=480)) == []
    copied = converted()
    copied.videoAction = "copy"
    assert quality.ladderRungs(copied, VIDEO_4K, remote) == []


def test_a_rung_record_changes_only_the_output_size():
    record = {
        "playSessionId": "x",
        "decision": {"targetHeight": 720, "targetBitrate": 4, "toneMap": True},
        "ladder": [1],
    }
    rung = quality.rungRecord(record, {"name": "r1", "targetHeight": 480, "targetBitrate": 2})
    assert rung["decision"] == {"targetHeight": 480, "targetBitrate": 2, "toneMap": True}
    assert rung["rung"] == "r1" and "ladder" not in rung and record["decision"]["targetHeight"] == 720


def test_ladder_playlist_lists_every_variant_highest_first():
    body = segments.ladderPlaylist([("v", 5_000_000, 1280, 720), ("r1", 2_000_000, 854, 480)], "tok")
    lines = body.splitlines()
    assert lines[3] == "#EXT-X-STREAM-INF:BANDWIDTH=5000000,RESOLUTION=1280x720"
    assert lines[4] == "v/index.m3u8?t=tok" and lines[6] == "r1/index.m3u8?t=tok"


# Test material


def test_the_profile_5_rpu_carries_its_crc_and_terminator():
    rpu = dolby_vision.profile5Rpu()
    assert rpu[:3] == bytes([0x7C, 0x01, 0x19]) and rpu.endswith(b"\x80")
    assert dolby_vision.crc32Mpeg2(b"123456789") == 0x0376E6E7
    assert dolby_vision.escapeEmulation(b"\x00\x00\x01\x00\x00\x00") == b"\x00\x00\x03\x01\x00\x00\x03\x00"


# Stream service rungs


async def test_rungs_share_renditions_across_sessions_and_read_through_the_session(tmp_path):
    from tests.unit.test_stream_renditions import makeRecord, makeService

    media = tmp_path / "movie.mkv"
    media.write_bytes(b"not really a movie")
    service = makeService(tmp_path)
    ladder = [{"name": "r1", "targetHeight": 480, "targetBitrate": 1_500_000}]
    records = [makeRecord(media, videoAction="convert", targetHeight=720, targetBitrate=3_000_000) for _ in range(2)]
    first, second = (streamService.PlaySession(service, {**record, "ladder": ladder}) for record in records)
    assert first.rung("r9") is None
    rungA, rungB = first.rung("r1"), second.rung("r1")
    assert rungA is first.rung("r1")
    assert rungA.record["decision"]["targetHeight"] == 480
    assert rungA.record["playSessionId"] == first.playSessionId
    assert await rungA.hls() is await rungB.hls()
    assert await rungA.hls() is not await first.hls()
    rungA.inputPath()
    assert rungA.fd == first.fd and first.fd is not None and rungB.fd != rungA.fd
    master = await service.serveMaster(first, "tok")
    lines = master.body.decode().splitlines()
    assert [line for line in lines if not line.startswith("#")] == ["v/index.m3u8?t=tok", "r1/index.m3u8?t=tok"]
    assert "RESOLUTION=854x480" in lines[5]
    await first.close()
    assert first.fd is None and first.rungs == {}
    await second.close()


async def test_switching_rungs_stops_the_run_only_the_session_used(tmp_path):
    from tests.unit.test_stream_renditions import makeRecord, makeService

    media = tmp_path / "movie.mkv"
    media.write_bytes(b"x")
    service = makeService(tmp_path)
    ladder = [{"name": "r1", "targetHeight": 480, "targetBitrate": 1_500_000}]
    session = streamService.PlaySession(service, {**makeRecord(media, videoAction="convert"), "ladder": ladder})
    rendition = await session.hls()
    stopped = []

    class Job:
        viewers = {session}
        parent = None

        def halt(self):
            pass

        async def stop(self):
            stopped.append(self)

    job = Job()
    rendition.jobs.append(job)
    session.job = job
    await service.switchRung(session, "r1")
    assert stopped == [job] and session.currentRung == "r1"
    await service.switchRung(session, "r1")
    assert stopped == [job]
    await session.close()


def test_software_dolby_vision_converts_4k_at_1080p():
    hw = softwareDolbyVision()
    assert quality.dolbyVisionMaxHeight(hw) == 1080
    hw.dolbyVisionFilter = fh.DOLBY_VISION_GPU
    assert quality.dolbyVisionMaxHeight(hw) is None
    source = row("DV", height=2160, dvProfile=5, compat=0)
    chosen = decide(source, CHROME, dolbyVisionReshape=True, dolbyVisionMaxHeight=1080)
    assert chosen.targetHeight == 1080
    assert any("software Vulkan device" in reason for reason in chosen.reasons)
    capped = decide(source, CHROME, dolbyVisionReshape=True, dolbyVisionMaxHeight=1080, maxHeight=720)
    assert capped.targetHeight == 720 and not any("software Vulkan" in reason for reason in capped.reasons)
