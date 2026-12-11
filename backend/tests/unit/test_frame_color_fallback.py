"""A video whose stream header leaves the color tags unknown takes them from its first frame."""

from app.services import metadata_extractor as me


def test_only_high_bit_depth_video_without_a_transfer_tag_needs_the_frame():
    assert me.needsFrameColor({"pix_fmt": "yuv420p10le", "color_transfer": "unknown"})
    assert me.needsFrameColor({"pix_fmt": "yuv420p10le"})
    assert not me.needsFrameColor({"pix_fmt": "yuv420p", "color_transfer": "unknown"}), "8-bit video is never HDR"
    assert not me.needsFrameColor({"pix_fmt": "yuv420p10le", "color_transfer": "smpte2084"})
    dolbyVision = {"pix_fmt": "yuv420p10le", "side_data_list": [{"side_data_type": "DOVI configuration record"}]}
    assert not me.needsFrameColor(dolbyVision), "Dolby Vision is read from its configuration record"
    assert not me.needsFrameColor(None)


def test_frame_tags_fill_only_the_unknown_header_fields():
    stream = {"color_transfer": "unknown", "color_primaries": "", "color_space": "bt2020nc"}
    me.applyFrameColor(stream, {"color_transfer": "smpte2084", "color_primaries": "bt2020", "color_space": "bt709"})
    assert stream == {"color_transfer": "smpte2084", "color_primaries": "bt2020", "color_space": "bt2020nc"}

    unchanged = {"color_transfer": "unknown"}
    me.applyFrameColor(unchanged, None)
    me.applyFrameColor(unchanged, {"color_transfer": "unknown"})
    assert unchanged == {"color_transfer": "unknown"}


def test_the_filled_stream_is_detected_as_hdr10():
    stream = {"codec_type": "video", "pix_fmt": "yuv420p10le", "color_transfer": "unknown"}
    me.applyFrameColor(stream, {"color_transfer": "smpte2084"})
    assert me.hdrDetails(stream)["hdr_type"] == me.HDR_HDR10


def test_the_main_video_stream_is_filled_in_place(monkeypatch):
    reads = []

    def readFirstFrame(ffprobePath, filePath):
        reads.append(filePath)
        return {"color_transfer": "arib-std-b67"}

    monkeypatch.setattr(me, "readFirstFrame", readFirstFrame)
    streams = [
        {"codec_type": "audio"},
        {"codec_type": "video", "pix_fmt": "yuv420p10le", "color_transfer": "unknown"},
    ]
    me.fillStreamColorFromFrame("ffprobe", "/media/clip.mkv", streams)
    assert streams[1]["color_transfer"] == "arib-std-b67" and reads == ["/media/clip.mkv"]

    me.fillStreamColorFromFrame("ffprobe", "/media/clip.mkv", streams)
    assert len(reads) == 1, "a stream with a known transfer is not read again"
