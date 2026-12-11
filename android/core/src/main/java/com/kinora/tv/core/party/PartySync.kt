package com.kinora.tv.core.party

import com.kinora.tv.core.model.PartyState
import kotlin.math.abs

/**
 * Playback sync for watch parties, the same rules as the web player's lib/party/sync. A player
 * that drifts a little changes its rate slightly until it catches up, and only a drift past
 * SEEK_THRESHOLD_SECONDS makes it seek, since a seek stalls the picture while a small rate
 * change goes unnoticed.
 */
object PartySync {
    /** A drift at or below this plays on at the party's rate. */
    const val DRIFT_TOLERANCE_SECONDS = 0.08

    /** A drift past this seeks instead of changing the rate. */
    const val SEEK_THRESHOLD_SECONDS = 1.0

    /** A paused player seeks once it is this far from the party's position. */
    const val PAUSED_SEEK_SECONDS = 0.35

    /** The largest share the rate moves away from the party's rate while catching up. */
    const val MAX_RATE_ADJUSTMENT = 0.05

    /** A drift is closed over about this many seconds of playback. */
    const val CATCH_UP_SECONDS = 3.0

    /** Where the party is at the given server time, in epoch seconds. */
    fun expectedPosition(state: PartyState, serverNow: Double): Double {
        if (state.paused) return state.position
        val elapsed = (serverNow - state.at).coerceAtLeast(0.0)
        return state.position + elapsed * state.rate
    }

    /** What a following player does about its drift. drift is positive when the player is ahead. */
    fun correctionFor(localPosition: Double, expected: Double, paused: Boolean, rate: Double): Correction {
        val drift = localPosition - expected
        if (paused) {
            return if (abs(drift) > PAUSED_SEEK_SECONDS) Correction.Seek(expected, rate, drift) else Correction.None(rate, drift)
        }
        if (abs(drift) >= SEEK_THRESHOLD_SECONDS) return Correction.Seek(expected, rate, drift)
        if (abs(drift) <= DRIFT_TOLERANCE_SECONDS) return Correction.None(rate, drift)
        val adjustment = (drift / CATCH_UP_SECONDS).coerceIn(-MAX_RATE_ADJUSTMENT, MAX_RATE_ADJUSTMENT)
        return Correction.Rate(rate * (1 - adjustment), drift)
    }
}

/** The answer of [PartySync.correctionFor]. rate is the playback rate to play at afterwards. */
sealed interface Correction {
    val rate: Double
    val drift: Double

    data class None(override val rate: Double, override val drift: Double) : Correction

    data class Rate(override val rate: Double, override val drift: Double) : Correction

    data class Seek(val position: Double, override val rate: Double, override val drift: Double) : Correction
}

/**
 * Estimates server time minus local time, in seconds, the NTP way. Each round trip gives the
 * local time a request left, the server time in the answer and the local time the answer came
 * back, and the answer is taken as stamped halfway through. Of the recent samples the one with
 * the shortest round trip wins, since queueing delays make the halves uneven.
 */
class ServerClock {
    private data class Sample(val offset: Double, val roundTrip: Double)

    private val samples = ArrayDeque<Sample>()
    private var seeded: Double? = null

    fun addSample(sentAt: Double, serverTime: Double, receivedAt: Double) {
        if (receivedAt < sentAt) return
        samples.addLast(Sample(serverTime - (sentAt + receivedAt) / 2, receivedAt - sentAt))
        if (samples.size > MAX_SAMPLES) samples.removeFirst()
    }

    /** An offset from a one-way message, used until the first round trip completes. */
    fun seed(serverTime: Double, receivedAt: Double) {
        seeded = serverTime - receivedAt
    }

    fun hasSamples(): Boolean = samples.isNotEmpty()

    fun offset(): Double = samples.minByOrNull { it.roundTrip }?.offset ?: seeded ?: 0.0

    /** The server time at the given local time, both in seconds. */
    fun serverNow(localNow: Double): Double = localNow + offset()

    companion object {
        const val MAX_SAMPLES = 12
    }
}
