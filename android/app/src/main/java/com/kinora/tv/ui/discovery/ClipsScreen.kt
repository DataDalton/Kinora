package com.kinora.tv.ui.discovery

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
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
import androidx.compose.runtime.saveable.rememberSaveable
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
import androidx.tv.material3.ClickableSurfaceDefaults
import androidx.tv.material3.Icon
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Surface
import androidx.tv.material3.Text
import com.kinora.tv.core.api.ImageUrls
import com.kinora.tv.core.api.KinoraApi
import com.kinora.tv.core.api.ServerAddress
import com.kinora.tv.core.model.Clip
import com.kinora.tv.core.model.ClipList
import com.kinora.tv.core.model.ClipPerson
import com.kinora.tv.core.model.FrameMoment
import com.kinora.tv.core.playback.resolveServerLink
import com.kinora.tv.player.PlayerRequest
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.NavTarget
import com.kinora.tv.ui.browse.ChipButton
import com.kinora.tv.ui.components.ConfirmDialog
import com.kinora.tv.ui.components.DropdownOption
import com.kinora.tv.ui.components.EmptyState
import com.kinora.tv.ui.components.FocusMemory
import com.kinora.tv.ui.components.KinoraButton
import com.kinora.tv.ui.components.LoadingIndicator
import com.kinora.tv.ui.components.PageHeader
import com.kinora.tv.ui.components.SectionHeading
import com.kinora.tv.ui.components.TopSection
import com.kinora.tv.ui.components.TvDropdown
import com.kinora.tv.ui.components.WatchContentTop
import com.kinora.tv.ui.components.WatchDates
import com.kinora.tv.ui.components.WatchScaffold
import com.kinora.tv.ui.components.focusBorder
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
import kotlin.math.roundToInt
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.io.IOException

data class ClipsState(
    val clips: LoadState<ClipList> = LoadState.Loading,
    val people: List<ClipPerson> = emptyList(),
    val frames: Map<Long, String> = emptyMap(),
    val busy: Set<Long> = emptySet(),
    val message: String? = null,
)

/** Clips, the moments cut from the player by this account and those shared with it. */
class ClipsViewModel(private val api: KinoraApi) : ViewModel() {
    private val state = MutableStateFlow(ClipsState())
    val uiState: StateFlow<ClipsState> = state.asStateFlow()
    private val targets = Channel<NavTarget>(Channel.BUFFERED)
    val navigation: Flow<NavTarget> = targets.receiveAsFlow()
    private var pollJob: Job? = null

    init {
        load()
    }

    fun load() {
        viewModelScope.launch {
            try {
                val clips = api.clips()
                state.update { it.copy(clips = LoadState.Ready(clips)) }
                loadFrames(clips.mine + clips.shared)
                pollWhileCutting()
                if (clips.canCreate && state.value.people.isEmpty()) loadPeople()
            } catch (error: IOException) {
                if (state.value.clips !is LoadState.Ready) {
                    state.update { it.copy(clips = LoadState.Failed(describeError(error, "The clips could not be read."))) }
                }
            }
        }
    }

    private suspend fun loadPeople() {
        try {
            val people = api.clipPeople().users
            state.update { it.copy(people = people) }
        } catch (_: IOException) {
            // Sharing offers nobody.
        }
    }

    /** Reads the list again every few seconds while a clip of this account is still being cut. */
    private fun pollWhileCutting() {
        val cutting = (state.value.clips as? LoadState.Ready)?.value?.mine?.any { it.queued } == true
        if (!cutting || pollJob?.isActive == true) return
        pollJob = viewModelScope.launch {
            delay(POLL_MILLIS)
            load()
        }
    }

    private suspend fun loadFrames(clips: List<Clip>) {
        val missing = clips.filter { it.id !in state.value.frames }.take(MAX_FRAMES)
        if (missing.isEmpty()) return
        try {
            val links = api.frames(missing.map { FrameMoment(it.mediaType, it.mediaId, it.start.toLong().toDouble()) })
            val found = missing.zip(links).mapNotNull { (clip, link) -> link?.let { clip.id to it } }
            state.update { it.copy(frames = it.frames + found) }
        } catch (_: IOException) {
            // The stills stay.
        }
    }

    /** Plays the title the clip was cut from, at the clip's start. */
    fun play(clip: Clip) {
        targets.trySend(NavTarget.Play(PlayerRequest(clip.mediaType, clip.mediaId, clip.start.toLong().toDouble())))
    }

