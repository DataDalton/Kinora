package com.kinora.tv.ui

import com.kinora.tv.MainThreadRule
import com.kinora.tv.await
import com.kinora.tv.core.api.ApiException
import com.kinora.tv.core.discovery.AddressSource
import com.kinora.tv.core.discovery.DiscoveredServer
import com.kinora.tv.core.discovery.LocalNameDns
import com.kinora.tv.core.discovery.ServerIdentity
import com.kinora.tv.core.tls.LocalInspection
import com.kinora.tv.core.tls.ServerCertificateException
import com.kinora.tv.ui.setup.FoundServer
import com.kinora.tv.ui.setup.ServerSetupSteps
import com.kinora.tv.ui.setup.ServerSetupViewModel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.onCompletion
import kotlinx.coroutines.flow.onStart
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import java.io.IOException
import java.net.UnknownHostException
import java.util.concurrent.atomic.AtomicBoolean
import javax.net.ssl.SSLHandshakeException

class ServerSetupViewModelTest {
    @get:Rule
    val main = MainThreadRule()

    /** What setup saved, with the root certificate it pinned for a local address. */
    private data class Saved(val server: HttpUrl, val identity: ServerIdentity?, val source: AddressSource, val root: String?)

    /**
     * identities maps a root to its identity, a null entry answers like an older server, and a
     * missing root is unreachable. legacy maps a root to the answer of the older server check.
     * inspections maps a local HTTPS root to what its certificate shows, and refused lists local
     * roots whose certificate does not lead to their own root. publicRoots maps a public address
     * to the fingerprint it reports. untrusted lists roots whose certificate the system's trust
     * rejects, and unknown lists roots whose host name cannot be resolved.
     */
    private class SetupSteps(
        private val identities: Map<String, ServerIdentity?> = emptyMap(),
        private val legacy: Map<String, Boolean> = emptyMap(),
        private val inspections: Map<String, LocalInspection> = emptyMap(),
        private val refused: Set<String> = emptySet(),
        private val publicRoots: Map<String, String> = emptyMap(),
        private val untrusted: Set<String> = emptySet(),
        private val unknown: Set<String> = emptySet(),
    ) : ServerSetupSteps {
        val announcements = MutableSharedFlow<DiscoveredServer>(replay = 8)
        val discovering = AtomicBoolean(false)
        var granted = true
        val tried = mutableListOf<String>()
        var saved: Saved? = null

        override fun hasLocalNetworkAccess() = granted

        override fun discover(): Flow<DiscoveredServer> =
            announcements.onStart { discovering.set(true) }.onCompletion { discovering.set(false) }

        override suspend fun identity(server: HttpUrl): ServerIdentity? {
            tried += server.toString()
            val key = server.toString()
            if (key in unknown) throw UnknownHostException(server.host)
            if (key in untrusted) throw SSLHandshakeException("Trust anchor for certification path not found")
            if (!identities.containsKey(key)) {
                if (legacy.containsKey(key)) throw ApiException(404, "Not Found")
                throw IOException("refused")
            }
            return identities[key]
        }

        override suspend fun isKinoraServer(server: HttpUrl): Boolean = legacy[server.toString()] ?: throw IOException("refused")

        override suspend fun inspectLocal(server: HttpUrl): LocalInspection {
            val key = server.toString()
            tried += key
            if (key in unknown) throw UnknownHostException(LocalNameDns.notAnnounced(server.host))
            if (key in refused) throw ServerCertificateException(LocalInspection.NOT_ITS_OWN)
            inspections[key]?.let { return it }
            if (identities.containsKey(key) || legacy.containsKey(key)) throw ApiException(404, "Not Found")
            throw IOException("refused")
        }

        override suspend fun publicRootSha256(publicAddress: HttpUrl, serverId: String): String? = publicRoots[publicAddress.toString()]

        override suspend fun save(server: HttpUrl, identity: ServerIdentity?, source: AddressSource, rootCertificate: String?) {
            saved = Saved(server, identity, source, rootCertificate)
        }
    }

