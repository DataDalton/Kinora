package com.kinora.tv.ui.detail

import androidx.compose.foundation.BorderStroke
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
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.tv.material3.Border
import androidx.tv.material3.ClickableSurfaceDefaults
import androidx.tv.material3.Icon
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Surface
import androidx.tv.material3.Text
import com.kinora.tv.core.api.ImageUrls
import com.kinora.tv.core.model.Bookmark
import com.kinora.tv.core.model.CatchupPlan
import com.kinora.tv.core.model.Clip
import com.kinora.tv.core.model.ListeningState
import com.kinora.tv.core.model.ShowPreferences
import com.kinora.tv.core.model.SoundtrackAlbum
import com.kinora.tv.core.model.SoundtrackTitle
import com.kinora.tv.core.model.WatchDetail
import com.kinora.tv.core.model.WatchEpisode
import com.kinora.tv.core.model.WatchExtra
import com.kinora.tv.ui.components.DropdownOption
import com.kinora.tv.ui.components.FocusMemory
import com.kinora.tv.ui.components.KinoraButton
import com.kinora.tv.ui.components.ProgressBar
import com.kinora.tv.ui.components.RemoteImage
import com.kinora.tv.ui.components.TvDropdown
import com.kinora.tv.ui.components.WatchDates
import com.kinora.tv.ui.components.focusBorder
import com.kinora.tv.ui.components.rememberServer
import com.kinora.tv.ui.components.remembered
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.Overscan
import kotlin.math.floor

private val panelShape = RoundedCornerShape(12.dp)
private val pillShape = RoundedCornerShape(50)

/** A section heading in the web's size. padded insets it to the page gutter. */
@Composable
fun SectionTitle(title: String, padded: Boolean = true) {
    Text(
        title,
        style = MaterialTheme.typography.headlineSmall,
        color = KinoraColors.Text,
        modifier = (if (padded) Modifier.padding(horizontal = Overscan.horizontal) else Modifier).padding(bottom = 10.dp),
    )
}

/** The season's title, Specials for season zero, else Season and its number, as the web season picker names them. */
fun seasonLabel(seasonNumber: Int, title: String?): String = title ?: if (seasonNumber == 0) "Specials" else "Season $seasonNumber"

/** The Episodes heading with the season dropdown beside it when the series has several seasons, then the season's More menu. */
@Composable
fun EpisodesHeader(
    detail: WatchDetail,
    seasonIndex: Int,
    onSelect: (Int) -> Unit,
    memory: FocusMemory,
    menuOpen: Boolean,
    menuEntries: List<MenuEntry>,
    onOpenMenu: () -> Unit,
    onCloseMenu: () -> Unit,
    onMenuSelect: (MenuEntry) -> Unit,
) {
    Row(Modifier.padding(horizontal = Overscan.horizontal), verticalAlignment = Alignment.CenterVertically) {
        Text("Episodes", style = MaterialTheme.typography.headlineSmall, color = KinoraColors.Text)
        if (detail.seasons.size > 1) {
            Spacer(Modifier.width(16.dp))
            TvDropdown(
                detail.seasons.mapIndexed { index, season -> DropdownOption(index, seasonLabel(season.seasonNumber, season.title)) },
                seasonIndex,
                onSelect,
                modifier = Modifier.remembered(memory, "season"),
                width = 240.dp,
            )
        }
        val season = detail.seasons.getOrNull(seasonIndex)
        if (season != null && menuEntries.isNotEmpty()) {
            Spacer(Modifier.width(12.dp))
            MoreButton(
                "More for ${seasonLabel(season.seasonNumber, season.title)}",
                menuOpen,
                menuEntries,
                onOpenMenu,
                onCloseMenu,
                onMenuSelect,
                modifier = Modifier.remembered(memory, "seasonMore"),
                small = true,
            )
        }
    }
}

/**
 * One episode as the web lists it: the still that plays it, the number, title and air date, the
 * watched button and the episode's More menu, with its description below.
 */
