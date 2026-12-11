package com.kinora.tv.core.music

import com.kinora.tv.core.api.ApiTransport
import kotlinx.serialization.Serializable
import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.log10
import kotlin.math.pow

/** The profile's music settings from /music/preferences. replayGainMode is off, track or album. */
@Serializable
data class MusicPreferences(val replayGainMode: String = MODE_TRACK) {
    companion object {
        const val MODE_OFF = "off"
        const val MODE_TRACK = "track"
        const val MODE_ALBUM = "album"
    }
}

/**
 * The ReplayGain values of a track from /music/tracks/{id}/gain. gainDb is the gain the
 * profile's mode applies, already limited by the peak, or null for none. Peaks are linear.
 */
@Serializable
data class TrackGain(
    val mode: String = MusicPreferences.MODE_TRACK,
    val gainDb: Double? = null,
    val trackGain: Double? = null,
    val trackPeak: Double? = null,
    val albumGain: Double? = null,
    val albumPeak: Double? = null,
    val loudness: Double? = null,
)

/** The music routes the player reads. */
class MusicApi(private val transport: ApiTransport) {
    suspend fun preferences(): MusicPreferences = transport.get(transport.url("music", "preferences"), MusicPreferences.serializer())

    suspend fun trackGain(trackId: Long): TrackGain =
        transport.get(transport.url("music", "tracks", trackId.toString(), "gain"), TrackGain.serializer())
}

/**
 * The gain one track plays with, as a linear factor, and the limiter ceiling as a linear level.
 * The ceiling sits at the track's true peak after its gain, so the limiter only acts on what
 * would pass that peak, and never above full scale. The same rules as the web player's
 * lib/playback/replayGain.
 */
data class GainPlan(val factor: Double, val ceiling: Double) {
    val isUnity: Boolean get() = abs(factor - 1.0) < 1e-6 && ceiling >= 1.0

    companion object {
        val NONE = GainPlan(1.0, 1.0)

        /** The limiter ceiling for a raising gain on a track whose peak is unknown. */
        const val UNKNOWN_PEAK_CEILING_DB = -1.0

        fun factorOf(gainDb: Double?): Double = if (gainDb != null && gainDb.isFinite()) 10.0.pow(gainDb / 20) else 1.0

        /**
         * The plan the server's answer describes. Album mode uses the album peak when the
         * album gain applied, and the track peak otherwise, like the server does.
         */
        fun of(gain: TrackGain?): GainPlan {
            val gainDb = gain?.gainDb
            if (gain == null || gain.mode == MusicPreferences.MODE_OFF || gainDb == null || !gainDb.isFinite()) return NONE
            val albumApplied = gain.mode == MusicPreferences.MODE_ALBUM && gain.albumGain?.isFinite() == true
            val peak = (if (albumApplied) gain.albumPeak ?: gain.trackPeak else gain.trackPeak)?.takeIf { it.isFinite() && it > 0 }
            val ceilingDb = when {
                peak != null -> (20 * log10(peak) + gainDb).coerceAtMost(0.0)
                gainDb > 0 -> UNKNOWN_PEAK_CEILING_DB
                else -> 0.0
            }
            return GainPlan(factorOf(gainDb), 10.0.pow(ceilingDb / 20))
        }
    }
}

/**
 * Applies a gain to interleaved 16-bit samples with a brick-wall limiter at the plan's
 * ceiling. All channels of a frame share one gain reduction, so the stereo image holds. A
 * peak is caught at once and the reduction lets go over RELEASE_SECONDS.
 */
class GainLimiter(sampleRate: Int) {
    private val releasePerFrame = exp(-1.0 / (RELEASE_SECONDS * sampleRate.coerceAtLeast(1)))
    private var reduction = 1.0

    /** Processes frames of channelCount samples in place. */
    fun process(samples: ShortArray, count: Int, channelCount: Int, plan: GainPlan) {
        if (plan.isUnity && reduction >= 1.0) return
        val ceiling = plan.ceiling * Short.MAX_VALUE
        var frame = 0
        while (frame + channelCount <= count) {
            var loudest = 0.0
            for (channel in 0 until channelCount) {
                val level = abs(samples[frame + channel] * plan.factor)
                if (level > loudest) loudest = level
            }
            val needed = if (loudest > ceiling) ceiling / loudest else 1.0
            reduction = if (needed < reduction) needed else 1.0 - (1.0 - reduction) * releasePerFrame
            if (reduction > needed) reduction = needed
            val total = plan.factor * reduction
            for (channel in 0 until channelCount) {
                val value = Math.round(samples[frame + channel] * total)
                samples[frame + channel] = value.coerceIn(Short.MIN_VALUE.toLong(), Short.MAX_VALUE.toLong()).toInt().toShort()
            }
            frame += channelCount
        }
    }

    fun reset() {
        reduction = 1.0
    }

    companion object {
        const val RELEASE_SECONDS = 0.05
    }
}
