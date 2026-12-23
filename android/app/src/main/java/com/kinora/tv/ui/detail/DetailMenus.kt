package com.kinora.tv.ui.detail

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.focusable
import androidx.compose.foundation.gestures.animateScrollBy
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntRect
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Popup
import androidx.compose.ui.window.PopupPositionProvider
import androidx.compose.ui.window.PopupProperties
import androidx.tv.material3.Border
import androidx.tv.material3.Button
import androidx.tv.material3.ButtonDefaults
import androidx.tv.material3.ClickableSurfaceDefaults
import androidx.tv.material3.Icon
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Surface
import androidx.tv.material3.Text
import com.kinora.tv.core.model.AnalyzedFile
import com.kinora.tv.core.model.MediaInfoFile
import com.kinora.tv.core.model.PlaylistSummary
import com.kinora.tv.core.model.WatchCollection
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.components.DropdownOption
import com.kinora.tv.ui.components.KinoraButton
import com.kinora.tv.ui.components.LoadingIndicator
import com.kinora.tv.ui.components.SwitchRow
import com.kinora.tv.ui.components.TvDropdown
import com.kinora.tv.ui.components.TvTextField
import com.kinora.tv.ui.components.WatchDates
import com.kinora.tv.ui.components.requestFocusWhenPlaced
import com.kinora.tv.ui.components.timecode
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors
import kotlinx.coroutines.launch

private val menuShape = RoundedCornerShape(12.dp)
private val itemShape = RoundedCornerShape(8.dp)
private val dialogShape = RoundedCornerShape(16.dp)

/**
 * The More button, square and as tall as the buttons beside it, with its menu opening below it,
 * or above it when the screen has no room below.
 * small draws the round episode button. The first entry takes the focus, and Back closes the menu.
 */
@Composable
fun MoreButton(
    label: String,
    open: Boolean,
    entries: List<MenuEntry>,
    onOpen: () -> Unit,
    onClose: () -> Unit,
    onSelect: (MenuEntry) -> Unit,
    modifier: Modifier = Modifier,
    small: Boolean = false,
) {
    if (entries.isEmpty()) return
    val size = if (small) 40.dp else 44.dp
    val shape = if (small) RoundedCornerShape(50) else RoundedCornerShape(10.dp)
    Box(modifier) {
        Surface(
            onClick = onOpen,
            shape = ClickableSurfaceDefaults.shape(shape),
            scale = ClickableSurfaceDefaults.scale(focusedScale = 1.05f),
            colors = ClickableSurfaceDefaults.colors(
                containerColor = KinoraColors.SurfaceRaised,
                contentColor = KinoraColors.Text,
                focusedContainerColor = Color.White,
                focusedContentColor = Color.Black,
            ),
            modifier = Modifier.size(size),
        ) {
            Icon(LucideIcons.Ellipsis, contentDescription = label, modifier = Modifier.align(Alignment.Center).size(22.dp))
        }
        if (open) {
            val gap = with(LocalDensity.current) { MENU_GAP.roundToPx() }
            Popup(
                popupPositionProvider = remember(gap) { MenuPosition(gap) },
                onDismissRequest = onClose,
                properties = PopupProperties(focusable = true),
            ) {
                MenuList(entries, onSelect)
            }
        }
    }
}

/**
 * Puts the menu under the button with its left edges lined up. A menu that would run past the
 * bottom of the screen opens above the button, and one that would run past the right edge moves left.
 */
private class MenuPosition(private val gap: Int) : PopupPositionProvider {
    override fun calculatePosition(
        anchorBounds: IntRect,
        windowSize: IntSize,
        layoutDirection: LayoutDirection,
        popupContentSize: IntSize,
    ): IntOffset {
        val below = anchorBounds.bottom + gap
        val above = anchorBounds.top - gap - popupContentSize.height
        val y = if (below + popupContentSize.height <= windowSize.height || above < 0) below else above
        val x = anchorBounds.left.coerceAtMost(windowSize.width - popupContentSize.width).coerceAtLeast(0)
        return IntOffset(x, y)
    }
}

