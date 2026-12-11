package com.kinora.tv.ui.collections

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.kinora.tv.core.api.KinoraApi
import com.kinora.tv.core.model.RandomScopes
import com.kinora.tv.core.model.WatchCard
import com.kinora.tv.core.model.WatchCollection
import com.kinora.tv.player.PlayQueue
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.NavTarget
import com.kinora.tv.ui.cardTarget
import com.kinora.tv.ui.describeError
import com.kinora.tv.ui.startQueue
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.io.IOException

/** The collections with something to see, pinned ones first. */
class CollectionsViewModel(private val api: KinoraApi) : ViewModel() {
    private val state = MutableStateFlow<LoadState<List<WatchCollection>>>(LoadState.Loading)
    val uiState: StateFlow<LoadState<List<WatchCollection>>> = state.asStateFlow()

    init {
        load()
    }

    fun load() {
        viewModelScope.launch {
            if (state.value !is LoadState.Ready) state.value = LoadState.Loading
            state.value = try {
                LoadState.Ready(api.collections())
            } catch (error: IOException) {
                LoadState.Failed(describeError(error, "Collections could not be loaded."))
            }
        }
    }
}

data class CollectionState(
    val collection: WatchCollection? = null,
    val items: LoadState<List<WatchCard>> = LoadState.Loading,
    val more: Boolean = false,
    val loadingMore: Boolean = false,
    val busy: Boolean = false,
    val message: String? = null,
)

/** One collection and its items, read a page at a time. */
class CollectionViewModel(private val api: KinoraApi, private val playQueue: PlayQueue, val id: Long) : ViewModel() {
    private val state = MutableStateFlow(CollectionState())
    val uiState: StateFlow<CollectionState> = state.asStateFlow()
    private val targets = Channel<NavTarget>(Channel.BUFFERED)
    val navigation: Flow<NavTarget> = targets.receiveAsFlow()

    init {
        load()
    }

    fun load() {
        state.update { it.copy(items = LoadState.Loading) }
        viewModelScope.launch {
            try {
                val page = api.collectionItems(id, 0, PAGE_SIZE)
                state.update { it.copy(collection = page.collection, items = LoadState.Ready(page.items), more = page.more) }
            } catch (error: IOException) {
                state.update { it.copy(items = LoadState.Failed(describeError(error, "This collection could not be loaded."))) }
            }
        }
    }

    fun onCardFocused(index: Int) {
        val current = state.value
        val items = (current.items as? LoadState.Ready)?.value ?: return
        if (!current.more || current.loadingMore || index < items.size - PREFETCH_DISTANCE) return
        state.update { it.copy(loadingMore = true) }
        viewModelScope.launch {
            try {
                val page = api.collectionItems(id, items.size, PAGE_SIZE)
                state.update {
                    val known = ((it.items as? LoadState.Ready)?.value).orEmpty()
                    it.copy(items = LoadState.Ready(known + page.items), more = page.more && page.items.isNotEmpty(), loadingMore = false)
                }
            } catch (_: IOException) {
                state.update { it.copy(loadingMore = false) }
            }
        }
    }

    fun open(card: WatchCard) {
        cardTarget(card)?.let { targets.trySend(it) }
    }

    fun shuffle() = runAction {
        val target = startQueue(api.shuffle(RandomScopes.COLLECTION, id.toString()), playQueue)
        if (target == null) state.update { it.copy(message = "Nothing here can play yet.") } else targets.trySend(target)
    }

    /** Pins the collection to the profile's home, or removes the pin. */
    fun togglePin() {
        val collection = state.value.collection ?: return
        runAction {
            api.setCollectionPinned(collection.id, !collection.pinned)
            state.update { it.copy(collection = collection.copy(pinned = !collection.pinned)) }
        }
    }

    private fun runAction(action: suspend () -> Unit) {
        if (state.value.busy) return
        state.update { it.copy(busy = true, message = null) }
        viewModelScope.launch {
            try {
                action()
            } catch (error: IOException) {
                state.update { it.copy(message = describeError(error)) }
            } finally {
                state.update { it.copy(busy = false) }
            }
        }
    }

    companion object {
        const val PAGE_SIZE = 40
        const val PREFETCH_DISTANCE = 8
    }
}
