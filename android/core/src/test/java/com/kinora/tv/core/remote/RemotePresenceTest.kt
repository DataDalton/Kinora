package com.kinora.tv.core.remote

import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.model.PlaybackNextItem
import com.kinora.tv.core.model.RemoteCommand
import com.kinora.tv.core.model.RemoteState
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class RemotePresenceTest {
    private val scope = TestScope(UnconfinedTestDispatcher())

    private class FakeTransport : PresenceTransport {
        override val messages = MutableSharedFlow<JsonObject>(extraBufferCapacity = 16)
        override val opened = MutableSharedFlow<Unit>(extraBufferCapacity = 4)
        val sent = mutableListOf<JsonObject>()
        var open = true

        override fun send(message: JsonObject): Boolean {
            if (!open) return false
            sent += message
            return true
        }

        override fun isOpen() = open

        fun types() = sent.map { it["type"]!!.jsonPrimitive.content }
    }

    private val transport = FakeTransport()
    private val presence = RemotePresence(
        PresenceIdentity("tv-1234567890", "  NVIDIA   SHIELD  "),
        transport,
        scope,
        now = { scope.testScheduler.currentTime },
    )

    private fun receive(json: String) {
        transport.messages.tryEmit(KinoraJson.parseToJsonElement(json).jsonObject)
        scope.runCurrent()
    }

    private fun register() = receive("""{"type":"device_registered","deviceId":"tv-1234567890","heartbeatSeconds":15}""")

    private var state = RemoteState(playing = true, mediaType = "movie", mediaId = 3, title = "A film", duration = 100.0, paused = false)
    private val commands = mutableListOf<RemoteCommand>()
    private val player = PresenceSource(PresenceSource.PRIORITY_PLAYER, { state }) { commands += it }

    @Test
    fun claimingSaysHelloAsATvAndRegisteredSendsTheState() {
        presence.start()
        presence.claim(player)
        val hello = transport.sent.single()
        assertEquals("device_hello", hello["type"]!!.jsonPrimitive.content)
        assertEquals("tv", hello["kind"]!!.jsonPrimitive.content)
        assertEquals("NVIDIA   SHIELD", hello["name"]!!.jsonPrimitive.content)
        assertEquals("tv-1234567890", hello["deviceId"]!!.jsonPrimitive.content)
        register()
        assertTrue(presence.registered)
        val report = transport.sent.last()
        assertEquals("device_state", report["type"]!!.jsonPrimitive.content)
        assertEquals("A film", report["state"]!!.jsonObject["title"]!!.jsonPrimitive.content)
    }

    @Test
    fun positionAloneIsReportedEveryFewSecondsAndChangesAtOnce() {
        presence.start()
        presence.claim(player)
        register()
        val reports = { transport.types().count { it == "device_state" } }
        assertEquals(1, reports())
        state = state.copy(position = 1.0)
        scope.advanceTimeBy(1_000)
        presence.notifyChanged(player)
        assertEquals(1, reports())
        scope.advanceTimeBy(RemotePresence.POSITION_REPORT_MILLIS)
        presence.notifyChanged(player)
        assertEquals(2, reports())
        // A pause is a discrete change, sent after the short gap.
        state = state.copy(paused = true)
        presence.notifyChanged(player)
        scope.advanceTimeBy(RemotePresence.MIN_REPORT_GAP_MILLIS + 1)
        assertEquals(3, reports())
        assertEquals("true", transport.sent.last()["state"]!!.jsonObject["paused"]!!.jsonPrimitive.content)
        // Paused, position changes are not sent.
        state = state.copy(position = 50.0)
        scope.advanceTimeBy(RemotePresence.POSITION_REPORT_MILLIS * 2)
        presence.notifyChanged(player)
        assertEquals(3, reports())
    }

    @Test
    fun heartbeatsFollowTheServersInterval() {
        presence.start()
        presence.claim(player)
        receive("""{"type":"device_registered","deviceId":"tv-1234567890","heartbeatSeconds":2}""")
        scope.advanceTimeBy(2_001)
        assertEquals(1, transport.types().count { it == "device_heartbeat" })
        scope.advanceTimeBy(2_000)
        assertEquals(2, transport.types().count { it == "device_heartbeat" })
    }

    @Test
    fun anUnknownDeviceSaysHelloAgainAtMostEveryFewSeconds() {
        presence.start()
        presence.claim(player)
        register()
        scope.advanceTimeBy(RemotePresence.HELLO_RETRY_MILLIS)
        receive("""{"type":"device_unknown","deviceId":"tv-1234567890"}""")
        assertFalse(presence.registered)
        assertEquals(2, transport.types().count { it == "device_hello" })
        receive("""{"type":"device_unknown","deviceId":"tv-1234567890"}""")
        assertEquals(2, transport.types().count { it == "device_hello" })
        // Messages for other devices are ignored.
        receive("""{"type":"device_unknown","deviceId":"tv-other-device"}""")
        assertEquals(2, transport.types().count { it == "device_hello" })
    }

    @Test
    fun aReconnectSaysHelloAgain() {
        presence.start()
        presence.claim(player)
        register()
        transport.opened.tryEmit(Unit)
        scope.runCurrent()
        assertFalse(presence.registered)
        assertEquals(2, transport.types().count { it == "device_hello" })
    }

    @Test
    fun commandsGoToTheHighestPrioritySourceAndTheLastReleaseSaysGoodbye() {
        val idleCommands = mutableListOf<RemoteCommand>()
        val idle = PresenceSource(PresenceSource.PRIORITY_IDLE, { RemoteState.IDLE }) { idleCommands += it }
        presence.start()
        val releaseIdle = presence.claim(idle)
        register()
        val releasePlayer = presence.claim(player)
        receive("""{"type":"remote_command","deviceId":"tv-1234567890","command":{"command":"seek","position":42.0},"fromName":"Phone"}""")
        assertEquals(listOf(RemoteCommand("seek", position = 42.0)), commands)
        assertTrue(idleCommands.isEmpty())
        releasePlayer()
        receive("""{"type":"remote_command","deviceId":"tv-1234567890","command":{"command":"load","mediaType":"movie","mediaId":7}}""")
        assertEquals("load", idleCommands.single().command)
        assertFalse("device_goodbye" in transport.types())
        releaseIdle()
        assertEquals("device_goodbye", transport.types().last())
        assertFalse(presence.registered)
    }

    @Test
    fun malformedCommandsAreDropped() {
        assertNull(RemotePresence.parseCommand(null))
        assertNull(RemotePresence.parseCommand(KinoraJson.parseToJsonElement("""{"position":1}""")))
        assertEquals(RemoteCommand("subtitle"), RemotePresence.parseCommand(KinoraJson.parseToJsonElement("""{"command":"subtitle"}""")))
    }

    /** Controls that record what a command did. */
    private class FakeControls : RemotePlayerControls {
        val calls = mutableListOf<String>()
        override var playingItem: Pair<String, Long>? = "episode" to 5L
        override var nextItem: PlaybackNextItem? = PlaybackNextItem("episode", 6, "Next")
        override var volume = 0.5
        override var muted = false

        override fun play() {
            calls += "play"
        }

        override fun pause() {
            calls += "pause"
        }

        override fun seek(seconds: Double) {
            calls += "seek $seconds"
        }

        override fun stop() {
            calls += "stop"
        }

        override fun playNext(item: PlaybackNextItem) {
            calls += "next ${item.mediaId}"
        }

        override fun setVolume(volume: Double, muted: Boolean) {
            calls += "volume $volume $muted"
        }

        override fun selectAudio(index: Int) {
            calls += "audio $index"
        }

        override fun selectSubtitle(index: Int?) {
            calls += "subtitle $index"
        }

        override fun cancelNext() {
            calls += "cancelNext"
        }

        override fun load(mediaType: String, mediaId: Long, position: Double?) {
            calls += "load $mediaType $mediaId $position"
        }
    }

    @Test
    fun everyCommandReachesThePlayer() {
        val controls = FakeControls()
        listOf(
            RemoteCommand("play"),
            RemoteCommand("pause"),
            RemoteCommand("seek", position = 30.0),
            RemoteCommand("seek"),
            RemoteCommand("next"),
            RemoteCommand("volume", volume = 0.0),
            RemoteCommand("volume", muted = true),
            RemoteCommand("volume", volume = 1.5),
            RemoteCommand("audio", index = 2),
            RemoteCommand("audio"),
            RemoteCommand("subtitle", index = 4),
            RemoteCommand("subtitle"),
            RemoteCommand("cancelNext"),
            RemoteCommand("load", mediaType = "episode", mediaId = 5, position = 12.0),
            RemoteCommand("load", mediaType = "movie", mediaId = 9),
            RemoteCommand("load", mediaType = "movie"),
            RemoteCommand("stop"),
            RemoteCommand("dance"),
        ).forEach { dispatchRemoteCommand(it, controls) }
        assertEquals(
            listOf(
                "play",
                "pause",
                "seek 30.0",
                "next 6",
                "volume 0.0 true",
                "volume 0.5 true",
                "volume 1.0 false",
                "audio 2",
                "subtitle 4",
                "subtitle null",
                "cancelNext",
                "seek 12.0",
                "play",
                "load movie 9 null",
                "pause",
                "stop",
            ),
            controls.calls,
        )
    }

    @Test
    fun nextWithoutANextItemDoesNothing() {
        val controls = FakeControls().apply { nextItem = null }
        dispatchRemoteCommand(RemoteCommand("next"), controls)
        assertTrue(controls.calls.isEmpty())
    }
}
