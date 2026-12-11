package com.kinora.tv.ui.discovery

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
import androidx.compose.runtime.remember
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
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Text
import com.kinora.tv.core.api.ImageUrls
import com.kinora.tv.core.api.KinoraApi
import com.kinora.tv.core.model.CatchupPlan
import com.kinora.tv.core.model.LaterEntry
import com.kinora.tv.core.model.MediaRequestCreate
import com.kinora.tv.core.model.MediaTypes
import com.kinora.tv.player.PlayerRequest
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.NavTarget
import com.kinora.tv.ui.cardTarget
import com.kinora.tv.ui.components.CardShape
import com.kinora.tv.ui.components.DropdownOption
import com.kinora.tv.ui.components.EmptyState
import com.kinora.tv.ui.components.FocusMemory
import com.kinora.tv.ui.components.KinoraButton
import com.kinora.tv.ui.components.LoadingIndicator
import com.kinora.tv.ui.components.PageHeader
import com.kinora.tv.ui.components.ProgressBar
import com.kinora.tv.ui.components.RemoteImage
import com.kinora.tv.ui.components.SectionHeading
import com.kinora.tv.ui.components.StatChip
import com.kinora.tv.ui.components.TopSection
import com.kinora.tv.ui.components.TvDropdown
import com.kinora.tv.ui.components.WatchCardView
import com.kinora.tv.ui.components.WatchContentTop
import com.kinora.tv.ui.components.WatchDates
import com.kinora.tv.ui.components.WatchScaffold
import com.kinora.tv.ui.components.pageScroll
import com.kinora.tv.ui.components.rememberFocusMemory
import com.kinora.tv.ui.components.remembered
import com.kinora.tv.ui.components.restore
import com.kinora.tv.ui.describeError
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.search.SearchViewModel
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

/** The availability filter of the saved titles. */
enum class LaterAvailability(val label: String) {
    Any("Any availability"),
    Ready("Ready to play"),
    Coming("Coming to the library"),
    Missing("Not in library"),
}

/** The orders of the saved titles. */
enum class LaterSort(val label: String) {
    Recent("Recently saved"),
    Oldest("Saved first"),
    Title("Title, A to Z"),
    Newest("Newest release"),
    OldestRelease("Oldest release"),
}

data class LaterPageState(
    val entries: LoadState<List<LaterEntry>> = LoadState.Loading,
    val plans: LoadState<List<CatchupPlan>> = LoadState.Loading,
    val type: String? = null,
    val availability: LaterAvailability = LaterAvailability.Any,
    val sort: LaterSort = LaterSort.Recent,
    val busy: Set<String> = emptySet(),
    val message: String? = null,
    val planMessage: String? = null,
) {
    /** The saved titles after the type and availability filters, in the chosen order. */
    fun visible(): List<LaterEntry> {
        val all = (entries as? LoadState.Ready)?.value.orEmpty()
        val filtered = all.filter { entry ->
            (type == null || entry.mediaType == type) && when (availability) {
                LaterAvailability.Any -> true
                LaterAvailability.Ready -> entry.card?.playable == true
                LaterAvailability.Coming -> entry.card?.playable == false
                LaterAvailability.Missing -> entry.card == null
            }
        }
        return when (sort) {
            LaterSort.Recent -> filtered
            LaterSort.Oldest -> filtered.reversed()
            LaterSort.Title -> filtered.sortedBy { it.title.lowercase() }
            // Titles without a year sort last either way.
            LaterSort.Newest -> filtered.sortedWith(compareBy<LaterEntry> { it.year == null }.thenByDescending { it.year ?: 0 })
            LaterSort.OldestRelease -> filtered.sortedWith(compareBy<LaterEntry> { it.year == null }.thenBy { it.year ?: 0 })
        }
    }
}

/** Up Later, the saved titles and the catch-up plans of the profile. */
class LaterViewModel(private val api: KinoraApi) : ViewModel() {
    private val state = MutableStateFlow(LaterPageState())
    val uiState: StateFlow<LaterPageState> = state.asStateFlow()
    private val targets = Channel<NavTarget>(Channel.BUFFERED)
    val navigation: Flow<NavTarget> = targets.receiveAsFlow()

