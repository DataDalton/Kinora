package com.kinora.tv.ui.home

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Text
import com.kinora.tv.core.api.ImageUrls
import com.kinora.tv.core.model.ViewerProfile
import com.kinora.tv.core.model.WatchCard
import com.kinora.tv.core.model.WatchRow
import com.kinora.tv.player.ArrivingCard
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.NavTarget
import com.kinora.tv.ui.browse.IconLabelButton
import com.kinora.tv.ui.components.Backdrop
import com.kinora.tv.ui.components.ConfirmDialog
import com.kinora.tv.ui.components.ErrorPanel
import com.kinora.tv.ui.components.KinoraButton
import com.kinora.tv.ui.components.LoadingIndicator
import com.kinora.tv.ui.components.LocalWatchChrome
import com.kinora.tv.ui.components.Notice
import com.kinora.tv.ui.components.TopSection
import com.kinora.tv.ui.components.WatchCardView
import com.kinora.tv.ui.components.WatchContentTop
import com.kinora.tv.ui.components.WatchScaffold
import com.kinora.tv.ui.components.cardShapeFor
import com.kinora.tv.ui.components.pageScroll
import com.kinora.tv.ui.components.rememberFocusMemory
import com.kinora.tv.ui.components.remembered
import com.kinora.tv.ui.components.restore
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.Overscan
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch

/** The Watch home, with a backdrop of the focused title, Play something, and the rows. */
@Composable
fun HomeScreen(viewModel: HomeViewModel, onNavigate: (NavTarget) -> Unit) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    var focused by remember { mutableStateOf<WatchCard?>(null) }
    val profile = LocalWatchChrome.current.profile
    val listState = rememberLazyListState()
    LaunchedEffect(viewModel) { viewModel.navigation.collect(onNavigate) }

    WatchScaffold(
        TopSection.Home,
        listState.pageScroll(),
        background = { FocusedBackdrop { focused } },
    ) {
        when (val rows = state.rows) {
            LoadState.Loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { LoadingIndicator() }

            is LoadState.Failed -> ErrorPanel(rows.message, onRetry = viewModel::load, modifier = Modifier.padding(top = WatchContentTop))

            is LoadState.Ready -> HomeRows(
                rows = rows.value,
                state = state,
                profile = profile,
                listState = listState,
                focused = { focused },
                onFocused = { focused = it },
                viewModel = viewModel,
            )
        }
    }
}

/** The backdrop of the focused title. It changes once the focus rests, so moving along a row loads none on the way. */
@Composable
private fun FocusedBackdrop(focused: () -> WatchCard?) {
    var rested by remember { mutableStateOf<WatchCard?>(null) }
    LaunchedEffect(Unit) {
        snapshotFlow(focused).collectLatest { card ->
            if (rested != null) delay(BACKDROP_REST_MILLIS)
            rested = card
        }
    }
    Backdrop(ImageUrls.watchImage(rested?.backdropPath ?: rested?.posterPath, ImageUrls.BACKDROP))
}

private const val BACKDROP_REST_MILLIS = 250L

/** Names a card of a row in the focus memory. */
private fun cardKey(row: HomeRow, card: WatchCard) = "${row.id}/${card.mediaType}:${card.id}"

/** Says how a card leaves the row, while one of its cards has the focus. */
@Composable
private fun HoldHint(visible: () -> Boolean) {
    if (!visible()) return
    Text(
        "Hold OK to remove",
        style = MaterialTheme.typography.bodySmall,
        color = KinoraColors.Muted,
        modifier = Modifier.padding(start = 16.dp),
    )
}

