package com.kinora.tv.ui

import com.kinora.tv.FakeServer
import com.kinora.tv.MainThreadRule
import com.kinora.tv.await
import com.kinora.tv.core.model.PickerFilters
import com.kinora.tv.player.PlayQueue
import com.kinora.tv.ui.discovery.PickContext
import com.kinora.tv.ui.discovery.PickerStart
import com.kinora.tv.ui.discovery.PickerViewModel
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Rule
import org.junit.Test

class PickerViewModelTest {
    @get:Rule
    val main = MainThreadRule()
    private val server = FakeServer()

    @After
    fun close() = server.close()

    private fun serve() {
        server.onFixture("GET", "/watch/picker/options", "picker_options")
        server.onFixture("GET", "/watch/picker", "picker")
        server.onFixture("GET", "/watch/collections", "watch_collections")
    }

    @Test
    fun aCollectionContextPicksFromItAndIsNamedUntilCleared() {
        serve()
        val viewModel = PickerViewModel(server.api, PlayQueue(), PickerStart(scope = "collection", value = "9100005", mediaType = "show,anime"))
        val state = viewModel.uiState.await { it.items is LoadState.Ready && it.collectionName != null }
        val first = server.requestsTo("/watch/picker").first().url
        assertEquals("9100005", first.queryParameter("collection"))
        assertEquals("show,anime", first.queryParameter("mediaType"))
        assertEquals("Wtst Pinned", state.contextLabel)
        viewModel.clearContext()
        val cleared = viewModel.uiState.await { it.items is LoadState.Ready && it.filters.collection == null }
        assertNull(cleared.contextLabel)
        assertEquals("show,anime", cleared.filters.mediaType)
        assertNull(server.requestsTo("/watch/picker").last().url.queryParameter("collection"))
    }

    @Test
    fun aGenreContextHoldsWhileTheGenreFilterNamesIt() {
        serve()
        val viewModel = PickerViewModel(server.api, PlayQueue(), PickerStart(scope = "genre", value = "Drama"))
        val state = viewModel.uiState.await { it.items is LoadState.Ready }
        assertEquals("Drama", state.contextLabel)
        assertEquals("Drama", server.requestsTo("/watch/picker").first().url.queryParameter("genre"))
        viewModel.setFilters(state.filters.copy(genre = "Comedy"))
        assertNull(viewModel.uiState.value.contextLabel)
    }

    @Test
    fun startsReadTheWebPickerAddresses() {
        assertEquals(PickerFilters(mediaType = "movie", maxMinutes = 90, unseen = true), PickerStart(row = "quick:short").filters())
        assertEquals(PickerFilters(genre = "Drama", unseen = true), PickerStart(row = "quick:unseen:Drama").filters())
        assertEquals(PickerFilters(), PickerStart(row = "quick:other").filters())
        assertNull(PickerStart(row = "quick:short", scope = "genre", value = "Drama").context)
        assertNull(PickerStart(scope = "collection", value = "abc").context)
        assertNull(PickerStart(scope = "keyword", value = "heist").context)
        assertEquals(PickContext("genre", "Drama"), PickerStart(scope = "genre", value = " Drama ").context)
        assertNull(PickerStart(scope = "genre", value = "Drama", mediaType = "music").filters().mediaType)
        assertEquals(listOf("movie", "show", "anime", "show,anime"), PickerViewModel.typeChoices(listOf("movie", "show", "anime"), null))
        assertEquals("Shows and anime", PickerViewModel.typeLabel("show,anime"))
    }
}
