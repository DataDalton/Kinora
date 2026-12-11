package com.kinora.tv

import com.kinora.tv.core.api.ApiTransport
import com.kinora.tv.core.api.KinoraApi
import com.kinora.tv.core.api.ServerProvider
import com.kinora.tv.core.auth.AccessTokenInterceptor
import com.kinora.tv.core.auth.MemoryTokenStore
import com.kinora.tv.core.auth.SessionManager
import com.kinora.tv.core.model.TokenPair
import com.kinora.tv.core.party.PartyApi
import com.kinora.tv.core.playback.PlaybackApi
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExecutorCoroutineDispatcher
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.setMain
import kotlinx.coroutines.withTimeout
import mockwebserver3.Dispatcher
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import mockwebserver3.RecordedRequest
import okhttp3.OkHttpClient
import org.junit.rules.TestWatcher
import org.junit.runner.Description
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.Executors

/** Runs viewModelScope on a real background thread, so view models can wait on real network calls. */
@OptIn(ExperimentalCoroutinesApi::class)
class MainThreadRule : TestWatcher() {
    private lateinit var dispatcher: ExecutorCoroutineDispatcher

    override fun starting(description: Description) {
        dispatcher = Executors.newSingleThreadExecutor().asCoroutineDispatcher()
        Dispatchers.setMain(dispatcher)
    }

    override fun finished(description: Description) {
        Dispatchers.resetMain()
        dispatcher.close()
    }
}

/**
 * Ids of the rows behind the recorded fixtures. backend/tests/integration/api/test_android_fixtures.py
 * inserts them from a fixed range, so they stay the same on every recording.
 */
object RecordedIds {
    const val BASE = 9_100_000L
    const val MOVIE_NEW = BASE + 40
    const val MOVIE_OLD = BASE + 41
    const val SHOW = BASE + 77
    const val EPISODE_ONE = BASE + 901
    const val EPISODE_TWO = BASE + 902
    const val ANIME_EPISODE = BASE + 3001
    const val ALBUM = BASE + 12
    const val TRACK_ONE = BASE + 501
    const val TRACK_TWO = BASE + 502
}

fun fixture(name: String): String =
    MainThreadRule::class.java.getResourceAsStream("/fixtures/$name.json")!!.bufferedReader().use { it.readText() }

/**
 * A MockWebServer that answers by path from a table of routes, and the app's API client
 * signed in against it. Unknown paths answer 404.
 */
class FakeServer : AutoCloseable {
    private val server = MockWebServer()
    val routes = mutableMapOf<String, () -> MockResponse>()
    val requests = ConcurrentLinkedQueue<RecordedRequest>()

    init {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                requests += request
                val key = "${request.method} ${request.url.encodedPath}"
                return routes[key]?.invoke() ?: MockResponse.Builder().code(404).body("""{"detail":"Not found"}""").build()
            }
        }
        server.start()
    }

    private val transport: ApiTransport by lazy {
        val session = SessionManager(MemoryTokenStore(TokenPair("access", "refresh"))) { error("No refresh expected") }
        runBlocking { session.load() }
        val client = OkHttpClient.Builder().addInterceptor(AccessTokenInterceptor(session)).build()
        ApiTransport(client, ServerProvider { server.url("/") })
    }

    val api: KinoraApi by lazy { KinoraApi(transport) }

    val parties: PartyApi by lazy { PartyApi(transport) }

    val playback: PlaybackApi by lazy { PlaybackApi(transport) }

    fun on(method: String, path: String, code: Int = 200, body: () -> String) {
        routes["$method /api/v1$path"] = { MockResponse.Builder().code(code).body(body()).build() }
    }

    fun onFixture(method: String, path: String, name: String, code: Int = 200) = on(method, path, code) { fixture(name) }

    fun requestsTo(path: String) = requests.filter { it.url.encodedPath == "/api/v1$path" }

    override fun close() = server.close()
}

/** Waits up to a few seconds for the state to match. */
fun <T> StateFlow<T>.await(predicate: (T) -> Boolean): T = runBlocking { withTimeout(5000) { first(predicate) } }