@Composable
fun EpisodeRow(
    episode: WatchEpisode,
    marking: Boolean,
    menuOpen: Boolean,
    menuEntries: List<MenuEntry>,
    memory: FocusMemory,
    onPlay: () -> Unit,
    onToggleWatched: () -> Unit,
    onOpenMenu: () -> Unit,
    onCloseMenu: () -> Unit,
    onSelect: (MenuEntry) -> Unit,
) {
    val key = "${episode.mediaType}:${episode.id}"
    val watched = episode.progress?.watched == true
    Row(Modifier.padding(horizontal = Overscan.horizontal).fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(20.dp)) {
        EpisodeStill(episode, watched, Modifier.remembered(memory, "episode:$key"), onPlay)
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Row {
                        episode.episodeNumber?.let {
                            Text(
                                "$it.",
                                style = MaterialTheme.typography.titleMedium,
                                color = KinoraColors.Muted,
                                modifier = Modifier.padding(end = 8.dp),
                            )
                        }
                        Text(
                            episode.title,
                            style = MaterialTheme.typography.titleMedium,
                            color = KinoraColors.Text,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                    val meta = listOfNotNull(DetailActions.formatRuntime(episode.runtime), episode.airDate?.take(DATE_LENGTH))
                    val notInLibrary = if (episode.playable) emptyList() else listOf("Not in the library yet")
                    (meta + notInLibrary).takeIf { it.isNotEmpty() }?.let {
                        Text(it.joinToString(" · "), style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted)
                    }
                }
                Spacer(Modifier.width(12.dp))
                WatchedPill(watched, marking, Modifier.remembered(memory, "watched:$key"), onToggleWatched)
                Spacer(Modifier.width(10.dp))
                MoreButton(
                    "More for episode ${episode.episodeNumber}, ${episode.title}",
                    menuOpen,
                    menuEntries,
                    onOpenMenu,
                    onCloseMenu,
                    onSelect,
                    modifier = Modifier.remembered(memory, "more:$key"),
                    small = true,
                )
            }
            episode.overview?.let {
                Text(
                    it,
                    style = MaterialTheme.typography.bodyMedium,
                    color = KinoraColors.Text.copy(alpha = 0.8f),
                    maxLines = 3,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}

private const val DATE_LENGTH = 10

@Composable
private fun EpisodeStill(episode: WatchEpisode, watched: Boolean, modifier: Modifier, onClick: () -> Unit) {
    val shape = RoundedCornerShape(10.dp)
    val server = rememberServer()
    Surface(
        onClick = onClick,
        enabled = episode.playable,
        shape = ClickableSurfaceDefaults.shape(shape),
        border = focusBorder(shape),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1.05f),
        colors = ClickableSurfaceDefaults.colors(containerColor = KinoraColors.SurfaceRaised),
        modifier = modifier.width(EPISODE_STILL_WIDTH).aspectRatio(16f / 9f),
    ) {
        RemoteImage(ImageUrls.episodeImage(episode.stillPath, episode.frameUrl, server), episode.title, Modifier.fillMaxSize())
        if (watched) Box(Modifier.fillMaxSize().background(Color.Black.copy(alpha = WATCHED_DIM)))
        if (episode.playable) {
            Box(
                Modifier.align(Alignment.Center).size(40.dp).background(Color.Black.copy(alpha = 0.6f), CircleShape),
                contentAlignment = Alignment.Center,
            ) {
                Icon(LucideIcons.Play, contentDescription = "Play", tint = Color.White, modifier = Modifier.size(20.dp))
            }
        }
        if (watched) WatchedBadge(Modifier.align(Alignment.TopStart).padding(8.dp))
        (episode.progress?.fraction() ?: if (watched) 1f else null)?.let { ProgressBar(it, Modifier.align(Alignment.BottomCenter).padding(8.dp)) }
    }
}

private val EPISODE_STILL_WIDTH = 240.dp

// How much black covers a watched still, matching the web's darker watched stills.
private const val WATCHED_DIM = 0.45f

/** The web Watched badge, a check in an accent circle beside the word Watched on a dark pill. */
@Composable
private fun WatchedBadge(modifier: Modifier = Modifier) {
    Row(
        modifier
            .background(Color.Black.copy(alpha = 0.7f), pillShape)
            .padding(start = 4.dp, end = 10.dp, top = 4.dp, bottom = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        WatchedMark(18.dp)
        Text("Watched", style = MaterialTheme.typography.labelMedium, color = Color.White)
    }
}

/** A filled check in the accent color, the mark every watched title and episode carries. */
@Composable
fun WatchedMark(size: Dp) {
    Box(Modifier.size(size).background(KinoraColors.Accent, CircleShape), contentAlignment = Alignment.Center) {
        Icon(LucideIcons.Check, contentDescription = null, tint = Color.White, modifier = Modifier.size(size * 0.65f))
    }
}

/** The episode's Mark watched button, an accent pill with the check once watched. */
@Composable
private fun WatchedPill(watched: Boolean, busy: Boolean, modifier: Modifier, onClick: () -> Unit) {
    Surface(
        onClick = onClick,
        enabled = !busy,
        modifier = modifier,
        shape = ClickableSurfaceDefaults.shape(pillShape),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1.05f),
        colors = ClickableSurfaceDefaults.colors(
            containerColor = if (watched) KinoraColors.Accent.copy(alpha = 0.2f) else Color.White.copy(alpha = 0.1f),
            contentColor = if (watched) KinoraColors.Accent else KinoraColors.Muted,
            focusedContainerColor = Color.White,
            focusedContentColor = Color.Black,
        ),
    ) {
        Row(Modifier.padding(horizontal = 12.dp, vertical = 7.dp), verticalAlignment = Alignment.CenterVertically) {
            if (watched) WatchedMark(18.dp) else Icon(LucideIcons.Eye, contentDescription = null, modifier = Modifier.size(16.dp))
            Spacer(Modifier.width(8.dp))
            Text(if (watched) "Watched" else "Mark watched", style = MaterialTheme.typography.labelLarge)
        }
    }
}

/** A heading over a row of extra cards, shared by the Extras section and the extras of a season. */
@Composable
fun ExtrasRow(heading: String, extras: List<WatchExtra>, backdrop: String?, memory: FocusMemory, onPlay: (WatchExtra) -> Unit) {
    val server = rememberServer()
    Column {
        Text(
            heading,
            style = MaterialTheme.typography.titleMedium,
            color = KinoraColors.Text,
            modifier = Modifier.padding(horizontal = Overscan.horizontal).padding(top = 6.dp),
        )
        LazyRow(
            contentPadding = PaddingValues(horizontal = Overscan.horizontal, vertical = 12.dp),
            horizontalArrangement = Arrangement.spacedBy(20.dp),
        ) {
            items(extras, key = { "extra:${it.id}" }) { extra ->
                // A frame of the extra's file covers the title's backdrop once the file was probed.
                val image = ImageUrls.episodeImage(null, extra.thumbnailUrl, server) ?: backdrop
                ExtraCard(extra, image, Modifier.remembered(memory, "extra:${extra.id}")) { onPlay(extra) }
            }
        }
    }
}

@Composable
private fun ExtraCard(extra: WatchExtra, image: String?, modifier: Modifier, onClick: () -> Unit) {
    val shape = RoundedCornerShape(10.dp)
    Column(Modifier.width(250.dp)) {
        Surface(
            onClick = onClick,
            shape = ClickableSurfaceDefaults.shape(shape),
            border = focusBorder(shape),
            scale = ClickableSurfaceDefaults.scale(focusedScale = 1.06f),
            colors = ClickableSurfaceDefaults.colors(containerColor = KinoraColors.SurfaceRaised),
            modifier = modifier.fillMaxWidth().aspectRatio(16f / 9f),
        ) {
            RemoteImage(image, extra.title, Modifier.fillMaxSize())
            Box(
                Modifier.align(Alignment.Center).size(48.dp).background(Color.Black.copy(alpha = 0.6f), CircleShape),
                contentAlignment = Alignment.Center,
            ) {
                Icon(LucideIcons.Play, contentDescription = null, tint = Color.White, modifier = Modifier.size(22.dp))
            }
        }
        Text(
            extra.title,
            style = MaterialTheme.typography.titleSmall,
            color = KinoraColors.Text,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(top = 8.dp),
        )
        extra.durationSeconds?.takeIf { it > 0 }?.let {
            Text(DetailViewModel.formatClock(it), style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted)
        }
    }
}

/**
 * The extras of one season in groups, the loose ones under Extras and each subfolder under its
 * own name, shown under the season's episodes.
 */
fun seasonExtraGroups(extras: List<WatchExtra>): List<Pair<String, List<WatchExtra>>> {
    val loose = extras.filter { it.group.isNullOrEmpty() }
    val named = extras.mapNotNull { it.group?.takeIf(String::isNotEmpty) }.distinct().map { name -> name to extras.filter { it.group == name } }
    return (if (loose.isEmpty()) emptyList() else listOf("Extras" to loose)) + named
}

/** Directed by or Created by, Written by and the studios, as the web Crew section lists them. */
@Composable
fun Crew(detail: WatchDetail, memory: FocusMemory, onPerson: (Long) -> Unit) {
    Column(Modifier.padding(horizontal = Overscan.horizontal), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        SectionTitle("Crew", padded = false)
        val rows = listOfNotNull(
            detail.directors.takeIf { it.isNotEmpty() }?.let { (if (detail.mediaType == "movie") "Directed by" else "Created by") to it },
            detail.writers.takeIf { it.isNotEmpty() }?.let { "Written by" to it },
        )
        rows.forEach { (label, people) ->
            Row(verticalAlignment = Alignment.CenterVertically) {
                CreditLabel(label)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    people.forEachIndexed { index, person ->
                        KinoraButton(
                            person.name,
                            onClick = { person.id?.let(onPerson) },
                            modifier = Modifier.remembered(memory, "crew:$label:$index"),
                        )
                    }
                }
            }
        }
        if (detail.studios.isNotEmpty()) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                CreditLabel("Studio")
                Text(detail.studios.joinToString(", "), style = MaterialTheme.typography.titleSmall, color = KinoraColors.Text)
            }
        }
    }
}

