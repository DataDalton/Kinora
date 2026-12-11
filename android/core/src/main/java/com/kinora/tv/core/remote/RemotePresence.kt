package com.kinora.tv.core.remote

import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.model.RemoteCommand
import com.kinora.tv.core.model.RemoteState
import com.kinora.tv.core.realtime.RealtimeClient
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.serialization.SerializationException
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.put

/** The parts of the realtime socket presence uses. */
interface PresenceTransport {
    val messages: Flow<JsonObject>
    val opened: Flow<Unit>

    fun send(message: JsonObject): Boolean

    fun isOpen(): Boolean
}

/** The realtime client as a presence transport. */
fun RealtimeClient.asPresenceTransport(): PresenceTransport = object : PresenceTransport {
    override val messages: Flow<JsonObject> = this@asPresenceTransport.messages
    override val opened: Flow<Unit> = this@asPresenceTransport.opened

    override fun send(message: JsonObject): Boolean = this@asPresenceTransport.send(message)

    override fun isOpen(): Boolean = connected.value
}

/** How this TV names itself to the account's other devices. deviceId matches the server's pattern. */
data class PresenceIdentity(val deviceId: String, val name: String, val kind: String = KIND_TV) {
    companion object {
        const val KIND_TV = "tv"
        const val MAX_NAME_LENGTH = 80
    }
}

/**
 * A part of the app that can act as the device's player. The source with the highest
 * priority supplies the state and receives the commands.
 */
class PresenceSource(val priority: Int, val state: () -> RemoteState, val onCommand: (RemoteCommand) -> Unit) {
    companion object {
        const val PRIORITY_IDLE = 0
        const val PRIORITY_PLAYER = 10
    }
}

/**
 * Registers this TV as a play-on device over the realtime socket while a source claims it,
 * reports what it plays, and passes commands from the account's other devices to the active
 * source, the same protocol as the web client's RemotePresence. Position changes alone are
 * reported at most every positionReportMillis, other changes at once with at least
 * minReportGapMillis between reports. Every call and callback runs on the scope's thread.
 */
