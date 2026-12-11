package com.kinora.tv.core.playback

import com.kinora.tv.core.model.PlaybackSubtitleTrack
import com.kinora.tv.core.model.SavedSubtitleOffset
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.io.IOException

@OptIn(ExperimentalCoroutinesApi::class)
class SubtitleDelaysTest {
    private val target = OffsetTarget("episode", 501, 7, "play-1")
    private val tracks = listOf(PlaybackSubtitleTrack(3, offsetMs = 250), PlaybackSubtitleTrack(4, offsetMs = 33), PlaybackSubtitleTrack(5))

    @Test
    fun limitsStepsAndLabelsMatchTheWebPlayer() {
        assertEquals(50, SubtitleOffsets.clamp(26))
        assertEquals(0, SubtitleOffsets.clamp(24))
        assertEquals(-50, SubtitleOffsets.clamp(-26))
        assertEquals(10_000, SubtitleOffsets.clamp(12_345))
        assertEquals(-10_000, SubtitleOffsets.clamp(-99_999))
        assertEquals("0.00 s", SubtitleOffsets.format(0))
        assertEquals("+0.25 s", SubtitleOffsets.format(250))
        assertEquals("-1.50 s", SubtitleOffsets.format(-1500))
        assertEquals("+10.00 s", SubtitleOffsets.format(10_000))
    }

    @Test
    fun aSessionStartsWithTheStoredDelays() = runTest {
        val delays = SubtitleDelays({ error("not saved") }, backgroundScope)
        delays.reset(target, tracks)
        assertEquals(250, delays.offsetOf(3))
        assertEquals(50, delays.offsetOf(4))
        assertEquals(0, delays.offsetOf(5))
        assertEquals(0, delays.offsetOf(99))
    }

    @Test
    fun aRunOfChangesSavesOnceAfterThePause() = runTest {
        val sent = mutableListOf<SubtitleOffsetRequest>()
        var changes = 0
        val delays = SubtitleDelays({
            sent += it
            SavedSubtitleOffset(7, it.track, "s:3", it.offsetMs)
        }, backgroundScope) { changes++ }
        delays.reset(target, tracks)
        assertEquals(300, delays.nudge(3, 50))
        assertEquals(350, delays.nudge(3, 50))
        assertEquals(400, delays.nudge(3, 50))
        advanceTimeBy(SubtitleOffsets.SAVE_DELAY_MS - 1)
        runCurrent()
        assertEquals(emptyList<SubtitleOffsetRequest>(), sent)
        advanceTimeBy(2)
        runCurrent()
        assertEquals(listOf(SubtitleOffsetRequest("episode", 501, 3, 400, 7, "play-1")), sent)
        assertEquals(400, delays.offsetOf(3))
        assertNull(delays.error)
        assertEquals(5, changes)
    }

    @Test
    fun theServersValueReplacesTheShownOneUnlessANewerChangeWaits() = runTest {
        val delays = SubtitleDelays({ SavedSubtitleOffset(7, it.track, "s:3", 1000) }, backgroundScope)
        delays.reset(target, tracks)
        delays.set(3, 500)
        advanceTimeBy(SubtitleOffsets.SAVE_DELAY_MS + 1)
        runCurrent()
        assertEquals(1000, delays.offsetOf(3))
    }

    @Test
    fun aFailedSaveKeepsTheDelayAndReportsIt() = runTest {
        var fail = true
        val delays = SubtitleDelays({
            if (fail) throw IOException("down")
            SavedSubtitleOffset(7, it.track, "s:3", it.offsetMs)
        }, backgroundScope)
        delays.reset(target, tracks)
        delays.set(3, -500)
        advanceTimeBy(SubtitleOffsets.SAVE_DELAY_MS + 1)
        runCurrent()
        assertEquals(-500, delays.offsetOf(3))
        assertEquals("The subtitle delay could not be saved.", delays.error)
        fail = false
        delays.set(3, -450)
        advanceTimeBy(SubtitleOffsets.SAVE_DELAY_MS + 1)
        runCurrent()
        assertNull(delays.error)
    }

    @Test
    fun aNewSessionOfTheSameFileKeepsAChangeThatWaitsToBeSaved() = runTest {
        val sent = mutableListOf<SubtitleOffsetRequest>()
        val delays = SubtitleDelays({
            sent += it
            SavedSubtitleOffset(7, it.track, "s:3", it.offsetMs)
        }, backgroundScope)
        delays.reset(target, tracks)
        delays.set(3, 900)
        // An audio change opens a new session that still lists the old stored delay.
        delays.reset(target.copy(playSessionId = "play-2"), tracks)
        assertEquals(900, delays.offsetOf(3))
        advanceTimeBy(SubtitleOffsets.SAVE_DELAY_MS + 1)
        runCurrent()
        assertEquals(900, sent.single().offsetMs)
        // Another file starts from its own stored delays.
        delays.set(3, 1200)
        delays.reset(OffsetTarget("episode", 502, 8, "play-3"), tracks)
        assertEquals(250, delays.offsetOf(3))
    }
}
