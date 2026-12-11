package com.kinora.tv.core.discovery

import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.runBlocking
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException
import java.util.Collections

class ServerResolverTest {
    /** Answers by root. A missing root is unreachable, HANG never answers, and a null id answers 404. */
    private class FakeProbe(private val answers: Map<String, String?>) : IdentityProbe {
        val asked: MutableList<String> = Collections.synchronizedList(mutableListOf())

        override suspend fun identity(server: HttpUrl, timeoutMillis: Long): ServerIdentity? {
            val key = server.toString()
            asked += key
            if (!answers.containsKey(key)) throw IOException("refused")
            val id = answers[key] ?: return null
            if (id == HANG) delay(60_000)
            return ServerIdentity(serverId = id, name = "Living room", localAddresses = listOf(key))
        }
    }

    private class FakeDiscovery(private val servers: List<DiscoveredServer>) : ServerDiscovery {
        var collected = false

        override fun discover(): Flow<DiscoveredServer> = flow {
            collected = true
            servers.forEach { emit(it) }
            delay(60_000)
        }
    }

    private val saved = SavedServer(
        address = "http://192.168.1.20",
        source = AddressSource.Local,
        serverId = "server-1",
        localAddresses = listOf("http://192.168.1.20", "http://[fd12:3456::20]"),
        publicAddress = "https://watch.example.com",
        chosenAddress = "http://kinora.lan",
    )

    private fun resolver(probe: IdentityProbe, discovery: ServerDiscovery = NoServerDiscovery, granted: Boolean = true) = ServerResolver(
        probe,
        discovery,
        localTimeoutMillis = 200,
        publicTimeoutMillis = 200,
        discoveryTimeoutMillis = 1_000,
        localNetwork = { granted },
    )

    @Test
    fun withoutLocalNetworkAccessOnlyTheNonLocalAddressesAreTried() = runBlocking {
        val probe = FakeProbe(mapOf("http://192.168.1.20/" to "server-1", "https://watch.example.com/" to "server-1"))
        val discovery = FakeDiscovery(listOf(DiscoveredServer("server-1", "Living room", "http://192.168.1.44/".toHttpUrl(), "1.0.0")))
        val found = resolver(probe, discovery, granted = false).resolve(saved)!!
        assertEquals("https://watch.example.com/", found.address.toString())
        assertEquals(AddressSource.Public, found.source)
        assertEquals(listOf("https://watch.example.com/"), probe.asked.toList())
        assertFalse(discovery.collected)

        val typedDomain = saved.copy(chosenAddress = "https://kinora.example.org", publicAddress = null)
        val domainProbe = FakeProbe(mapOf("https://kinora.example.org/" to "server-1"))
        assertEquals("https://kinora.example.org/", resolver(domainProbe, granted = false).resolve(typedDomain)?.address.toString())
        assertNull(resolver(FakeProbe(emptyMap()), discovery, granted = false).resolve(saved.copy(publicAddress = null)))
        assertFalse(discovery.collected)
    }

    @Test
    fun withLocalNetworkAccessDiscoveryStillRuns() = runBlocking {
        val discovery = FakeDiscovery(listOf(DiscoveredServer("server-1", "Living room", "http://192.168.1.44/".toHttpUrl(), "1.0.0")))
        val probe = FakeProbe(mapOf("http://192.168.1.44/" to "server-1"))
        assertEquals(AddressSource.Discovered, resolver(probe, discovery, granted = true).resolve(saved)?.source)
    }

    @Test
    fun localHostsAreRecognised() {
        listOf("192.168.1.20", "10.0.0.5", "172.16.4.1", "127.0.0.1", "fd12:3456::20", "[fe80::1%wlan0]", "kinora.local", "nas.lan", "kinora")
            .forEach { assertTrue(it, LocalNetworkAccess.isLocalHost(it)) }
        listOf("watch.example.com", "8.8.8.8", "2001:4860::8888", "")
            .forEach { assertFalse(it, LocalNetworkAccess.isLocalHost(it)) }
    }

