package com.kinora.tv.core.discovery

import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import okhttp3.HttpUrl
import java.net.InetAddress
import java.net.UnknownHostException

/** Whether the app may reach devices on the local network. */
fun interface LocalNetworkAccess {
    fun isGranted(): Boolean

    companion object {
        /** Access that is always granted, for tests and Android versions without the permission. */
        val Granted = LocalNetworkAccess { true }

        /** The permission Android 17 and later ask for before an app reaches the local network. */
        const val PERMISSION = "android.permission.ACCESS_LOCAL_NETWORK"

        /** The first Android version with the local network permission. */
        const val FIRST_SDK = 37

        /**
         * True when host is on the local network as far as the text shows. That covers private,
         * loopback and link-local IP addresses, single label names and the .local, .lan, .home and
         * .internal suffixes.
         */
        fun isLocalHost(host: String): Boolean {
            val bare = host.removePrefix("[").removeSuffix("]").substringBefore('%').lowercase()
            if (bare.isEmpty()) return false
            if (isIpLiteral(bare)) {
                val address = try {
                    InetAddress.getByName(bare)
                } catch (_: UnknownHostException) {
                    return false
                }
                val bytes = address.address
                val uniqueLocal = bytes.size == IPV6_BYTES && (bytes[0].toInt() and UNIQUE_LOCAL_MASK) == UNIQUE_LOCAL_PREFIX
                return address.isSiteLocalAddress || address.isLoopbackAddress || address.isLinkLocalAddress || uniqueLocal
            }
            return !bare.contains('.') || LOCAL_SUFFIXES.any { bare.endsWith(it) }
        }

        fun isLocal(server: HttpUrl): Boolean = isLocalHost(server.host)

        private fun isIpLiteral(host: String): Boolean = host.contains(':') || host.all { it.isDigit() || it == '.' }

        private val LOCAL_SUFFIXES = listOf(".local", ".lan", ".home", ".internal", ".home.arpa")
        private const val IPV6_BYTES = 16
        private const val UNIQUE_LOCAL_MASK = 0xFE
        private const val UNIQUE_LOCAL_PREFIX = 0xFC
    }
}

/** Reads the local network permission. Android versions before it existed count as granted. */
class AndroidLocalNetworkAccess(context: Context) : LocalNetworkAccess {
    private val appContext = context.applicationContext

    override fun isGranted(): Boolean = Build.VERSION.SDK_INT < LocalNetworkAccess.FIRST_SDK ||
        appContext.checkSelfPermission(LocalNetworkAccess.PERMISSION) == PackageManager.PERMISSION_GRANTED
}
