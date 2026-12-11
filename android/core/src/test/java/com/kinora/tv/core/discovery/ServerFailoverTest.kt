package com.kinora.tv.core.discovery

import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import com.kinora.tv.core.Fixtures
import com.kinora.tv.core.KinoraClient
import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.api.ServerAddress
import com.kinora.tv.core.auth.DeviceSignInState
import com.kinora.tv.core.auth.MemoryTokenStore
import com.kinora.tv.core.model.TokenPair
import com.kinora.tv.core.storage.AppPreferences
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.runBlocking
import mockwebserver3.Dispatcher
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import mockwebserver3.RecordedRequest
import okhttp3.HttpUrl
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.io.File
import java.io.IOException
import java.nio.file.Files
import java.util.concurrent.ConcurrentLinkedQueue

/** The client's address search against real sockets, checking where the access token goes. */
class ServerFailoverTest {
    /**
     * A server that answers identity with serverId and the addresses set on it, and every other
     * path with the active profile.
     */
    private class FakeKinora(private val serverId: String) : AutoCloseable {
        val server = MockWebServer()
        val requests = ConcurrentLinkedQueue<RecordedRequest>()
        var localAddresses: List<String> = emptyList()
        var publicAddress: String? = null

        init {
            server.dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse {
                    requests += request
                    val body = when (request.url.encodedPath) {
                        "/api/v1/server/identity" -> {
                            val identity = ServerIdentity(serverId, "Living room", "1.0.0", localAddresses, publicAddress)
                            KinoraJson.encodeToString(ServerIdentity.serializer(), identity)
                        }

                        "/api/v1/auth/device/start" -> DEVICE_START

                        "/api/v1/auth/device/poll" -> Fixtures.read("device_poll_approved").replace(RECORDED_SERVER_ID, "\"serverId\": \"$serverId\"")

                        else -> Fixtures.read("profiles_active")
                    }
                    return MockResponse.Builder().body(body).addHeader("Content-Type", "application/json").build()
                }
            }
            server.start()
        }

        val root: HttpUrl get() = server.url("/")

        val address: String get() = ServerAddress.display(root)

        fun authorizations(): List<String?> = requests.map { it.headers["Authorization"] }

        fun identityAuthorizations(): List<String?> =
            requests.filter { it.url.encodedPath == "/api/v1/server/identity" }.map { it.headers["Authorization"] }