    private val homeIdentity = ServerIdentity(serverId = "server-1", name = "Living room", localAddresses = listOf("https://192.168.1.20"))

    private fun inspection(identity: ServerIdentity = homeIdentity) = LocalInspection(identity, ROOT_PEM, ROOT_SHA256)

    private val identity = ServerIdentity(
        serverId = "server-1",
        name = "Living room",
        version = "1.0.0",
        localAddresses = listOf("http://192.168.1.20"),
        publicAddress = "https://watch.example.com",
    )

    @Test
    fun serverSetupListsAnnouncedServersAndStopsWhenLeft() {
        val steps = SetupSteps()
        val viewModel = ServerSetupViewModel(steps)
        steps.announcements.tryEmit(DiscoveredServer("server-1", "Living room", "http://192.168.1.20/".toHttpUrl(), "1.0.0"))
        steps.announcements.tryEmit(DiscoveredServer("server-2", "Den", "http://[fd12::30]:8080/".toHttpUrl(), "1.0.0"))
        steps.announcements.tryEmit(DiscoveredServer("server-1", "Living room", "http://192.168.1.21/".toHttpUrl(), "1.0.0"))
        viewModel.startDiscovery()
        val state = viewModel.uiState.await { it.found.size == 2 && it.found[0].address.endsWith(".21") }
        assertTrue(state.searching)
        assertEquals(
            listOf(FoundServer("server-1", "Living room", "http://192.168.1.21"), FoundServer("server-2", "Den", "http://[fd12::30]:8080")),
            state.found,
        )
        assertTrue(steps.discovering.get())
        viewModel.stopDiscovery()
        viewModel.uiState.await { !it.searching }
        val stopped = (1..30).any {
            Thread.sleep(100)
            !steps.discovering.get()
        }
        assertTrue("Discovery stops when the screen is left", stopped)
    }

    @Test
    fun serverSetupWithoutLocalNetworkAccessAsksBeforeDiscovering() {
        val steps = SetupSteps(identities = mapOf("https://watch.example.com/" to identity))
        steps.granted = false
        val viewModel = ServerSetupViewModel(steps)
        viewModel.startDiscovery()
        val waiting = viewModel.uiState.value
        assertTrue(waiting.needsLocalNetwork)
        assertFalse(waiting.searching)
        Thread.sleep(100)
        assertFalse("Discovery waits for the permission", steps.discovering.get())
        viewModel.setAddress("https://watch.example.com")
        viewModel.connect()
        viewModel.uiState.await { it.connected }
        assertEquals("https://watch.example.com/", steps.saved?.server.toString())
    }

    @Test
    fun serverSetupStartsDiscoveringOnceAccessIsGranted() {
        val steps = SetupSteps()
        steps.granted = false
        val viewModel = ServerSetupViewModel(steps)
        viewModel.startDiscovery()
        assertTrue(viewModel.uiState.value.needsLocalNetwork)
        steps.granted = true
        viewModel.startDiscovery()
        val state = viewModel.uiState.value
        assertFalse(state.needsLocalNetwork)
        assertTrue(state.searching)
        val started = (1..30).any {
            Thread.sleep(100)
            steps.discovering.get()
        }
        assertTrue(started)
        viewModel.stopDiscovery()
    }

    @Test
    fun serverSetupPickFillsTheAddressAndSavesTheIdentity() {
        val steps = SetupSteps(identities = mapOf("http://192.168.1.20/" to identity))
        val viewModel = ServerSetupViewModel(steps)
        viewModel.pick(FoundServer("server-1", "Living room", "http://192.168.1.20"))
        assertEquals("http://192.168.1.20", viewModel.uiState.value.address)
        viewModel.connect()
        viewModel.uiState.await { it.connected }
        val (server, savedIdentity, source) = steps.saved!!
        assertEquals("http://192.168.1.20/", server.toString())
        assertEquals("server-1", savedIdentity?.serverId)
        assertEquals(AddressSource.Discovered, source)
    }