    fun openLink(clip: Clip, hours: Int) = change(clip) { api.openClipLink(clip.id, hours) }

    fun endLink(clip: Clip) = change(clip) { api.endClipLink(clip.id) }

    fun share(clip: Clip, userId: Long) = change(clip) { api.shareClip(clip.id, userId) }

    fun unshare(clip: Clip, userId: Long) = change(clip) { api.unshareClip(clip.id, userId) }

    fun delete(clip: Clip) = change(clip) {
        api.deleteClip(clip.id)
        null
    }

    private fun change(clip: Clip, action: suspend () -> Clip?) {
        if (clip.id in state.value.busy) return
        state.update { it.copy(busy = it.busy + clip.id, message = null) }
        viewModelScope.launch {
            try {
                val changed = action()
                state.update { current ->
                    val list = (current.clips as? LoadState.Ready)?.value ?: return@update current
                    val mine = if (changed == null) {
                        list.mine.filterNot { it.id == clip.id }
                    } else {
                        list.mine.map { if (it.id == clip.id) changed else it }
                    }
                    current.copy(clips = LoadState.Ready(list.copy(mine = mine)))
                }
            } catch (error: IOException) {
                state.update { it.copy(message = describeError(error, "The clip could not be changed.")) }
            } finally {
                state.update { it.copy(busy = it.busy - clip.id) }
            }
        }
    }

    companion object {
        const val POLL_MILLIS = 3_000L
        const val MAX_FRAMES = 60

        val linkHours = listOf(1 to "Open for 1 hour", 24 to "Open for 1 day", 72 to "Open for 3 days", 168 to "Open for 1 week")

        fun heading(clip: Clip): String = clip.title ?: clip.itemTitle ?: "Clip"

        fun sourceLine(clip: Clip): String {
            val source = if (clip.showTitle != null) {
                listOfNotNull(clip.showTitle, clip.episodeCode, clip.itemTitle).joinToString(" · ")
            } else {
                clip.itemTitle
            }
            return listOfNotNull(source, timecode(clip.start), "${clip.duration.roundToInt()} seconds").joinToString(" · ")
        }

        fun expiry(text: String?): String? = WatchDates.instant(text)?.let { WatchDates.formatInstant(it, "MMM d, h:mm a") }
    }
}