@Composable
private fun MenuList(entries: List<MenuEntry>, onSelect: (MenuEntry) -> Unit) {
    val first = remember { FocusRequester() }
    var firstFocused by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { first.requestFocusWhenPlaced { firstFocused } }
    LazyColumn(
        Modifier
            .width(MENU_WIDTH)
            .heightIn(max = 320.dp)
            .background(KinoraColors.Surface, menuShape)
            .border(1.dp, KinoraColors.SurfaceRaised, menuShape),
        contentPadding = PaddingValues(6.dp),
    ) {
        items(entries, key = { it.key }) { entry ->
            val isFirst = entry == entries.first()
            Surface(
                onClick = { onSelect(entry) },
                modifier = Modifier
                    .fillMaxWidth()
                    .then(if (isFirst) Modifier.focusRequester(first).onFocusChanged { if (it.isFocused) firstFocused = true } else Modifier),
                shape = ClickableSurfaceDefaults.shape(itemShape),
                scale = ClickableSurfaceDefaults.scale(focusedScale = 1f),
                colors = ClickableSurfaceDefaults.colors(
                    containerColor = Color.Transparent,
                    contentColor = if (entry.danger) KinoraColors.Danger else KinoraColors.Text,
                    focusedContainerColor = Color.White,
                    focusedContentColor = if (entry.danger) KinoraColors.Danger else Color.Black,
                ),
            ) {
                Row(Modifier.padding(horizontal = 12.dp, vertical = 9.dp), verticalAlignment = Alignment.CenterVertically) {
                    Icon(entryIcon(entry.action), contentDescription = null, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(12.dp))
                    Text(entry.label, style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        }
    }
}

private fun entryIcon(action: MenuAction): ImageVector = when (action) {
    MenuAction.Collections -> LucideIcons.Library
    MenuAction.Tracks -> LucideIcons.AudioLines
    MenuAction.MediaInfo -> LucideIcons.Info
    MenuAction.Markers -> LucideIcons.ScanSearch
    MenuAction.Delete -> LucideIcons.Trash2
    MenuAction.Watched, MenuAction.MarkWatched -> LucideIcons.Eye
    MenuAction.MarkUnwatched -> LucideIcons.EyeOff
    MenuAction.PlayFromStart -> LucideIcons.RotateCcw
    MenuAction.Version -> LucideIcons.Layers
    MenuAction.Extra -> LucideIcons.Clapperboard
    MenuAction.Playlist -> LucideIcons.ListPlus
}

private val MENU_WIDTH = 300.dp
private val MENU_GAP = 6.dp

// How dark the page gets behind a dialog.
private const val DIM_ALPHA = 0.6f

/** The dialog a menu entry opened, over the page. Back closes it. */
@Composable
fun DetailDialogs(dialog: DetailDialog?, title: String, deleteTitle: String, viewModel: DetailViewModel) {
    when (dialog) {
        null -> Unit
        is DetailDialog.Info -> MediaInfoDialog(dialog, viewModel::closeDialog)
        is DetailDialog.Collections -> CollectionsDialog(dialog, title, viewModel)
        is DetailDialog.Tracks -> TracksDialog(dialog, title, viewModel)
        is DetailDialog.Delete -> DeleteDialog(dialog, title, deleteTitle, viewModel)
        is DetailDialog.Analysis -> AnalysisDialog(dialog, viewModel::closeDialog)
        is DetailDialog.EpisodeVersion -> EpisodeVersionDialog(dialog, viewModel)
        is DetailDialog.Playlists -> PlaylistsDialog(dialog, title, viewModel)
    }
}

/** The frame of the menu's dialogs, a title row with an icon over the content, centered over a dimmed page. */
@Composable
private fun DialogFrame(
    title: String,
    subtitle: String?,
    icon: ImageVector,
    onDismiss: () -> Unit,
    wide: Boolean = false,
    content: @Composable ColumnScope.() -> Unit,
) {
    Popup(alignment = Alignment.Center, onDismissRequest = onDismiss, properties = PopupProperties(focusable = true)) {
        Box(Modifier.fillMaxSize().background(Color.Black.copy(alpha = DIM_ALPHA)), contentAlignment = Alignment.Center) {
            DialogCard(title, subtitle, icon, wide, content)
        }
    }
}

@Composable
private fun DialogCard(
    title: String,
    subtitle: String?,
    icon: ImageVector,
    wide: Boolean,
    content: @Composable ColumnScope.() -> Unit,
) {
    Column(
        Modifier
            .width(if (wide) 720.dp else 480.dp)
            .heightIn(max = 480.dp)
            .background(KinoraColors.Background, dialogShape)
            .border(1.dp, KinoraColors.SurfaceRaised, dialogShape)
            .padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Row(verticalAlignment = Alignment.Top) {
            Icon(icon, contentDescription = null, tint = KinoraColors.Accent, modifier = Modifier.size(24.dp))
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Text(title, style = MaterialTheme.typography.headlineSmall, color = KinoraColors.Text)
                subtitle?.let {
                    Text(
                        it,
                        style = MaterialTheme.typography.bodyMedium,
                        color = KinoraColors.Muted,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
        }
        content()
    }
}

/** Takes the focus once the node is placed, for the control a dialog opens on. */
@Composable
private fun rememberFirstFocus(): Pair<FocusRequester, Modifier> {
    val requester = remember { FocusRequester() }
    var focused by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { requester.requestFocusWhenPlaced { focused } }
    return requester to Modifier.focusRequester(requester).onFocusChanged { if (it.hasFocus) focused = true }
}

/**
 * Long text the remote scrolls. The area takes the focus, and up and down move it by a step
 * until its end, after which the focus moves on to the buttons below.
 */
@Composable
private fun ScrollingArea(modifier: Modifier = Modifier, content: @Composable ColumnScope.() -> Unit) {
    val scroll = rememberScrollState()
    val scope = rememberCoroutineScope()
    val step = with(LocalDensity.current) { SCROLL_STEP.toPx() }
    var focused by remember { mutableStateOf(false) }
    val (_, first) = rememberFirstFocus()
    Column(
        modifier
            .then(first)
            .onFocusChanged { focused = it.isFocused }
            .onPreviewKeyEvent { event ->
                if (event.type != KeyEventType.KeyDown) return@onPreviewKeyEvent false
                when {
                    event.key == Key.DirectionDown && scroll.value < scroll.maxValue -> {
                        scope.launch { scroll.animateScrollBy(step) }
                        true
                    }

                    event.key == Key.DirectionUp && scroll.value > 0 -> {
                        scope.launch { scroll.animateScrollBy(-step) }
                        true
                    }

                    else -> false
                }
            }
            .focusable()
            .border(2.dp, if (focused) KinoraColors.Accent else Color.Transparent, RoundedCornerShape(10.dp))
            .padding(4.dp)
            .verticalScroll(scroll),
        verticalArrangement = Arrangement.spacedBy(12.dp),
        content = content,
    )
}

private val SCROLL_STEP: Dp = 120.dp

@Composable
private fun Loading() {
    Box(Modifier.fillMaxWidth().padding(vertical = 20.dp), contentAlignment = Alignment.Center) { LoadingIndicator(size = 28.dp) }
}

@Composable
private fun ErrorText(text: String) {
    Text(text, style = MaterialTheme.typography.bodyMedium, color = KinoraColors.Danger)
}

@Composable
private fun MutedText(text: String) {
    Text(text, style = MaterialTheme.typography.bodyMedium, color = KinoraColors.Muted)
}

// Media info

@Composable
private fun MediaInfoDialog(dialog: DetailDialog.Info, onClose: () -> Unit) {
    DialogFrame("Media info", dialog.title, LucideIcons.FileVideoCamera, onClose, wide = true) {
        when (val info = dialog.info) {
            LoadState.Loading -> Loading()
            is LoadState.Failed -> ErrorText(info.message)
            is LoadState.Ready -> if (info.value.files.isEmpty()) {
                MutedText("There is no file for this title yet.")
            } else {
                ScrollingArea(Modifier.weight(1f, fill = false)) {
                    info.value.files.forEachIndexed { index, file ->
                        MediaInfoFileView(file, DetailActions.versionLabel(index, info.value.files.size))
                    }
                }
            }
        }
    }
}

@Composable
private fun MediaInfoFileView(file: MediaInfoFile, label: String?) {
    Column(
        Modifier
            .fillMaxWidth()
            .border(1.dp, KinoraColors.SurfaceRaised, RoundedCornerShape(10.dp))
            .padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        label?.let { Text(it, style = MaterialTheme.typography.labelMedium, color = KinoraColors.Accent) }
        Text(file.fileName ?: "File", style = MaterialTheme.typography.titleSmall, color = KinoraColors.Text)
        if (file.badges.isNotEmpty()) {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                file.badges.forEach { OutlinedBadge(it) }
            }
        }
        DetailActions.infoRows(file).forEach { (key, value) ->
            Row {
                Text(key, style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted, modifier = Modifier.width(110.dp))
                Text(value, style = MaterialTheme.typography.bodySmall, color = KinoraColors.Text)
            }
        }
        Text("Audio tracks (${file.audioTracks.size})", style = MaterialTheme.typography.labelLarge, color = KinoraColors.Text)
        if (file.audioTracks.isEmpty()) MutedText("None")
        file.audioTracks.forEach { Text(DetailActions.audioLine(it), style = MaterialTheme.typography.bodySmall, color = KinoraColors.Text) }
        Text("Subtitle tracks (${file.subtitleTracks.size})", style = MaterialTheme.typography.labelLarge, color = KinoraColors.Text)
        if (file.subtitleTracks.isEmpty()) MutedText("None")
        file.subtitleTracks.forEach { Text(DetailActions.subtitleLine(it), style = MaterialTheme.typography.bodySmall, color = KinoraColors.Text) }
    }
}

/** A label in an outlined box, as the web shows certifications and picture and sound badges. */
@Composable
fun OutlinedBadge(text: String, modifier: Modifier = Modifier) {
    Text(
        text,
        style = MaterialTheme.typography.labelMedium,
        color = KinoraColors.Text,
        modifier = modifier
            .border(1.dp, Color.White.copy(alpha = 0.4f), RoundedCornerShape(6.dp))
            .padding(horizontal = 8.dp, vertical = 2.dp),
    )
}

// Add to collection

@Composable
private fun CollectionsDialog(dialog: DetailDialog.Collections, title: String, viewModel: DetailViewModel) {
    var name by remember { mutableStateOf("") }
    DialogFrame("Add to collection", title, LucideIcons.Library, viewModel::closeDialog) {
        val (_, first) = rememberFirstFocus()
        when (val collections = dialog.collections) {
            LoadState.Loading -> Loading()
            is LoadState.Failed -> ErrorText(collections.message)
            is LoadState.Ready -> if (collections.value.isEmpty()) {
                MutedText("No collections to add to yet. Make one below.")
            } else {
                LazyColumn(Modifier.heightIn(max = 240.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    items(collections.value, key = { it.id }) { collection ->
                        CollectionRow(
                            collection,
                            holding = collection.id in dialog.inside,
                            busy = dialog.busyId == collection.id,
                            enabled = dialog.busyId == null,
                            modifier = if (collection == collections.value.first()) first else Modifier,
                        ) { viewModel.toggleCollection(collection.id) }
                    }
                }
            }
        }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            val empty = (dialog.collections as? LoadState.Ready)?.value?.isEmpty() == true
            TvTextField(
                value = name,
                onValueChange = { name = it.take(MAX_NAME_LENGTH) },
                placeholder = "New collection name",
                modifier = Modifier.weight(1f).then(if (empty) first else Modifier),
                onDone = {
                    viewModel.createCollection(name)
                    name = ""
                },
            )
            KinoraButton(
                "Create",
                icon = LucideIcons.FolderPlus,
                primary = true,
                enabled = name.isNotBlank() && !dialog.creating,
                onClick = {
                    viewModel.createCollection(name)
                    name = ""
                },
            )
        }
        dialog.error?.let { ErrorText(it) }
    }
}

private const val MAX_NAME_LENGTH = 255

@Composable
private fun CollectionRow(
    collection: WatchCollection,
    holding: Boolean,
    busy: Boolean,
    enabled: Boolean,
    modifier: Modifier,
    onClick: () -> Unit,
) {
    Surface(
        onClick = onClick,
        enabled = enabled,
        modifier = modifier.fillMaxWidth(),
        shape = ClickableSurfaceDefaults.shape(itemShape),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1f),
        colors = ClickableSurfaceDefaults.colors(
            containerColor = Color.Transparent,
            contentColor = KinoraColors.Text,
            focusedContainerColor = Color.White,
            focusedContentColor = Color.Black,
        ),
    ) {
        Row(Modifier.padding(horizontal = 12.dp, vertical = 9.dp), verticalAlignment = Alignment.CenterVertically) {
            when {
                busy -> LoadingIndicator(size = 18.dp)
                holding -> Icon(
                    LucideIcons.Check,
                    contentDescription = "In this collection",
                    tint = KinoraColors.Accent,
                    modifier = Modifier.size(18.dp),
                )
                else -> Icon(LucideIcons.Plus, contentDescription = null, modifier = Modifier.size(18.dp))
            }
            Spacer(Modifier.width(12.dp))
            Text(
                collection.name,
                style = MaterialTheme.typography.titleSmall,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f),
            )
            Text(
                if (collection.itemCount == 1) "1 title" else "${collection.itemCount} titles",
                style = MaterialTheme.typography.labelMedium,
            )
        }
    }
}

// Add to playlist

/** The playlists the profile may change, each adding the album's songs when pressed, and a field that makes a new one. */
@Composable
private fun PlaylistsDialog(dialog: DetailDialog.Playlists, title: String, viewModel: DetailViewModel) {
    var name by remember { mutableStateOf("") }
    DialogFrame("Add to playlist", title, LucideIcons.ListMusic, viewModel::closeDialog) {
        val (_, first) = rememberFirstFocus()
        val empty = (dialog.playlists as? LoadState.Ready)?.value?.isEmpty() == true
        when (val playlists = dialog.playlists) {
            LoadState.Loading -> Loading()
            is LoadState.Failed -> ErrorText(playlists.message)
            is LoadState.Ready -> if (playlists.value.isEmpty()) {
                MutedText("No playlists to add to yet. Make one below.")
            } else {
                LazyColumn(Modifier.heightIn(max = 240.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    items(playlists.value, key = { it.id }) { playlist ->
                        PlaylistRow(
                            playlist,
                            enabled = !dialog.busy,
                            modifier = if (playlist == playlists.value.first()) first else Modifier,
                        ) { viewModel.addToPlaylist(playlist) }
                    }
                }
            }
        }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            TvTextField(
                value = name,
                onValueChange = { name = it.take(MAX_PLAYLIST_NAME_LENGTH) },
                placeholder = "New playlist name",
                modifier = Modifier.weight(1f).then(if (empty) first else Modifier),
                onDone = {
                    viewModel.createPlaylist(name)
                    name = ""
                },
            )
            KinoraButton(
                "Create",
                icon = LucideIcons.Plus,
                primary = true,
                enabled = name.isNotBlank() && !dialog.busy,
                onClick = {
                    viewModel.createPlaylist(name)
                    name = ""
                },
            )
        }
        dialog.result?.let { Text(it, style = MaterialTheme.typography.bodyMedium, color = KinoraColors.Success) }
        dialog.error?.let { ErrorText(it) }
    }
}

private const val MAX_PLAYLIST_NAME_LENGTH = 200

@Composable
private fun PlaylistRow(playlist: PlaylistSummary, enabled: Boolean, modifier: Modifier, onClick: () -> Unit) {
    Surface(
        onClick = onClick,
        enabled = enabled,
        modifier = modifier.fillMaxWidth(),
        shape = ClickableSurfaceDefaults.shape(itemShape),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1f),
        colors = ClickableSurfaceDefaults.colors(
            containerColor = Color.Transparent,
            contentColor = KinoraColors.Text,
            focusedContainerColor = Color.White,
            focusedContentColor = Color.Black,
        ),
    ) {
        Row(Modifier.padding(horizontal = 12.dp, vertical = 9.dp), verticalAlignment = Alignment.CenterVertically) {
            Icon(LucideIcons.ListMusic, contentDescription = null, modifier = Modifier.size(18.dp))
            Spacer(Modifier.width(12.dp))
            Text(
                playlist.name,
                style = MaterialTheme.typography.titleSmall,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f),
            )
            Text(DetailActions.songCount(playlist.trackCount), style = MaterialTheme.typography.labelMedium)
        }
    }
}

