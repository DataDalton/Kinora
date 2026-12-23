"""Argument construction for GPU and CPU video conversion, and the hardware detection cache."""

from dataclasses import replace

import pytest

from app.benchmarks import runner
from app.services import ffmpeg_hardware as fh
from app.services import transcoding

HDR_SOURCE = {"sourceCodec": "hevc", "sourceHdrType": "HDR10", "sourcePixFmt": "yuv420p10le"}
SDR_SOURCE = {"sourceCodec": "h264", "sourceHdrType": "SDR", "sourcePixFmt": "yuv420p"}


def videoArgs(hw, *, targetCodec="h264", targetHeight=None, toneMap=False, keyframeSeconds=6, source=HDR_SOURCE):
    return fh.buildVideoArgs(
        hw,
        **source,
        targetCodec=targetCodec,
        targetHeight=targetHeight,
        targetBitrate=4_000_000,
        toneMap=toneMap,
        keyframeSeconds=keyframeSeconds,
    )


def chain(args) -> list[str]:
    return args.filterArgs[1].split(",") if args.filterArgs else []


def encoderOf(args) -> str:
    return args.encoderArgs[args.encoderArgs.index("-c:v") + 1]


# NVIDIA


@pytest.mark.parametrize("targetHeight", [None, 720])
@pytest.mark.parametrize("toneMap", [False, True])
def test_nvidia_keeps_frames_on_the_gpu(targetHeight, toneMap):
    args = videoArgs(fh.assumedHardware("nvidia"), targetHeight=targetHeight, toneMap=toneMap)
    # libplacebo runs on a Vulkan device derived from the CUDA one, so both are the same card.
    filterDevice = ["-init_hw_device", "vulkan=vk@cu", "-filter_hw_device", "vk"] if toneMap else []
    assert args.inputArgs == [
        "-init_hw_device",
        "cuda=cu:0",
        *(filterDevice or ["-filter_hw_device", "cu"]),
        "-hwaccel",
        "cuda",
        "-hwaccel_device",
        "cu",
        "-hwaccel_output_format",
        "cuda",
    ]
    filters = chain(args)
    assert encoderOf(args) == "h264_nvenc"
    assert any(f.startswith("scale_cuda=w=-2:h=720") for f in filters) == bool(targetHeight)
    # libplacebo takes NVIDIA frames from system memory, so tone mapping downloads them once.
    assert (fh.LIBPLACEBO_FROM_MEMORY in filters) == toneMap
    upload = "hwupload=derive_device=cuda" if toneMap else "hwupload"
    assert ("hwdownload" in filters) == toneMap and (upload in filters) == toneMap
    if not toneMap:
        # H.264 is 8-bit, so the 10-bit source is converted on the GPU.
        assert any("scale_cuda" in f and "format=nv12" in f for f in filters)
    assert ("-color_trc" in args.encoderArgs) == toneMap


def test_nvidia_uploads_a_source_it_cannot_decode():
    hw = replace(fh.assumedHardware("nvidia"), decoders={"h264"})
    args = videoArgs(hw, targetHeight=480, toneMap=True)
    assert "-hwaccel" not in args.inputArgs
    assert chain(args)[:3] == ["format=p010le", "hwupload=derive_device=cuda", "scale_cuda=w=-2:h=480"]


def test_nvidia_tone_maps_with_libplacebo_from_system_memory():
    filters = chain(videoArgs(fh.assumedHardware("nvidia"), targetHeight=720, toneMap=True))
    assert filters == [
        "scale_cuda=w=-2:h=720",
        "hwdownload",
        "format=p010le",
        fh.LIBPLACEBO_FROM_MEMORY,
        "format=nv12",
        "hwupload=derive_device=cuda",
    ]


@pytest.mark.parametrize("device", ["0", "1"])
def test_nvidia_libplacebo_runs_on_the_card_that_decodes_and_encodes(device):
    args = videoArgs(fh.assumedHardware("nvidia", device), targetHeight=720, toneMap=True)
    inputs = args.inputArgs
    assert inputs.index(f"cuda=cu:{device}") < inputs.index("vulkan=vk@cu")
    assert "vulkan=vk" not in inputs
    assert inputs[inputs.index("-filter_hw_device") + 1] == "vk"


def test_nvidia_tone_maps_on_the_cpu_without_libplacebo():
    hw = replace(fh.assumedHardware("nvidia"), toneMapFilter="zscale+tonemap")
    args = videoArgs(hw, targetHeight=720, toneMap=True)
    filters = chain(args)
    assert "vulkan=vk" not in args.inputArgs
    assert filters[0] == "scale_cuda=w=-2:h=720"
    assert filters[1:3] == ["hwdownload", "format=p010le"]
    assert filters[3].startswith("zscale=tin=smpte2084")
    assert filters[-2:] == ["format=nv12", "hwupload"]


