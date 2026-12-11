package com.kinora.tv.ui.setup

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.kinora.tv.core.api.ApiException
import com.kinora.tv.core.api.ServerAddress
import com.kinora.tv.core.api.UnexpectedResponseException
import com.kinora.tv.core.discovery.AddressSource
import com.kinora.tv.core.discovery.DiscoveredServer
import com.kinora.tv.core.discovery.LocalNameDns
import com.kinora.tv.core.discovery.ServerIdentity
import com.kinora.tv.core.tls.LanHost
import com.kinora.tv.core.tls.LocalInspection
import com.kinora.tv.core.tls.ServerCertificateException
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import okhttp3.HttpUrl
import java.io.IOException
import java.net.UnknownHostException
import javax.net.ssl.SSLHandshakeException

/** A server announced on the local network, as the setup screen lists it, with the fingerprint it announced. */
data class FoundServer(val key: String, val name: String, val address: String, val rootSha256: String? = null)

/**
 * A server at a local address, or at a domain served with Kinora's own certificate, waiting for
 * the user to compare its certificate fingerprint with the one in Kinora's network settings. announced is the fingerprint the server announced on the
 * network when it was picked from the list, null otherwise. confirmedBy is the public address that
 * reported the same root under the system's trust. The local answer named that address, so it is
 * shown for the user to recognise rather than trusted on its own.
 */
data class PendingTrust(
    val server: HttpUrl,
    val inspection: LocalInspection,
    val source: AddressSource,
    val announced: String? = null,
    val confirmedBy: HttpUrl? = null,
) {
    val name: String get() = inspection.identity.name

    /** True when the address is a domain outside the local network whose certificate the system's trust rejected. */
    val isDomain: Boolean get() = !LanHost.isLan(server.host)

    /** True when the server announced the same fingerprint, false for another one, null when it announced none. */
    val matchesAnnouncement: Boolean? get() = announced?.equals(inspection.sha256, ignoreCase = true)
}

data class ServerSetupState(
    val address: String = "",
    val checking: Boolean = false,
    val error: String? = null,
    val connected: Boolean = false,
    val found: List<FoundServer> = emptyList(),
    val searching: Boolean = false,
    val needsLocalNetwork: Boolean = false,
    val pendingTrust: PendingTrust? = null,
)

/** Finds servers on the network, checks an address answers like Kinora, and saves it. */
interface ServerSetupSteps {
    /** Whether the app may reach the local network. Discovery waits for it. */
    fun hasLocalNetworkAccess(): Boolean

    /** Servers announced on the local network while the flow is collected. */
    fun discover(): Flow<DiscoveredServer>

    /** The server's identity, or null for an older server without one. Throws IOException when unreachable. */
    suspend fun identity(server: HttpUrl): ServerIdentity?

    /** The check for an older server without an identity. */
    suspend fun isKinoraServer(server: HttpUrl): Boolean

    /**
     * The identity at a local HTTPS address, or at a domain whose certificate the system's trust
     * rejects, and the root certificate its certificate leads to. Throws
     * ServerCertificateException when the certificate does not lead to the root it reports.
     */
    suspend fun inspectLocal(server: HttpUrl): LocalInspection

    /** The root certificate fingerprint the public address reports for serverId, null when it cannot tell. */
    suspend fun publicRootSha256(publicAddress: HttpUrl, serverId: String): String?

    /** Saves the server. rootCertificate is the root confirmed for a local address. */
    suspend fun save(server: HttpUrl, identity: ServerIdentity?, source: AddressSource, rootCertificate: String? = null)
}

class ServerSetupViewModel(private val steps: ServerSetupSteps, initialAddress: String = "") : ViewModel() {
    private val state = MutableStateFlow(ServerSetupState(address = initialAddress))
    val uiState: StateFlow<ServerSetupState> = state.asStateFlow()

    private var discovery: Job? = null
    private var picked: FoundServer? = null

    fun setAddress(address: String) = state.update { it.copy(address = address, error = null) }

