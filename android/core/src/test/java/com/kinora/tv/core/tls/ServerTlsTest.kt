package com.kinora.tv.core.tls

import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import com.kinora.tv.core.Fixtures
import com.kinora.tv.core.KinoraClient
import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.api.ServerAddress
import com.kinora.tv.core.auth.AccessTokenInterceptor
import com.kinora.tv.core.auth.DeviceSignIn
import com.kinora.tv.core.auth.DeviceSignInState
import com.kinora.tv.core.auth.MemoryTokenStore
import com.kinora.tv.core.discovery.AddressSource
import com.kinora.tv.core.discovery.DiscoveredServer
import com.kinora.tv.core.discovery.LocalNameDns
import com.kinora.tv.core.discovery.NoServerDiscovery
import com.kinora.tv.core.discovery.SavedServer
import com.kinora.tv.core.discovery.ServerDiscovery
import com.kinora.tv.core.discovery.ServerIdentity
import com.kinora.tv.core.model.DevicePollResponse
import com.kinora.tv.core.model.TokenPair
import com.kinora.tv.core.storage.AppPreferences
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import mockwebserver3.Dispatcher
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import mockwebserver3.RecordedRequest
import okhttp3.Dns
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.Protocol
import okhttp3.Request
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.io.File
import java.net.InetAddress
import java.net.Socket
import java.net.UnknownHostException
import java.nio.file.Files
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.util.concurrent.ConcurrentLinkedQueue
import javax.net.ssl.SSLHandshakeException
import javax.net.ssl.SSLSocketFactory

/** Local addresses over HTTPS under the pinned root certificate, against real TLS sockets. */
class ServerTlsTest {
    /** A certificate authority laid out the way Caddy's internal one is, a root and an intermediate that signs leaves. */
    private class Authority(name: String) {
        val root: HeldCertificate = HeldCertificate.Builder().certificateAuthority(1).commonName("$name Root").build()
        private val intermediate: HeldCertificate =
            HeldCertificate.Builder().certificateAuthority(0).commonName("$name Intermediate").signedBy(root).build()

        val rootPem: String get() = root.certificatePem()
        val sha256: String get() = RootCertificates.sha256(root.certificate)

        private fun leaf(name: String): HeldCertificate = HeldCertificate.Builder().addSubjectAlternativeName(name).signedBy(intermediate).build()

        /** The chain a server presents for name, its leaf followed by the intermediate. */
        fun chain(name: String): Array<X509Certificate> = arrayOf(leaf(name).certificate, intermediate.certificate)

        fun serverCertificates(name: String): HandshakeCertificates =
            HandshakeCertificates.Builder().heldCertificate(leaf(name), intermediate.certificate).build()
    }

    /**
     * A Kinora server over HTTPS at host, answering identity with serverId, the addresses set on it
     * and reportedRoot, the device sign-in routes with an approval carrying pollRoot, and every other
     * path with the active profile.
     */
    private class SecureKinora(
        authority: Authority,
        val serverId: String,
        host: String,
        private val certificateName: String,
    ) : AutoCloseable {
        val server = MockWebServer()
        val requests = ConcurrentLinkedQueue<RecordedRequest>()
        var localAddresses: List<String> = emptyList()
        var publicAddress: String? = null
        var reportedRoot: String? = authority.rootPem
        var pollRoot: String? = authority.rootPem
        private val sockets = SwitchableSocketFactory(authority.serverCertificates(certificateName).sslSocketFactory())

        /** From now on the server presents a chain from authority, as an interception would. */
        fun presents(authority: Authority) {
            sockets.delegate = authority.serverCertificates(certificateName).sslSocketFactory()
        }

        init {
            server.useHttps(sockets)
            // HTTP/1.1 keeps the Host header readable in the recorded request. Over HTTP/2 it travels as :authority.
            server.protocols = listOf(Protocol.HTTP_1_1)
            server.dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse {
                    requests += request
                    val body = when (request.url.encodedPath) {
                        "/api/v1/server/identity" -> identityJson()

                        "/api/v1/auth/device/start" -> DEVICE_START

                        "/api/v1/auth/device/poll" -> KinoraJson.encodeToString(
                            DevicePollResponse.serializer(),
                            DevicePollResponse(
                                status = DevicePollResponse.STATUS_APPROVED,
                                accessToken = "access-9",
                                refreshToken = "refresh-9",
                                serverId = serverId,
                                localAddresses = localAddresses,
                                publicAddress = publicAddress,
                                rootCertificate = pollRoot,
                                rootCertificateSha256 = pollRoot?.let(RootCertificates::parse)?.let(RootCertificates::sha256),
                            ),
                        )

                        else -> Fixtures.read("profiles_active")
                    }
                    return MockResponse.Builder().body(body).addHeader("Content-Type", "application/json").build()
                }
            }
            server.start(InetAddress.getByName(LOOPBACK), 0)
        }

