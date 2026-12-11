package com.kinora.tv.ui.discovery

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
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
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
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
import com.kinora.tv.core.model.ReviewTitle
import com.kinora.tv.core.model.YearReview
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.NavTarget
import com.kinora.tv.ui.browse.ToggleButton
import com.kinora.tv.ui.components.DropdownOption
import com.kinora.tv.ui.components.EmptyState
import com.kinora.tv.ui.components.ErrorPanel
import com.kinora.tv.ui.components.FocusMemory
import com.kinora.tv.ui.components.LoadingIndicator
import com.kinora.tv.ui.components.RemoteImage
import com.kinora.tv.ui.components.SwitchRow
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
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.Overscan
import kotlin.math.roundToInt
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.io.IOException

data class ReviewState(
    val review: LoadState<YearReview> = LoadState.Loading,
    val years: List<Int> = emptyList(),
    val sharing: Boolean = false,
    val shareError: String? = null,
)

/** The profile's year in review. */
class ReviewViewModel(private val api: KinoraApi) : ViewModel() {
    private val state = MutableStateFlow(ReviewState())
    val uiState: StateFlow<ReviewState> = state.asStateFlow()
    private val targets = Channel<NavTarget>(Channel.BUFFERED)
    val navigation: Flow<NavTarget> = targets.receiveAsFlow()

    init {
        load(null)
    }

    fun load(year: Int?) {
        state.update { it.copy(review = LoadState.Loading) }
        viewModelScope.launch {
            try {
                val review = api.review(year)
                state.update { it.copy(review = LoadState.Ready(review), years = review.years.ifEmpty { it.years }) }
            } catch (_: IOException) {
                state.update { it.copy(review = LoadState.Failed("The year in review could not be loaded.")) }
            }
        }
    }

    /** Shares the year with the other users of the server, or makes it private again. */
    fun setShared(shared: Boolean) {
        val review = (state.value.review as? LoadState.Ready)?.value ?: return
        if (state.value.sharing) return
        state.update { it.copy(sharing = true, shareError = null) }
        viewModelScope.launch {
            try {
                val changed = api.shareReview(review.year, shared)
                state.update { it.copy(review = LoadState.Ready(review.copy(shared = changed.shared))) }
            } catch (_: IOException) {
                state.update { it.copy(shareError = "Sharing did not change.") }
            } finally {
                state.update { it.copy(sharing = false) }
            }
        }
    }

    fun open(title: ReviewTitle) {
        targets.trySend(NavTarget.Detail(title.mediaType, title.id))
    }

    companion object {
        /** Hours as 0 hours, 40 minutes, 1 hour or 12 hours, the web wording. */
        fun hours(value: Double): String = when {
            value <= 0.0 -> "0 hours"
            value < 1.0 -> "${(value * 60).roundToInt()} minutes"
            value.roundToInt() == 1 -> "1 hour"
            else -> "${value.roundToInt()} hours"
        }

        fun monthName(month: Int): String = WatchDates.monthName(month)

        fun hourName(hour: Int): String = when {
            hour == 0 -> "12 AM"
            hour < 12 -> "$hour AM"
            hour == 12 -> "12 PM"
            else -> "${hour - 12} PM"
        }

        fun weekdayName(index: Int): String = WatchDates.weekdayName(index)
    }
}

/** Year in review, the web page for the remote. */
@Composable
fun ReviewScreen(viewModel: ReviewViewModel, onNavigate: (NavTarget) -> Unit) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    val listState = rememberLazyListState()
    val memory = rememberFocusMemory()
    val first = remember { FocusRequester() }
    LaunchedEffect(viewModel) { viewModel.navigation.collect(onNavigate) }
    val ready = state.review is LoadState.Ready
    LaunchedEffect(ready) { if (ready) memory.restore(first) }

    WatchScaffold(TopSection.Review, listState.pageScroll()) {
        when (val loaded = state.review) {
            LoadState.Loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { LoadingIndicator() }

            is LoadState.Failed -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                ErrorPanel(loaded.message, onRetry = { viewModel.load(null) })
            }

            is LoadState.Ready -> ReviewContent(loaded.value, state, viewModel, memory, first, listState, onNavigate)
        }
    }
}

