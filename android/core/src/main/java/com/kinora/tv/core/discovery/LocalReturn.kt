package com.kinora.tv.core.discovery

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.io.IOException
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Brings the client back to a local address after it fell back to the public one. A check runs
 * on a timer, after the network changes and when the app returns to the foreground. Checks wait
 * while a player is open, so a running video or watch party never changes address, and run once
 * the player closes. Each check asks the identity of the saved local addresses, and the network
 * and foreground triggers also run network service discovery, which finds a changed local address.
 */
class LocalReturn(
    private val scope: CoroutineScope,
    private val isAway: () -> Boolean,
    private val check: suspend (withDiscovery: Boolean) -> Unit,
    private val intervalMillis: Long = INTERVAL_MILLIS,
    private val networkSettleMillis: Long = NETWORK_SETTLE_MILLIS,
) {
    private val wake = Channel<Unit>(Channel.CONFLATED)
    private val discoveryWanted = AtomicBoolean(false)
    private val playersOpen = MutableStateFlow(0)
    private var job: Job? = null

    /** Starts the timer and the worker. Returns false, doing nothing, when already started. */
    @Synchronized
    fun start(): Boolean {
        if (job != null) return false
        job = scope.launch {
            launch { work() }
            while (isActive) {
                delay(intervalMillis)
                request(withDiscovery = false)
            }
        }
        return true
    }

    /** Asks for a check. withDiscovery also runs network service discovery for this check. */
    fun request(withDiscovery: Boolean) {
        if (withDiscovery) discoveryWanted.set(true)
        wake.trySend(Unit)
    }

    /** Asks for a check with discovery once the network had time to settle, for a network change. */
    fun networkChanged() {
        scope.launch {
            delay(networkSettleMillis)
            request(withDiscovery = true)
        }
    }

    /**
     * Counts open players, and checks wait while any is open. A count covers the next player
     * opening before the previous one is cleared.
     */
    fun setPlayerOpen(open: Boolean) {
        playersOpen.update { count -> if (open) count + 1 else maxOf(0, count - 1) }
    }

    private suspend fun work() {
        for (signal in wake) {
            playersOpen.first { count -> count == 0 }
            val withDiscovery = discoveryWanted.getAndSet(false)
            if (!isAway()) continue
            try {
                check(withDiscovery)
            } catch (e: CancellationException) {
                throw e
            } catch (_: IOException) {
                // An unreachable address is the normal answer away from home. The next trigger tries again.
            }
        }
    }

    companion object {
        /** How often the saved local addresses are asked while the public address is in use. */
        const val INTERVAL_MILLIS = 3 * 60_000L

        /** How long a network change is left to settle, so the TV has its new address before the check. */
        const val NETWORK_SETTLE_MILLIS = 2_000L
    }
}
