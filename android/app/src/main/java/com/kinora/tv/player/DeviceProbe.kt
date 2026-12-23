package com.kinora.tv.player

import android.annotation.SuppressLint
import android.content.Context
import android.hardware.display.DisplayManager
import android.media.MediaCodecInfo
import android.media.MediaCodecInfo.CodecProfileLevel
import android.media.MediaCodecList
import android.os.Build
import android.view.Display
import androidx.annotation.OptIn
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.audio.AudioCapabilities
import com.kinora.tv.core.model.DeviceCapabilities
import com.kinora.tv.core.playback.AudioOutputInfo
import com.kinora.tv.core.playback.CapabilityBuilder
import com.kinora.tv.core.playback.CapabilityProbe
import com.kinora.tv.core.playback.DisplayInfo
import com.kinora.tv.core.playback.DisplayModeInfo
import com.kinora.tv.core.playback.DisplayModeOption
import com.kinora.tv.core.playback.HdrTypes
import com.kinora.tv.core.playback.VideoDecoderInfo

/**
 * Reads what this TV decodes and shows. Video decoders come from MediaCodecList with their
 * profiles and levels, Dolby Vision profiles included, the HDR types from the display, the
 * display modes for resolution and refresh rates, and the passthrough encodings from Media3's
 * AudioCapabilities for the current audio route. Profile constants from newer Android versions
 * are plain numbers compared with what the decoder reports, so older devices just never match them.
 */
@SuppressLint("InlinedApi")
object DeviceProbe {
    private val VIDEO_CODECS = mapOf(
        "video/avc" to "h264",
        "video/hevc" to "hevc",
        "video/av01" to "av1",
        "video/x-vnd.on2.vp9" to "vp9",
        "video/x-vnd.on2.vp8" to "vp8",
        "video/mpeg2" to "mpeg2video",
        "video/mp4v-es" to "mpeg4",
        "video/wvc1" to "vc1",
        "video/vc1" to "vc1",
        "video/dolby-vision" to "dolby-vision",
    )

    private val AUDIO_CODECS = mapOf(
        "audio/mp4a-latm" to "aac",
        "audio/mpeg" to "mp3",
        "audio/opus" to "opus",
        "audio/flac" to "flac",
        "audio/vorbis" to "vorbis",
        "audio/alac" to "alac",
        "audio/ac3" to "ac3",
        "audio/eac3" to "eac3",
        "audio/eac3-joc" to "eac3",
        "audio/true-hd" to "truehd",
        "audio/vnd.dts" to "dts",
        "audio/vnd.dts.hd" to "dts",
    )

    @OptIn(UnstableApi::class)
    private val PASSTHROUGH = mapOf(
        C.ENCODING_AC3 to "ac3",
        C.ENCODING_E_AC3 to "eac3",
        C.ENCODING_E_AC3_JOC to "eac3-joc",
        C.ENCODING_DOLBY_TRUEHD to "truehd",
        C.ENCODING_DTS to "dts",
        C.ENCODING_DTS_HD to "dts-hd",
    )

    @Volatile
    private var decoders: Pair<List<VideoDecoderInfo>, Set<String>>? = null

    /** The capabilities for a session request. Decoders are read once per process, the screen and audio route each time. */
    fun capabilities(context: Context): DeviceCapabilities {
        val (video, audio) = decoders ?: readDecoders().also { decoders = it }
        return CapabilityBuilder.build(CapabilityProbe(video, audio, displayInfo(context), audioOutput(context)))
    }

    fun display(context: Context): Display? = context.getSystemService(DisplayManager::class.java)?.getDisplay(Display.DEFAULT_DISPLAY)

    /** The display's modes with their ids, for frame rate matching. */
    fun displayModes(context: Context): Pair<List<DisplayModeOption>, DisplayModeOption?> {
        val display = display(context) ?: return emptyList<DisplayModeOption>() to null
        val modes = display.supportedModes.map { DisplayModeOption(it.modeId, it.physicalWidth, it.physicalHeight, it.refreshRate) }
        val current = display.mode.let { DisplayModeOption(it.modeId, it.physicalWidth, it.physicalHeight, it.refreshRate) }
        return modes to current
    }

    private fun readDecoders(): Pair<List<VideoDecoderInfo>, Set<String>> {
        val video = mutableListOf<VideoDecoderInfo>()
        val audio = mutableSetOf<String>()
        val infos = try {
            MediaCodecList(MediaCodecList.REGULAR_CODECS).codecInfos
        } catch (_: RuntimeException) {
            emptyArray()
        }
        for (info in infos) {
            if (info.isEncoder) continue
            for (type in info.supportedTypes) {
                val lower = type.lowercase()
                AUDIO_CODECS[lower]?.let { audio += it }
                val codec = VIDEO_CODECS[lower] ?: continue
                val capabilities = try {
                    info.getCapabilitiesForType(type)
                } catch (_: IllegalArgumentException) {
                    continue
                }
                video += videoDecoder(codec, info, capabilities)
            }
        }
        return video to audio
    }