    init {
        load()
    }

    fun load() {
        viewModelScope.launch {
            val entries = try {
                LoadState.Ready(api.later().entries)
            } catch (_: IOException) {
                LoadState.Failed("Up Later could not be loaded.")
            }
            state.update { it.copy(entries = entries) }
        }
        viewModelScope.launch {
            val plans = try {
                LoadState.Ready(api.catchupPlans().plans)
            } catch (_: IOException) {
                LoadState.Failed("The plans could not be loaded.")
            }
            state.update { it.copy(plans = plans) }
        }
    }

    fun setType(type: String?) = state.update { it.copy(type = type) }

    fun setAvailability(availability: LaterAvailability) = state.update { it.copy(availability = availability) }

    fun setSort(sort: LaterSort) = state.update { it.copy(sort = sort) }

    fun clearFilters() = state.update { it.copy(type = null, availability = LaterAvailability.Any) }

    /** Plays a playable movie or a card without a page, else opens the title's page. */
    fun open(entry: LaterEntry) {
        val card = entry.card ?: return
        val target = if (card.playable && (card.mediaType == MediaTypes.MOVIE || !MediaTypes.hasDetail(card.mediaType))) {
            NavTarget.Play(PlayerRequest(card.mediaType, card.id))
        } else {
            cardTarget(card.copy(playable = false)) ?: cardTarget(card)
        }
        target?.let { targets.trySend(it) }
    }

    fun remove(entry: LaterEntry) = busy("entry:${entry.id}", "Up Later did not change.") {
        api.removeLaterEntry(entry.id)
        state.update { current ->
            val list = (current.entries as? LoadState.Ready)?.value.orEmpty().filterNot { it.id == entry.id }
            current.copy(entries = LoadState.Ready(list))
        }
    }

    fun request(entry: LaterEntry) {
        val externalId = entry.externalId ?: return
        busy("entry:${entry.id}", "The request was not sent.") {
            val created = api.createRequest(MediaRequestCreate(entry.mediaType, externalId, entry.title, entry.posterPath, entry.year))
            state.update { current ->
                val list = (current.entries as? LoadState.Ready)?.value.orEmpty().map {
                    if (it.id == entry.id) it.copy(requestStatus = created.status) else it
                }
                current.copy(entries = LoadState.Ready(list))
            }
        }
    }

    fun playNext(plan: CatchupPlan) {
        val next = plan.nextEpisodes.firstOrNull() ?: return
        targets.trySend(NavTarget.Play(PlayerRequest(next.mediaType, next.id)))
    }

    fun openShow(plan: CatchupPlan) {
        targets.trySend(NavTarget.Detail(plan.seriesType, plan.seriesId))
    }

    fun removePlan(plan: CatchupPlan) = busy("plan:${plan.seriesType}:${plan.seriesId}", "The plan did not change.", plan = true) {
        api.removeCatchupPlan(plan.seriesType, plan.seriesId)
        state.update { current ->
            val list = (current.plans as? LoadState.Ready)?.value.orEmpty().filterNot {
                it.seriesType == plan.seriesType && it.seriesId == plan.seriesId
            }
            current.copy(plans = LoadState.Ready(list))
        }
    }

    private fun busy(key: String, failure: String, plan: Boolean = false, action: suspend () -> Unit) {
        if (key in state.value.busy) return
        state.update { it.copy(busy = it.busy + key, message = null, planMessage = null) }
        viewModelScope.launch {
            try {
                action()
            } catch (error: IOException) {
                val text = describeError(error, failure)
                state.update { if (plan) it.copy(planMessage = text) else it.copy(message = text) }
            } finally {
                state.update { it.copy(busy = it.busy - key) }
            }
        }
    }

