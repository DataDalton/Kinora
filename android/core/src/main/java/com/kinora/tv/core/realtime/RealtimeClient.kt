package com.kinora.tv.core.realtime

import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.api.ServerAddress
import com.kinora.tv.core.api.ServerProvider
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener

/** The access token for the socket and the refresh to run when the server refuses it. */
interface RealtimeAuth {
    fun accessToken(): String?

    /** Refreshes the token pair after the socket was refused with a policy close. */
    suspend fun onTokenRefused()
}

/**
 * The realtime WebSocket at /api/v1/ws/stream, the same one the web client opens. Reconnects
 * with doubling waits up to maxBackoffMillis, sends a ping text every pingIntervalMillis, and
 * hands every JSON object message to [messages]. [opened] fires on every open, including after
 * a reconnect, so device presence can say hello again.
 */
class RealtimeClient(
    private val client: OkHttpClient,
    private val serverProvider: ServerProvider,
    private val auth: RealtimeAuth,
    private val scope: CoroutineScope,
    private val pingIntervalMillis: Long = PING_INTERVAL_MILLIS,
    private val initialBackoffMillis: Long = INITIAL_BACKOFF_MILLIS,
    private val maxBackoffMillis: Long = MAX_BACKOFF_MILLIS,
) {
    private val messageEvents = MutableSharedFlow<JsonObject>(extraBufferCapacity = MESSAGE_BUFFER)
    private val openEvents = MutableSharedFlow<Unit>(extraBufferCapacity = 1)
    private val connectedState = MutableStateFlow(false)

    @Volatile
    private var socket: WebSocket? = null
    private var runner: Job? = null

    val messages: SharedFlow<JsonObject> = messageEvents.asSharedFlow()
    val opened: SharedFlow<Unit> = openEvents.asSharedFlow()
    val connected: StateFlow<Boolean> = connectedState.asStateFlow()

    /** Opens the socket and keeps it open until [stop]. Calling it while running does nothing. */
    fun start() {
        if (runner?.isActive == true) return
        runner = scope.launch { runLoop() }
    }

    fun stop() {
        runner?.cancel()
        runner = null
        socket?.close(NORMAL_CLOSE, null)
        socket = null
        connectedState.value = false
    }

    /** Sends a JSON message. False while the socket is not open. */
    fun send(message: JsonObject): Boolean {
        val open = socket ?: return false
        if (!connectedState.value) return false
        return open.send(KinoraJson.encodeToString(JsonObject.serializer(), message))
    }

    private suspend fun runLoop() {
        var attempts = 0
        while (scope.isActive) {
            val token = auth.accessToken()
            val server = serverProvider.server()
            if (token == null || server == null) {
                delay(backoff(attempts++))
                continue
            }
            val url = ServerAddress.endpoint(server, "ws", "stream").addQueryParameter("token", token).build()
            val closed = CompletableDeferred<Int?>()
            val listener = Listener(closed) { attempts = 0 }
            val opened = client.newWebSocket(Request.Builder().url(url).build(), listener)
            socket = opened
            val pinger = scope.launch {
                while (isActive) {
                    delay(pingIntervalMillis)
                    if (connectedState.value) opened.send(PING)
                }
            }
            val closeCode = try {
                closed.await()
            } finally {
                pinger.cancel()
                connectedState.value = false
                if (socket === opened) socket = null
            }
            if (closeCode == POLICY_CLOSE) auth.onTokenRefused()
            delay(backoff(attempts++))
        }
    }

    private fun backoff(attempt: Int): Long {
        val shift = attempt.coerceAtMost(MAX_SHIFT)
        return (initialBackoffMillis shl shift).coerceAtMost(maxBackoffMillis)
    }

    private inner class Listener(private val closed: CompletableDeferred<Int?>, private val onOpened: () -> Unit) : WebSocketListener() {
        override fun onOpen(webSocket: WebSocket, response: Response) {
            connectedState.value = true
            onOpened()
            openEvents.tryEmit(Unit)
        }

        override fun onMessage(webSocket: WebSocket, text: String) {
            if (text == PONG) return
            val message = try {
                KinoraJson.parseToJsonElement(text) as? JsonObject
            } catch (_: IllegalArgumentException) {
                null
            } ?: return
            messageEvents.tryEmit(message)
        }

        override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
            webSocket.close(NORMAL_CLOSE, null)
            closed.complete(code)
        }

        override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
            closed.complete(code)
        }

        override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
            closed.complete(null)
        }
    }

    companion object {
        const val PING_INTERVAL_MILLIS = 25_000L
        const val INITIAL_BACKOFF_MILLIS = 1_000L
        const val MAX_BACKOFF_MILLIS = 30_000L
        const val NORMAL_CLOSE = 1000
        const val POLICY_CLOSE = 1008
        private const val MAX_SHIFT = 16
        private const val MESSAGE_BUFFER = 64
        private const val PING = "ping"
        private const val PONG = "pong"
    }
}
