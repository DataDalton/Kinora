package com.kinora.tv.ui

import com.kinora.tv.FakeServer
import com.kinora.tv.MainThreadRule
import com.kinora.tv.await
import com.kinora.tv.core.model.PartyInfo
import com.kinora.tv.ui.parties.PartiesViewModel
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

class PartiesViewModelTest {
    @get:Rule
    val main = MainThreadRule()
    private val server = FakeServer()

    @After
    fun close() = server.close()

    private fun party(id: Long, invited: Boolean = false, joined: Boolean = false, hasPin: Boolean = false, createdAt: String? = null) =
        """{"id":$id,"title":"Party $id","mediaType":"movie","mediaId":${100 + id},"hostName":"host","hostUserId":7,"locked":false,
        "hasPin":$hasPin,"guestControl":false,"quality":null,"createdAt":${createdAt?.let { "\"$it\"" } ?: "null"},"active":true,
        "joined":$joined,"invited":$invited,"isHost":false,"watching":0}"""

    private fun snapshot(id: Long) = """{"party":{"id":$id,"title":"Party $id","mediaType":"movie","mediaId":${100 + id},"hostName":"host",
        "hostUserId":7,"locked":false,"hasPin":true,"guestControl":false,"quality":"720","createdAt":null,"active":true,
        "rules":{"allowGuests":true,"guestControl":false,"quality":"720","maxGuests":8,"locked":false,"hasPin":true,"endWhenHostLeaves":true}},
        "me":{"memberId":5,"kind":"member","name":"tv","canControl":true,"isHost":false},
        "state":{"paused":true,"position":0.0,"rate":1.0,"at":1.0,"seq":0,"by":null},"serverTime":1.0,"members":[],"chat":[],
        "closing":null}"""

    @Test
    fun invitesComeFirstThenJoinedParties() {
        server.on("GET", "/parties") {
            """{"parties":[${party(
                1,
                createdAt = "2026-12-02T10:00:00",
            )},${party(2, joined = true)},${party(3, invited = true)}],"canHost":false}"""
        }
        val viewModel = PartiesViewModel(server.parties)
        viewModel.load()
        val state = viewModel.uiState.await { !it.loading }
        assertEquals(listOf(3L, 2L, 1L), state.parties.map { it.id })
    }

    @Test
    fun aPinPartyAsksForThePinAndAWrongOneShowsTheServersWords() {
        server.on("GET", "/parties") { """{"parties":[${party(4, hasPin = true)}],"canHost":false}""" }
        server.on("POST", "/parties/4/join", code = 403) { """{"detail":"That PIN is not right."}""" }
        val viewModel = PartiesViewModel(server.parties)
        viewModel.load()
        val party = viewModel.uiState.await { !it.loading }.parties.single()
        viewModel.choose(party)
        assertEquals(4L, viewModel.uiState.value.pinFor?.id)
        assertTrue(server.requestsTo("/parties/4/join").isEmpty())
        viewModel.setPin("12a34")
        assertEquals("1234", viewModel.uiState.value.pin)
        viewModel.submitPin()
        val failed = viewModel.uiState.await { it.joinError != null }
        assertEquals("That PIN is not right.", failed.joinError)
        assertEquals(4L, failed.pinFor?.id)
        assertEquals("""{"pin":"1234"}""", server.requestsTo("/parties/4/join").single().body!!.utf8())
    }

    @Test
    fun anInviteJoinsWithoutAPinAndOpensTheParty() {
        server.on("GET", "/parties") { """{"parties":[${party(6, invited = true, hasPin = true)}],"canHost":false}""" }
        server.on("POST", "/parties/6/join") { snapshot(6) }
        val viewModel = PartiesViewModel(server.parties)
        viewModel.load()
        viewModel.choose(viewModel.uiState.await { !it.loading }.parties.single())
        val joined = viewModel.uiState.await { it.joined != null }
        assertNull(joined.pinFor)
        assertEquals(106L, joined.joined!!.mediaId)
        assertEquals("720", joined.joined!!.quality)
        assertEquals("{}", server.requestsTo("/parties/6/join").single().body!!.utf8())
        viewModel.opened()
        assertNull(viewModel.uiState.value.joined)
    }

    @Test
    fun theListLineSaysWhoHostsAndWhereTheViewerStands() {
        val invited = PartyInfo(1, hostName = "dana", invited = true, watching = 3)
        assertEquals("Hosted by dana · You are invited · 3 watching", PartiesViewModel.describeParty(invited))
        assertTrue(PartiesViewModel.needsPin(PartyInfo(2, hasPin = true)))
        assertFalse(PartiesViewModel.needsPin(PartyInfo(2, hasPin = true, invited = true)))
        assertFalse(PartiesViewModel.needsPin(PartyInfo(2, hasPin = true, joined = true)))
    }
}
