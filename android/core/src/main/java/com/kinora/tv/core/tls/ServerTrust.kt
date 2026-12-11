package com.kinora.tv.core.tls

import android.annotation.SuppressLint
import okhttp3.Dns
import okhttp3.OkHttpClient
import java.io.ByteArrayInputStream
import java.io.IOException
import java.net.Socket
import java.security.KeyStore
import java.security.MessageDigest
import java.security.cert.CertificateException
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import java.util.concurrent.ConcurrentHashMap
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLEngine
import javax.net.ssl.SSLSocket
import javax.net.ssl.TrustManager
import javax.net.ssl.TrustManagerFactory
import javax.net.ssl.X509ExtendedTrustManager
import javax.net.ssl.X509TrustManager

/** Thrown when a server's own certificate is missing or does not match the certificate it was reached with. */
class ServerCertificateException(message: String) : IOException(message)

/** Reading the root certificate the server publishes, and its fingerprint. */
object RootCertificates {
    private const val GROUP = 4

    /** The certificate in PEM text, or null when the text holds none. */
    fun parse(pem: String?): X509Certificate? {
        if (pem.isNullOrBlank()) return null
        return try {
            CertificateFactory.getInstance("X.509").generateCertificate(ByteArrayInputStream(pem.toByteArray())) as? X509Certificate
        } catch (_: CertificateException) {
            null
        }
    }

    /** The SHA-256 of the certificate's DER bytes in lowercase hex, the form the server reports. */
    fun sha256(certificate: X509Certificate): String =
        MessageDigest.getInstance("SHA-256").digest(certificate.encoded).joinToString("") { "%02x".format(it) }

    /** A fingerprint in groups of four uppercase hex digits, the way the web app shows it. */
    fun groups(sha256: String): List<String> = sha256.uppercase().chunked(GROUP)
}

/**
 * Trusts exactly the chains that lead to root and to no other certificate. The platform's PKIX
 * trust manager, given a key store holding only root, does the validation.
 */
@SuppressLint("CustomX509TrustManager")
class PinnedTrustManager(root: X509Certificate) : X509TrustManager {
    private val delegate: X509TrustManager = run {
        val store = KeyStore.getInstance(KeyStore.getDefaultType()).apply {
            load(null, null)
            setCertificateEntry(ROOT_ALIAS, root)
        }
        val factory = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm())
        factory.init(store)
        factory.trustManagers.filterIsInstance<X509TrustManager>().first()
    }

    override fun checkServerTrusted(chain: Array<out X509Certificate>, authType: String) = delegate.checkServerTrusted(chain, authType)

    override fun checkClientTrusted(chain: Array<out X509Certificate>, authType: String) =
        throw CertificateException("Client certificates are not accepted")

    override fun getAcceptedIssuers(): Array<X509Certificate> = delegate.acceptedIssuers

    private companion object {
        const val ROOT_ALIAS = "kinora-root"
    }
}

/** A chain a server presented during setup, before anything was pinned for it. */
class CapturedChain(val certificates: Array<out X509Certificate>, val authType: String)

/** Keeps the latest chain presented under each name while a server is set up. */
class ChainCapture {
    private val chains = ConcurrentHashMap<String, CapturedChain>()

    fun record(host: String, chain: Array<out X509Certificate>, authType: String) {
        chains[host.lowercase()] = CapturedChain(chain.copyOf(), authType)
    }

    /** The only chain seen, or null when none or several were recorded. */
    fun single(): CapturedChain? = chains.values.singleOrNull()
}

/**
 * The domain names the saved server is reached at, which are trusted under its pinned root when
 * the system's trust rejects their certificate. A domain that points at the local network cannot
 * get a certificate from a public authority, so Caddy serves it with one from Kinora's own CA.
 * Also keeps which of the names last connected under the pinned root rather than the system's trust.
 */
class PinnedDomains {
    @Volatile
    private var names: Set<String> = emptySet()
    private val underRoot: MutableSet<String> = ConcurrentHashMap.newKeySet()

    /** Replaces the names. Returns whether they changed. */
    fun replace(hosts: Collection<String>): Boolean {
        val next = hosts.map(::key).toSet()
        if (next == names) return false
        names = next
        underRoot.retainAll(next)
        return true
    }

    fun contains(host: String): Boolean = key(host) in names

    /** True when the latest connection to host was accepted under the pinned root. */
    fun isUnderRoot(host: String): Boolean = key(host) in underRoot

    internal fun record(host: String, byRoot: Boolean) {
        if (byRoot) underRoot.add(key(host)) else underRoot.remove(key(host))
    }

    private fun key(host: String): String = host.lowercase().trimEnd('.')
}

