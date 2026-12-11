package com.kinora.tv.ui.discovery

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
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
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.tv.material3.Icon
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Text
import com.kinora.tv.core.api.ImageUrls
import com.kinora.tv.core.api.KinoraApi
import com.kinora.tv.core.model.Bookmark
import com.kinora.tv.core.model.FrameMoment
import com.kinora.tv.core.model.MediaTypes
import com.kinora.tv.core.playback.resolveServerLink
import com.kinora.tv.player.PlayerRequest
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.NavTarget
import com.kinora.tv.ui.components.EmptyState
import com.kinora.tv.ui.components.FocusMemory
import com.kinora.tv.ui.components.KinoraButton
import com.kinora.tv.ui.components.LoadingIndicator
import com.kinora.tv.ui.components.PageHeader
import com.kinora.tv.ui.components.SectionHeading
import com.kinora.tv.ui.components.TopSection
import com.kinora.tv.ui.components.TvTextField
import com.kinora.tv.ui.components.WatchContentTop
import com.kinora.tv.ui.components.WatchDates
import com.kinora.tv.ui.components.WatchScaffold
import com.kinora.tv.ui.components.pageScroll
import com.kinora.tv.ui.components.rememberFocusMemory
import com.kinora.tv.ui.components.rememberServer
import com.kinora.tv.ui.components.remembered
import com.kinora.tv.ui.components.restore
import com.kinora.tv.ui.components.timecode
import com.kinora.tv.ui.describeError
import com.kinora.tv.ui.icons.LucideIcons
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

/** The bookmarks of one title or series, in the order of its newest bookmark. */
data class BookmarkGroup(val key: String, val title: String, val series: Boolean, val bookmarks: List<Bookmark>)

data class BookmarksState(
    val bookmarks: LoadState<List<Bookmark>> = LoadState.Loading,
    val more: Boolean = false,
    val pages: Int = 1,
    val frames: Map<Long, String> = emptyMap(),
    val busy: Set<Long> = emptySet(),
    val editing: Long? = null,
    val message: String? = null,
)

/** Bookmarks, the moments saved from the player, newest first. */
class BookmarksViewModel(private val api: KinoraApi) : ViewModel() {
    private val state = MutableStateFlow(BookmarksState())
    val uiState: StateFlow<BookmarksState> = state.asStateFlow()
    private val targets = Channel<NavTarget>(Channel.BUFFERED)
    val navigation: Flow<NavTarget> = targets.receiveAsFlow()

    init {
        load()
    }

    /** Reads the newest bookmarks, a page more for each Show more. */
    fun load() {
        viewModelScope.launch {
            try {
                val page = api.recentBookmarks(0, PAGE_SIZE * state.value.pages)
                state.update { it.copy(bookmarks = LoadState.Ready(page.bookmarks), more = page.more) }
                loadFrames(page.bookmarks)
            } catch (error: IOException) {
                if (state.value.bookmarks !is LoadState.Ready) {
                    state.update { it.copy(bookmarks = LoadState.Failed(describeError(error, "The bookmarks could not be read."))) }
                }
            }
        }
    }

    fun showMore() {
        state.update { it.copy(pages = it.pages + 1) }
        load()
    }

    private suspend fun loadFrames(bookmarks: List<Bookmark>) {
        val missing = bookmarks.filter { it.id !in state.value.frames }.take(MAX_FRAMES)
        if (missing.isEmpty()) return
        try {
            val links = api.frames(missing.map { FrameMoment(it.mediaType, it.mediaId, it.position.toLong().toDouble()) })
            val found = missing.zip(links).mapNotNull { (bookmark, link) -> link?.let { bookmark.id to it } }
            state.update { it.copy(frames = it.frames + found) }
        } catch (_: IOException) {
            // The stills stay.
        }
    }

    fun play(bookmark: Bookmark) {
        targets.trySend(NavTarget.Play(PlayerRequest(bookmark.mediaType, bookmark.mediaId, bookmark.position.toLong().toDouble())))
    }

    fun edit(bookmark: Bookmark?) = state.update { it.copy(editing = bookmark?.id, message = null) }

    fun saveNote(bookmark: Bookmark, note: String) = change(bookmark) {
        val changed = api.setBookmarkNote(bookmark.id, note.trim().ifEmpty { null })
        replace { if (it.id == bookmark.id) it.copy(note = changed.note) else it }
        state.update { it.copy(editing = null) }
    }

    fun remove(bookmark: Bookmark) = change(bookmark) {
        api.deleteBookmark(bookmark.id)
        replace { if (it.id == bookmark.id) null else it }
    }

