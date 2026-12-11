package com.kinora.tv.ui.search

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.tv.material3.ClickableSurfaceDefaults
import androidx.tv.material3.Icon
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Surface
import androidx.tv.material3.Text
import com.kinora.tv.core.api.ImageUrls
import com.kinora.tv.core.model.MediaTypes
import com.kinora.tv.core.model.RequestableResult
import com.kinora.tv.ui.NavTarget
import com.kinora.tv.ui.browse.ChipButton
import com.kinora.tv.ui.components.LoadingIndicator
import com.kinora.tv.ui.components.RemoteImage
import com.kinora.tv.ui.components.TopSection
import com.kinora.tv.ui.components.TvTextField
import com.kinora.tv.ui.components.WatchCardView
import com.kinora.tv.ui.components.WatchContentTop
import com.kinora.tv.ui.components.WatchScaffold
import com.kinora.tv.ui.components.cardShapeFor
import com.kinora.tv.ui.components.focusBorder
import com.kinora.tv.ui.components.pageScroll
import com.kinora.tv.ui.components.tryRequestFocus
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.Overscan

/** Search with the library matches first and then titles the user may request. */
@Composable
fun SearchScreen(viewModel: SearchViewModel, onNavigate: (NavTarget) -> Unit) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    val fieldFocus = remember { FocusRequester() }
    val listState = rememberLazyListState()
    LaunchedEffect(viewModel) { viewModel.navigation.collect(onNavigate) }
    LaunchedEffect(Unit) { fieldFocus.tryRequestFocus() }

    WatchScaffold(TopSection.Search, listState.pageScroll()) {
        LazyColumn(
            Modifier.fillMaxSize(),
            state = listState,
            contentPadding = PaddingValues(top = WatchContentTop, bottom = Overscan.vertical + 24.dp),
            verticalArrangement = Arrangement.spacedBy(24.dp),
        ) {
            item(key = "bar") {
                Column(Modifier.padding(horizontal = Overscan.horizontal)) {
                    TvTextField(
                        value = state.query,
                        onValueChange = viewModel::setQuery,
                        placeholder = "Search movies, shows, anime and music",
                        icon = LucideIcons.Search,
                        imeAction = ImeAction.Search,
                        onDone = viewModel::searchNow,
                        surfaceFocusRequester = fieldFocus,
                        startEditing = state.query.isEmpty(),
                    )
                    Spacer(Modifier.height(14.dp))
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        SearchViewModel.typeChips.forEach { (type, label) ->
                            ChipButton(label, icon = typeIcon(type), accent = state.type == type, onClick = { viewModel.setType(type) })
                        }
                    }
                    if (state.query.trim().length < SearchViewModel.MIN_QUERY_LENGTH) {
                        Spacer(Modifier.height(16.dp))
                        Text("Type at least two letters to search.", style = MaterialTheme.typography.titleMedium, color = KinoraColors.Muted)
                    }
                    if (state.searching) {
                        Spacer(Modifier.height(16.dp))
                        LoadingIndicator(size = 32.dp)
                    }
                    state.error?.let {
                        Spacer(Modifier.height(12.dp))
                        Text(it, style = MaterialTheme.typography.titleSmall, color = KinoraColors.Danger)
                    }
                }
            }
            if (state.searched && state.library.isEmpty()) {
                item(key = "noLibrary") {
                    Column(Modifier.padding(horizontal = Overscan.horizontal)) {
                        Text("In your library", style = MaterialTheme.typography.headlineSmall, color = KinoraColors.Text)
                        Spacer(Modifier.height(8.dp))
                        Text(
                            "Nothing in the library matches “${state.query.trim()}”.",
                            style = MaterialTheme.typography.titleMedium,
                            color = KinoraColors.Muted,
                        )
                    }
                }
            }
            if (state.library.isNotEmpty()) {
                item(key = "library") {
                    Section("In your library") {
                        items(state.library, key = { "${it.mediaType}:${it.id}" }) { card ->
                            WatchCardView(card, cardShapeFor(card, null), onClick = { viewModel.open(card) })
                        }
                    }
                }
            }
            if (state.requestable.isNotEmpty()) {
                item(key = "requestable") {
                    Section("Not in your library yet") {
                        items(state.requestable, key = { SearchViewModel.keyOf(it) }) { result ->
                            RequestTile(result, SearchViewModel.keyOf(result) in state.requesting) { viewModel.request(result) }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun Section(title: String, content: LazyListScope.() -> Unit) {
    Column {
        Text(
            title,
            style = MaterialTheme.typography.headlineSmall,
            color = KinoraColors.Text,
            modifier = Modifier.padding(horizontal = Overscan.horizontal).padding(bottom = 10.dp),
        )
        LazyRow(
            contentPadding = PaddingValues(horizontal = Overscan.horizontal, vertical = 16.dp),
            horizontalArrangement = Arrangement.spacedBy(20.dp),
            content = content,
        )
    }
}

/** A title that is not in the library. Selecting it sends a request, the label shows the latest request. */
@Composable
private fun RequestTile(result: RequestableResult, sending: Boolean, onRequest: () -> Unit) {
    val shape = RoundedCornerShape(10.dp)
    val square = result.mediaType == MediaTypes.ALBUM
    val canRequest = result.canRequestAgain()
    Column(Modifier.width(if (square) 160.dp else 140.dp)) {
        Surface(
            onClick = onRequest,
            enabled = canRequest && !sending,
            shape = ClickableSurfaceDefaults.shape(shape),
            border = focusBorder(shape),
            scale = ClickableSurfaceDefaults.scale(focusedScale = 1.08f),
            colors = ClickableSurfaceDefaults.colors(containerColor = KinoraColors.SurfaceRaised),
            modifier = Modifier.fillMaxWidth().aspectRatio(if (square) 1f else 2f / 3f),
        ) {
            RemoteImage(ImageUrls.watchImage(result.posterPath, ImageUrls.POSTER), result.title, Modifier.fillMaxSize())
            Icon(
                if (canRequest) LucideIcons.Plus else LucideIcons.Clock,
                contentDescription = null,
                tint = KinoraColors.Text,
                modifier = Modifier.align(Alignment.TopEnd).padding(8.dp),
            )
        }
        Text(
            result.title,
            style = MaterialTheme.typography.titleSmall,
            color = KinoraColors.Text,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(top = 8.dp),
        )
        val label = if (sending) "Sending request" else SearchViewModel.requestLabel(result.requestStatus)
        Text(
            label ?: listOfNotNull(result.year?.toString(), "Select to request").joinToString("  "),
            style = MaterialTheme.typography.bodySmall,
            color = if (label != null) KinoraColors.Accent else KinoraColors.Muted,
            maxLines = 2,
        )
    }
}

/** The icon of each type chip, the web chip icons. */
private fun typeIcon(type: String?): ImageVector = when (type) {
    "movie" -> LucideIcons.Film
    "show" -> LucideIcons.Tv
    "anime" -> LucideIcons.Sparkles
    "music" -> LucideIcons.Music
    else -> LucideIcons.LayoutGrid
}