def test_a_codec_the_gpu_cannot_encode_falls_back_to_software():
    hw = fh.assumedHardware("nvidia")
    hw.encoders.discard("av1_nvenc")
    args = videoArgs(hw, targetCodec="av1", targetHeight=720)
    assert encoderOf(args) == "libsvtav1"
    filters = chain(args)
    assert filters[0] == "scale_cuda=w=-2:h=720"
    assert filters[1:3] == ["hwdownload", "format=p010le"]
    # AV1 keeps the 10-bit depth when nothing is tone mapped.
    assert filters[-1] == "format=yuv420p10le"


# Intel and AMD


@pytest.mark.parametrize("targetHeight", [None, 1080])
@pytest.mark.parametrize("toneMap", [False, True])
def test_intel_decodes_with_vaapi_and_encodes_with_quick_sync(targetHeight, toneMap):
    args = videoArgs(fh.assumedHardware("intel"), targetHeight=targetHeight, toneMap=toneMap)
    assert args.inputArgs[:6] == [
        "-init_hw_device",
        "vaapi=va:/dev/dri/renderD128",
        "-init_hw_device",
        "qsv=qs@va",
        "-filter_hw_device",
        "va",
    ]
    assert "-hwaccel" in args.inputArgs
    filters = chain(args)
    assert encoderOf(args) == "h264_qsv"
    assert filters[-2:] == ["hwmap=derive_device=qsv", "format=qsv"]
    assert any(f.startswith("scale_vaapi=w=-2:h=1080") for f in filters) == bool(targetHeight)
    assert any(f.startswith("tonemap_opencl=") for f in filters) == toneMap
    assert "hwdownload" not in filters


def test_intel_vaapi_tone_mapping_and_vaapi_encoder():
    hw = replace(fh.assumedHardware("intel"), toneMapFilter="tonemap_vaapi")
    hw.encoders -= {"h264_qsv"}
    args = videoArgs(hw, toneMap=True)
    assert "qsv=qs@va" not in args.inputArgs
    assert encoderOf(args) == "h264_vaapi"
    assert chain(args) == ["tonemap_vaapi=format=nv12:p=bt709:t=bt709:m=bt709", fh.SDR_TONE_MAPPED_TAGS]
    assert args.encoderArgs[args.encoderArgs.index("-rc_mode") + 1] == "VBR"


@pytest.mark.parametrize("targetHeight", [None, 720])
@pytest.mark.parametrize("toneMap", [False, True])
def test_amd_tone_maps_with_libplacebo_through_vulkan(targetHeight, toneMap):
    args = videoArgs(fh.assumedHardware("amd"), targetHeight=targetHeight, toneMap=toneMap)
    filters = chain(args)
    assert encoderOf(args) == "h264_vaapi"
    assert "qsv=qs@va" not in args.inputArgs
    if toneMap:
        start = filters.index("hwdownload")
        assert filters[start + 1] == "format=p010le"
        assert filters[start + 2].startswith("libplacebo=format=yuv420p:tonemapping=bt.2390")
        assert filters[start + 3 :] == ["format=nv12", "hwupload=derive_device=vaapi"]
        assert not any(f.startswith("hwmap") for f in filters)
    else:
        assert not any("libplacebo" in f for f in filters)
    assert any(f.startswith("scale_vaapi=w=-2:h=720") for f in filters) == bool(targetHeight)


@pytest.mark.parametrize("kind", ["intel", "amd"])
def test_libplacebo_on_vaapi_runs_on_a_vulkan_device_derived_from_the_gpu(kind):
    hw = replace(fh.assumedHardware(kind, "/dev/dri/renderD129"), toneMapFilter="libplacebo")
    hw.filters = hw.filters | {"libplacebo"}
    args = videoArgs(hw, targetHeight=1080, toneMap=True)
    inputs = args.inputArgs
    assert inputs[inputs.index("vaapi=va:/dev/dri/renderD129") + 1 :].count("vulkan=vk@va") == 1
    assert inputs[inputs.index("-filter_hw_device") + 1] == "vk"
    assert "hwupload" not in chain(args)
    assert "hwupload=derive_device=vaapi" in chain(args)


def test_a_vaapi_tone_map_keeps_the_vaapi_filter_device():
    args = videoArgs(fh.assumedHardware("intel"), targetHeight=1080, toneMap=True)
    assert "vulkan=vk@va" not in args.inputArgs
    assert args.inputArgs[args.inputArgs.index("-filter_hw_device") + 1] == "va"


@pytest.mark.parametrize("toneMapFilter", ["tonemap_opencl", "tonemap_vaapi"])
def test_a_gpu_tone_map_tags_its_frames_as_bt709_before_the_encoder(toneMapFilter):
    hw = replace(fh.assumedHardware("intel"), toneMapFilter=toneMapFilter)
    filters = chain(videoArgs(hw, targetHeight=1080, toneMap=True))
    tags = filters.index(fh.SDR_TONE_MAPPED_TAGS)
    assert tags > max(i for i, f in enumerate(filters) if f.startswith(toneMapFilter))
    assert filters[tags + 1 :] == ["hwmap=derive_device=qsv", "format=qsv"]