    /**
     * Starts listing servers announced on the network. Runs until stopDiscovery or the view model
     * ends. Without the local network permission it only marks the permission as needed.
     */
    fun startDiscovery() {
        if (!steps.hasLocalNetworkAccess()) {
            state.update { it.copy(needsLocalNetwork = true, searching = false) }
            return
        }
        if (discovery?.isActive == true) return
        state.update { it.copy(searching = true, needsLocalNetwork = false) }
        discovery = viewModelScope.launch {
            try {
                steps.discover().collect { server -> state.update { it.copy(found = merged(it.found, server)) } }
            } finally {
                state.update { it.copy(searching = false) }
            }
        }
    }

    fun stopDiscovery() {
        discovery?.cancel()
        discovery = null
        state.update { it.copy(searching = false) }
    }

    /** Fills the address field with a server found on the network. */
    fun pick(server: FoundServer) {
        picked = server
        state.update { it.copy(address = server.address, error = null) }
    }

    /**
     * Tries the typed address. Text without a scheme is tried with https and then http. Kinora's
     * port 80 only redirects to https, and a request that follows that redirect loses its access
     * token, so an http address that answers through the redirect must not be the one saved. A
     * server with an identity is saved with it, and one that answers 404 for the identity is
     * checked the way older servers are. A local HTTPS address, or a domain whose certificate the
     * system's trust rejects, is saved with its root certificate once the public address confirms
     * it, or waits in pendingTrust for the user to compare the fingerprint. A .local name that no
     * server on the network announces gets its own message.
     */
    fun connect() {
        val typed = state.value.address.trim()
        val server = ServerAddress.normalize(typed)
        if (server == null) {
            state.update { it.copy(error = "Enter an address such as 192.168.1.20 or kinora.example.com.") }
            return
        }
        val announced = picked?.takeIf { it.address == typed }
        val source = if (announced != null) AddressSource.Discovered else AddressSource.Typed
        val candidates = candidates(typed, server)
        state.update { it.copy(checking = true, error = null, pendingTrust = null) }
        viewModelScope.launch {
            var reached = false
            var unknownName = false
            for (candidate in candidates) {
                when (val answer = check(candidate)) {
                    Answer.Unreachable -> continue

                    Answer.UnknownName -> unknownName = true

                    Answer.NotKinora -> reached = true

                    is Answer.Refused -> {
                        state.update { it.copy(checking = false, error = answer.message) }
                        return@launch
                    }

                    is Answer.Kinora -> {
                        steps.save(candidate, answer.identity, source)
                        connected(candidate)
                        return@launch
                    }

                    is Answer.Local -> {
                        decideTrust(PendingTrust(candidate, answer.inspection, source, announced?.rootSha256))
                        return@launch
                    }
                }
            }
            val message = when {
                reached -> "No Kinora server answered at that address. Check the address and port."

                unknownName && LocalNameDns.isLocalName(server.host) ->
                    "${LocalNameDns.notAnnounced(server.host)} Check the name and that the TV is on the same network as the server."

                else -> "The server could not be reached. Check the address and that the TV is on the same network."
            }
            state.update { it.copy(checking = false, error = message) }
        }
    }

    /** Saves the server waiting in pendingTrust with its root certificate, once the user compared the fingerprint. */
    fun trustPending() {
        val pending = state.value.pendingTrust ?: return
        state.update { it.copy(checking = true) }
        viewModelScope.launch { savePinned(pending) }
    }

    /** Drops the server waiting in pendingTrust without saving it. */
    fun cancelPending() = state.update { it.copy(pendingTrust = null, checking = false) }

    /**
     * Asks the public address, read under the system's trust, for its root. A different one there
     * means the local answer came from something else and is refused. The same one is shown as
     * confirmed by that address, because the unverified local answer chose the address, so the user
     * still trusts it by recognising it. Without a public address that answers, the user compares
     * the fingerprint.
     */
    private suspend fun decideTrust(pending: PendingTrust) {
        val identity = pending.inspection.identity
        val public = identity.publicAddress?.let(ServerAddress::normalize)?.takeUnless { LanHost.isLan(it.host) }
        val vouched = public?.let { steps.publicRootSha256(it, identity.serverId) }
        when {
            vouched == null -> state.update { it.copy(checking = false, pendingTrust = pending) }
            vouched.equals(pending.inspection.sha256, ignoreCase = true) ->
                state.update { it.copy(checking = false, pendingTrust = pending.copy(confirmedBy = public)) }
            else -> state.update { it.copy(checking = false, error = intercepted(public)) }
        }
    }

