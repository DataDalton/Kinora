package com.kinora.tv.core.party

import com.kinora.tv.core.model.PartyState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class PartySyncTest {
    @Test
    fun expectedPositionMovesWithTheRateWhilePlaying() {
        val playing = PartyState(paused = false, position = 100.0, rate = 1.5, at = 1_000.0)
        assertEquals(103.0, PartySync.expectedPosition(playing, 1_002.0), 1e-9)
        // A server time before the change never moves the position back.
        assertEquals(100.0, PartySync.expectedPosition(playing, 999.0), 1e-9)
        val paused = playing.copy(paused = true)
        assertEquals(100.0, PartySync.expectedPosition(paused, 1_050.0), 1e-9)
    }

    @Test
    fun smallDriftPlaysOnAtThePartyRate() {
        val correction = PartySync.correctionFor(10.05, 10.0, paused = false, rate = 1.0)
        assertTrue(correction is Correction.None)
        assertEquals(1.0, correction.rate, 0.0)
    }

    @Test
    fun driftBelowTheSeekThresholdChangesTheRateByAtMostFivePercent() {
        val ahead = PartySync.correctionFor(10.9, 10.0, paused = false, rate = 1.0)
        assertTrue(ahead is Correction.Rate)
        assertEquals(0.95, ahead.rate, 1e-9)
        val behind = PartySync.correctionFor(9.85, 10.0, paused = false, rate = 1.0)
        assertTrue(behind is Correction.Rate)
        assertEquals(1.05, behind.rate, 1e-9)
        val slightlyBehind = PartySync.correctionFor(9.85, 10.0, paused = false, rate = 1.0)
        assertTrue(slightlyBehind.rate > 1.0 && slightlyBehind.rate <= 1.0 * (1 + PartySync.MAX_RATE_ADJUSTMENT))
        val gentle = PartySync.correctionFor(10.15, 10.0, paused = false, rate = 2.0)
        assertEquals(2.0 * (1 - 0.05), gentle.rate, 1e-9)
    }

    @Test
    fun onlyADriftPastOneSecondSeeks() {
        val justUnder = PartySync.correctionFor(10.99, 10.0, paused = false, rate = 1.0)
        assertTrue(justUnder is Correction.Rate)
        val past = PartySync.correctionFor(11.0, 10.0, paused = false, rate = 1.0)
        assertTrue(past is Correction.Seek)
        assertEquals(10.0, (past as Correction.Seek).position, 0.0)
        assertEquals(1.0, past.rate, 0.0)
    }

    @Test
    fun aPausedPlayerSeeksPastASmallerGap() {
        assertTrue(PartySync.correctionFor(10.3, 10.0, paused = true, rate = 1.0) is Correction.None)
        assertTrue(PartySync.correctionFor(10.4, 10.0, paused = true, rate = 1.0) is Correction.Seek)
    }

    @Test
    fun clockTakesTheSampleWithTheShortestRoundTrip() {
        val clock = ServerClock()
        assertEquals(0.0, clock.offset(), 0.0)
        clock.seed(serverTime = 1_005.0, receivedAt = 1_000.0)
        assertEquals(5.0, clock.offset(), 1e-9)
        // Server 3 seconds ahead, 0.2 s round trip, then a slow one whose halves were uneven.
        clock.addSample(sentAt = 100.0, serverTime = 103.1, receivedAt = 100.2)
        clock.addSample(sentAt = 200.0, serverTime = 203.9, receivedAt = 201.0)
        assertEquals(3.0, clock.offset(), 1e-9)
        assertEquals(53.0, clock.serverNow(50.0), 1e-9)
        // An answer that came back before it left is ignored.
        clock.addSample(sentAt = 300.0, serverTime = 400.0, receivedAt = 299.0)
        assertEquals(3.0, clock.offset(), 1e-9)
    }

    @Test
    fun clockKeepsOnlyTheRecentSamples() {
        val clock = ServerClock()
        clock.addSample(0.0, 10.0, 0.0)
        repeat(ServerClock.MAX_SAMPLES) { index -> clock.addSample(index + 1.0, index + 1.5 + 2.0, index + 2.0) }
        assertEquals(2.0, clock.offset(), 1e-9)
    }
}