/** Clips, the web page for the remote. The account's clips first, then the clips shared with it. */
@Composable
fun ClipsScreen(viewModel: ClipsViewModel, onNavigate: (NavTarget) -> Unit) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    val listState = rememberLazyListState()
    val memory = rememberFocusMemory()
    val first = remember { FocusRequester() }
    var deleting by remember { mutableStateOf<Clip?>(null) }
    LaunchedEffect(viewModel) { viewModel.navigation.collect(onNavigate) }
    val ready = state.clips is LoadState.Ready
    LaunchedEffect(ready) { if (ready) memory.restore(first) }

    WatchScaffold(TopSection.Clips, listState.pageScroll()) {
        val list = (state.clips as? LoadState.Ready)?.value
        LazyColumn(
            state = listState,
            contentPadding = PaddingValues(top = WatchContentTop + 8.dp, bottom = Overscan.vertical + 24.dp),
            verticalArrangement = Arrangement.spacedBy(24.dp),
            modifier = Modifier.fillMaxSize(),
        ) {
            item(key = "header") {
                val chips = list?.let {
                    listOf(
                        if (it.mine.size == 1) "1 of yours" else "${it.mine.size} of yours",
                        "${it.shared.size} shared with you",
                    )
                }.orEmpty()
                PageHeader(
                    LucideIcons.Scissors,
                    "Clips",
                    "Short moments cut from the player, to keep or share.",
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
            when (val loaded = state.clips) {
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

                is LoadState.Ready -> {
                    val clips = loaded.value
                    val mineText = if (clips.canCreate) {
                        "Cut a clip of up to ${clips.maxSeconds} seconds from the player with the scissors button."
                    } else {
                        "Your account can't make clips."
                    }
                    if (clips.mine.isEmpty() && clips.shared.isEmpty()) {
                        item(key = "empty") {
                            Column(Modifier.padding(horizontal = Overscan.horizontal), verticalArrangement = Arrangement.spacedBy(16.dp)) {
                                EmptyState(
                                    LucideIcons.Scissors,
                                    "No clips yet",
                                    "Clips you cut and clips others share with you collect here.",
                                    actions = listOf("Browse" to { onNavigate(NavTarget.Section(TopSection.Home)) }),
                                    firstAction = first,
                                )
                                Row(horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                                    InfoTile("Your clips", mineText, Modifier.weight(1f))
                                    InfoTile("Shared with you", "Nobody shared a clip with you yet.", Modifier.weight(1f))
                                }
                            }
                        }
                    } else {
                        item(key = "mine") {
                            ClipSection(
                                "Your clips",
                                clips.mine,
                                emptyTitle = "No clips of yours yet",
                                emptyText = if (clips.canCreate) mineText else NO_CLIPS_ALLOWED,
                                state = state,
                                viewModel = viewModel,
                                memory = memory,
                                first = first,
                                onDelete = { deleting = it },
                            )
                        }
                        item(key = "shared") {
                            ClipSection(
                                "Shared with you",
                                clips.shared,
                                emptyTitle = "Nothing shared yet",
                                emptyText = "Nobody shared a clip with you yet.",
                                state = state,
                                viewModel = viewModel,
                                memory = memory,
                                first = if (clips.mine.isEmpty()) first else null,
                                onDelete = { deleting = it },
                            )
                        }
                    }
                }
            }
        }
        deleting?.let { clip ->
            ConfirmDialog(
                "Delete ${ClipsViewModel.heading(clip)}?",
                "The clip and its links stop working for everyone it was shared with.",
                "Delete",
                onConfirm = {
                    deleting = null
                    viewModel.delete(clip)
                },
                onDismiss = { deleting = null },
            )
        }
    }
}

@Composable
private fun InfoTile(title: String, text: String, modifier: Modifier) {
    Column(modifier.background(KinoraColors.Surface, RoundedCornerShape(12.dp)).padding(14.dp)) {
        Text(title, style = MaterialTheme.typography.titleSmall, color = KinoraColors.Text)
        Text(text, style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted)
    }
}

@Composable
private fun ClipSection(
    title: String,
    clips: List<Clip>,
    emptyTitle: String,
    emptyText: String,
    state: ClipsState,
    viewModel: ClipsViewModel,
    memory: FocusMemory,
    first: FocusRequester?,
    onDelete: (Clip) -> Unit,
) {
    Column {
        SectionHeading(LucideIcons.Scissors, title, clips.size, Modifier.padding(horizontal = Overscan.horizontal))
        if (clips.isEmpty()) {
            EmptyState(LucideIcons.Scissors, emptyTitle, emptyText, Modifier.padding(horizontal = Overscan.horizontal), compact = true)
        } else {
            LazyRow(
                contentPadding = PaddingValues(horizontal = Overscan.horizontal, vertical = 8.dp),
                horizontalArrangement = Arrangement.spacedBy(20.dp),
            ) {
                items(clips, key = { it.id }) { clip ->
                    ClipCard(clip, state, viewModel, memory, if (clip == clips.first()) first else null, onDelete)
                }
            }
        }
    }
}

@Composable
private fun ClipCard(
    clip: Clip,
    state: ClipsState,
    viewModel: ClipsViewModel,
    memory: FocusMemory,
    first: FocusRequester?,
    onDelete: (Clip) -> Unit,
) {
    val server = rememberServer()
    val busy = clip.id in state.busy
    val shape = RoundedCornerShape(10.dp)
    var hours by rememberSaveable(clip.id) { mutableStateOf(DEFAULT_LINK_HOURS) }
    Column(Modifier.width(CARD_WIDTH), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Surface(
            onClick = { viewModel.play(clip) },
            shape = ClickableSurfaceDefaults.shape(shape),
            border = focusBorder(shape),
            scale = ClickableSurfaceDefaults.scale(focusedScale = 1.04f),
            colors = ClickableSurfaceDefaults.colors(containerColor = KinoraColors.SurfaceRaised),
            modifier = Modifier
                .fillMaxWidth()
                .aspectRatio(16f / 9f)
                .remembered(memory, "clip:${clip.id}")
                .then(if (first != null) Modifier.focusRequester(first) else Modifier),
        ) {
            val frame = state.frames[clip.id]?.let { link -> server?.let { resolveServerLink(it, link)?.toString() } }
            MomentPicture(ImageUrls.watchImage(clip.imagePath, ImageUrls.STILL), frame, ClipsViewModel.heading(clip))
            when {
                clip.queued -> Badge("Cutting, ${(clip.progress * 100).roundToInt()}%", Modifier.align(Alignment.TopStart).padding(8.dp))
                clip.failed -> Badge("Not cut", Modifier.align(Alignment.TopStart).padding(8.dp))
                else -> Icon(LucideIcons.Play, contentDescription = null, tint = Color.White, modifier = Modifier.align(Alignment.Center))
            }
            TimeChip(LucideIcons.Clock, timecode(clip.duration), Modifier.align(Alignment.BottomEnd).padding(8.dp))
        }
        Text(
            ClipsViewModel.heading(clip),
            style = MaterialTheme.typography.titleSmall,
            color = KinoraColors.Text,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
        Text(
            ClipsViewModel.sourceLine(clip),
            style = MaterialTheme.typography.bodySmall,
            color = KinoraColors.Muted,
            maxLines = 2,
            overflow = TextOverflow.Ellipsis,
        )
        if (!clip.mine && clip.owner != null) {
            Text("Shared by ${clip.owner}", style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted)
        }
        if (clip.queued) Text(
            "Cutting the clip, ${(clip.progress * 100).roundToInt()}%",
            style = MaterialTheme.typography.bodySmall,
            color = KinoraColors.Muted,
        )
        if (clip.failed) Text(clip.error ?: "The clip could not be cut.", style = MaterialTheme.typography.bodySmall, color = KinoraColors.Danger)
        if (clip.mine) {
            clip.link?.let { link ->
                val address = server?.let { ServerAddress.display(it).trimEnd('/') + link.path } ?: link.path
                Text(address, style = MaterialTheme.typography.bodySmall, color = KinoraColors.Text, maxLines = 2, overflow = TextOverflow.Ellipsis)
                ClipsViewModel.expiry(link.expiresAt)?.let {
                    Text("Anyone with the link can play the clip until $it.", style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted)
                }
            }
            if (clip.sharedWith.isNotEmpty()) {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    clip.sharedWith.forEach { person ->
                        ChipButton(
                            person.username,
                            icon = LucideIcons.X,
                            onClick = { viewModel.unshare(clip, person.id) },
                            enabled = !busy,
                            modifier = Modifier.remembered(memory, "unshare:${clip.id}:${person.id}"),
                        )
                    }
                }
            }
            if (clip.ready) {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    TvDropdown(
                        ClipsViewModel.linkHours.map { (value, label) -> DropdownOption(value, label) },
                        hours,
                        { hours = it },
                        width = 200.dp,
                        modifier = Modifier.remembered(memory, "hours:${clip.id}"),
                    )
                    KinoraButton(
                        if (clip.link == null) "Open a link" else "New link",
                        onClick = { viewModel.openLink(clip, hours) },
                        icon = LucideIcons.Link,
                        enabled = !busy,
                        modifier = Modifier.remembered(memory, "link:${clip.id}"),
                    )
                }
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (clip.link != null) {
                        KinoraButton(
                            "End the link",
                            onClick = { viewModel.endLink(clip) },
                            enabled = !busy,
                            modifier = Modifier.remembered(memory, "end:${clip.id}"),
                        )
                    }
                    val others = state.people.filter { person -> clip.sharedWith.none { it.id == person.id } }
                    if (others.isNotEmpty()) {
                        TvDropdown(
                            listOf(DropdownOption<Long?>(null, "Share with someone")) + others.map { DropdownOption<Long?>(it.id, it.username) },
                            null,
                            { userId -> userId?.let { viewModel.share(clip, it) } },
                            icon = LucideIcons.Share2,
                            width = 220.dp,
                            modifier = Modifier.remembered(memory, "share:${clip.id}"),
                        )
                    }
                }
            }
            KinoraButton(
                "Delete",
                onClick = { onDelete(clip) },
                icon = LucideIcons.Trash2,
                enabled = !busy,
                modifier = Modifier.remembered(memory, "delete:${clip.id}"),
            )
        }
    }
}

@Composable
private fun Badge(text: String, modifier: Modifier) {
    Text(
        text,
        style = MaterialTheme.typography.labelMedium,
        color = Color.White,
        modifier = modifier.background(Color.Black.copy(alpha = 0.7f), RoundedCornerShape(6.dp)).padding(horizontal = 8.dp, vertical = 3.dp),
    )
}

private val CARD_WIDTH = 300.dp
private const val DEFAULT_LINK_HOURS = 24

private const val NO_CLIPS_ALLOWED = "Your account can't make clips. Clips others share with you show below."
