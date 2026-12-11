package com.kinora.tv.core.discovery

import android.content.Context
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.os.Build
import androidx.annotation.RequiresApi
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import kotlinx.coroutines.flow.emptyFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull
import okhttp3.HttpUrl
import java.net.Inet4Address
import java.net.InetAddress
import java.util.concurrent.Executor
import kotlin.coroutines.resume

/**
 * A Kinora server announced on the local network. serverId is null when the announcement carries
 * no id. rootSha256 is the fingerprint of the root certificate the announcement names, only ever a
 * hint to compare with, since anything on the network can announce anything. host is the .local
 * name the server answers to, in lowercase without the trailing dot, null when none is announced.
 */
data class DiscoveredServer(
    val serverId: String?,
    val name: String,
    val root: HttpUrl,
    val version: String?,
    val rootSha256: String? = null,
    val host: String? = null,
)

/** Finds Kinora servers on the local network. */
fun interface ServerDiscovery {
    /**
     * Servers as they are found. Discovery runs while the flow is collected and stops when the
     * collector is cancelled. A server can be sent more than once when its announcement changes.
     */
    fun discover(): Flow<DiscoveredServer>
}

/** A discovery that never finds anything, for tests and devices without network service discovery. */
object NoServerDiscovery : ServerDiscovery {
    override fun discover(): Flow<DiscoveredServer> = emptyFlow()
}

/** Turns a resolved _kinora._tcp announcement into a server root. */
object KinoraAnnouncement {
    /** The DNS-SD service type, with the trailing dot NsdManager reports it with. */
    const val SERVICE_TYPE = "_kinora._tcp."

    /**
     * The server announced as serviceName at host and port with the TXT record attributes.
     * TXT key tls set to 1 means https. The root path comes from the path key, and an IPv6 host
     * is bracketed in the URL. Default ports are left out. The rootsha256 key is the fingerprint
     * hint and the host key the server's .local name. Null when the host is not usable.
     */
    fun toServer(serviceName: String, host: String, port: Int, attributes: Map<String, String?>): DiscoveredServer? {
        val bareHost = host.substringBefore('%').removePrefix("[").removeSuffix("]")
        if (bareHost.isBlank()) return null
        val builder = HttpUrl.Builder().scheme(if (attributes["tls"] == "1") "https" else "http")
        try {
            builder.host(bareHost)
            if (port in 1..MAX_PORT) builder.port(port)
        } catch (_: IllegalArgumentException) {
            return null
        }
        builder.encodedPath("/")
        attributes["path"].orEmpty().split('/').filter { it.isNotEmpty() }.forEach { builder.addPathSegment(it) }
        val name = attributes["name"]?.takeIf { it.isNotBlank() } ?: serviceName
        val fingerprint = attributes["rootsha256"]?.lowercase()?.takeIf { it.length == SHA256_HEX_LENGTH }
        val localName = attributes["host"]?.let(LocalNameDns::key)?.takeIf { it.isNotEmpty() }
        return DiscoveredServer(attributes["id"]?.takeIf { it.isNotBlank() }, name, builder.build(), attributes["version"], fingerprint, localName)
    }

    private const val MAX_PORT = 65535
    private const val SHA256_HEX_LENGTH = 64
}

/**
 * Discovery through the platform's NsdManager. Each found service is resolved one at a time,
 * since older Android versions refuse a second resolve while one is running.
 */