def test_the_tone_map_detection_test_sets_the_same_color_tags_as_playback():
    hw = replace(fh.assumedHardware("intel"), toneMapFilter="tonemap_opencl")
    command = fh._testCommand(
        hw,
        encoder=fh.PASSTHROUGH_ENCODER,
        source=fh.HDR_SOURCE,
        sourceHdrType="HDR10",
        sourcePixFmt="yuv420p10le",
        toneMap=True,
    )
    assert all(arg in command for arg in fh.SDR_COLOR_ARGS)
    assert command.index("-colorspace") < command.index("-c:v")


def test_a_chosen_render_node_reaches_the_device_argument():
    hw = fh.assumedHardware("amd", "/dev/dri/renderD129")
    assert videoArgs(hw).inputArgs[1] == "vaapi=va:/dev/dri/renderD129"


def test_an_encoder_from_another_vendor_is_refused():
    with pytest.raises(ValueError):
        fh.buildPipeline(
            fh.assumedHardware("amd"),
            encoder="h264_nvenc",
            sourceCodec="h264",
            sourceHdrType="SDR",
            sourcePixFmt="yuv420p",
            targetHeight=None,
            toneMap=False,
            eightBitOutput=True,
            ensureFormat=True,
        )


# CPU


@pytest.mark.parametrize("targetHeight", [None, 480])
@pytest.mark.parametrize("toneMap", [False, True])
def test_cpu_scales_and_tone_maps_in_software(targetHeight, toneMap):
    hw = fh.assumedHardware("cpu")
    assert hw.toneMapFilter == "lut3d"
    args = videoArgs(hw, targetHeight=targetHeight, toneMap=toneMap)
    filters = chain(args)
    assert args.inputArgs == []
    assert encoderOf(args) == "libx264"
    assert (filters[0] == "scale=-2:480") == bool(targetHeight)
    assert filters[-1] == "format=yuv420p"
    assert any(f.startswith("lut3d=file=") and "tonemap-pq" in f for f in filters) == toneMap


def test_lookup_table_tone_mapping_converts_matrices_with_swscale_around_a_sixteen_bit_table():
    filters = chain(videoArgs(fh.assumedHardware("cpu"), toneMap=True))
    start = next(i for i, f in enumerate(filters) if f.startswith("scale=in_color_matrix"))
    assert filters[start:] == [
        f"scale=in_color_matrix=bt2020:in_range=tv:out_range=pc:flags={fh.LUT_CHROMA_SCALER}",
        "format=gbrp16le",
        filters[start + 2],
        "setparams=color_primaries=bt709:color_trc=bt709:colorspace=gbr",
        f"scale=out_color_matrix=bt709:out_range=tv:flags={fh.LUT_CHROMA_SCALER}",
        "format=yuv420p",
    ]
    assert filters[start + 2].startswith("lut3d=file=") and filters[start + 2].endswith(":interp=tetrahedral")
    assert not any(f.startswith("zscale") for f in filters)


def test_hlg_sources_use_the_hlg_transfer_in_zscale():
    hw = replace(fh.assumedHardware("cpu"), toneMapFilter="zscale+tonemap")
    source = {**HDR_SOURCE, "sourceHdrType": "HLG"}
    assert chain(videoArgs(hw, toneMap=True, source=source))[0].startswith("zscale=tin=arib-std-b67")


def test_sdr_sources_are_never_tone_mapped():
    args = videoArgs(fh.assumedHardware("nvidia"), toneMap=True, source=SDR_SOURCE)
    assert not any("tonemap" in f for f in chain(args))
    assert "-color_trc" not in args.encoderArgs


def test_without_a_tone_mapping_filter_hdr_is_only_converted_to_8_bit():
    hw = replace(fh.assumedHardware("cpu"), toneMapFilter=None)
    args = videoArgs(hw, toneMap=True)
    assert chain(args) == ["format=yuv420p"]
    assert "-color_trc" not in args.encoderArgs


def test_hevc_keeps_10_bit_without_tone_mapping():
    args = videoArgs(fh.assumedHardware("cpu"), targetCodec="hevc")
    assert encoderOf(args) == "libx265"
    assert chain(args) == ["format=yuv420p10le"]


def test_an_unknown_target_codec_is_refused():
    with pytest.raises(ValueError):
        videoArgs(fh.assumedHardware("cpu"), targetCodec="vp9")


# Keyframes