        private fun identityJson(): String {
            val root = reportedRoot
            val identity = ServerIdentity(
                serverId,
                "Living room",
                "1.0.0",
                localAddresses,
                publicAddress,
                root,
                root?.let(RootCertificates::parse)?.let(RootCertificates::sha256),
            )
            return KinoraJson.encodeToString(ServerIdentity.serializer(), identity)
        }

        val root: HttpUrl = server.url("/").newBuilder().host(host).build()
        val address: String get() = ServerAddress.display(root)

        override fun close() = server.close()
    }

    private val folder: File = Files.createTempDirectory("kinora-tls").toFile()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val servers = mutableListOf<AutoCloseable>()
    private val home = Authority("Home")
    private val intruder = Authority("Intruder")
    private var clients = 0

    @After
    fun close() {
        scope.cancel()
        servers.forEach { it.close() }
        folder.deleteRecursively()
    }

    private fun kinora(authority: Authority, serverId: String = "server-1", host: String = LOOPBACK, certificateName: String? = null) =
        SecureKinora(authority, serverId, host, certificateName ?: LanHost.nameFor(InetAddress.getByName(LOOPBACK))).also { servers += it }

    private fun client(
        saved: SavedServer?,
        tokens: TokenPair? = TokenPair("access-1", "refresh-1"),
        system: Authority? = null,
        discovery: ServerDiscovery = NoServerDiscovery,
    ): KinoraClient {
        val file = File(folder, "settings-${clients++}.preferences_pb")
        val dataStore = PreferenceDataStoreFactory.create(scope = scope) { file }
        val preferences = AppPreferences(dataStore)
        if (saved != null) runBlocking { preferences.saveServer(saved) }
        val base = KinoraClient.defaultHttpClient().newBuilder().dns(TestDns).build()
        val systemTrust = system?.let { HandshakeCertificates.Builder().addTrustedCertificate(it.root.certificate).build().trustManager }
            ?: ServerTrustManager.systemTrustManager()
        return KinoraClient(
            preferences,
            MemoryTokenStore(tokens),
            "Kinora test",
            scope,
            baseClient = base,
            discovery = discovery,
            systemTrust = systemTrust,
        )
    }

    /**
     * Resolves the test's domains to the loopback address, finds no .local name, the way a
     * system resolver without multicast DNS answers, and resolves everything else as usual.
     */
    private object TestDns : Dns {
        override fun lookup(hostname: String): List<InetAddress> = when {
            hostname == PUBLIC_HOST || hostname == OTHER_HOST -> listOf(InetAddress.getByName(LOOPBACK))
            hostname.endsWith(".local") -> throw UnknownHostException(hostname)
            else -> Dns.SYSTEM.lookup(hostname)
        }
    }

    @Test
    fun namesSpellTheAddressAndReadBack() {
        val ipv4 = InetAddress.getByName("192.168.1.20")
        val ipv6 = InetAddress.getByName("fd12::20")
        assertEquals("192-168-1-20.lan.kinora.internal", LanHost.nameFor(ipv4))
        assertEquals("fd12-0000-0000-0000-0000-0000-0000-0020.lan.kinora.internal", LanHost.nameFor(ipv6))
        assertEquals(ipv4, LanHost.addressOf("192-168-1-20.lan.kinora.internal"))
        assertEquals(ipv6, LanHost.addressOf("FD12-0000-0000-0000-0000-0000-0000-0020.lan.kinora.internal."))
        listOf(
            "192-168-01-20.lan.kinora.internal",
            "192-168-1-256.lan.kinora.internal",
            "fd12--20.lan.kinora.internal",
            "a.192-168-1-20.lan.kinora.internal",
            "watch.example.com",
        ).forEach { assertNull(it, LanHost.addressOf(it)) }
        assertTrue(LanHost.isPinned("https://192.168.1.20/".toHttpUrl()))
        assertTrue(LanHost.isPinned("https://[fd12::20]/".toHttpUrl()))
        assertFalse(LanHost.isPinned("http://192.168.1.20/".toHttpUrl()))
        assertFalse(LanHost.isPinned("https://watch.example.com/".toHttpUrl()))
        assertFalse(LanHost.isPinned("https://192-168-1-20.lan.kinora.internal/".toHttpUrl()))
    }

    @Test
    fun thePinnedTrustManagerAcceptsOnlyChainsToItsRoot() {
        val homeChain = home.chain("192-168-1-20.lan.kinora.internal")
        val intruderChain = intruder.chain("192-168-1-20.lan.kinora.internal")
        val pinned = PinnedTrustManager(home.root.certificate)
        pinned.checkServerTrusted(homeChain, "ECDHE_ECDSA")
        try {
            pinned.checkServerTrusted(intruderChain, "ECDHE_ECDSA")
            fail("A chain to another root is refused")
        } catch (_: CertificateException) {
            // Expected.
        }
        assertEquals(listOf(home.root.certificate), pinned.acceptedIssuers.toList())
    }

    @Test
    fun aLocalAddressIsReachedUnderItsNameWithThePinnedRoot() = runBlocking {
        val lan = kinora(home)
        val saved = SavedServer(address = lan.address, serverId = "server-1", localAddresses = listOf(lan.address), rootCertificate = home.rootPem)
        val client = client(saved)
        client.load()
        assertEquals(lan.root, client.server.value)
        client.api.activeProfile()
        val request = lan.requests.last()
        assertEquals("Bearer access-1", request.headers["Authorization"])
        assertEquals("The Host header keeps the address", "$LOOPBACK:${lan.root.port}", request.headers["Host"])
        assertEquals(listOf(LanHost.nameFor(InetAddress.getByName(LOOPBACK))), request.handshakeServerNames)
    }

    @Test
    fun aLocalAddressWithAnotherCertificateIsUnreachableAndTheSearchMovesToThePublicAddress() = runBlocking {
        val impostor = kinora(intruder)
        val public = kinora(home, host = PUBLIC_HOST, certificateName = PUBLIC_HOST)
        public.localAddresses = listOf(impostor.address)
        public.publicAddress = public.address
        val client = client(
            SavedServer(
                address = impostor.address,
                source = AddressSource.Local,
                serverId = "server-1",
                localAddresses = listOf(impostor.address),
                publicAddress = public.address,
                rootCertificate = home.rootPem,
            ),
            system = home,
        )
        client.load()
        assertEquals(public.root, client.server.value)
        assertEquals(AddressSource.Public, client.savedServer.value?.source)
        client.api.activeProfile()
        assertEquals("Bearer access-1", public.requests.last().headers["Authorization"])
        assertTrue("The impostor never received a request, the handshake already failed", impostor.requests.isEmpty())
    }

    @Test
    fun aFailedPinOnARunningRequestFailsOverToThePublicAddress() = runBlocking {
        val lan = kinora(home)
        val public = kinora(home, host = PUBLIC_HOST, certificateName = PUBLIC_HOST)
        listOf(lan, public).forEach {
            it.localAddresses = listOf(lan.address)
            it.publicAddress = public.address
        }
        val client = client(
            SavedServer(
                address = lan.address,
                source = AddressSource.Local,
                serverId = "server-1",
                localAddresses = listOf(lan.address),
                publicAddress = public.address,
                rootCertificate = home.rootPem,
            ),
            system = home,
        )
        client.load()
        assertEquals(lan.root, client.server.value)
        lan.presents(intruder)
        client.httpClient.connectionPool.evictAll()
        val before = lan.requests.size
        client.api.activeProfile()
        assertEquals(public.root, client.server.value)
        assertEquals("The local address received nothing once its certificate changed", before, lan.requests.size)
    }

    @Test
    fun thePublicAddressVouchesForTheRootTheLocalAddressIsPinnedTo() = runBlocking {
        val lan = kinora(home)
        val public = kinora(home, host = PUBLIC_HOST, certificateName = PUBLIC_HOST)
        public.localAddresses = listOf(lan.address)
        val client = client(null, tokens = null, system = home)
        val identity = client.identity(public.root)!!
        client.connect(public.root, identity, AddressSource.Typed)
        assertEquals("The root read under the system's trust is pinned", home.rootPem, client.savedServer.value?.rootCertificate)
        assertEquals(home.sha256, client.publicRootSha256(public.root, "server-1"))
        assertNull("A local address is never asked as a public one", client.publicRootSha256(lan.root, "server-1"))

        // The chosen domain is served under the same root and would answer as well, so only the local address is offered.
        val saved = client.savedServer.value!!.copy(address = lan.address, source = AddressSource.Local, chosenAddress = lan.address)
        val atHome = client(saved)
        atHome.load()
        assertEquals(lan.root, atHome.server.value)
    }

    @Test
    fun setupInspectsTheCertificateAgainstTheRootTheServerReports() = runBlocking {
        val lan = kinora(home)
        val client = client(null, tokens = null)
        val inspection = client.inspectLocal(lan.root)
        assertEquals(home.sha256, inspection.sha256)
        assertEquals(home.rootPem, inspection.rootCertificate)

        lan.reportedRoot = intruder.rootPem
        try {
            client.inspectLocal(lan.root)
            fail("A chain that does not lead to the reported root is refused")
        } catch (error: ServerCertificateException) {
            assertEquals(LocalInspection.NOT_ITS_OWN, error.message)
        }

        lan.reportedRoot = null
        try {
            client.inspectLocal(lan.root)
            fail("A server without a root certificate cannot be pinned")
        } catch (error: ServerCertificateException) {
            assertEquals(LocalInspection.NO_ROOT, error.message)
        }
        assertNull("Inspecting pins nothing", client.savedServer.value?.rootCertificate)
    }

    @Test
    fun quickConnectReportsThePinnedRootAndKeepsBothAddresses() = runBlocking {
        val lan = kinora(home)
        lan.localAddresses = listOf(lan.address, "https://192.168.1.20")
        lan.publicAddress = "https://watch.example.com"
        val client = client(null, tokens = null)
        val inspection = client.inspectLocal(lan.root)
        client.connect(lan.root, inspection.identity, AddressSource.Typed, inspection.rootCertificate)
        val steps = client.runDeviceSignIn("Living room TV").toList()
        assertEquals(DeviceSignInState.Approved, steps.last())
        val started = lan.requests.first { it.url.encodedPath == "/api/v1/auth/device/start" }
        val body = KinoraJson.parseToJsonElement(started.body!!.utf8()).jsonObject
        assertEquals(home.sha256, body["tlsRootSha256"]?.jsonPrimitive?.content)
        val saved = client.preferences.savedServer()!!
        assertEquals(listOf(lan.address, "https://192.168.1.20"), saved.localAddresses)
        assertEquals("https://watch.example.com", saved.publicAddress)
        assertEquals(home.rootPem, saved.rootCertificate)
        assertEquals("access-9", client.session.accessToken())
    }

    @Test
    fun aTypedDomainSignedInByQuickConnectSendsTheTokenWithItsFirstRequests() = runBlocking {
        val lan = kinora(home)
        val public = kinora(home, host = PUBLIC_HOST, certificateName = PUBLIC_HOST)
        listOf(lan, public).forEach {
            it.localAddresses = listOf(lan.address)
            it.publicAddress = public.address
        }
        val client = client(null, tokens = null, system = home)
        client.connect(public.root, client.identity(public.root), AddressSource.Typed)
        val steps = client.runDeviceSignIn("Living room TV").toList()
        assertEquals(DeviceSignInState.Approved, steps.last())
        client.api.activeProfile()
        val reached = (lan.requests + public.requests).last { it.url.encodedPath != "/api/v1/server/identity" }
        assertEquals("Bearer access-9", reached.headers["Authorization"])
    }

    @Test
    fun quickConnectRefusesAnApprovalCarryingAnotherRoot() = runBlocking {
        val lan = kinora(home)
        lan.pollRoot = intruder.rootPem
        val client = client(null, tokens = null)
        val inspection = client.inspectLocal(lan.root)
        client.connect(lan.root, inspection.identity, AddressSource.Typed, inspection.rootCertificate)
        val steps = client.runDeviceSignIn("Living room TV").toList()
        assertEquals(DeviceSignInState.Failed(DeviceSignIn.CERTIFICATE_MISMATCH), steps.last())
        assertNull("No tokens are kept", client.session.accessToken())
        assertEquals(home.rootPem, client.savedServer.value?.rootCertificate)
    }

    @Test
    fun aDomainServedUnderTheServersOwnRootIsInspectedThenPinned() = runBlocking {
        val domain = kinora(home, host = PUBLIC_HOST, certificateName = PUBLIC_HOST)
        domain.publicAddress = domain.address
        val client = client(null, tokens = null)
        try {
            client.identity(domain.root)
            fail("The system's trust does not know the server's own root")
        } catch (_: SSLHandshakeException) {
            // Expected.
        }
        val inspection = client.inspectLocal(domain.root)
        assertEquals(home.sha256, inspection.sha256)
        client.connect(domain.root, inspection.identity, AddressSource.Typed, inspection.rootCertificate)
        assertEquals(home.rootPem, client.savedServer.value?.rootCertificate)
        assertEquals("server-1", client.identity(domain.root)?.serverId)

        val steps = client.runDeviceSignIn("Living room TV").toList()
        assertEquals(DeviceSignInState.Approved, steps.last())
        val started = domain.requests.last { it.url.encodedPath == "/api/v1/auth/device/start" }
        val body = KinoraJson.parseToJsonElement(started.body!!.utf8()).jsonObject
        assertEquals("The connection was verified under the pinned root", home.sha256, body["tlsRootSha256"]?.jsonPrimitive?.content)
        assertEquals(listOf(PUBLIC_HOST), started.handshakeServerNames)

        val later = client(client.preferences.savedServer())
        later.load()
        assertEquals(domain.root, later.server.value)
        later.api.activeProfile()
        assertEquals("Bearer access-1", domain.requests.last().headers["Authorization"])
    }

    @Test
    fun aDomainWhoseChainDoesNotLeadToTheReportedRootIsRefused() = runBlocking {
        val domain = kinora(intruder, host = PUBLIC_HOST, certificateName = PUBLIC_HOST)
        domain.reportedRoot = home.rootPem
        val client = client(null, tokens = null)
        try {
            client.inspectLocal(domain.root)
            fail("A chain to another root is refused")
        } catch (error: ServerCertificateException) {
            assertEquals(LocalInspection.NOT_ITS_OWN, error.message)
        }

        val pinned = client(SavedServer(address = domain.address, serverId = "server-1", rootCertificate = home.rootPem))
        pinned.load()
        try {
            pinned.api.activeProfile()
            fail("A saved domain presenting another root is unreachable")
        } catch (_: SSLHandshakeException) {
            // Expected.
        }
        assertTrue(domain.requests.none { it.url.encodedPath == "/api/v1/profiles/active" })
    }

    @Test
    fun theFailoverReachesAPublicDomainServedUnderThePinnedRoot() = runBlocking {
        val impostor = kinora(intruder)
        val public = kinora(home, host = PUBLIC_HOST, certificateName = PUBLIC_HOST)
        public.localAddresses = listOf(impostor.address)
        public.publicAddress = public.address
        val client = client(
            SavedServer(
                address = impostor.address,
                source = AddressSource.Local,
                serverId = "server-1",
                localAddresses = listOf(impostor.address),
                publicAddress = public.address,
                rootCertificate = home.rootPem,
            ),
        )
        client.load()
        assertEquals(public.root, client.server.value)
        assertEquals(AddressSource.Public, client.savedServer.value?.source)
        assertEquals(home.rootPem, client.savedServer.value?.rootCertificate)
        client.api.activeProfile()
        assertEquals("Bearer access-1", public.requests.last().headers["Authorization"])
    }

    @Test
    fun aDomainTheSavedServerDoesNotNameGetsOnlyTheSystemsTrust() = runBlocking {
        val lan = kinora(home)
        val other = kinora(home, host = OTHER_HOST, certificateName = OTHER_HOST)
        val client = client(SavedServer(address = lan.address, serverId = "server-1", rootCertificate = home.rootPem))
        client.load()
        try {
            client.httpClient.newCall(Request.Builder().url(other.root.resolve("stream/abc")!!).build()).execute().close()
            fail("The pinned root covers only the saved server's own domains")
        } catch (_: SSLHandshakeException) {
            // Expected.
        }
        assertTrue(other.requests.isEmpty())
    }

    @Test
    fun aLocalNameTheSystemCannotResolveIsFoundByItsAnnouncement() = runBlocking {
        val lan = kinora(home)
        val announcement = DiscoveredServer("server-1", "Living room", lan.root, "1.0.0", home.sha256, host = "kinora.local")
        val client = client(null, tokens = null, discovery = { flowOf(announcement) })
        val named = lan.root.newBuilder().host("kinora.local").build()
        val inspection = client.inspectLocal(named)
        assertEquals(home.sha256, inspection.sha256)
        assertEquals("The Host header keeps the name", "kinora.local:${lan.root.port}", lan.requests.last().headers["Host"])
        assertEquals(listOf(LanHost.nameFor(InetAddress.getByName(LOOPBACK))), lan.requests.last().handshakeServerNames)

        client.connect(named, inspection.identity, AddressSource.Typed, inspection.rootCertificate)
        client.api.activeProfile()
        assertEquals("/api/v1/profiles/active", lan.requests.last().url.encodedPath)

        val missing = lan.root.newBuilder().host("media.local").build()
        try {
            client.inspectLocal(missing)
            fail("No server announces media.local")
        } catch (error: UnknownHostException) {
            assertEquals(LocalNameDns.notAnnounced("media.local"), error.message)
        }
    }

    @Test
    fun streamLinksNeverCarryTheAccessToken() {
        val server = "https://192.168.1.20/kinora/".toHttpUrl()
        assertTrue(AccessTokenInterceptor.carriesToken(server, "https://192.168.1.20/kinora/api/v1/watch/home".toHttpUrl()))
        assertFalse(AccessTokenInterceptor.carriesToken(server, "https://192.168.1.20/kinora/stream/abc/file?t=x".toHttpUrl()))
        assertTrue(AccessTokenInterceptor.carriesToken(server, "https://192.168.1.20/kinora/streams".toHttpUrl()))
        assertFalse(AccessTokenInterceptor.carriesToken(server, "https://watch.example.com/kinora/api/v1/x".toHttpUrl()))
        val plain = "https://watch.example.com/".toHttpUrl()
        assertFalse(AccessTokenInterceptor.carriesToken(plain, "https://watch.example.com/stream/fonts/1/2?t=x".toHttpUrl()))
    }

    @Test
    fun thePlayerClientSendsNoAccessTokenToStreams() = runBlocking {
        val lan = kinora(home)
        val client = client(SavedServer(address = lan.address, serverId = "server-1", rootCertificate = home.rootPem))
        client.load()
        val link = lan.root.resolve("stream/abc/file?t=short")!!
        client.signedInClient.newCall(Request.Builder().url(link).build()).execute().close()
        client.httpClient.newCall(Request.Builder().url(link).build()).execute().close()
        val streams = lan.requests.filter { it.url.encodedPath.startsWith("/stream/") }
        assertEquals(2, streams.size)
        assertTrue(streams.all { it.headers["Authorization"] == null })
    }

    @Test
    fun theHostHeaderBracketsIpv6AndDropsTheDefaultPort() {
        assertEquals("[fd12::20]", LanHostInterceptor.hostHeader("https://[fd12::20]/".toHttpUrl()))
        assertEquals("192.168.1.20:8443", LanHostInterceptor.hostHeader("https://192.168.1.20:8443/".toHttpUrl()))
    }

    /** Hands out sockets from delegate, which a test can replace while the server runs. */
    private class SwitchableSocketFactory(@Volatile var delegate: SSLSocketFactory) : SSLSocketFactory() {
        override fun getDefaultCipherSuites(): Array<String> = delegate.defaultCipherSuites

        override fun getSupportedCipherSuites(): Array<String> = delegate.supportedCipherSuites

        override fun createSocket(socket: Socket, host: String?, port: Int, autoClose: Boolean): Socket =
            delegate.createSocket(socket, host, port, autoClose)

        override fun createSocket(host: String, port: Int): Socket = delegate.createSocket(host, port)

        override fun createSocket(host: String, port: Int, localHost: InetAddress, localPort: Int): Socket =
            delegate.createSocket(host, port, localHost, localPort)

        override fun createSocket(host: InetAddress, port: Int): Socket = delegate.createSocket(host, port)

        override fun createSocket(address: InetAddress, port: Int, localAddress: InetAddress, localPort: Int): Socket =
            delegate.createSocket(address, port, localAddress, localPort)
    }

    companion object {
        private const val LOOPBACK = "127.0.0.1"
        private const val PUBLIC_HOST = "kinora.test"
        private const val OTHER_HOST = "elsewhere.test"
        private const val DEVICE_START =
            """{"deviceCode":"device-1","userCode":"ABCD1234","deviceName":"Living room TV","verificationUrl":"https://kinora.test/link",""" +
                """"verificationUrlComplete":"https://kinora.test/link?code=ABCD1234","expiresIn":600,"interval":1}"""
    }
}
