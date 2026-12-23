package com.kinora.tv.core.playback

import com.kinora.tv.core.model.CapabilityDetails
import com.kinora.tv.core.model.DeviceCapabilities
import com.kinora.tv.core.model.HdrSupport
import com.kinora.tv.core.model.VideoDecoderDetail

/**
 * One video decoder as MediaCodecList reports it. codec is the server's codec name, such as
 * h264, hevc or dolby-vision. profiles holds the raw MediaCodec profile constants, and the
 * flags say which of them carry 10 bit, HDR10 and HDR10+ video.
 */
data class VideoDecoderInfo(
    val codec: String,
    val hardware: Boolean,
    val maxWidth: Int? = null,
    val maxHeight: Int? = null,
    val profiles: List<Int> = emptyList(),
    val maxLevel: Int? = null,
    val tenBit: Boolean = false,
    val hdr10: Boolean = false,
    val hdr10Plus: Boolean = false,
    val dolbyVisionProfiles: List<Int> = emptyList(),
)

data class DisplayModeInfo(val width: Int, val height: Int, val refreshRate: Float)

/** The screen's modes and the HDR types it shows, named hdr10, hdr10plus, hlg and dolbyVision. */
data class DisplayInfo(val modes: List<DisplayModeInfo>, val currentMode: DisplayModeInfo?, val hdrTypes: Set<String>)

/**
 * The audio output. passthrough names the encodings the sink sends to the TV or receiver
 * untouched: ac3, eac3, eac3-joc, truehd, dts and dts-hd. maxPcmChannels is the most decoded
 * channels it plays.
 */
data class AudioOutputInfo(val passthrough: Set<String>, val maxPcmChannels: Int)

/** Everything the capability report is built from. audioDecoders holds server codec names. */
data class CapabilityProbe(
    val videoDecoders: List<VideoDecoderInfo>,
    val audioDecoders: Set<String>,
    val display: DisplayInfo,
    val audio: AudioOutputInfo,
)

object HdrTypes {
    const val HDR10 = "hdr10"
    const val HDR10_PLUS = "hdr10plus"
    const val HLG = "hlg"
    const val DOLBY_VISION = "dolbyVision"
}

/** Turns a device probe into the capabilities a session request sends. */
object CapabilityBuilder {
    /** Video codecs the server can send as they are. Dolby Vision is reported through the HDR flags. */
    private val SERVER_VIDEO_CODECS = setOf("h264", "hevc", "av1", "vp9", "vp8", "mpeg2video", "mpeg4", "vc1")
    private val HDR_CODECS = setOf("hevc", "av1", "vp9")

    /** The server codec name of each passthrough encoding. */
    private val PASSTHROUGH_CODECS = mapOf(
        "ac3" to "ac3",
        "eac3" to "eac3",
        "eac3-joc" to "eac3",
        "truehd" to "truehd",
        "dts" to "dts",
        "dts-hd" to "dts",
    )

    /** ExoPlayer opens these containers from a file. */
    val CONTAINERS = listOf("mp4", "mkv", "webm")

    /** Heights the server converts to. The screen is matched to the smallest one that covers it. */
    private val HEIGHT_TIERS = listOf(480, 720, 1080, 1440, 2160, 4320)

    fun build(probe: CapabilityProbe): DeviceCapabilities {
        val decoders = probe.videoDecoders
        val videoCodecs = decoders.map { it.codec }.filter { it in SERVER_VIDEO_CODECS }.distinct().sorted()
        val dolbyVisionProfiles = decoders.flatMap { it.dolbyVisionProfiles }.distinct().sorted()
        val hdrDecoders = decoders.filter { it.codec in HDR_CODECS }
        val decode = HdrSupport(
            hdr10 = hdrDecoders.any { it.hdr10 || it.hdr10Plus || (it.codec == "hevc" && it.tenBit) },
            hlg = hdrDecoders.any { it.tenBit || it.hdr10 },
            dolbyVision = dolbyVisionProfiles.isNotEmpty(),
        )
        val screen = probe.display.hdrTypes
        val shown = HdrSupport(
            hdr10 = decode.hdr10 && (HdrTypes.HDR10 in screen || HdrTypes.HDR10_PLUS in screen),
            hlg = decode.hlg && HdrTypes.HLG in screen,
            dolbyVision = decode.dolbyVision && HdrTypes.DOLBY_VISION in screen,
        )
        val passthroughCodecs = probe.audio.passthrough.mapNotNull { PASSTHROUGH_CODECS[it] }
        val audioCodecs = (probe.audioDecoders + passthroughCodecs).filter { it != "pcm" }.distinct().sorted()
        val displayHeight = (probe.display.modes + listOfNotNull(probe.display.currentMode)).maxOfOrNull { minOf(it.width, it.height) }
        return DeviceCapabilities(
            videoCodecs = videoCodecs,
            audioCodecs = audioCodecs,
            containers = CONTAINERS,
            nativeHls = true,
            mse = false,
            hdr = shown,
            hdrDecode = decode,
            maxHeight = maxHeight(displayHeight, decoders),
            maxAudioChannels = probe.audio.maxPcmChannels.coerceAtLeast(2),
            flacStreams = "flac" in audioCodecs,
            details = CapabilityDetails(
                decoders = decoders.map {
                    VideoDecoderDetail(it.codec, it.hardware, it.maxWidth, it.maxHeight, it.profiles.distinct().sorted(), it.maxLevel)
                },
                dolbyVisionProfiles = dolbyVisionProfiles,
                displayHdrTypes = screen.sorted(),
                displayWidth = (probe.display.modes + listOfNotNull(probe.display.currentMode)).maxOfOrNull { maxOf(it.width, it.height) },
                displayHeight = displayHeight,
                refreshRates = probe.display.modes.map { it.refreshRate }.distinct().sorted(),
                passthrough = probe.audio.passthrough.sorted(),
                maxPcmChannels = probe.audio.maxPcmChannels,
            ),
        )
    }

    /**
     * The smallest standard height covering the screen's tallest mode, lowered to the tallest
     * picture an H.264 or HEVC decoder takes when no decoder reaches the screen's height.
     */
    fun maxHeight(displayHeight: Int?, decoders: List<VideoDecoderInfo>): Int {
        val screen = displayHeight?.takeIf { it > 0 } ?: DEFAULT_HEIGHT
        val tier = HEIGHT_TIERS.firstOrNull { screen <= it } ?: HEIGHT_TIERS.last()
        val decodable = decoders.filter { it.codec == "h264" || it.codec == "hevc" }.mapNotNull { it.maxHeight }.maxOrNull()
        if (decodable == null || decodable >= tier) return tier
        return HEIGHT_TIERS.lastOrNull { it <= decodable } ?: HEIGHT_TIERS.first()
    }

    private const val DEFAULT_HEIGHT = 1080
}
