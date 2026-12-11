package com.kinora.tv.core.playback

import com.kinora.tv.core.model.PlaybackSubtitleTrack
import com.kinora.tv.core.model.SavedSubtitleOffset
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.io.IOException
import kotlin.math.abs
import kotlin.math.roundToInt

/** Subtitle delay limits and steps in milliseconds, the same as the web player. Positive delays show text later. */
object SubtitleOffsets {
    const val LIMIT_MS = 10_000
    const val STEP_MS = 50

    /** Wait after the last change before the delay is saved to the server. */
    const val SAVE_DELAY_MS = 600L

    /** Rounds to the step and keeps the value inside the limits. */
    fun clamp(offsetMs: Int): Int = ((offsetMs.toDouble() / STEP_MS).roundToInt() * STEP_MS).coerceIn(-LIMIT_MS, LIMIT_MS)

    /** A delay as seconds with a sign, such as "+0.25 s" or "-1.50 s". */
    fun format(offsetMs: Int): String {
        if (offsetMs == 0) return "0.00 s"
        val sign = if (offsetMs > 0) "+" else "-"
        val millis = abs(offsetMs)
        return "$sign${millis / 1000}.${"%02d".format(millis % 1000 / 10)} s"
    }
}

/** The item, file and live session a delay is saved for. */
data class OffsetTarget(val mediaType: String, val mediaId: Long, val fileId: Long?, val playSessionId: String?)

/**
 * The subtitle delays of the playing session, one per track. A session starts with the delays
 * the server stored for the profile, a change applies at once and is saved after a short
 * pause, so a run of presses sends one request. When the server keeps a different value than
 * was sent, that value replaces the shown one unless a newer change waits to be saved.
 */
class SubtitleDelays(
    private val save: suspend (SubtitleOffsetRequest) -> SavedSubtitleOffset,
    private val scope: CoroutineScope,
    private val onChange: () -> Unit = {},
) {
    private var target: OffsetTarget? = null
    private val values = mutableMapOf<Int, Int>()
    private val pending = mutableMapOf<Int, Job>()

    /** The message of the last save that failed, cleared by the next one that works. */
    var error: String? = null
        private set

    /**
     * Takes the delays of a new session. A track whose change is still waiting to be saved
     * keeps the changed value when the session plays the same file.
     */
    fun reset(next: OffsetTarget, tracks: List<PlaybackSubtitleTrack>) {
        val sameFile = target?.let { it.mediaType == next.mediaType && it.mediaId == next.mediaId && it.fileId == next.fileId } == true
        val kept = if (sameFile) values.filterKeys { pending[it]?.isActive == true } else emptyMap()
        target = next
        values.clear()
        tracks.forEach { values[it.index] = SubtitleOffsets.clamp(it.offsetMs) }
        values.putAll(kept)
        onChange()
    }

    fun offsetOf(track: Int): Int = values[track] ?: 0

    /** Moves the track's delay by deltaMs. Returns the new delay. */
    fun nudge(track: Int, deltaMs: Int): Int = set(track, offsetOf(track) + deltaMs)

    /** Sets the track's delay and saves it after the pause. Returns the delay as applied. */
    fun set(track: Int, offsetMs: Int): Int {
        val value = SubtitleOffsets.clamp(offsetMs)
        val where = target ?: return value
        if (values[track] == value) return value
        values[track] = value
        onChange()
        pending.remove(track)?.cancel()
        pending[track] = scope.launch {
            delay(SubtitleOffsets.SAVE_DELAY_MS)
            val request = SubtitleOffsetRequest(where.mediaType, where.mediaId, track, value, where.fileId, where.playSessionId)
            // The save runs in its own job so a newer change does not cancel a request in flight.
            scope.launch { store(where, track, request) }
        }
        return value
    }

    private suspend fun store(where: OffsetTarget, track: Int, request: SubtitleOffsetRequest) {
        val saved = try {
            save(request)
        } catch (_: IOException) {
            error = "The subtitle delay could not be saved."
            onChange()
            return
        }
        error = null
        val waiting = pending[track]?.isActive == true
        if (target == where && !waiting && saved.offsetMs != request.offsetMs) values[track] = SubtitleOffsets.clamp(saved.offsetMs)
        onChange()
    }
}