class RemotePresence(
    identity: PresenceIdentity,
    private val transport: PresenceTransport,
    private val scope: CoroutineScope,
    private val now: () -> Long = System::currentTimeMillis,
    private val positionReportMillis: Long = POSITION_REPORT_MILLIS,
    private val minReportGapMillis: Long = MIN_REPORT_GAP_MILLIS,
) {
    val identity: PresenceIdentity = identity.copy(name = identity.name.trim().take(PresenceIdentity.MAX_NAME_LENGTH).ifEmpty { "TV" })
    private val sources = mutableListOf<PresenceSource>()
    private var listeners: List<Job> = emptyList()
    private var heartbeatJob: Job? = null
    private var reportJob: Job? = null
    private var reportDueAt = 0L
    private var lastReportAt = Long.MIN_VALUE / 2
    private var lastReportKey: RemoteState? = null
    private var lastHelloAt = Long.MIN_VALUE / 2
    private var heartbeatMillis = DEFAULT_HEARTBEAT_MILLIS

    var registered: Boolean = false
        private set

    /** Listens to the socket. Messages sent before this are dropped. */
    fun start() {
        stop()
        listeners = listOf(
            scope.launch { transport.messages.collect(::handleMessage) },
            scope.launch {
                transport.opened.collect {
                    registered = false
                    if (sources.isNotEmpty()) sendHello()
                }
            },
        )
        if (sources.isNotEmpty() && transport.isOpen()) sendHello()
    }

    fun stop() {
        listeners.forEach { it.cancel() }
        listeners = emptyList()
        stopTimers()
        registered = false
    }

    /** Registers a source as the device's player. Returns the function that releases it. */
    fun claim(source: PresenceSource): () -> Unit {
        val wasEmpty = sources.isEmpty()
        sources += source
        if (wasEmpty) sendHello() else report(force = true)
        return {
            if (sources.remove(source)) {
                if (sources.isEmpty()) sendGoodbye() else report(force = true)
            }
        }
    }

    /** Called by a source whenever its state changes. */
    fun notifyChanged(source: PresenceSource) {
        if (activeSource() !== source) return
        report(force = false)
    }

    private fun activeSource(): PresenceSource? {
        var best: PresenceSource? = null
        for (source in sources) {
            if (best == null || source.priority >= best.priority) best = source
        }
        return best
    }

    private fun currentState(): RemoteState = activeSource()?.state?.invoke() ?: RemoteState.IDLE

    private fun sendHello() {
        lastHelloAt = now()
        lastReportKey = null
        transport.send(
            buildJsonObject {
                put("type", "device_hello")
                put("deviceId", identity.deviceId)
                put("name", identity.name)
                put("kind", identity.kind)
                put("capabilities", JsonObject(emptyMap()))
            },
        )
    }

    private fun sendGoodbye() {
        stopTimers()
        if (registered) {
            transport.send(
                buildJsonObject {
                    put("type", "device_goodbye")
                    put("deviceId", identity.deviceId)
                },
            )
        }
        registered = false
    }

    private fun stopTimers() {
        heartbeatJob?.cancel()
        reportJob?.cancel()
        heartbeatJob = null
        reportJob = null
    }

    private fun startHeartbeat() {
        heartbeatJob?.cancel()
        heartbeatJob = scope.launch {
            while (isActive) {
                delay(heartbeatMillis)
                transport.send(
                    buildJsonObject {
                        put("type", "device_heartbeat")
                        put("deviceId", identity.deviceId)
                    },
                )
                // A playing item reports its position with every heartbeat at least.
                report(force = false)
            }
        }
    }

    private fun report(force: Boolean) {
        if (!registered) return
        val state = currentState()
        val key = state.copy(position = 0.0)
        val time = now()
        val discrete = force || key != lastReportKey
        val due = lastReportAt + if (discrete) minReportGapMillis else positionReportMillis
        if (!discrete && (!state.playing || state.paused)) return
        if (time >= due) {
            reportJob?.cancel()
            reportJob = null
            sendState(state, key, time)
            return
        }
        // A pending report due later is brought forward for a discrete change.
        if (reportJob != null && reportDueAt > due) {
            reportJob?.cancel()
            reportJob = null
        }
        if (reportJob == null) {
            reportDueAt = due
            reportJob = scope.launch {
                delay(due - time)
                reportJob = null
                report(force = true)
            }
        }
    }

    private fun sendState(state: RemoteState, key: RemoteState, time: Long) {
        val message = buildJsonObject {
            put("type", "device_state")
            put("deviceId", identity.deviceId)
            put("state", KinoraJson.encodeToJsonElement(RemoteState.serializer(), state))
        }
        if (transport.send(message)) {
            lastReportAt = time
            lastReportKey = key
        }
    }

    private fun handleMessage(message: JsonObject) {
        if (message.string("deviceId") != identity.deviceId) return
        when (message.string("type")) {
            "device_registered" -> {
                registered = true
                val seconds = (message["heartbeatSeconds"] as? JsonPrimitive)?.doubleOrNull
                if (seconds != null && seconds > 0) heartbeatMillis = (seconds * 1000).toLong()
                startHeartbeat()
                report(force = true)
            }

            "device_unknown" -> {
                registered = false
                if (sources.isNotEmpty() && now() - lastHelloAt >= HELLO_RETRY_MILLIS) sendHello()
            }

            "remote_command" -> {
                val command = parseCommand(message["command"]) ?: return
                activeSource()?.onCommand?.invoke(command)
            }
        }
    }

    private fun JsonObject.string(key: String): String? = (this[key] as? JsonPrimitive)?.contentOrNull

    companion object {
        const val POSITION_REPORT_MILLIS = 5_000L
        const val MIN_REPORT_GAP_MILLIS = 300L
        const val DEFAULT_HEARTBEAT_MILLIS = 15_000L
        const val HELLO_RETRY_MILLIS = 5_000L

        /** The command of a remote_command message, or null when it is not one this app reads. */
        fun parseCommand(element: JsonElement?): RemoteCommand? {
            if (element !is JsonObject) return null
            return try {
                KinoraJson.decodeFromJsonElement(RemoteCommand.serializer(), element)
            } catch (_: SerializationException) {
                null
            } catch (_: IllegalArgumentException) {
                null
            }
        }
    }
}