    companion object {
        fun typeLabel(type: String): String = when (type) {
            MediaTypes.MOVIE -> "Movie"
            MediaTypes.SHOW -> "Show"
            MediaTypes.ANIME -> "Anime"
            MediaTypes.ALBUM -> "Album"
            else -> type.replaceFirstChar { it.uppercase() }
        }

        /** True when a title outside the library may be requested now. */
        fun canRequest(entry: LaterEntry): Boolean = entry.card == null && entry.externalId != null &&
            (entry.requestStatus == null || entry.requestStatus == "denied" || entry.requestStatus == "cancelled")

        /** The status of a title outside the library that cannot be requested now. */
        fun statusLabel(entry: LaterEntry): String = when (entry.requestStatus) {
            "pending" -> "Requested"
            "approved" -> "Downloading soon"
            "denied" -> "Request declined"
            "cancelled" -> "Request cancelled"
            else -> "Not in library"
        }


        /** Season 2 starts Monday, March 3, or Catch-up plan when no premiere is known. */
        fun planTitle(plan: CatchupPlan): String {
            val premiere = plan.premiere ?: return "Catch-up plan"
            val date = WatchDates.day(premiere.date) ?: return "Catch-up plan"
            return "Season ${premiere.season} starts ${WatchDates.formatDay(date, "EEEE, MMMM d")}"
        }

        fun planStatus(plan: CatchupPlan): String = when {
            plan.done -> "All caught up"
            plan.dueToday > 0 -> "${plan.dueToday} due today"
            (plan.daysLeft ?: 0) < 0 -> "Date passed"
            else -> "On track"
        }

        fun percent(plan: CatchupPlan): Int = if (plan.done || plan.episodesAired <= 0) {
            100
        } else {
            Math.round((plan.episodesAired - plan.episodesLeft) * 100.0 / plan.episodesAired).toInt()
        }

        fun pace(plan: CatchupPlan): String = when {
            plan.perDay <= 0 -> "No pace set"
            plan.perDay == 1 -> "1 a day"
            else -> "${plan.perDay} a day"
        }

        /** The label and value of the plan's date figure. today counts days since 1970. */
        fun dateFigure(plan: CatchupPlan, today: Long = WatchDates.today()): Pair<String, String> {
            val date = WatchDates.day(plan.targetDate) ?: WatchDates.day(plan.premiere?.date) ?: return "No date set" to "Not set"
            val days = date - today
            val label = when {
                days < 0 -> "Date passed"
                days == 0L -> "Today"
                days == 1L -> "Tomorrow"
                else -> "In $days days"
            }
            val sameYear = WatchDates.yearOf(date) == WatchDates.yearOf(today)
            return label to WatchDates.formatDay(date, if (sameYear) "MMM d" else "MMM d, yyyy")
        }

        fun summary(plan: CatchupPlan): String = when {
            plan.done -> "All caught up."
            plan.perDay > 0 -> "${plan.episodesLeft} episodes left, about ${plan.perDay} episodes a day."
            else -> "${plan.episodesLeft} episodes left to watch."
        }

        fun dueLine(plan: CatchupPlan): String {
            val due = when (plan.dueToday) {
                0 -> "Nothing due today."
                1 -> "1 episode due today."
                else -> "${plan.dueToday} episodes due today."
            }
            return if (plan.missingFiles > 0) "$due ${plan.missingFiles} of the episodes left have no file yet." else due
        }
    }
}

