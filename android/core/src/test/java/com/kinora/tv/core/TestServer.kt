package com.kinora.tv.core

import com.kinora.tv.core.api.ApiTransport
import com.kinora.tv.core.api.KinoraApi
import com.kinora.tv.core.api.ServerProvider
import com.kinora.tv.core.auth.AccessTokenInterceptor
import com.kinora.tv.core.auth.AuthApi
import com.kinora.tv.core.auth.MemoryTokenStore
import com.kinora.tv.core.auth.RefreshingAuthenticator
import com.kinora.tv.core.auth.SessionManager
import com.kinora.tv.core.model.TokenPair
import kotlinx.coroutines.runBlocking
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import okhttp3.HttpUrl
import okhttp3.OkHttpClient

/** A MockWebServer with the app's real clients pointed at it. */
class TestServer(tokens: TokenPair? = TokenPair("access-1", "refresh-1")) : AutoCloseable {
    val server = MockWebServer().apply { start() }
    val root: HttpUrl = server.url("/")
    private val provider = ServerProvider { root }
    val plainClient = OkHttpClient()
    val authApi = AuthApi(ApiTransport(plainClient, provider))
    val store = MemoryTokenStore(tokens)
    val session = SessionManager(store, authApi).also { runBlocking { it.load() } }
    val signedInClient: OkHttpClient = plainClient.newBuilder()
        .addInterceptor(AccessTokenInterceptor(session))
        .authenticator(RefreshingAuthenticator(session))
        .build()
    val api = KinoraApi(ApiTransport(signedInClient, provider))

    fun json(body: String, code: Int = 200, headers: Map<String, String> = emptyMap()) {
        val builder = MockResponse.Builder().code(code).body(body).addHeader("Content-Type", "application/json")
        headers.forEach { (name, value) -> builder.addHeader(name, value) }
        server.enqueue(builder.build())
    }

    fun fixture(name: String, code: Int = 200) = json(Fixtures.read(name), code)

    override fun close() {
        server.close()
    }
}
