package com.kinora.tv.ui.collections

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
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Color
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
import com.kinora.tv.core.model.RandomScopes
import com.kinora.tv.core.model.WatchCollection
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.NavTarget
import com.kinora.tv.ui.components.CardShape
import com.kinora.tv.ui.components.ErrorPanel
import com.kinora.tv.ui.components.KinoraButton
import com.kinora.tv.ui.components.LoadingIndicator
import com.kinora.tv.ui.components.RemoteImage
import com.kinora.tv.ui.components.TopSection
import com.kinora.tv.ui.components.WatchCardView
import com.kinora.tv.ui.components.WatchContentTop
import com.kinora.tv.ui.components.WatchScaffold
import com.kinora.tv.ui.components.focusBorder
import com.kinora.tv.ui.components.pageScroll
import com.kinora.tv.ui.components.rememberFocusMemory
import com.kinora.tv.ui.components.remembered
import com.kinora.tv.ui.components.restore
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.Overscan

@Composable
fun CollectionsScreen(viewModel: CollectionsViewModel, onOpen: (Long) -> Unit) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    val gridState = rememberLazyGridState()
    WatchScaffold(TopSection.Collections, gridState.pageScroll()) {
        when (val collections = state) {
            LoadState.Loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { LoadingIndicator() }

            is LoadState.Failed -> ErrorPanel(collections.message, onRetry = viewModel::load, modifier = Modifier.padding(top = WatchContentTop))

            is LoadState.Ready -> if (collections.value.isEmpty()) {
                Text(
                    "No collections yet.",
                    style = MaterialTheme.typography.titleMedium,
                    color = KinoraColors.Muted,
                    modifier = Modifier.padding(horizontal = Overscan.horizontal).padding(top = WatchContentTop),
                )
            } else {
                val first = remember { FocusRequester() }
                val memory = rememberFocusMemory()
                LaunchedEffect(Unit) { memory.restore(first) }
                LazyVerticalGrid(
                    columns = GridCells.Fixed(COLLECTION_COLUMNS),
                    state = gridState,
                    contentPadding = PaddingValues(
                        start = Overscan.horizontal,
                        end = Overscan.horizontal,
                        top = WatchContentTop + 8.dp,
                        bottom = Overscan.vertical + 16.dp,
                    ),
                    horizontalArrangement = Arrangement.spacedBy(24.dp),
                    verticalArrangement = Arrangement.spacedBy(28.dp),
                ) {
                    itemsIndexed(collections.value, key = { _, entry -> entry.id }) { index, collection ->
                        CollectionTile(
                            collection,
                            onClick = { onOpen(collection.id) },
                            modifier = Modifier
                                .remembered(memory, "${collection.id}")
                                .then(if (index == 0) Modifier.focusRequester(first) else Modifier),
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun CollectionTile(collection: WatchCollection, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val shape = RoundedCornerShape(10.dp)
    Column(modifier) {
        Surface(
            onClick = onClick,
            shape = ClickableSurfaceDefaults.shape(shape),
            border = focusBorder(shape),
            scale = ClickableSurfaceDefaults.scale(focusedScale = 1.06f),
            colors = ClickableSurfaceDefaults.colors(containerColor = KinoraColors.SurfaceRaised),
            modifier = Modifier.fillMaxWidth().aspectRatio(16f / 9f),
        ) {
            RemoteImage(
                ImageUrls.watchImage(collection.backdropPath ?: collection.posterPath, ImageUrls.STILL),
                collection.name,
                Modifier.fillMaxSize(),
            )
            if (collection.pinned) {
                Icon(
                    LucideIcons.Pin,
                    contentDescription = "Pinned to home",
                    tint = Color.White,
                    modifier = Modifier.align(Alignment.TopEnd).padding(8.dp).size(22.dp),
                )
            }
        }
        Text(
            collection.name,
            style = MaterialTheme.typography.titleSmall,
            color = KinoraColors.Text,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(top = 8.dp),
        )
        Text(
            if (collection.itemCount == 1) "1 title" else "${collection.itemCount} titles",
            style = MaterialTheme.typography.bodySmall,
            color = KinoraColors.Muted,
        )
    }
}

@Composable
fun CollectionScreen(viewModel: CollectionViewModel, onNavigate: (NavTarget) -> Unit) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    LaunchedEffect(viewModel) { viewModel.navigation.collect(onNavigate) }
    val shuffleFocus = remember { FocusRequester() }
    val gridState = rememberLazyGridState()
    val memory = rememberFocusMemory()
    WatchScaffold(null, gridState.pageScroll()) {
        when (val items = state.items) {
            LoadState.Loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { LoadingIndicator() }

            is LoadState.Failed -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                ErrorPanel(items.message, onRetry = viewModel::load)
            }

            is LoadState.Ready -> {
                LaunchedEffect(Unit) { memory.restore(shuffleFocus) }
                LazyVerticalGrid(
                    columns = GridCells.Adaptive(CardShape.Poster.width),
                    state = gridState,
                    contentPadding = PaddingValues(
                        start = Overscan.horizontal,
                        end = Overscan.horizontal,
                        top = WatchContentTop + 8.dp,
                        bottom = Overscan.vertical + 8.dp,
                    ),
                    horizontalArrangement = Arrangement.spacedBy(20.dp),
                    verticalArrangement = Arrangement.spacedBy(24.dp),
                    modifier = Modifier.fillMaxSize(),
                ) {
                    item(key = "header", span = { GridItemSpan(maxLineSpan) }) {
                        val collection = state.collection
                        Column {
                            Text(collection?.name.orEmpty(), style = MaterialTheme.typography.displaySmall, color = KinoraColors.Text)
                            collection?.description?.let {
                                Text(it, style = MaterialTheme.typography.bodyLarge, color = KinoraColors.Muted, maxLines = 3)
                            }
                            Spacer(Modifier.height(16.dp))
                            Row(horizontalArrangement = Arrangement.spacedBy(14.dp), verticalAlignment = Alignment.CenterVertically) {
                                KinoraButton(
                                    "Shuffle",
                                    icon = LucideIcons.Shuffle,
                                    onClick = viewModel::shuffle,
                                    enabled = !state.busy,
                                    primary = true,
                                    modifier = Modifier.focusRequester(shuffleFocus).remembered(memory, "shuffle"),
                                )
                                if (items.value.any { it.mediaType in PICKABLE_TYPES }) {
                                    KinoraButton(
                                        "Pick something",
                                        icon = LucideIcons.Dices,
                                        onClick = {
                                            onNavigate(NavTarget.Picker(scope = RandomScopes.COLLECTION, value = viewModel.id.toString()))
                                        },
                                        modifier = Modifier.remembered(memory, "pick"),
                                    )
                                }
                                if (collection != null) {
                                    KinoraButton(
                                        if (collection.pinned) "Unpin from home" else "Pin to home",
                                        icon = if (collection.pinned) LucideIcons.PinOff else LucideIcons.Pin,
                                        onClick = viewModel::togglePin,
                                        enabled = !state.busy,
                                    )
                                }
                                state.message?.let { Text(it, style = MaterialTheme.typography.titleSmall, color = KinoraColors.Danger) }
                            }
                        }
                    }
                    itemsIndexed(items.value, key = { _, card -> "${card.mediaType}:${card.id}" }) { index, card ->
                        WatchCardView(
                            card,
                            CardShape.Poster,
                            onClick = { viewModel.open(card) },
                            modifier = Modifier
                                .remembered(memory, "${card.mediaType}:${card.id}")
                                .onFocusChanged { if (it.isFocused) viewModel.onCardFocused(index) },
                        )
                    }
                    if (state.loadingMore) {
                        item(key = "more", span = { GridItemSpan(maxLineSpan) }) {
                            Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) { LoadingIndicator(size = 32.dp) }
                        }
                    }
                }
            }
        }
    }
}

private const val COLLECTION_COLUMNS = 4

// Card types the picker can pick from, as the web collection page checks before offering Pick something.
private val PICKABLE_TYPES = setOf(
    MediaTypes.MOVIE,
    MediaTypes.SHOW,
    MediaTypes.ANIME,
    MediaTypes.EPISODE,
    MediaTypes.ANIME_EPISODE,
)