// Audio and subtitles

@Composable
private fun TracksDialog(dialog: DetailDialog.Tracks, title: String, viewModel: DetailViewModel) {
    DialogFrame("Audio and subtitles", title, LucideIcons.AudioLines, viewModel::closeDialog) {
        when {
            dialog.loading -> Loading()
            dialog.file == null && dialog.error != null -> ErrorText(dialog.error)
            else -> {
                val (_, first) = rememberFirstFocus()
                MutedText(
                    if (dialog.kind == "movie") {
                        "The player starts this movie with these tracks on this profile."
                    } else {
                        "The player starts every episode with these tracks on this profile. Picking a track in the player changes them too."
                    },
                )
                LabeledDropdown(
                    "Audio",
                    DetailActions.audioOptions(dialog.file, dialog.audio),
                    dialog.audio,
                    viewModel::pickAudio,
                    first,
                )
                LabeledDropdown(
                    "Subtitles",
                    DetailActions.subtitleOptions(dialog.file, dialog.subtitle, dialog.preferences),
                    dialog.subtitle,
                    viewModel::pickSubtitle,
                    Modifier,
                )
                dialog.error?.let { ErrorText(it) }
                DialogButtons(
                    confirm = "Save",
                    busy = dialog.saving,
                    onCancel = viewModel::closeDialog,
                    onConfirm = viewModel::saveTracks,
                )
            }
        }
    }
}