    private fun videoDecoder(codec: String, info: MediaCodecInfo, capabilities: MediaCodecInfo.CodecCapabilities): VideoDecoderInfo {
        val levels = capabilities.profileLevels.orEmpty()
        val profiles = levels.map { it.profile }
        val sizes = capabilities.videoCapabilities
        val hardware = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            info.isHardwareAccelerated
        } else {
            !info.name.startsWith("OMX.google.") && !info.name.startsWith("c2.android.")
        }
        val tenBit: Boolean
        val hdr10: Boolean
        val hdr10Plus: Boolean
        when (codec) {
            "hevc" -> {
                tenBit = profiles.any { it in HEVC_TEN_BIT }
                hdr10 = CodecProfileLevel.HEVCProfileMain10HDR10 in profiles
                hdr10Plus = CodecProfileLevel.HEVCProfileMain10HDR10Plus in profiles
            }

            "av1" -> {
                tenBit = profiles.any { it in AV1_TEN_BIT }
                hdr10 = CodecProfileLevel.AV1ProfileMain10HDR10 in profiles
                hdr10Plus = CodecProfileLevel.AV1ProfileMain10HDR10Plus in profiles
            }

            "vp9" -> {
                tenBit = profiles.any { it in VP9_TEN_BIT }
                hdr10 = CodecProfileLevel.VP9Profile2HDR in profiles || CodecProfileLevel.VP9Profile3HDR in profiles
                hdr10Plus = CodecProfileLevel.VP9Profile2HDR10Plus in profiles || CodecProfileLevel.VP9Profile3HDR10Plus in profiles
            }

            else -> {
                tenBit = false
                hdr10 = false
                hdr10Plus = false
            }
        }
        return VideoDecoderInfo(
            codec = codec,
            hardware = hardware,
            maxWidth = sizes?.supportedWidths?.upper,
            maxHeight = sizes?.supportedHeights?.upper,
            profiles = profiles,
            maxLevel = levels.maxOfOrNull { it.level },
            tenBit = tenBit,
            hdr10 = hdr10,
            hdr10Plus = hdr10Plus,
            dolbyVisionProfiles = if (codec == "dolby-vision") profiles.mapNotNull(::dolbyVisionProfileNumber).distinct() else emptyList(),
        )
    }

    /**
     * The Dolby Vision profile number of a MediaCodec profile constant. The constants are bit
     * flags in profile order, DolbyVisionProfileDvavPer for profile 0 up to
     * DolbyVisionProfileDvav110 for profile 10.
     */
    fun dolbyVisionProfileNumber(constant: Int): Int? {
        if (constant <= 0 || constant and (constant - 1) != 0) return null
        val number = Integer.numberOfTrailingZeros(constant)
        return number.takeIf { it <= MAX_DOLBY_VISION_PROFILE }
    }

    private fun displayInfo(context: Context): DisplayInfo {
        val display = display(context) ?: return DisplayInfo(emptyList(), null, emptySet())
        val modes = display.supportedModes.map { DisplayModeInfo(it.physicalWidth, it.physicalHeight, it.refreshRate) }
        val current = display.mode.let { DisplayModeInfo(it.physicalWidth, it.physicalHeight, it.refreshRate) }
        return DisplayInfo(modes, current, hdrTypes(display))
    }

    /** HDR types of the display, from the current mode on Android 14 and newer and from HdrCapabilities before. */
    @Suppress("DEPRECATION")
    private fun hdrTypes(display: Display): Set<String> {
        val types = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            display.mode.supportedHdrTypes.toList()
        } else {
            display.hdrCapabilities?.supportedHdrTypes?.toList().orEmpty()
        }
        return types.mapNotNull {
            when (it) {
                Display.HdrCapabilities.HDR_TYPE_DOLBY_VISION -> HdrTypes.DOLBY_VISION
                Display.HdrCapabilities.HDR_TYPE_HDR10 -> HdrTypes.HDR10
                Display.HdrCapabilities.HDR_TYPE_HLG -> HdrTypes.HLG
                Display.HdrCapabilities.HDR_TYPE_HDR10_PLUS -> HdrTypes.HDR10_PLUS
                else -> null
            }
        }.toSet()
    }

    /** The server names of the audio codecs this TV decodes, such as ac3, eac3 and truehd. */
    fun audioDecoders(): Set<String> = (decoders ?: readDecoders().also { decoders = it }).second

    /** The server's name of an audio format ExoPlayer reports, null for one the server doesn't send. */
    fun audioCodecName(mimeType: String?): String? = mimeType?.lowercase()?.substringBefore(';')?.let(AUDIO_CODECS::get)

    /** The passthrough encodings and decoded channel limit of the current audio route. */
    fun audioRoute(context: Context): AudioOutputInfo = audioOutput(context)

    @OptIn(UnstableApi::class)
    @Suppress("DEPRECATION")
    private fun audioOutput(context: Context): AudioOutputInfo {
        val capabilities = AudioCapabilities.getCapabilities(context, AudioAttributes.DEFAULT, null)
        val passthrough = PASSTHROUGH.filterKeys(capabilities::supportsEncoding).values.toSet()
        return AudioOutputInfo(passthrough, capabilities.maxChannelCount)
    }

    private const val MAX_DOLBY_VISION_PROFILE = 10
    private val HEVC_TEN_BIT = setOf(
        CodecProfileLevel.HEVCProfileMain10,
        CodecProfileLevel.HEVCProfileMain10HDR10,
        CodecProfileLevel.HEVCProfileMain10HDR10Plus,
    )
    private val AV1_TEN_BIT = setOf(
        CodecProfileLevel.AV1ProfileMain10,
        CodecProfileLevel.AV1ProfileMain10HDR10,
        CodecProfileLevel.AV1ProfileMain10HDR10Plus,
    )
    private val VP9_TEN_BIT = setOf(
        CodecProfileLevel.VP9Profile2,
        CodecProfileLevel.VP9Profile3,
        CodecProfileLevel.VP9Profile2HDR,
        CodecProfileLevel.VP9Profile3HDR,
        CodecProfileLevel.VP9Profile2HDR10Plus,
        CodecProfileLevel.VP9Profile3HDR10Plus,
    )
}