    @Test
    fun candidatesListLocalAddressesAndTheChosenOneBeforeThePublicAddress() {
        val (nearby, public) = ServerResolver.candidates(saved)
        assertEquals(
            listOf(
                AddressCandidate("http://192.168.1.20/".toHttpUrl(), AddressSource.Local),
                AddressCandidate("http://[fd12:3456::20]/".toHttpUrl(), AddressSource.Local),
                AddressCandidate("http://kinora.lan/".toHttpUrl(), AddressSource.Typed),
            ),
            nearby,
        )
        assertEquals(AddressCandidate("https://watch.example.com/".toHttpUrl(), AddressSource.Public), public)
        val chosenPublic = saved.copy(chosenAddress = "https://watch.example.com/")
        assertEquals(2, ServerResolver.candidates(chosenPublic).first.size)
    }

    @Test
    fun aLocalAddressWinsAndThePublicAddressIsNotAsked() = runBlocking {
        val probe = FakeProbe(mapOf("http://[fd12:3456::20]/" to "server-1", "https://watch.example.com/" to "server-1"))
        val discovery = FakeDiscovery(emptyList())
        val found = resolver(probe, discovery).resolve(saved)!!
        assertEquals("http://[fd12:3456::20]/", found.address.toString())
        assertEquals(AddressSource.Local, found.source)
        assertFalse(probe.asked.contains("https://watch.example.com/"))
        assertFalse(discovery.collected)
    }

    @Test
    fun thePublicAddressIsTriedAfterEveryLocalAddressFails() = runBlocking {
        val probe = FakeProbe(mapOf("http://192.168.1.20/" to HANG, "https://watch.example.com/" to "server-1"))
        val found = resolver(probe).resolve(saved)!!
        assertEquals("https://watch.example.com/", found.address.toString())
        assertEquals(AddressSource.Public, found.source)
        val publicAt = probe.asked.indexOf("https://watch.example.com/")
        listOf("http://192.168.1.20/", "http://[fd12:3456::20]/", "http://kinora.lan/").forEach { local ->
            assertTrue("$local is asked before the public address", probe.asked.indexOf(local) in 0 until publicAt)
        }
    }

    @Test
    fun anAddressAnsweringWithAnotherIdIsNeverUsed() = runBlocking {
        val probe = FakeProbe(mapOf("http://192.168.1.20/" to "server-2", "https://watch.example.com/" to "server-3"))
        assertNull(resolver(probe).resolve(saved))
    }

    @Test
    fun discoverySwitchesToAnAnnouncedAddressAfterItsIdentityMatches() = runBlocking {
        val spoofed = DiscoveredServer("server-1", "Living room", "http://192.168.1.66/".toHttpUrl(), "1.0.0")
        val other = DiscoveredServer("server-9", "Den", "http://192.168.1.70/".toHttpUrl(), "1.0.0")
        val moved = DiscoveredServer("server-1", "Living room", "http://192.168.1.44:8080/".toHttpUrl(), "1.0.0")
        val probe = FakeProbe(
            mapOf("http://192.168.1.66/" to "server-5", "http://192.168.1.70/" to "server-9", "http://192.168.1.44:8080/" to "server-1"),
        )
        val found = resolver(probe, FakeDiscovery(listOf(spoofed, other, moved))).resolve(saved)!!
        assertEquals("http://192.168.1.44:8080/", found.address.toString())
        assertEquals(AddressSource.Discovered, found.source)
        assertFalse("An announcement with another id is not asked", probe.asked.contains("http://192.168.1.70/"))
        val updated = saved.reachedAt(found)
        assertEquals("http://192.168.1.44:8080", updated.address)
        assertEquals(listOf("http://192.168.1.44:8080"), updated.localAddresses)
        assertEquals("http://kinora.lan", updated.chosenAddress)
    }