@Composable
private fun LabeledDropdown(label: String, options: List<TrackOption>, selected: String, onSelect: (String) -> Unit, modifier: Modifier) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(label, style = MaterialTheme.typography.labelLarge, color = KinoraColors.Text)
        TvDropdown(options.map { DropdownOption(it.value, it.label) }, selected, onSelect, modifier = modifier, width = 420.dp)
    }
}

/** Cancel and the dialog's own button on the right, Cancel first so a stray press does not confirm. */
@Composable
private fun DialogButtons(
    confirm: String,
    busy: Boolean,
    onCancel: () -> Unit,
    onConfirm: () -> Unit,
    danger: Boolean = false,
    cancelModifier: Modifier = Modifier,
) {
    Row(Modifier.fillMaxWidth().padding(top = 4.dp), horizontalArrangement = Arrangement.spacedBy(12.dp, Alignment.End)) {
        KinoraButton("Cancel", onClick = onCancel, enabled = !busy, modifier = cancelModifier)
        if (danger) {
            Button(
                onClick = onConfirm,
                enabled = !busy,
                colors = ButtonDefaults.colors(
                    containerColor = KinoraColors.Danger,
                    contentColor = Color.White,
                    focusedContainerColor = Color.White,
                    focusedContentColor = KinoraColors.Danger,
                ),
                contentPadding = PaddingValues(horizontal = 20.dp, vertical = 10.dp),
            ) {
                if (busy) LoadingIndicator(size = 18.dp) else Icon(LucideIcons.Trash2, contentDescription = null, modifier = Modifier.size(18.dp))
                Spacer(Modifier.width(10.dp))
                Text(confirm, style = MaterialTheme.typography.titleSmall)
            }
        } else {
            KinoraButton(confirm, onClick = onConfirm, enabled = !busy, primary = true)
        }
    }
}