    @Test
    fun serverSetupTypedAddressIsSavedAsTyped() {
        val steps = SetupSteps(identities = mapOf("http://192.168.1.20/" to identity))
        val viewModel = ServerSetupViewModel(steps)
        viewModel.pick(FoundServer("server-1", "Living room", "http://192.168.1.21"))
        viewModel.setAddress("192.168.1.20")
        viewModel.connect()
        viewModel.uiState.await { it.connected }
        assertEquals(AddressSource.Typed, steps.saved?.source)
    }

    @Test
    fun serverSetupOlderServerFallsBackToTheRegistrationCheck() {
        val steps = SetupSteps(legacy = mapOf("http://kinora.lan/" to true))
        val viewModel = ServerSetupViewModel(steps)
        viewModel.setAddress("http://kinora.lan")
        viewModel.connect()
        viewModel.uiState.await { it.connected }
        assertEquals("http://kinora.lan/", steps.saved?.server.toString())
        assertNull(steps.saved?.identity)
    }

    @Test
    fun serverSetupAddressWithoutSchemeTriesHttpsFirst() {
        val steps = SetupSteps(
            legacy = mapOf("https://kinora.example.com/" to true, "http://kinora.example.com/" to true),
        )
        val viewModel = ServerSetupViewModel(steps)
        viewModel.setAddress("kinora.example.com")
        viewModel.connect()
        val state = viewModel.uiState.await { it.connected }
        assertEquals("A domain that answers on both is saved with https", listOf("https://kinora.example.com/"), steps.tried)
        assertEquals("https://kinora.example.com/", steps.saved?.server.toString())
        assertEquals("https://kinora.example.com", state.address)
    }

    @Test
    fun serverSetupAddressWithoutSchemeFallsBackToHttp() {
        val steps = SetupSteps(legacy = mapOf("http://kinora.lan:8080/" to true))
        val viewModel = ServerSetupViewModel(steps)
        viewModel.setAddress("kinora.lan:8080")
        viewModel.connect()
        viewModel.uiState.await { it.connected }
        assertEquals(listOf("https://kinora.lan:8080/", "http://kinora.lan:8080/"), steps.tried)
        assertEquals("http://kinora.lan:8080/", steps.saved?.server.toString())
    }

    @Test
    fun serverSetupRefusesAServerThatIsNotKinora() {
        val steps = SetupSteps(legacy = mapOf("https://nas.lan/" to false))
        val viewModel = ServerSetupViewModel(steps)
        viewModel.setAddress("https://nas.lan")
        viewModel.connect()
        val state = viewModel.uiState.await { it.error != null }
        assertEquals("No Kinora server answered at that address. Check the address and port.", state.error)
        assertNull(steps.saved)
        viewModel.setAddress("two words")
        viewModel.connect()
        assertEquals(
            "Enter an address such as 192.168.1.20 or kinora.example.com.",
            viewModel.uiState.await { it.error?.startsWith("Enter") == true }.error,
        )
    }

    @Test
    fun aLocalAddressWithoutAPublicAddressWaitsForTheFingerprint() {
        val steps = SetupSteps(inspections = mapOf("https://192.168.1.20/" to inspection()))
        val viewModel = ServerSetupViewModel(steps)
        viewModel.setAddress("192.168.1.20")
        viewModel.connect()
        val waiting = viewModel.uiState.await { it.pendingTrust != null }
        assertEquals(listOf("https://192.168.1.20/"), steps.tried)
        assertEquals(ROOT_SHA256, waiting.pendingTrust?.inspection?.sha256)
        assertNull("Nothing is announced for a typed address", waiting.pendingTrust?.matchesAnnouncement)
        assertNull("Nothing is saved before the user compares", steps.saved)
        viewModel.trustPending()
        viewModel.uiState.await { it.connected }
        assertEquals(Saved("https://192.168.1.20/".toHttpUrl(), homeIdentity, AddressSource.Typed, ROOT_PEM), steps.saved)
    }

