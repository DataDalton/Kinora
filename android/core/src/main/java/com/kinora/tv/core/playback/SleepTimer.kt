package com.kinora.tv.core.playback

import com.kinora.tv.core.model.PlaybackMarker
import kotlin.math.ceil
import kotlin.math.max
import kotlin.math.min

/**
 * The player's sleep timer, the same rules as the web player. It ends playback after a set
 * time or with the item playing, fading the volume out over [FADE_SECONDS] before it pauses.
 */
sealed class SleepTimer {
    /** Ends at a wall clock time in milliseconds. */
    data class Minutes(val minutes: Int, val endsAtMillis: Long) : SleepTimer()

    /** Ends with the item playing, at the start of its credits or at its end. */
    data object ItemEnd : SleepTimer()

    companion object {
        /** Seconds the volume takes to fade to silence before playback pauses. */
        const val FADE_SECONDS = 20.0

        /** The choices of the sleep timer menu, in minutes. */
        val MINUTES = listOf(15, 30, 45, 60, 90, 120)

        fun minutes(minutes: Int, nowMillis: Long): SleepTimer = Minutes(minutes, nowMillis + minutes * 60_000L)

        /**
         * Where an item ends for the timer. The credits marker starting in the second half wins
         * while the position is before it, otherwise the duration. Null while the duration is unknown.
         */
        fun itemEnd(markers: List<PlaybackMarker>, position: Double, duration: Double): Double? {
            if (!(duration > 0)) return null
            val credits = Markers.usable(markers).firstOrNull { it.kind == "credits" && it.start > duration / 2 && it.start < duration }
            return if (credits != null && position < credits.start) credits.start else duration
        }

        /** "12 min left" or "40 s left". */
        fun label(secondsLeft: Double?): String? = when {
            secondsLeft == null -> null
            secondsLeft >= 60 -> "${ceil(secondsLeft / 60).toInt()} min left"
            else -> "${max(0, ceil(secondsLeft).toInt())} s left"
        }
    }
}

/** Share of the chosen volume that plays, whether the timer ran out, and the seconds left. */
data class SleepState(val volumeFactor: Double = 1.0, val done: Boolean = false, val secondsLeft: Double? = null) {
    companion object {
        val IDLE = SleepState()

        fun of(timer: SleepTimer?, nowMillis: Long, position: Double, endPosition: Double?): SleepState {
            val left = when (timer) {
                null -> return IDLE
                is SleepTimer.Minutes -> (timer.endsAtMillis - nowMillis) / 1000.0
                SleepTimer.ItemEnd -> endPosition?.takeIf { it > 0 }?.let { it - position } ?: return IDLE
            }
            if (left <= 0) return SleepState(0.0, true, 0.0)
            return SleepState(min(1.0, left / SleepTimer.FADE_SECONDS), false, left)
        }
    }
}
