package com.kinora.tv.ui.components

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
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
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Popup
import androidx.compose.ui.window.PopupProperties
import androidx.tv.material3.Border
import androidx.tv.material3.Button
import androidx.tv.material3.ButtonDefaults
import androidx.tv.material3.ClickableSurfaceDefaults
import androidx.tv.material3.Icon
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Surface
import androidx.tv.material3.Text
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors

private val chipShape = RoundedCornerShape(50)
private val boxShape = RoundedCornerShape(10.dp)

/** The header of a Watch page, an icon badge beside the title and its description, with stat chips on the right. */
@Composable
fun PageHeader(icon: ImageVector, title: String, description: String?, modifier: Modifier = Modifier, chips: List<String> = emptyList()) {
    Row(modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Box(
            Modifier.size(48.dp).background(KinoraColors.Accent.copy(alpha = 0.18f), RoundedCornerShape(12.dp)),
            contentAlignment = Alignment.Center,
        ) {
            Icon(icon, contentDescription = null, tint = KinoraColors.Accent, modifier = Modifier.size(24.dp))
        }
        Spacer(Modifier.width(16.dp))
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.headlineMedium, color = KinoraColors.Text)
            description?.let {
                Text(it, style = MaterialTheme.typography.bodyMedium, color = KinoraColors.Muted, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) { chips.forEach { StatChip(it) } }
    }
}

/** A small rounded label, such as 3 saved. */
@Composable
fun StatChip(text: String, modifier: Modifier = Modifier, color: Color = KinoraColors.Text) {
    Text(
        text,
        style = MaterialTheme.typography.labelMedium,
        color = color,
        maxLines = 1,
        modifier = modifier
            .background(KinoraColors.Surface, chipShape)
            .border(1.dp, KinoraColors.SurfaceRaised, chipShape)
            .padding(horizontal = 10.dp, vertical = 4.dp),
    )
}

/** A section heading with its icon and a count pill. */
@Composable
fun SectionHeading(icon: ImageVector, title: String, count: Int? = null, modifier: Modifier = Modifier, trailing: @Composable () -> Unit = {}) {
    Row(modifier.fillMaxWidth().padding(bottom = 10.dp), verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, contentDescription = null, tint = KinoraColors.Muted, modifier = Modifier.size(20.dp))
        Spacer(Modifier.width(10.dp))
        Text(title, style = MaterialTheme.typography.titleLarge, color = KinoraColors.Text)
        count?.let {
            Spacer(Modifier.width(10.dp))
            StatChip(it.toString(), color = KinoraColors.Muted)
        }
        Spacer(Modifier.width(16.dp))
        Row(Modifier.weight(1f), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            trailing()
        }
    }
}

/**
 * The web empty state, an icon in a circle over a title, a line of text and its actions. The
 * first action is the primary one. compact draws it as one dashed line instead.
 */
