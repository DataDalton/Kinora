package com.kinora.tv.ui.discovery

import android.content.Context
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.grid.rememberLazyGridState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.tv.material3.Icon
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Text
import coil3.compose.AsyncImage
import com.kinora.tv.core.api.ImageUrls
import com.kinora.tv.core.api.KinoraApi
import com.kinora.tv.core.model.FrameMoment
import com.kinora.tv.core.model.MediaTypes
import com.kinora.tv.core.model.QuoteResult
import com.kinora.tv.core.playback.resolveServerLink
import com.kinora.tv.player.PlayerRequest
import com.kinora.tv.ui.NavTarget
import com.kinora.tv.ui.browse.ChipButton
import com.kinora.tv.ui.cardTarget
import com.kinora.tv.ui.components.EmptyState
import com.kinora.tv.ui.components.FocusMemory
import com.kinora.tv.ui.components.KinoraButton
import com.kinora.tv.ui.components.LoadingIndicator
import com.kinora.tv.ui.components.PageHeader
import com.kinora.tv.ui.components.RemoteImage
import com.kinora.tv.ui.components.TopSection
import com.kinora.tv.ui.components.TvTextField
import com.kinora.tv.ui.components.WatchContentTop
import com.kinora.tv.ui.components.WatchScaffold
import com.kinora.tv.ui.components.pageScroll
import com.kinora.tv.ui.components.rememberFocusMemory
import com.kinora.tv.ui.components.rememberServer
import com.kinora.tv.ui.components.remembered
import com.kinora.tv.ui.components.restore
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.Overscan
import kotlinx.coroutines.Job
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

/** The lines a profile last searched for on this TV, newest first. */
interface RecentQuoteStore {
    suspend fun read(profileId: Long?): List<String>

    suspend fun write(profileId: Long?, searches: List<String>)
}

private val Context.quoteDataStore: DataStore<Preferences> by preferencesDataStore(name = "quotes")

/** Keeps each profile's recent searches in DataStore, one line per search. */
class DataStoreRecentQuotes(context: Context) : RecentQuoteStore {
    private val store = context.applicationContext.quoteDataStore

    override suspend fun read(profileId: Long?): List<String> =
        store.data.first()[key(profileId)]?.split('\n')?.filter { it.isNotBlank() }.orEmpty()

    override suspend fun write(profileId: Long?, searches: List<String>) {
        store.edit { it[key(profileId)] = searches.joinToString("\n") }
    }

    private fun key(profileId: Long?) = stringPreferencesKey("${profileId ?: "default"}.recent")
}

data class QuotesState(
    val query: String = "",
    val searching: Boolean = false,
    val searched: String? = null,
    val exact: Boolean = true,
    val results: List<QuoteResult> = emptyList(),
    val error: String? = null,
    val recent: List<String> = emptyList(),
    // Frame links by the result's index, null where there is no frame.
    val frames: Map<Int, String> = emptyMap(),
)

/** Find a line, the search of the library's subtitles for a remembered line. */
class QuotesViewModel(private val api: KinoraApi, private val recentStore: RecentQuoteStore, private val profileId: Long?) : ViewModel() {
    private val state = MutableStateFlow(QuotesState())
    val uiState: StateFlow<QuotesState> = state.asStateFlow()
    private val targets = Channel<NavTarget>(Channel.BUFFERED)
    val navigation: Flow<NavTarget> = targets.receiveAsFlow()
    private var searchJob: Job? = null

    init {
        viewModelScope.launch { state.update { it.copy(recent = recentStore.read(profileId)) } }
    }

    /** Takes the typed text and searches once typing pauses, as the web search box does. */
    fun setQuery(query: String) {
        state.update { it.copy(query = query) }
        searchJob?.cancel()
        if (query.trim().length < MIN_LENGTH) {
            state.update { it.copy(searching = false, searched = null, results = emptyList(), error = null) }
            return
        }
        searchJob = viewModelScope.launch {
            delay(TYPING_PAUSE_MILLIS)
            search(query.trim())
        }
    }

    fun searchNow() {
        val query = state.value.query.trim()
        if (query.length < MIN_LENGTH) return
        searchJob?.cancel()
        searchJob = viewModelScope.launch { search(query) }
    }

    private suspend fun search(query: String) {
        state.update { it.copy(searching = true, error = null) }
        try {
            val found = api.quotes(query)
            state.update { it.copy(searching = false, searched = query, exact = found.exact, results = found.results, frames = emptyMap()) }
            if (found.results.isNotEmpty()) remember(query)
            loadFrames(found.results)
        } catch (_: IOException) {
            state.update { it.copy(searching = false, searched = query, results = emptyList(), error = "Search failed. Try again.") }
        }
    }

    private suspend fun remember(query: String) {
        val recent = (listOf(query) + state.value.recent.filterNot { it.equals(query, ignoreCase = true) }).take(MAX_RECENT)
        state.update { it.copy(recent = recent) }
        recentStore.write(profileId, recent)
    }

