package com.kinora.tv.ui.home

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.kinora.tv.core.api.KinoraApi
import com.kinora.tv.core.model.ArrivingEntry
import com.kinora.tv.core.model.BrowseSections
import com.kinora.tv.core.model.BrowseSort
import com.kinora.tv.core.model.MediaTypes
import com.kinora.tv.core.model.PickerFilters
import com.kinora.tv.core.model.RandomScopes
import com.kinora.tv.core.model.ViewerProfile
import com.kinora.tv.core.model.WatchCard
import com.kinora.tv.core.model.WatchRow
import com.kinora.tv.core.playback.PlaybackApi
import com.kinora.tv.player.ARRIVING_REFRESH_MILLIS
import com.kinora.tv.player.PlayQueue
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.NavTarget
import com.kinora.tv.ui.cardTarget
import com.kinora.tv.ui.components.TopSection
import com.kinora.tv.ui.describeError
import com.kinora.tv.ui.playOrOpen
import com.kinora.tv.ui.startQueue
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.io.IOException

/** A home row with the cards read so far. */
data class HomeRow(
    val id: String,
    val title: String,
    val kind: String,
    val items: List<WatchCard>,
    val more: Boolean,
    val loadingMore: Boolean = false,
) {
    /** Genre and collection rows shuffle their whole scope. */
    val shuffleScope: Pair<String, String>? get() = RandomScopes.forRow(id)

    /** Genre and collection rows shuffle their scope and quick pick rows shuffle the picker's filter, as on the web. */
    val canShuffle: Boolean get() = shuffleScope != null || kind == WatchRow.KIND_PICK

    /**
     * The page that lists everything the row draws from, the web row's › link, or null for rows
     * that have none such as Continue Watching, Next Up and Coming Soon. Collection rows open the
     * collection, genre rows the browse page holding most of their cards with that genre, quick
     * pick rows the picker, Up Later and catch-up rows Up Later, Recently Added rows their browse
     * page sorted by date added, and Because You Watched rows the title they start from.
     */
    val pageTarget: NavTarget?
        get() {
            val separator = id.indexOf(':')
            val prefix = if (separator < 0) id else id.substring(0, separator)
            val value = if (separator < 0) "" else id.substring(separator + 1)
            return when {
                prefix == RandomScopes.COLLECTION && value.isNotEmpty() -> value.toLongOrNull()?.let { NavTarget.Collection(it) }
                prefix == RandomScopes.GENRE && value.isNotEmpty() -> NavTarget.Browse(genreSection(items), genre = value)
                kind == WatchRow.KIND_PICK -> NavTarget.Picker(row = id)
                kind == WatchRow.KIND_LATER || kind == WatchRow.KIND_CATCH_UP -> NavTarget.Section(TopSection.Later)
                id in RECENT_ROW_SECTIONS -> NavTarget.Browse(RECENT_ROW_SECTIONS.getValue(id), sort = BrowseSort.Added.key)
                prefix == WatchRow.KIND_BECAUSE -> becauseTarget(value)
                else -> null
            }
        }

    private fun becauseTarget(value: String): NavTarget? {
        val parts = value.split(':')
        val seedId = parts.getOrNull(1)?.takeIf { it.isNotEmpty() && it.all(Char::isDigit) }?.toLongOrNull() ?: return null
        return parts[0].takeIf { it.isNotEmpty() }?.let { NavTarget.Detail(it, seedId) }
    }

    companion object {
        // The browse page of each Recently Added row, sorted by when titles were added.
        private val RECENT_ROW_SECTIONS = mapOf(
            "recent-movies" to BrowseSections.MOVIES,
            "recent-shows" to BrowseSections.SHOWS,
            "recent-anime" to BrowseSections.SHOWS,
            "recent-albums" to BrowseSections.ALBUMS,
        )

        /** The browse section holding most of a genre row's cards. Ties go to movies, then shows. */
        fun genreSection(cards: List<WatchCard>): String {
            val counts = cards.groupingBy { sectionOf(it.mediaType) }.eachCount()
            val movies = counts[BrowseSections.MOVIES] ?: 0
            val shows = counts[BrowseSections.SHOWS] ?: 0
            val music = counts[BrowseSections.ALBUMS] ?: 0
            return when {
                movies >= shows && movies >= music -> BrowseSections.MOVIES
                shows >= music -> BrowseSections.SHOWS
                else -> BrowseSections.ALBUMS
            }
        }

        private fun sectionOf(mediaType: String): String? = when (mediaType) {
            MediaTypes.MOVIE -> BrowseSections.MOVIES
            MediaTypes.SHOW, MediaTypes.ANIME, MediaTypes.EPISODE, MediaTypes.ANIME_EPISODE -> BrowseSections.SHOWS
            MediaTypes.ALBUM, MediaTypes.TRACK -> BrowseSections.ALBUMS
            else -> null
        }
    }
}