@Composable
private fun CreditLabel(text: String) {
    Text(text, style = MaterialTheme.typography.titleSmall, color = KinoraColors.Muted, modifier = Modifier.width(140.dp))
}

/** A chip of the Bookmarks and Clips sections, an icon then its text. */
@Composable
private fun MomentChip(icon: ImageVector, text: String, detail: String?, modifier: Modifier, onClick: () -> Unit) {
    val shape = RoundedCornerShape(10.dp)
    Surface(
        onClick = onClick,
        modifier = modifier.widthIn(max = 420.dp),
        shape = ClickableSurfaceDefaults.shape(shape),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1.04f),
        colors = ClickableSurfaceDefaults.colors(
            containerColor = KinoraColors.SurfaceRaised,
            contentColor = KinoraColors.Text,
            focusedContainerColor = Color.White,
            focusedContentColor = Color.Black,
        ),
    ) {
        Row(Modifier.padding(horizontal = 16.dp, vertical = 9.dp), verticalAlignment = Alignment.CenterVertically) {
            Icon(icon, contentDescription = null, tint = KinoraColors.Accent, modifier = Modifier.size(16.dp))
            Spacer(Modifier.width(8.dp))
            Text(text, style = MaterialTheme.typography.titleSmall, maxLines = 1)
            detail?.let {
                Spacer(Modifier.width(8.dp))
                Text(it, style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis, color = KinoraColors.Muted)
            }
        }
    }
}

