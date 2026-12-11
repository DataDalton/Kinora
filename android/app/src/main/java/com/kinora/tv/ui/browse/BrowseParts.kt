package com.kinora.tv.ui.browse

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.tv.material3.Border
import androidx.tv.material3.ClickableSurfaceDefaults
import androidx.tv.material3.Icon
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Surface
import androidx.tv.material3.Text
import com.kinora.tv.core.model.BrowseAgeRating
import com.kinora.tv.core.model.BrowseGenre
import com.kinora.tv.core.model.BrowseSections
import com.kinora.tv.ui.components.DropdownOption
import com.kinora.tv.ui.components.LoadingIndicator
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors
import java.util.Locale

private val chipShape = RoundedCornerShape(8.dp)
private val tileShape = RoundedCornerShape(12.dp)

/**
 * A sort, filter or tab control in the style of the web Watch controls, a dark box with a thin
 * border. accent fills it with the accent color, as on toggles that are on. Focus draws the
 * accent outline the web Watch mode uses, or a white one on an accent fill so it stays visible.
 */
@Composable
fun ChipButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    icon: ImageVector? = null,
    accent: Boolean = false,
    enabled: Boolean = true,
    trailing: String? = null,
) {
    Surface(
        onClick = onClick,
        enabled = enabled,
        modifier = modifier,
        shape = ClickableSurfaceDefaults.shape(chipShape),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1f),
        border = ClickableSurfaceDefaults.border(
            border = Border(BorderStroke(1.dp, if (accent) KinoraColors.Accent else KinoraColors.SurfaceRaised), shape = chipShape),
            focusedBorder = Border(BorderStroke(3.dp, if (accent) Color.White else KinoraColors.Accent), shape = chipShape),
        ),
        colors = ClickableSurfaceDefaults.colors(
            containerColor = if (accent) KinoraColors.Accent else KinoraColors.Surface,
            contentColor = if (accent) Color.White else KinoraColors.Text,
            focusedContainerColor = if (accent) KinoraColors.Accent else KinoraColors.SurfaceRaised,
            focusedContentColor = Color.White,
        ),
    ) {
        Row(Modifier.padding(horizontal = 12.dp, vertical = 7.dp), verticalAlignment = Alignment.CenterVertically) {
            if (icon != null) {
                Icon(icon, contentDescription = null, modifier = Modifier.size(16.dp))
                Spacer(Modifier.width(6.dp))
            }
            Text(text, style = MaterialTheme.typography.labelLarge)
            if (trailing != null) {
                Spacer(Modifier.width(8.dp))
                Text(trailing, style = MaterialTheme.typography.labelLarge, color = if (accent) Color.White else KinoraColors.Muted)
            }
        }
    }
}

/**
 * A round icon button in the style of the web watch-icon-button. The web shows its label as a
 * tip on hover. On the remote the button widens to show the label beside the icon while it has
 * the focus.
 */
@Composable
fun IconLabelButton(icon: ImageVector, label: String, onClick: () -> Unit, modifier: Modifier = Modifier, enabled: Boolean = true) {
    var focused by remember { mutableStateOf(false) }
    val shape = RoundedCornerShape(50)
    Surface(
        onClick = onClick,
        enabled = enabled,
        modifier = modifier.onFocusChanged { focused = it.isFocused },
        shape = ClickableSurfaceDefaults.shape(shape),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1f),
        border = ClickableSurfaceDefaults.border(
            border = Border(BorderStroke(1.dp, Color.White.copy(alpha = 0.12f)), shape = shape),
            focusedBorder = Border(BorderStroke(3.dp, KinoraColors.Accent), shape = shape),
        ),
        colors = ClickableSurfaceDefaults.colors(
            containerColor = Color.White.copy(alpha = 0.08f),
            contentColor = KinoraColors.Text,
            focusedContainerColor = Color.White.copy(alpha = 0.2f),
            focusedContentColor = Color.White,
        ),
    ) {
        Row(
            Modifier.heightIn(min = 36.dp).padding(horizontal = if (focused) 12.dp else 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(icon, contentDescription = label, modifier = Modifier.size(20.dp))
            if (focused) {
                Spacer(Modifier.width(8.dp))
                Text(label, style = MaterialTheme.typography.labelLarge)
            }
        }
    }
}

/** A filter that is on or off. On shows a check and the accent color. */
@Composable
fun ToggleButton(text: String, on: Boolean, onClick: () -> Unit, modifier: Modifier = Modifier) {
    ChipButton(text, onClick = onClick, icon = if (on) LucideIcons.Check else null, accent = on, modifier = modifier)
}

/**
 * The page heading of the web Watch pages, the icon in a tile beside the title with how many
 * titles match under it. trailing sits at the right end, where the web page puts Shuffle.
 */
@Composable
fun BrowseTitle(title: String, icon: ImageVector, count: String?, trailing: @Composable () -> Unit = {}) {
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
        Box(Modifier.size(40.dp).background(KinoraColors.Accent.copy(alpha = 0.12f), tileShape), contentAlignment = Alignment.Center) {
            Icon(icon, contentDescription = null, tint = KinoraColors.Accent, modifier = Modifier.size(20.dp))
        }
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.headlineSmall.copy(fontWeight = FontWeight.Bold), color = KinoraColors.Text)
            count?.let { Text(it, style = MaterialTheme.typography.bodyMedium, color = KinoraColors.Muted) }
        }
        trailing()
    }
}

