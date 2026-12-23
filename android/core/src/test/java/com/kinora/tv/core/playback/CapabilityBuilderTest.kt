package com.kinora.tv.core.playback

import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.model.DeviceCapabilities
import com.kinora.tv.core.model.HdrSupport
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CapabilityBuilderTest {
    private val uhdModes = listOf(
        DisplayModeInfo(3840, 2160, 60f),
        DisplayModeInfo(3840, 2160, 23.976f),
        DisplayModeInfo(1920, 1080, 60f),
    )

    /** A 4K Dolby Vision TV with an Atmos receiver, the decoders a recent Android TV device lists. */
    private val dolbyVisionTv = CapabilityProbe(
        videoDecoders = listOf(
            VideoDecoderInfo("h264", hardware = true, maxWidth = 4096, maxHeight = 2176, profiles = listOf(1, 2, 8)),
            VideoDecoderInfo(
                "hevc",
                hardware = true,
                maxWidth = 4096,
                maxHeight = 2176,
                profiles = listOf(1, 2, 4096),
                tenBit = true,
                hdr10 = true,
            ),
            VideoDecoderInfo("vp9", hardware = true, maxHeight = 2176, tenBit = true, hdr10 = true),
            VideoDecoderInfo("av1", hardware = true, maxHeight = 2176, tenBit = true, hdr10 = true, hdr10Plus = true),
            VideoDecoderInfo("dolby-vision", hardware = true, maxHeight = 2176, dolbyVisionProfiles = listOf(5, 8)),
            VideoDecoderInfo("mpeg2video", hardware = true, maxHeight = 1088),
            VideoDecoderInfo("h264", hardware = false, maxHeight = 1088),
        ),
        audioDecoders = setOf("aac", "mp3", "opus", "flac", "vorbis"),
        display = DisplayInfo(uhdModes, uhdModes.first(), setOf(HdrTypes.HDR10, HdrTypes.HLG, HdrTypes.DOLBY_VISION)),
        audio = AudioOutputInfo(setOf("ac3", "eac3", "eac3-joc", "truehd", "dts", "dts-hd"), maxPcmChannels = 8),
    )

    @Test
    fun reportsEveryDecoderPassthroughAndDolbyVisionOnAnHdrScreen() {
        val caps = CapabilityBuilder.build(dolbyVisionTv)
        assertEquals(listOf("av1", "h264", "hevc", "mpeg2video", "vp9"), caps.videoCodecs)
        assertEquals(listOf("aac", "ac3", "dts", "eac3", "flac", "mp3", "opus", "truehd", "vorbis"), caps.audioCodecs)
        assertEquals(HdrSupport(hdr10 = true, hlg = true, dolbyVision = true), caps.hdr)
        assertEquals(HdrSupport(hdr10 = true, hlg = true, dolbyVision = true), caps.hdrDecode)
        assertEquals(2160, caps.maxHeight)
        assertEquals(8, caps.maxAudioChannels)
        assertEquals(listOf("mp4", "mkv", "webm"), caps.containers)
        assertTrue(caps.nativeHls)
        assertFalse(caps.mse)
        val details = caps.details!!
        assertEquals(listOf(5, 8), details.dolbyVisionProfiles)
        assertEquals(listOf("dts", "dts-hd", "eac3", "eac3-joc", "ac3", "truehd").sorted(), details.passthrough)
        assertEquals(3840, details.displayWidth)
        assertEquals(listOf(23.976f, 60f), details.refreshRates)
    }

    @Test
    fun anSdrScreenKeepsHdrDecodeButShowsNone() {
        val sdr = dolbyVisionTv.copy(display = DisplayInfo(uhdModes, uhdModes.first(), emptySet()))
        val caps = CapabilityBuilder.build(sdr)
        assertEquals(HdrSupport(), caps.hdr)
        assertTrue(caps.hdrDecode.hdr10)
        assertTrue(caps.hdrDecode.dolbyVision)
    }

    @Test
    fun anHdr10ScreenWithoutDolbyVisionDecodersShowsHdr10Only() {
        val probe = dolbyVisionTv.copy(
            videoDecoders = dolbyVisionTv.videoDecoders.filter { it.codec != "dolby-vision" },
            display = DisplayInfo(uhdModes, uhdModes.first(), setOf(HdrTypes.HDR10_PLUS)),
        )
        val caps = CapabilityBuilder.build(probe)
        assertEquals(HdrSupport(hdr10 = true), caps.hdr)
        assertFalse(caps.hdrDecode.dolbyVision)
    }

    @Test
    fun aStereoStickWithoutPassthroughReportsDecodersAlone() {
        val modes = listOf(DisplayModeInfo(1920, 1080, 60f))
        val probe = CapabilityProbe(
            videoDecoders = listOf(VideoDecoderInfo("h264", hardware = true, maxHeight = 1088)),
            audioDecoders = setOf("aac", "mp3", "ac3"),
            display = DisplayInfo(modes, modes.first(), emptySet()),
            audio = AudioOutputInfo(emptySet(), maxPcmChannels = 2),
        )
        val caps = CapabilityBuilder.build(probe)
        assertEquals(listOf("h264"), caps.videoCodecs)
        assertEquals(listOf("aac", "ac3", "mp3"), caps.audioCodecs)
        assertEquals(1080, caps.maxHeight)
        assertEquals(2, caps.maxAudioChannels)
        assertEquals(HdrSupport(), caps.hdrDecode)
    }

    @Test
    fun maxHeightFollowsTheScreenAndTheDecoders() {
        val fullHd = listOf(VideoDecoderInfo("h264", hardware = true, maxHeight = 1088))
        assertEquals(1080, CapabilityBuilder.maxHeight(2160, fullHd))
        assertEquals(720, CapabilityBuilder.maxHeight(720, fullHd))
        assertEquals(2160, CapabilityBuilder.maxHeight(2160, emptyList()))
        assertEquals(1080, CapabilityBuilder.maxHeight(null, emptyList()))
        assertEquals(1440, CapabilityBuilder.maxHeight(1200, emptyList()))
    }

    @Test
    fun theBodyHasTheFieldsTheServerReads() {
        val json = KinoraJson.encodeToJsonElement(DeviceCapabilities.serializer(), CapabilityBuilder.build(dolbyVisionTv)).jsonObject
        val keys = listOf(
            "videoCodecs", "audioCodecs", "containers", "nativeHls", "mse", "hdr", "hdrDecode", "maxHeight", "maxAudioChannels", "flacStreams",
        )
        for (key in keys) {
            assertTrue("missing $key", key in json)
        }
        assertEquals("true", json["hdr"]!!.jsonObject["dolbyVision"].toString())
    }
}