private fun momentTime(seconds: Double): String = DetailViewModel.formatClock(floor(seconds.coerceAtLeast(0.0)))

/** The profile's bookmarks and the account's clips of the title, shown only when there are any. */
@Composable
fun Moments(bookmarks: List<Bookmark>, clips: List<Clip>, memory: FocusMemory, onBookmark: (Bookmark) -> Unit, onClip: () -> Unit) {
    Column(Modifier.padding(horizontal = Overscan.horizontal), verticalArrangement = Arrangement.spacedBy(24.dp)) {
        if (bookmarks.isNotEmpty()) {
            Column {
                SectionTitle("Bookmarks", padded = false)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    bookmarks.forEach { bookmark ->
                        MomentChip(
                            LucideIcons.Bookmark,
                            (bookmark.episodeCode?.let { "$it " } ?: "") + momentTime(bookmark.position),
                            bookmark.note,
                            Modifier.remembered(memory, "bookmark:${bookmark.id}"),
                        ) { onBookmark(bookmark) }
                    }
                }
            }
        }
        if (clips.isNotEmpty()) {
            Column {
                SectionTitle("Clips", padded = false)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    clips.forEach { clip ->
                        val name = clip.title?.takeIf { it.isNotEmpty() } ?: ((clip.episodeCode?.let { "$it " } ?: "") + momentTime(clip.start))
                        val from = if (!clip.mine && clip.owner != null) "from ${clip.owner}" else null
                        MomentChip(
                            LucideIcons.Clapperboard,
                            name,
                            listOfNotNull(momentTime(clip.duration), from).joinToString("  "),
                            Modifier.remembered(memory, "clip:${clip.id}"),
                            onClip,
                        )
                    }
                }
            }
        }
    }
}