@pytest.mark.parametrize(
    "kind, targetCodec, expected",
    [
        ("cpu", "h264", ["-sc_threshold", "0"]),
        ("cpu", "hevc", ["-x265-params", "scenecut=0:open-gop=0:keyint=-1"]),
        ("cpu", "av1", ["-svtav1-params", "scd=0:enable-overlays=0"]),
        ("nvidia", "hevc", ["-no-scenecut", "1", "-forced-idr", "1"]),
        ("intel", "av1", ["-forced_idr", "1", "-adaptive_i", "0"]),
        ("amd", "hevc", []),
    ],
)
def test_keyframes_are_forced_on_every_segment_boundary(kind, targetCodec, expected):
    args = videoArgs(fh.assumedHardware(kind), targetCodec=targetCodec, keyframeSeconds=2.5)
    encoder = args.encoderArgs
    assert encoder[encoder.index("-force_key_frames") + 1] == "expr:gte(t,n_forced*2.5)"
    assert int(encoder[encoder.index("-g") + 1]) == fh.LONG_GOP_FRAMES
    text = " ".join(encoder)
    assert " ".join(expected) in text


def test_bitrate_is_capped_with_a_buffer_of_twice_the_rate():
    encoder = videoArgs(fh.assumedHardware("nvidia")).encoderArgs
    assert encoder[encoder.index("-b:v") + 1] == "4000000"
    assert encoder[encoder.index("-maxrate") + 1] == "4000000"
    assert encoder[encoder.index("-bufsize") + 1] == "8000000"


# Detection helpers


def test_listings_from_ffmpeg_7_and_8_parse():
    ffmpeg7 = " T.. = Timeline support\n ------\n ..C libplacebo        N->V       Apply GPU filters\n"
    ffmpeg8 = "Filters:\n  A = Audio input/output\n  ------\n TS aap               AA->A  x\n .. zscale  V->V  y\n"
    encoders = " V..... = Video\n ------\n V....D libx264    libx264 H.264\n"
    assert fh.parseListing(ffmpeg7) == {"libplacebo"}
    assert fh.parseListing(ffmpeg8) == {"aap", "zscale"}
    assert fh.parseListing(encoders) == {"libx264"}


def test_hardware_info_survives_the_cache_round_trip():
    info = fh.assumedHardware("intel")
    info.notes = ["a note"]
    assert fh.HardwareInfo.fromDict(info.toDict()) == info


def test_software_only_keeps_a_software_tone_mapping_filter():
    hw = fh.assumedHardware("nvidia")
    assert hw.toneMapFilter == "libplacebo"
    cpu = fh.softwareOnly(hw)
    assert cpu.kind == "cpu" and cpu.toneMapFilter == "lut3d"
    assert not any(e.endswith("_nvenc") for e in cpu.encoders)


@pytest.mark.parametrize(
    "pixFmt, expected", [("yuv420p", False), ("yuv420p10le", True), ("p010le", True), (None, False)]
)
def test_ten_bit_pixel_formats(pixFmt, expected):
    assert fh.isTenBit(pixFmt) is expected


async def test_detection_runs_once_and_is_cached(monkeypatch):
    calls = []
    stored = {}

    async def probe():
        calls.append(1)
        return fh.HardwareInfo(kind="cpu", encoders={"libx264"}, notes=["No GPU found."])

    async def cacheGet(key):
        return stored.get(key)

    async def cacheSet(key, value, expire):
        stored[key] = value
        return True

    monkeypatch.setattr(fh, "_probeHardware", probe)
    monkeypatch.setattr(fh, "cacheGet", cacheGet)
    monkeypatch.setattr(fh, "cacheSet", cacheSet)
    monkeypatch.setattr(fh, "_cachedInfo", None)
    monkeypatch.setattr(fh, "_detectLock", None)
    fingerprint = ["gpu a"]

    async def hardwareFingerprint():
        return fingerprint[0]

    monkeypatch.setattr(fh, "hardwareFingerprint", hardwareFingerprint)

    first = await fh.detectHardware()
    assert await fh.detectHardware() is first
    assert len(calls) == 1

    # A new process reads the Dragonfly copy instead of testing again.
    monkeypatch.setattr(fh, "_cachedInfo", None)
    assert (await fh.detectHardware()).toDict() == first.toDict()
    assert len(calls) == 1

    await fh.detectHardware(refresh=True)
    assert len(calls) == 2

    # Other hardware or drivers seen by a new process test again.
    fingerprint[0] = "gpu b"
    monkeypatch.setattr(fh, "_cachedInfo", None)
    await fh.detectHardware()
    assert len(calls) == 3


async def test_the_hardware_fingerprint_is_stable_and_follows_the_driver(monkeypatch):
    outputs = {"ffmpeg": (0, "ffmpeg version 8"), "nvidia-smi": (0, "GPU-1, 600.1")}

    async def run(args, timeout=None):
        return outputs[args[0]]

    monkeypatch.setattr(fh, "_run", run)
    monkeypatch.setattr(fh, "renderNodes", lambda: [])
    first = await fh.hardwareFingerprint()
    assert await fh.hardwareFingerprint() == first
    outputs["nvidia-smi"] = (0, "GPU-1, 601.0")
    assert await fh.hardwareFingerprint() != first


