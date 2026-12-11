package com.kinora.tv.core.discovery

import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import okhttp3.Dns
import okhttp3.HttpUrl.Companion.toHttpUrl
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.net.InetAddress
import java.net.UnknownHostException
import java.util.concurrent.atomic.AtomicInteger

class LocalNameDnsTest {
    /** Answers the names in known and throws UnknownHostException for the rest, counting every lookup. */
    private class FakeDns(private val known: Map<String, String> = emptyMap()) : Dns {
        val asked = mutableListOf<String>()

        override fun lookup(hostname: String): List<InetAddress> {
            asked += hostname
            val address = known[hostname] ?: throw UnknownHostException(hostname)
            return listOf(InetAddress.getByName(address))
        }
    }

    /** Sends servers, then stays open the way network service discovery does. */
    private class FakeDiscovery(private val servers: List<DiscoveredServer>) : ServerDiscovery {
        val runs = AtomicInteger()

        override fun discover(): Flow<DiscoveredServer> = flow {
            runs.incrementAndGet()
            servers.forEach { emit(it) }
            delay(60_000)
        }
    }

    private fun announced(address: String, host: String?) =
        DiscoveredServer("server-1", "Living room", "https://$address/".toHttpUrl(), "1.0.0", host = host)

    @Test
    fun theSystemResolverAnswersFirst() {
        val system = FakeDns(mapOf("kinora.local" to "192.168.1.20"))
        val discovery = FakeDiscovery(listOf(announced("192.168.1.30", "kinora.local")))
        val dns = LocalNameDns(system, discovery, timeoutMillis = 500)
        assertEquals(listOf(InetAddress.getByName("192.168.1.20")), dns.lookup("kinora.local"))
        assertEquals(0, discovery.runs.get())
    }

    @Test
    fun anUnknownLocalNameIsMatchedAgainstTheAnnouncedHost() {
        val discovery = FakeDiscovery(
            listOf(announced("192.168.1.30", "den.local"), announced("192.168.1.20", "kinora.local"), announced("[fd12::20]", "other.local")),
        )
        val dns = LocalNameDns(FakeDns(), discovery, timeoutMillis = 500)
        assertEquals(listOf(InetAddress.getByName("192.168.1.20")), dns.lookup("Kinora.Local."))
        assertEquals(listOf(InetAddress.getByName("fd12::20")), dns.lookup("other.local"))
    }

    @Test
    fun aNameFoundByDiscoveryIsKeptForAWhile() {
        var now = 0L
        val discovery = FakeDiscovery(listOf(announced("192.168.1.20", "kinora.local")))
        val dns = LocalNameDns(FakeDns(), discovery, timeoutMillis = 500, keepMillis = 1_000, clock = { now })
        dns.lookup("kinora.local")
        dns.lookup("kinora.local")
        assertEquals(1, discovery.runs.get())
        now = 1_000
        dns.lookup("kinora.local")
        assertEquals(2, discovery.runs.get())
    }

    @Test
    fun aLocalNameNoServerAnnouncesFailsWithItsOwnMessage() {
        val discovery = FakeDiscovery(listOf(announced("192.168.1.20", "kinora.local"), announced("192.168.1.30", null)))
        val dns = LocalNameDns(FakeDns(), discovery, timeoutMillis = 300)
        try {
            dns.lookup("media.local")
            fail("No server announces media.local")
        } catch (error: UnknownHostException) {
            assertEquals(LocalNameDns.notAnnounced("media.local"), error.message)
        }
    }

    @Test
    fun otherNamesNeverRunDiscovery() {
        val discovery = FakeDiscovery(listOf(announced("192.168.1.20", "kinora.example.com")))
        val dns = LocalNameDns(FakeDns(), discovery, timeoutMillis = 300)
        try {
            dns.lookup("kinora.example.com")
            fail("A name outside .local resolves through the system resolver alone")
        } catch (_: UnknownHostException) {
            // Expected.
        }
        assertEquals(0, discovery.runs.get())
        assertTrue(LocalNameDns.isLocalName("KINORA.LOCAL."))
        assertFalse(LocalNameDns.isLocalName(".local"))
        assertFalse(LocalNameDns.isLocalName("kinora.localhost"))
    }
}
