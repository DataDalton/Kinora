package com.kinora.tv.player

import com.kinora.tv.core.model.AudioSettings
import com.kinora.tv.core.model.PlaybackAudioTrack
import com.kinora.tv.core.model.PlayerSettings
import com.kinora.tv.core.playback.AudioOutputInfo

/**
 * What the audio settings page knows about the sound's way out. passthrough is true while the
 * playing track goes to the TV or receiver untouched, atmos when that track carries Atmos,
 * stereoOnly when the output takes no more than two decoded channels, and offersKeepSurround
 * when the output passes Dolby Digital, so the server can send surround in it instead.
 * canDecode is false for a track this TV has no decoder for.
 */
data class AudioOutputView(
    val passthrough: Boolean = false,
    val atmos: Boolean = false,
    val stereoOnly: Boolean = false,
    val offersKeepSurround: Boolean = false,
    val canDecode: Boolean = true,
    val serverAudio: Boolean = false,
)

/**
 * An audio change that waits for the viewer, because it turns processing on while the track
 * passes through. costs says what decoding takes from this output.
 */
data class PendingAudio(val audio: AudioSettings, val costs: List<String>, val offersKeepSurround: Boolean, val canDecode: Boolean)

/** The decisions behind passthrough, decoding and Keep surround over ARC. */
object AudioRouting {
    const val COST_ATMOS = "Drops Atmos height channels"
    const val COST_STEREO = "Plays as stereo on this output"
    const val COST_NO_DECODER = "This TV has no decoder for this track"

    /** True for a track that carries Atmos, E-AC3 JOC or TrueHD Atmos, by its codec, title or the decoder's format. */
    fun isAtmos(track: PlaybackAudioTrack?, formatMime: String?): Boolean {
        if (formatMime == "audio/eac3-joc") return true
        val codec = track?.codec?.lowercase().orEmpty()
        val title = track?.title?.lowercase().orEmpty()
        return "joc" in codec || "atmos" in codec || "atmos" in title
    }

    /** The output takes at most two decoded channels but passes Dolby Digital, the case of a TV on ARC. */
    fun arcRoute(route: AudioOutputInfo): Boolean = route.maxPcmChannels <= 2 && "ac3" in route.passthrough

    /** The server's codec name of a track as the decoder list names it. */
    private fun decoderName(codec: String): String = when {
        codec.startsWith("eac3") -> "eac3"
        codec.startsWith("dts") -> "dts"
        codec.startsWith("truehd") || codec == "mlp" -> "truehd"
        else -> codec
    }

    /** True when the TV has a decoder for the track, or the codec is unknown. */
    fun canDecode(track: PlaybackAudioTrack?, decoders: Set<String>): Boolean {
        val codec = track?.codec?.lowercase() ?: return true
        if (decoders.isEmpty()) return true
        return decoderName(codec) in decoders || codec in PCM_LIKE
    }

    /** What decoding a passed through track costs on this output, in the contract's words. */
    fun costs(output: AudioOutputView): List<String> = buildList {
        if (output.atmos) add(COST_ATMOS)
        if (output.stereoOnly) add(COST_STEREO)
        if (!output.canDecode) add(COST_NO_DECODER)
    }

    /** Whether the TV decodes the sound for these settings, which it does while processing is on and the server does not do it. */
    fun shouldDecode(audio: AudioSettings, serverAudio: Boolean): Boolean = !audio.isOff && !serverAudio

    /** The audio settings to send with a session request for Keep surround over ARC, null when it is off or the route is not ARC. */
    fun serverAudioFor(settings: PlayerSettings, route: AudioOutputInfo?): AudioSettings? {
        val audio = settings.audio
        if (!audio.keepSurroundOverArc || route == null || !arcRoute(route)) return null
        return audio
    }

    /** The view for the track playing. channels is the source's count, from the session. */
    fun view(
        track: PlaybackAudioTrack?,
        formatMime: String?,
        passthrough: Boolean,
        route: AudioOutputInfo?,
        decoders: Set<String>,
        serverAudio: Boolean,
    ): AudioOutputView {
        val arc = route != null && arcRoute(route)
        return AudioOutputView(
            passthrough = passthrough,
            atmos = isAtmos(track, formatMime),
            stereoOnly = route != null && route.maxPcmChannels <= 2,
            offersKeepSurround = arc && ((track?.channels ?: 0) > 2 || serverAudio),
            canDecode = canDecode(track, decoders),
            serverAudio = serverAudio,
        )
    }

    private val PCM_LIKE = setOf("aac", "mp3", "opus", "flac", "vorbis", "alac", "pcm_s16le", "pcm_s24le")
}
