package com.kinora.tv.core.party

import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.model.PartyClosing
import com.kinora.tv.core.model.PartyInfo
import com.kinora.tv.core.model.PartyMe
import com.kinora.tv.core.model.PartyReaction
import com.kinora.tv.core.model.PartySnapshot
import com.kinora.tv.core.model.PartyState
import com.kinora.tv.core.remote.PresenceTransport
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.double
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class PartyRoomTest {
    private val scope = TestScope(UnconfinedTestDispatcher())

    /** Local clock in milliseconds, the same as the server's so offsets stay zero unless a test moves them. */
    private fun nowMillis(): Long = START_MILLIS + scope.testScheduler.currentTime

    private class FakeTransport : PresenceTransport {
        override val messages = MutableSharedFlow<JsonObject>(extraBufferCapacity = 16)
        override val opened = MutableSharedFlow<Unit>(extraBufferCapacity = 4)
        val sent = mutableListOf<JsonObject>()

        override fun send(message: JsonObject): Boolean {
            sent += message
            return true
        }

        override fun isOpen() = true

        fun ofType(type: String) = sent.filter { it["type"]!!.jsonPrimitive.content == type }
    }

    private class FakePlayer : PartyPlayer {
        override var ready = true
        override var steady = true
        override var position = 0.0
        override var paused = true
        override var duration: Double? = null
        private var playbackRate = 1.0
        override val rate: Double get() = playbackRate
        val seeks = mutableListOf<Double>()

        override fun play() {
            paused = false
        }

        override fun pause() {
            paused = true
        }

        override fun seekTo(seconds: Double) {
            seeks += seconds
            position = seconds
        }

        override fun setRate(rate: Double) {
            playbackRate = rate
        }
    }

    private val transport = FakeTransport()
    private val player = FakePlayer()
    private val serverNow = START_MILLIS / 1000.0

    private fun room(me: PartyMe = PartyMe(memberId = MEMBER, canControl = true), state: PartyState = PartyState(at = serverNow)) =
        PartyRoom(
            PartySnapshot(
                party = PartyInfo(PARTY, title = "Wtst Show One S1E1", mediaType = "episode", mediaId = 901, hostName = "host"),
                me = me,
                state = state,
                serverTime = serverNow,
            ),
            transport,
            scope,
            now = ::nowMillis,
        )

    /** Moves the clock on and runs what is due at the new time too. */
    private fun advance(millis: Long) {
        scope.advanceTimeBy(millis)
        scope.runCurrent()
    }

    private fun receive(json: String) {
        transport.messages.tryEmit(KinoraJson.parseToJsonElement(json).jsonObject)
        scope.runCurrent()
    }

    private fun sync(paused: Boolean, position: Double, seq: Long, rate: Double = 1.0, by: Long = HOST) {
        val at = nowMillis() / 1000.0
        receive(
            """{"type":"party_sync","partyId":$PARTY,"state":{"paused":$paused,"position":$position,"rate":$rate,"at":$at,"seq":$seq,"by":$by},
            "serverTime":$at,"reason":"play","by":"host"}""",
        )
    }

    private var started: PartyRoom? = null

    @After
    fun stop() {
        started?.stop()
    }

    private fun startedRoom(me: PartyMe = PartyMe(memberId = MEMBER, canControl = true)): PartyRoom = room(me).also {
        started = it
        it.attach(player)
        it.start()
    }

    @Test
    fun greetsAndMeasuresTheClockWhenStarted() {
        startedRoom()
        assertEquals(1, transport.ofType("party_hello").size)
        assertEquals(PARTY, transport.ofType("party_hello").single()["partyId"]!!.jsonPrimitive.content.toLong())
        advance(2_000)
        assertEquals(5, transport.ofType("party_clock").size)
        advance(PartyRoom.PRESENCE_PING_MILLIS)
        assertTrue(transport.ofType("party_ping").isNotEmpty())
    }

    @Test
    fun followsTheHostsPlayPauseAndSeek() {
        startedRoom()
        sync(paused = false, position = 60.0, seq = 1)
        assertFalse(player.paused)
        assertEquals(listOf(60.0), player.seeks)
        sync(paused = true, position = 61.0, seq = 2)
        assertTrue(player.paused)
        assertEquals(listOf(60.0, 61.0), player.seeks)
        // A paused player within the paused tolerance stays where it is.
        player.position = 61.2
        sync(paused = true, position = 61.0, seq = 3)
        assertEquals(2, player.seeks.size)
        sync(paused = true, position = 300.0, seq = 4)
        assertEquals(300.0, player.seeks.last(), 0.0)
    }

    @Test
    fun driftIsClosedByRateChangesWithinFivePercent() {
        startedRoom()
        sync(paused = false, position = 100.0, seq = 1)
        assertEquals(1, player.seeks.size)
        // At the next tick the party is at 100.5 and the player half a second ahead of it.
        player.position = 101.0
        advance(PartyRoom.SYNC_TICK_MILLIS)
        assertEquals(1.0 - PartySync.MAX_RATE_ADJUSTMENT, player.rate, 1e-9)
        // Behind by a quarter second, it speeds up by no more than the same share.
        player.position = 100.75
        advance(PartyRoom.SYNC_TICK_MILLIS)
        assertEquals(1.0 + PartySync.MAX_RATE_ADJUSTMENT, player.rate, 1e-9)
        // Back in step, the party rate returns, and no seek was needed.
        player.position = 101.5
        advance(PartyRoom.SYNC_TICK_MILLIS)
        assertEquals(1.0, player.rate, 0.0)
        assertEquals(1, player.seeks.size)
    }

    @Test
    fun followsTheHostsRate() {
        startedRoom()
        sync(paused = false, position = 10.0, seq = 1, rate = 1.25)
        assertEquals(1.25, player.rate, 1e-9)
    }

    @Test
    fun anOlderChangeIsDropped() {
        startedRoom()
        sync(paused = false, position = 10.0, seq = 5)
        sync(paused = true, position = 500.0, seq = 4)
        assertFalse(player.paused)
        assertEquals(5L, started!!.view.value.state.seq)
    }

    @Test
    fun theViewersOwnPlaySeekAndPauseGoToTheParty() {
        val room = startedRoom()
        player.paused = false
        player.position = 42.0
        room.userAction(PartyRoom.REASON_PLAY)
        val sent = transport.ofType("party_state").single()
        assertEquals("play", sent["reason"]!!.jsonPrimitive.content)
        assertEquals(42.0, sent["position"]!!.jsonPrimitive.double, 0.0)
        assertEquals("false", sent["paused"]!!.jsonPrimitive.content)
        // The change is followed at once, and the server's echo of it does not move the player.
        assertEquals(42.0, room.view.value.state.position, 0.0)
        player.position = 42.4
        sync(paused = false, position = 42.0, seq = 1, by = MEMBER)
        assertTrue(player.seeks.isEmpty())
    }

    @Test
    fun aViewerWhoMayNotSteerIsPutBack() {
        val room = startedRoom(PartyMe(memberId = MEMBER, canControl = false))
        sync(paused = true, position = 20.0, seq = 1)
        player.paused = false
        player.position = 90.0
        room.userAction(PartyRoom.REASON_SEEK)
        assertTrue(transport.ofType("party_state").isEmpty())
        assertTrue(player.paused)
        assertEquals(20.0, player.position, 0.0)
        assertEquals(PartyRoom.HOST_KEEPS_CONTROLS, room.view.value.notice)
        advance(PartyRoom.NOTICE_MILLIS + 1)
        assertNull(room.view.value.notice)
    }

    @Test
    fun aRefusalPutsThePlayerBack() {
        val room = startedRoom()
        sync(paused = false, position = 30.0, seq = 1)
        player.position = 80.0
        receive("""{"type":"party_refused","partyId":$PARTY,"reason":"Slow down a little."}""")
        assertEquals(30.0, player.position, 0.0)
        assertEquals("Slow down a little.", room.view.value.notice)
    }

    @Test
    fun theHostSendsHeartbeatsAndOnlyFollowsBigJumps() {
        startedRoom(PartyMe(memberId = HOST, kind = "host", canControl = true, isHost = true))
        player.paused = false
        player.position = 12.0
        advance(PartyRoom.HOST_HEARTBEAT_MILLIS)
        val beat = transport.ofType("party_state").last()
        assertEquals("heartbeat", beat["reason"]!!.jsonPrimitive.content)
        // A member's small change does not make the host's player change its rate.
        player.position = 15.0
        sync(paused = false, position = 15.3, seq = 1, by = MEMBER)
        advance(PartyRoom.SYNC_TICK_MILLIS)
        assertEquals(1.0, player.rate, 0.0)
        sync(paused = false, position = 120.0, seq = 2, by = MEMBER)
        assertEquals(120.0, player.position, 0.0)
    }

    @Test
    fun chatMembersReactionsAndMovesAreKept() {
        val room = startedRoom()
        val reactions = mutableListOf<PartyReaction>()
        scope.launch { room.reactions.collect { reactions += it } }
        receive(
            """{"type":"party_chat","partyId":$PARTY,"message":{"id":7,"memberId":3,"author":"host","authorKind":"host","text":"Hi","at":null}}""",
        )
        assertEquals("Hi", room.view.value.chat.single().text)
        receive(
            """{"type":"party_members","partyId":$PARTY,"members":[{"id":3,"kind":"host","name":"host","joined":true,"watching":true}]}""",
        )
        assertTrue(room.view.value.members.single().watching)
        receive("""{"type":"party_reaction","partyId":$PARTY,"reaction":{"kind":"fire","position":12.5,"by":"host"}}""")
        assertEquals(PartyReaction("fire", 12.5, "host"), reactions.single())
        receive(
            """{"type":"party_updated","partyId":$PARTY,"party":{"id":$PARTY,"title":"Wtst Show One S1E2","mediaType":"episode","mediaId":902,
            "hostName":"host","hostUserId":1,"locked":true,"hasPin":false,"guestControl":false,"quality":"720","createdAt":null,"active":true},
            "rules":{"allowGuests":true,"guestControl":false,"quality":"720","maxGuests":8,"locked":true,"hasPin":false,
            "endWhenHostLeaves":false}}""",
        )
        assertEquals(902L, room.view.value.party.mediaId)
        assertTrue(room.view.value.party.rules!!.locked)
        assertEquals("720", room.view.value.party.quality)
        assertFalse(room.view.value.party.rules!!.endWhenHostLeaves)
        // Messages of another party are ignored.
        receive("""{"type":"party_chat","partyId":${PARTY + 1},"message":{"id":8,"text":"Other"}}""")
        assertEquals(1, room.view.value.chat.size)
    }

    @Test
    fun aMoveNamesTheNewItemAndStartsItTogetherAfterTheLead() {
        val room = startedRoom()
        sync(paused = false, position = 50.0, seq = 9)
        val startAt = nowMillis() / 1000.0 + 3
        receive(
            """{"type":"party_moved","partyId":$PARTY,"party":{"id":$PARTY,"title":"Wtst Show One S1E3","mediaType":"episode",
            "mediaId":903,"hostName":"host","hostUserId":1,"locked":false,"hasPin":false,"guestControl":false,"quality":"720",
            "createdAt":null,"active":true},"rules":{"allowGuests":true,"guestControl":false,"quality":"720","maxGuests":8,
            "locked":false,"hasPin":false,"endWhenHostLeaves":true},
            "state":{"paused":false,"position":0.0,"rate":1.0,"at":$startAt,"seq":1,"by":null},
            "serverTime":${nowMillis() / 1000.0}}""",
        )
        // The new state wins although its sequence number is lower than the old item's.
        assertEquals(903L, room.view.value.party.mediaId)
        assertEquals(1L, room.view.value.state.seq)
        assertEquals(0.0, room.currentPosition(), 0.0)
        // The new item loaded, and the player waits paused at its start until the lead runs out.
        player.position = 0.6
        room.onPlayerReady()
        assertTrue(player.paused)
        assertEquals(0.0, player.position, 0.0)
        advance(2_000)
        assertTrue(player.paused)
        advance(1_500)
        assertFalse(player.paused)
    }

    @Test
    fun aPartyPastTheEndHoldsThePlayerBeforeItWithoutSeekingAgain() {
        startedRoom()
        player.duration = 120.0
        sync(paused = false, position = 700.0, seq = 1)
        assertEquals(listOf(119.5), player.seeks)
        advance(PartyRoom.SYNC_TICK_MILLIS * 4)
        assertEquals(1, player.seeks.size)
    }

    @Test
    fun theEndPausesAndStopsFollowing() {
        val room = startedRoom()
        sync(paused = false, position = 5.0, seq = 1)
        receive("""{"type":"party_ended","partyId":$PARTY,"reason":"The host ended this watch party."}""")
        assertTrue(player.paused)
        assertEquals("The host ended this watch party.", room.view.value.ended)
        sync(paused = false, position = 500.0, seq = 2)
        assertTrue(player.paused)
        assertFalse(room.sendReaction("heart"))
    }

    @Test
    fun clockAnswersSetTheOffset() {
        val room = startedRoom()
        val sentAt = nowMillis() / 1000.0
        advance(200)
        receive("""{"type":"party_clock","clientTime":$sentAt,"serverTime":${sentAt + 10.1}}""")
        assertEquals(10.0, room.clock.offset(), 1e-6)
    }

    @Test
    fun reactionsCarryThePlayerPosition() {
        val room = startedRoom()
        player.position = 33.5
        assertTrue(room.sendReaction("heart"))
        val sent = transport.ofType("party_reaction").single()
        assertEquals("heart", sent["kind"]!!.jsonPrimitive.content)
        assertEquals(33.5, sent["position"]!!.jsonPrimitive.double, 0.0)
    }

    @Test
    fun chatIsTrimmedCappedAndRefusedWhenBlank() {
        val room = startedRoom()
        assertFalse(room.sendChat("   "))
        assertTrue(room.sendChat("  Hello there  "))
        assertTrue(room.sendChat("x".repeat(PartyRoom.CHAT_MAX_LENGTH + 20)))
        val sent = transport.ofType("party_chat")
        assertEquals("Hello there", sent[0]["text"]!!.jsonPrimitive.content)
        assertEquals(PartyRoom.CHAT_MAX_LENGTH, sent[1]["text"]!!.jsonPrimitive.content.length)
        assertEquals(PARTY, sent[0]["partyId"]!!.jsonPrimitive.content.toLong())
    }

    @Test
    fun aCountdownStartsCountsDownAndStops() {
        val room = startedRoom()
        assertNull(room.closingSecondsLeft())
        val endsAt = nowMillis() / 1000.0 + 600
        receive(
            """{"type":"party_closing","partyId":$PARTY,"closing":{"reason":"finished","endsAt":$endsAt},"serverTime":${nowMillis() / 1000.0}}""",
        )
        assertEquals(PartyClosing(PartyClosing.REASON_FINISHED, endsAt), room.view.value.closing)
        assertEquals(600.0, room.closingSecondsLeft()!!, 1e-6)
        advance(60_000)
        assertEquals(540.0, room.closingSecondsLeft()!!, 1e-6)
        // A countdown of another party is ignored, and a null closing stops this one.
        receive("""{"type":"party_closing","partyId":${PARTY + 1},"closing":null,"serverTime":0}""")
        assertEquals(PartyClosing.REASON_FINISHED, room.view.value.closing?.reason)
        receive("""{"type":"party_closing","partyId":$PARTY,"closing":null,"serverTime":${nowMillis() / 1000.0}}""")
        assertNull(room.view.value.closing)
        assertNull(room.closingSecondsLeft())
    }

    @Test
    fun theSnapshotCarriesTheCountdownAndTheEndClearsIt() {
        val room = startedRoom()
        val endsAt = nowMillis() / 1000.0 + 300
        receive(
            """{"type":"party_snapshot","partyId":$PARTY,"party":{"id":$PARTY,"title":"Wtst Show One S1E1","mediaType":"episode",
            "mediaId":901,"hostName":"host"},"me":{"memberId":$MEMBER,"canControl":true},"state":{"paused":true,"position":0.0,"seq":0},
            "serverTime":${nowMillis() / 1000.0},"members":[],"chat":[],"closing":{"reason":"idle","endsAt":$endsAt}}""",
        )
        assertEquals(PartyClosing.REASON_IDLE, room.view.value.closing?.reason)
        assertEquals(300.0, room.closingSecondsLeft()!!, 1e-6)
        receive("""{"type":"party_ended","partyId":$PARTY,"reason":"Nobody answered whether they were still watching."}""")
        assertNull(room.view.value.closing)
        assertEquals("Nobody answered whether they were still watching.", room.view.value.ended)
    }

    @Test
    fun stillWatchingIsAnsweredOverTheSocket() {
        val room = startedRoom()
        assertTrue(room.sendHere())
        assertEquals(PARTY, transport.ofType("party_here").single()["partyId"]!!.jsonPrimitive.content.toLong())
        receive("""{"type":"party_ended","partyId":$PARTY,"reason":"The watch party ended."}""")
        assertFalse(room.sendHere())
        assertEquals(1, transport.ofType("party_here").size)
    }

    @Test
    fun theEndOfThePartysItemIsReportedByWhoeverMaySteer() {
        val room = startedRoom()
        // Another item, such as one the party already moved on from, is not reported.
        assertFalse(room.itemFinished("episode", 902))
        assertTrue(room.itemFinished("episode", 901))
        val sent = transport.ofType("party_finished").single()
        assertEquals(PARTY, sent["partyId"]!!.jsonPrimitive.content.toLong())
        assertEquals("episode", sent["mediaType"]!!.jsonPrimitive.content)
        assertEquals(901L, sent["mediaId"]!!.jsonPrimitive.content.toLong())
    }

    @Test
    fun aViewerWhoMayNotSteerDoesNotReportTheEnd() {
        val room = startedRoom(PartyMe(memberId = MEMBER, canControl = false))
        assertFalse(room.itemFinished("episode", 901))
        assertTrue(transport.ofType("party_finished").isEmpty())
    }

    @Test
    fun queueAndMoveMessagesAnnounceAQueueChange() {
        val room = startedRoom()
        var changes = 0
        scope.launch { room.queueChanges.collect { changes++ } }
        receive("""{"type":"party_queue","partyId":$PARTY}""")
        receive("""{"type":"party_queue","partyId":${PARTY + 1}}""")
        assertEquals(1, changes)
    }

    companion object {
        const val PARTY = 41L
        const val HOST = 3L
        const val MEMBER = 4L
        const val START_MILLIS = 1_800_000_000_000L
    }
}
