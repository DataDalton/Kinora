package com.kinora.tv.core.auth

import kotlinx.coroutines.runBlocking
import okhttp3.Authenticator
import okhttp3.HttpUrl
import okhttp3.Interceptor
import okhttp3.Request
import okhttp3.Response
import okhttp3.Route

private const val AUTHORIZATION = "Authorization"
private const val BEARER_PREFIX = "Bearer "

/**
 * Adds the current access token to every request for the Kinora server that does not carry
 * one already. isServer tells whether a URL belongs to the server, so a link to another host
 * never receives the token.
 */
class AccessTokenInterceptor(private val session: SessionManager, private val isServer: (HttpUrl) -> Boolean = { true }) : Interceptor {
    override fun intercept(chain: Interceptor.Chain): Response {
        val request = chain.request()
        val token = session.accessToken()
        if (token == null || request.header(AUTHORIZATION) != null || !isServer(request.url)) return chain.proceed(request)
        return chain.proceed(request.newBuilder().header(AUTHORIZATION, BEARER_PREFIX + token).build())
    }

    companion object {
        private const val STREAM_SEGMENT = "stream"

        /** True when url has the scheme, host and port of server. */
        fun sameOrigin(server: HttpUrl?, url: HttpUrl): Boolean =
            server != null && server.scheme == url.scheme && server.host.equals(url.host, ignoreCase = true) && server.port == url.port

        /**
         * True when url is an API request for server that needs the access token. Stream links
         * under the server root's stream path carry their own short-lived token, so the access
         * token never travels with playback, subtitle, font or frame requests.
         */
        fun carriesToken(server: HttpUrl?, url: HttpUrl): Boolean {
            if (server == null || !sameOrigin(server, url)) return false
            val root = server.pathSegments.filter { it.isNotEmpty() }
            val path = url.pathSegments
            val underStream = path.size > root.size && path.subList(0, root.size) == root && path[root.size] == STREAM_SEGMENT
            return !underStream
        }
    }
}

/** Sets the User-Agent the server shows in the signed-in devices list. */
class UserAgentInterceptor(private val userAgent: String) : Interceptor {
    override fun intercept(chain: Interceptor.Chain): Response =
        chain.proceed(chain.request().newBuilder().header("User-Agent", userAgent).build())
}

/**
 * Answers a 401 by refreshing the token pair once and repeating the request with the new
 * access token. A request that already failed after a refresh is not tried again.
 */
class RefreshingAuthenticator(private val session: SessionManager) : Authenticator {
    override fun authenticate(route: Route?, response: Response): Request? {
        val sent = response.request.header(AUTHORIZATION)?.removePrefix(BEARER_PREFIX) ?: return null
        if (priorResponses(response) >= 1) return null
        val fresh = runBlocking { session.refresh(sent) } ?: return null
        return response.request.newBuilder().header(AUTHORIZATION, BEARER_PREFIX + fresh).build()
    }

    private fun priorResponses(response: Response): Int {
        var count = 0
        var prior = response.priorResponse
        while (prior != null) {
            count++
            prior = prior.priorResponse
        }
        return count
    }
}