/** The soundtrack albums of a movie or show as a row of covers that open the album. */
@Composable
fun SoundtrackRow(albums: List<SoundtrackAlbum>, memory: FocusMemory, onOpen: (Long) -> Unit) {
    Column {
        SectionTitle("Soundtrack")
        LazyRow(
            contentPadding = PaddingValues(horizontal = Overscan.horizontal, vertical = 12.dp),
            horizontalArrangement = Arrangement.spacedBy(20.dp),
        ) {
            items(albums, key = { "soundtrack:${it.id}" }) { album ->
                val shape = RoundedCornerShape(10.dp)
                Column(Modifier.width(160.dp)) {
                    Surface(
                        onClick = { onOpen(album.id) },
                        shape = ClickableSurfaceDefaults.shape(shape),
                        border = focusBorder(shape),
                        scale = ClickableSurfaceDefaults.scale(focusedScale = 1.06f),
                        colors = ClickableSurfaceDefaults.colors(containerColor = KinoraColors.SurfaceRaised),
                        modifier = Modifier.remembered(memory, "soundtrack:${album.id}").fillMaxWidth().aspectRatio(1f),
                    ) {
                        val cover = album.coverXlUrl ?: album.coverUrl
                        RemoteImage(cover, album.title, Modifier.fillMaxSize())
                        if (cover == null) {
                            Icon(
                                LucideIcons.Music,
                                contentDescription = null,
                                tint = KinoraColors.Muted,
                                modifier = Modifier.align(Alignment.Center).size(40.dp),
                            )
                        }
                    }
                    Text(
                        album.title,
                        style = MaterialTheme.typography.titleSmall,
                        color = KinoraColors.Text,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.padding(top = 8.dp),
                    )
                    val line = listOfNotNull(album.artistName, album.year?.toString()).joinToString(" · ")
                    if (line.isNotEmpty()) Text(
                        line,
                        style = MaterialTheme.typography.bodySmall,
                        color = KinoraColors.Muted,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
        }
    }
}

/** The movies and shows an album is the soundtrack of, each a chip with its poster that opens the title. */
@Composable
fun SoundtrackFor(titles: List<SoundtrackTitle>, memory: FocusMemory, onOpen: (SoundtrackTitle) -> Unit) {
    Column(Modifier.padding(horizontal = Overscan.horizontal)) {
        SectionTitle("Soundtrack for", padded = false)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            titles.forEach { title ->
                Surface(
                    onClick = { onOpen(title) },
                    modifier = Modifier.remembered(memory, "soundtrackFor:${title.mediaType}:${title.id}"),
                    shape = ClickableSurfaceDefaults.shape(RoundedCornerShape(10.dp)),
                    scale = ClickableSurfaceDefaults.scale(focusedScale = 1.04f),
                    colors = ClickableSurfaceDefaults.colors(
                        containerColor = KinoraColors.SurfaceRaised,
                        contentColor = KinoraColors.Text,
                        focusedContainerColor = Color.White,
                        focusedContentColor = Color.Black,
                    ),
                ) {
                    Row(Modifier.padding(8.dp), verticalAlignment = Alignment.CenterVertically) {
                        RemoteImage(ImageUrls.watchImage(title.posterPath, "w185"), null, Modifier.width(32.dp).aspectRatio(2f / 3f))
                        Spacer(Modifier.width(10.dp))
                        Text(title.title + (title.year?.let { " ($it)" } ?: ""), style = MaterialTheme.typography.titleSmall)
                    }
                }
            }
        }
    }
}

/**
 * The catch-up planner of a series under the play buttons, shown with a saved plan or when a new
 * season is on the calendar. The remote picks the finish day from a list.
 */
@Composable
fun CatchupPlanner(
    plan: CatchupPlan,
    pickedDay: String?,
    busy: Boolean,
    error: String?,
    memory: FocusMemory,
    onPick: (String) -> Unit,
    onSave: () -> Unit,
    onRemove: () -> Unit,
) {
    val premiere = plan.premiere
    Column(
        Modifier
            .widthIn(max = 640.dp)
            .background(Color.Black.copy(alpha = 0.6f), panelShape)
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(LucideIcons.CalendarClock, contentDescription = null, tint = Color.White, modifier = Modifier.size(20.dp))
            Spacer(Modifier.width(8.dp))
            Text(
                if (premiere != null) "Season ${premiere.season} starts ${DetailActions.planDate(premiere.date)}" else "Catch-up plan",
                style = MaterialTheme.typography.titleMedium,
                color = Color.White,
            )
        }
        Text(DetailActions.planSummary(plan), style = MaterialTheme.typography.bodyMedium, color = Color.White.copy(alpha = 0.8f))
        if (plan.planned && plan.dueToday > 0) {
            Text(
                if (plan.dueToday == 1) "1 episode due today." else "${plan.dueToday} episodes due today.",
                style = MaterialTheme.typography.bodyMedium,
                color = Color.White.copy(alpha = 0.8f),
            )
        }
        val day = pickedDay ?: plan.targetDate?.take(DATE_LENGTH) ?: premiere?.date?.take(DATE_LENGTH)
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Text("Finish by", style = MaterialTheme.typography.bodyMedium, color = Color.White.copy(alpha = 0.8f))
            val days = DetailActions.planDays(plan, WatchDates.today())
            TvDropdown(
                days.map { DropdownOption(it, DetailActions.planDate(it)) },
                day ?: days.first(),
                onPick,
                modifier = Modifier.remembered(memory, "catchup:day"),
                width = 280.dp,
            )
            KinoraButton(
                if (plan.planned) "Update plan" else "Plan catch-up",
                onClick = onSave,
                primary = true,
                enabled = !busy,
                modifier = Modifier.remembered(memory, "catchup:save"),
            )
            if (plan.planned) {
                KinoraButton(
                    "Remove",
                    icon = LucideIcons.Trash2,
                    onClick = onRemove,
                    enabled = !busy,
                    modifier = Modifier.remembered(memory, "catchup:remove"),
                )
            }
        }
        error?.let { Text(it, style = MaterialTheme.typography.bodyMedium, color = KinoraColors.Danger) }
    }
}

