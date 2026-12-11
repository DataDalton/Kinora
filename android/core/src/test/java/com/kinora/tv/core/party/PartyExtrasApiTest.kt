package com.kinora.tv.core.party

import com.kinora.tv.core.TestServer
import com.kinora.tv.core.api.ApiTransport
import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.api.ServerProvider
import com.kinora.tv.core.model.PartyCreateRequest
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import mockwebserver3.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The queue, host and reaction replay calls of a watch party. */
class PartyExtrasApiTest {
    private val server = TestServer()
    private val api = PartyApi(ApiTransport(server.signedInClient, ServerProvider { server.root }))

    @After
    fun close() = server.close()

    private fun body(request: RecordedRequest): JsonObject = KinoraJson.parseToJsonElement(request.body!!.utf8()).jsonObject

    @Test
    fun theQueueListsWhatPlaysNext() = runBlocking {
        server.fixture("party_queue")
        val queue = api.queue(1)
        assertEquals("/api/v1/parties/1/queue", server.server.takeRequest().url.encodedPath)
        assertTrue(queue.isHost)
        assertEquals(listOf("Wtst Episode 2", "Wtst Episode 3"), queue.queue.map { it.item?.title })
        assertEquals("Wtst Show One S1E2", queue.queue.first().item?.subtitle)
    }

    @Test
    fun queueChangesUseTheirRoutes() = runBlocking {
        repeat(6) { server.json("", code = 204) }
        api.queueEpisodes(1, "season", null)
        val episodes = server.server.takeRequest()
        assertEquals("/api/v1/parties/1/queue/episodes", episodes.url.encodedPath)
        assertEquals("season", body(episodes)["scope"]!!.jsonPrimitive.content)
        assertFalse("count" in body(episodes))
        api.orderQueue(1, listOf(3, 2))
        val order = server.server.takeRequest()
        assertEquals("PUT", order.method)
        assertEquals(listOf("3", "2"), body(order)["itemIds"]!!.jsonArray.map { it.jsonPrimitive.content })
        api.removeQueued(1, 3)
        assertEquals("DELETE /api/v1/parties/1/queue/3", server.server.takeRequest().let { "${it.method} ${it.url.encodedPath}" })
        api.clearQueue(1)
        assertEquals("DELETE /api/v1/parties/1/queue", server.server.takeRequest().let { "${it.method} ${it.url.encodedPath}" })
        api.playQueued(1, 2)
        assertEquals("/api/v1/parties/1/queue/2/play", server.server.takeRequest().url.encodedPath)
        api.playNext(1)
        assertEquals("/api/v1/parties/1/next", server.server.takeRequest().url.encodedPath)
    }

    @Test
    fun hostChangesSendOnlyTheFieldsGiven() = runBlocking {
        repeat(4) { server.json("", code = 204) }
        api.update(1, JsonObject(mapOf("locked" to JsonPrimitive(true), "pin" to JsonNull)))
        val update = server.server.takeRequest()
        assertEquals("PATCH", update.method)
        assertEquals(setOf("locked", "pin"), body(update).keys)
        assertEquals(JsonNull, body(update)["pin"])
        api.removeMember(1, 9)
        assertEquals("/api/v1/parties/1/members/9/remove", server.server.takeRequest().url.encodedPath)
        api.invite(1, listOf(5))
        assertEquals("5", body(server.server.takeRequest())["userIds"]!!.jsonArray.single().jsonPrimitive.content)
        api.end(1)
        assertEquals("/api/v1/parties/1/end", server.server.takeRequest().url.encodedPath)
    }

    @Test
    fun theHostReadsTheGuestLinkPeopleToInviteAndTheJoinLog() = runBlocking {
        server.fixture("party_invite_link")
        val link = api.inviteLink(1)
        server.server.takeRequest()
        assertTrue(link.inviteUrl.contains("/party/1."))
        assertTrue(link.qrCode!!.startsWith("data:image/png;base64,"))
        server.fixture("party_invite_link")
        api.replaceInviteLink(1)
        assertEquals("POST", server.server.takeRequest().method)
        server.fixture("party_invitable")
        api.invitable(1)
        assertEquals("/api/v1/parties/1/invitable", server.server.takeRequest().url.encodedPath)
        server.fixture("party_joins")
        api.joins(1)
        assertEquals("/api/v1/parties/1/joins", server.server.takeRequest().url.encodedPath)
    }

