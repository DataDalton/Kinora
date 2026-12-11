package com.kinora.tv.core.discovery

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import okhttp3.HttpUrl
import okhttp3.tls.HeldCertificate
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException
import java.util.Collections

@OptIn(ExperimentalCoroutinesApi::class)
class LocalReturnTest {
    /** Answers with the identity the function gives for an address, unreachable when it gives null. */
    private class Probe(private val answer: (String) -> ServerIdentity?) : IdentityProbe {
        val asked: MutableList<String> = Collections.synchronizedList(mutableListOf())

        override suspend fun identity(server: HttpUrl, timeoutMillis: Long): ServerIdentity? {
            asked += server.toString()
            return answer(server.toString()) ?: throw IOException("refused")
        }
    }

    private class Store(var saved: SavedServer) : SavedServerStore {
        override suspend fun savedServer(): SavedServer = saved

        override suspend fun saveServer(server: SavedServer) {
            saved = server
        }
    }

    private val home = ServerIdentity(
        serverId = "server-1",
        name = "Living room",
        localAddresses = listOf("https://192.168.1.20"),
        publicAddress = "https://watch.example.com",
    )

    private val onPublic = SavedServer(
        address = "https://watch.example.com",
        source = AddressSource.Public,
        serverId = "server-1",
        localAddresses = listOf("https://192.168.1.20"),
        publicAddress = "https://watch.example.com",
    )

    private fun resolver(probe: IdentityProbe, granted: Boolean = true) = ServerResolver(
        probe,
        NoServerDiscovery,
        localTimeoutMillis = 200,
        publicTimeoutMillis = 200,
        discoveryTimeoutMillis = 200,
        localNetwork = { granted },
    )

    private fun localReturn(scope: CoroutineScope, isAway: () -> Boolean, calls: MutableList<Boolean>) = LocalReturn(
        scope,
        isAway = isAway,
        check = { withDiscovery -> calls += withDiscovery },
        intervalMillis = 60_000,
        networkSettleMillis = 1_000,
    )

    @Test
    fun checksWaitUntilEveryPlayerIsClosed() = runTest {
        val calls = mutableListOf<Boolean>()
        val watcher = localReturn(backgroundScope, { true }, calls)
        assertTrue(watcher.start())
        assertFalse(watcher.start())
        watcher.setPlayerOpen(true)
        watcher.request(withDiscovery = true)
        runCurrent()
        assertEquals(emptyList<Boolean>(), calls)
        // The next player opens before the previous one is cleared.
        watcher.setPlayerOpen(true)
        watcher.setPlayerOpen(false)
        runCurrent()
        assertEquals(emptyList<Boolean>(), calls)
        watcher.setPlayerOpen(false)
        runCurrent()
        assertEquals(listOf(true), calls)
    }

    @Test
    fun theTimerChecksOnlyWhileAway() = runTest {
        val calls = mutableListOf<Boolean>()
        var away = true
        val watcher = localReturn(backgroundScope, { away }, calls)
        watcher.start()
        advanceTimeBy(60_001)
        runCurrent()
        assertEquals(listOf(false), calls)
        away = false
        advanceTimeBy(60_000)
        runCurrent()
        assertEquals(listOf(false), calls)
    }

    @Test
    fun aNetworkChangeWaitsToSettleAndRunsDiscovery() = runTest {
        val calls = mutableListOf<Boolean>()
        val watcher = localReturn(backgroundScope, { true }, calls)
        watcher.start()
        watcher.networkChanged()
        advanceTimeBy(999)
        runCurrent()
        assertEquals(emptyList<Boolean>(), calls)
        advanceTimeBy(2)
        runCurrent()
        assertEquals(listOf(true), calls)
    }

    @Test
    fun anUnreachableCheckDoesNotStopLaterChecks() = runTest {
        var attempts = 0
        val watcher = LocalReturn(backgroundScope, isAway = { true }, check = {
            attempts++
            throw IOException("refused")
        })
        watcher.start()
        watcher.request(withDiscovery = false)
        runCurrent()
        watcher.request(withDiscovery = false)
        runCurrent()
        assertEquals(2, attempts)
    }

    @Test
    fun theLocatorMovesBackFromThePublicAddress() = runBlocking {
        val probe = Probe { address -> home.takeIf { address == "https://192.168.1.20/" || address == "https://watch.example.com/" } }
        val store = Store(onPublic)
        val switched = mutableListOf<String>()
        val locator = ServerLocator(store, resolver(probe), onSwitch = { _, address -> switched += address.toString() })
        assertTrue(locator.returnToLocal(withDiscovery = false))
        assertEquals(listOf("https://192.168.1.20/"), switched)
        assertEquals(AddressSource.Local, store.saved.source)
        assertFalse(probe.asked.contains("https://watch.example.com/"))
    }

    @Test
    fun theLocatorLeavesALocalAddressAndOnlyAsksLocalAddresses() = runBlocking {
        val probe = Probe { home }
        val atHome = Store(onPublic.copy(address = "https://192.168.1.20", source = AddressSource.Local))
        assertFalse(ServerLocator(atHome, resolver(probe), onSwitch = { _, _ -> }).returnToLocal(withDiscovery = true))
        assertEquals(emptyList<String>(), probe.asked.toList())

        // A typed domain is not a local address, so it is never a place to move back to.
        val typedDomain = Store(onPublic.copy(localAddresses = emptyList(), chosenAddress = "https://kinora.example.org"))
        assertFalse(ServerLocator(typedDomain, resolver(probe), onSwitch = { _, _ -> }).returnToLocal(withDiscovery = false))
        assertEquals(emptyList<String>(), probe.asked.toList())

        val noPermission = Store(onPublic)
        assertFalse(ServerLocator(noPermission, resolver(probe, granted = false), onSwitch = { _, _ -> }).returnToLocal(withDiscovery = false))
        assertEquals(emptyList<String>(), probe.asked.toList())
    }

    @Test
    fun aNewRootFromThePublicAddressIsUsedForTheLocalAddressesInTheSameSearch() = runBlocking {
        val oldRoot = HeldCertificate.Builder().certificateAuthority(0).commonName("Old Root").build().certificatePem()
        val newRoot = HeldCertificate.Builder().certificateAuthority(0).commonName("New Root").build().certificatePem()
        // The local address passes the pinned check only once the new root is pinned.
        var pinned = oldRoot
        val probe = Probe { address ->
            when (address) {
                "https://192.168.1.20/" -> home.takeIf { pinned == newRoot }
                "https://watch.example.com/" -> home.copy(rootCertificate = newRoot)
                else -> null
            }
        }
        val store = Store(onPublic.copy(address = "https://192.168.1.20", source = AddressSource.Local, rootCertificate = oldRoot))
        val switched = mutableListOf<String>()
        val locator = ServerLocator(store, resolver(probe), onSwitch = { saved, address ->
            pinned = saved.rootCertificate ?: pinned
            switched += address.toString()
        })
        assertEquals(FindOutcome.Found, locator.find(force = true))
        assertEquals(listOf("https://watch.example.com/", "https://192.168.1.20/"), switched)
        assertEquals("https://192.168.1.20", store.saved.address)
        assertEquals(newRoot, store.saved.rootCertificate)
    }
}