// Delete

@Composable
private fun DeleteDialog(dialog: DetailDialog.Delete, title: String, deleteTitle: String, viewModel: DetailViewModel) {
    DialogFrame(deleteTitle, title, LucideIcons.Trash2, { if (!dialog.busy) viewModel.closeDialog() }) {
        val (_, first) = rememberFirstFocus()
        Text("$title leaves the library.", style = MaterialTheme.typography.bodyLarge, color = KinoraColors.Text)
        SwitchRow(
            "Also delete the files from disk",
            dialog.deleteFiles,
            viewModel::setDeleteFiles,
            hint = "Without this, the files stay where they are. Extras such as featurettes and trailers stay on disk either way.",
        )
        dialog.error?.let { ErrorText(it) }
        DialogButtons(
            confirm = "Delete",
            busy = dialog.busy,
            onCancel = viewModel::closeDialog,
            onConfirm = viewModel::confirmDelete,
            danger = true,
            cancelModifier = first,
        )
    }
}

// Find intro and credits

private val MARKER_NAMES = mapOf("intro" to "Intro", "recap" to "Recap", "credits" to "Credits", "preview" to "Preview")
private val SOURCE_NAMES = mapOf(
    "chapters" to "chapter names",
    "fingerprint" to "matching audio",
    "blackframes" to "black frames and silence",
    "manual" to "set by hand",
    "mesh" to "from the mesh",
)