        override fun close() = server.close()
    }

    private class FixedDiscovery(private val servers: () -> List<DiscoveredServer>) : ServerDiscovery {
        override fun discover(): Flow<DiscoveredServer> = flow { servers().forEach { emit(it) } }
    }

    private val folder: File = Files.createTempDirectory("kinora-failover").toFile()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val servers = mutableListOf<FakeKinora>()

    @After
    fun close() {
        scope.cancel()
        servers.forEach { it.close() }
        folder.deleteRecursively()
    }

    private fun kinora(serverId: String) = FakeKinora(serverId).also { servers += it }

    /** An address nothing listens on, from a server that was started and closed. */
    private fun deadAddress(): String = kinora("unused").let { dead ->
        val address = dead.address
        dead.close()
        address
    }

    private fun client(
        saved: SavedServer,
        discovery: ServerDiscovery = NoServerDiscovery,
        tokens: TokenPair? = TokenPair("access-1", "refresh-1"),
    ): KinoraClient {
        val dataStore = PreferenceDataStoreFactory.create(scope = scope) { File(folder, "settings.preferences_pb") }
        val preferences = AppPreferences(dataStore)
        runBlocking { preferences.saveServer(saved) }
        return KinoraClient(preferences, MemoryTokenStore(tokens), "Kinora test", scope, discovery = discovery)
    }

    @Test
    fun startTakesTheLocalAddressAndRefusesAnotherServerAtIt() = runBlocking {
        val impostor = kinora("server-2")
        val home = kinora("server-1")
        val client = client(
            SavedServer(
                address = deadAddress(),
                serverId = "server-1",
                localAddresses = listOf(impostor.address),
                publicAddress = home.address,
            ),
        )
        client.load()
        assertEquals(home.root, client.server.value)
        assertEquals(AddressSource.Public, client.savedServer.value?.source)
        client.api.activeProfile()
        assertEquals("Bearer access-1", home.authorizations().last())
        assertTrue(impostor.requests.isNotEmpty())
        assertTrue("The other server never sees a token", impostor.authorizations().all { it == null })
        assertTrue("Identity requests carry no token", home.identityAuthorizations().all { it == null })
        assertEquals(home.address, client.preferences.savedServer()?.address)
    }

    @Test
    fun noTokenIsSentWhenEveryAddressAnswersWithAnotherId() = runBlocking {
        val impostor = kinora("server-2")
        val dead = deadAddress()
        val client = client(SavedServer(address = dead, serverId = "server-1", localAddresses = listOf(impostor.address)))
        client.load()
        assertEquals(dead, client.server.value?.let(ServerAddress::display))
        try {
            client.api.activeProfile()
            fail("The saved address is down")
        } catch (_: IOException) {
            // Expected, since no address answered with the saved id.
        }
        assertTrue(impostor.requests.isNotEmpty())
        assertTrue(impostor.authorizations().all { it == null })
        assertEquals(dead, client.preferences.savedServer()?.address)
    }

    @Test
    fun aRequestThatLosesTheServerIsRepeatedAtTheVerifiedAddress() = runBlocking {
        val first = kinora("server-1")
        val second = kinora("server-1")
        listOf(first, second).forEach { server ->
            server.localAddresses = listOf(first.address)
            server.publicAddress = second.address
        }
        val client = client(
            SavedServer(
                address = first.address,
                source = AddressSource.Local,
                serverId = "server-1",
                localAddresses = listOf(first.address),
                publicAddress = second.address,
            ),
        )
        client.load()
        assertEquals(first.root, client.server.value)
        first.close()
        val profile = client.api.activeProfile()
        assertEquals("watch-viewer", profile.name)
        assertEquals(second.root, client.server.value)
        assertEquals("Bearer access-1", second.authorizations().last())
        assertTrue(second.identityAuthorizations().isNotEmpty())
        assertTrue(second.identityAuthorizations().all { it == null })
    }

    @Test
    fun rediscoverySwitchesSilentlyAndSavesTheNewAddress() = runBlocking {
        val spoof = kinora("server-7")
        val moved = kinora("server-1")
        val discovery = FixedDiscovery {
            listOf(
                DiscoveredServer("server-1", "Living room", spoof.root, "1.0.0"),
                DiscoveredServer("server-1", "Living room", moved.root, "1.0.0"),
            )
        }
        val dead = deadAddress()
        val client = client(SavedServer(address = dead, serverId = "server-1", localAddresses = listOf(dead)), discovery)
        client.load()
        assertEquals(moved.root, client.server.value)
        assertEquals(AddressSource.Discovered, client.savedServer.value?.source)
        assertEquals(moved.address, client.preferences.savedServer()?.address)
        client.api.activeProfile()
        assertEquals("Bearer access-1", moved.authorizations().last())
        assertTrue(spoof.authorizations().all { it == null })
        assertEquals(FindOutcome.Found, client.findServer())
    }

    @Test
    fun connectingToTheSameServerAtAnotherAddressKeepsTheSession() = runBlocking {
        val home = kinora("server-1")
        val other = kinora("server-2")
        val client = client(SavedServer(address = home.address, serverId = "server-1", localAddresses = listOf(home.address)))
        client.load()
        val sameIdentity = client.identity(home.root)!!
        client.connect(home.root, sameIdentity, AddressSource.Typed)
        assertEquals("access-1", client.session.accessToken())
        client.connect(other.root, client.identity(other.root), AddressSource.Typed)
        assertNull(client.session.accessToken())
    }

    @Test
    fun quickConnectSavesEveryAddressFromTheIdentity() = runBlocking {
        val home = kinora("server-1")
        home.localAddresses = listOf("http://192.168.1.20", home.address)
        home.publicAddress = "https://watch.example.com"
        val client = client(SavedServer(address = home.address), tokens = null)
        client.connect(home.root, null, AddressSource.Typed)
        assertNull(client.savedServer.value?.serverId)
        val steps = client.runDeviceSignIn("Living room TV").toList()
        assertEquals(DeviceSignInState.Approved, steps.last())
        val saved = client.preferences.savedServer()!!
        assertEquals("server-1", saved.serverId)
        assertEquals(listOf("http://192.168.1.20", home.address), saved.localAddresses)
        assertEquals("https://watch.example.com", saved.publicAddress)
        assertEquals(home.address, saved.address)
        assertEquals(AddressSource.Typed, saved.source)
        assertEquals(saved, client.savedServer.value)
        assertTrue(home.identityAuthorizations().all { it == null })
    }

    @Test
    fun startSavesALaterPublicAddressAndAChangedLocalAddress() = runBlocking {
        val home = kinora("server-1")
        val client = client(SavedServer(address = home.address, serverId = "server-1", localAddresses = listOf(home.address)))
        home.localAddresses = listOf(home.address, "http://192.168.1.21")
        home.publicAddress = "https://watch.example.com"
        client.load()
        val saved = client.preferences.savedServer()!!
        assertEquals(listOf(home.address, "http://192.168.1.21"), saved.localAddresses)
        assertEquals("https://watch.example.com", saved.publicAddress)
    }

    @Test
    fun startReadsTheIdentityOfAServerSavedWithoutOne() = runBlocking {
        val home = kinora("server-1")
        home.publicAddress = "https://watch.example.com"
        val client = client(SavedServer(address = home.address))
        client.load()
        assertEquals("server-1", client.savedServer.value?.serverId)
        assertEquals("https://watch.example.com", client.preferences.savedServer()?.publicAddress)
    }

    @Test
    fun aReconnectSavesTheAddressesTheNewAddressReports() = runBlocking {
        val first = kinora("server-1")
        val second = kinora("server-1")
        first.localAddresses = listOf(first.address)
        first.publicAddress = second.address
        val client = client(SavedServer(address = first.address, serverId = "server-1", localAddresses = listOf(first.address)))
        client.load()
        assertEquals(second.address, client.savedServer.value?.publicAddress)
        second.localAddresses = listOf("http://192.168.1.99")
        second.publicAddress = "https://watch.example.com"
        first.close()
        client.api.activeProfile()
        val saved = client.preferences.savedServer()!!
        assertEquals(second.address, saved.address)
        assertEquals(AddressSource.Public, saved.source)
        assertEquals(listOf("http://192.168.1.99"), saved.localAddresses)
        assertEquals("https://watch.example.com", saved.publicAddress)
    }

    companion object {
        /** The server id in the recorded approval, replaced with the id of the server answering. */
        private val RECORDED_SERVER_ID = Regex("\"serverId\": \"[^\"]*\"")
        private const val DEVICE_START =
            """{"deviceCode":"device-1","userCode":"ABCD1234","deviceName":"Living room TV","verificationUrl":"http://kinora.test/link",""" +
                """"verificationUrlComplete":"http://kinora.test/link?code=ABCD1234","expiresIn":600,"interval":1}"""
    }
}
