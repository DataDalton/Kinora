package com.kinora.tv.core.discovery

import kotlinx.coroutines.runBlocking
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.Interceptor
import okhttp3.Response
import java.io.IOException

/**
 * Looks for the server at another address when a request to it fails with a network error.
 * HTTP error answers are left alone, since the server was reached. recover runs the address
 * search and returns the address in use afterwards. A GET or HEAD is repeated once at the new
 * address, other methods fail as before so a request the server may have applied is never sent
 * twice. The repeated request goes back through the interceptors added after this one, so the
 * access token interceptor decides afresh whether the new address gets a token.
 */
class FailoverInterceptor(
    private val currentServer: () -> HttpUrl?,
    private val recover: suspend (HttpUrl) -> HttpUrl?,
) : Interceptor {
    override fun intercept(chain: Interceptor.Chain): Response {
        val request = chain.request()
        val server = currentServer()
        if (server == null || !isUnder(server, request.url)) return chain.proceed(request)
        try {
            return chain.proceed(request)
        } catch (error: IOException) {
            if (chain.call().isCanceled() || Thread.currentThread().isInterrupted) throw error
            val next = runBlocking { recover(server) }
            if (next == null || next == server || request.method !in REPEATABLE_METHODS) throw error
            val moved = rebase(request.url, server, next) ?: throw error
            return chain.proceed(request.newBuilder().url(moved).removeHeader(AUTHORIZATION).build())
        }
    }

    companion object {
        private val REPEATABLE_METHODS = setOf("GET", "HEAD")
        private const val AUTHORIZATION = "Authorization"

        /** True when url is at or under the server root. */
        fun isUnder(server: HttpUrl, url: HttpUrl): Boolean = "$url/".startsWith(rootText(server))

        /** url moved from the root from to the root to, keeping the path below the root and the query. */
        fun rebase(url: HttpUrl, from: HttpUrl, to: HttpUrl): HttpUrl? {
            val text = url.toString()
            val root = rootText(from)
            if (!text.startsWith(root)) return null
            return (rootText(to) + text.removePrefix(root)).toHttpUrlOrNull()
        }

        /** The root as text ending in a slash, so a prefix such as /kinora never matches /kinora2. */
        private fun rootText(server: HttpUrl): String = server.toString().let { if (it.endsWith("/")) it else "$it/" }
    }
}
