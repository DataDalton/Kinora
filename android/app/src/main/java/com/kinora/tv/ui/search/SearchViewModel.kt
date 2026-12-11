package com.kinora.tv.ui.search

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.kinora.tv.core.api.KinoraApi
import com.kinora.tv.core.model.MediaRequestCreate
import com.kinora.tv.core.model.RequestableResult
import com.kinora.tv.core.model.WatchCard
import com.kinora.tv.ui.NavTarget
import com.kinora.tv.ui.cardTarget
import com.kinora.tv.ui.describeError
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.io.IOException

data class SearchState(
    val query: String = "",
    // movie, show, anime or music, null for every type. It narrows the library and the requestable matches both.
    val type: String? = null,
    val searching: Boolean = false,
    val searched: Boolean = false,
    val library: List<WatchCard> = emptyList(),
    val requestable: List<RequestableResult> = emptyList(),
    // External ids of the titles whose request is being sent.
    val requesting: Set<String> = emptySet(),
    val error: String? = null,
)

/** Library matches first, then titles not in the library that the user may request. */
class SearchViewModel(private val api: KinoraApi) : ViewModel() {
    private val state = MutableStateFlow(SearchState())
    val uiState: StateFlow<SearchState> = state.asStateFlow()
    private val targets = Channel<NavTarget>(Channel.BUFFERED)
    val navigation: Flow<NavTarget> = targets.receiveAsFlow()
    private var searchJob: Job? = null

    /** Searches SEARCH_DELAY_MILLIS after the last change, once the query has MIN_QUERY_LENGTH characters. */
    fun setQuery(query: String) {
        state.update { it.copy(query = query, error = null) }
        searchJob?.cancel()
        val trimmed = query.trim()
        if (trimmed.length < MIN_QUERY_LENGTH) {
            state.update { it.copy(searching = false, searched = false, library = emptyList(), requestable = emptyList()) }
            return
        }
        searchJob = viewModelScope.launch {
            delay(SEARCH_DELAY_MILLIS)
            runSearch(trimmed)
        }
    }

    /** Narrows the search to one type, or every type for null, and searches again when there is a query. */
    fun setType(type: String?) {
        if (type == state.value.type) return
        state.update { it.copy(type = type, error = null) }
        searchNow()
    }

    /** Searches at once, for the keyboard's search key. */
    fun searchNow() {
        val trimmed = state.value.query.trim()
        if (trimmed.length < MIN_QUERY_LENGTH) return
        searchJob?.cancel()
        searchJob = viewModelScope.launch { runSearch(trimmed) }
    }

    private suspend fun runSearch(query: String) {
        state.update { it.copy(searching = true) }
        try {
            val results = api.search(query, state.value.type)
            state.update {
                it.copy(searching = false, searched = true, library = results.library, requestable = results.requestable)
            }
        } catch (error: IOException) {
            state.update { it.copy(searching = false, error = describeError(error, "Search did not work. Try again.")) }
        }
    }

    fun open(card: WatchCard) {
        cardTarget(card)?.let { targets.trySend(it) }
    }

    fun request(result: RequestableResult) {
        val key = keyOf(result)
        if (!result.canRequestAgain() || key in state.value.requesting) return
        state.update { it.copy(requesting = it.requesting + key, error = null) }
        viewModelScope.launch {
            try {
                val created = api.createRequest(
                    MediaRequestCreate(
                        mediaType = result.mediaType,
                        externalId = result.externalId,
                        title = result.title,
                        posterPath = result.posterPath,
                        year = result.year,
                        overview = result.overview,
                    ),
                )
                state.update { current ->
                    current.copy(
                        requesting = current.requesting - key,
                        requestable = current.requestable.map {
                            if (keyOf(it) == key) it.copy(requestStatus = created.status) else it
                        },
                    )
                }
            } catch (error: IOException) {
                state.update {
                    it.copy(requesting = it.requesting - key, error = describeError(error, "The request was not sent."))
                }
            }
        }
    }

    companion object {
        const val SEARCH_DELAY_MILLIS = 300L
        const val MIN_QUERY_LENGTH = 2

        /** The type chips, All first, with the web labels. */
        val typeChips: List<Pair<String?, String>> =
            listOf(null to "All", "movie" to "Movies", "show" to "Shows", "anime" to "Anime", "music" to "Music")

        fun keyOf(result: RequestableResult): String = "${result.mediaType}:${result.externalId}"

        /** The text shown for the state of a title's latest request, the same wording as the web. */
        fun requestLabel(status: String?): String? = when (status) {
            "pending" -> "Requested"
            "approved" -> "Approved, downloading soon"
            "denied" -> "Request declined"
            "cancelled" -> "Request cancelled"
            else -> null
        }
    }
}