/**
 * Checks server certificates by the name the connection was made to. A name from
 * [LanHost.nameFor] must chain to the pinned root and to nothing else, and fails while nothing is
 * pinned. Every other name gets the system's trust first. A name in [PinnedDomains] that the
 * system's trust rejects is accepted when its chain leads to the pinned root. With a
 * [ChainCapture], used only while setting up a server, a local name is accepted and its chain
 * recorded so it can be checked against the root the server reports, and so is any other name the
 * system's trust rejects. Validation itself is left to the system's trust manager and to
 * [PinnedTrustManager].
 */
@SuppressLint("CustomX509TrustManager")
class ServerTrustManager(
    private val pinnedRoot: () -> X509Certificate?,
    private val system: X509TrustManager = systemTrustManager(),
    private val capture: ChainCapture? = null,
    private val domains: PinnedDomains? = null,
) : X509ExtendedTrustManager() {
    @Volatile
    private var pinned: Pair<X509Certificate, PinnedTrustManager>? = null

    override fun checkServerTrusted(chain: Array<out X509Certificate>, authType: String, socket: Socket?) {
        val host = (socket as? SSLSocket)?.handshakeSession?.peerHost
        check(chain, authType, host) {
            if (system is X509ExtendedTrustManager) system.checkServerTrusted(chain, authType, socket) else system.checkServerTrusted(chain, authType)
        }
    }

    override fun checkServerTrusted(chain: Array<out X509Certificate>, authType: String, engine: SSLEngine?) {
        val host = engine?.handshakeSession?.peerHost ?: engine?.peerHost
        check(chain, authType, host) {
            if (system is X509ExtendedTrustManager) system.checkServerTrusted(chain, authType, engine) else system.checkServerTrusted(chain, authType)
        }
    }

    override fun checkServerTrusted(chain: Array<out X509Certificate>, authType: String) = system.checkServerTrusted(chain, authType)

    override fun checkClientTrusted(chain: Array<out X509Certificate>, authType: String, socket: Socket?) = refuseClient()

    override fun checkClientTrusted(chain: Array<out X509Certificate>, authType: String, engine: SSLEngine?) = refuseClient()

    override fun checkClientTrusted(chain: Array<out X509Certificate>, authType: String) = refuseClient()

    override fun getAcceptedIssuers(): Array<X509Certificate> = system.acceptedIssuers

    private fun refuseClient(): Nothing = throw CertificateException("Client certificates are not accepted")

    private fun check(chain: Array<out X509Certificate>, authType: String, host: String?, systemCheck: () -> Unit) {
        if (host == null) return systemCheck()
        if (LanHost.isName(host)) return checkLocal(chain, authType, host)
        val pinnable = domains?.takeIf { it.contains(host) }
        if (capture == null && pinnable == null) return systemCheck()
        try {
            systemCheck()
            pinnable?.record(host, byRoot = false)
        } catch (rejected: CertificateException) {
            if (capture != null) {
                capture.record(host, chain, authType)
                return
            }
            val root = pinnedRoot() ?: throw rejected
            try {
                pinnedFor(root).checkServerTrusted(chain, authType)
            } catch (_: CertificateException) {
                throw rejected
            }
            pinnable?.record(host, byRoot = true)
        }
    }

    private fun checkLocal(chain: Array<out X509Certificate>, authType: String, host: String) {
        if (capture != null) {
            capture.record(host, chain, authType)
            return
        }
        val root = pinnedRoot() ?: throw CertificateException("No certificate is pinned for this server's local addresses")
        pinnedFor(root).checkServerTrusted(chain, authType)
    }

    private fun pinnedFor(root: X509Certificate): PinnedTrustManager {
        pinned?.let { (cachedRoot, manager) -> if (cachedRoot == root) return manager }
        return PinnedTrustManager(root).also { pinned = root to it }
    }

    companion object {
        /** The platform's default trust manager, the one a client without custom TLS settings uses. */
        fun systemTrustManager(): X509TrustManager {
            val factory = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm())
            factory.init(null as KeyStore?)
            return factory.trustManagers.filterIsInstance<X509TrustManager>().first()
        }
    }
}

/**
 * Sets the client up for the server's local network addresses. Names from [LanHost.nameFor]
 * resolve to their address and are trusted only under the pinned root, see [ServerTrustManager].
 * Other names resolve through dns, and those in domains may also be trusted under the pinned
 * root. Requests reach local addresses through [LanHostInterceptor], which the caller adds last.
 */
fun OkHttpClient.Builder.serverTls(
    pinnedRoot: () -> X509Certificate?,
    capture: ChainCapture? = null,
    system: X509TrustManager = ServerTrustManager.systemTrustManager(),
    dns: Dns = Dns.SYSTEM,
    domains: PinnedDomains? = null,
): OkHttpClient.Builder {
    val trust = ServerTrustManager(pinnedRoot, system, capture, domains)
    val context = SSLContext.getInstance("TLS").apply { init(null, arrayOf<TrustManager>(trust), null) }
    return sslSocketFactory(context.socketFactory, trust).dns(LanDns(dns))
}