    /** The frame of each line's moment, drawn over the still once it arrives. */
    private suspend fun loadFrames(results: List<QuoteResult>) {
        if (results.isEmpty()) return
        val moments = results.map { FrameMoment(it.card.mediaType, it.card.id, it.startSeconds.toLong().toDouble()) }
        try {
            val links = api.frames(moments.take(MAX_FRAMES))
            state.update { current ->
                if (current.results != results) return@update current
                current.copy(frames = links.mapIndexedNotNull { index, link -> link?.let { index to it } }.toMap())
            }
        } catch (_: IOException) {
            // The stills stay.
        }
    }

    fun clearRecent() {
        state.update { it.copy(recent = emptyList()) }
        viewModelScope.launch { recentStore.write(profileId, emptyList()) }
    }

    fun useRecent(query: String) {
        state.update { it.copy(query = query) }
        searchNow()
    }

    fun play(result: QuoteResult) {
        if (!result.card.playable || !MediaTypes.isPlayable(result.card.mediaType)) return
        targets.trySend(NavTarget.Play(PlayerRequest(result.card.mediaType, result.card.id, result.position.toLong().toDouble())))
    }

    fun open(result: QuoteResult) {
        cardTarget(result.card.copy(playable = false))?.let { targets.trySend(it) }
    }

    companion object {
        const val MIN_LENGTH = 2
        const val MAX_RECENT = 8
        const val TYPING_PAUSE_MILLIS = 350L

        // The most moments one frames request may ask for.
        const val MAX_FRAMES = 60

        /** The words of a search worth highlighting, two or more letters, digits or apostrophes. */
        fun words(query: String): List<String> = query.split(Regex("[^\\p{L}\\p{N}']+")).filter { it.length >= 2 }.map { it.lowercase() }

        /** The line with each searched word in bold. */
        fun highlight(text: String, query: String): AnnotatedString {
            val words = words(query)
            if (words.isEmpty()) return AnnotatedString(text)
            val pattern = Regex(words.joinToString("|") { Regex.escape(it) }, RegexOption.IGNORE_CASE)
            return buildAnnotatedString {
                var last = 0
                pattern.findAll(text).forEach { match ->
                    append(text.substring(last, match.range.first))
                    withStyle(SpanStyle(color = Color.White, fontWeight = FontWeight.Bold, background = KinoraColors.Accent.copy(alpha = 0.35f))) {
                        append(match.value)
                    }
                    last = match.range.last + 1
                }
                append(text.substring(last))
            }
        }
    }
}

