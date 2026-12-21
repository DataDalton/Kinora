package com.kinora.tv.core.playback

/** One parsed subtitle event, shown from startUs until endUs. */
data class TimedCues<T>(val startUs: Long, val endUs: Long, val cues: List<T>)

/**
 * The parsed events of one subtitle file, ordered by start time. at() answers what shows at a
 * moment of the file's own clock. The player asks with the playback position minus the delay,
 * so a delay change applies on the next frame without loading anything again.
 */
class CueTimeline<T>(events: List<TimedCues<T>>) {
    private val events = events.filter { it.endUs > it.startUs }.sortedBy { it.startUs }
    private val starts = LongArray(this.events.size) { this.events[it].startUs }

    /** The longest event, which bounds how far back an event that still shows can start. */
    private val longestUs = this.events.maxOfOrNull { it.endUs - it.startUs } ?: 0L

    val isEmpty: Boolean get() = events.isEmpty()

    /** The events showing at timeUs, in start order. The same list instance comes back while nothing changes. */
    fun at(timeUs: Long): List<TimedCues<T>> {
        val showing = showing(timeUs)
        // Events are compared by identity, since equal cues can hold large bitmaps.
        if (showing.size == previous.size && showing.indices.all { showing[it] === previous[it] }) return previous
        previous = showing
        return showing
    }

    private fun showing(timeUs: Long): List<TimedCues<T>> {
        var last = upperBound(timeUs) - 1
        val showing = ArrayList<TimedCues<T>>(2)
        val earliest = if (timeUs < Long.MIN_VALUE + longestUs) Long.MIN_VALUE else timeUs - longestUs
        while (last >= 0 && starts[last] >= earliest) {
            val event = events[last]
            if (event.endUs > timeUs) showing.add(event)
            last--
        }
        showing.reverse()
        return showing
    }

    /** The first event that starts after timeUs, or null. */
    fun next(timeUs: Long): TimedCues<T>? = events.getOrNull(upperBound(timeUs))

    /** When what shows at timeUs changes next, by an event ending or starting. Long.MAX_VALUE when it stays as it is. */
    fun nextChange(timeUs: Long): Long =
        minOf(showing(timeUs).minOfOrNull { it.endUs } ?: Long.MAX_VALUE, next(timeUs)?.startUs ?: Long.MAX_VALUE)

    private var previous: List<TimedCues<T>> = emptyList()

    /** The number of events that start at or before timeUs. */
    private fun upperBound(timeUs: Long): Int {
        var low = 0
        var high = starts.size
        while (low < high) {
            val middle = (low + high) ushr 1
            if (starts[middle] <= timeUs) low = middle + 1 else high = middle
        }
        return low
    }

    companion object {
        /**
         * Events that each show until the next one starts, the way picture subtitles such as PGS
         * work. An empty event clears the screen. The last one shows until the end.
         */
        fun <T> sequential(events: List<Pair<Long, List<T>>>): CueTimeline<T> {
            val ordered = events.sortedBy { it.first }
            return CueTimeline(
                ordered.mapIndexed { index, (startUs, cues) ->
                    TimedCues(startUs, ordered.getOrNull(index + 1)?.first ?: Long.MAX_VALUE, cues)
                }.filter { it.cues.isNotEmpty() },
            )
        }
    }
}
