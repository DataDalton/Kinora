package com.kinora.tv.core.realtime

import com.kinora.tv.core.api.ServerProvider
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import okhttp3.OkHttpClient
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

class RealtimeClientTest {
    private val server = MockWebServer().apply { start() }
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val received = LinkedBlockingQueue<String>()
    private val refused = AtomicInteger()

    @Volatile
    private var token = "token-1"

    private val client = RealtimeClient(
        OkHttpClient(),
        ServerProvider { server.url("/") },
        object : RealtimeAuth {
            override fun accessToken() = token

            override suspend fun onTokenRefused() {
                refused.incrementAndGet()
                token = "token-2"
            }
        },
        scope,
        pingIntervalMillis = 100,
        initialBackoffMillis = 50,
        maxBackoffMillis = 200,
    )

    /** A server socket that greets the client, answers ping with pong and records what it hears. */
    private fun serverSocket(greeting: String?, closeWith: Int? = null) = MockResponse.Builder()
        .webSocketUpgrade(
            object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    greeting?.let { webSocket.send(it) }
                    closeWith?.let { webSocket.close(it, "Invalid token") }
                }

                override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                    webSocket.close(code, null)
                }

                override fun onMessage(webSocket: WebSocket, text: String) {
                    received += text
                    if (text == "ping") webSocket.send("pong")
                }
            },
        )
        .build()

    @After
    fun close() {
        client.stop()
        scope.cancel()
        // Gives the server side the moment it needs to answer the close before it shuts down.
        Thread.sleep(300)
        server.close()
    }

    @Test
    fun connectsWithTheTokenDeliversMessagesAndPings() = runBlocking {
        server.enqueue(serverSocket("""{"type":"remote_devices_changed"}"""))
        val message = async(Dispatchers.IO) { withTimeout(5000) { client.messages.first() } }
        Thread.sleep(50)
        client.start()
        assertEquals(JsonPrimitive("remote_devices_changed"), message.await()["type"])
        val request = server.takeRequest()
        assertEquals("/api/v1/ws/stream", request.url.encodedPath)
        assertEquals("token-1", request.url.queryParameter("token"))
        assertEquals("ping", received.poll(5, TimeUnit.SECONDS))
        withTimeout(5000) { client.connected.first { it } }
        assertTrue(client.send(buildJsonObject { put("type", "device_heartbeat") }))
        var heard: String? = received.poll(5, TimeUnit.SECONDS)
        while (heard == "ping") heard = received.poll(5, TimeUnit.SECONDS)
        assertEquals("""{"type":"device_heartbeat"}""", heard)
    }

    @Test
    fun aPolicyCloseRefreshesTheTokenAndReconnects() = runBlocking {
        server.enqueue(serverSocket(null, closeWith = 1008))
        server.enqueue(serverSocket("""{"type":"hello"}"""))
        val greeting = async(Dispatchers.IO) { withTimeout(5000) { client.messages.first() } }
        Thread.sleep(50)
        client.start()
        assertEquals(JsonPrimitive("hello"), greeting.await()["type"])
        assertEquals(1, refused.get())
        assertEquals("token-1", server.takeRequest().url.queryParameter("token"))
        assertEquals("token-2", server.takeRequest().url.queryParameter("token"))
    }

    @Test
    fun sendingWhileClosedReturnsFalse() {
        assertEquals(false, client.send(buildJsonObject { put("type", "device_heartbeat") }))
    }
}