    private fun replace(transform: (Bookmark) -> Bookmark?) = state.update { current ->
        val list = (current.bookmarks as? LoadState.Ready)?.value.orEmpty().mapNotNull(transform)
        current.copy(bookmarks = LoadState.Ready(list))
    }

    private fun change(bookmark: Bookmark, action: suspend () -> Unit) {
        if (bookmark.id in state.value.busy) return
        state.update { it.copy(busy = it.busy + bookmark.id, message = null) }
        viewModelScope.launch {
            try {
                action()
            } catch (error: IOException) {
                state.update { it.copy(message = describeError(error, "The bookmark could not be changed.")) }
            } finally {
                state.update { it.copy(busy = it.busy - bookmark.id) }
            }
        }
    }

    companion object {
        const val PAGE_SIZE = 50
        const val MAX_FRAMES = 60


        /** Groups bookmarks by series, else by title, in the order of each group's newest bookmark. */
        fun groups(bookmarks: List<Bookmark>): List<BookmarkGroup> = bookmarks
            .groupBy { it.showTitle?.let { show -> "show:$show" } ?: "${it.mediaType}:${it.mediaId}" }
            .map { (key, list) ->
                val first = list.first()
                BookmarkGroup(key, first.showTitle ?: first.title ?: "Untitled", first.showTitle != null, list)
            }

        fun heading(bookmark: Bookmark): String {
            val title = bookmark.title ?: "Untitled"
            return if (bookmark.episodeCode != null && bookmark.mediaType != MediaTypes.MOVIE) "${bookmark.episodeCode} · $title" else title
        }

        fun savedLine(bookmark: Bookmark): String {
            val saved = WatchDates.instant(bookmark.createdAt)?.let { WatchDates.formatInstant(it, "MMM d, yyyy") }
            return listOfNotNull(timecode(bookmark.position), saved?.let { "Saved $it" }).joinToString(" · ")
        }
    }
}

