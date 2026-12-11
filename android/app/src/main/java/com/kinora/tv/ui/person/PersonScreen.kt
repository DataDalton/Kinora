package com.kinora.tv.ui.person

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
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
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.tv.material3.ClickableSurfaceDefaults
import androidx.tv.material3.Icon
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Surface
import androidx.tv.material3.Text
import com.kinora.tv.core.api.ImageUrls
import com.kinora.tv.core.api.KinoraApi
import com.kinora.tv.core.model.FilmographyEntry
import com.kinora.tv.core.model.MediaRequestCreate
import com.kinora.tv.core.model.PersonPage
import com.kinora.tv.core.model.WatchCard
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.NavTarget
import com.kinora.tv.ui.cardTarget
import com.kinora.tv.ui.components.EmptyState
import com.kinora.tv.ui.components.ErrorPanel
import com.kinora.tv.ui.components.LoadingIndicator
import com.kinora.tv.ui.components.RemoteImage
import com.kinora.tv.ui.components.SectionHeading
import com.kinora.tv.ui.components.WatchCardView
import com.kinora.tv.ui.components.WatchContentTop
import com.kinora.tv.ui.components.WatchScaffold
import com.kinora.tv.ui.components.cardShapeFor
import com.kinora.tv.ui.components.focusBorder
import com.kinora.tv.ui.components.pageScroll
import com.kinora.tv.ui.components.rememberFocusMemory
import com.kinora.tv.ui.components.remembered
import com.kinora.tv.ui.components.restore
import com.kinora.tv.ui.describeError
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.search.SearchViewModel
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.Overscan
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.io.IOException

data class PersonState(
    val page: LoadState<PersonPage> = LoadState.Loading,
    val requesting: Set<Long> = emptySet(),
    val message: String? = null,
)

/** A person's page, the titles of the library they are in and the rest of their filmography. */
class PersonViewModel(private val api: KinoraApi, val source: String, val id: Long) : ViewModel() {
    private val state = MutableStateFlow(PersonState())
    val uiState: StateFlow<PersonState> = state.asStateFlow()
    private val targets = Channel<NavTarget>(Channel.BUFFERED)
    val navigation: Flow<NavTarget> = targets.receiveAsFlow()

    init {
        load()
    }

    fun load() {
        viewModelScope.launch {
            val loaded = try {
                LoadState.Ready(api.person(source, id))
            } catch (error: IOException) {
                LoadState.Failed(describeError(error, "This person is not known here."))
            }
            state.update { it.copy(page = loaded) }
        }
    }

    fun open(card: WatchCard) {
        cardTarget(card)?.let { targets.trySend(it) }
    }

    /** Opens a filmography title that is in the library. */
    fun open(entry: FilmographyEntry) {
        entry.libraryId?.let { targets.trySend(NavTarget.Detail(entry.mediaType, it)) }
    }

    /** Requests a filmography title that is not in the library. */
    fun request(entry: FilmographyEntry) {
        if (!canRequest(entry) || entry.externalId in state.value.requesting) return
        state.update { it.copy(requesting = it.requesting + entry.externalId, message = null) }
        viewModelScope.launch {
            try {
                val created = api.createRequest(
                    MediaRequestCreate(entry.mediaType, entry.externalId, entry.title, entry.posterPath, entry.year, entry.overview),
                )
                state.update { current ->
                    val page = (current.page as? LoadState.Ready)?.value ?: return@update current
                    val filmography = page.filmography.map {
                        if (it.externalId == entry.externalId && it.mediaType == entry.mediaType) it.copy(requestStatus = created.status) else it
                    }
                    current.copy(page = LoadState.Ready(page.copy(filmography = filmography)))
                }
            } catch (error: IOException) {
                state.update { it.copy(message = describeError(error, "The request was not sent.")) }
            } finally {
                state.update { it.copy(requesting = it.requesting - entry.externalId) }
            }
        }
    }

    companion object {
        /** True when the server allows a request and none is open, the same rule as search results. */
        fun canRequest(entry: FilmographyEntry): Boolean = entry.libraryId == null && entry.requestable &&
            (entry.requestStatus == null || entry.requestStatus == "denied" || entry.requestStatus == "cancelled")
    }
}

