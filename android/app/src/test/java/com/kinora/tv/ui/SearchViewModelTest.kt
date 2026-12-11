package com.kinora.tv.ui

import com.kinora.tv.FakeServer
import com.kinora.tv.MainThreadRule
import com.kinora.tv.await
import com.kinora.tv.ui.search.SearchViewModel
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

class SearchViewModelTest {
    @get:Rule
    val main = MainThreadRule()
    private val server = FakeServer()

    @After
    fun close() = server.close()

    @Test
    fun typingSearchesOnceAfterThePause() {
        server.onFixture("GET", "/watch/search", "watch_search")
        val viewModel = SearchViewModel(server.api)
        viewModel.setQuery("W")
        viewModel.setQuery("Wt")
        viewModel.setQuery("Wtst")
        val state = viewModel.uiState.await { it.searched }
        assertEquals(1, state.library.size)
        assertEquals(4, state.requestable.size)
        val sent = server.requestsTo("/watch/search")
        assertEquals(1, sent.size)
        assertEquals("Wtst", sent.single().url.queryParameter("q"))
    }

    @Test
    fun aTypeChipNarrowsBothListsAndSearchesAgain() {
        server.onFixture("GET", "/watch/search", "watch_search_movies")
        val viewModel = SearchViewModel(server.api)
        viewModel.setQuery("Wtst")
        viewModel.searchNow()
        viewModel.uiState.await { it.searched && !it.searching }
        viewModel.setType("movie")
        val state = viewModel.uiState.await { it.searched && !it.searching && server.requestsTo("/watch/search").size == 2 }
        assertEquals("movie", server.requestsTo("/watch/search").last().url.queryParameter("type"))
        assertEquals(null, server.requestsTo("/watch/search").first().url.queryParameter("type"))
        assertTrue(state.library.all { it.mediaType == "movie" } && state.requestable.all { it.mediaType == "movie" })
        assertEquals(listOf("All", "Movies", "Shows", "Anime", "Music"), SearchViewModel.typeChips.map { it.second })
    }

    @Test
    fun shortQueriesDoNotSearch() {
        val viewModel = SearchViewModel(server.api)
        viewModel.setQuery("W")
        Thread.sleep(SearchViewModel.SEARCH_DELAY_MILLIS + 200)
        assertTrue(server.requestsTo("/watch/search").isEmpty())
    }

    @Test
    fun requestingATitleShowsItsNewState() {
        server.onFixture("GET", "/watch/search", "watch_search")
        server.onFixture("POST", "/requests/", "request", code = 201)
        val viewModel = SearchViewModel(server.api)
        viewModel.setQuery("Wtst")
        viewModel.searchNow()
        val brandNew = viewModel.uiState.await { it.searched }.requestable[1]
        viewModel.request(brandNew)
        val after = viewModel.uiState.await { state -> state.requestable[1].requestStatus == "pending" }
        assertTrue(after.requesting.isEmpty())
        assertEquals("Requested", SearchViewModel.requestLabel(after.requestable[1].requestStatus))
        val body = server.requestsTo("/requests/").single().body!!.utf8()
        assertTrue(body.contains("\"externalId\":880003"))
        assertTrue(body.contains("\"mediaType\":\"movie\""))
    }

    @Test
    fun aPendingRequestCannotBeSentAgain() {
        server.onFixture("GET", "/watch/search", "watch_search")
        val viewModel = SearchViewModel(server.api)
        viewModel.setQuery("Wtst")
        val pending = viewModel.uiState.await { it.searched }.requestable[0]
        viewModel.request(pending)
        Thread.sleep(200)
        assertTrue(server.requestsTo("/requests/").isEmpty())
    }
}