@Composable
private fun ReviewContent(
    review: YearReview,
    state: ReviewState,
    viewModel: ReviewViewModel,
    memory: FocusMemory,
    first: FocusRequester,
    listState: LazyListState,
    onNavigate: (NavTarget) -> Unit,
) {
    LazyColumn(
        state = listState,
        contentPadding = PaddingValues(
            start = Overscan.horizontal,
            end = Overscan.horizontal,
            top = WatchContentTop + 8.dp,
            bottom = Overscan.vertical + 24.dp,
        ),
        verticalArrangement = Arrangement.spacedBy(24.dp),
        modifier = Modifier.fillMaxSize(),
    ) {
        item(key = "hero") { Hero(review, state, viewModel, memory, first) }
        if (review.empty) {
            item(key = "empty") {
                EmptyState(
                    LucideIcons.Clapperboard,
                    if (review.final) "Nothing played in ${review.year}" else "Nothing played in ${review.year} yet",
                    "Nothing was played in ${review.year} on this profile.",
                    actions = listOf(
                        "Browse" to { onNavigate(NavTarget.Section(TopSection.Home)) },
                        "Search" to { onNavigate(NavTarget.Section(TopSection.Search)) },
                    ),
                )
            }
            return@LazyColumn
        }
        item(key = "stats") {
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                StatTile("Watched", ReviewViewModel.hours(review.hoursWatched), Modifier.weight(1f))
                StatTile("Listened", ReviewViewModel.hours(review.hoursListened), Modifier.weight(1f))
                StatTile("Movies finished", review.moviesFinished.toString(), Modifier.weight(1f))
                StatTile("Episodes finished", review.episodesFinished.toString(), Modifier.weight(1f))
                StatTile("Songs played", review.songsPlayed.toString(), Modifier.weight(1f))
                val busiest = review.busiestMonth?.takeIf { month -> (review.months.getOrNull(month - 1) ?: 0.0) > 0.0 }
                if (busiest != null) StatTile("Busiest month", ReviewViewModel.monthName(busiest), Modifier.weight(1f))
            }
        }
        if (review.topShows.size + review.topMovies.size < 2 && !review.final) {
            item(key = "starting") {
                EmptyState(
                    LucideIcons.Sparkles,
                    "The year is just getting started",
                    "More of the year shows here as this profile watches and listens.",
                    compact = true,
                    actions = listOf("Browse" to { onNavigate(NavTarget.Section(TopSection.Home)) }),
                )
            }
        }
        if (review.topShows.isNotEmpty() || review.topMovies.isNotEmpty()) {
            item(key = "titles") {
                Row(horizontalArrangement = Arrangement.spacedBy(20.dp)) {
                    TitleList("Top shows", LucideIcons.Tv, review.topShows, memory, viewModel::open, Modifier.weight(1f))
                    TitleList("Top movies", LucideIcons.Film, review.topMovies, memory, viewModel::open, Modifier.weight(1f))
                }
            }
        }
        item(key = "charts") {
            Row(horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                if (review.topGenres.isNotEmpty()) {
                    Panel("Top genres", Modifier.weight(1f)) {
                        review.topGenres.forEachIndexed { index, genre ->
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(
                                    "${index + 1}",
                                    style = MaterialTheme.typography.labelLarge,
                                    color = KinoraColors.Muted,
                                    modifier = Modifier.width(20.dp),
                                )
                                Text(
                                    genre.name,
                                    style = MaterialTheme.typography.bodyMedium,
                                    color = KinoraColors.Text,
                                    modifier = Modifier.weight(1f),
                                )
                                Text(ReviewViewModel.hours(genre.hours), style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted)
                            }
                            ShareBar(genre.share.toFloat())
                        }
                    }
                }
                Panel("Hours by month", Modifier.weight(1f)) {
                    Bars(review.months, review.busiestMonth?.minus(1), labels = (1..12).map { ReviewViewModel.monthName(it).take(1) })
                }
                if (review.hoursByHour.any { it > 0.0 } && review.hoursByWeekday.size == 7) {
                    TimeOfDay(review, memory, Modifier.weight(1f))
                }
            }
        }
        if (review.topSongs.isNotEmpty() || review.topArtists.isNotEmpty()) {
            item(key = "music") {
                Row(horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                    if (review.topSongs.isNotEmpty()) {
                        Panel("Top songs", Modifier.weight(1f)) {
                            review.topSongs.forEachIndexed { index, song ->
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    Text(
                                        "${index + 1}",
                                        style = MaterialTheme.typography.labelLarge,
                                        color = KinoraColors.Muted,
                                        modifier = Modifier.width(20.dp),
                                    )
                                    RemoteImage(song.coverUrl, song.title, Modifier.size(36.dp).clip(RoundedCornerShape(6.dp)))
                                    Spacer(Modifier.width(10.dp))
                                    Column(Modifier.weight(1f)) {
                                        Text(
                                            song.title,
                                            style = MaterialTheme.typography.bodyMedium,
                                            color = KinoraColors.Text,
                                            maxLines = 1,
                                            overflow = TextOverflow.Ellipsis,
                                        )
                                        val plays = if (song.plays == 1) "1 play" else "${song.plays} plays"
                                        Text(
                                            listOfNotNull(song.artist, plays).joinToString(", "),
                                            style = MaterialTheme.typography.bodySmall,
                                            color = KinoraColors.Muted,
                                            maxLines = 1,
                                        )
                                    }
                                }
                            }
                        }
                    }
                    if (review.topArtists.isNotEmpty()) {
                        val most = review.topArtists.maxOf { it.plays }.coerceAtLeast(1)
                        Panel("Top artists", Modifier.weight(1f)) {
                            review.topArtists.forEachIndexed { index, artist ->
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    Text(
                                        "${index + 1}",
                                        style = MaterialTheme.typography.labelLarge,
                                        color = KinoraColors.Muted,
                                        modifier = Modifier.width(20.dp),
                                    )
                                    Text(
                                        artist.name,
                                        style = MaterialTheme.typography.bodyMedium,
                                        color = KinoraColors.Text,
                                        modifier = Modifier.weight(1f),
                                    )
                                    Text(
                                        if (artist.plays == 1) "1 play" else "${artist.plays} plays",
                                        style = MaterialTheme.typography.bodySmall,
                                        color = KinoraColors.Muted,
                                    )
                                }
                                ShareBar(artist.plays.toFloat() / most)
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun Hero(review: YearReview, state: ReviewState, viewModel: ReviewViewModel, memory: FocusMemory, first: FocusRequester) {
    val server = rememberServer()
    Row(
        Modifier.fillMaxWidth().background(KinoraColors.Surface, RoundedCornerShape(16.dp)).padding(20.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(LucideIcons.Sparkles, contentDescription = null, tint = KinoraColors.Accent, modifier = Modifier.size(22.dp))
                Spacer(Modifier.width(10.dp))
                Text("Year in review", style = MaterialTheme.typography.headlineSmall, color = KinoraColors.Text)
            }
            Text(review.year.toString(), style = MaterialTheme.typography.displayMedium.copy(fontSize = 56.sp), color = KinoraColors.Text)
            val name = review.profileName?.let { "$it, ${review.year}" } ?: review.year.toString()
            Text(if (review.final) name else "$name, so far", style = MaterialTheme.typography.titleMedium, color = KinoraColors.Muted)
            if (!review.empty) {
                val listened = if (review.hoursListened > 0) " and ${ReviewViewModel.hours(review.hoursListened)} listened" else ""
                Text(
                    "${ReviewViewModel.hours(review.hoursWatched)} watched$listened",
                    style = MaterialTheme.typography.titleMedium,
                    color = KinoraColors.Text,
                )
            }
            Spacer(Modifier.height(6.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                TvDropdown(
                    state.years.ifEmpty { listOf(review.year) }.map { DropdownOption(it, it.toString()) },
                    review.year,
                    { year -> if (year != review.year) viewModel.load(year) },
                    label = "Year",
                    width = 160.dp,
                    modifier = Modifier.focusRequester(first).remembered(memory, "year"),
                )
                SwitchRow(
                    "Share with other users of this server",
                    review.shared,
                    viewModel::setShared,
                    Modifier.width(380.dp).remembered(memory, "share"),
                )
            }
            if (review.shared) {
                val link = server?.let { ServerAddress.display(it).trimEnd('/') + "/watch/review/shared/${review.profileId}/${review.year}" }
                link?.let { Text("Shared at $it", style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted) }
            } else {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(LucideIcons.Lock, contentDescription = null, tint = KinoraColors.Muted, modifier = Modifier.size(14.dp))
                    Spacer(Modifier.width(6.dp))
                    Text(
                        "Only this profile can see its year in review until it is shared.",
                        style = MaterialTheme.typography.bodySmall,
                        color = KinoraColors.Muted,
                    )
                }
            }
            state.shareError?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = KinoraColors.Danger) }
        }
        // Up to three posters fanned out, the top titles by hours.
        val posters = (review.topShows + review.topMovies).sortedByDescending { it.hours }.take(3)
        if (posters.isNotEmpty()) {
            Box(Modifier.width(230.dp).height(200.dp), contentAlignment = Alignment.Center) {
                posters.reversed().forEachIndexed { index, title ->
                    val position = posters.size - 1 - index
                    val angle = (position - (posters.size - 1) / 2f) * 8f
                    RemoteImage(
                        ImageUrls.watchImage(title.posterPath, ImageUrls.POSTER),
                        title.title,
                        Modifier
                            .offset(x = ((position - (posters.size - 1) / 2f) * 50).dp)
                            .rotate(angle)
                            .width(110.dp)
                            .aspectRatio(2f / 3f)
                            .clip(RoundedCornerShape(10.dp)),
                    )
                }
            }
        }
    }
}

@Composable
private fun StatTile(label: String, value: String, modifier: Modifier) {
    Column(modifier.background(KinoraColors.Surface, RoundedCornerShape(12.dp)).padding(12.dp)) {
        Text(label, style = MaterialTheme.typography.labelMedium, color = KinoraColors.Muted, maxLines = 1)
        Text(value, style = MaterialTheme.typography.titleLarge, color = KinoraColors.Text, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

@Composable
private fun TitleList(
    heading: String,
    icon: ImageVector,
    titles: List<ReviewTitle>,
    memory: FocusMemory,
    onOpen: (ReviewTitle) -> Unit,
    modifier: Modifier,
) {
    Column(modifier, verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(icon, contentDescription = null, tint = KinoraColors.Muted, modifier = Modifier.size(18.dp))
            Spacer(Modifier.width(8.dp))
            Text(heading, style = MaterialTheme.typography.titleLarge, color = KinoraColors.Text)
        }
        titles.forEachIndexed { index, title ->
            val shape = RoundedCornerShape(10.dp)
            Surface(
                onClick = { onOpen(title) },
                shape = ClickableSurfaceDefaults.shape(shape),
                border = focusBorder(shape),
                scale = ClickableSurfaceDefaults.scale(focusedScale = 1.02f),
                colors = ClickableSurfaceDefaults.colors(
                    containerColor = KinoraColors.Surface,
                    contentColor = KinoraColors.Text,
                    focusedContainerColor = KinoraColors.SurfaceRaised,
                    focusedContentColor = KinoraColors.Text,
                ),
                modifier = Modifier.fillMaxWidth().remembered(memory, "title:${title.mediaType}:${title.id}"),
            ) {
                Row(Modifier.padding(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("${index + 1}", style = MaterialTheme.typography.titleMedium, color = KinoraColors.Muted, modifier = Modifier.width(24.dp))
                    RemoteImage(
                        ImageUrls.watchImage(title.posterPath, ImageUrls.POSTER),
                        title.title,
                        Modifier.width(36.dp).aspectRatio(2f / 3f).clip(RoundedCornerShape(6.dp)),
                    )
                    Spacer(Modifier.width(12.dp))
                    Column(Modifier.weight(1f)) {
                        Text(title.title, style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        val episodes = title.episodes?.let { if (it == 1) "1 episode" else "$it episodes" }
                        Text(
                            listOfNotNull(ReviewViewModel.hours(title.hours), episodes).joinToString(", "),
                            style = MaterialTheme.typography.bodySmall,
                            color = KinoraColors.Muted,
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun Panel(title: String, modifier: Modifier, content: @Composable () -> Unit) {
    Column(
        modifier.background(KinoraColors.Surface, RoundedCornerShape(12.dp)).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(title, style = MaterialTheme.typography.titleMedium, color = KinoraColors.Text)
        content()
    }
}

@Composable
private fun ShareBar(share: Float) {
    Box(Modifier.fillMaxWidth().height(4.dp).clip(RoundedCornerShape(2.dp)).background(KinoraColors.SurfaceRaised)) {
        Box(Modifier.fillMaxWidth(share.coerceIn(0f, 1f)).height(4.dp).background(KinoraColors.Accent))
    }
}

/** Vertical bars of the values, the highlighted one in the accent color, with a label under each. */
@Composable
private fun Bars(values: List<Double>, highlight: Int?, labels: List<String>) {
    val most = values.maxOrNull()?.takeIf { it > 0 } ?: 1.0
    Row(Modifier.fillMaxWidth().height(110.dp), horizontalArrangement = Arrangement.spacedBy(3.dp), verticalAlignment = Alignment.Bottom) {
        values.forEachIndexed { index, value ->
            Column(
                Modifier.weight(1f).fillMaxHeight(),
                verticalArrangement = Arrangement.Bottom,
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Box(
                    Modifier
                        .fillMaxWidth()
                        .fillMaxHeight((value / most).toFloat().coerceIn(MIN_BAR, 1f) * BAR_SHARE)
                        .clip(RoundedCornerShape(topStart = 3.dp, topEnd = 3.dp))
                        .background(if (index == highlight) KinoraColors.Accent else KinoraColors.SurfaceRaised),
                )
                Text(labels.getOrElse(index) { "" }, style = MaterialTheme.typography.labelSmall, color = KinoraColors.Muted, maxLines = 1)
            }
        }
    }
}

// The smallest bar drawn, so an empty month still shows its slot, and the share of the panel the tallest bar takes.
private const val MIN_BAR = 0.03f
private const val BAR_SHARE = 0.8f

@Composable
private fun TimeOfDay(review: YearReview, memory: FocusMemory, modifier: Modifier) {
    var byDay by rememberSaveable { mutableStateOf(false) }
    Panel("Time of day", modifier) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            ToggleButton("By hour", !byDay, onClick = { byDay = false }, modifier = Modifier.remembered(memory, "byHour"))
            ToggleButton("By day", byDay, onClick = { byDay = true }, modifier = Modifier.remembered(memory, "byDay"))
        }
        if (byDay) {
            val top = review.hoursByWeekday.indices.maxByOrNull { review.hoursByWeekday[it] } ?: 0
            Text("Most watched on ${ReviewViewModel.weekdayName(top)}s", style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted)
            Bars(review.hoursByWeekday, top, (0..6).map { ReviewViewModel.weekdayName(it).take(1) })
        } else {
            val top = review.hoursByHour.indices.maxByOrNull { review.hoursByHour[it] } ?: 0
            Text("Most watched around ${ReviewViewModel.hourName(top)}", style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted)
            Bars(review.hoursByHour, top, (0..23).map { if (it % 6 == 0) ReviewViewModel.hourName(it).substringBefore(' ') else "" })
        }
    }
}