    @Test
    fun cancellingTheFingerprintSavesNothing() {
        val steps = SetupSteps(inspections = mapOf("https://192.168.1.20/" to inspection()))
        val viewModel = ServerSetupViewModel(steps)
        viewModel.setAddress("192.168.1.20")
        viewModel.connect()
        viewModel.uiState.await { it.pendingTrust != null }
        viewModel.cancelPending()
        val state = viewModel.uiState.value
        assertNull(state.pendingTrust)
        assertFalse(state.connected)
        assertNull(steps.saved)
    }

    @Test
    fun aMatchingPublicAddressIsNamedBeforeTrusting() {
        val identity = homeIdentity.copy(publicAddress = "https://watch.example.com")
        val steps = SetupSteps(
            inspections = mapOf("https://192.168.1.20/" to inspection(identity)),
            publicRoots = mapOf("https://watch.example.com/" to ROOT_SHA256.uppercase()),
        )
        val viewModel = ServerSetupViewModel(steps)
        viewModel.setAddress("192.168.1.20")
        viewModel.connect()
        // The local answer names the public address itself, so the user still sees which address vouched.
        val pending = viewModel.uiState.await { it.pendingTrust != null }.pendingTrust
        assertEquals("https://watch.example.com/".toHttpUrl(), pending?.confirmedBy)
        assertNull(steps.saved)
        viewModel.trustPending()
        val state = viewModel.uiState.await { it.connected }
        assertNull(state.pendingTrust)
        assertEquals(ROOT_PEM, steps.saved?.root)
    }

    @Test
    fun anotherRootAtThePublicAddressIsRefused() {
        val identity = homeIdentity.copy(publicAddress = "https://watch.example.com")
        val steps = SetupSteps(
            inspections = mapOf("https://192.168.1.20/" to inspection(identity)),
            publicRoots = mapOf("https://watch.example.com/" to "ff".repeat(32)),
        )
        val viewModel = ServerSetupViewModel(steps)
        viewModel.setAddress("192.168.1.20")
        viewModel.connect()
        val state = viewModel.uiState.await { it.error != null }
        assertEquals(ServerSetupViewModel.intercepted("https://watch.example.com".toHttpUrl()), state.error)
        assertNull(state.pendingTrust)
        assertNull(steps.saved)
    }

    @Test
    fun anUnreachablePublicAddressLeavesTheChoiceToTheUser() {
        val identity = homeIdentity.copy(publicAddress = "https://watch.example.com")
        val steps = SetupSteps(inspections = mapOf("https://192.168.1.20/" to inspection(identity)))
        val viewModel = ServerSetupViewModel(steps)
        viewModel.setAddress("192.168.1.20")
        viewModel.connect()
        viewModel.uiState.await { it.pendingTrust != null }
        assertNull(steps.saved)
    }

    @Test
    fun aCertificateThatIsNotTheServersOwnIsRefused() {
        val steps = SetupSteps(refused = setOf("https://192.168.1.20/"))
        val viewModel = ServerSetupViewModel(steps)
        viewModel.setAddress("192.168.1.20")
        viewModel.connect()
        assertEquals(LocalInspection.NOT_ITS_OWN, viewModel.uiState.await { it.error != null }.error)
        assertNull(steps.saved)
    }

    @Test
    fun aPickedServerComparesWithTheFingerprintItAnnounced() {
        val steps = SetupSteps(inspections = mapOf("https://192.168.1.20/" to inspection()))
        val viewModel = ServerSetupViewModel(steps)
        viewModel.pick(FoundServer("server-1", "Living room", "https://192.168.1.20", ROOT_SHA256))
        viewModel.connect()
        val same = viewModel.uiState.await { it.pendingTrust != null }.pendingTrust!!
        assertEquals(true, same.matchesAnnouncement)
        assertEquals(AddressSource.Discovered, same.source)

        viewModel.cancelPending()
        viewModel.pick(FoundServer("server-1", "Living room", "https://192.168.1.20", "ee".repeat(32)))
        viewModel.connect()
        assertEquals(false, viewModel.uiState.await { it.pendingTrust != null }.pendingTrust?.matchesAnnouncement)
    }