class NsdServerDiscovery(context: Context, private val localNetwork: LocalNetworkAccess = AndroidLocalNetworkAccess(context)) :
    ServerDiscovery {
    private val manager: NsdManager? = context.applicationContext.getSystemService(NsdManager::class.java)

    /** Ends at once without the local network permission, so the system never shows its own service picker. */
    override fun discover(): Flow<DiscoveredServer> = callbackFlow {
        val nsd = manager?.takeIf { localNetwork.isGranted() } ?: run {
            close()
            return@callbackFlow
        }
        val found = Channel<NsdServiceInfo>(Channel.UNLIMITED)
        val listener = object : NsdManager.DiscoveryListener {
            override fun onServiceFound(serviceInfo: NsdServiceInfo) {
                found.trySend(serviceInfo)
            }

            override fun onStartDiscoveryFailed(serviceType: String?, errorCode: Int) {
                found.close()
                close()
            }

            override fun onServiceLost(serviceInfo: NsdServiceInfo) = Unit

            override fun onDiscoveryStarted(serviceType: String?) = Unit

            override fun onDiscoveryStopped(serviceType: String?) = Unit

            override fun onStopDiscoveryFailed(serviceType: String?, errorCode: Int) = Unit
        }
        launch {
            for (info in found) {
                val resolved = withTimeoutOrNull(RESOLVE_TIMEOUT_MILLIS) { resolve(nsd, info) } ?: continue
                toServer(resolved)?.let { send(it) }
            }
        }
        nsd.discoverServices(KinoraAnnouncement.SERVICE_TYPE, NsdManager.PROTOCOL_DNS_SD, listener)
        awaitClose {
            found.close()
            try {
                nsd.stopServiceDiscovery(listener)
            } catch (_: IllegalArgumentException) {
                // Discovery never started, so there is nothing to stop.
            }
        }
    }

    private suspend fun resolve(nsd: NsdManager, info: NsdServiceInfo): NsdServiceInfo? =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) resolveWithCallback(nsd, info) else resolveOnce(nsd, info)

    @Suppress("DEPRECATION")
    private suspend fun resolveOnce(nsd: NsdManager, info: NsdServiceInfo): NsdServiceInfo? = suspendCancellableCoroutine { continuation ->
        nsd.resolveService(
            info,
            object : NsdManager.ResolveListener {
                override fun onResolveFailed(serviceInfo: NsdServiceInfo?, errorCode: Int) {
                    if (continuation.isActive) continuation.resume(null)
                }

                override fun onServiceResolved(serviceInfo: NsdServiceInfo?) {
                    if (continuation.isActive) continuation.resume(serviceInfo)
                }
            },
        )
    }

    @RequiresApi(Build.VERSION_CODES.UPSIDE_DOWN_CAKE)
    private suspend fun resolveWithCallback(nsd: NsdManager, info: NsdServiceInfo): NsdServiceInfo? =
        suspendCancellableCoroutine { continuation ->
            val callback = object : NsdManager.ServiceInfoCallback {
                override fun onServiceInfoCallbackRegistrationFailed(errorCode: Int) {
                    if (continuation.isActive) continuation.resume(null)
                }

                override fun onServiceUpdated(serviceInfo: NsdServiceInfo) {
                    if (continuation.isActive) continuation.resume(serviceInfo)
                    unregister(nsd, this)
                }

                override fun onServiceLost() = Unit

                override fun onServiceInfoCallbackUnregistered() = Unit
            }
            nsd.registerServiceInfoCallback(info, DirectExecutor, callback)
            continuation.invokeOnCancellation { unregister(nsd, callback) }
        }

    @RequiresApi(Build.VERSION_CODES.UPSIDE_DOWN_CAKE)
    private fun unregister(nsd: NsdManager, callback: NsdManager.ServiceInfoCallback) {
        try {
            nsd.unregisterServiceInfoCallback(callback)
        } catch (_: IllegalArgumentException) {
            // Already unregistered.
        }
    }

    private fun toServer(info: NsdServiceInfo): DiscoveredServer? {
        val host = hostOf(info) ?: return null
        val attributes = info.attributes.orEmpty().mapValues { (_, value) -> value?.decodeToString() }
        return KinoraAnnouncement.toServer(info.serviceName.orEmpty(), host, info.port, attributes)
    }

    /** The resolved host address, preferring IPv4 since a link-local IPv6 address needs a scope a URL cannot carry. */
    private fun hostOf(info: NsdServiceInfo): String? {
        val addresses: List<InetAddress> = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            info.hostAddresses
        } else {
            @Suppress("DEPRECATION")
            listOfNotNull(info.host)
        }
        val chosen = addresses.firstOrNull { it is Inet4Address } ?: addresses.firstOrNull { !it.isLinkLocalAddress } ?: return null
        return chosen.hostAddress
    }

    private object DirectExecutor : Executor {
        override fun execute(command: Runnable) = command.run()
    }

    companion object {
        private const val RESOLVE_TIMEOUT_MILLIS = 5_000L
    }
}
