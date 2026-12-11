package com.kinora.tv.ui.browse

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.kinora.tv.core.api.KinoraApi
import com.kinora.tv.core.model.BrowseFilters
import com.kinora.tv.core.model.BrowseOptions
import com.kinora.tv.core.model.BrowseSections
import com.kinora.tv.core.model.BrowseSettings
import com.kinora.tv.core.model.BrowseSort
import com.kinora.tv.core.model.BrowseSummary
import com.kinora.tv.core.model.RandomScopes
import com.kinora.tv.core.model.WatchCard
import com.kinora.tv.player.PlayQueue
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.NavTarget
import com.kinora.tv.ui.cardTarget
import com.kinora.tv.ui.describeError
import com.kinora.tv.ui.startQueue
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.io.IOException

data class BrowseState(
    val settings: BrowseSettings = BrowseSettings(),
    val options: BrowseOptions = BrowseOptions(),
    val items: LoadState<List<WatchCard>> = LoadState.Loading,
    val total: Int? = null,
    val more: Boolean = false,
    val loadingMore: Boolean = false,
    // The artist an album page is narrowed to, named by the server on the first page.
    val artistName: String? = null,
    // The counts and images of the banner, null until read and on an artist's albums.
    val summary: BrowseSummary? = null,
    // The keyword a detail page's keyword chip opened the page with, kept apart from the stored filters.
    val keyword: String? = null,
    val busy: Boolean = false,
    val message: String? = null,
) {
    val sort: BrowseSort get() = BrowseSort.fromKey(settings.sort)
    val filters: BrowseFilters get() = settings.filters
}

/**
 * What a link opened a browse page with. genre shows that genre alone and sort sorts by a key,
 * and either one clears the other filters first and is kept for the profile, as the web page
 * reads ?genre= and ?sort=. keyword narrows this visit only.
 */
data class BrowseLink(val genre: String? = null, val sort: String? = null, val keyword: String? = null) {
    /** The stored settings with the link applied, or null when the link changes no setting. */
    fun applyTo(stored: BrowseSettings): BrowseSettings? {
        val chosenGenre = genre?.trim()?.takeIf { it.isNotEmpty() }
        val chosenSort = BrowseSort.entries.firstOrNull { it.key == sort }?.key
        if (chosenGenre == null && chosenSort == null) return null
        return BrowseSettings(sort = chosenSort ?: stored.sort, filters = BrowseFilters(genres = listOfNotNull(chosenGenre)))
    }
}

/**
 * Every movie, show or album the profile may see, a page at a time, in the profile's saved sort
 * and filters. With artistId the albums are those of one artist, sharing the album page's
 * settings.
 */
