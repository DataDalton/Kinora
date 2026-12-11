package com.kinora.tv.core.party

import com.kinora.tv.core.TestServer
import com.kinora.tv.core.api.ApiException
import com.kinora.tv.core.api.ApiTransport
import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.api.ServerProvider
import com.kinora.tv.core.model.PartyClosing
import com.kinora.tv.core.model.PartyList
import com.kinora.tv.core.model.PartySnapshot
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.DeserializationStrategy
import kotlinx.serialization.json.Json
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

/**
 * The party routes and their answers. The JSON follows control.partySummary, control.snapshot
 * and the list route of backend/app/api/v1/endpoints/watch_party.py field for field, and the
 * strict pass refuses unknown keys, so a renamed or added server field shows here.
 */
class PartyApiTest {
    private val server = TestServer()
    private val api = PartyApi(ApiTransport(server.signedInClient, ServerProvider { server.root }))
    private val strict = Json(from = KinoraJson) { ignoreUnknownKeys = false }

    @After
    fun close() = server.close()

    private fun <T> parse(text: String, serializer: DeserializationStrategy<T>): T {
        val strictResult = strict.decodeFromString(serializer, text)
        assertEquals(strictResult, KinoraJson.decodeFromString(serializer, text))
        return strictResult
    }

    @Test
    fun listParsesInvitesAndJoinedParties() = runBlocking {
        server.json(LIST)
        val list = api.list()
        assertEquals("/api/v1/parties", server.server.takeRequest().url.encodedPath)
        assertTrue(list.canHost)
        val invite = list.parties.first()
        assertTrue(invite.invited)
        assertFalse(invite.joined)
        assertTrue(invite.hasPin)
        assertEquals("episode", invite.mediaType)
        assertEquals(902L, invite.mediaId)
        assertEquals(2, invite.watching)
        assertEquals(parse(LIST, PartyList.serializer()), list)
    }

    @Test
    fun joinSendsThePinAndReadsTheSnapshot() = runBlocking {
        server.json(SNAPSHOT)
        val snapshot = api.join(41, "1234")
        val request = server.server.takeRequest()
        assertEquals("/api/v1/parties/41/join", request.url.encodedPath)
        assertEquals("""{"pin":"1234"}""", request.body!!.utf8())
        assertEquals(4L, snapshot.me!!.memberId)
        assertTrue(snapshot.me.canControl)
        assertFalse(snapshot.state.paused)
        assertEquals(1.0, snapshot.state.rate, 0.0)
        assertEquals(3L, snapshot.state.by)
        assertEquals("720", snapshot.party.rules!!.quality)
        assertEquals("720", snapshot.party.quality)
        assertFalse(snapshot.party.rules!!.endWhenHostLeaves)
        assertEquals(PartyClosing(PartyClosing.REASON_IDLE, 1800000500.0), snapshot.closing)
        assertEquals("Hi all", snapshot.chat.single().text)
        assertEquals(parse(SNAPSHOT, PartySnapshot.serializer()), snapshot)
    }

    @Test
    fun joinWithoutAPinSendsAnEmptyBody() = runBlocking {
        server.json(SNAPSHOT)
        api.join(41)
        assertEquals("{}", server.server.takeRequest().body!!.utf8())
    }

    @Test
    fun aPartyNotJoinedYetHasNoMe() = runBlocking {
        server.json(NOT_JOINED)
        val found = api.get(41)
        assertNull(found.me)
        assertNull(found.closing)
        assertNull(found.party.quality)
        assertEquals("Wtst Movie", found.party.title)
        assertEquals(parse(NOT_JOINED, PartySnapshot.serializer()), found)
    }

    @Test
    fun aWrongPinIsAForbiddenAnswer() = runBlocking {
        server.json("""{"detail":"That PIN is not right."}""", code = 403)
        try {
            api.join(41, "0000")
            fail("A wrong PIN must throw")
        } catch (error: ApiException) {
            assertEquals(403, error.status)
            assertEquals("That PIN is not right.", error.detail)
        }
    }

    @Test
    fun leavePostsToTheParty() = runBlocking {
        server.json("", code = 204)
        api.leave(41)
        val request = server.server.takeRequest()
        assertEquals("POST", request.method)
        assertEquals("/api/v1/parties/41/leave", request.url.encodedPath)
    }

    companion object {
        private const val SUMMARY = """"id":41,"title":"Wtst Show One S1E2","mediaType":"episode","mediaId":902,"hostName":"host",
            "hostUserId":7,"locked":false,"hasPin":true,"guestControl":false,"quality":"720",
            "createdAt":"2026-12-02T20:00:00+00:00","active":true"""

        const val LIST = """{"parties":[{$SUMMARY,"joined":false,"invited":true,"isHost":false,"watching":2},
            {"id":40,"title":"Wtst Movie","mediaType":"movie","mediaId":101,"hostName":"other","hostUserId":8,"locked":false,
            "hasPin":false,"guestControl":true,"quality":null,"createdAt":"2026-12-02T19:00:00+00:00","active":true,
            "joined":true,"invited":false,"isHost":false,"watching":1}],"canHost":true}"""

        const val SNAPSHOT = """{"party":{$SUMMARY,"rules":{"allowGuests":true,"guestControl":false,"quality":"720",
            "maxGuests":8,"locked":false,"hasPin":true,"endWhenHostLeaves":false}},
            "me":{"memberId":4,"kind":"member","name":"tv","canControl":true,"isHost":false},
            "state":{"paused":false,"position":61.5,"rate":1.0,"at":1800000000.25,"seq":3,"by":3},
            "serverTime":1800000001.5,
            "members":[{"id":3,"kind":"host","name":"host","joined":true,"watching":true},
            {"id":4,"kind":"member","name":"tv","joined":true,"watching":false}],
            "chat":[{"id":9,"memberId":3,"author":"host","authorKind":"host","text":"Hi all","at":"2026-12-02T20:01:00+00:00"}],
            "closing":{"reason":"idle","endsAt":1800000500.0}}"""

        const val NOT_JOINED = """{"party":{"id":41,"title":"Wtst Movie","mediaType":"movie","mediaId":101,"hostName":"host",
            "hostUserId":7,"locked":false,"hasPin":false,"guestControl":false,"quality":null,"createdAt":null,"active":true},"me":null}"""
    }
}