async def test_the_hardware_fingerprint_follows_the_installed_packages(monkeypatch, tmp_path):
    async def run(args, timeout=None):
        return 0, "same"

    status = tmp_path / "status"
    status.write_text("Package: intel-media-va-driver-non-free\n")
    monkeypatch.setattr(fh, "_run", run)
    monkeypatch.setattr(fh, "renderNodes", lambda: [])
    monkeypatch.setattr(fh, "DPKG_STATUS", str(status))
    first = await fh.hardwareFingerprint()
    status.write_text("Package: intel-media-va-driver-non-free\n\nPackage: libmfx-gen1.2\n")
    assert await fh.hardwareFingerprint() != first


def test_a_graphics_card_is_tried_before_built_in_graphics():
    builtIn = fh.RenderNode("/dev/dri/renderD128", "intel", True, integrated=True)
    card = fh.RenderNode("/dev/dri/renderD129", "intel", True, integrated=False)
    unknown = fh.RenderNode("/dev/dri/renderD130", "intel", True)
    assert sorted([builtIn, card, unknown], key=fh.gpuPreference) == [card, unknown, builtIn]


def test_more_graphics_memory_wins_between_cards():
    small = fh.RenderNode("/dev/dri/renderD128", "amd", True, integrated=False, memoryBytes=4 << 30)
    large = fh.RenderNode("/dev/dri/renderD129", "amd", True, integrated=False, memoryBytes=16 << 30)
    assert sorted([small, large], key=fh.gpuPreference) == [large, small]


def test_the_vulkan_driver_says_which_gpu_is_built_in():
    # The listing from an Intel Arc A770 next to Arrow Lake graphics.
    output = "\n".join(
        [
            "[Vulkan @ 0x58] GPU listing:",
            "[Vulkan @ 0x58]     0: Intel(R) Arc(tm) A770 Graphics (DG2) (discrete) (0x56a0)",
            "[Vulkan @ 0x58]     1: Intel(R) Graphics (ARL) (integrated) (0x7d67)",
            "[Vulkan @ 0x58]     2: llvmpipe (LLVM 19.1.7, 256 bits) (software) (0x0)",
        ]
    )
    nodes = [
        fh.RenderNode("/dev/dri/renderD128", "intel", True, deviceId=0x7D67),
        fh.RenderNode("/dev/dri/renderD129", "intel", True, deviceId=0x56A0),
        fh.RenderNode("/dev/dri/renderD130", "amd", True, deviceId=0x744C),
    ]
    typed = fh.withGpuTypes(nodes, fh.parseVulkanDevices(output))
    assert [node.integrated for node in typed] == [True, False, None]
    assert [node.path for node in sorted(typed, key=fh.gpuPreference)] == [
        "/dev/dri/renderD129",
        "/dev/dri/renderD130",
        "/dev/dri/renderD128",
    ]


def test_gpu_notes_name_what_runs_on_the_cpu():
    info = fh.assumedHardware("nvidia")
    info.encoders.discard("av1_nvenc")
    info.decoders.discard("av1")
    info.toneMapFilter = "zscale+tonemap"
    notes = fh._gpuNotes(info)
    assert "The GPU cannot encode AV1, so AV1 is encoded on the CPU." in notes
    assert any("cannot decode AV1" in note for note in notes)
    assert any("tone mapping runs on the CPU" in note for note in notes)


# Batch conversion


ffmpeg = transcoding.ffmpeg_service
HDR_STREAM = {"codec_name": "hevc", "pix_fmt": "yuv420p10le", "color_transfer": "smpte2084"}


def batch(profile, kind=None, hardware=None, source=HDR_STREAM, device=None):
    return ffmpeg.build_ffmpeg_command(
        "/in/a.mkv", "/in/a_t.mkv", profile, kind, device, hardware=hardware, source=source
    )


def vf(cmd) -> list[str]:
    return cmd[cmd.index("-vf") + 1].split(",") if "-vf" in cmd else []


def test_batch_nvidia_scales_and_tone_maps_on_the_gpu():
    cmd = batch({"video_codec": "libx264", "resolution": "1080p"}, "nvidia")
    assert cmd[cmd.index("-c:v") + 1] == "h264_nvenc"
    assert cmd.index("-hwaccel") < cmd.index("-i")
    assert "vulkan=vk@cu" in cmd
    assert vf(cmd) == [
        "scale_cuda=w=-2:h=1080",
        "hwdownload",
        "format=p010le",
        fh.LIBPLACEBO_FROM_MEMORY,
        "format=nv12",
        "hwupload=derive_device=cuda",
    ]
    assert cmd[cmd.index("-color_trc") + 1] == "bt709"


def test_batch_hevc_keeps_hdr_and_10_bit():
    cmd = batch({"video_codec": "libx265", "resolution": "1080p"}, "nvidia")
    assert cmd[cmd.index("-c:v") + 1] == "hevc_nvenc"
    assert vf(cmd) == ["scale_cuda=w=-2:h=1080"]
    assert "-color_trc" not in cmd