/** Up Later, the web page for the remote. Saved titles first, then the catch-up plans. */
@Composable
fun LaterScreen(viewModel: LaterViewModel, onNavigate: (NavTarget) -> Unit) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    val listState = rememberLazyListState()
    val memory = rememberFocusMemory()
    val first = remember { FocusRequester() }
    LaunchedEffect(viewModel) { viewModel.navigation.collect(onNavigate) }
    val loaded = state.entries !is LoadState.Loading && state.plans !is LoadState.Loading
    LaunchedEffect(loaded) { if (loaded) memory.restore(first) }
    val entries = (state.entries as? LoadState.Ready)?.value.orEmpty()
    val plans = (state.plans as? LoadState.Ready)?.value.orEmpty()

    WatchScaffold(TopSection.Later, listState.pageScroll()) {
        LazyColumn(
            state = listState,
            contentPadding = PaddingValues(top = WatchContentTop + 8.dp, bottom = Overscan.vertical + 24.dp),
            verticalArrangement = Arrangement.spacedBy(24.dp),
            modifier = Modifier.fillMaxSize(),
        ) {
            item(key = "header") {
                val chips = if (!loaded || (entries.isEmpty() && plans.isEmpty())) {
                    emptyList()
                } else {
                    listOf(
                        "${entries.size} saved",
                        "${entries.count { it.card != null }} in the library",
                        if (plans.size == 1) "1 plan" else "${plans.size} plans",
                    )
                }
                PageHeader(
                    LucideIcons.Bookmark,
                    "Up Later",
                    "Titles saved for later and plans to catch up before a new season.",
                    Modifier.padding(horizontal = Overscan.horizontal),
                    chips,
                )
            }
            when {
                !loaded -> item(key = "loading") {
                    Box(Modifier.fillMaxWidth().padding(32.dp), contentAlignment = Alignment.Center) { LoadingIndicator() }
                }

                entries.isEmpty() && plans.isEmpty() && state.entries is LoadState.Ready && state.plans is LoadState.Ready -> item(key = "empty") {
                    EmptyState(
                        LucideIcons.Bookmark,
                        "Nothing saved yet",
                        "Keep titles for later and plan to finish a show before its next season starts.",
                        Modifier.padding(horizontal = Overscan.horizontal),
                        actions = listOf(
                            "Browse" to { onNavigate(NavTarget.Section(TopSection.Home)) },
                            "Search" to { onNavigate(NavTarget.Section(TopSection.Search)) },
                        ),
                        firstAction = first,
                    )
                }

                else -> {
                    item(key = "saved") { SavedTitles(state, viewModel, memory, first, onNavigate) }
                    item(key = "plans") { Plans(state, plans, viewModel, memory, onNavigate) }
                }
            }
        }
    }
}

@Composable
private fun SavedTitles(
    state: LaterPageState,
    viewModel: LaterViewModel,
    memory: FocusMemory,
    first: FocusRequester,
    onNavigate: (NavTarget) -> Unit,
) {
    val all = (state.entries as? LoadState.Ready)?.value.orEmpty()
    val visible = state.visible()
    val types = all.map { it.mediaType }.distinct()
    Column {
        SectionHeading(LucideIcons.Bookmark, "Saved titles", all.size, Modifier.padding(horizontal = Overscan.horizontal)) {
            if (all.isNotEmpty()) {
                if (types.size >= 2) {
                    TvDropdown(
                        listOf(DropdownOption<String?>(null, "All types")) + types.map { DropdownOption<String?>(it, LaterViewModel.typeLabel(it)) },
                        state.type,
                        viewModel::setType,
                        modifier = Modifier.remembered(memory, "type"),
                        width = 200.dp,
                    )
                }
                TvDropdown(
                    LaterAvailability.entries.map { DropdownOption(it, it.label) },
                    state.availability,
                    viewModel::setAvailability,
                    modifier = Modifier.remembered(memory, "availability"),
                    width = 240.dp,
                )
                TvDropdown(
                    LaterSort.entries.map { DropdownOption(it, it.label) },
                    state.sort,
                    viewModel::setSort,
                    modifier = Modifier.remembered(memory, "sort"),
                    width = 220.dp,
                )
            }
        }
        state.message?.let {
            Text(
                it,
                style = MaterialTheme.typography.titleSmall,
                color = KinoraColors.Danger,
                modifier = Modifier.padding(horizontal = Overscan.horizontal),
            )
        }
        when {
            state.entries is LoadState.Failed -> Text(
                (state.entries as LoadState.Failed).message,
                style = MaterialTheme.typography.titleSmall,
                color = KinoraColors.Danger,
                modifier = Modifier.padding(horizontal = Overscan.horizontal),
            )

            all.isEmpty() -> EmptyState(
                LucideIcons.Bookmark,
                "Nothing saved yet",
                "Use Up Later on a title, or on a search result that is not in the library, to keep it here.",
                Modifier.padding(horizontal = Overscan.horizontal),
                compact = true,
                actions = listOf("Search" to { onNavigate(NavTarget.Section(TopSection.Search)) }),
                firstAction = first,
            )

            visible.isEmpty() -> EmptyState(
                LucideIcons.Bookmark,
                "No saved titles match",
                "Change the type or availability to see the rest.",
                Modifier.padding(horizontal = Overscan.horizontal),
                compact = true,
                actions = listOf("Clear filters" to viewModel::clearFilters),
            )

            else -> LazyRow(
                contentPadding = PaddingValues(horizontal = Overscan.horizontal, vertical = 12.dp),
                horizontalArrangement = Arrangement.spacedBy(20.dp),
            ) {
                items(visible, key = { it.id }) { entry ->
                    val index = visible.indexOf(entry)
                    SavedTile(entry, "entry:${entry.id}" in state.busy, memory, if (index == 0) first else null, viewModel)
                }
            }
        }
    }
}

