package com.kinora.tv.ui.discovery

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.itemsIndexed
import androidx.compose.foundation.lazy.grid.rememberLazyGridState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Text
import com.kinora.tv.core.api.KinoraApi
import com.kinora.tv.core.model.PickerFilters
import com.kinora.tv.core.model.PickerOptions
import com.kinora.tv.core.model.RandomScopes
import com.kinora.tv.core.model.WatchCard
import com.kinora.tv.player.PlayQueue
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.NavTarget
import com.kinora.tv.ui.browse.IconLabelButton
import com.kinora.tv.ui.browse.ToggleButton
import com.kinora.tv.ui.cardTarget
import com.kinora.tv.ui.components.CardShape
import com.kinora.tv.ui.components.DropdownOption
import com.kinora.tv.ui.components.EmptyState
import com.kinora.tv.ui.components.KinoraButton
import com.kinora.tv.ui.components.LoadingIndicator
import com.kinora.tv.ui.components.PageHeader
import com.kinora.tv.ui.components.SwitchRow
import com.kinora.tv.ui.components.TopSection
import com.kinora.tv.ui.components.TvDropdown
import com.kinora.tv.ui.components.WatchCardView
import com.kinora.tv.ui.components.WatchContentTop
import com.kinora.tv.ui.components.WatchScaffold
import com.kinora.tv.ui.components.pageScroll
import com.kinora.tv.ui.components.rememberFocusMemory
import com.kinora.tv.ui.components.remembered
import com.kinora.tv.ui.components.restore
import com.kinora.tv.ui.describeError
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.playOrOpen
import com.kinora.tv.ui.startQueue
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.Overscan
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

data class PickerState(
    val options: PickerOptions = PickerOptions(),
    val filters: PickerFilters = PickerFilters(),
    val items: LoadState<List<WatchCard>> = LoadState.Loading,
    val more: Boolean = false,
    val loadingMore: Boolean = false,
    // play or shuffle while one of them is starting.
    val busy: String? = null,
    val message: String? = null,
    // The genre or collection the picker was opened from, until it is cleared.
    val context: PickContext? = null,
    // The name of the collection in filters.collection, once the collection list was read.
    val collectionName: String? = null,
) {
    /**
     * What the Picking from chip names. A collection shows while its filter is set, and a genre
     * holds while the genre filter still names the genre the picker was opened with.
     */
    val contextLabel: String?
        get() = when {
            filters.collection != null -> collectionName ?: "this collection"
            context?.scope == RandomScopes.GENRE && filters.genre.equals(context.value, ignoreCase = true) -> filters.genre
            else -> null
        }
}

/** A genre or collection the picker narrows to. value is the genre name or the collection id. */
data class PickContext(val scope: String, val value: String)

/**
 * What the picker was opened with, as the web picker address carries it. row is a quick pick home
 * row whose filter the picker starts from. scope and value name a genre or a collection, and
 * mediaType narrows the types within it.
 */
data class PickerStart(val row: String? = null, val scope: String? = null, val value: String? = null, val mediaType: String? = null) {
    /** The context the start names, or null when its scope is unknown or its value is empty. */
    val context: PickContext?
        get() {
            if (row != null) return null
            val text = value?.trim()?.takeIf { it.isNotEmpty() } ?: return null
            return when {
                scope == RandomScopes.GENRE -> PickContext(scope, text)
                scope == RandomScopes.COLLECTION && text.all(Char::isDigit) -> PickContext(scope, text)
                else -> null
            }
        }

    /** The filters the picker starts with. */
    fun filters(): PickerFilters {
        if (row != null) return filtersFromRow(row)
        val context = context
        return PickerFilters(
            genre = context?.value?.takeIf { context.scope == RandomScopes.GENRE },
            collection = context?.value?.takeIf { context.scope == RandomScopes.COLLECTION }?.toLongOrNull()?.takeIf { it > 0 },
            mediaType = mediaType?.takeIf { it in PickerViewModel.pickTypes },
        )
    }

    companion object {
        /** The filters of a quick pick row, the same table the web picker reads its row address with. */
        fun filtersFromRow(rowId: String): PickerFilters {
            if (rowId == QUICK_SHORT) return PickerFilters(mediaType = "movie", maxMinutes = SHORT_MINUTES, unseen = true)
            if (rowId.startsWith(QUICK_UNSEEN)) {
                val genre = rowId.removePrefix(QUICK_UNSEEN).trim()
                if (genre.isNotEmpty()) return PickerFilters(genre = genre, unseen = true)
            }
            return PickerFilters()
        }

        private const val QUICK_SHORT = "quick:short"
        private const val QUICK_UNSEEN = "quick:unseen:"
        private const val SHORT_MINUTES = 90
    }
}