/** A cast or crew member, with the library titles they are in and their filmography, as the web person page shows. */
@Composable
fun PersonScreen(viewModel: PersonViewModel, onNavigate: (NavTarget) -> Unit) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    val listState = rememberLazyListState()
    LaunchedEffect(viewModel) { viewModel.navigation.collect(onNavigate) }
    WatchScaffold(null, listState.pageScroll()) {
        when (val page = state.page) {
            LoadState.Loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { LoadingIndicator() }

            is LoadState.Failed -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                ErrorPanel(page.message, onRetry = viewModel::load)
            }

            is LoadState.Ready -> PersonContent(page.value, state, viewModel, listState)
        }
    }
}

@Composable
private fun PersonContent(page: PersonPage, state: PersonState, viewModel: PersonViewModel, listState: LazyListState) {
    val memory = rememberFocusMemory()
    val first = remember { FocusRequester() }
    LaunchedEffect(Unit) { memory.restore(first) }
    val person = page.person
    var bioExpanded by remember { mutableStateOf(false) }
    var firstTaken = false
    fun mark(key: String): Modifier {
        val isFirst = !firstTaken
        firstTaken = true
        return Modifier.remembered(memory, key).then(if (isFirst) Modifier.focusRequester(first) else Modifier)
    }
    LazyColumn(
        state = listState,
        contentPadding = PaddingValues(top = WatchContentTop + 8.dp, bottom = Overscan.vertical + 24.dp),
        verticalArrangement = Arrangement.spacedBy(24.dp),
        modifier = Modifier.fillMaxSize(),
    ) {
        item(key = "header") {
            // The header takes the first focus, so the page opens at its top with the bar showing.
            // Selecting it shows the whole biography, which the web page always shows in full.
            val headerShape = RoundedCornerShape(12.dp)
            Surface(
                onClick = { bioExpanded = !bioExpanded },
                shape = ClickableSurfaceDefaults.shape(headerShape),
                scale = ClickableSurfaceDefaults.scale(focusedScale = 1f),
                border = focusBorder(headerShape),
                colors = ClickableSurfaceDefaults.colors(
                    containerColor = Color.Transparent,
                    contentColor = KinoraColors.Text,
                    focusedContainerColor = KinoraColors.Surface,
                    focusedContentColor = KinoraColors.Text,
                ),
                modifier = Modifier.padding(horizontal = Overscan.horizontal - 12.dp).then(mark("header")),
            ) {
                Row(Modifier.padding(12.dp)) {
                    Box(Modifier.width(130.dp).aspectRatio(2f / 3f)) {
                        RemoteImage(ImageUrls.watchImage(person.profilePath, "w342"), person.name, Modifier.fillMaxSize())
                        if (person.profilePath == null) {
                            Icon(
                                LucideIcons.User,
                                contentDescription = null,
                                tint = KinoraColors.Muted,
                                modifier = Modifier.align(Alignment.Center).size(40.dp),
                            )
                        }
                    }
                    Spacer(Modifier.width(24.dp))
                    Column(Modifier.weight(1f)) {
                        Text(person.name, style = MaterialTheme.typography.displaySmall, color = KinoraColors.Text, maxLines = 2)
                        val line = listOfNotNull(person.knownFor, person.birthday).joinToString(" · ")
                        if (line.isNotEmpty()) Text(line, style = MaterialTheme.typography.titleMedium, color = KinoraColors.Muted)
                        person.biography?.let {
                            Spacer(Modifier.height(10.dp))
                            Text(
                                it,
                                style = MaterialTheme.typography.bodyMedium,
                                color = KinoraColors.Text,
                                maxLines = if (bioExpanded) Int.MAX_VALUE else BIO_LINES,
                                overflow = TextOverflow.Ellipsis,
                            )
                        }
                        if (!page.providerReached) {
                            Spacer(Modifier.height(10.dp))
                            Text(
                                "The rest of the filmography could not be loaded right now.",
                                style = MaterialTheme.typography.bodyMedium,
                                color = KinoraColors.Muted,
                            )
                        }
                        state.message?.let {
                            Spacer(Modifier.height(10.dp))
                            Text(it, style = MaterialTheme.typography.titleSmall, color = KinoraColors.Danger)
                        }
                    }
                }
            }
        }
        item(key = "library") {
            Column {
                SectionHeading(LucideIcons.Library, "In your library", page.library.size, Modifier.padding(horizontal = Overscan.horizontal))
                if (page.library.isEmpty()) {
                    EmptyState(
                        LucideIcons.Library,
                        "Not in the library yet",
                        "Nothing with ${person.name} is in the library yet.",
                        Modifier.padding(horizontal = Overscan.horizontal),
                        compact = true,
                    )
                } else {
                    LazyRow(
                        contentPadding = PaddingValues(horizontal = Overscan.horizontal, vertical = 12.dp),
                        horizontalArrangement = Arrangement.spacedBy(20.dp),
                    ) {
                        items(page.library, key = { "${it.mediaType}:${it.id}" }) { card ->
                            WatchCardView(
                                card,
                                cardShapeFor(card, null),
                                onClick = { viewModel.open(card) },
                                modifier = mark("card:${card.mediaType}:${card.id}"),
                            )
                        }
                    }
                }
            }
        }
        if (page.filmography.isNotEmpty()) {
            item(key = "filmography") {
                Column {
                    SectionHeading(LucideIcons.Film, "Filmography", page.filmography.size, Modifier.padding(horizontal = Overscan.horizontal))
                    // Titles in the library come first, then the rest, as the web page orders them.
                    val ordered = page.filmography.sortedBy { if (it.libraryId != null) 0 else 1 }
                    LazyRow(
                        contentPadding = PaddingValues(horizontal = Overscan.horizontal, vertical = 12.dp),
                        horizontalArrangement = Arrangement.spacedBy(20.dp),
                    ) {
                        items(ordered, key = { "${it.mediaType}:${it.externalId}" }) { entry ->
                            FilmographyTile(
                                entry,
                                sending = entry.externalId in state.requesting,
                                modifier = mark("film:${entry.mediaType}:${entry.externalId}"),
                                onClick = { if (entry.libraryId != null) viewModel.open(entry) else viewModel.request(entry) },
                            )
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun FilmographyTile(entry: FilmographyEntry, sending: Boolean, modifier: Modifier, onClick: () -> Unit) {
    val shape = RoundedCornerShape(10.dp)
    val owned = entry.libraryId != null
    val canRequest = PersonViewModel.canRequest(entry)
    Column(Modifier.width(140.dp)) {
        Surface(
            onClick = onClick,
            enabled = owned || (canRequest && !sending),
            shape = ClickableSurfaceDefaults.shape(shape),
            border = focusBorder(shape),
            scale = ClickableSurfaceDefaults.scale(focusedScale = 1.08f),
            colors = ClickableSurfaceDefaults.colors(containerColor = KinoraColors.SurfaceRaised),
            modifier = modifier.fillMaxWidth().aspectRatio(2f / 3f),
        ) {
            RemoteImage(ImageUrls.watchImage(entry.posterPath, ImageUrls.POSTER), entry.title, Modifier.fillMaxSize())
            if (owned) {
                Text(
                    "In library",
                    style = MaterialTheme.typography.labelMedium,
                    color = Color.White,
                    modifier = Modifier
                        .align(Alignment.TopStart)
                        .padding(8.dp)
                        .background(Color.Black.copy(alpha = 0.7f), RoundedCornerShape(6.dp))
                        .padding(horizontal = 8.dp, vertical = 3.dp),
                )
            } else if (canRequest) {
                Icon(LucideIcons.Plus, contentDescription = null, tint = KinoraColors.Text, modifier = Modifier.align(Alignment.TopEnd).padding(8.dp))
            }
        }
        Text(
            entry.title,
            style = MaterialTheme.typography.titleSmall,
            color = KinoraColors.Text,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(top = 8.dp),
        )
        val status = when {
            owned -> entry.role ?: entry.year?.toString()
            sending -> "Sending request"
            else -> SearchViewModel.requestLabel(entry.requestStatus) ?: listOfNotNull(
                entry.year?.toString(),
                if (canRequest) "Select to request" else null,
            ).joinToString("  ")
        }
        status?.takeIf { it.isNotEmpty() }?.let {
            Text(
                it,
                style = MaterialTheme.typography.bodySmall,
                color = if (!owned && entry.requestStatus != null) KinoraColors.Accent else KinoraColors.Muted,
                maxLines = 2,
            )
        }
    }
}

// Lines of biography the header shows until it is selected.
private const val BIO_LINES = 6
