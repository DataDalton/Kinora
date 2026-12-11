package com.kinora.tv.core

import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.preferencesDataStore
import com.kinora.tv.core.api.ApiTransport
import com.kinora.tv.core.api.KinoraApi
import com.kinora.tv.core.api.ServerProvider
import com.kinora.tv.core.auth.AccessTokenInterceptor
import com.kinora.tv.core.auth.AuthApi
import com.kinora.tv.core.auth.DeviceSignIn
import com.kinora.tv.core.auth.DeviceSignInState
import com.kinora.tv.core.auth.EncryptedTokenStore
import com.kinora.tv.core.auth.KeystoreTokenCipher
import com.kinora.tv.core.auth.RefreshingAuthenticator
import com.kinora.tv.core.auth.SessionManager
import com.kinora.tv.core.auth.TokenStore
import com.kinora.tv.core.auth.UserAgentInterceptor
import com.kinora.tv.core.auth.deviceSignInCalls
import com.kinora.tv.core.discovery.AddressSource
import com.kinora.tv.core.discovery.AndroidLocalNetworkAccess
import com.kinora.tv.core.discovery.AndroidNetworkChanges
import com.kinora.tv.core.discovery.FailoverInterceptor
import com.kinora.tv.core.discovery.FindOutcome
import com.kinora.tv.core.discovery.IdentityApi
import com.kinora.tv.core.discovery.LocalNameDns
import com.kinora.tv.core.discovery.LocalNetworkAccess
import com.kinora.tv.core.discovery.LocalReturn
import com.kinora.tv.core.discovery.NetworkChanges
import com.kinora.tv.core.discovery.NoServerDiscovery
import com.kinora.tv.core.discovery.NsdServerDiscovery
import com.kinora.tv.core.discovery.Resolution
import com.kinora.tv.core.discovery.SavedServer
import com.kinora.tv.core.discovery.ServerConnection
import com.kinora.tv.core.discovery.ServerDiscovery
import com.kinora.tv.core.discovery.ServerIdentity
import com.kinora.tv.core.discovery.ServerLocator
import com.kinora.tv.core.discovery.ServerResolver
import com.kinora.tv.core.model.DevicePollResponse
import com.kinora.tv.core.music.MusicApi
import com.kinora.tv.core.party.PartyApi
import com.kinora.tv.core.realtime.RealtimeAuth
import com.kinora.tv.core.realtime.RealtimeClient
import com.kinora.tv.core.storage.AppPreferences
import com.kinora.tv.core.tls.ChainCapture
import com.kinora.tv.core.tls.LanHost
import com.kinora.tv.core.tls.LanHostInterceptor
import com.kinora.tv.core.tls.LocalInspection
import com.kinora.tv.core.tls.PinnedDomains
import com.kinora.tv.core.tls.RootCertificates
import com.kinora.tv.core.tls.ServerCertificateException
import com.kinora.tv.core.tls.ServerTrustManager
import com.kinora.tv.core.tls.serverTls
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.onEach
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.withContext
import okhttp3.ConnectionPool
import okhttp3.Dns
import okhttp3.HttpUrl
import okhttp3.OkHttpClient
import java.io.IOException
import java.security.cert.X509Certificate
import java.util.concurrent.TimeUnit
import javax.net.ssl.X509TrustManager

private val Context.settingsDataStore: DataStore<Preferences> by preferencesDataStore(name = "settings")
private val Context.tokenDataStore: DataStore<Preferences> by preferencesDataStore(name = "session")

/**
 * Everything that talks to the Kinora server, wired once per process. The plain client serves
 * the sign-in routes, images, the player and the updater, the signed-in client adds the access
 * token and refreshes it on a 401. The address in use changes only to one whose identity answered
 * with the saved server id, and the access token interceptor only adds tokens for the address in
 * use. Every client reaches a local address over HTTPS under the pinned root certificate and any
 * other address under the system's trust, see com.kinora.tv.core.tls. A domain of the saved server
 * that the system's trust rejects is also accepted under the pinned root. A local address that
 * fails the pinned check counts as unreachable, so the address search moves on to the public
 * address. A .local name the system resolver does not know is looked up in the servers announced
 * on the network, see [LocalNameDns].
 */
