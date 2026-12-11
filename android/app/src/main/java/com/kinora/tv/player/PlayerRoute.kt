package com.kinora.tv.player

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * What the player opens. mediaType is movie, episode, anime_episode or track. startPosition is
 * in seconds, null lets the server resume from the saved progress, and fileId picks one file
 * of an item that has several, null lets the server choose. partyId joins the player to a watch
 * party the account already joined, which then decides the item and the position.
 * whileDownloading plays the release of the item that is still downloading, then the library
 * file once the import finished.
 */
data class PlayerRequest(
    val mediaType: String,
    val mediaId: Long,
    val startPosition: Double? = null,
    val fileId: Long? = null,
    val partyId: Long? = null,
    val whileDownloading: Boolean = false,
)

/** One entry of a queue started by a shuffle, played in order after the current item ends. */
data class QueueEntry(val mediaType: String, val mediaId: Long, val title: String)

/**
 * The videos waiting after the one playing. A shuffle fills it, opening a single item clears
 * it so the server's next-episode rules apply instead.
 */
class PlayQueue {
    private val state = MutableStateFlow<List<QueueEntry>>(emptyList())

    val entries: StateFlow<List<QueueEntry>> = state.asStateFlow()

    fun set(entries: List<QueueEntry>) {
        state.value = entries
    }

    fun clear() {
        state.value = emptyList()
    }

    /** Takes the entry after the given item, or null at the end of the queue. */
    fun next(mediaType: String, mediaId: Long): QueueEntry? {
        val current = state.value
        val index = current.indexOfFirst { it.mediaType == mediaType && it.mediaId == mediaId }
        return if (index >= 0) current.getOrNull(index + 1) else null
    }
}