    @Test
    fun aDomainTheSystemDoesNotTrustWaitsForTheFingerprint() {
        val identity = homeIdentity.copy(publicAddress = "https://media.example.com")
        val steps = SetupSteps(
            inspections = mapOf("https://media.example.com/" to inspection(identity)),
            untrusted = setOf("http://media.example.com/", "https://media.example.com/"),
        )
        val viewModel = ServerSetupViewModel(steps)
        viewModel.setAddress("media.example.com")
        viewModel.connect()
        val pending = viewModel.uiState.await { it.pendingTrust != null }.pendingTrust!!
        assertEquals(listOf("https://media.example.com/", "https://media.example.com/"), steps.tried)
        assertTrue(pending.isDomain)
        assertNull("The domain cannot vouch for itself", pending.confirmedBy)
        assertNull(steps.saved)
        viewModel.trustPending()
        viewModel.uiState.await { it.connected }
        assertEquals(Saved("https://media.example.com/".toHttpUrl(), identity, AddressSource.Typed, ROOT_PEM), steps.saved)
    }

    @Test
    fun aDomainTheSystemTrustsConnectsWithoutAPrompt() {
        val steps = SetupSteps(identities = mapOf("https://watch.example.com/" to identity))
        val viewModel = ServerSetupViewModel(steps)
        viewModel.setAddress("https://watch.example.com")
        viewModel.connect()
        viewModel.uiState.await { it.connected }
        assertEquals(listOf("https://watch.example.com/"), steps.tried)
        assertEquals(Saved("https://watch.example.com/".toHttpUrl(), identity, AddressSource.Typed, null), steps.saved)
    }

    @Test
    fun aDomainWhoseCertificateIsNotTheServersOwnIsRefused() {
        val steps = SetupSteps(untrusted = setOf("https://media.example.com/"), refused = setOf("https://media.example.com/"))
        val viewModel = ServerSetupViewModel(steps)
        viewModel.setAddress("https://media.example.com")
        viewModel.connect()
        assertEquals(LocalInspection.NOT_ITS_OWN, viewModel.uiState.await { it.error != null }.error)
        assertNull(steps.saved)
    }

    @Test
    fun aLocalNameIsInspectedLikeALocalAddress() {
        val steps = SetupSteps(inspections = mapOf("https://kinora.local/" to inspection()))
        val viewModel = ServerSetupViewModel(steps)
        viewModel.setAddress("kinora.local")
        viewModel.connect()
        val pending = viewModel.uiState.await { it.pendingTrust != null }.pendingTrust!!
        assertEquals(listOf("https://kinora.local/"), steps.tried)
        assertFalse(pending.isDomain)
    }

    @Test
    fun aLocalNameNoServerAnnouncesSaysSo() {
        val steps = SetupSteps(unknown = setOf("https://kinora.local/", "http://kinora.local/"))
        val viewModel = ServerSetupViewModel(steps)
        viewModel.setAddress("kinora.local")
        viewModel.connect()
        val error = viewModel.uiState.await { it.error != null }.error!!
        assertTrue(error, error.startsWith(LocalNameDns.notAnnounced("kinora.local")))
        assertNull(steps.saved)
    }

    @Test
    fun announcementsKeepTheirFingerprintHint() {
        val found = ServerSetupViewModel.merged(
            emptyList(),
            DiscoveredServer("server-1", "Living room", "https://192.168.1.20/".toHttpUrl(), "1.0.0", ROOT_SHA256),
        )
        assertEquals(listOf(FoundServer("server-1", "Living room", "https://192.168.1.20", ROOT_SHA256)), found)
    }

    private companion object {
        const val ROOT_PEM = "-----BEGIN CERTIFICATE-----\nROOT\n-----END CERTIFICATE-----\n"
        val ROOT_SHA256 = "ab".repeat(32)
    }
}
