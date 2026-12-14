package com.kinora.tv.core.playback

import com.kinora.tv.core.model.MusicSettings
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PlayerControlsTest {
    @Test
    fun frameStepUsesTheSessionRateOrTheFallback() {
        assertEquals(24.0, FrameStep.fps(null), 0.0)
        assertEquals(24.0, FrameStep.fps(0.0), 0.0)
        assertEquals(24.0, FrameStep.fps(Double.NaN), 0.0)
        assertEquals(23.976, FrameStep.fps(23.976), 0.0)
    }

    @Test
    fun frameStepLandsOnTheNextAndPreviousFrame() {
        val fps = 25.0
        // At 25 frames a second each frame lasts 40 ms.
        assertEquals(40L, FrameStep.targetMs(0, fps, 1))
        assertEquals(80L, FrameStep.targetMs(40, fps, 1))
        assertEquals(80L, FrameStep.targetMs(79, fps, 1))
        assertEquals(40L, FrameStep.targetMs(80, fps, -1))
        assertEquals(0L, FrameStep.targetMs(10, fps, -1))
        // A rate with a fraction still moves one whole frame per step.
        val ntsc = 24000.0 / 1001
        var position = 0L
        repeat(100) { step ->
            position = FrameStep.targetMs(position, ntsc, 1)
            assertEquals(step + 1L, FrameStep.frameAt(position, ntsc))
        }
        repeat(100) { step ->
            position = FrameStep.targetMs(position, ntsc, -1)
            assertEquals(99L - step, FrameStep.frameAt(position, ntsc))
        }
    }

    @Test
    fun speedsGoFromAQuarterToThreeInQuarters() {
        assertEquals(12, PlaybackSpeeds.ALL.size)
        assertEquals(0.25f, PlaybackSpeeds.ALL.first())
        assertEquals(3.0f, PlaybackSpeeds.ALL.last())
        assertEquals(1.25f, PlaybackSpeeds.step(1f, 1))
        assertEquals(0.25f, PlaybackSpeeds.step(0.25f, -1))
        assertEquals(3.0f, PlaybackSpeeds.step(3.0f, 1))
        assertEquals("Normal", PlaybackSpeeds.label(1f))
        assertEquals("2x", PlaybackSpeeds.label(2f))
        assertEquals("0.75x", PlaybackSpeeds.label(0.75f))
    }

    @Test
    fun musicOrderFollowsRepeat() {
        val songs = listOf(1L, 2L, 3L)
        val off = MusicSettings()
        assertEquals(2L, MusicOrder.next(songs, 1L, off, setOf(1L)) { 0 })
        assertNull(MusicOrder.next(songs, 3L, off, setOf(3L)) { 0 })
        val all = MusicSettings(repeat = MusicSettings.REPEAT_ALL)
        assertEquals(1L, MusicOrder.next(songs, 3L, all, setOf(3L)) { 0 })
        val one = MusicSettings(repeat = MusicSettings.REPEAT_ONE)
        assertEquals(1L, MusicOrder.next(songs, 3L, one, setOf(3L)) { 0 })
    }

    @Test
    fun shufflePlaysEverySongOncePerPass() {
        val songs = (1L..6L).toList()
        val settings = MusicSettings(shuffle = true)
        var current = 1L
        var played = setOf(current)
        val heard = mutableListOf(current)
        while (true) {
            val next = MusicOrder.next(songs, current, settings, played) { it - 1 } ?: break
            played = MusicOrder.afterPlaying(songs, played, next)
            heard += next
            current = next
        }
        assertEquals(songs.toSet(), heard.toSet())
        assertEquals(songs.size, heard.size)
        assertNull(MusicOrder.next(songs, current, settings, played) { 0 })
        // With repeat on the shuffle starts a new pass.
        val again = MusicOrder.next(songs, current, settings.copy(repeat = MusicSettings.REPEAT_ALL), played) { 0 }
        assertTrue(again != null && again != current)
    }
}