@Composable
private fun AnalysisDialog(dialog: DetailDialog.Analysis, onClose: () -> Unit) {
    DialogFrame("Video analysis", dialog.title, LucideIcons.ScanSearch, onClose, wide = true) {
        dialog.queued?.let { queued ->
            MutedText(
                (if (queued == 1) "1 file is queued." else "$queued files are queued.") +
                    " Analysis waits while the server converts videos for viewers. Results show here as they finish.",
            )
        }
        when (val result = dialog.result) {
            LoadState.Loading -> Loading()
            is LoadState.Failed -> ErrorText(result.message)
            is LoadState.Ready -> ScrollingArea(Modifier.weight(1f, fill = false)) {
                result.value.files.forEach { AnalyzedFileView(it) }
            }
        }
    }
}

@Composable
private fun AnalyzedFileView(file: AnalyzedFile) {
    val analysis = file.analysis
    val analyzedAt = WatchDates.instant(analysis.analyzedAt)?.let { WatchDates.formatInstant(it, "MMM d, h:mm a") }
    val analysisLine = when {
        analysis.error != null -> "Analysis failed. ${analysis.error}"
        analyzedAt == null -> "Waiting for analysis"
        analysis.stale -> "Analyzed $analyzedAt, analyzing again"
        else -> "Analyzed $analyzedAt"
    }
    val thumbnailLine = when {
        file.thumbnails != null -> "Seek bar thumbnails ready, one every ${file.thumbnails!!.interval.toInt()} s"
        analysis.thumbnailsError != null -> "Thumbnails failed. ${analysis.thumbnailsError}"
        analysis.thumbnailsRequestedAt != null -> "Making thumbnails"
        else -> "No thumbnails yet"
    }
    Column(
        Modifier.fillMaxWidth().border(1.dp, KinoraColors.SurfaceRaised, RoundedCornerShape(10.dp)).padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Text(file.path.substringAfterLast('/').substringAfterLast('\\'), style = MaterialTheme.typography.titleSmall, color = KinoraColors.Text)
        Text(analysisLine, style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted)
        if (file.markers.isEmpty() && analysis.analyzedAt != null) MutedText("No intro, recap or credits found")
        file.markers.forEach { marker ->
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(
                    MARKER_NAMES[marker.kind] ?: marker.kind,
                    style = MaterialTheme.typography.labelMedium,
                    color = KinoraColors.Accent,
                    modifier = Modifier
                        .background(KinoraColors.Accent.copy(alpha = 0.2f), RoundedCornerShape(6.dp))
                        .padding(horizontal = 8.dp, vertical = 2.dp),
                )
                Text("${timecode(marker.start)} to ${timecode(marker.end)}", style = MaterialTheme.typography.bodySmall, color = KinoraColors.Text)
                val how = listOfNotNull(
                    marker.source?.let { SOURCE_NAMES[it] ?: it },
                    marker.confidence?.let { "${(it * 100).toInt()}% sure" },
                ).joinToString(", ")
                if (how.isNotEmpty()) Text(how, style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted)
            }
        }
        Text(thumbnailLine, style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted)
    }
}