@Composable
private fun SavedTile(entry: LaterEntry, busy: Boolean, memory: FocusMemory, first: FocusRequester?, viewModel: LaterViewModel) {
    val card = entry.card
    val focus = Modifier.remembered(memory, "entry:${entry.id}").then(if (first != null) Modifier.focusRequester(first) else Modifier)
    Column(Modifier.width(CardShape.Poster.width)) {
        if (card != null) {
            WatchCardView(card, CardShape.Poster, onClick = { viewModel.open(entry) }, modifier = focus)
        } else {
            Box(Modifier.fillMaxWidth().aspectRatio(2f / 3f).clip(RoundedCornerShape(10.dp))) {
                RemoteImage(ImageUrls.watchImage(entry.posterPath, ImageUrls.POSTER), entry.title, Modifier.fillMaxSize())
                Text(
                    "Not in library",
                    style = MaterialTheme.typography.labelMedium,
                    color = Color.White,
                    modifier = Modifier
                        .align(Alignment.TopStart)
                        .padding(8.dp)
                        .background(Color.Black.copy(alpha = 0.7f), RoundedCornerShape(6.dp))
                        .padding(horizontal = 8.dp, vertical = 3.dp),
                )
            }
            Text(
                entry.title,
                style = MaterialTheme.typography.titleSmall,
                color = KinoraColors.Text,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.padding(top = 8.dp),
            )
            Text(
                SearchViewModel.requestLabel(entry.requestStatus) ?: entry.year?.toString() ?: "Not requested",
                style = MaterialTheme.typography.bodySmall,
                color = KinoraColors.Muted,
            )
        }
        Spacer(Modifier.height(6.dp))
        // Chips and buttons wrap onto a second line when the tile is too narrow for them.
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            val typeChip = if (card == null && entry.requestStatus != null && entry.year != null) {
                "${LaterViewModel.typeLabel(entry.mediaType)}, ${entry.year}"
            } else {
                LaterViewModel.typeLabel(entry.mediaType)
            }
            StatChip(typeChip, color = KinoraColors.Muted)
            val stateChip = when {
                card == null && entry.requestStatus != null -> null
                card?.playable == true -> "Ready to play"
                card != null -> "Coming"
                else -> "Not requested"
            }
            stateChip?.let { StatChip(it, color = if (card?.playable == true) KinoraColors.Success else KinoraColors.Muted) }
        }
        Spacer(Modifier.height(6.dp))
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            if (card == null) {
                if (LaterViewModel.canRequest(entry)) {
                    KinoraButton(
                        "Request",
                        onClick = { viewModel.request(entry) },
                        enabled = !busy,
                        modifier = Modifier.remembered(memory, "request:${entry.id}"),
                    )
                } else {
                    KinoraButton(LaterViewModel.statusLabel(entry), onClick = {}, enabled = false)
                }
            }
            KinoraButton(
                "Remove",
                onClick = { viewModel.remove(entry) },
                icon = LucideIcons.Trash2,
                enabled = !busy,
                modifier = Modifier.remembered(memory, "remove:${entry.id}"),
            )
        }
    }
}

