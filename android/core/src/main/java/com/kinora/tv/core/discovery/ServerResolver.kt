package com.kinora.tv.core.discovery

import com.kinora.tv.core.api.ServerAddress
import com.kinora.tv.core.tls.LanHost
import com.kinora.tv.core.tls.RootCertificates
import kotlinx.coroutines.cancelChildren
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.firstOrNull
import kotlinx.coroutines.flow.mapNotNull
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.Serializable
import okhttp3.HttpUrl
import java.io.IOException

/** How the address in use was found. */
@Serializable
enum class AddressSource {
    /** One of the local addresses the server lists in its identity. */
    Local,

    /** The public address the server lists in its identity. */
    Public,

    /** Found by network service discovery, at setup or when no saved address answered. */
    Discovered,

    /** Typed on the setup screen. */
    Typed,
}

/**
 * The server this TV is set up for. serverId is null for an older server without the identity
 * route, which is then only ever reached at address. chosenAddress is the one typed or picked at
 * setup, tried along with the local addresses. rootCertificate is the PEM of the root certificate
 * the local addresses are trusted under, see com.kinora.tv.core.tls.
 */
@Serializable
data class SavedServer(
    val address: String,
    val source: AddressSource = AddressSource.Typed,
    val serverId: String? = null,
    val name: String? = null,
    val localAddresses: List<String> = emptyList(),
    val publicAddress: String? = null,
    val chosenAddress: String? = null,
    val chosenSource: AddressSource = AddressSource.Typed,
    val rootCertificate: String? = null,
) {
    val addressUrl: HttpUrl? get() = ServerAddress.normalize(address)

    /**
     * The domain names of the saved HTTPS addresses outside the local network. Each is trusted
     * under the pinned root when the system's trust rejects its certificate, since the server's
     * identity, read under one trust or the other, named it or the user confirmed it at setup.
     */
    val domainHosts: Set<String>
        get() = (listOf(address, chosenAddress, publicAddress) + localAddresses)
            .mapNotNull { it?.let(ServerAddress::normalize) }
            .filter { it.isHttps && !LanHost.isLan(it.host) && !LanHost.isName(it.host) }
            .mapTo(LinkedHashSet()) { it.host }

    /**
     * The same server reached at a verified address, with the address lists from its latest
     * identity. The root certificate is taken from an identity read over HTTPS at a domain, which
     * the system's trust vouches for, or the pinned root when the domain is served under it, in
     * which case the server reports that same root. An identity read at a local address was
     * already checked against the pinned root, so the pinned one stays.
     */
    fun reachedAt(resolution: Resolution): SavedServer = copy(
        address = ServerAddress.display(resolution.address),
        source = resolution.source,
        name = resolution.identity.name.ifBlank { name },
        localAddresses = resolution.identity.localAddresses.mapNotNull { ServerAddress.normalize(it)?.let(ServerAddress::display) },
        publicAddress = resolution.identity.publicAddress?.let(ServerAddress::normalize)?.let(ServerAddress::display),
        rootCertificate = vouchedRoot(resolution.address, resolution.identity) ?: rootCertificate,
    )

    companion object {
        /**
         * The record saved when setup connects to server, with identity null for an older server.
         * rootCertificate is the root the user or the public address confirmed for a local address.
         */
        fun chosen(server: HttpUrl, identity: ServerIdentity?, source: AddressSource, rootCertificate: String? = null): SavedServer {
            val display = ServerAddress.display(server)
            val base = SavedServer(
                address = display,
                source = source,
                chosenAddress = display,
                chosenSource = source,
                rootCertificate = rootCertificate,
            )
            return if (identity == null) base else base.copy(serverId = identity.serverId).reachedAt(Resolution(server, source, identity))
        }

        /** The identity's root certificate when it was read over HTTPS at a domain outside the local network. */
        fun vouchedRoot(address: HttpUrl, identity: ServerIdentity): String? {
            if (!address.isHttps || LanHost.isLan(address.host)) return null
            return identity.rootCertificate?.takeIf { RootCertificates.parse(it) != null }
        }
    }
}

/** The address in use and the saved record it belongs to, which tells how the address was found. */
data class ServerConnection(val address: HttpUrl?, val saved: SavedServer?) {
    val source: AddressSource? get() = saved?.source
}