def test_batch_intel_uses_vaapi_scaling_and_quick_sync():
    cmd = batch({"video_codec": "libx264", "resolution": "720p"}, "intel", source=None, device=1)
    assert "vaapi=va:/dev/dri/renderD129" in cmd
    assert cmd[cmd.index("-c:v") + 1] == "h264_qsv"
    assert vf(cmd) == [
        "format=nv12",
        "hwupload",
        "scale_vaapi=w=-2:h=720:format=nv12:mode=fast",
        "hwmap=derive_device=qsv",
        "format=qsv",
    ]


def test_batch_amd_uploads_once_for_the_encoder():
    cmd = batch({"video_codec": "libx265"}, "amd", source={"codec_name": "mpeg4", "pix_fmt": "yuv420p"})
    assert cmd[cmd.index("-c:v") + 1] == "hevc_vaapi"
    assert "-hwaccel" not in cmd
    assert vf(cmd) == ["format=nv12", "hwupload"]


def test_batch_cpu_tone_maps_hdr_to_h264():
    hw = replace(fh.assumedHardware("cpu"), toneMapFilter="zscale+tonemap")
    cmd = batch({"video_codec": "libx264", "resolution": "480p"}, "cpu", hardware=hw)
    filters = vf(cmd)
    assert filters[0] == "scale=-2:480"
    assert filters[1].startswith("zscale=tin=smpte2084")
    assert filters[-1] == "format=yuv420p"


def test_batch_runs_on_the_cpu_when_the_requested_gpu_is_missing():
    detected = fh.HardwareInfo(kind="cpu", encoders={"libx264", "libx265"}, filters={"scale", "zscale", "tonemap"})
    detected.toneMapFilter = "zscale+tonemap"
    cmd = batch({"video_codec": "libx265", "resolution": "720p"}, "nvidia", hardware=detected)
    assert cmd[cmd.index("-c:v") + 1] == "libx265"
    assert "-hwaccel" not in cmd and "-init_hw_device" not in cmd
    assert vf(cmd) == ["scale=-2:720"]


def test_batch_uses_the_software_encoder_when_the_gpu_lacks_the_codec():
    detected = fh.assumedHardware("nvidia")
    detected.encoders.discard("av1_nvenc")
    cmd = batch({"video_codec": "libaom-av1"}, "nvidia", hardware=detected)
    assert cmd[cmd.index("-c:v") + 1] == "libaom-av1"
    assert vf(cmd) == ["hwdownload", "format=p010le"]


@pytest.mark.parametrize(
    "kind, expected",
    [
        ("nvidia", ["-rc", "vbr", "-cq", "23", "-b:v", "0"]),
        ("intel", ["-global_quality", "23"]),
        ("amd", ["-rc_mode", "CQP", "-global_quality", "23"]),
        ("cpu", ["-crf", "23"]),
    ],
)
def test_batch_crf_becomes_each_encoders_quality_setting(kind, expected):
    cmd = batch({"video_codec": "libx265", "video_quality_mode": "crf", "video_quality_value": 23}, kind)
    start = cmd.index("-c:v") + 2
    assert cmd[start : start + len(expected)] == expected


def test_batch_presets_reach_only_encoders_that_take_them():
    profile = {"video_codec": "libx265", "video_preset": "medium", "tune": "grain"}
    assert "-preset" in batch(profile, "nvidia") and "-tune" not in batch(profile, "nvidia")
    assert "-preset" not in batch(profile, "amd")
    cpu = batch(profile, "cpu")
    assert cpu[cpu.index("-preset") + 1] == "medium" and cpu[cpu.index("-tune") + 1] == "grain"


def test_frame_count_reads_nb_frames_or_duration():
    assert transcoding.framesFromInfo({"streams": [{"codec_type": "video", "nb_frames": "240"}]}) == 240
    stream = {"codec_type": "video", "duration": "10", "r_frame_rate": "24000/1001"}
    assert transcoding.framesFromInfo({"streams": [stream]}) == 239
    assert transcoding.framesFromInfo({"streams": [{"codec_type": "video", "duration": "N/A"}]}) is None


# Compiled GPU kernel caches


def test_an_explicit_kernel_cache_path_is_kept(tmp_path):
    environ = {"CUDA_CACHE_PATH": "/somewhere", "STREAM_CACHE_DIR": str(tmp_path)}
    assert fh.configureKernelCache(environ) == "/somewhere"
    assert environ["CUDA_CACHE_PATH"] == "/somewhere"


def test_the_kernel_cache_goes_to_the_stream_cache_volume(tmp_path):
    environ = {"STREAM_CACHE_DIR": str(tmp_path / "cache"), "HOME": str(tmp_path / "home")}
    folder = fh.configureKernelCache(environ)
    assert folder == str(tmp_path / "cache" / fh.CUDA_KERNELS.folder)
    assert environ["CUDA_CACHE_PATH"] == folder and (tmp_path / "cache" / fh.CUDA_KERNELS.folder).is_dir()


