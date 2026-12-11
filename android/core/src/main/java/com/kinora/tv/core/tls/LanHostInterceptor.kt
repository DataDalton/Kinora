package com.kinora.tv.core.tls

import okhttp3.Dns
import okhttp3.HttpUrl
import okhttp3.Interceptor
import okhttp3.Response
import java.net.InetAddress

/**
 * Sends an HTTPS request for a local network host to the name [LanHost.nameFor] gives its
 * address, so the TLS handshake names it and the certificate is checked against it. The Host
 * header keeps the address as written, so the server builds links with it, and the response
 * carries the request as it was made. Add it after every other interceptor, since those compare
 * URLs with the server address.
 */
class LanHostInterceptor(private val dns: Dns = Dns.SYSTEM) : Interceptor {
    override fun intercept(chain: Interceptor.Chain): Response {
        val request = chain.request()
        val url = request.url
        if (!LanHost.isPinned(url)) return chain.proceed(request)
        val address = addressOf(url.host)
        val routed = request.newBuilder()
            .url(url.newBuilder().host(LanHost.nameFor(address)).build())
            .header(HOST, request.header(HOST) ?: hostHeader(url))
            .build()
        return chain.proceed(routed).newBuilder().request(request).build()
    }

    /** The address an IP literal spells, or the first address a host name resolves to. */
    private fun addressOf(host: String): InetAddress {
        val bare = host.removePrefix("[").removeSuffix("]")
        val literal = bare.contains(':') || bare.all { it.isDigit() || it == '.' }
        return if (literal) InetAddress.getByName(bare) else dns.lookup(bare).first()
    }

    companion object {
        private const val HOST = "Host"

        /** The Host header for url, with an IPv6 address in brackets and the scheme's default port left out. */
        fun hostHeader(url: HttpUrl): String {
            val host = if (url.host.contains(':')) "[${url.host}]" else url.host
            return if (url.port == HttpUrl.defaultPort(url.scheme)) host else "$host:${url.port}"
        }
    }
}

/** Resolves names from [LanHost.nameFor] to the address they spell, and every other name as delegate does. */
class LanDns(private val delegate: Dns = Dns.SYSTEM) : Dns {
    override fun lookup(hostname: String): List<InetAddress> = LanHost.addressOf(hostname)?.let(::listOf) ?: delegate.lookup(hostname)
}
