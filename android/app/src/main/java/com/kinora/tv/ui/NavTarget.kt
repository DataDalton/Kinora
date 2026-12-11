package com.kinora.tv.ui

import com.kinora.tv.core.model.MediaTypes
import com.kinora.tv.core.model.WatchCard
import com.kinora.tv.core.model.WatchRow
import com.kinora.tv.player.PlayQueue
import com.kinora.tv.player.PlayerRequest
import com.kinora.tv.player.QueueEntry
import com.kinora.tv.ui.components.TopSection

/** Where a screen sends the app next. */
sealed interface NavTarget {
    /** Opens the player. Without keepQueue any earlier shuffle queue is dropped first. */
    data class Play(val request: PlayerRequest, val keepQueue: Boolean = false) : NavTarget

    data class Detail(val mediaType: String, val id: Long) : NavTarget

    data class Collection(val id: Long) : NavTarget

    /** A person page. source is tmdb or anilist. */
    data class Person(val source: String, val id: Long) : NavTarget

    /** A page of the bar or the profile menu, such as Search from an empty page's action. */
    data class Section(val section: TopSection) : NavTarget

    /**
     * A browse page opened filtered or sorted. section is movies, shows or albums, as
     * BrowseSections names them.
     */
    data class Browse(val section: String, val genre: String? = null, val keyword: String? = null, val sort: String? = null) : NavTarget

    /** Pick something narrowed to a home row, or to a scope and value with an optional media type. */
    data class Picker(val row: String? = null, val scope: String? = null, val value: String? = null, val mediaType: String? = null) : NavTarget
}

/**
 * What selecting a card does, the same rules as the web Watch mode. Continue, next up and catch
 * up cards play at once, titles open their detail page, and cards without one play when they can.
 */
fun cardTarget(card: WatchCard, rowKind: String? = null): NavTarget? {
    val playsDirectly = rowKind == WatchRow.KIND_CONTINUE || rowKind == WatchRow.KIND_NEXT_UP ||
        rowKind == WatchRow.KIND_CATCH_UP
    if (playsDirectly && card.playable && MediaTypes.isPlayable(card.mediaType)) {
        return NavTarget.Play(PlayerRequest(card.mediaType, card.id))
    }
    card.detailTarget()?.let { (type, id) -> return NavTarget.Detail(type, id) }
    if (card.playable && MediaTypes.isPlayable(card.mediaType)) {
        return NavTarget.Play(PlayerRequest(card.mediaType, card.id))
    }
    return null
}

/** Plays a card that can play, the way Play something and other direct picks do, else opens its page. */
fun playOrOpen(card: WatchCard): NavTarget? = if (card.playable && MediaTypes.isPlayable(card.mediaType)) {
    NavTarget.Play(PlayerRequest(card.mediaType, card.id))
} else {
    cardTarget(card)
}

/**
 * Starts a shuffled list. The first playable card plays and the rest wait in the queue. Null
 * when none of the cards can play.
 */
fun startQueue(cards: List<WatchCard>, playQueue: PlayQueue): NavTarget.Play? {
    val playable = cards.filter { it.playable && MediaTypes.isPlayable(it.mediaType) }
    val first = playable.firstOrNull() ?: return null
    if (playable.size > 1) {
        playQueue.set(playable.map { QueueEntry(it.mediaType, it.id, it.title) })
    } else {
        playQueue.clear()
    }
    return NavTarget.Play(PlayerRequest(first.mediaType, first.id), keepQueue = true)
}