@Composable
private fun Plans(state: LaterPageState, plans: List<CatchupPlan>, viewModel: LaterViewModel, memory: FocusMemory, onNavigate: (NavTarget) -> Unit) {
    Column(Modifier.padding(horizontal = Overscan.horizontal)) {
        SectionHeading(LucideIcons.CalendarClock, "Catch-up plans", plans.size)
        state.planMessage?.let { Text(it, style = MaterialTheme.typography.titleSmall, color = KinoraColors.Danger) }
        when {
            state.plans is LoadState.Failed -> Text(
                (state.plans as LoadState.Failed).message,
                style = MaterialTheme.typography.titleSmall,
                color = KinoraColors.Danger,
            )

            plans.isEmpty() -> EmptyState(
                LucideIcons.CalendarClock,
                "No plans yet",
                "A show with a new season on the calendar offers one on its page.",
                compact = true,
                actions = listOf("Browse" to { onNavigate(NavTarget.Section(TopSection.Home)) }),
            )

            else -> Column(verticalArrangement = Arrangement.spacedBy(16.dp)) {
                plans.forEach { plan -> PlanCard(plan, "plan:${plan.seriesType}:${plan.seriesId}" in state.busy, memory, viewModel) }
            }
        }
    }
}

@Composable
private fun PlanCard(plan: CatchupPlan, busy: Boolean, memory: FocusMemory, viewModel: LaterViewModel) {
    val key = "${plan.seriesType}:${plan.seriesId}"
    Row(
        Modifier
            .fillMaxWidth()
            .background(KinoraColors.Surface, RoundedCornerShape(14.dp))
            .padding(14.dp),
    ) {
        Box(Modifier.width(280.dp).aspectRatio(21f / 9f).clip(RoundedCornerShape(10.dp))) {
            RemoteImage(ImageUrls.watchImage(plan.backdropPath ?: plan.posterPath, ImageUrls.STILL), plan.title, Modifier.fillMaxSize())
            StatChip(LaterViewModel.planStatus(plan), Modifier.align(Alignment.TopEnd).padding(8.dp))
        }
        Spacer(Modifier.width(18.dp))
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(plan.title, style = MaterialTheme.typography.titleLarge, color = KinoraColors.Text, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(LaterViewModel.planTitle(plan), style = MaterialTheme.typography.bodyMedium, color = KinoraColors.Muted)
            val percent = LaterViewModel.percent(plan)
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    "${plan.episodesAired - plan.episodesLeft} of ${plan.episodesAired} episodes watched",
                    style = MaterialTheme.typography.bodySmall,
                    color = KinoraColors.Text,
                    modifier = Modifier.weight(1f),
                )
                Text("$percent%", style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted)
            }
            ProgressBar(percent / 100f)
            Row(horizontalArrangement = Arrangement.spacedBy(24.dp)) {
                Figure("Episodes left", plan.episodesLeft.toString())
                Figure("Pace", LaterViewModel.pace(plan))
                val (label, value) = LaterViewModel.dateFigure(plan)
                Figure(label, value)
            }
            val finish = LaterViewModel.dateFigure(plan).second.takeIf { plan.targetDate != null }
            Text(
                (finish?.let { "Finish by $it. " } ?: "") + LaterViewModel.summary(plan),
                style = MaterialTheme.typography.bodySmall,
                color = KinoraColors.Muted,
            )
            Text(LaterViewModel.dueLine(plan), style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted)
            val next = plan.nextEpisodes.firstOrNull()
            next?.let {
                Text(
                    "Up next ${it.code}" + (it.title?.let { title -> " · $title" } ?: ""),
                    style = MaterialTheme.typography.bodySmall,
                    color = KinoraColors.Text,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                if (next != null) {
                    KinoraButton(
                        "Play ${next.code}",
                        onClick = { viewModel.playNext(plan) },
                        icon = LucideIcons.Play,
                        primary = true,
                        modifier = Modifier.remembered(memory, "planPlay:$key"),
                    )
                }
                KinoraButton(
                    "Open show",
                    onClick = { viewModel.openShow(plan) },
                    icon = LucideIcons.Tv,
                    modifier = Modifier.remembered(memory, "planOpen:$key"),
                )
                KinoraButton(
                    "Remove",
                    onClick = { viewModel.removePlan(plan) },
                    icon = LucideIcons.Trash2,
                    enabled = !busy,
                    modifier = Modifier.remembered(memory, "planRemove:$key"),
                )
            }
        }
    }
}

@Composable
private fun Figure(label: String, value: String) {
    Column {
        Text(label, style = MaterialTheme.typography.labelSmall, color = KinoraColors.Muted)
        Text(value, style = MaterialTheme.typography.titleSmall, color = KinoraColors.Text)
    }
}
