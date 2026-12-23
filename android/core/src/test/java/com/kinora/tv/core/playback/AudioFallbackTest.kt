package com.kinora.tv.core.playback

import com.kinora.tv.core.model.DeviceCapabilities
import com.kinora.tv.core.playback.AudioFallback.Step
import org.junit.Assert.assertEquals
import org.junit.Test

class AudioFallbackTest {
    private var time = 0L
    private val fallback = AudioFallback { time }
    private val tv = DeviceCapabilities(audioCodecs = listOf("aac", "eac3", "flac"))

    private fun restarts(session: String, codec: String?, count: Int): Step = List(count) { fallback.onDecoderRestart(session, codec) }.last()

    @Test
    fun repeatedRestartsOpenTheStreamWithoutTheFormat() {
        assertEquals(Step.KEEP, restarts("one", "flac", AudioFallback.REPEATED - 1))
        assertEquals(tv, fallback.narrow(tv))
        assertEquals(Step.REOPEN, fallback.onDecoderRestart("one", "flac"))
        assertEquals(listOf("aac", "eac3"), fallback.narrow(tv).audioCodecs)
    }

    @Test
    fun restartsFarApartLeaveTheStreamAlone() {
        repeat(AudioFallback.REPEATED * 3) {
            assertEquals(Step.KEEP, fallback.onDecoderRestart("one", "flac"))
            time += AudioFallback.WINDOW_MILLIS
        }
    }

    @Test
    fun restartsOfAnotherSessionDoNotAddUp() {
        restarts("one", "flac", AudioFallback.REPEATED - 1)
        assertEquals(Step.KEEP, fallback.onDecoderRestart("two", "flac"))
    }

    @Test
    fun theLeftSessionIsIgnoredWhileTheNextOneOpens() {
        restarts("one", "flac", AudioFallback.REPEATED)
        assertEquals(Step.KEEP, restarts("one", "flac", AudioFallback.REPEATED * 2))
        assertEquals(Step.KEEP, fallback.onAudioFailure("one", "flac"))
    }

    @Test
    fun aFailureMovesOnThroughTheFormatsAndEndsWithAMessage() {
        assertEquals(Step.REOPEN, fallback.onAudioFailure("one", "eac3"))
        assertEquals(Step.REOPEN, fallback.onAudioFailure("two", "flac"))
        assertEquals(listOf("aac"), fallback.narrow(tv).audioCodecs)
        assertEquals(Step.GIVE_UP, fallback.onAudioFailure("three", "aac"))
    }

    @Test
    fun aFormatThatFailsAgainOrIsUnknownGivesUp() {
        fallback.onAudioFailure("one", "flac")
        assertEquals(Step.GIVE_UP, restarts("two", "flac", AudioFallback.REPEATED))
        assertEquals(Step.GIVE_UP, fallback.onAudioFailure("three", null))
    }
}
