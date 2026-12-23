package com.kinora.tv.core.playback

import com.kinora.tv.core.api.ApiException
import java.io.IOException
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.currentTime
import kotlinx.coroutines.test.runCurrent
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class StreamReconnectTest {
    private val scope = TestScope()
    private var attempts = 0
    private val reconnect = StreamReconnect(scope, { scope.currentTime }) { attempts += 1 }

    private fun pass(millis: Long) {
        scope.advanceTimeBy(millis)
        scope.runCurrent()
    }

    @Test
    fun waitsGrowAndItGivesUpAfterAWhileWithoutTheServer() {
        for ((index, wait) in StreamReconnect.DELAYS_MILLIS.withIndex()) {
            assertTrue(reconnect.schedule(serverAnswered = false))
            pass(wait - 1)
            assertEquals(index, attempts)
            pass(1)
            assertEquals(index + 1, attempts)
        }
        pass(StreamReconnect.GIVE_UP_MILLIS)
        assertFalse(reconnect.schedule(serverAnswered = false))
        assertFalse(reconnect.failing)
    }

    @Test
    fun aStreamThatKeepsFailingWithTheServerUpStopsSooner() {
        repeat(StreamReconnect.ANSWERED_ATTEMPTS) {
            assertTrue(reconnect.schedule(serverAnswered = true))
            pass(StreamReconnect.DELAYS_MILLIS.last())
            reconnect.opened()
        }
        assertFalse(reconnect.schedule(serverAnswered = true))
    }

    @Test
    fun aServerThatStartsUpAgainMayFailAFewRequestsFirst() {
        repeat(StreamReconnect.ANSWERED_ATTEMPTS + 1) {
            assertTrue(reconnect.schedule(serverAnswered = false))
            pass(StreamReconnect.DELAYS_MILLIS.last())
        }
        assertTrue(reconnect.schedule(serverAnswered = true))
    }

    @Test
    fun playingWellStartsTheCountsAgain() {
        repeat(StreamReconnect.ANSWERED_ATTEMPTS) {
            reconnect.schedule(serverAnswered = true)
            pass(StreamReconnect.DELAYS_MILLIS.last())
        }
        reconnect.opened()
        pass(StreamReconnect.HEALTHY_MILLIS)
        assertTrue(reconnect.schedule(serverAnswered = true))
    }

    @Test
    fun theServerComingBackRunsAWaitingAttemptOnce() {
        reconnect.tryNow()
        assertEquals(0, attempts)
        reconnect.schedule(serverAnswered = false)
        reconnect.tryNow()
        assertEquals(1, attempts)
        pass(StreamReconnect.GIVE_UP_MILLIS)
        assertEquals(1, attempts)
    }

    @Test
    fun tellsAMissingServerFromOneThatRefuses() {
        assertTrue(StreamReconnect.isServerUnreachable(IOException("timeout")))
        assertTrue(StreamReconnect.isServerUnreachable(ApiException(502, null)))
        assertTrue(StreamReconnect.isServerUnreachable(ApiException(503, null)))
        assertFalse(StreamReconnect.isServerUnreachable(ApiException(503, "The server is busy.")))
        assertFalse(StreamReconnect.isServerUnreachable(ApiException(403, null)))
    }
}