@Composable
fun EmptyState(
    icon: ImageVector,
    title: String,
    text: String?,
    modifier: Modifier = Modifier,
    compact: Boolean = false,
    actions: List<Pair<String, () -> Unit>> = emptyList(),
    firstAction: FocusRequester? = null,
) {
    if (compact) {
        Row(
            modifier
                .fillMaxWidth()
                .border(1.dp, KinoraColors.SurfaceRaised, boxShape)
                .padding(horizontal = 16.dp, vertical = 12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(icon, contentDescription = null, tint = KinoraColors.Muted, modifier = Modifier.size(20.dp))
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Text(title, style = MaterialTheme.typography.titleSmall, color = KinoraColors.Text)
                text?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted) }
            }
            actions.forEachIndexed { index, (label, action) ->
                Spacer(Modifier.width(10.dp))
                KinoraButton(
                    label,
                    onClick = action,
                    primary = index == 0,
                    modifier = if (index == 0 && firstAction != null) Modifier.focusRequester(firstAction) else Modifier,
                )
            }
        }
        return
    }
    Column(modifier.fillMaxWidth().padding(vertical = 16.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Box(Modifier.size(72.dp).background(KinoraColors.Surface, CircleShape), contentAlignment = Alignment.Center) {
            Icon(icon, contentDescription = null, tint = KinoraColors.Muted, modifier = Modifier.size(32.dp))
        }
        Spacer(Modifier.size(14.dp))
        Text(title, style = MaterialTheme.typography.headlineSmall, color = KinoraColors.Text, textAlign = TextAlign.Center)
        text?.let {
            Spacer(Modifier.size(6.dp))
            Text(
                it,
                style = MaterialTheme.typography.bodyLarge,
                color = KinoraColors.Muted,
                textAlign = TextAlign.Center,
                modifier = Modifier.widthIn(max = 560.dp),
            )
        }
        if (actions.isNotEmpty()) {
            Spacer(Modifier.size(16.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                actions.forEachIndexed { index, (label, action) ->
                    KinoraButton(
                        label,
                        onClick = action,
                        primary = index == 0,
                        modifier = if (index == 0 && firstAction != null) Modifier.focusRequester(firstAction) else Modifier,
                    )
                }
            }
        }
    }
}

/** One choice of a dropdown. */
data class DropdownOption<T>(val value: T, val label: String)

/**
 * A dropdown for the remote. The button shows the chosen option, and selecting it opens the list
 * below with the chosen option focused. Back or a choice closes the list.
 */
@Composable
fun <T> TvDropdown(
    options: List<DropdownOption<T>>,
    selected: T,
    onSelect: (T) -> Unit,
    modifier: Modifier = Modifier,
    label: String? = null,
    icon: ImageVector? = null,
    enabled: Boolean = true,
    width: Dp = 260.dp,
) {
    var open by remember { mutableStateOf(false) }
    val current = options.firstOrNull { it.value == selected }?.label ?: options.firstOrNull()?.label.orEmpty()
    Box(modifier) {
        Surface(
            onClick = { open = true },
            enabled = enabled,
            shape = ClickableSurfaceDefaults.shape(chipShape),
            scale = ClickableSurfaceDefaults.scale(focusedScale = 1f),
            border = ClickableSurfaceDefaults.border(
                border = Border(BorderStroke(1.dp, KinoraColors.SurfaceRaised), shape = chipShape),
                focusedBorder = Border(BorderStroke(3.dp, KinoraColors.Accent), shape = chipShape),
            ),
            colors = ClickableSurfaceDefaults.colors(
                containerColor = KinoraColors.Surface,
                contentColor = KinoraColors.Text,
                focusedContainerColor = KinoraColors.SurfaceRaised,
                focusedContentColor = Color.White,
            ),
        ) {
            Row(Modifier.padding(horizontal = 12.dp, vertical = 7.dp), verticalAlignment = Alignment.CenterVertically) {
                if (icon != null) {
                    Icon(icon, contentDescription = null, modifier = Modifier.size(16.dp))
                    Spacer(Modifier.width(6.dp))
                }
                if (label != null) {
                    Text("$label  ", style = MaterialTheme.typography.labelLarge, color = KinoraColors.Muted)
                }
                Text(current, style = MaterialTheme.typography.labelLarge, maxLines = 1)
                Spacer(Modifier.width(6.dp))
                Icon(LucideIcons.ChevronDown, contentDescription = null, modifier = Modifier.size(14.dp))
            }
        }
        if (open) {
            Popup(onDismissRequest = { open = false }, properties = PopupProperties(focusable = true)) {
                DropdownList(options, selected, width) { value ->
                    open = false
                    onSelect(value)
                }
            }
        }
    }
}

@Composable
private fun <T> DropdownList(options: List<DropdownOption<T>>, selected: T, width: Dp, onSelect: (T) -> Unit) {
    val chosen = remember { FocusRequester() }
    var chosenFocused by remember { mutableStateOf(false) }
    val chosenIndex = options.indexOfFirst { it.value == selected }.coerceAtLeast(0)
    LaunchedEffect(Unit) { chosen.requestFocusWhenPlaced { chosenFocused } }
    LazyColumn(
        Modifier
            .width(width)
            .heightIn(max = 300.dp)
            .background(KinoraColors.Surface, RoundedCornerShape(12.dp))
            .border(1.dp, KinoraColors.SurfaceRaised, RoundedCornerShape(12.dp)),
        contentPadding = PaddingValues(6.dp),
        state = rememberLazyListState(initialFirstVisibleItemIndex = (chosenIndex - 2).coerceAtLeast(0)),
    ) {
        itemsIndexed(options) { index, option ->
            val isChosen = index == chosenIndex
            Surface(
                onClick = { onSelect(option.value) },
                modifier = Modifier
                    .fillMaxWidth()
                    .then(if (isChosen) Modifier.focusRequester(chosen).onFocusChanged { if (it.isFocused) chosenFocused = true } else Modifier),
                shape = ClickableSurfaceDefaults.shape(RoundedCornerShape(8.dp)),
                scale = ClickableSurfaceDefaults.scale(focusedScale = 1f),
                colors = ClickableSurfaceDefaults.colors(
                    containerColor = Color.Transparent,
                    contentColor = KinoraColors.Text,
                    focusedContainerColor = Color.White,
                    focusedContentColor = Color.Black,
                ),
            ) {
                Row(Modifier.padding(horizontal = 10.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.size(18.dp)) {
                        if (isChosen) Icon(LucideIcons.Check, contentDescription = null, modifier = Modifier.size(16.dp))
                    }
                    Spacer(Modifier.width(8.dp))
                    Text(option.label, style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        }
    }
}

/** A switch row, the label with a hint below and an on or off pill, for settings forms. */
@Composable
fun SwitchRow(label: String, checked: Boolean, onChange: (Boolean) -> Unit, modifier: Modifier = Modifier, hint: String? = null) {
    Surface(
        onClick = { onChange(!checked) },
        modifier = modifier.fillMaxWidth(),
        shape = ClickableSurfaceDefaults.shape(boxShape),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1f),
        border = ClickableSurfaceDefaults.border(focusedBorder = Border(BorderStroke(3.dp, KinoraColors.Accent), shape = boxShape)),
        colors = ClickableSurfaceDefaults.colors(
            containerColor = Color.Transparent,
            contentColor = KinoraColors.Text,
            focusedContainerColor = KinoraColors.SurfaceRaised,
            focusedContentColor = KinoraColors.Text,
        ),
    ) {
        Row(Modifier.padding(horizontal = 12.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(label, style = MaterialTheme.typography.titleSmall)
                hint?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted) }
            }
            Spacer(Modifier.width(12.dp))
            Box(
                Modifier
                    .size(width = 40.dp, height = 22.dp)
                    .background(if (checked) KinoraColors.Accent else KinoraColors.SurfaceRaised, chipShape)
                    .padding(3.dp),
                contentAlignment = if (checked) Alignment.CenterEnd else Alignment.CenterStart,
            ) {
                Box(Modifier.size(16.dp).background(Color.White, CircleShape))
            }
        }
    }
}

/**
 * A confirm dialog over the page, the title, a message and the confirm button, which is red as
 * on the web. Cancel takes the focus first, so a stray press does not confirm, and Back cancels.
 * With takesFocus off it only shows, for a dialog opened while the button that opened it is held.
 */
@Composable
fun ConfirmDialog(
    title: String,
    message: String,
    confirmLabel: String,
    onConfirm: () -> Unit,
    onDismiss: () -> Unit,
    takesFocus: Boolean = true,
) {
    val cancel = remember { FocusRequester() }
    var cancelFocused by remember { mutableStateOf(false) }
    LaunchedEffect(takesFocus) { if (takesFocus) cancel.requestFocusWhenPlaced { cancelFocused } }
    Popup(alignment = Alignment.Center, onDismissRequest = onDismiss, properties = PopupProperties(focusable = takesFocus)) {
        Column(
            Modifier
                .width(440.dp)
                .background(KinoraColors.Surface, RoundedCornerShape(16.dp))
                .border(1.dp, KinoraColors.SurfaceRaised, RoundedCornerShape(16.dp))
                .padding(24.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Text(title, style = MaterialTheme.typography.headlineSmall, color = KinoraColors.Text)
            Text(message, style = MaterialTheme.typography.bodyLarge, color = KinoraColors.Muted)
            Row(Modifier.fillMaxWidth().padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(12.dp, Alignment.End)) {
                KinoraButton(
                    "Cancel",
                    onClick = onDismiss,
                    modifier = Modifier.focusRequester(cancel).onFocusChanged { if (it.isFocused) cancelFocused = true },
                )
                Button(
                    onClick = onConfirm,
                    colors = ButtonDefaults.colors(
                        containerColor = KinoraColors.Danger,
                        contentColor = Color.White,
                        focusedContainerColor = Color.White,
                        focusedContentColor = KinoraColors.Danger,
                    ),
                    contentPadding = PaddingValues(horizontal = 20.dp, vertical = 10.dp),
                ) {
                    Text(confirmLabel, style = MaterialTheme.typography.titleSmall)
                }
            }
        }
    }
}

/** Seconds as 1:02:03 or 4:05, the web timecode. */
fun timecode(seconds: Double): String {
    val total = seconds.toLong().coerceAtLeast(0)
    val hours = total / 3600
    val minutes = (total % 3600) / 60
    val secs = total % 60
    return if (hours > 0) "%d:%02d:%02d".format(hours, minutes, secs) else "%d:%02d".format(minutes, secs)
}
