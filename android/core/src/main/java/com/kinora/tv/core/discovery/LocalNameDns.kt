package com.kinora.tv.core.discovery

import kotlinx.coroutines.flow.firstOrNull
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeoutOrNull
import okhttp3.Dns
import java.net.InetAddress
import java.net.UnknownHostException

/**
 * Resolves .local names through delegate first, and through network service discovery when
 * delegate cannot. A Kinora server announces its .local name in the host key of its _kinora._tcp
 * TXT record, so a name the system resolver does not know is matched against those announcements.
 * A name found that way is kept for keepMillis, so requests in a row do not each wait for
 * discovery. Every other name resolves through delegate alone.
 */
class LocalNameDns(
    private val delegate: Dns,
    private val discovery: ServerDiscovery,
    private val timeoutMillis: Long = DISCOVERY_TIMEOUT_MILLIS,
    private val keepMillis: Long = KEEP_MILLIS,
    private val clock: () -> Long = System::currentTimeMillis,
) : Dns {
    private val found = HashMap<String, Pair<List<InetAddress>, Long>>()

    override fun lookup(hostname: String): List<InetAddress> {
        if (!isLocalName(hostname)) return delegate.lookup(hostname)
        return try {
            delegate.lookup(hostname)
        } catch (missing: UnknownHostException) {
            announced(key(hostname)) ?: throw UnknownHostException(notAnnounced(hostname)).apply { initCause(missing) }
        }
    }

    /** The address of the server announcing name, from the kept answers or a new discovery. One discovery runs at a time. */
    @Synchronized
    private fun announced(name: String): List<InetAddress>? {
        found[name]?.let { (addresses, at) -> if (clock() - at < keepMillis) return addresses }
        val server = runBlocking {
            withTimeoutOrNull(timeoutMillis) { discovery.discover().firstOrNull { it.host == name } }
        } ?: return null
        val addresses = try {
            listOf(InetAddress.getByName(server.root.host))
        } catch (_: UnknownHostException) {
            return null
        }
        found[name] = addresses to clock()
        return addresses
    }

    companion object {
        /** How long discovery looks for an announcement of the name. */
        const val DISCOVERY_TIMEOUT_MILLIS = 5_000L

        /** How long an address found by discovery is used before discovery runs again. */
        const val KEEP_MILLIS = 60_000L

        private const val SUFFIX = ".local"

        /** True for a multicast DNS name such as kinora.local, in any case and with or without the trailing dot. */
        fun isLocalName(host: String): Boolean = key(host).let { it.endsWith(SUFFIX) && it.length > SUFFIX.length }

        /** The name in lowercase without the trailing dot, the form announcements are compared in. */
        fun key(host: String): String = host.trim().lowercase().trimEnd('.')

        /** The error shown when no server on the network announces name. */
        fun notAnnounced(name: String): String = "No Kinora server on this network announces ${key(name)}."
    }
}