/** An address that answered the identity route with the saved serverId. */
data class Resolution(val address: HttpUrl, val source: AddressSource, val identity: ServerIdentity)

/** One address to try, with the source it is labelled with when it answers. */
data class AddressCandidate(val address: HttpUrl, val source: AddressSource)

/**
 * Finds a working address for a saved server. The local addresses and the address chosen at
 * setup are tried together with a short timeout, then the public address, then network service
 * discovery for an announcement with the saved id. An address only counts when its identity
 * route answers with the saved serverId, so a different server at a reused address is never used.
 * Without the local network permission, local hosts and network service discovery are skipped and
 * the other addresses are still tried.
 */
class ServerResolver(
    private val probe: IdentityProbe,
    private val discovery: ServerDiscovery,
    private val localTimeoutMillis: Long = LOCAL_TIMEOUT_MILLIS,
    private val publicTimeoutMillis: Long = PUBLIC_TIMEOUT_MILLIS,
    private val discoveryTimeoutMillis: Long = DISCOVERY_TIMEOUT_MILLIS,
    private val localNetwork: LocalNetworkAccess = LocalNetworkAccess.Granted,
) {
    /** Null when the server has no saved id or nothing answered with it. */
    suspend fun resolve(saved: SavedServer): Resolution? {
        val serverId = saved.serverId ?: return null
        val granted = localNetwork.isGranted()
        val (allNearby, public) = candidates(saved)
        val nearby = if (granted) allNearby else allNearby.filterNot { LocalNetworkAccess.isLocal(it.address) }
        firstVerified(nearby, serverId, localTimeoutMillis)?.let { return it }
        public?.let { verify(it, serverId, publicTimeoutMillis) }?.let { return it }
        return if (granted) discover(serverId) else null
    }

    /**
     * Tries only the addresses on the local network, for moving back from the public address.
     * Network service discovery runs too when withDiscovery is true, which finds the server after
     * its local address changed. Null without the local network permission or when none answers.
     */
    suspend fun resolveNearby(saved: SavedServer, withDiscovery: Boolean): Resolution? {
        val serverId = saved.serverId ?: return null
        if (!localNetwork.isGranted()) return null
        val nearby = candidates(saved).first.filter { LocalNetworkAccess.isLocal(it.address) }
        firstVerified(nearby, serverId, localTimeoutMillis)?.let { return it }
        return if (withDiscovery) discover(serverId) else null
    }

    /** Verifies one address the user or an announcement offered. Null when it does not answer with serverId. */
    suspend fun verify(candidate: AddressCandidate, serverId: String, timeoutMillis: Long = localTimeoutMillis): Resolution? {
        val identity = try {
            withTimeoutOrNull(timeoutMillis + TIMEOUT_SLACK_MILLIS) { probe.identity(candidate.address, timeoutMillis) }
        } catch (_: IOException) {
            null
        }
        return if (identity?.serverId == serverId) Resolution(candidate.address, candidate.source, identity) else null
    }

    /** All nearby candidates are asked at once, and the first to answer with serverId wins. */
    private suspend fun firstVerified(candidates: List<AddressCandidate>, serverId: String, timeoutMillis: Long): Resolution? {
        if (candidates.isEmpty()) return null
        return coroutineScope {
            val answers = Channel<Resolution?>(candidates.size)
            candidates.forEach { candidate -> launch { answers.send(verify(candidate, serverId, timeoutMillis)) } }
            var winner: Resolution? = null
            var answered = 0
            while (winner == null && answered < candidates.size) {
                winner = answers.receive()
                answered++
            }
            coroutineContext.cancelChildren()
            winner
        }
    }

    private suspend fun discover(serverId: String): Resolution? = withTimeoutOrNull(discoveryTimeoutMillis) {
        discovery.discover()
            .mapNotNull { found ->
                if (found.serverId != serverId) return@mapNotNull null
                verify(AddressCandidate(found.root, AddressSource.Discovered), serverId)
            }
            .firstOrNull()
    }

    companion object {
        const val LOCAL_TIMEOUT_MILLIS = 2_000L
        const val PUBLIC_TIMEOUT_MILLIS = 5_000L
        const val DISCOVERY_TIMEOUT_MILLIS = 8_000L
        private const val TIMEOUT_SLACK_MILLIS = 500L

        /**
         * The nearby candidates in the order they are listed, local addresses first, and the public
         * address on its own. The chosen address and the address in use join the nearby group
         * unless they are the public one.
         */
        fun candidates(saved: SavedServer): Pair<List<AddressCandidate>, AddressCandidate?> {
            val public = saved.publicAddress?.let(ServerAddress::normalize)
            val nearby = LinkedHashMap<HttpUrl, AddressSource>()
            saved.localAddresses.mapNotNull(ServerAddress::normalize).forEach { nearby.putIfAbsent(it, AddressSource.Local) }
            saved.chosenAddress?.let(ServerAddress::normalize)?.let { nearby.putIfAbsent(it, saved.chosenSource) }
            saved.addressUrl?.let { nearby.putIfAbsent(it, saved.source) }
            public?.let(nearby::remove)
            val publicCandidate = public?.let { AddressCandidate(it, AddressSource.Public) }
            return nearby.map { (address, source) -> AddressCandidate(address, source) } to publicCandidate
        }
    }
}

