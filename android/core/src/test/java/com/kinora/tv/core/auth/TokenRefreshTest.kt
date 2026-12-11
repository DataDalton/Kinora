package com.kinora.tv.core.auth

import com.kinora.tv.core.Fixtures
import com.kinora.tv.core.TestServer
import com.kinora.tv.core.api.ApiException
import com.kinora.tv.core.model.TokenPair
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.withTimeout
import mockwebserver3.Dispatcher
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import mockwebserver3.RecordedRequest
import okhttp3.OkHttpClient
import okhttp3.Request
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.io.IOException
import java.util.concurrent.atomic.AtomicInteger

class TokenRefreshTest {
    private val test = TestServer(TokenPair("expired", "refresh-1"))

    @After
    fun close() = test.close()

    private fun refreshed(access: String, refresh: String) =
        """{"access_token":"$access","refresh_token":"$refresh","token_type":"bearer"}"""

    @Test
    fun aRefusedTokenIsRefreshedOnceAndTheRequestRepeated() = runBlocking {
        test.json("""{"detail":"Could not validate credentials"}""", code = 401)
        test.json(refreshed("access-2", "refresh-2"))
        test.fixture("profiles_active")
        val active = test.api.activeProfile()
        assertEquals("watch-viewer", active.name)
        val first = test.server.takeRequest()
        assertEquals("Bearer expired", first.headers["Authorization"])
        val refresh = test.server.takeRequest()
        assertEquals("/api/v1/auth/refresh", refresh.url.encodedPath)
        assertEquals("""{"refresh_token":"refresh-1"}""", refresh.body!!.utf8())
        assertNull(refresh.headers["Authorization"])
        assertEquals("Bearer access-2", test.server.takeRequest().headers["Authorization"])
        assertEquals(TokenPair("access-2", "refresh-2"), test.store.read())
    }

    @Test
    fun parallelRequestsShareOneRefresh() = runBlocking {
        val refreshes = AtomicInteger()
        test.server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse = when {
                request.url.encodedPath == "/api/v1/auth/refresh" -> {
                    refreshes.incrementAndGet()
                    Thread.sleep(200)
                    MockResponse.Builder().body(refreshed("fresh", "refresh-2")).build()
                }

                request.headers["Authorization"] == "Bearer fresh" ->
                    MockResponse.Builder().body(Fixtures.read("profiles_active")).build()

                else -> MockResponse.Builder().code(401).body("""{"detail":"expired"}""").build()
            }
        }
        val results = (1..6).map { async(Dispatchers.IO) { test.api.activeProfile() } }.awaitAll()
        assertEquals(6, results.size)
        assertEquals(1, refreshes.get())
    }

    @Test
    fun aRefusedRefreshSignsOutAndClearsTheTokens() = runBlocking {
        val signedOut = async(Dispatchers.IO) { withTimeout(5000) { test.session.signedOut.first() } }
        Thread.sleep(50)
        test.json("""{"detail":"Could not validate credentials"}""", code = 401)
        test.fixture("auth_refresh_refused", code = 401)
        try {
            test.api.home()
            fail("The request must fail once the refresh is refused")
        } catch (error: ApiException) {
            assertEquals(401, error.status)
        }
        signedOut.await()
        assertNull(test.session.tokens.value)
        assertNull(test.store.read())
    }

    @Test
    fun aRefreshThatCannotReachTheServerKeepsTheTokens() = runTest {
        val session = SessionManager(MemoryTokenStore(TokenPair("a", "r"))) { throw IOException("offline") }
        session.load()
        assertNull(session.refresh("a"))
        assertEquals(TokenPair("a", "r"), session.tokens.value)
    }

    @Test
    fun aTokenAlreadyReplacedIsNotRefreshedAgain() = runTest {
        var calls = 0
        val session = SessionManager(MemoryTokenStore(TokenPair("new", "r"))) {
            calls++
            TokenPair("newer", "r2")
        }
        session.load()
        assertEquals("new", session.refresh("old"))
        assertEquals(0, calls)
        assertEquals("newer", session.refresh("new"))
        assertEquals(1, calls)
    }

    @Test
    fun logoutSendsTheRefreshTokenAndIgnoresFailures() = runBlocking {
        test.server.enqueue(MockResponse.Builder().code(204).build())
        test.authApi.logout("access-1", "refresh-1")
        val request = test.server.takeRequest()
        assertEquals("/api/v1/auth/logout", request.url.encodedPath)
        assertEquals("Bearer access-1", request.headers["Authorization"])
        assertTrue(request.body!!.utf8().contains("refresh-1"))
        test.server.close()
        test.authApi.logout(null, "refresh-1")
    }

    @Test
    fun kinoraServersAreRecognisedByTheirRegistrationStatus() = runBlocking {
        test.fixture("registration_status")
        test.json("<html></html>")
        test.json("{}", code = 404)
        assertTrue(test.authApi.isKinoraServer(test.root))
        assertEquals(false, test.authApi.isKinoraServer(test.root))
        assertEquals(false, test.authApi.isKinoraServer(test.root))
    }

    @Test
    fun theAccessTokenGoesOnlyToTheKinoraServer() {
        val other = MockWebServer().apply { start() }
        try {
            val client = OkHttpClient.Builder()
                .addInterceptor(AccessTokenInterceptor(test.session) { url -> AccessTokenInterceptor.sameOrigin(test.root, url) })
                .build()
            test.json("{}")
            other.enqueue(MockResponse.Builder().body("{}").build())
            client.newCall(Request.Builder().url(test.server.url("/stream/a/file")).build()).execute().close()
            client.newCall(Request.Builder().url(other.url("/image.jpg")).build()).execute().close()
            assertEquals("Bearer expired", test.server.takeRequest().headers["Authorization"])
            assertNull(other.takeRequest().headers["Authorization"])
            assertFalse(AccessTokenInterceptor.sameOrigin(null, test.root))
        } finally {
            other.close()
        }
    }
}
