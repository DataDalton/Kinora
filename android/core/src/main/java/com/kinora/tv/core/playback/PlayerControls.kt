package com.kinora.tv.core.playback

import com.kinora.tv.core.model.MusicSettings
import kotlin.math.floor
import kotlin.math.roundToLong

/** Frame stepping by exact seeks, from the session's frame rate. */
object FrameStep {
    const val FALLBACK_FPS = 24.0

    /** The frame rate to step by, the session's when it is a usable number. */
    fun fps(frameRate: Double?): Double = frameRate?.takeIf { it.isFinite() && it in MIN_FPS..MAX_FPS } ?: FALLBACK_FPS

    /** The frame showing at positionMs, counted from zero. */
    fun frameAt(positionMs: Long, fps: Double): Long = ((positionMs / MILLIS_PER_SECOND) * fps + FRAME_ROUNDING).let { floor(it).toLong() }

    /**
     * Where an exact seek lands on the frame frames away from the one at positionMs, in
     * milliseconds. The target is the start of that frame rounded up, so the seek shows it
     * and not the one before it.
     */
    fun targetMs(positionMs: Long, fps: Double, frames: Int): Long {
        val frame = (frameAt(positionMs, fps) + frames).coerceAtLeast(0)
        return kotlin.math.ceil(frame * MILLIS_PER_SECOND / fps).toLong()
    }

    private const val MILLIS_PER_SECOND = 1000.0
    private const val MIN_FPS = 1.0
    private const val MAX_FPS = 240.0

    // A position a hair before a frame's start still counts as that frame, since seeks land on rounded milliseconds.
    private const val FRAME_ROUNDING = 0.01
}

/** The playback speeds the player offers, a quarter apart. */
object PlaybackSpeeds {
    const val MIN = 0.25f
    const val MAX = 3.0f
    const val STEP = 0.25f
    val ALL: List<Float> = (1..12).map { it * STEP }

    /** The speed one step faster or slower, kept inside the range. */
    fun step(current: Float, direction: Int): Float {
        val snapped = ((current / STEP).roundToLong() * STEP)
        return (snapped + direction * STEP).coerceIn(MIN, MAX)
    }

    /** 1.25 as 1.25x and 2 as 2x. Normal speed reads Normal. */
    fun label(speed: Float): String = if (speed == 1f) "Normal" else "${speed.toString().removeSuffix(".0")}x"
}

/**
 * The song after the current one in a music queue with the profile's repeat and shuffle.
 * played holds the ids already heard in this pass of a shuffle, the current one included.
 * random picks an index below its bound, so tests can pass a fixed sequence. Repeat one plays
 * the current song again through the player's own repeat, so here it orders the queue the way
 * repeat all does, for a skip to the next song.
 */
object MusicOrder {
    fun <T> next(
        entries: List<T>,
        current: T,
        settings: MusicSettings,
        played: Set<T>,
        random: (Int) -> Int,
    ): T? {
        if (entries.isEmpty()) return null
        val wraps = settings.repeat != MusicSettings.REPEAT_OFF
        if (settings.shuffle) {
            val left = entries.filter { it !in played && it != current }
            if (left.isNotEmpty()) return left[random(left.size)]
            if (!wraps) return null
            val again = entries.filter { it != current }.ifEmpty { entries }
            return again[random(again.size)]
        }
        val index = entries.indexOf(current)
        if (index < 0) return null
        if (index + 1 < entries.size) return entries[index + 1]
        return if (wraps) entries.first() else null
    }

    /**
     * The played set after moving on to next. A song heard already in this pass starts a new
     * pass, which happens once repeat goes round again after every song was heard.
     */
    fun <T> afterPlaying(entries: List<T>, played: Set<T>, next: T): Set<T> =
        if (next in played) setOf(next) else played.filterTo(mutableSetOf()) { it in entries } + next
}