    private suspend fun savePinned(pending: PendingTrust) {
        steps.save(pending.server, pending.inspection.identity, pending.source, pending.inspection.rootCertificate)
        connected(pending.server)
    }

    private fun connected(server: HttpUrl) =
        state.update { it.copy(checking = false, connected = true, pendingTrust = null, address = ServerAddress.display(server)) }

    private sealed interface Answer {
        data object Unreachable : Answer

        data object NotKinora : Answer

        /** The host name could not be resolved. */
        data object UnknownName : Answer

        data class Refused(val message: String) : Answer

        data class Kinora(val identity: ServerIdentity?) : Answer

        data class Local(val inspection: LocalInspection) : Answer
    }

    /**
     * Asks candidate who it is. A local HTTPS address is inspected before anything is trusted for
     * it. Any other address is read under the system's trust, and an HTTPS domain whose
     * certificate the system's trust rejects is then inspected the way a local address is.
     */
    private suspend fun check(candidate: HttpUrl): Answer {
        if (LanHost.isPinned(candidate)) return inspect(candidate)
        val identity = try {
            steps.identity(candidate)
        } catch (_: ApiException) {
            null
        } catch (_: UnexpectedResponseException) {
            null
        } catch (_: SSLHandshakeException) {
            return if (candidate.isHttps) inspect(candidate) else Answer.Unreachable
        } catch (_: UnknownHostException) {
            return Answer.UnknownName
        } catch (_: IOException) {
            return Answer.Unreachable
        }
        if (identity != null) return Answer.Kinora(identity)
        val isKinora = try {
            steps.isKinoraServer(candidate)
        } catch (_: IOException) {
            return Answer.Unreachable
        }
        return if (isKinora) Answer.Kinora(null) else Answer.NotKinora
    }

    private suspend fun inspect(candidate: HttpUrl): Answer = try {
        Answer.Local(steps.inspectLocal(candidate))
    } catch (error: ServerCertificateException) {
        Answer.Refused(error.message ?: LocalInspection.NOT_ITS_OWN)
    } catch (_: ApiException) {
        Answer.NotKinora
    } catch (_: UnexpectedResponseException) {
        Answer.NotKinora
    } catch (_: UnknownHostException) {
        Answer.UnknownName
    } catch (_: IOException) {
        Answer.Unreachable
    }

    companion object {
        /**
         * The addresses to try for what was typed. Text with a scheme is tried as it is. Without
         * one, a local host is tried with https first, since the server serves its local addresses
         * over HTTPS, and other hosts with http first.
         */
        fun candidates(typed: String, server: HttpUrl): List<HttpUrl> {
            if (typed.contains("://")) return listOf(server)
            val secure = server.newBuilder().scheme("https").port(if (server.port == HTTP_PORT) HTTPS_PORT else server.port).build()
            return listOf(secure, server)
        }

        fun intercepted(public: HttpUrl?): String =
            "The certificate at this address is not the one ${public?.let(ServerAddress::display) ?: "the public address"} " +
                "reports, so someone on the network may be intercepting it."

        private const val HTTP_PORT = 80
        private const val HTTPS_PORT = 443

        /** The list with server added, or updated in place when the same server was already listed. */
        fun merged(found: List<FoundServer>, server: DiscoveredServer): List<FoundServer> {
            val address = ServerAddress.display(server.root)
            val entry = FoundServer(server.serverId ?: address, server.name, address, server.rootSha256)
            val index = found.indexOfFirst { it.key == entry.key }
            return if (index < 0) found + entry else found.toMutableList().also { it[index] = entry }
        }
    }
}
