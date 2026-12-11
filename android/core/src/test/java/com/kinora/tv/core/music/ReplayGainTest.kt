package com.kinora.tv.core.music

import com.kinora.tv.core.TestServer
import com.kinora.tv.core.api.ApiTransport
import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.api.ServerProvider
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.abs
import kotlin.math.pow

class ReplayGainTest {
    @Test
    fun offMissingOrUnknownGainPlaysUnchanged() {
        assertEquals(GainPlan.NONE, GainPlan.of(null))
        assertEquals(GainPlan.NONE, GainPlan.of(TrackGain(mode = "off", gainDb = -6.0)))
        assertEquals(GainPlan.NONE, GainPlan.of(TrackGain(mode = "track", gainDb = null)))
        assertTrue(GainPlan.NONE.isUnity)
    }

    @Test
    fun aLoweringGainKeepsTheCeilingAtTheGainedPeak() {
        val plan = GainPlan.of(TrackGain(mode = "track", gainDb = -6.0, trackGain = -6.0, trackPeak = 1.0))
        assertEquals(10.0.pow(-6.0 / 20), plan.factor, 1e-9)
        assertEquals(10.0.pow(-6.0 / 20), plan.ceiling, 1e-9)
    }

    @Test
    fun aRaisingGainIsLimitedAtThePeakAndNeverPastFullScale() {
        val quiet = GainPlan.of(TrackGain(mode = "track", gainDb = 4.0, trackPeak = 0.5))
        assertEquals(10.0.pow(4.0 / 20), quiet.factor, 1e-9)
        // The peak of 0.5 raised by 4 dB stays below full scale, so the ceiling sits there.
        assertEquals(0.5 * 10.0.pow(4.0 / 20), quiet.ceiling, 1e-9)
        val loud = GainPlan.of(TrackGain(mode = "track", gainDb = 4.0, trackPeak = 0.9))
        assertEquals(1.0, loud.ceiling, 1e-9)
        val unknownPeak = GainPlan.of(TrackGain(mode = "track", gainDb = 3.0))
        assertEquals(10.0.pow(GainPlan.UNKNOWN_PEAK_CEILING_DB / 20), unknownPeak.ceiling, 1e-9)
    }

    @Test
    fun albumModeUsesTheAlbumPeakWhenTheAlbumGainApplied() {
        val album = GainPlan.of(TrackGain(mode = "album", gainDb = 2.0, trackPeak = 0.3, albumGain = 2.0, albumPeak = 0.6))
        assertEquals(0.6 * 10.0.pow(2.0 / 20), album.ceiling, 1e-9)
        val fallback = GainPlan.of(TrackGain(mode = "album", gainDb = 2.0, trackPeak = 0.3, albumGain = null, albumPeak = 0.6))
        assertEquals(0.3 * 10.0.pow(2.0 / 20), fallback.ceiling, 1e-9)
    }

    @Test
    fun limiterAppliesTheGainBelowTheCeiling() {
        val limiter = GainLimiter(48_000)
        val samples = shortArrayOf(1000, -1000, 2000, -2000)
        limiter.process(samples, samples.size, 2, GainPlan(2.0, 1.0))
        assertEquals(listOf<Short>(2000, -2000, 4000, -4000), samples.toList())
    }

    @Test
    fun limiterHoldsPeaksAtTheCeilingAndLetsGoAfterwards() {
        val sampleRate = 48_000
        val limiter = GainLimiter(sampleRate)
        val plan = GainPlan(4.0, 0.5)
        val ceiling = 0.5 * Short.MAX_VALUE
        val loud = ShortArray(200) { if (it % 2 == 0) 20_000 else -20_000 }
        limiter.process(loud, loud.size, 2, plan)
        loud.forEach { assertTrue("$it passed the ceiling", abs(it.toDouble()) <= ceiling + 1) }
        // Quiet audio right after the peak is still held down, then returns to the full gain.
        val quiet = ShortArray(2) { 1000 }
        limiter.process(quiet, quiet.size, 2, plan)
        assertTrue(quiet[0] < 4000)
        val later = ShortArray(sampleRate) { 1000 }
        limiter.process(later, later.size, 2, plan)
        assertEquals(4000, later.last().toInt())
    }

    @Test
    fun unityPlanLeavesSamplesAlone() {
        val samples = shortArrayOf(Short.MAX_VALUE, Short.MIN_VALUE, 7)
        GainLimiter(44_100).process(samples, samples.size, 1, GainPlan.NONE)
        assertEquals(listOf(Short.MAX_VALUE, Short.MIN_VALUE, 7.toShort()), samples.toList())
    }

    @Test
    fun musicRoutesParseStrictly() {
        TestServer().use { server ->
            val api = MusicApi(ApiTransport(server.signedInClient, ServerProvider { server.root }))
            val strict = Json(from = KinoraJson) { ignoreUnknownKeys = false }
            val gainBody =
                """{"mode":"album","gainDb":-3.2,"trackGain":-4.1,"trackPeak":0.98,"albumGain":-3.2,"albumPeak":0.99,"loudness":-13.9}"""
            server.json("""{"replayGainMode":"album"}""")
            server.json(gainBody)
            runBlocking {
                assertEquals(MusicPreferences.MODE_ALBUM, api.preferences().replayGainMode)
                val gain = api.trackGain(9_100_501)
                assertEquals(strict.decodeFromString(TrackGain.serializer(), gainBody), gain)
                assertEquals(-3.2, gain.gainDb!!, 0.0)
            }
            assertEquals("/api/v1/music/preferences", server.server.takeRequest().url.encodedPath)
            assertEquals("/api/v1/music/tracks/9100501/gain", server.server.takeRequest().url.encodedPath)
        }
    }
}