/** Autoplay for this series and the audio and subtitle choices the player remembered for it. */
@Composable
fun ShowPlaybackChoices(preferences: ShowPreferences, busy: Boolean, memory: FocusMemory, onAutoplay: (Boolean?) -> Unit, onForget: () -> Unit) {
    val choice = when (preferences.autoplayNext) {
        null -> AUTOPLAY_PROFILE
        true -> AUTOPLAY_ON
        false -> AUTOPLAY_OFF
    }
    val remembered = DetailActions.rememberedTracks(preferences)
    FlowRow(
        horizontalArrangement = Arrangement.spacedBy(12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
        itemVerticalAlignment = Alignment.CenterVertically,
    ) {
        Text("Autoplay next episode", style = MaterialTheme.typography.titleSmall, color = Color.White.copy(alpha = 0.85f))
        TvDropdown(
            listOf(
                DropdownOption(AUTOPLAY_PROFILE, "Profile setting (${if (preferences.profileAutoplayNext) "on" else "off"})"),
                DropdownOption(AUTOPLAY_ON, "On for this show"),
                DropdownOption(AUTOPLAY_OFF, "Off for this show"),
            ),
            choice,
            { value -> onAutoplay(if (value == AUTOPLAY_PROFILE) null else value == AUTOPLAY_ON) },
            modifier = Modifier.remembered(memory, "autoplay"),
            enabled = !busy,
        )
        if (remembered.isNotEmpty()) {
            Text("Remembered: ${remembered.joinToString(", ")}", style = MaterialTheme.typography.bodyMedium, color = Color.White.copy(alpha = 0.7f))
            KinoraButton("Forget track choices", onClick = onForget, enabled = !busy, modifier = Modifier.remembered(memory, "forgetTracks"))
        }
    }
}

private const val AUTOPLAY_PROFILE = "profile"
private const val AUTOPLAY_ON = "on"
private const val AUTOPLAY_OFF = "off"

/** The Part of chips, each opening a collection the title is in. */
@Composable
fun PartOf(detail: WatchDetail, memory: FocusMemory, onOpen: (Long) -> Unit) {
    Column(Modifier.padding(horizontal = Overscan.horizontal)) {
        SectionTitle("Part of", padded = false)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            detail.collections.forEach { collection ->
                KinoraButton(
                    collection.name,
                    icon = LucideIcons.Library,
                    onClick = { onOpen(collection.id) },
                    modifier = Modifier.remembered(memory, "collection:${collection.id}"),
                )
            }
        }
    }
}