/** The home rows, the action running, its failure, and the downloads still on their way for Arriving soon. */
data class HomeState(
    val rows: LoadState<List<HomeRow>> = LoadState.Loading,
    val busyAction: String? = null,
    val message: String? = null,
    val arriving: List<ArrivingEntry> = emptyList(),
)

/** The Watch home. Rows read further pages as the focus nears their end. */
class HomeViewModel(private val api: KinoraApi, private val playQueue: PlayQueue, private val playback: PlaybackApi? = null) : ViewModel() {
    private val state = MutableStateFlow(HomeState())
    val uiState: StateFlow<HomeState> = state.asStateFlow()
    private val targets = Channel<NavTarget>(Channel.BUFFERED)
    val navigation: Flow<NavTarget> = targets.receiveAsFlow()

    init {
        load()
        followArriving()
    }

    /** Reads the downloads still on their way, again every ARRIVING_REFRESH_MILLIS while the home shows. */
    private fun followArriving() {
        val source = playback ?: return
        viewModelScope.launch {
            while (true) {
                try {
                    val entries = source.arriving().entries
                    state.update { it.copy(arriving = entries) }
                } catch (_: IOException) {
                    // The row keeps the last answer and asks again on the next round.
                }
                delay(ARRIVING_REFRESH_MILLIS)
                // Nothing reads the state behind the player or another page, so the next round waits for the home.
                state.subscriptionCount.first { it > 0 }
            }
        }
    }

    /** Opens the detail page of an item still downloading. */
    fun openArriving(entry: ArrivingEntry) {
        targets.trySend(NavTarget.Detail(entry.mediaType, entry.mediaId))
    }

    private var resumedOnce = false

    /** Reads again each time the screen comes back, such as from the player, so progress is current. */
    fun onResume() {
        if (resumedOnce) load() else resumedOnce = true
    }

    fun load() {
        viewModelScope.launch {
            if (state.value.rows !is LoadState.Ready) state.update { it.copy(rows = LoadState.Loading) }
            val rows = try {
                val known = currentRows().associateBy { it.id }
                LoadState.Ready(
                    api.home().rows.filter { it.items.isNotEmpty() }.map { row ->
                        keepPages(HomeRow(row.id, row.title, row.kind, row.items, row.more), known[row.id])
                    },
                )
            } catch (error: IOException) {
                LoadState.Failed(describeError(error, "Watch mode could not be loaded."))
            }
            state.update { it.copy(rows = rows) }
        }
    }

    /** Reads the next page of a row when the focus is within PREFETCH_DISTANCE cards of its end. */
    fun onCardFocused(rowId: String, index: Int) {
        val row = currentRows().firstOrNull { it.id == rowId } ?: return
        if (!row.more || row.loadingMore || index < row.items.size - PREFETCH_DISTANCE) return
        updateRow(rowId) { it.copy(loadingMore = true) }
        viewModelScope.launch {
            try {
                val page = api.rowPage(rowId, row.items.size, ROW_PAGE_SIZE)
                updateRow(rowId) { current ->
                    val known = current.items.map { it.mediaType to it.id }.toSet()
                    val fresh = page.items.filter { (it.mediaType to it.id) !in known }
                    current.copy(items = current.items + fresh, more = page.more && fresh.isNotEmpty(), loadingMore = false)
                }
            } catch (_: IOException) {
                updateRow(rowId) { it.copy(loadingMore = false) }
            }
        }
    }