/** Pick something, the titles that fit a set of filters, with one at random or all of them shuffled. */
class PickerViewModel(private val api: KinoraApi, private val playQueue: PlayQueue, start: PickerStart = PickerStart()) : ViewModel() {
    private val state = MutableStateFlow(PickerState(filters = start.filters(), context = start.context))
    val uiState: StateFlow<PickerState> = state.asStateFlow()
    private val targets = Channel<NavTarget>(Channel.BUFFERED)
    val navigation: Flow<NavTarget> = targets.receiveAsFlow()
    private var loadJob: Job? = null

    init {
        viewModelScope.launch {
            try {
                val options = api.pickerOptions()
                state.update { it.copy(options = options) }
            } catch (_: IOException) {
                // The filters offer only the fixed choices.
            }
        }
        state.value.filters.collection?.let(::loadCollectionName)
        load()
    }

    private fun loadCollectionName(id: Long) {
        viewModelScope.launch {
            try {
                val name = api.collections().firstOrNull { it.id == id }?.name
                state.update { it.copy(collectionName = name) }
            } catch (_: IOException) {
                // The chip names it this collection.
            }
        }
    }

    /** Stops picking from the genre or collection the picker was opened from, keeping the other filters. */
    fun clearContext() {
        val filters = state.value.filters
        val cleared = if (filters.collection != null) filters.copy(collection = null) else filters.copy(genre = null)
        state.update { it.copy(context = null) }
        setFilters(cleared)
    }

    fun setFilters(filters: PickerFilters) {
        if (filters == state.value.filters) return
        state.update { it.copy(filters = filters, message = null) }
        load()
    }

    fun toggleKeyword(keyword: String) {
        val keywords = state.value.filters.keywords
        val next = if (keyword in keywords) keywords - keyword else if (keywords.size < MAX_KEYWORDS) keywords + keyword else return
        setFilters(state.value.filters.copy(keywords = next))
    }

    /** Reads the first page for the current filters. */
    fun load() {
        loadJob?.cancel()
        state.update { it.copy(items = LoadState.Loading, more = false) }
        val filters = state.value.filters
        loadJob = viewModelScope.launch {
            try {
                val page = api.picker(filters, 0, PAGE_SIZE)
                state.update { it.copy(items = LoadState.Ready(page.items.distinctBy { card -> card.mediaType to card.id }), more = page.more) }
            } catch (error: IOException) {
                state.update { it.copy(items = LoadState.Failed(describeError(error, "The titles could not be loaded. Try again."))) }
            }
        }
    }

    fun loadMore() {
        val current = (state.value.items as? LoadState.Ready)?.value ?: return
        if (!state.value.more || state.value.loadingMore) return
        state.update { it.copy(loadingMore = true) }
        val filters = state.value.filters
        viewModelScope.launch {
            try {
                val page = api.picker(filters, current.size, PAGE_SIZE)
                state.update {
                    val merged = (current + page.items).distinctBy { card -> card.mediaType to card.id }
                    it.copy(items = LoadState.Ready(merged), more = page.more)
                }
            } catch (error: IOException) {
                state.update { it.copy(message = describeError(error, "The titles could not be loaded. Try again.")) }
            } finally {
                state.update { it.copy(loadingMore = false) }
            }
        }
    }

    /** Plays one title that fits, picked by the server. */
    fun playRandom() = start(PLAY) { cards -> cards.firstOrNull()?.let(::playOrOpen) }

    /** Plays everything that fits, shuffled, as a queue. */
    fun shuffle() = start(SHUFFLE) { cards -> startQueue(cards, playQueue) }

    private fun start(action: String, target: (List<WatchCard>) -> NavTarget?) {
        if (state.value.busy != null) return
        state.update { it.copy(busy = action, message = null) }
        val filters = state.value.filters
        viewModelScope.launch {
            try {
                val cards = api.pickerShuffle(filters, if (action == PLAY) 1 else null)
                val next = target(cards)
                if (next == null) state.update { it.copy(message = "Nothing that fits can play right now.") } else targets.trySend(next)
            } catch (_: IOException) {
                state.update { it.copy(message = "That did not start. Try again.") }
            } finally {
                state.update { it.copy(busy = null) }
            }
        }
    }

    fun open(card: WatchCard) {
        cardTarget(card)?.let { targets.trySend(it) }
    }

