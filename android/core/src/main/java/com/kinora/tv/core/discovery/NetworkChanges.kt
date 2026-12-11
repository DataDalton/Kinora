package com.kinora.tv.core.discovery

import android.content.Context
import android.net.ConnectivityManager
import android.net.LinkProperties
import android.net.Network

/** Calls back when the device joins a network or its addresses on the network change. */
fun interface NetworkChanges {
    fun register(onChange: () -> Unit)

    companion object {
        /** Never calls back, for tests. */
        val None = NetworkChanges { }
    }
}

/** Follows the default network through ConnectivityManager, which needs ACCESS_NETWORK_STATE. */
class AndroidNetworkChanges(context: Context) : NetworkChanges {
    private val connectivity = context.applicationContext.getSystemService(ConnectivityManager::class.java)

    override fun register(onChange: () -> Unit) {
        val manager = connectivity ?: return
        manager.registerDefaultNetworkCallback(
            object : ConnectivityManager.NetworkCallback() {
                override fun onAvailable(network: Network) = onChange()

                override fun onLinkPropertiesChanged(network: Network, linkProperties: LinkProperties) = onChange()
            },
        )
    }
}
