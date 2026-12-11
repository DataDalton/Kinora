package com.kinora.tv.core.tls

import com.kinora.tv.core.discovery.LocalNetworkAccess
import okhttp3.HttpUrl
import java.net.Inet4Address
import java.net.InetAddress

/**
 * Names for the server's local network addresses in TLS.
 *
 * A TLS client never names an IP address as the server it wants, and behind Docker's port
 * publishing Caddy cannot see which host address a connection was made to. The app therefore
 * connects to a local address under a name that spells the address out, 192-168-1-20 under
 * [SUFFIX] for 192.168.1.20 and the eight four digit groups of an IPv6 address joined by dashes.
 * Caddy issues a certificate for that name from its internal CA once the server confirms the
 * address is its own, and the app checks the certificate holds the name. The spelling matches
 * app.core.lan_tls on the server.
 */
object LanHost {
    const val SUFFIX = ".lan.kinora.internal"

    private const val IPV4_PARTS = 4
    private const val IPV6_PARTS = 8
    private const val IPV6_PART_DIGITS = 4
    private const val HEX = 16
    private const val BYTE_MASK = 0xFF
    private const val MAX_OCTET = 255

    /** True for a host the app reaches on the local network under a name from [nameFor]. */
    fun isLan(host: String): Boolean = !isName(host) && LocalNetworkAccess.isLocalHost(host)

    /** True for an HTTPS server root on the local network, which the app reaches under a pinned certificate. */
    fun isPinned(url: HttpUrl): Boolean = url.isHttps && isLan(url.host)

    /** True when host is a name from [nameFor]. */
    fun isName(host: String): Boolean = host.lowercase().trimEnd('.').endsWith(SUFFIX)

    /** The name for an address, such as 192-168-1-20.lan.kinora.internal. */
    fun nameFor(address: InetAddress): String {
        val bytes = address.address
        val label = if (address is Inet4Address) {
            bytes.joinToString("-") { (it.toInt() and BYTE_MASK).toString() }
        } else {
            (bytes.indices step 2).joinToString("-") { index ->
                val group = ((bytes[index].toInt() and BYTE_MASK) shl Byte.SIZE_BITS) or (bytes[index + 1].toInt() and BYTE_MASK)
                group.toString(HEX).padStart(IPV6_PART_DIGITS, '0')
            }
        }
        return label + SUFFIX
    }

    /** The address a name from [nameFor] stands for, or null when name is not spelled exactly that way. */
    fun addressOf(name: String): InetAddress? {
        val text = name.lowercase().trimEnd('.')
        if (!text.endsWith(SUFFIX)) return null
        val label = text.removeSuffix(SUFFIX)
        if (label.isEmpty() || label.contains('.')) return null
        val parts = label.split('-')
        val bytes = when (parts.size) {
            IPV4_PARTS -> parts.map { part ->
                val octet = part.toIntOrNull()?.takeIf { it in 0..MAX_OCTET && it.toString() == part } ?: return null
                octet.toByte()
            }

            IPV6_PARTS -> parts.flatMap { part ->
                if (part.length != IPV6_PART_DIGITS) return null
                val group = part.toIntOrNull(HEX) ?: return null
                listOf((group shr Byte.SIZE_BITS).toByte(), (group and BYTE_MASK).toByte())
            }

            else -> return null
        }
        return InetAddress.getByAddress(text, bytes.toByteArray())
    }
}