    @Test
    fun anOlderServerWithoutAnIdIsNotSearchedFor() = runBlocking {
        val probe = FakeProbe(emptyMap())
        assertNull(resolver(probe).resolve(saved.copy(serverId = null)))
        assertTrue(probe.asked.isEmpty())
    }

    @Test
    fun aMissIsNotRepeatedUntilThePauseEndsOrTheSearchIsForced() = runBlocking {
        val probe = FakeProbe(emptyMap())
        val store = object : SavedServerStore {
            override suspend fun savedServer() = saved

            override suspend fun saveServer(server: SavedServer) = Unit
        }
        var now = 0L
        val locator = ServerLocator(store, resolver(probe), onSwitch = { _, _ -> }, clock = { now }, missPauseMillis = 1_000)
        assertEquals(FindOutcome.NotFound, locator.find())
        val asked = probe.asked.size
        now = 500
        assertEquals(FindOutcome.NotFound, locator.find())
        assertEquals(asked, probe.asked.size)
        assertEquals(FindOutcome.NotFound, locator.find(force = true))
        assertTrue(probe.asked.size > asked)
    }

    @Test
    fun announcementsMapToServerRoots() {
        fun root(host: String, port: Int, attributes: Map<String, String?>) =
            KinoraAnnouncement.toServer("Kinora", host, port, attributes)?.root?.toString()

        assertEquals("http://192.168.1.20/", root("192.168.1.20", 80, mapOf("tls" to "0", "path" to "/")))
        assertEquals("http://192.168.1.20:8080/", root("192.168.1.20", 8080, emptyMap()))
        assertEquals("http://[fd12:3456::20]/", root("fd12:3456::20", 80, mapOf("path" to "/")))
        assertEquals("http://[fe80::1]:8080/", root("fe80::1%wlan0", 8080, emptyMap()))
        assertEquals("https://watch.example.com/", root("watch.example.com", 443, mapOf("tls" to "1")))
        assertEquals("https://[fd12::20]:8443/", root("fd12::20", 8443, mapOf("tls" to "1")))
        assertEquals("http://192.168.1.20:8096/kinora", root("192.168.1.20", 8096, mapOf("path" to "/kinora/")))
        assertNull(root("", 80, emptyMap()))

        val named = KinoraAnnouncement.toServer("Kinora (2)", "10.0.0.5", 80, mapOf("id" to "server-1", "name" to "Den", "version" to "2.1"))!!
        assertEquals(DiscoveredServer("server-1", "Den", "http://10.0.0.5/".toHttpUrl(), "2.1"), named)
        val bare = KinoraAnnouncement.toServer("Kinora on NAS", "10.0.0.5", 80, emptyMap())!!
        assertNull(bare.serverId)
        assertEquals("Kinora on NAS", bare.name)
        assertNull(bare.host)
    }

    @Test
    fun announcementsCarryTheLocalNameInLowercaseWithoutTheTrailingDot() {
        fun host(value: String?) = KinoraAnnouncement.toServer("Kinora", "10.0.0.5", 443, mapOf("tls" to "1", "host" to value))?.host

        assertEquals("kinora.local", host("kinora.local"))
        assertEquals("media-box.local", host("Media-Box.local."))
        assertNull(host(""))
        assertNull(host(null))
    }

    @Test
    fun domainHostsAreTheSavedHttpsAddressesOutsideTheLocalNetwork() {
        val server = SavedServer(
            address = "https://media.example.com",
            serverId = "server-1",
            localAddresses = listOf("https://192.168.1.20", "https://kinora.local", "https://box.example.net:8443"),
            publicAddress = "https://watch.example.com",
            chosenAddress = "http://plain.example.org",
        )
        assertEquals(setOf("media.example.com", "watch.example.com", "box.example.net"), server.domainHosts)
        assertTrue(saved.copy(publicAddress = null).domainHosts.isEmpty())
    }

    companion object {
        private const val HANG = "hang"
    }
}