def test_a_writable_home_keeps_the_cuda_drivers_default(tmp_path):
    environ = {"HOME": str(tmp_path), "XDG_CACHE_HOME": str(tmp_path / "xdg")}
    assert fh.configureKernelCache(environ) is None
    assert "CUDA_CACHE_PATH" not in environ


def test_the_intel_kernel_cache_goes_to_the_stream_cache_volume(tmp_path):
    environ = {"STREAM_CACHE_DIR": str(tmp_path / "cache"), "HOME": str(tmp_path / "home")}
    fh.configureKernelCache(environ)
    assert environ["NEO_CACHE_DIR"] == str(tmp_path / "cache" / fh.INTEL_KERNELS.folder)
    assert (tmp_path / "cache" / fh.INTEL_KERNELS.folder).is_dir()


def test_the_intel_kernel_cache_is_a_folder_that_exists_even_with_a_writable_home(tmp_path):
    # Intel's runtime caches only into a folder that already exists, so its default is never kept.
    environ = {"HOME": str(tmp_path), "XDG_CACHE_HOME": str(tmp_path / "xdg")}
    fh.configureKernelCache(environ)
    assert environ["NEO_CACHE_DIR"] == str(tmp_path / "xdg" / fh.INTEL_KERNELS.folder)
    assert (tmp_path / "xdg" / fh.INTEL_KERNELS.folder).is_dir()


def test_an_explicit_intel_kernel_cache_is_kept(tmp_path):
    environ = {"NEO_CACHE_DIR": "/elsewhere", "STREAM_CACHE_DIR": str(tmp_path)}
    fh.configureKernelCache(environ)
    assert environ["NEO_CACHE_DIR"] == "/elsewhere"


def test_a_read_only_home_moves_the_kernel_cache_to_a_writable_folder(tmp_path, monkeypatch):
    readOnly = str(tmp_path / "home")
    real = fh._writableFolder
    monkeypatch.setattr(fh, "_writableFolder", lambda path: not path.startswith(readOnly) and real(path))
    environ = {"HOME": readOnly, "XDG_CACHE_HOME": str(tmp_path / "xdg")}
    assert fh.configureKernelCache(environ) == str(tmp_path / "xdg" / fh.CUDA_KERNELS.folder)


def test_the_kernel_warm_up_runs_only_where_cuda_kernels_exist():
    assert fh.kernelWarmupCommand(fh.assumedHardware("cpu")) is None
    assert fh.kernelWarmupCommand(fh.assumedHardware("intel")) is None
    nvidia = fh.assumedHardware("nvidia")
    assert fh.kernelWarmupCommand(replace(nvidia, filters=nvidia.filters - {"scale_cuda"})) is None
    command = fh.kernelWarmupCommand(nvidia, "/opt/ffmpeg")
    assert command[0] == "/opt/ffmpeg" and "cuda=cu:0" in command
    assert "scale_cuda" in command[command.index("-vf") + 1]
    assert command[command.index("-frames:v") + 1] == "1"


async def test_gpu_tone_maps_are_tested_from_a_gpu_decoded_file_into_the_gpu_encoder(monkeypatch):
    commands = []

    class Tester:
        async def passes(self, command):
            commands.append(command)
            return True

    hw = fh.assumedHardware("intel")
    listed = {"tonemap_opencl", "tonemap_vaapi", "libplacebo", "lut3d", "zscale", "tonemap"}
    monkeypatch.setattr(fh, "toneMapLutPath", lambda *args: "/tmp/table.cube")
    await fh._toneMapCandidates(Tester(), hw, listed, hdrSample="/tmp/hdr10.mkv")
    for command in commands:
        assert command[command.index("-i") + 1] == "/tmp/hdr10.mkv"
        assert "-hwaccel" in command
        assert command[command.index("-c:v") + 1] == "h264_qsv"
        assert all(arg in command for arg in fh.SDR_COLOR_ARGS)


# Subtitle overlay split


def overlaySplit(hw, **target):
    return fh.buildVideoArgs(
        hw,
        **HDR_SOURCE,
        targetBitrate=4_000_000,
        keyframeSeconds=6,
        subtitleOverlay=True,
        **{"targetCodec": "h264", "targetHeight": None, "toneMap": False, **target},
    )


@pytest.mark.parametrize("kind", ["nvidia", "intel", "amd", "cpu"])
@pytest.mark.parametrize(
    "target, pictureFormat, overlayFormat",
    [
        ({"targetCodec": "hevc"}, "format=yuv420p10le", "yuv420p10"),
        ({"targetCodec": "h264", "toneMap": True, "targetHeight": 1080}, "format=yuv420p", "yuv420"),
    ],
)
def test_the_overlay_split_hands_over_system_memory_frames_at_the_output_bit_depth(
    kind, target, pictureFormat, overlayFormat
):
    args = overlaySplit(fh.assumedHardware(kind), **target)
    before, after = args.overlayFilters
    assert before[-1] == pictureFormat
    assert args.overlayFormat == overlayFormat
    assert chain(args) == before + after
    assert fh.OVERLAY_POINT not in chain(args)