// Choose version

@Composable
private fun EpisodeVersionDialog(dialog: DetailDialog.EpisodeVersion, viewModel: DetailViewModel) {
    DialogFrame("Version", dialog.title, LucideIcons.Layers, viewModel::closeDialog) {
        val (_, first) = rememberFirstFocus()
        MutedText("The picked version is remembered for every episode of this show that has one like it.")
        val choice = dialog.choice
        val options = choice.versions.map { Triple<Long?, String, String?>(it.fileId, it.label, if (it.recorded) "Library file" else null) } +
            if (choice.remembered) listOf(Triple(null, "Choose automatically", "Plays the best version this device handles")) else emptyList()
        Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
            options.forEachIndexed { index, (fileId, label, description) ->
                VersionOption(
                    label,
                    description,
                    selected = fileId != null && fileId == choice.fileId,
                    enabled = !choice.saving,
                    modifier = if (index == 0) first else Modifier,
                ) { viewModel.chooseEpisodeVersion(fileId) }
            }
        }
        choice.error?.let { ErrorText(it) }
    }
}

@Composable
private fun VersionOption(label: String, description: String?, selected: Boolean, enabled: Boolean, modifier: Modifier, onClick: () -> Unit) {
    Surface(
        onClick = onClick,
        enabled = enabled,
        modifier = modifier.fillMaxWidth(),
        shape = ClickableSurfaceDefaults.shape(itemShape),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1f),
        border = ClickableSurfaceDefaults.border(focusedBorder = Border(BorderStroke(2.dp, KinoraColors.Accent), shape = itemShape)),
        colors = ClickableSurfaceDefaults.colors(
            containerColor = Color.Transparent,
            contentColor = KinoraColors.Text,
            focusedContainerColor = KinoraColors.SurfaceRaised,
            focusedContentColor = KinoraColors.Text,
        ),
    ) {
        Row(Modifier.padding(horizontal = 12.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(label, style = MaterialTheme.typography.bodyMedium)
                description?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted) }
            }
            if (selected) Icon(LucideIcons.Check, contentDescription = "Chosen", tint = KinoraColors.Accent, modifier = Modifier.size(18.dp))
        }
    }
}
