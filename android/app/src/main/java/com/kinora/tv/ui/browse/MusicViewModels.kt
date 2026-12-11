package com.kinora.tv.ui.browse

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.kinora.tv.core.api.KinoraApi
import com.kinora.tv.core.model.ArtistSort
import com.kinora.tv.core.model.BrowseArtist
import com.kinora.tv.core.model.BrowseFilters
import com.kinora.tv.core.model.BrowseGenre
import com.kinora.tv.core.model.BrowseSections
import com.kinora.tv.core.model.BrowseSettings
import com.kinora.tv.core.model.MediaTypes
import com.kinora.tv.core.model.PlaylistDetail
import com.kinora.tv.core.model.PlaylistList
import com.kinora.tv.core.model.PlaylistTrack
import com.kinora.tv.player.PlayQueue
import com.kinora.tv.player.PlayerRequest
import com.kinora.tv.player.QueueEntry
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.NavTarget
import com.kinora.tv.ui.describeError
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

data class ArtistsState(
    val settings: BrowseSettings = BrowseSettings(sort = ArtistSort.Name.key),
    val genres: List<BrowseGenre> = emptyList(),
    val items: LoadState<List<BrowseArtist>> = LoadState.Loading,
    val total: Int? = null,
    val more: Boolean = false,
    val loadingMore: Boolean = false,
) {
    val sort: ArtistSort get() = ArtistSort.fromKey(settings.sort)
}

/** Every artist with an album the profile may play, in the profile's saved sort and genres. */
class ArtistsViewModel(
    private val api: KinoraApi,
    private val store: BrowseSettingsStore,
    private val profileId: Long?,
) : ViewModel() {
    private val state = MutableStateFlow(ArtistsState())
    val uiState: StateFlow<ArtistsState> = state.asStateFlow()
    private var pageJob: Job? = null

    init {
        viewModelScope.launch {
            val stored = store.read(profileId, PAGE, ArtistsState().settings)
            state.update { it.copy(settings = stored) }
            load()
        }
        viewModelScope.launch {
            try {
                val options = api.browseOptions(BrowseSections.ALBUMS)
                state.update { it.copy(genres = options.genres) }
            } catch (_: IOException) {
                // The page works without its genre list.
            }
        }
    }

    fun load() {
        pageJob?.cancel()
        state.update { it.copy(items = LoadState.Loading, more = false, loadingMore = false) }
        val settings = state.value.settings
        pageJob = viewModelScope.launch {
            try {
                val page = api.browseArtists(settings.sort, settings.filters.genres, 0, PAGE_SIZE)
                state.update { it.copy(items = LoadState.Ready(page.items), more = page.more, total = page.total ?: page.items.size) }
            } catch (error: IOException) {
                state.update { it.copy(items = LoadState.Failed(describeError(error, "Artists could not be loaded."))) }
            }
        }
    }

    fun onArtistFocused(index: Int) {
        val current = state.value
        val items = (current.items as? LoadState.Ready)?.value ?: return
        if (!current.more || current.loadingMore || index < items.size - PREFETCH_DISTANCE) return
        state.update { it.copy(loadingMore = true) }
        val settings = current.settings
        pageJob = viewModelScope.launch {
            try {
                val page = api.browseArtists(settings.sort, settings.filters.genres, items.size, PAGE_SIZE)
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

    fun toggleGenre(name: String) = change {
        val genres = it.filters.genres
        it.copy(filters = it.filters.copy(genres = if (name in genres) genres - name else genres + name))
    }

    fun clearGenres() = change { it.copy(filters = BrowseFilters()) }

    private fun change(transform: (BrowseSettings) -> BrowseSettings) {
        val next = transform(state.value.settings)
        if (next == state.value.settings) return
        state.update { it.copy(settings = next) }
        viewModelScope.launch { store.write(profileId, PAGE, next) }
        load()
    }

    companion object {
        const val PAGE = "artists"
        const val PAGE_SIZE = 60
        const val PREFETCH_DISTANCE = 12
    }
}

/** The profile's playlists and the ones shared with it. */
class PlaylistsViewModel(private val api: KinoraApi) : ViewModel() {
    private val state = MutableStateFlow<LoadState<PlaylistList>>(LoadState.Loading)
    val uiState: StateFlow<LoadState<PlaylistList>> = state.asStateFlow()

    init {
        load()
    }

    fun load() {
        viewModelScope.launch {
            if (state.value !is LoadState.Ready) state.value = LoadState.Loading
            state.value = try {
                LoadState.Ready(api.playlists())
            } catch (error: IOException) {
                LoadState.Failed(describeError(error, "Playlists could not be loaded."))
            }
        }
    }
}

/** One playlist, played in order, shuffled, or from any song that has a file. */
class PlaylistViewModel(private val api: KinoraApi, private val playQueue: PlayQueue, val id: Long) : ViewModel() {
    private val state = MutableStateFlow<LoadState<PlaylistDetail>>(LoadState.Loading)
    val uiState: StateFlow<LoadState<PlaylistDetail>> = state.asStateFlow()
    private val targets = Channel<NavTarget>(Channel.BUFFERED)
    val navigation: Flow<NavTarget> = targets.receiveAsFlow()

    init {
        load()
    }

    fun load() {
        viewModelScope.launch {
            if (state.value !is LoadState.Ready) state.value = LoadState.Loading
            state.value = try {
                LoadState.Ready(api.playlist(id))
            } catch (error: IOException) {
                LoadState.Failed(describeError(error, "This playlist is not available. It may have been deleted or is no longer shared."))
            }
        }
    }

    /** Plays the playable songs in order, starting at the chosen one or at the first. */
    fun play(from: PlaylistTrack? = null) {
        val songs = playableSongs()
        val start = from?.let { songs.indexOf(it) }?.takeIf { it >= 0 } ?: 0
        queue(songs, start)
    }

    fun shuffle() = queue(playableSongs().shuffled(), 0)

    private fun playableSongs(): List<PlaylistTrack> =
        ((state.value as? LoadState.Ready)?.value?.songs).orEmpty().filter { it.hasFile }

    private fun queue(songs: List<PlaylistTrack>, start: Int) {
        val first = songs.getOrNull(start) ?: return
        if (songs.size > 1) {
            playQueue.set(songs.map { QueueEntry(MediaTypes.TRACK, it.id, it.title) })
        } else {
            playQueue.clear()
        }
        targets.trySend(NavTarget.Play(PlayerRequest(MediaTypes.TRACK, first.id), keepQueue = true))
    }
}