    /** Opens the row's page, its › button. */
    fun openPage(row: HomeRow) {
        row.pageTarget?.let { targets.trySend(it) }
    }

    fun open(card: WatchCard, rowKind: String?) {
        cardTarget(card, rowKind)?.let { targets.trySend(it) }
    }

    /**
     * Takes a card off Continue Watching without marking it watched. It leaves the row at once
     * and comes back with a message when the server could not be told.
     */
    fun removeFromContinue(card: WatchCard) {
        val before = currentRows()
        val after = before.map { row ->
            if (row.kind != WatchRow.KIND_CONTINUE) return@map row
            row.copy(items = row.items.filterNot { it.mediaType == card.mediaType && it.id == card.id })
        }
        state.update { it.copy(rows = LoadState.Ready(after.filter { row -> row.items.isNotEmpty() }), message = null) }
        viewModelScope.launch {
            try {
                api.removeFromContinue(card.mediaType, card.id)
                load()
            } catch (error: IOException) {
                val message = describeError(error, "It could not be removed. Try again.")
                state.update { it.copy(rows = LoadState.Ready(before), message = message) }
            }
        }
    }

    /** Plays one random title from the whole library. */
    fun playSomething() = runAction(PLAY_SOMETHING) {
        val card = api.random(RandomScopes.LIBRARY)
        val target = card?.let { playOrOpen(it) }
        if (target == null) {
            state.update { it.copy(message = "Nothing new to play right now.") }
        } else {
            targets.trySend(target)
        }
    }

    fun shuffle(row: HomeRow) {
        if (!row.canShuffle) return
        val scope = row.shuffleScope
        runAction(row.id) {
            val cards = if (scope != null) api.shuffle(scope.first, scope.second) else api.pickerShuffle(PickerFilters(row = row.id))
            val target = startQueue(cards, playQueue)
            if (target == null) state.update { it.copy(message = "Nothing here can play yet.") } else targets.trySend(target)
        }
    }

    fun dismissMessage() = state.update { it.copy(message = null) }

    private fun runAction(name: String, action: suspend () -> Unit) {
        if (state.value.busyAction != null) return
        state.update { it.copy(busyAction = name, message = null) }
        viewModelScope.launch {
            try {
                action()
            } catch (error: IOException) {
                state.update { it.copy(message = describeError(error, "Nothing could be picked. Try again.")) }
            } finally {
                state.update { it.copy(busyAction = null) }
            }
        }
    }

    /**
     * Keeps the pages a row already read when its first page did not change, so coming back to
     * the home keeps the cards and the focus the viewer left.
     */
    private fun keepPages(fresh: HomeRow, previous: HomeRow?): HomeRow {
        if (previous == null || previous.items.size <= fresh.items.size) return fresh
        if (previous.items.take(fresh.items.size) != fresh.items) return fresh
        return fresh.copy(items = previous.items, more = previous.more)
    }

    private fun currentRows(): List<HomeRow> = (state.value.rows as? LoadState.Ready)?.value.orEmpty()

    private fun updateRow(rowId: String, change: (HomeRow) -> HomeRow) {
        state.update { current ->
            val rows = (current.rows as? LoadState.Ready)?.value ?: return@update current
            current.copy(rows = LoadState.Ready(rows.map { if (it.id == rowId) change(it) else it }))
        }
    }

    companion object {
        const val ROW_PAGE_SIZE = 20
        const val PREFETCH_DISTANCE = 4
        const val PLAY_SOMETHING = "playSomething"
    }
}

/** The notice shown while the active profile may not start playback, such as at bedtime. */
fun blockedNotice(profile: ViewerProfile?): String? = profile?.blockedReason?.takeIf { it.isNotBlank() }