/** A keyword chip, small and outlined as on the web, which opens browse filtered to it. */
@Composable
fun KeywordChip(text: String, strong: Boolean, modifier: Modifier, onClick: () -> Unit) {
    Surface(
        onClick = onClick,
        modifier = modifier,
        shape = ClickableSurfaceDefaults.shape(pillShape),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1.06f),
        border = ClickableSurfaceDefaults.border(
            border = Border(BorderStroke(1.dp, Color.White.copy(alpha = 0.25f)), shape = pillShape),
            focusedBorder = Border(BorderStroke(2.dp, Color.White), shape = pillShape),
        ),
        colors = ClickableSurfaceDefaults.colors(
            containerColor = Color.Transparent,
            contentColor = if (strong) Color.White else Color.White.copy(alpha = 0.75f),
            focusedContainerColor = Color.White,
            focusedContentColor = Color.Black,
        ),
    ) {
        Text(text, style = MaterialTheme.typography.labelMedium, modifier = Modifier.padding(horizontal = 10.dp, vertical = 3.dp))
    }
}

/** A genre label, a filled pill the remote passes over. */
@Composable
fun GenreChip(text: String) {
    Text(
        text,
        style = MaterialTheme.typography.labelLarge,
        color = Color.White,
        modifier = Modifier.background(Color.White.copy(alpha = 0.15f), pillShape).padding(horizontal = 12.dp, vertical = 4.dp),
    )
}

/**
 * The profile's like and rating of an album with the album's music menu, as the web's listening
 * panel shows them over the track list. Each star is its own button, and choosing the current
 * rating again clears it.
 */
@Composable
fun ListeningPanel(
    title: String,
    listening: ListeningState,
    saving: Boolean,
    memory: FocusMemory,
    menuOpen: Boolean,
    menuEntries: List<MenuEntry>,
    onLike: () -> Unit,
    onRate: (Int) -> Unit,
    onOpenMenu: () -> Unit,
    onCloseMenu: () -> Unit,
    onSelect: (MenuEntry) -> Unit,
) {
    Row(
        Modifier.padding(horizontal = Overscan.horizontal),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        ListeningButton(
            icon = if (listening.liked) LucideIcons.HeartFilled else LucideIcons.Heart,
            tint = if (listening.liked) KinoraColors.Danger else KinoraColors.Text,
            label = if (listening.liked) "Unlike $title" else "Like $title",
            enabled = !saving,
            modifier = Modifier.remembered(memory, "listening:like"),
            onClick = onLike,
        )
        Row(horizontalArrangement = Arrangement.spacedBy(2.dp)) {
            (1..MAX_STARS).forEach { stars ->
                val filled = (listening.rating ?: 0) >= stars
                ListeningButton(
                    icon = if (filled) LucideIcons.StarFilled else LucideIcons.Star,
                    tint = if (filled) STAR_YELLOW else KinoraColors.Muted,
                    label = if (stars == 1) "1 star" else "$stars stars",
                    enabled = !saving,
                    modifier = Modifier.remembered(memory, "listening:star:$stars"),
                    onClick = { onRate(stars) },
                )
            }
        }
        MoreButton(
            "More for $title",
            menuOpen,
            menuEntries,
            onOpenMenu,
            onCloseMenu,
            onSelect,
            modifier = Modifier.remembered(memory, "listening:more"),
            small = true,
        )
    }
}

private const val MAX_STARS = 5

/** A round icon button of the listening panel. The icon keeps its own color, white when focused. */
@Composable
private fun ListeningButton(icon: ImageVector, tint: Color, label: String, enabled: Boolean, modifier: Modifier, onClick: () -> Unit) {
    Surface(
        onClick = onClick,
        enabled = enabled,
        modifier = modifier.size(40.dp),
        shape = ClickableSurfaceDefaults.shape(CircleShape),
        border = focusBorder(CircleShape),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1.1f),
        colors = ClickableSurfaceDefaults.colors(
            containerColor = Color.Transparent,
            contentColor = tint,
            focusedContainerColor = Color.White.copy(alpha = 0.15f),
            focusedContentColor = tint,
            disabledContainerColor = Color.Transparent,
            disabledContentColor = tint,
        ),
    ) {
        Icon(icon, contentDescription = label, modifier = Modifier.align(Alignment.Center).size(22.dp))
    }
}