/** What a search for the saved server's address ended with. */
enum class FindOutcome {
    /** An address answered with the saved id and is now in use. */
    Found,

    /** No address answered with the saved id. The previous address stays in use. */
    NotFound,

    /** The saved server has no id, so no other address can be verified. */
    Unsupported,
}

/** Reads and writes the saved server record. */
interface SavedServerStore {
    suspend fun savedServer(): SavedServer?

    suspend fun saveServer(server: SavedServer)
}

/**
 * Runs one search at a time and switches the client's address only to a verified one. A search
 * that found nothing is not repeated for a while unless forced, so a server that is down does
 * not hold every request up.
 */
class ServerLocator(
    private val store: SavedServerStore,
    private val resolver: ServerResolver,
    private val onSwitch: suspend (SavedServer, HttpUrl) -> Unit,
    private val clock: () -> Long = System::currentTimeMillis,
    private val missPauseMillis: Long = MISS_PAUSE_MILLIS,
) {
    private val mutex = Mutex()
    private var lastMissAt: Long? = null

    /**
     * Searches for the saved server. failed is the address a request could not reach, and when
     * another search already moved away from it the current address is kept without asking again.
     */
    suspend fun find(failed: HttpUrl? = null, force: Boolean = false): FindOutcome = mutex.withLock {
        val saved = store.savedServer() ?: return@withLock FindOutcome.NotFound
        if (saved.serverId == null) return@withLock FindOutcome.Unsupported
        val current = saved.addressUrl
        if (failed != null && current != null && failed != current) return@withLock FindOutcome.Found
        val missedAt = lastMissAt
        if (!force && missedAt != null && clock() - missedAt < missPauseMillis) return@withLock FindOutcome.NotFound
        val resolution = resolver.resolve(saved)
        if (resolution == null) {
            lastMissAt = clock()
            return@withLock FindOutcome.NotFound
        }
        lastMissAt = null
        val updated = switchTo(saved, resolution)
        // The public address can carry a new root certificate, which is what made the local
        // addresses fail. With it pinned by the switch above, they are tried once more.
        if (!LocalNetworkAccess.isLocal(resolution.address) && updated.rootCertificate != saved.rootCertificate) {
            resolver.resolveNearby(updated, withDiscovery = false)?.let { switchTo(updated, it) }
        }
        FindOutcome.Found
    }

    /**
     * Moves back to a local address while the address in use is not on the local network. Skipped
     * when another search is running. Returns whether the address changed.
     */
    suspend fun returnToLocal(withDiscovery: Boolean): Boolean {
        if (!mutex.tryLock()) return false
        try {
            val saved = store.savedServer() ?: return false
            if (saved.serverId == null) return false
            val current = saved.addressUrl ?: return false
            if (LocalNetworkAccess.isLocal(current)) return false
            val resolution = resolver.resolveNearby(saved, withDiscovery) ?: return false
            lastMissAt = null
            switchTo(saved, resolution)
            return true
        } finally {
            mutex.unlock()
        }
    }

    private suspend fun switchTo(saved: SavedServer, resolution: Resolution): SavedServer {
        val updated = saved.reachedAt(resolution)
        store.saveServer(updated)
        onSwitch(updated, resolution.address)
        return updated
    }

    companion object {
        const val MISS_PAUSE_MILLIS = 30_000L
    }
}
