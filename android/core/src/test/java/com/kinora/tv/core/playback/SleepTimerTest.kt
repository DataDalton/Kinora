package com.kinora.tv.core.playback

import com.kinora.tv.core.model.PlaybackMarker
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SleepTimerTest {
    @Test
    fun minutesFadeOverTheLastSecondsAndRunOut() {
        val timer = SleepTimer.minutes(15, 0)
        val start = SleepState.of(timer, 0, 0.0, null)
        assertEquals(1.0, start.volumeFactor, 0.0)
        assertEquals(900.0, start.secondsLeft!!, 0.0)
        val fading = SleepState.of(timer, ((900 - SleepTimer.FADE_SECONDS / 2) * 1000).toLong(), 0.0, null)
        assertEquals(0.5, fading.volumeFactor, 0.001)
        assertFalse(fading.done)
        val over = SleepState.of(timer, 900_000, 0.0, null)
        assertTrue(over.done)
        assertEquals(0.0, over.volumeFactor, 0.0)
    }

    @Test
    fun anItemTimerFollowsThePositionAndStopsAtTheCredits() {
        val markers = listOf(PlaybackMarker("credits", 1400.0, 1500.0))
        assertEquals(1400.0, SleepTimer.itemEnd(markers, 100.0, 1500.0)!!, 0.0)
        assertEquals(1500.0, SleepTimer.itemEnd(markers, 1450.0, 1500.0)!!, 0.0)
        assertNull(SleepTimer.itemEnd(markers, 0.0, 0.0))
        val near = SleepState.of(SleepTimer.ItemEnd, 0, 1390.0, 1400.0)
        assertEquals(10 / SleepTimer.FADE_SECONDS, near.volumeFactor, 0.001)
        assertTrue(SleepState.of(SleepTimer.ItemEnd, 0, 1400.0, 1400.0).done)
        assertEquals(SleepState.IDLE, SleepState.of(SleepTimer.ItemEnd, 0, 5.0, null))
        assertEquals(SleepState.IDLE, SleepState.of(null, 0, 5.0, 10.0))
    }

    @Test
    fun labelsMatchTheWebPlayer() {
        assertNull(SleepTimer.label(null))
        assertEquals("11 min left", SleepTimer.label(601.0))
        assertEquals("43 s left", SleepTimer.label(42.2))
    }
}