def test_the_overlay_split_runs_the_gpu_chain_on_both_sides():
    before, after = overlaySplit(fh.assumedHardware("nvidia"), targetHeight=720).overlayFilters
    assert any(f.startswith("scale_cuda") for f in before) and "hwdownload" in before
    assert any(f.startswith("hwupload") for f in after)


def test_a_capped_overlay_graph_sets_the_complex_graph_thread_count():
    args = fh.buildVideoArgs(
        fh.assumedHardware("cpu"),
        **SDR_SOURCE,
        targetCodec="h264",
        targetHeight=None,
        targetBitrate=4_000_000,
        toneMap=False,
        keyframeSeconds=6,
        threads=4,
        subtitleOverlay=True,
    )
    assert args.inputArgs[:4] == ["-threads", "4", "-filter_complex_threads", "4"]


@pytest.mark.parametrize("kind, options", [("intel", ":mode=fast"), ("amd", "")])
def test_gpu_scales_use_the_scaling_mode_of_the_gpu_kind(kind, options):
    filters = chain(videoArgs(fh.assumedHardware(kind), targetHeight=720, source=SDR_SOURCE))
    assert f"scale_vaapi=w=-2:h=720:format=nv12{options}" in filters
    tenBit = chain(videoArgs(fh.assumedHardware(kind), source={**SDR_SOURCE, "sourcePixFmt": "yuv420p10le"}))
    assert f"scale_vaapi=format=nv12{options}" in tenBit


PCI_IDS = """# comment
1425  Chelsio Communications Inc
\t56a0  T540-50A0 Unified Wire Storage Controller
8086  Intel Corporation
\t56a0  DG2 [Arc A770]
\t\t1025 3888  Acer subsystem line
\t7d67  Arrow Lake-S [Intel Graphics]
\t1234  Plain Name
8087  Intel Corp. (Wireless)
\t0001  Other
"""


def test_a_gpu_is_named_from_its_own_vendors_section():
    assert fh.pciDeviceName(PCI_IDS, 0x8086, 0x56A0) == "DG2 [Arc A770]"
    assert fh.pciDeviceName(PCI_IDS, 0x8086, 0x0001) is None
    assert fh.pciDeviceName(PCI_IDS, 0x10DE, 0x56A0) is None


def test_the_model_is_the_bracketed_part_of_the_name(tmp_path, monkeypatch):
    ids = tmp_path / "pci.ids"
    ids.write_text(PCI_IDS)
    numbers = {"vendor": 0x8086, "device": 0x56A0}
    monkeypatch.setattr(fh, "_sysfsNumber", lambda path, base=10: numbers[path.name])
    assert fh.gpuModel("/dev/dri/renderD129", (tmp_path / "missing", ids)) == "Arc A770"
    numbers["device"] = 0x1234
    assert fh.gpuModel("/dev/dri/renderD129", (ids,)) == "Plain Name"
    assert fh.gpuModel("/dev/dri/renderD129", (tmp_path / "missing",)) is None


@pytest.mark.parametrize(
    "model, name",
    [
        ("Arc A770", "Intel Arc A770 (/dev/dri/renderD129)"),
        ("Intel Graphics", "Intel Graphics (/dev/dri/renderD129)"),
    ],
)
def test_a_gpu_shows_its_model_with_the_vendor_once(model, name):
    assert transcoding.HardwareAccelerationService.renderNodeName("intel", "/dev/dri/renderD129", model) == name


def test_without_a_model_the_gpu_is_named_by_its_render_node(monkeypatch):
    monkeypatch.setattr(fh, "gpuModel", lambda path: None)
    assert (
        transcoding.HardwareAccelerationService.renderNodeName("amd", "/dev/dri/renderD128")
        == "AMD GPU (/dev/dri/renderD128)"
    )


async def test_a_benchmark_names_the_gpu_by_model_before_its_driver(monkeypatch):
    """One Intel driver serves the built-in graphics and the graphics card, so its name cannot tell them apart."""

    async def driver(path):
        return "Intel iHD driver for Intel(R) Gen Graphics"

    monkeypatch.setattr(fh, "vainfoDriver", driver)
    monkeypatch.setattr(fh, "gpuModel", lambda path: {"/dev/dri/renderD129": "Arc A770"}.get(path))
    card = fh.HardwareInfo(kind="intel", device="/dev/dri/renderD129")
    assert await runner.gpuName(card) == "Intel Arc A770"
    unknown = fh.HardwareInfo(kind="intel", device="/dev/dri/renderD128")
    assert await runner.gpuName(unknown) == "Intel iHD driver for Intel(R) Gen Graphics"
