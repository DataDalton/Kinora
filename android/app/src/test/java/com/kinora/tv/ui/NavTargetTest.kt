package com.kinora.tv.ui

import com.kinora.tv.core.api.ApiException
import com.kinora.tv.core.model.CardProgress
import com.kinora.tv.core.model.ShowRef
import com.kinora.tv.core.model.WatchCard
import com.kinora.tv.player.PlayQueue
import com.kinora.tv.player.PlayerRequest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.io.IOException

class NavTargetTest {
    private fun card(type: String, id: Long, playable: Boolean = true, show: ShowRef? = null) =
        WatchCard(type, id, "t", playable = playable, show = show, progress = CardProgress(1.0, 2.0, false))

    @Test
    fun cardsFollowTheWebRules() {
        assertEquals(NavTarget.Play(PlayerRequest("movie", 1)), cardTarget(card("movie", 1), "continue"))
        assertEquals(NavTarget.Detail("movie", 1), cardTarget(card("movie", 1), "recent"))
        val episode = card("episode", 5, show = ShowRef("show", 9, "S"))
        assertEquals(NavTarget.Play(PlayerRequest("episode", 5)), cardTarget(episode, "nextup"))
        assertEquals(NavTarget.Detail("show", 9), cardTarget(episode, "coming"))
        assertEquals(NavTarget.Play(PlayerRequest("episode", 5)), cardTarget(episode, "catchup"))
        assertEquals(NavTarget.Detail("show", 9), cardTarget(episode, "because"))
        assertEquals(NavTarget.Play(PlayerRequest("track", 3)), cardTarget(card("track", 3)))
        assertNull(cardTarget(card("track", 3, playable = false)))
    }

    @Test
    fun aQueueStartsAtTheFirstPlayableCard() {
        val queue = PlayQueue()
        val target = startQueue(listOf(card("movie", 1, playable = false), card("movie", 2), card("episode", 3)), queue)
        assertEquals(NavTarget.Play(PlayerRequest("movie", 2), keepQueue = true), target)
        assertEquals(listOf(2L, 3L), queue.entries.value.map { it.mediaId })
        assertNull(queue.next("episode", 3))
        assertNull(startQueue(listOf(card("movie", 1, playable = false)), queue))
    }

    @Test
    fun errorsReadPlainly() {
        assertEquals("Too many tries. Wait 45 seconds and try again.", describeError(ApiException(429, null, 45)))
        assertEquals("The server could not be reached.", describeError(IOException("x")))
        assertEquals("No media view permission", describeError(ApiException(403, "No media view permission")))
        assertEquals("That PIN is wrong.", describeProfileError(ApiException(403, "The PIN is wrong.")))
    }
}
