package com.kinora.tv.core.playback

import com.kinora.tv.core.model.PlaybackMarker
import com.kinora.tv.core.model.PlaybackNextItem
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class EpisodeFlowTest {
    private val next = PlaybackNextItem("episode", 502, "S1E2 The Second")
    private val intro = PlaybackMarker("intro", 20.0, 35.0)
    private val credits = PlaybackMarker("credits", 100.0, 120.0)

    private fun flow(prefs: EpisodeFlowPrefs = EpisodeFlowPrefs(), streak: AutoplayStreak = AutoplayStreak()) = EpisodeFlow(streak, prefs)

    private fun EpisodeFlow.ticks(count: Int): List<FlowAction> = (1..count).flatMap { tick() }

    @Test
    fun theSkipButtonFollowsTheMarkerUnderThePosition() {
        val flow = flow()
        flow.setItem("episode:501", listOf(credits, intro, PlaybackMarker("recap", 1.0, 1.5)), next, autoplay = true)
        assertTrue(flow.update(10.0, 120.0, playing = true, ended = false).isEmpty())
        assertNull(flow.state.skipMarker)
        flow.update(21.0, 120.0, playing = true, ended = false)
        assertEquals(intro, flow.state.skipMarker)
        assertEquals(FlowAction.Seek(35.0), flow.skip())
        flow.update(36.0, 120.0, playing = true, ended = false)
        assertNull(flow.skip())
    }

    @Test
    fun theCardCountsDownDuringTheCreditsAndPlaysTheNextEpisode() {
        val streak = AutoplayStreak()
        val flow = flow(streak = streak)
        flow.setItem("episode:501", listOf(intro, credits), next, autoplay = true)
        flow.update(99.0, 120.0, playing = true, ended = false)
        assertNull(flow.state.upNext)
        flow.update(100.5, 120.0, playing = true, ended = false)
        assertEquals(next, flow.state.upNext)
        assertEquals(Markers.UP_NEXT_COUNTDOWN_SECONDS, flow.state.upNextSeconds)
        // The card offers the next episode during the credits, so no Skip credits button shows.
        assertNull(flow.state.skipMarker)
        assertTrue(flow.ticks(9).isEmpty())
        assertEquals(1, flow.state.upNextSeconds)
        assertEquals(listOf(FlowAction.PlayNext(next)), flow.tick())
        assertEquals(1, streak.count)
    }

    @Test
    fun aPauseHoldsTheCountdown() {
        val flow = flow()
        flow.setItem("episode:501", emptyList(), next, autoplay = true)
        flow.update(95.0, 120.0, playing = true, ended = false)
        assertEquals(10, flow.state.upNextSeconds)
        flow.tick()
        flow.update(95.5, 120.0, playing = false, ended = false)
        flow.ticks(5)
        assertEquals(9, flow.state.upNextSeconds)
    }

    @Test
    fun withoutCreditsTheCardShowsBeforeTheEndAndWithoutAutoplayItHasNoCountdown() {
        val flow = flow()
        flow.setItem("episode:501", emptyList(), next, autoplay = false)
        flow.update(89.0, 120.0, playing = true, ended = false)
        assertNull(flow.state.upNext)
        flow.update(90.0, 120.0, playing = true, ended = false)
        assertEquals(next, flow.state.upNext)
        assertNull(flow.state.upNextSeconds)
        assertTrue(flow.ticks(20).isEmpty())
    }

    @Test
    fun cancelHidesTheCardUntilASeekBackBeforeIt() {
        val flow = flow()
        flow.setItem("episode:501", listOf(credits), next, autoplay = true)
        flow.update(105.0, 120.0, playing = true, ended = false)
        flow.cancelNext()
        assertNull(flow.state.upNext)
        assertTrue(flow.ticks(15).isEmpty())
        flow.update(110.0, 120.0, playing = true, ended = false)
        assertNull(flow.state.upNext)
        flow.update(50.0, 120.0, playing = true, ended = false)
        flow.update(101.0, 120.0, playing = true, ended = false)
        assertEquals(next, flow.state.upNext)
        assertEquals(10, flow.state.upNextSeconds)
    }

    @Test
    fun stillWatchingAsksAfterTheProfilesCountOfAutomaticEpisodes() {
        val streak = AutoplayStreak()
        repeat(3) { streak.increment() }
        val flow = flow(EpisodeFlowPrefs(stillWatchingAfter = 3), streak)
        flow.setItem("episode:501", emptyList(), next, autoplay = true)
        flow.update(119.0, 120.0, playing = false, ended = true)
        val actions = flow.ticks(10)
        assertEquals(listOf(FlowAction.Pause), actions)
        assertTrue(flow.state.stillWatching)
        assertNull(flow.state.upNext)
        assertEquals(listOf(FlowAction.PlayNext(next)), flow.keepWatching())
        assertEquals(0, streak.count)
        assertFalse(flow.state.stillWatching)
    }

    @Test
    fun dismissingStillWatchingKeepsTheCardAway() {
        val streak = AutoplayStreak()
        repeat(2) { streak.increment() }
        val flow = flow(EpisodeFlowPrefs(stillWatchingAfter = 2), streak)
        flow.setItem("episode:501", emptyList(), next, autoplay = true)
        flow.update(119.0, 120.0, playing = false, ended = true)
        flow.ticks(10)
        flow.dismissStillWatching()
        assertFalse(flow.state.stillWatching)
        assertNull(flow.state.upNext)
    }

    @Test
    fun zeroNeverAsksAndInputResetsTheStreak() {
        val streak = AutoplayStreak()
        repeat(10) { streak.increment() }
        val flow = flow(EpisodeFlowPrefs(stillWatchingAfter = 0), streak)
        flow.setItem("episode:501", emptyList(), next, autoplay = true)
        flow.update(119.0, 120.0, playing = false, ended = true)
        assertEquals(listOf(FlowAction.PlayNext(next)), flow.ticks(10))
        flow.userInput()
        assertEquals(0, streak.count)
    }

    @Test
    fun automaticSkipsRunOncePerMarker() {
        val flow = flow(EpisodeFlowPrefs(autoSkipIntro = true, autoSkipCredits = true))
        flow.setItem("episode:501", listOf(intro, credits), next, autoplay = false)
        assertEquals(listOf(FlowAction.Seek(35.0)), flow.update(20.5, 120.0, playing = true, ended = false))
        assertTrue(flow.update(21.0, 120.0, playing = true, ended = false).isEmpty())
        // Credits without autoplay jump to the end of the credits.
        assertEquals(listOf(FlowAction.Seek(120.0)), flow.update(100.0, 120.0, playing = true, ended = false))
    }

    @Test
    fun autoSkippedCreditsWithAutoplayStartTheNextEpisode() {
        val flow = flow(EpisodeFlowPrefs(autoSkipCredits = true))
        flow.setItem("episode:501", listOf(credits), next, autoplay = true)
        assertEquals(listOf(FlowAction.PlayNext(next)), flow.update(100.2, 120.0, playing = true, ended = false))
    }

    @Test
    fun anotherItemStartsFreshAndTheSameItemKeepsTheDismissal() {
        val flow = flow()
        flow.setItem("episode:501", listOf(credits), next, autoplay = true)
        flow.update(105.0, 120.0, playing = true, ended = false)
        flow.cancelNext()
        flow.setItem("episode:501", listOf(credits), next, autoplay = true)
        flow.update(106.0, 120.0, playing = true, ended = false)
        assertNull(flow.state.upNext)
        flow.setItem("episode:502", listOf(credits), next, autoplay = true)
        flow.update(106.0, 120.0, playing = true, ended = false)
        assertEquals(next, flow.state.upNext)
    }

    @Test
    fun turningAutoplayOnStartsTheCountdown() {
        val flow = flow()
        flow.setItem("episode:501", emptyList(), next, autoplay = false)
        flow.update(100.0, 120.0, playing = true, ended = false)
        assertNull(flow.state.upNextSeconds)
        flow.setAutoplay(true)
        assertEquals(10, flow.state.upNextSeconds)
        flow.setAutoplay(false)
        assertNull(flow.state.upNextSeconds)
    }

    @Test
    fun markerRulesMatchTheWebPlayer() {
        assertEquals(listOf(intro), Markers.usable(listOf(intro, PlaybackMarker("recap", 3.0, 3.5))))
        assertNull(Markers.upNextStart(emptyList(), 0.0))
        assertEquals(90.0, Markers.upNextStart(emptyList(), 120.0)!!, 0.0)
        // A credits marker in the first half is an opening sequence, so it does not move the card.
        assertEquals(90.0, Markers.upNextStart(listOf(PlaybackMarker("credits", 10.0, 20.0)), 120.0)!!, 0.0)
        assertEquals(0.0, Markers.upNextStart(emptyList(), 20.0)!!, 0.0)
    }
}