/** Find a line, the web quote search for the remote. The search field takes the focus and the lines show below. */
@Composable
fun QuotesScreen(viewModel: QuotesViewModel, onNavigate: (NavTarget) -> Unit) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    val gridState = rememberLazyGridState()
    val fieldFocus = remember { FocusRequester() }
    val memory = rememberFocusMemory()
    LaunchedEffect(viewModel) { viewModel.navigation.collect(onNavigate) }
    LaunchedEffect(Unit) { memory.restore(fieldFocus) }
    val showingHero = state.query.trim().length < QuotesViewModel.MIN_LENGTH

    WatchScaffold(TopSection.Quotes, gridState.pageScroll()) {
        LazyVerticalGrid(
            columns = GridCells.Fixed(3),
            state = gridState,
            contentPadding = PaddingValues(
                start = Overscan.horizontal,
                end = Overscan.horizontal,
                top = WatchContentTop + 8.dp,
                bottom = Overscan.vertical + 16.dp,
            ),
            horizontalArrangement = Arrangement.spacedBy(20.dp),
            verticalArrangement = Arrangement.spacedBy(24.dp),
            modifier = Modifier.fillMaxSize(),
        ) {
            item(key = "search", span = { GridItemSpan(maxLineSpan) }) {
                Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
                    PageHeader(
                        LucideIcons.Quote,
                        "Find a line",
                        if (showingHero) "Search the subtitles of the library and jump to the moment a line is spoken." else null,
                    )
                    TvTextField(
                        value = state.query,
                        onValueChange = viewModel::setQuery,
                        placeholder = "Type a line you remember",
                        icon = LucideIcons.Search,
                        imeAction = ImeAction.Search,
                        onDone = viewModel::searchNow,
                        surfaceFocusRequester = fieldFocus,
                        modifier = Modifier.remembered(memory, "field"),
                    )
                    if (showingHero && state.recent.isNotEmpty()) {
                        FlowRow(
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            verticalArrangement = Arrangement.spacedBy(8.dp),
                            itemVerticalAlignment = Alignment.CenterVertically,
                        ) {
                            Icon(LucideIcons.History, contentDescription = null, tint = KinoraColors.Muted, modifier = Modifier.size(18.dp))
                            Text("Recent", style = MaterialTheme.typography.labelLarge, color = KinoraColors.Muted)
                            state.recent.forEach { query ->
                                ChipButton(
                                    query,
                                    onClick = { viewModel.useRecent(query) },
                                    modifier = Modifier.remembered(memory, "recent:$query"),
                                )
                            }
                            ChipButton(
                                "Clear",
                                icon = LucideIcons.X,
                                onClick = viewModel::clearRecent,
                                modifier = Modifier.remembered(memory, "clear"),
                            )
                        }
                    }
                    if (!showingHero && !state.exact && state.results.isNotEmpty()) {
                        Text(
                            "No line has these words in this order. These lines hold every word.",
                            style = MaterialTheme.typography.bodyMedium,
                            color = KinoraColors.Muted,
                        )
                    }
                    state.error?.let { Text(it, style = MaterialTheme.typography.titleSmall, color = KinoraColors.Danger) }
                }
            }
            if (!showingHero) {
                when {
                    state.searching && state.results.isEmpty() -> item(key = "searching", span = { GridItemSpan(maxLineSpan) }) {
                        Box(Modifier.fillMaxWidth().padding(24.dp), contentAlignment = Alignment.Center) { LoadingIndicator(size = 36.dp) }
                    }

                    state.searched != null && state.results.isEmpty() && state.error == null -> item(
                        key = "none",
                        span = { GridItemSpan(maxLineSpan) },
                    ) {
                        EmptyState(
                            LucideIcons.SearchX,
                            "No matching line",
                            "No line in the library matches “${state.searched}”. Try fewer words, or the part of the line you are surest of.",
                        )
                    }

                    else -> items(
                        state.results.withIndex().toList(),
                        key = { (index, result) -> "$index:${result.card.mediaType}:${result.card.id}" },
                    ) { (index, result) ->
                        QuoteCard(
                            result,
                            state.frames[index],
                            state.searched.orEmpty(),
                            memory = memory,
                            key = "quote:$index:${result.card.id}",
                            onPlay = { viewModel.play(result) },
                            onOpen = { viewModel.open(result) },
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun QuoteCard(
    result: QuoteResult,
    frame: String?,
    query: String,
    memory: FocusMemory,
    key: String,
    onPlay: () -> Unit,
    onOpen: () -> Unit,
) {
    val card = result.card
    val shape = RoundedCornerShape(10.dp)
    val server = rememberServer()
    val still = ImageUrls.watchImage(card.stillPath ?: card.backdropPath ?: card.posterPath, ImageUrls.STILL)
    Column {
        Box(Modifier.fillMaxWidth().aspectRatio(16f / 9f).clip(shape)) {
            MomentPicture(still, frame?.let { link -> server?.let { resolveServerLink(it, link)?.toString() } }, card.title)
            if (card.playable) {
                Icon(LucideIcons.Play, contentDescription = null, tint = Color.White, modifier = Modifier.align(Alignment.Center).size(32.dp))
            }
            TimeChip(LucideIcons.Clock, result.time, Modifier.align(Alignment.BottomStart).padding(8.dp))
        }
        Spacer(Modifier.height(8.dp))
        Text(
            card.show?.title ?: card.title,
            style = MaterialTheme.typography.titleSmall,
            color = KinoraColors.Text,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
        val second = listOfNotNull(if (card.show != null) card.subtitle else card.year?.toString(), result.time).joinToString(" · ")
        Text(second, style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted, maxLines = 1, overflow = TextOverflow.Ellipsis)
        Spacer(Modifier.height(6.dp))
        result.before?.let {
            Text(it, style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        Text(
            QuotesViewModel.highlight("“${result.text}”", query),
            style = MaterialTheme.typography.bodyMedium,
            color = KinoraColors.Text,
            maxLines = 3,
            overflow = TextOverflow.Ellipsis,
        )
        result.after?.let {
            Text(it, style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        Spacer(Modifier.height(8.dp))
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            if (card.playable) {
                KinoraButton(
                    "Play from here",
                    onClick = onPlay,
                    icon = LucideIcons.Play,
                    primary = true,
                    modifier = Modifier.remembered(memory, "$key:play"),
                )
            }
            KinoraButton("Open", onClick = onOpen, icon = LucideIcons.Info, modifier = Modifier.remembered(memory, "$key:open"))
        }
    }
}

/** A still with the frame of the moment drawn over it once the frame link is known. */
@Composable
fun MomentPicture(still: String?, frame: String?, description: String?) {
    Box(Modifier.fillMaxSize()) {
        RemoteImage(still, description, Modifier.fillMaxSize())
        if (frame != null) {
            AsyncImage(
                model = frame,
                contentDescription = description,
                contentScale = ContentScale.Crop,
                modifier = Modifier.fillMaxSize(),
            )
        }
        if (still == null && frame == null) {
            Icon(LucideIcons.Film, contentDescription = null, tint = KinoraColors.Muted, modifier = Modifier.align(Alignment.Center).size(32.dp))
        }
    }
}

/** A dark chip with an icon and a time, laid over a picture. */
@Composable
fun TimeChip(icon: ImageVector, text: String, modifier: Modifier = Modifier) {
    Row(
        modifier.background(Color.Black.copy(alpha = 0.7f), RoundedCornerShape(6.dp)).padding(horizontal = 6.dp, vertical = 3.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(icon, contentDescription = null, tint = Color.White, modifier = Modifier.size(12.dp))
        Spacer(Modifier.width(4.dp))
        Text(text, style = MaterialTheme.typography.labelSmall, color = Color.White)
    }
}
