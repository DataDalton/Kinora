package com.kinora.tv.player

import android.util.Log
import com.kinora.tv.core.playback.CueTimeline
import com.kinora.tv.core.playback.SupDisplaySet
import com.kinora.tv.core.playback.TimedCues
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

/**
 * The picture subtitles of a file. The file's own compressed sets stay in memory and the pictures
 * are decoded in the background as playback reaches them, the next one ahead of its time. Only the
 * last few decoded pictures are kept, since those of a whole film do not fit a TV's memory.
 */
class PictureCues<T>(
    private val timeline: CueTimeline<SupDisplaySet>,
    // One at a time, because the parser behind decode keeps state while it runs.
    dispatcher: CoroutineDispatcher = Dispatchers.Default.limitedParallelism(1),
    private val decode: (SupDisplaySet) -> List<T>,
) {
    private val scope = CoroutineScope(SupervisorJob() + dispatcher)
    private val decoded = object : LinkedHashMap<TimedCues<SupDisplaySet>, List<TimedCues<T>>>(KEPT_PICTURES, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<TimedCues<SupDisplaySet>, List<TimedCues<T>>>) =
            size > KEPT_PICTURES
    }
    private val pending = mutableSetOf<TimedCues<SupDisplaySet>>()

    /** Called on the decoding thread each time a picture is decoded, so a paused player can draw it. */
    @Volatile
    var onReady: (() -> Unit)? = null

    /**
     * What shows at timeUs. The same list instance comes back while nothing changes. A picture
     * still being decoded, such as right after a seek, shows as soon as it is ready.
     */
    fun at(timeUs: Long): List<TimedCues<T>> {
        val sets = timeline.at(timeUs)
        val shown = sets.firstOrNull()?.let { set -> ready(set) ?: emptyList<TimedCues<T>>().also { request(set) } } ?: emptyList()
        timeline.next(timeUs)?.let(::request)
        return shown
    }

    /** When the picture at timeUs changes next, see [CueTimeline.nextChange]. */
    fun nextChange(timeUs: Long): Long = timeline.nextChange(timeUs)

    fun release() = scope.cancel()

    private fun ready(set: TimedCues<SupDisplaySet>): List<TimedCues<T>>? = synchronized(decoded) { decoded[set] }

    private fun request(set: TimedCues<SupDisplaySet>) {
        synchronized(decoded) { if (decoded.containsKey(set) || !pending.add(set)) return }
        scope.launch {
            val cues = try {
                set.cues.flatMap(decode)
            } catch (error: RuntimeException) {
                Log.w(TAG, "A subtitle picture could not be decoded", error)
                emptyList()
            }
            synchronized(decoded) {
                decoded[set] = if (cues.isEmpty()) emptyList() else listOf(TimedCues(set.startUs, set.endUs, cues))
                pending.remove(set)
            }
            onReady?.invoke()
        }
    }

    private companion object {
        const val TAG = "KinoraSubtitles"
        const val KEPT_PICTURES = 4
    }
}