/** The home's rows. focused is read only by the line naming the focused title, so a focus move leaves the rows alone. */
@Composable
private fun HomeRows(
    rows: List<HomeRow>,
    state: HomeState,
    profile: ViewerProfile?,
    listState: LazyListState,
    focused: () -> WatchCard?,
    onFocused: (WatchCard) -> Unit,
    viewModel: HomeViewModel,
) {
    val firstCard = remember { FocusRequester() }
    val memory = rememberFocusMemory()
    val scope = rememberCoroutineScope()
    LaunchedEffect(rows.isNotEmpty()) { if (rows.isNotEmpty()) memory.restore(firstCard) }
    // The Continue Watching card whose OK is or was held, and whether it still is.
    var holding by remember { mutableStateOf<WatchCard?>(null) }
    var stillHeld by remember { mutableStateOf(false) }
    // Counts the removed cards, so each one hands the focus to the card beside it.
    var removals by remember { mutableIntStateOf(0) }
    LaunchedEffect(removals) { if (removals > 0) memory.restore(firstCard) }
    holding?.let { card ->
        val row = rows.firstOrNull { row -> row.kind == WatchRow.KIND_CONTINUE }
        ConfirmDialog(
            title = "Remove from Continue Watching?",
            message = "${card.show?.title ?: card.title} won't be marked as watched, and playing it brings it back.",
            confirmLabel = "Remove",
            onConfirm = {
                holding = null
                val index = row?.items?.indexOf(card) ?: -1
                val beside = row?.items?.let { it.getOrNull(index + 1) ?: it.getOrNull(index - 1) }
                memory.key = beside?.let { cardKey(row, it) }
                viewModel.removeFromContinue(card)
                removals++
            },
            onDismiss = { holding = null },
            takesFocus = !stillHeld,
        )
    }
    LazyColumn(
        state = listState,
        contentPadding = PaddingValues(top = WatchContentTop, bottom = Overscan.vertical + 24.dp),
        verticalArrangement = Arrangement.spacedBy(28.dp),
    ) {
        item(key = "hero") {
            val card = focused()
            Column(Modifier.padding(horizontal = Overscan.horizontal).fillMaxWidth(0.55f)) {
                Text(
                    card?.title ?: "Watch",
                    style = MaterialTheme.typography.displaySmall,
                    color = KinoraColors.Text,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
                val detailLine = listOfNotNull(card?.show?.title, card?.subtitle, card?.year?.toString()).joinToString("  ")
                if (detailLine.isNotEmpty()) {
                    Text(detailLine, style = MaterialTheme.typography.titleMedium, color = KinoraColors.Muted, maxLines = 1)
                }
                Spacer(Modifier.height(16.dp))
                blockedNotice(profile)?.let { reason ->
                    Notice(reason, LucideIcons.Clock, color = KinoraColors.Danger)
                    Spacer(Modifier.height(12.dp))
                }
                Row(horizontalArrangement = Arrangement.spacedBy(16.dp), verticalAlignment = Alignment.CenterVertically) {
                    KinoraButton(
                        text = "Play something",
                        icon = LucideIcons.Dices,
                        onClick = viewModel::playSomething,
                        enabled = state.busyAction == null,
                    )
                    if (state.busyAction == HomeViewModel.PLAY_SOMETHING) LoadingIndicator(size = 28.dp)
                    state.message?.let { Text(it, style = MaterialTheme.typography.titleSmall, color = KinoraColors.Danger) }
                }
            }
        }
        if (rows.isEmpty()) {
            item(key = "empty") {
                Text(
                    "Nothing to watch yet. Add movies, shows, anime or music in Kinora.",
                    style = MaterialTheme.typography.titleMedium,
                    color = KinoraColors.Muted,
                    modifier = Modifier.padding(horizontal = Overscan.horizontal),
                )
            }
        }
        // Downloads still on their way come first, the web's Arriving soon row above the home rows.
        if (state.arriving.isNotEmpty()) {
            item(key = "arriving") {
                Column {
                    Text(
                        "Arriving soon",
                        style = MaterialTheme.typography.headlineSmall,
                        color = KinoraColors.Text,
                        modifier = Modifier.padding(horizontal = Overscan.horizontal).padding(bottom = 10.dp),
                    )
                    LazyRow(
                        contentPadding = PaddingValues(horizontal = Overscan.horizontal, vertical = 16.dp),
                        horizontalArrangement = Arrangement.spacedBy(20.dp),
                    ) {
                        items(state.arriving, key = { "arriving:${it.hash}" }) { entry ->
                            ArrivingCard(
                                entry,
                                onClick = { viewModel.openArriving(entry) },
                                modifier = Modifier.remembered(memory, "arriving/${entry.hash}"),
                            )
                        }
                    }
                }
            }
        }
        itemsIndexed(rows, key = { _, row -> row.id }) { rowIndex, row ->
            // A focused header button brings its whole row into view, so the cards below it show too.
            val wholeRow = remember { BringIntoViewRequester() }
            val showWholeRow = Modifier.onFocusChanged { if (it.isFocused) scope.launch { wholeRow.bringIntoView() } }
            var rowFocused by remember { mutableStateOf(false) }
            val removable = row.kind == WatchRow.KIND_CONTINUE
            Column(Modifier.bringIntoViewRequester(wholeRow)) {
                Row(
                    Modifier.padding(horizontal = Overscan.horizontal).padding(bottom = 10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(row.title, style = MaterialTheme.typography.headlineSmall, color = KinoraColors.Text)
                    val page = row.pageTarget
                    if (page != null) {
                        Spacer(Modifier.width(12.dp))
                        IconLabelButton(
                            LucideIcons.ChevronRight,
                            "See all",
                            onClick = { viewModel.openPage(row) },
                            modifier = Modifier.remembered(memory, "${row.id}/page").then(showWholeRow),
                        )
                    }
                    if (row.canShuffle) {
                        Spacer(Modifier.width(8.dp))
                        IconLabelButton(
                            LucideIcons.Shuffle,
                            "Shuffle",
                            onClick = { viewModel.shuffle(row) },
                            enabled = state.busyAction == null,
                            modifier = Modifier.remembered(memory, "${row.id}/shuffle").then(showWholeRow),
                        )
                    }
                    if (state.busyAction == row.id) {
                        Spacer(Modifier.width(12.dp))
                        LoadingIndicator(size = 24.dp)
                    }
                    if (removable) HoldHint { rowFocused }
                }
                LazyRow(
                    contentPadding = PaddingValues(horizontal = Overscan.horizontal, vertical = 16.dp),
                    horizontalArrangement = Arrangement.spacedBy(20.dp),
                    modifier = Modifier.onFocusChanged { rowFocused = it.hasFocus },
                ) {
                    itemsIndexed(row.items, key = { _, card -> "${card.mediaType}:${card.id}" }) { index, card ->
                        var modifier = Modifier.remembered(memory, cardKey(row, card)).onFocusChanged {
                            if (it.isFocused) {
                                onFocused(card)
                                viewModel.onCardFocused(row.id, index)
                            }
                        }
                        if (rowIndex == 0 && index == 0) modifier = modifier.focusRequester(firstCard)
                        WatchCardView(
                            card = card,
                            shape = cardShapeFor(card, row.kind),
                            onClick = { viewModel.open(card, row.kind) },
                            modifier = modifier,
                            onHold = if (removable) {
                                {
                                    stillHeld = true
                                    holding = card
                                }
                            } else {
                                null
                            },
                            onHoldEnd = { stillHeld = false },
                        )
                    }
                    if (row.loadingMore) {
                        items(listOf("loading")) {
                            Box(Modifier.padding(24.dp)) { LoadingIndicator(size = 32.dp) }
                        }
                    }
                }
            }
        }
    }
}
