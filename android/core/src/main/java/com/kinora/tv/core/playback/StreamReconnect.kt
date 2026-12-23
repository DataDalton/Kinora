package com.kinora.tv.core.playback

import com.kinora.tv.core.api.ApiException
import com.kinora.tv.core.api.NoServerException
import com.kinora.tv.core.api.UnexpectedResponseException
import java.io.IOException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/**
 * Times the attempts to open a dropped stream again, with the same waits as the web player.
 * now gives milliseconds, so tests can pass a simulated clock.
 */
class StreamReconnect(
    private val scope: CoroutineScope,
    private val now: () -> Long = System::currentTimeMillis,
    private val attempt: () -> Unit,
) {
    private var timer: Job? = null
    private var attempts = 0

    // Failures the server answered. The ones while it was unreachable don't count here, since a
    // server that starts up again can fail a few requests first.
    private var answeredFailures = 0
    private var failingSince: Long? = null
    private var openedAt: Long? = null

    /** Whether the stream dropped and has not opened again since. */
    val failing: Boolean get() = failingSince != null && openedAt == null

    /** Plans the next attempt. False once the player should show the error instead. */
    fun schedule(serverAnswered: Boolean): Boolean {
        val time = now()
        openedAt?.let { if (time - it >= HEALTHY_MILLIS) reset() }
        openedAt = null
        val since = failingSince ?: time.also { failingSince = it }
        if (serverAnswered) answeredFailures += 1
        val exhausted = if (serverAnswered) answeredFailures > ANSWERED_ATTEMPTS else time - since >= GIVE_UP_MILLIS
        if (exhausted) {
            cancel()
            return false
        }
        clearTimer()
        val wait = DELAYS_MILLIS[attempts.coerceAtMost(DELAYS_MILLIS.lastIndex)]
        timer = scope.launch {
            delay(wait)
            timer = null
            run()
        }
        return true
    }

    /** Runs a waiting attempt at once, such as when the server answers again. */
    fun tryNow() {
        if (timer == null) return
        clearTimer()
        run()
    }

    /** The stream is open again. */
    fun opened() {
        clearTimer()
        openedAt = now()
    }

    /** Drops a waiting attempt and starts the counts again. */
    fun cancel() {
        clearTimer()
        reset()
    }

    private fun run() {
        attempts += 1
        attempt()
    }

    private fun clearTimer() {
        timer?.cancel()
        timer = null
    }

    private fun reset() {
        attempts = 0
        answeredFailures = 0
        failingSince = null
        openedAt = null
    }

    companion object {
        /** Waits before each attempt. The last one repeats. */
        val DELAYS_MILLIS = listOf(1_000L, 2_000L, 4_000L, 8_000L, 15_000L)

        /** How long the player keeps trying while the server can't be reached. */
        const val GIVE_UP_MILLIS = 5 * 60_000L

        /** Attempts while the server answers but the stream keeps failing. */
        const val ANSWERED_ATTEMPTS = 4

        /** A stream that played this long after a reconnect starts the counts again when it drops. */
        const val HEALTHY_MILLIS = 30_000L

        const val RECONNECTING_MESSAGE = "Connection lost. Reconnecting"
        const val UNREACHABLE_MESSAGE =
            "The server can't be reached. Check that it is running and that this TV is connected to the network."

        private const val SERVER_ERROR = 500
        private const val BAD_GATEWAY = 502
        private const val UNAVAILABLE = 503
        private const val GATEWAY_TIMEOUT = 504

        /** True when the server failed at the request itself, as it may while it still starts up. */
        fun isServerFailure(error: IOException): Boolean = error is ApiException && error.status >= SERVER_ERROR

        /** True when no answer came, or a proxy answered that the server behind it is down. */
        fun isServerUnreachable(error: IOException): Boolean = when (error) {
            is ApiException ->
                error.status == BAD_GATEWAY || error.status == GATEWAY_TIMEOUT || (error.status == UNAVAILABLE && error.detail == null)

            is NoServerException, is UnexpectedResponseException -> false

            else -> true
        }
    }
}