class BrowseViewModel(
    private val api: KinoraApi,
    private val playQueue: PlayQueue,
    private val store: BrowseSettingsStore,
    private val profileId: Long?,
    val section: String,
    val artistId: Long? = null,
    link: BrowseLink = BrowseLink(),
) : ViewModel() {
    private val state = MutableStateFlow(BrowseState(keyword = link.keyword?.trim()?.takeIf { it.isNotEmpty() }))
    val uiState: StateFlow<BrowseState> = state.asStateFlow()
    private val targets = Channel<NavTarget>(Channel.BUFFERED)
    val navigation: Flow<NavTarget> = targets.receiveAsFlow()
    private var pageJob: Job? = null

    val isVideo: Boolean get() = BrowseSections.isVideo(section)
    val sorts: List<BrowseSort> = BrowseSort.forSection(section)

    init {
        viewModelScope.launch {
            val stored = store.read(profileId, section, BrowseSettings())
            val linked = link.applyTo(stored)
            if (linked != null) store.write(profileId, section, linked)
            state.update { it.copy(settings = linked ?: stored) }
            load()
        }
        loadOptions()
        if (artistId == null) loadSummary()
    }

    /** Reads the first page again, dropping any page still on its way. */
    fun load() {
        pageJob?.cancel()
        state.update { it.copy(items = LoadState.Loading, more = false, loadingMore = false) }
        val settings = state.value.settings
        pageJob = viewModelScope.launch {
            try {
                val page = api.browsePage(section, settings.sort, settings.filters, 0, PAGE_SIZE, artistId, state.value.keyword)
                state.update {
                    it.copy(
                        items = LoadState.Ready(page.items),
                        more = page.more,
                        total = page.total ?: page.items.size,
                        artistName = page.artistName ?: it.artistName,
                    )
                }
            } catch (error: IOException) {
                state.update { it.copy(items = LoadState.Failed(describeError(error, "This page could not be loaded."))) }
            }
        }
    }

    private fun loadOptions() {
        viewModelScope.launch {
            try {
                val options = api.browseOptions(section)
                state.update { it.copy(options = options) }
            } catch (_: IOException) {
                // The page works without its genre, decade and age rating lists.
            }
        }
    }

    private fun loadSummary() {
        viewModelScope.launch {
            try {
                val summary = api.browseSummary(section)
                state.update { it.copy(summary = summary) }
            } catch (_: IOException) {
                // The banner shows the title alone, without its counts and images.
            }
        }
    }

    /** Reads the next page once focus comes near the end of what is loaded. */
    fun onCardFocused(index: Int) {
        val current = state.value
        val items = (current.items as? LoadState.Ready)?.value ?: return
        if (!current.more || current.loadingMore || index < items.size - PREFETCH_DISTANCE) return
        state.update { it.copy(loadingMore = true) }
        val settings = current.settings
        pageJob = viewModelScope.launch {
            try {
                val page = api.browsePage(section, settings.sort, settings.filters, items.size, PAGE_SIZE, artistId, current.keyword)
                state.update {
                    val known = ((it.items as? LoadState.Ready)?.value).orEmpty()
                    it.copy(items = LoadState.Ready(known + page.items), more = page.more && page.items.isNotEmpty(), loadingMore = false)
                }
            } catch (_: IOException) {
                state.update { it.copy(loadingMore = false) }
            }
        }
    }

    fun setSort(key: String) = change { it.copy(sort = key) }

    fun toggleGenre(name: String) = changeFilters { filters ->
        val chosen = filters.genres.any { it.equals(name, ignoreCase = true) }
        filters.copy(genres = if (chosen) filters.genres.filterNot { it.equals(name, ignoreCase = true) } else filters.genres + name)
    }

    /** Sets one filter of the section, as each dropdown of the filter bar does. */
    fun setFilters(transform: (BrowseFilters) -> BrowseFilters) = changeFilters(transform)

    /** Clears every filter, genres included, and leaves the sort as it is. */
    fun clearFilters() = changeFilters { BrowseFilters() }

    /** Drops the keyword the page was opened with, to list every title again. */
    fun clearKeyword() {
        if (state.value.keyword == null) return
        state.update { it.copy(keyword = null) }
        load()
    }

    fun open(card: WatchCard) {
        cardTarget(card)?.let { targets.trySend(it) }
    }

    /** Plays the whole section, or the artist's albums, in a random order. */
    fun shuffle() {
        if (state.value.busy) return
        state.update { it.copy(busy = true, message = null) }
        viewModelScope.launch {
            try {
                val cards = if (artistId != null) {
                    api.shuffle(RandomScopes.ARTIST, artistId.toString())
                } else {
                    api.shuffle(RandomScopes.LIBRARY, mediaType = BrowseSections.shuffleTypes(section))
                }
                val target = startQueue(cards, playQueue)
                if (target == null) state.update { it.copy(message = "Nothing here can play yet.") } else targets.trySend(target)
            } catch (error: IOException) {
                state.update { it.copy(message = describeError(error, "Shuffle did not start. Try again.")) }
            } finally {
                state.update { it.copy(busy = false) }
            }
        }
    }

    private fun changeFilters(transform: (BrowseFilters) -> BrowseFilters) = change { it.copy(filters = transform(it.filters)) }

    /** Applies the change, keeps it for the profile, and reads the page again. */
    private fun change(transform: (BrowseSettings) -> BrowseSettings) {
        val next = transform(state.value.settings)
        if (next == state.value.settings) return
        state.update { it.copy(settings = next) }
        viewModelScope.launch { store.write(profileId, section, next) }
        load()
    }

    companion object {
        const val PAGE_SIZE = 60
        const val PREFETCH_DISTANCE = 12
    }
}