/**
 * Every genre of the section as a chip with its count, as the web Genres panel shows them.
 * Several can be chosen, and an item with any of them matches.
 */
@Composable
fun GenreChips(genres: List<BrowseGenre>, selected: List<String>, onToggle: (String) -> Unit) {
    if (genres.isEmpty()) {
        Text("No genres are listed for anything here yet.", style = MaterialTheme.typography.bodyMedium, color = KinoraColors.Muted)
        return
    }
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        genres.forEach { genre ->
            val chosen = selected.any { it.equals(genre.name, ignoreCase = true) }
            ChipButton(genre.name, onClick = { onToggle(genre.name) }, accent = chosen, trailing = genre.count.toString())
        }
    }
}

/** A line of muted text under the controls, or the error of a shuffle that did not start. */
@Composable
fun BrowseMessage(text: String, danger: Boolean = false) {
    Text(
        text,
        style = MaterialTheme.typography.titleMedium,
        color = if (danger) KinoraColors.Danger else KinoraColors.Muted,
        modifier = Modifier.padding(vertical = 12.dp),
    )
}

@Composable
fun LoadingMore() {
    Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) { LoadingIndicator(size = 32.dp) }
}

/** The count line of a page, such as 1 movie or 1,248 movies. */
fun countLabel(total: Int?, singular: String, many: String): String? = total?.let { plural(it, singular, many) }

/** The choices of each browse filter dropdown, with the web filter bar's labels. The first choice of each means any. */
object BrowseChoices {
    fun watch(section: String): List<DropdownOption<String?>> = listOf(
        DropdownOption(null, if (section == BrowseSections.MOVIES) "All movies" else "All shows"),
        DropdownOption("unwatched", "Unwatched"),
        DropdownOption("inProgress", "In progress"),
        DropdownOption("watched", "Watched"),
    )

    val ratings: List<DropdownOption<Int?>> =
        listOf(DropdownOption<Int?>(null, "Any rating")) + listOf(8, 7, 6, 5).map { DropdownOption<Int?>(it, "Rated $it and up") }

    val runtimes: List<DropdownOption<String?>> = listOf(
        DropdownOption(null, "Any length"),
        DropdownOption("short", "Under 90 min"),
        DropdownOption("standard", "90 to 150 min"),
        DropdownOption("long", "Over 150 min"),
    )

    val statuses: List<DropdownOption<String?>> = listOf(
        DropdownOption(null, "Airing or ended"),
        DropdownOption("continuing", "Still airing"),
        DropdownOption("ended", "Ended"),
    )

    val kinds: List<DropdownOption<String?>> = listOf(
        DropdownOption(null, "Shows and anime"),
        DropdownOption("show", "Shows"),
        DropdownOption("anime", "Anime"),
    )

    val pictures: List<DropdownOption<String?>> = listOf(
        DropdownOption(null, "Any picture"),
        DropdownOption("4k", "4K"),
        DropdownOption("hdr", "HDR"),
        DropdownOption("dv", "Dolby Vision"),
    )

    /** The section's decades, newest first. */
    fun decades(decades: List<Int>): List<DropdownOption<Int?>> =
        listOf(DropdownOption<Int?>(null, "Any decade")) + decades.sortedDescending().map { DropdownOption<Int?>(it, "${it}s") }

    /** The ages the section's items are rated for, named by the certification most of them carry. */
    fun ages(ratings: List<BrowseAgeRating>): List<DropdownOption<Int?>> =
        listOf(DropdownOption<Int?>(null, "Any age rating")) +
            ratings.map { DropdownOption<Int?>(it.age, "${it.label ?: "Age ${it.age}"} and under") }
}

private fun plural(count: Int, singular: String, many: String) = "${grouped(count)} ${if (count == 1) singular else many}"

private fun grouped(count: Int) = String.format(Locale.ENGLISH, "%,d", count)

/**
 * The counts line of a section's banner, as the web banner shows it. The total comes first and
 * always shows, then the other counts, each left out when zero. Shows count anime among them.
 */
fun bannerStatsLine(section: String, stats: Map<String, Int>): List<String> {
    val parts = mutableListOf<String>()
    fun add(key: String, singular: String, many: String) {
        val value = stats[key] ?: 0
        if (value > 0) parts += plural(value, singular, many)
    }
    when (section) {
        BrowseSections.ALBUMS -> {
            parts += plural(stats["albums"] ?: 0, "album", "albums")
            add("artists", "artist", "artists")
            add("tracks", "song", "songs")
            return parts
        }
        BrowseSections.MOVIES -> parts += plural(stats["total"] ?: 0, "movie", "movies")
        else -> parts += plural((stats["shows"] ?: 0) + (stats["anime"] ?: 0), "show", "shows")
    }
    add("inProgress", "in progress", "in progress")
    return parts
}

/** The length of a playlist, such as 12 songs, 48 min. */
fun songsLabel(count: Int, durationSeconds: Int?): String {
    val songs = if (count == 1) "1 song" else "$count songs"
    val minutes = (durationSeconds ?: 0) / 60
    return when {
        minutes <= 0 -> songs
        minutes < 60 -> "$songs, $minutes min"
        else -> "$songs, ${minutes / 60} h ${minutes % 60} min"
    }
}

/** A column of controls above a grid, spaced the same on every browse page. */
@Composable
fun BrowseHeader(content: @Composable () -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(10.dp), modifier = Modifier.padding(bottom = 4.dp)) { content() }
}