    @Test
    fun storedReactionsAndTheReplaySetting() = runBlocking {
        server.fixture("party_reactions_movie")
        val stored = api.storedReactions("movie", 40)
        assertEquals("/api/v1/parties/reactions/movie/40", server.server.takeRequest().url.encodedPath)
        assertTrue(stored.reactions.isEmpty())
        assertTrue(stored.canHost)
        server.fixture("party_reaction_replay")
        assertTrue(api.setReactionReplay(true))
        val sent = server.server.takeRequest()
        assertEquals("PUT", sent.method)
        assertEquals("true", body(sent)["enabled"]!!.jsonPrimitive.content)
    }

    @Test
    fun startingAPartySendsTheStartDialogsChoices() = runBlocking {
        server.fixture("party_created")
        val request = PartyCreateRequest("episode", 9100901, quality = "720", endWhenHostLeaves = false, position = 12.5, queueEpisodes = "season")
        val snapshot = api.create(request)
        val sent = server.server.takeRequest()
        assertEquals("POST /api/v1/parties", "${sent.method} ${sent.url.encodedPath}")
        val json = body(sent)
        assertEquals("720", json["quality"]!!.jsonPrimitive.content)
        assertEquals("false", json["endWhenHostLeaves"]!!.jsonPrimitive.content)
        // Guest limits and time limits are left to the party's settings.
        assertFalse("maxGuests" in json)
        assertFalse("durationMinutes" in json)
        assertFalse("guestMaxQuality" in json)
        assertEquals(12.5, json["position"]!!.jsonPrimitive.content.toDouble(), 0.0)
        assertEquals("season", json["queueEpisodes"]!!.jsonPrimitive.content)
        assertEquals(JsonNull, json["queueCount"])
        assertFalse("pin" in json)
        assertTrue(snapshot.me!!.isHost)
        assertEquals(9100901L, snapshot.party.mediaId)
        assertTrue(snapshot.party.rules!!.endWhenHostLeaves)
        assertNull(snapshot.closing)
    }

    @Test
    fun aStartWithTheDefaultsKeepsTheFilesQualityAndEndsWhenTheHostLeaves() {
        val json = PartyCreateRequest("movie", 40, pin = "").toJson()
        assertEquals(JsonNull, json["quality"])
        assertEquals("true", json["endWhenHostLeaves"]!!.jsonPrimitive.content)
        assertFalse("pin" in json)
        assertEquals("1234", PartyCreateRequest("movie", 40, pin = "1234").toJson()["pin"]!!.jsonPrimitive.content)
    }

    @Test
    fun aHostedPartyTakesTheItemOrQueuesIt() = runBlocking {
        server.fixture("party_list_hosting")
        val hosted = api.list().parties.filter { it.isHost }.take(1)
        server.server.takeRequest()
        assertEquals(1, hosted.size)
        server.json("", code = 204)
        api.queueItems(hosted.single().id, listOf("movie" to 40L))
        val queued = server.server.takeRequest()
        assertEquals("/api/v1/parties/${hosted.single().id}/queue", queued.url.encodedPath)
        val item = body(queued)["items"]!!.jsonArray.single().jsonObject
        assertEquals("movie", item["mediaType"]!!.jsonPrimitive.content)
        server.fixture("party_moved")
        val moved = api.move(hosted.single().id, "movie", 40)
        val sent = server.server.takeRequest()
        assertEquals("/api/v1/parties/${hosted.single().id}/move", sent.url.encodedPath)
        assertEquals("40", body(sent)["mediaId"]!!.jsonPrimitive.content)
        assertEquals("movie", moved.party.mediaType)
    }
}