/** Bookmarks, the web page for the remote, one row of moments for each title or series. */
@Composable
fun BookmarksScreen(viewModel: BookmarksViewModel, onNavigate: (NavTarget) -> Unit) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    val listState = rememberLazyListState()
    val memory = rememberFocusMemory()
    val first = remember { FocusRequester() }
    LaunchedEffect(viewModel) { viewModel.navigation.collect(onNavigate) }
    val ready = state.bookmarks is LoadState.Ready
    LaunchedEffect(ready) { if (ready) memory.restore(first) }
    val bookmarks = (state.bookmarks as? LoadState.Ready)?.value.orEmpty()
    val groups = BookmarksViewModel.groups(bookmarks)

    WatchScaffold(TopSection.Bookmarks, listState.pageScroll()) {
        LazyColumn(
            state = listState,
            contentPadding = PaddingValues(top = WatchContentTop + 8.dp, bottom = Overscan.vertical + 24.dp),
            verticalArrangement = Arrangement.spacedBy(24.dp),
            modifier = Modifier.fillMaxSize(),
        ) {
            item(key = "header") {
                val chips = if (bookmarks.isEmpty()) {
                    emptyList()
                } else {
                    val count = if (bookmarks.size == 1) "1 bookmark" else "${bookmarks.size}${if (state.more) "+" else ""} bookmarks"
                    listOf(count, if (groups.size == 1) "1 title" else "${groups.size} titles")
                }
                PageHeader(
                    LucideIcons.BookMarked,
                    "Bookmarks",
                    "Moments saved from the player, ready to jump back to.",
                    Modifier.padding(horizontal = Overscan.horizontal),
                    chips,
                )
            }
            state.message?.let { message ->
                item(key = "message") {
                    Text(
                        message,
                        style = MaterialTheme.typography.titleSmall,
                        color = KinoraColors.Danger,
                        modifier = Modifier.padding(horizontal = Overscan.horizontal),
                    )
                }
            }
            when (val loaded = state.bookmarks) {
                LoadState.Loading -> item(key = "loading") {
                    Box(Modifier.fillMaxWidth().padding(32.dp), contentAlignment = Alignment.Center) { LoadingIndicator() }
                }

                is LoadState.Failed -> item(key = "failed") {
                    Text(
                        loaded.message,
                        style = MaterialTheme.typography.titleMedium,
                        color = KinoraColors.Danger,
                        modifier = Modifier.padding(horizontal = Overscan.horizontal),
                    )
                }

                is LoadState.Ready -> if (groups.isEmpty()) {
                    item(key = "empty") {
                        EmptyState(
                            LucideIcons.BookMarked,
                            "No bookmarks yet",
                            "Save a moment from the player with the bookmark button, with a note if you like, and it shows here to jump back to.",
                            Modifier.padding(horizontal = Overscan.horizontal),
                            actions = listOf(
                                "Browse" to { onNavigate(NavTarget.Section(TopSection.Home)) },
                                "Search" to { onNavigate(NavTarget.Section(TopSection.Search)) },
                            ),
                            firstAction = first,
                        )
                    }
                } else {
                    groups.forEachIndexed { groupIndex, group ->
                        item(key = group.key) {
                            Column {
                                SectionHeading(
                                    if (group.series) LucideIcons.Tv else LucideIcons.Film,
                                    group.title,
                                    group.bookmarks.size,
                                    Modifier.padding(horizontal = Overscan.horizontal),
                                )
                                LazyRow(
                                    contentPadding = PaddingValues(horizontal = Overscan.horizontal, vertical = 8.dp),
                                    horizontalArrangement = Arrangement.spacedBy(20.dp),
                                ) {
                                    items(group.bookmarks, key = { it.id }) { bookmark ->
                                        BookmarkCard(
                                            bookmark,
                                            state,
                                            viewModel,
                                            memory,
                                            if (groupIndex == 0 && bookmark == group.bookmarks.first()) first else null,
                                        )
                                    }
                                }
                            }
                        }
                    }
                    if (state.more) {
                        item(key = "more") {
                            Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                                KinoraButton("Show more", onClick = viewModel::showMore, modifier = Modifier.remembered(memory, "more"))
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun BookmarkCard(bookmark: Bookmark, state: BookmarksState, viewModel: BookmarksViewModel, memory: FocusMemory, first: FocusRequester?) {
    val server = rememberServer()
    val busy = bookmark.id in state.busy
    Column(Modifier.width(CARD_WIDTH)) {
        Box(Modifier.fillMaxWidth().aspectRatio(16f / 9f).clip(RoundedCornerShape(10.dp))) {
            val frame = state.frames[bookmark.id]?.let { link -> server?.let { resolveServerLink(it, link)?.toString() } }
            MomentPicture(ImageUrls.watchImage(bookmark.imagePath, ImageUrls.STILL), frame, bookmark.title)
            Icon(LucideIcons.Play, contentDescription = null, tint = Color.White, modifier = Modifier.align(Alignment.Center).size(30.dp))
            TimeChip(LucideIcons.BookMarked, timecode(bookmark.position), Modifier.align(Alignment.BottomStart).padding(8.dp))
        }
        Spacer(Modifier.height(8.dp))
        Text(
            BookmarksViewModel.heading(bookmark),
            style = MaterialTheme.typography.titleSmall,
            color = KinoraColors.Text,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
        Text(BookmarksViewModel.savedLine(bookmark), style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted)
        bookmark.note?.let {
            Text("“$it”", style = MaterialTheme.typography.bodyMedium, color = KinoraColors.Text, maxLines = 3, overflow = TextOverflow.Ellipsis)
        }
        Spacer(Modifier.height(8.dp))
        if (state.editing == bookmark.id) {
            var note by remember { mutableStateOf(bookmark.note.orEmpty()) }
            TvTextField(
                value = note,
                onValueChange = { note = it.take(MAX_NOTE) },
                placeholder = "Bookmark note",
                startEditing = true,
                onDone = { viewModel.saveNote(bookmark, note) },
                modifier = Modifier.remembered(memory, "note:${bookmark.id}"),
            )
            Spacer(Modifier.height(8.dp))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                KinoraButton("Save", onClick = { viewModel.saveNote(bookmark, note) }, primary = true, enabled = !busy)
                KinoraButton("Cancel", onClick = { viewModel.edit(null) })
            }
        } else {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                KinoraButton(
                    "Play from here",
                    onClick = { viewModel.play(bookmark) },
                    icon = LucideIcons.Play,
                    primary = true,
                    modifier = Modifier
                        .remembered(memory, "play:${bookmark.id}")
                        .then(if (first != null) Modifier.focusRequester(first) else Modifier),
                )
                KinoraButton(
                    if (bookmark.note == null) "Add a note" else "Edit note",
                    onClick = { viewModel.edit(bookmark) },
                    icon = LucideIcons.Pencil,
                    modifier = Modifier.remembered(memory, "edit:${bookmark.id}"),
                )
            }
            Spacer(Modifier.height(8.dp))
            KinoraButton(
                "Remove",
                onClick = { viewModel.remove(bookmark) },
                icon = LucideIcons.Trash2,
                enabled = !busy,
                modifier = Modifier.remembered(memory, "remove:${bookmark.id}"),
            )
        }
    }
}

private val CARD_WIDTH = 300.dp

// The longest note the server keeps.
private const val MAX_NOTE = 500