    companion object {
        const val PLAY = "play"
        const val SHUFFLE = "shuffle"
        const val PAGE_SIZE = 30
        const val MAX_KEYWORDS = 10

        // The theme chips, the chosen ones and then the first of the server's list.
        const val KEYWORD_CHIPS = 24

        val lengths = listOf(
            0 to "Any length", 30 to "Up to 30 minutes", 45 to "Up to 45 minutes", 60 to "Up to 1 hour",
            90 to "Up to 1 hour 30 minutes", 120 to "Up to 2 hours", 150 to "Up to 2 hours 30 minutes",
        )
        val ratings = listOf(0 to "Any rating", 6 to "6 and up", 7 to "7 and up", 8 to "8 and up")

        // The types a picker address may name. Shows and anime together are show,anime.
        val pickTypes = listOf("movie", "show", "anime", "show,anime")

        fun typeLabel(type: String): String = when (type) {
            "movie" -> "Movies"
            "show" -> "Shows"
            "anime" -> "Anime"
            "show,anime" -> "Shows and anime"
            else -> type.replaceFirstChar { it.uppercase() }
        }

        /** The Type choices, the offered types, shows and anime together when both are offered, and the chosen type always. */
        fun typeChoices(offered: List<String>, chosen: String?): List<String> {
            val types = offered.toMutableList()
            if ("show" in offered && "anime" in offered) types += "show,anime"
            if (chosen != null && chosen !in types) types += chosen
            return types
        }
    }
}