class KinoraClient(
    val preferences: AppPreferences,
    tokenStore: TokenStore,
    userAgent: String,
    scope: CoroutineScope,
    private val baseClient: OkHttpClient = defaultHttpClient(),
    val discovery: ServerDiscovery = NoServerDiscovery,
    val localNetwork: LocalNetworkAccess = LocalNetworkAccess.Granted,
    private val systemTrust: X509TrustManager = ServerTrustManager.systemTrustManager(),
    private val networkChanges: NetworkChanges = NetworkChanges.None,
) {
    private val serverState = MutableStateFlow<HttpUrl?>(null)
    private val savedServerState = MutableStateFlow<SavedServer?>(null)
    private val serverProvider = ServerProvider { serverState.value }

    /** The root certificate local addresses are trusted under, from the saved server. */
    @Volatile
    private var pinnedRoot: X509Certificate? = null

    /** The saved server's domains, which may be served under the pinned root. */
    private val pinnedDomains = PinnedDomains()

    private val userAgentInterceptor = UserAgentInterceptor(userAgent)

    private val dns: Dns = LocalNameDns(baseClient.dns, discovery)

    /** Added last to every client, since the interceptors before it compare URLs with the address in use. */
    private val lanHosts = LanHostInterceptor(dns)

    private val tlsClient: OkHttpClient =
        baseClient.newBuilder().serverTls({ pinnedRoot }, system = systemTrust, dns = dns, domains = pinnedDomains).build()

    /** The client for identity requests. It has no token or failover interceptor. */
    private val probeClient: OkHttpClient = tlsClient.newBuilder().addInterceptor(userAgentInterceptor).addInterceptor(lanHosts).build()

    private val identityApi = IdentityApi(probeClient)

    /** Identity requests under the system's trust alone, for a public address that vouches for a root. */
    private val systemIdentityApi = IdentityApi(
        baseClient.newBuilder()
            .serverTls({ null }, system = systemTrust, dns = dns)
            .addInterceptor(userAgentInterceptor)
            .addInterceptor(lanHosts)
            .build(),
    )

    private val locator = ServerLocator(
        preferences,
        ServerResolver(identityApi, discovery, localNetwork = localNetwork),
        onSwitch = { saved, address ->
            remember(saved)
            serverState.value = address
        },
    )

    /** Moves back to a local address after a fall back to the public one, see [LocalReturn]. */
    private val localReturn = LocalReturn(
        scope,
        isAway = { serverState.value?.let { !LocalNetworkAccess.isLocal(it) } == true },
        check = { withDiscovery -> locator.returnToLocal(withDiscovery) },
    )

    private val failover = FailoverInterceptor({ serverState.value }) { failed ->
        locator.find(failed)
        serverState.value
    }

    /**
     * The plain client with the app's User-Agent, for sign-in routes, images, the player, subtitles
     * and the updater. Stream links carry their own short-lived token, so it never sends the access token.
     */
    val httpClient: OkHttpClient = tlsClient.newBuilder()
        .addInterceptor(userAgentInterceptor)
        .addInterceptor(failover)
        .addInterceptor(lanHosts)
        .build()

    val authApi = AuthApi(ApiTransport(httpClient, serverProvider))
    val session = SessionManager(tokenStore, authApi)

    /** The client that adds the access token to API requests for the address in use. */
    val signedInClient: OkHttpClient = tlsClient.newBuilder()
        .addInterceptor(userAgentInterceptor)
        .addInterceptor(failover)
        .addInterceptor(AccessTokenInterceptor(session) { url -> AccessTokenInterceptor.carriesToken(serverState.value, url) })
        .addInterceptor(lanHosts)
        .authenticator(RefreshingAuthenticator(session))
        .build()

    val api = KinoraApi(ApiTransport(signedInClient, serverProvider))
    val parties = PartyApi(ApiTransport(signedInClient, serverProvider))
    val music = MusicApi(ApiTransport(signedInClient, serverProvider))
    val deviceSignIn = DeviceSignIn(authApi.deviceSignInCalls(::currentRootFingerprint), session, ::acceptLinkAnswer)

    val realtime = RealtimeClient(
        httpClient,
        serverProvider,
        object : RealtimeAuth {
            override fun accessToken(): String? = session.accessToken()

            override suspend fun onTokenRefused() {
                session.refresh(session.accessToken())
            }
        },
        scope,
    )

    val server: StateFlow<HttpUrl?> = serverState.asStateFlow()

    /** The saved server record, with how the address in use was found. */
    val savedServer: StateFlow<SavedServer?> = savedServerState.asStateFlow()

    /** The address in use with how it was found, updated whenever the address search switches it. */
    val connection: StateFlow<ServerConnection> = combine(serverState, savedServerState, ::ServerConnection)
        .stateIn(scope, SharingStarted.Eagerly, ServerConnection(null, null))

    /**
     * Reads the saved server and tokens, then looks for the server at its local addresses, its
     * public address and on the network, in that order. The saved address stays when none answers.
     * Call before the first request.
     */
    suspend fun load() {
        serverState.value = preferences.server()
        remember(preferences.savedServer())
        session.load()
        if (savedServerState.value?.serverId != null) locator.find(force = true) else refreshIdentity()
        if (localReturn.start()) networkChanges.register(localReturn::networkChanged)
    }

    /** Checks for the local address when the app returns to the foreground. */
    fun onForeground() = localReturn.request(withDiscovery = true)

    /** Holds address changes while a player is open, so playback and watch parties keep their connection. */
    fun setPlayerOpen(open: Boolean) = localReturn.setPlayerOpen(open)

    /**
     * Device sign-in. Once the sign-in is approved, the identity at the address in use is read and
     * saved, so the TV knows every local address and the public address however it first reached the server.
     */
    fun runDeviceSignIn(deviceName: String?): Flow<DeviceSignInState> =
        deviceSignIn.run(deviceName).onEach { step -> if (step == DeviceSignInState.Approved) refreshIdentity() }

    /**
     * Reads the identity at the address in use and saves its id, local addresses and public address.
     * A record that already has a different id is left unchanged. Returns whether the record was saved.
     */
    suspend fun refreshIdentity(): Boolean {
        val server = serverState.value ?: return false
        val identity = try {
            identityApi.identity(server, SETUP_TIMEOUT_MILLIS)
        } catch (_: IOException) {
            null
        } ?: return false
        return adopt(server, identity)
    }

    /** Saves what identity, read at server, says about the saved server. False when it names another server. */
    private suspend fun adopt(server: HttpUrl, identity: ServerIdentity): Boolean {
        val saved = savedServerState.value ?: preferences.savedServer() ?: SavedServer.chosen(server, null, AddressSource.Typed)
        if (saved.serverId != null && saved.serverId != identity.serverId) return false
        val updated = saved.copy(serverId = identity.serverId).reachedAt(Resolution(server, saved.source, identity))
        preferences.saveServer(updated)
        remember(updated)
        return true
    }

    /**
     * Shows saved as the saved server and trusts local addresses under its root certificate from
     * now on, along with its domains whose certificate the system's trust rejects.
     */
    private suspend fun remember(saved: SavedServer?) {
        val root = RootCertificates.parse(saved?.rootCertificate)
        val domainsChanged = pinnedDomains.replace(saved?.domainHosts.orEmpty())
        if (root != pinnedRoot || domainsChanged) {
            pinnedRoot = root
            // Connections made under the previous root or domains are not used again.
            closeConnections(tlsClient.connectionPool)
        }
        savedServerState.value = saved
    }

    /**
     * Closes the idle connections in pool. Closing a TLS connection sends its close message over
     * the network, which Android refuses on the main thread, so it runs on the IO dispatcher.
     */
    private suspend fun closeConnections(pool: ConnectionPool) = withContext(Dispatchers.IO) { pool.evictAll() }

    /** True when the connection to server is checked against the pinned root rather than the system's trust. */
    private fun isUnderPinnedRoot(server: HttpUrl): Boolean =
        LanHost.isPinned(server) || (server.isHttps && pinnedDomains.isUnderRoot(server.host))

    /**
     * The fingerprint the connection to the address in use was verified against. Null at an
     * address the system's trust vouches for.
     */
    private fun currentRootFingerprint(): String? {
        val server = serverState.value ?: return null
        if (!isUnderPinnedRoot(server)) return null
        return pinnedRoot?.let(RootCertificates::sha256)
    }

    /**
     * Checks an approved sign-in answer and keeps the addresses and root certificate it carries,
     * so the TV knows both its local and its public address. Over a local address the root must be
     * the pinned one, and so must it over a domain served under the pinned root. Returns the
     * message to show when it is not.
     */
    private suspend fun acceptLinkAnswer(answer: DevicePollResponse): String? {
        val server = serverState.value ?: return null
        val root = RootCertificates.parse(answer.rootCertificate)
        val sha256 = root?.let(RootCertificates::sha256)
        if (sha256 != null && answer.rootCertificateSha256 != null && !answer.rootCertificateSha256.equals(sha256, ignoreCase = true)) {
            return DeviceSignIn.CERTIFICATE_MISMATCH
        }
        if (isUnderPinnedRoot(server) && (sha256 == null || sha256 != currentRootFingerprint())) return DeviceSignIn.CERTIFICATE_MISMATCH
        val serverId = answer.serverId ?: return null
        val identity = ServerIdentity(
            serverId = serverId,
            localAddresses = answer.localAddresses.orEmpty(),
            publicAddress = answer.publicAddress,
            rootCertificate = answer.rootCertificate,
            rootCertificateSha256 = answer.rootCertificateSha256,
        )
        adopt(server, identity)
        return null
    }

    /**
     * Reads the identity at a local address, or at a domain whose certificate the system's trust
     * rejects, before anything is pinned for it, and checks the certificate it presented leads to
     * the root certificate it reports. Throws ServerCertificateException when it does not or
     * reports none, and IOException when the address cannot be reached.
     */
    suspend fun inspectLocal(server: HttpUrl): LocalInspection {
        val capture = ChainCapture()
        val client = baseClient.newBuilder()
            .connectionPool(ConnectionPool())
            .serverTls({ null }, capture, systemTrust, dns)
            .addInterceptor(userAgentInterceptor)
            .addInterceptor(lanHosts)
            .build()
        try {
            val identity = IdentityApi(client).identity(server, SETUP_TIMEOUT_MILLIS)
                ?: throw ServerCertificateException(LocalInspection.NO_ROOT)
            return LocalInspection.verify(identity, capture.single())
        } finally {
            closeConnections(client.connectionPool)
        }
    }

    /**
     * The fingerprint of the root certificate the public address reports for serverId, read under
     * the system's trust. Null when it is not an HTTPS address outside the local network, cannot
     * be reached, names another server or reports no certificate.
     */
    suspend fun publicRootSha256(publicAddress: HttpUrl, serverId: String): String? {
        if (!publicAddress.isHttps || LanHost.isLan(publicAddress.host)) return null
        val identity = try {
            systemIdentityApi.identity(publicAddress, SETUP_TIMEOUT_MILLIS)
        } catch (_: IOException) {
            null
        }
        if (identity?.serverId != serverId) return null
        return RootCertificates.parse(identity.rootCertificate)?.let(RootCertificates::sha256)
    }

    /**
     * True when a server is saved, the local network permission is missing and the start screen
     * has not asked for it yet. Android versions without the permission count as granted.
     */
    suspend fun shouldAskLocalNetwork(): Boolean =
        !localNetwork.isGranted() && preferences.server() != null && !preferences.localNetworkAsked()

    suspend fun localNetworkAsked() = preferences.setLocalNetworkAsked()

    /** Runs the address search again, for the settings screen. */
    suspend fun findServer(): FindOutcome = locator.find(force = true)

    /**
     * The identity at server, read without an access token. Null for an older server that has no
     * identity route. Throws IOException when the server cannot be reached.
     */
    suspend fun identity(server: HttpUrl): ServerIdentity? = identityApi.identity(server, SETUP_TIMEOUT_MILLIS)

    /** Switches to a server without an identity, the way older servers answer. */
    suspend fun setServer(server: HttpUrl) = connect(server, null, AddressSource.Typed)

    /**
     * Switches to server, chosen on the setup screen. The session stays when identity names the
     * saved server, or when an older server keeps its address. Otherwise the session of the
     * previous server is ended first. rootCertificate is the root confirmed for a local address.
     */
    suspend fun connect(server: HttpUrl, identity: ServerIdentity?, source: AddressSource, rootCertificate: String? = null) {
        val saved = savedServerState.value ?: preferences.savedServer()
        val sameServer = if (identity != null && saved?.serverId != null) {
            identity.serverId == saved.serverId
        } else {
            serverState.value == server && (identity == null || saved?.serverId == null)
        }
        if (serverState.value != null && !sameServer && session.isSignedIn) signOut()
        val record = SavedServer.chosen(server, identity, source, rootCertificate)
        preferences.saveServer(record)
        remember(record)
        serverState.value = server
    }

    /** Ends this TV's session on the server and forgets the tokens. */
    suspend fun signOut() {
        realtime.stop()
        authApi.logout(session.accessToken(), session.refreshToken())
        session.clear()
    }

    companion object {
        private const val CONNECT_TIMEOUT_SECONDS = 10L
        private const val READ_TIMEOUT_SECONDS = 30L
        private const val SETUP_TIMEOUT_MILLIS = 10_000L

        fun defaultHttpClient(): OkHttpClient = OkHttpClient.Builder()
            .connectTimeout(CONNECT_TIMEOUT_SECONDS, TimeUnit.SECONDS)
            .readTimeout(READ_TIMEOUT_SECONDS, TimeUnit.SECONDS)
            .build()

        /** The client with its stores in the app's DataStore files and the token key in the Android Keystore. */
        fun create(context: Context, userAgent: String, scope: CoroutineScope): KinoraClient {
            val appContext = context.applicationContext
            return KinoraClient(
                preferences = AppPreferences(appContext.settingsDataStore),
                tokenStore = EncryptedTokenStore(appContext.tokenDataStore, KeystoreTokenCipher()),
                userAgent = userAgent,
                scope = scope,
                discovery = NsdServerDiscovery(appContext),
                localNetwork = AndroidLocalNetworkAccess(appContext),
                networkChanges = AndroidNetworkChanges(appContext),
            )
        }
    }
}