/** Pick something, the web picker page for the remote. Filters sit above the titles that fit. */
@Composable
fun PickerScreen(viewModel: PickerViewModel, onNavigate: (NavTarget) -> Unit) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    val gridState = rememberLazyGridState()
    val memory = rememberFocusMemory()
    val firstFocus = remember { FocusRequester() }
    LaunchedEffect(viewModel) { viewModel.navigation.collect(onNavigate) }
    LaunchedEffect(Unit) { memory.restore(firstFocus) }
    val contextLabel = state.contextLabel
    val filters = state.filters
    val options = state.options

    WatchScaffold(TopSection.Picker, gridState.pageScroll()) {
        LazyVerticalGrid(
            columns = GridCells.Adaptive(100.dp),
            state = gridState,
            contentPadding = PaddingValues(
                start = Overscan.horizontal,
                end = Overscan.horizontal,
                top = WatchContentTop + 8.dp,
                bottom = Overscan.vertical + 16.dp,
            ),
            horizontalArrangement = Arrangement.spacedBy(16.dp),
            verticalArrangement = Arrangement.spacedBy(20.dp),
            modifier = Modifier.fillMaxSize(),
        ) {
            item(key = "header", span = { GridItemSpan(maxLineSpan) }) {
                Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
                    PageHeader(
                        LucideIcons.Dices,
                        "Pick something",
                        "Narrow it down, then play one at random or shuffle everything that fits.",
                    )
                    Column(
                        Modifier
                            .fillMaxWidth()
                            .background(KinoraColors.Surface, RoundedCornerShape(14.dp))
                            .padding(14.dp),
                        verticalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        if (contextLabel != null) {
                            ContextChip(contextLabel, viewModel::clearContext, Modifier.focusRequester(firstFocus).remembered(memory, "context"))
                        }
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            TvDropdown(
                                listOf(DropdownOption<String?>(null, "Movies, shows and anime")) +
                                    PickerViewModel.typeChoices(options.types, filters.mediaType)
                                        .map { DropdownOption<String?>(it, PickerViewModel.typeLabel(it)) },
                                filters.mediaType,
                                { viewModel.setFilters(filters.copy(mediaType = it)) },
                                label = "Type",
                                modifier = Modifier
                                    .then(if (contextLabel == null) Modifier.focusRequester(firstFocus) else Modifier)
                                    .remembered(memory, "type"),
                            )
                            TvDropdown(
                                PickerViewModel.lengths.map { (minutes, label) -> DropdownOption(minutes, label) },
                                filters.maxMinutes,
                                { viewModel.setFilters(filters.copy(maxMinutes = it)) },
                                label = "Length",
                                modifier = Modifier.remembered(memory, "length"),
                            )
                            TvDropdown(
                                listOf(DropdownOption<String?>(null, "Any genre")) +
                                    (options.genres + listOfNotNull(filters.genre?.takeIf { it !in options.genres }))
                                        .map { DropdownOption<String?>(it, it) },
                                filters.genre,
                                { viewModel.setFilters(filters.copy(genre = it)) },
                                label = "Genre",
                                modifier = Modifier.remembered(memory, "genre"),
                            )
                            TvDropdown(
                                listOf(DropdownOption<String?>(null, "Any mood")) + options.moods.map { DropdownOption<String?>(it.key, it.label) },
                                filters.mood,
                                { viewModel.setFilters(filters.copy(mood = it)) },
                                label = "Mood",
                                modifier = Modifier.remembered(memory, "mood"),
                            )
                            TvDropdown(
                                PickerViewModel.ratings.map { (rating, label) -> DropdownOption(rating, label) },
                                filters.minRating,
                                { viewModel.setFilters(filters.copy(minRating = it)) },
                                label = "Rating",
                                modifier = Modifier.remembered(memory, "rating"),
                            )
                        }
                        SwitchRow(
                            "Only titles this profile has not seen",
                            filters.unseen,
                            { viewModel.setFilters(filters.copy(unseen = it)) },
                            Modifier.remembered(memory, "unseen"),
                        )
                        val chips = (filters.keywords + options.keywords.take(PickerViewModel.KEYWORD_CHIPS)).distinct()
                        if (chips.isNotEmpty()) {
                            Text("Themes", style = MaterialTheme.typography.labelLarge, color = KinoraColors.Muted)
                            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                chips.forEach { keyword ->
                                    ToggleButton(
                                        keyword,
                                        keyword in filters.keywords,
                                        onClick = { viewModel.toggleKeyword(keyword) },
                                        modifier = Modifier.remembered(memory, "theme:$keyword"),
                                    )
                                }
                            }
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                            KinoraButton(
                                "Play one at random",
                                onClick = viewModel::playRandom,
                                icon = LucideIcons.Dices,
                                primary = true,
                                enabled = state.busy == null,
                                modifier = Modifier.remembered(memory, "play"),
                            )
                            KinoraButton(
                                "Shuffle",
                                onClick = viewModel::shuffle,
                                icon = LucideIcons.Shuffle,
                                enabled = state.busy == null,
                                modifier = Modifier.remembered(memory, "shuffle"),
                            )
                            if (state.busy != null) LoadingIndicator(size = 28.dp)
                            state.message?.let { Text(it, style = MaterialTheme.typography.titleSmall, color = KinoraColors.Danger) }
                        }
                    }
                }
            }
            when (val items = state.items) {
                LoadState.Loading -> item(key = "loading", span = { GridItemSpan(maxLineSpan) }) {
                    Box(Modifier.fillMaxWidth().padding(24.dp), contentAlignment = Alignment.Center) { LoadingIndicator(size = 36.dp) }
                }

                is LoadState.Failed -> item(key = "failed", span = { GridItemSpan(maxLineSpan) }) {
                    Text(items.message, style = MaterialTheme.typography.titleMedium, color = KinoraColors.Danger)
                }

                is LoadState.Ready -> if (items.value.isEmpty()) {
                    item(key = "empty", span = { GridItemSpan(maxLineSpan) }) {
                        EmptyState(
                            LucideIcons.SearchX,
                            "Nothing fits",
                            "Nothing in the library fits these filters.",
                            actions = listOf("Clear filters" to { viewModel.setFilters(PickerFilters()) }),
                        )
                    }
                } else {
                    itemsIndexed(items.value, key = { _, card -> "${card.mediaType}:${card.id}" }) { _, card ->
                        WatchCardView(
                            card,
                            CardShape.Poster,
                            onClick = { viewModel.open(card) },
                            modifier = Modifier.remembered(memory, "card:${card.mediaType}:${card.id}"),
                        )
                    }
                    if (state.more) {
                        item(key = "more", span = { GridItemSpan(maxLineSpan) }) {
                            Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                                KinoraButton(
                                    if (state.loadingMore) "Loading" else "Show more",
                                    onClick = viewModel::loadMore,
                                    enabled = !state.loadingMore,
                                    modifier = Modifier.remembered(memory, "more"),
                                )
                            }
                        }
                    }
                }
            }
        }
    }
}

/** Shows what the picker is picking within, with a button that clears it, as the web chip does. */
@Composable
private fun ContextChip(label: String, onClear: () -> Unit, clearModifier: Modifier) {
    Row(
        Modifier
            .background(KinoraColors.Accent.copy(alpha = 0.1f), RoundedCornerShape(50))
            .border(1.dp, KinoraColors.Accent.copy(alpha = 0.3f), RoundedCornerShape(50))
            .padding(start = 14.dp, end = 4.dp, top = 4.dp, bottom = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Text(
            buildAnnotatedString {
                append("Picking from ")
                withStyle(SpanStyle(color = KinoraColors.Accent)) { append(label) }
            },
            style = MaterialTheme.typography.titleSmall,
            color = KinoraColors.Text,
        )
        IconLabelButton(LucideIcons.X, "Clear", onClick = onClear, modifier = clearModifier)
    }
}
