package com.kinora.tv.ui.browse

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
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyGridScope
import androidx.compose.foundation.lazy.grid.LazyGridState
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.itemsIndexed
import androidx.compose.foundation.lazy.grid.rememberLazyGridState
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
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
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.tv.material3.ClickableSurfaceDefaults
import androidx.tv.material3.Icon
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Surface
import androidx.tv.material3.Text
import com.kinora.tv.core.model.ArtistSort
import com.kinora.tv.core.model.BrowseArtist
import com.kinora.tv.core.model.BrowseFilterKeys
import com.kinora.tv.core.model.BrowseSections
import com.kinora.tv.core.model.PlaylistSummary
import com.kinora.tv.core.model.PlaylistTrack
import com.kinora.tv.core.model.RandomScopes
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.NavTarget
import com.kinora.tv.ui.components.CardShape
import com.kinora.tv.ui.components.DropdownOption
import com.kinora.tv.ui.components.EmptyState
import com.kinora.tv.ui.components.ErrorPanel
import com.kinora.tv.ui.components.FocusMemory
import com.kinora.tv.ui.components.KinoraButton
import com.kinora.tv.ui.components.LoadingIndicator
import com.kinora.tv.ui.components.RemoteImage
import com.kinora.tv.ui.components.TopSection
import com.kinora.tv.ui.components.TvDropdown
import com.kinora.tv.ui.components.WatchCardView
import com.kinora.tv.ui.components.WatchContentTop
import com.kinora.tv.ui.components.WatchScaffold
import com.kinora.tv.ui.components.focusBorder
import com.kinora.tv.ui.components.pageScroll
import com.kinora.tv.ui.components.rememberFocusMemory
import com.kinora.tv.ui.components.remembered
import com.kinora.tv.ui.components.requestFocusWhenPlaced
import com.kinora.tv.ui.components.restore
import com.kinora.tv.ui.components.tryRequestFocus
import com.kinora.tv.ui.detail.DetailViewModel
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.Overscan

/** The singular and plural name of what a page lists, such as movie and movies. */
data class Noun(val singular: String, val plural: String)

// The narrowest a grid column may be, so a 960 dp wide TV shows seven posters or six squares a line.
private val posterColumn = 100.dp
private val squareColumn = 118.dp
private val gridSpacing = Arrangement.spacedBy(16.dp)
private val gridRows = Arrangement.spacedBy(20.dp)
// The grids start at the top of the screen, since the banner or title of each page clears the bar.
private val gridPadding = PaddingValues(
    start = Overscan.horizontal,
    end = Overscan.horizontal,
    top = 0.dp,
    bottom = Overscan.vertical + 8.dp,
)

/**
 * Movies or Shows, every title of the library under the top bar, with the section's banner,
 * the profile's sort and filters, Shuffle, and the keyword a detail page's chip opened it with.
 */
@Composable
fun LibraryScreen(
    viewModel: BrowseViewModel,
    section: TopSection,
    title: String,
    icon: ImageVector,
    noun: Noun,
    onNavigate: (NavTarget) -> Unit,
) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    val gridState = rememberLazyGridState()
    WatchScaffold(section, gridState.pageScroll()) {
        BrowseGrid(viewModel, icon, noun, onNavigate, gridState, lead = { SectionBanner(viewModel.section, title, state) })
    }
}

/** The banner of a section, from the view model's summary. */
@Composable
private fun SectionBanner(section: String, title: String, state: BrowseState) {
    BrowseBanner(
        title = title,
        stats = state.summary?.let { bannerStatsLine(section, it.stats) }.orEmpty(),
        images = state.summary?.images.orEmpty(),
        square = section == BrowseSections.ALBUMS,
        modifier = Modifier.fullBleed(),
    )
}

/** Shuffle for the whole section, with a spinner while it starts and the error when it does not. */
@Composable
private fun ShuffleControl(state: BrowseState, onShuffle: () -> Unit, modifier: Modifier = Modifier) {
    Row(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
        KinoraButton("Shuffle", icon = LucideIcons.Shuffle, onClick = onShuffle, modifier = modifier)
        if (state.busy) LoadingIndicator(size = 24.dp)
        state.message?.let { Text(it, style = MaterialTheme.typography.titleSmall, color = KinoraColors.Danger) }
    }
}

/** The part of a browse page's header that holds the first control, which takes the focus when the page opens. */
enum class FirstFocus { Lead, Above, Controls }

/**
 * The albums of one artist, opened from the Artists tab, as the web Albums tab shows them when
 * filtered to one artist. Shuffle plays the artist's albums, and Every artist goes back to the list.
 */
@Composable
fun ArtistAlbumsScreen(viewModel: BrowseViewModel, fallbackName: String, onNavigate: (NavTarget) -> Unit, onEveryArtist: () -> Unit) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    val gridState = rememberLazyGridState()
    WatchScaffold(null, gridState.pageScroll()) {
        BrowseGrid(viewModel, LucideIcons.Disc3, Noun("album", "albums"), onNavigate, gridState, firstFocus = FirstFocus.Lead, lead = { firstFocus ->
            val name = state.artistName ?: fallbackName
            Column(Modifier.padding(top = WatchContentTop + 8.dp, bottom = 16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                BrowseTitle("Albums by $name", LucideIcons.MicVocal, countLabel(state.total, "album", "albums"))
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                    KinoraButton(
                        "Shuffle",
                        icon = LucideIcons.Shuffle,
                        onClick = viewModel::shuffle,
                        enabled = !state.busy,
                        primary = true,
                        modifier = firstFocus,
                    )
                    KinoraButton("Every artist", icon = LucideIcons.X, onClick = onEveryArtist)
                    if (state.busy) LoadingIndicator(size = 24.dp)
                    state.message?.let { Text(it, style = MaterialTheme.typography.titleSmall, color = KinoraColors.Danger) }
                }
            }
        })
    }
}

/**
 * A grid of the view model's cards under its controls. lead draws what sits above the controls,
 * the banner or a title, and above draws a line between it and the controls. The page's first
 * focus goes to the sort dropdown, or to the modifier lead or above is given when firstFocus names
 * it. The banner takes no focus, so the page opens scrolled to the top with all of it in view. The
 * controls sit in the grid's first line and stay while results reload, so focus is not lost when a
 * filter changes.
 */
@Composable
fun BrowseGrid(
    viewModel: BrowseViewModel,
    icon: ImageVector,
    noun: Noun,
    onNavigate: (NavTarget) -> Unit,
    gridState: LazyGridState,
    lead: @Composable (Modifier) -> Unit,
    above: @Composable (Modifier) -> Unit = {},
    firstFocus: FirstFocus = FirstFocus.Controls,
) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    LaunchedEffect(viewModel) { viewModel.navigation.collect(onNavigate) }
    val firstControl = remember { FocusRequester() }
    // Focus moves to the first control once, after the grid has placed its header, and not again
    // when the header scrolls back into view. Coming back to the page puts it on the card it was on.
    var focusPlaced by rememberSaveable { mutableStateOf(false) }
    val memory = rememberFocusMemory()
    LaunchedEffect(Unit) { if (focusPlaced) memory.restore(firstControl) }
    val albums = viewModel.section == BrowseSections.ALBUMS
    val shape = if (albums) CardShape.Square else CardShape.Poster
    val filters = state.filters
    val filtering = filters.isFilteringIn(viewModel.section) || state.keyword != null

    LazyVerticalGrid(
        columns = GridCells.Adaptive(if (albums) squareColumn else posterColumn),
        state = gridState,
        contentPadding = gridPadding,
        horizontalArrangement = gridSpacing,
        verticalArrangement = gridRows,
        modifier = Modifier.fillMaxSize(),
    ) {
        item(key = "header", span = { GridItemSpan(maxLineSpan) }) {
            LaunchedEffect(Unit) {
                firstControl.requestFocusWhenPlaced { focusPlaced }
            }
            val first = Modifier.focusRequester(firstControl).onFocusChanged { if (it.isFocused) focusPlaced = true }
            fun focusIn(part: FirstFocus) = if (part == firstFocus) first.remembered(memory, "lead") else Modifier
            Column {
                lead(focusIn(FirstFocus.Lead))
                BrowseHeader {
                    above(focusIn(FirstFocus.Above))
                    state.keyword?.let { keyword -> KeywordLine(keyword, noun, viewModel::clearKeyword, memory) }
                    BrowseControls(viewModel, state, noun, onNavigate, memory, if (firstFocus == FirstFocus.Controls) first else Modifier)
                }
            }
        }
        when (val items = state.items) {
            LoadState.Loading -> fullLine("loading") { LoadingMore() }

            is LoadState.Failed -> fullLine("failed") { ErrorPanel(items.message, onRetry = viewModel::load) }

            is LoadState.Ready -> if (items.value.isEmpty()) {
                fullLine("empty") {
                    if (filtering) {
                        EmptyState(icon, "No ${noun.plural} match these filters", "Clear a filter or two to see more.", compact = true)
                    } else {
                        EmptyState(
                            icon,
                            "No ${noun.plural} to play yet",
                            "${noun.plural.replaceFirstChar { it.uppercase() }} show up here once their files are in the library.",
                            compact = true,
                        )
                    }
                }
            } else {
                itemsIndexed(items.value, key = { _, card -> "${card.mediaType}:${card.id}" }) { index, card ->
                    WatchCardView(
                        card,
                        shape,
                        onClick = { viewModel.open(card) },
                        modifier = Modifier
                            .remembered(memory, "${card.mediaType}:${card.id}")
                            .onFocusChanged { if (it.isFocused) viewModel.onCardFocused(index) },
                    )
                }
            }
        }
        if (state.loadingMore) fullLine("more") { LoadingMore() }
    }
}

/** The keyword a detail page's chip opened the page with, and the button that lists every title again. */
@Composable
private fun KeywordLine(keyword: String, noun: Noun, onClear: () -> Unit, memory: FocusMemory) {
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Icon(LucideIcons.Tag, contentDescription = null, tint = KinoraColors.Accent, modifier = Modifier.size(22.dp))
        Text("Tagged $keyword", style = MaterialTheme.typography.titleLarge, color = KinoraColors.Text)
        ChipButton("Every ${noun.singular}", icon = LucideIcons.X, onClick = onClear, modifier = Modifier.remembered(memory, "keyword"))
    }
}

/**
 * The sort and filter bar in the web order. Sort, Genres, then the filters the section offers,
 * Clear filters while any is set, Pick something when exactly one genre is chosen, Shuffle on
 * Movies and Shows, then the count while a filter or keyword narrows the list, since the banner
 * shows the total otherwise. The genre chips open under the bar. sortModifier goes on the sort
 * dropdown, the page's first focus.
 */
@Composable
private fun BrowseControls(
    viewModel: BrowseViewModel,
    state: BrowseState,
    noun: Noun,
    onNavigate: (NavTarget) -> Unit,
    memory: FocusMemory,
    sortModifier: Modifier,
) {
    val section = viewModel.section
    val filters = state.filters
    val offered = BrowseFilterKeys.forSection(section).filter { it != BrowseFilterKeys.DECADE || viewModel.artistId == null }
    var genresChoice by rememberSaveable { mutableStateOf<Boolean?>(null) }
    val genresOpen = genresChoice ?: filters.genres.isNotEmpty()
    val onlyGenre = filters.genres.singleOrNull()?.takeIf { section != BrowseSections.ALBUMS && viewModel.artistId == null }
    FlowRow(
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
        itemVerticalAlignment = Alignment.CenterVertically,
    ) {
        TvDropdown(
            viewModel.sorts.map { DropdownOption(it.key, it.label) },
            state.sort.key,
            viewModel::setSort,
            modifier = Modifier.remembered(memory, "sort").then(sortModifier),
        )
        if (viewModel.artistId == null) {
            ChipButton(
                if (filters.genres.isEmpty()) "Genres" else "Genres (${filters.genres.size})",
                icon = LucideIcons.SlidersHorizontal,
                onClick = { genresChoice = !genresOpen },
                modifier = Modifier.remembered(memory, "genres"),
            )
        }
        offered.forEach { key -> FilterDropdown(key, section, state, viewModel, Modifier.remembered(memory, "filter:$key")) }
        if (filters.isFilteringIn(section)) {
            ChipButton("Clear filters", icon = LucideIcons.X, onClick = viewModel::clearFilters, modifier = Modifier.remembered(memory, "clear"))
        }
        if (onlyGenre != null) {
            ChipButton(
                "Pick something",
                icon = LucideIcons.Dices,
                onClick = {
                    onNavigate(NavTarget.Picker(scope = RandomScopes.GENRE, value = onlyGenre, mediaType = BrowseSections.shuffleTypes(section)))
                },
                modifier = Modifier.remembered(memory, "pick"),
            )
        }
        // Music shows Shuffle and its count beside the tabs, and an artist's albums under the title.
        if (section != BrowseSections.ALBUMS) {
            ShuffleControl(state, viewModel::shuffle, Modifier.remembered(memory, "shuffle"))
            if (filters.isFilteringIn(section) || state.keyword != null) {
                countLabel(state.total, noun.singular, noun.plural)?.let {
                    Text(it, style = MaterialTheme.typography.bodyMedium, color = KinoraColors.Muted)
                }
            }
        }
    }
    if (genresOpen && viewModel.artistId == null) GenreChips(state.options.genres, filters.genres, viewModel::toggleGenre)
}

/** One filter dropdown, where the first choice stands for no filter. */
@Composable
private fun FilterDropdown(key: String, section: String, state: BrowseState, viewModel: BrowseViewModel, modifier: Modifier) {
    val filters = state.filters
    val set = viewModel::setFilters
    when (key) {
        BrowseFilterKeys.WATCH -> TvDropdown(BrowseChoices.watch(section), filters.watch, { v -> set { it.copy(watch = v) } }, modifier)
        BrowseFilterKeys.KIND -> TvDropdown(BrowseChoices.kinds, filters.kind, { v -> set { it.copy(kind = v) } }, modifier)
        BrowseFilterKeys.STATUS -> TvDropdown(BrowseChoices.statuses, filters.status, { v -> set { it.copy(status = v) } }, modifier)
        BrowseFilterKeys.MIN_RATING -> TvDropdown(BrowseChoices.ratings, filters.minRating, { v -> set { it.copy(minRating = v) } }, modifier)
        BrowseFilterKeys.RUNTIME -> TvDropdown(BrowseChoices.runtimes, filters.runtime, { v -> set { it.copy(runtime = v) } }, modifier)
        BrowseFilterKeys.MAX_AGE ->
            TvDropdown(BrowseChoices.ages(state.options.ageRatings), filters.maxAge, { v -> set { it.copy(maxAge = v) } }, modifier)
        BrowseFilterKeys.PICTURE -> TvDropdown(BrowseChoices.pictures, filters.picture, { v -> set { it.copy(picture = v) } }, modifier)
        BrowseFilterKeys.DECADE ->
            TvDropdown(BrowseChoices.decades(state.options.decades), filters.decade, { v -> set { it.copy(decade = v) } }, modifier)
    }
}

private fun LazyGridScope.fullLine(key: String, content: @Composable () -> Unit) {
    item(key = key, span = { GridItemSpan(maxLineSpan) }) { content() }
}

private enum class MusicTab(val label: String, val icon: ImageVector) {
    Albums("Albums", LucideIcons.Disc3),
    Artists("Artists", LucideIcons.MicVocal),
    Playlists("Playlists", LucideIcons.ListMusic),
}

/**
 * Music under the top bar, as the web Music page lays it out. The banner comes first, then the
 * Albums, Artists and Playlists tabs with Shuffle and the count of the open tab, then the tab. The
 * Albums and Artists counts show only while a filter narrows them, since the banner shows their
 * totals otherwise. The first tab takes the focus when the Albums tab opens.
 */
@Composable
fun MusicScreen(
    albums: BrowseViewModel,
    artists: ArtistsViewModel,
    playlists: PlaylistsViewModel,
    onNavigate: (NavTarget) -> Unit,
    onArtist: (BrowseArtist) -> Unit,
    onPlaylist: (Long) -> Unit,
) {
    var tabName by rememberSaveable { mutableStateOf(MusicTab.Albums.name) }
    val tab = MusicTab.valueOf(tabName)
    val albumsState by albums.uiState.collectAsStateWithLifecycle()
    val artistsState by artists.uiState.collectAsStateWithLifecycle()
    val playlistsState by playlists.uiState.collectAsStateWithLifecycle()
    val count = when (tab) {
        MusicTab.Albums -> {
            val filtering = albumsState.filters.isFilteringIn(BrowseSections.ALBUMS) || albumsState.keyword != null
            if (filtering) countLabel(albumsState.total, "album", "albums") else null
        }
        MusicTab.Artists -> {
            val filtering = artistsState.settings.filters.genres.isNotEmpty()
            if (filtering) countLabel(artistsState.total, "artist", "artists") else null
        }
        MusicTab.Playlists -> (playlistsState as? LoadState.Ready)?.value?.let { countLabel(it.own.size + it.shared.size, "playlist", "playlists") }
    }
    val tabs: @Composable (Modifier) -> Unit = { firstFocus ->
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            MusicTab.entries.forEachIndexed { index, entry ->
                ChipButton(
                    entry.label,
                    icon = entry.icon,
                    accent = entry == tab,
                    onClick = { tabName = entry.name },
                    modifier = if (index == 0) firstFocus else Modifier,
                )
            }
            Spacer(Modifier.weight(1f))
            ShuffleControl(albumsState, albums::shuffle)
            count?.let { Text(it, style = MaterialTheme.typography.bodyMedium, color = KinoraColors.Muted) }
        }
    }
    val banner: @Composable (Modifier) -> Unit = { SectionBanner(BrowseSections.ALBUMS, "Music", albumsState) }
    // Each tab keeps its own scroll position.
    val albumsGrid = rememberLazyGridState()
    val artistsGrid = rememberLazyGridState()
    val playlistsGrid = rememberLazyGridState()
    val gridState = when (tab) {
        MusicTab.Albums -> albumsGrid
        MusicTab.Artists -> artistsGrid
        MusicTab.Playlists -> playlistsGrid
    }
    WatchScaffold(TopSection.Music, gridState.pageScroll()) {
        when (tab) {
            MusicTab.Albums ->
                BrowseGrid(albums, LucideIcons.Disc3, Noun("album", "albums"), onNavigate, albumsGrid, banner, tabs, FirstFocus.Above)
            MusicTab.Artists -> ArtistsGrid(artists, onArtist, artistsGrid) {
                banner(Modifier)
                BrowseHeader { tabs(Modifier) }
            }
            MusicTab.Playlists -> PlaylistsGrid(playlists, onPlaylist, playlistsGrid) {
                banner(Modifier)
                BrowseHeader { tabs(Modifier) }
            }
        }
    }
}

@Composable
private fun ArtistsGrid(viewModel: ArtistsViewModel, onArtist: (BrowseArtist) -> Unit, gridState: LazyGridState, top: @Composable () -> Unit) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    var genresChoice by rememberSaveable { mutableStateOf<Boolean?>(null) }
    val genres = state.settings.filters.genres
    val genresOpen = genresChoice ?: genres.isNotEmpty()
    LazyVerticalGrid(
        columns = GridCells.Adaptive(squareColumn),
        state = gridState,
        contentPadding = gridPadding,
        horizontalArrangement = gridSpacing,
        verticalArrangement = gridRows,
        modifier = Modifier.fillMaxSize(),
    ) {
        item(key = "header", span = { GridItemSpan(maxLineSpan) }) {
            Column {
                top()
                BrowseHeader {
                    Row(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
                        TvDropdown(ArtistSort.entries.map { DropdownOption(it.key, it.label) }, state.sort.key, viewModel::setSort)
                        ChipButton(
                            if (genres.isEmpty()) "Genres" else "Genres (${genres.size})",
                            icon = LucideIcons.SlidersHorizontal,
                            onClick = { genresChoice = !genresOpen },
                        )
                        if (genres.isNotEmpty()) ChipButton("Clear genres", icon = LucideIcons.X, onClick = viewModel::clearGenres)
                    }
                    if (genresOpen) GenreChips(state.genres, genres, viewModel::toggleGenre)
                }
            }
        }
        when (val items = state.items) {
            LoadState.Loading -> fullLine("loading") { LoadingMore() }

            is LoadState.Failed -> fullLine("failed") { ErrorPanel(items.message, onRetry = viewModel::load) }

            is LoadState.Ready -> if (items.value.isEmpty()) {
                fullLine("empty") {
                    BrowseMessage(if (genres.isEmpty()) "No artists yet." else "No artists match these filters.")
                }
            } else {
                itemsIndexed(items.value, key = { _, artist -> artist.id }) { index, artist ->
                    ArtistTile(
                        artist,
                        onClick = { onArtist(artist) },
                        modifier = Modifier.onFocusChanged { if (it.isFocused) viewModel.onArtistFocused(index) },
                    )
                }
            }
        }
        if (state.loadingMore) fullLine("more") { LoadingMore() }
    }
}

@Composable
private fun ArtistTile(artist: BrowseArtist, onClick: () -> Unit, modifier: Modifier = Modifier) {
    Column(modifier, horizontalAlignment = Alignment.CenterHorizontally) {
        Surface(
            onClick = onClick,
            shape = ClickableSurfaceDefaults.shape(CircleShape),
            border = focusBorder(RoundedCornerShape(50)),
            scale = ClickableSurfaceDefaults.scale(focusedScale = 1.08f),
            colors = ClickableSurfaceDefaults.colors(containerColor = KinoraColors.SurfaceRaised),
            modifier = Modifier.fillMaxWidth().aspectRatio(1f),
        ) {
            RemoteImage(artist.imageUrl, artist.name, Modifier.fillMaxSize())
            if (artist.imageUrl == null) {
                Icon(LucideIcons.User, contentDescription = null, tint = KinoraColors.Muted, modifier = Modifier.align(Alignment.Center).size(48.dp))
            }
        }
        Text(
            artist.name,
            style = MaterialTheme.typography.titleSmall,
            color = KinoraColors.Text,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(top = 8.dp),
        )
        Text(
            if (artist.albumCount == 1) "1 album" else "${artist.albumCount} albums",
            style = MaterialTheme.typography.bodySmall,
            color = KinoraColors.Muted,
        )
    }
}

@Composable
private fun PlaylistsGrid(viewModel: PlaylistsViewModel, onPlaylist: (Long) -> Unit, gridState: LazyGridState, top: @Composable () -> Unit) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    LazyVerticalGrid(
        columns = GridCells.Adaptive(squareColumn),
        state = gridState,
        contentPadding = gridPadding,
        horizontalArrangement = gridSpacing,
        verticalArrangement = gridRows,
        modifier = Modifier.fillMaxSize(),
    ) {
        item(key = "header", span = { GridItemSpan(maxLineSpan) }) {
            Column { top() }
        }
        when (val lists = state) {
            LoadState.Loading -> fullLine("loading") { LoadingMore() }

            is LoadState.Failed -> fullLine("failed") { ErrorPanel(lists.message, onRetry = viewModel::load) }

            is LoadState.Ready -> {
                val own = lists.value.own
                val shared = lists.value.shared
                if (own.isEmpty() && shared.isEmpty()) {
                    fullLine("empty") { BrowseMessage("No playlists yet. Playlists made on the Music pages show up here.") }
                }
                own.forEach { playlist ->
                    item(key = "own:${playlist.id}") { PlaylistTile(playlist, onClick = { onPlaylist(playlist.id) }) }
                }
                if (shared.isNotEmpty()) {
                    fullLine("sharedTitle") {
                        Text("Shared with you", style = MaterialTheme.typography.headlineSmall, color = KinoraColors.Text)
                    }
                    shared.forEach { playlist ->
                        item(key = "shared:${playlist.id}") { PlaylistTile(playlist, onClick = { onPlaylist(playlist.id) }) }
                    }
                }
            }
        }
    }
}

@Composable
private fun PlaylistTile(playlist: PlaylistSummary, onClick: () -> Unit) {
    val shape = RoundedCornerShape(10.dp)
    Column {
        Surface(
            onClick = onClick,
            shape = ClickableSurfaceDefaults.shape(shape),
            border = focusBorder(shape),
            scale = ClickableSurfaceDefaults.scale(focusedScale = 1.08f),
            colors = ClickableSurfaceDefaults.colors(containerColor = KinoraColors.SurfaceRaised),
            modifier = Modifier.fillMaxWidth().aspectRatio(1f),
        ) {
            PlaylistCover(playlist.coverUrls.firstOrNull(), playlist.name)
        }
        Text(
            playlist.name,
            style = MaterialTheme.typography.titleSmall,
            color = KinoraColors.Text,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(top = 8.dp),
        )
        val length = songsLabel(playlist.trackCount, null)
        Text(
            if (playlist.isOwner) length else "$length from ${playlist.owner.displayName}",
            style = MaterialTheme.typography.bodySmall,
            color = KinoraColors.Muted,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

@Composable
private fun PlaylistCover(url: String?, name: String, modifier: Modifier = Modifier) {
    Box(modifier.fillMaxSize()) {
        RemoteImage(url, name, Modifier.fillMaxSize())
        if (url == null) {
            Icon(LucideIcons.Music, contentDescription = null, tint = KinoraColors.Muted, modifier = Modifier.align(Alignment.Center).size(48.dp))
        }
    }
}

/** One playlist, with Play, Shuffle and every song. Songs without a file cannot be chosen. */
@Composable
fun PlaylistScreen(viewModel: PlaylistViewModel, onNavigate: (NavTarget) -> Unit) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    LaunchedEffect(viewModel) { viewModel.navigation.collect(onNavigate) }
    val listState = rememberLazyListState()
    WatchScaffold(null, listState.pageScroll()) {
        when (val loaded = state) {
            LoadState.Loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { LoadingIndicator() }

            is LoadState.Failed -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                ErrorPanel(loaded.message, onRetry = viewModel::load)
            }

            is LoadState.Ready -> {
                val playlist = loaded.value
                val songs = playlist.songs
                val canPlay = songs.any { it.hasFile }
                val firstFocus = remember { FocusRequester() }
                LaunchedEffect(Unit) { firstFocus.tryRequestFocus() }
                LazyColumn(
                    state = listState,
                    contentPadding = PaddingValues(
                        start = Overscan.horizontal,
                        end = Overscan.horizontal,
                        top = WatchContentTop + 8.dp,
                        bottom = Overscan.vertical + 8.dp,
                    ),
                    verticalArrangement = Arrangement.spacedBy(4.dp),
                    modifier = Modifier.fillMaxSize(),
                ) {
                    item(key = "header") {
                        Row(Modifier.padding(bottom = 20.dp), verticalAlignment = Alignment.Bottom) {
                            Box(Modifier.size(160.dp)) {
                                Surface(shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxSize()) {
                                    PlaylistCover(playlist.coverUrls.firstOrNull(), playlist.name)
                                }
                            }
                            Spacer(Modifier.width(24.dp))
                            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                Text(playlist.name, style = MaterialTheme.typography.displaySmall, color = KinoraColors.Text)
                                playlist.description?.let {
                                    Text(it, style = MaterialTheme.typography.bodyLarge, color = KinoraColors.Muted, maxLines = 2)
                                }
                                val length = songsLabel(playlist.trackCount, playlist.durationSeconds)
                                Text(
                                    if (playlist.isOwner) length else "$length from ${playlist.owner.displayName}",
                                    style = MaterialTheme.typography.titleSmall,
                                    color = KinoraColors.Muted,
                                )
                                if (canPlay) {
                                    Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                                        KinoraButton(
                                            "Play",
                                            icon = LucideIcons.Play,
                                            onClick = { viewModel.play() },
                                            primary = true,
                                            modifier = Modifier.focusRequester(firstFocus),
                                        )
                                        KinoraButton("Shuffle", icon = LucideIcons.Shuffle, onClick = viewModel::shuffle)
                                    }
                                }
                            }
                        }
                    }
                    if (songs.isEmpty()) {
                        item(key = "empty") { BrowseMessage("No songs yet. Songs added to this playlist on the Music pages show up here.") }
                    }
                    itemsIndexed(songs, key = { index, song -> "$index:${song.id}" }) { index, song ->
                        SongRow(
                            index + 1,
                            song,
                            onClick = { viewModel.play(song) },
                            modifier = if (!canPlay && index == 0) Modifier.focusRequester(firstFocus) else Modifier,
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun SongRow(number: Int, song: PlaylistTrack, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val shape = RoundedCornerShape(8.dp)
    Surface(
        onClick = onClick,
        enabled = song.hasFile,
        shape = ClickableSurfaceDefaults.shape(shape),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1.01f),
        colors = ClickableSurfaceDefaults.colors(
            containerColor = Color.Transparent,
            contentColor = KinoraColors.Text,
            focusedContainerColor = Color.White,
            focusedContentColor = Color.Black,
            disabledContainerColor = Color.Transparent,
            disabledContentColor = KinoraColors.Muted,
        ),
        modifier = modifier.fillMaxWidth(0.75f),
    ) {
        Row(Modifier.padding(horizontal = 16.dp, vertical = 10.dp).heightIn(min = 32.dp), verticalAlignment = Alignment.CenterVertically) {
            Text("$number", style = MaterialTheme.typography.titleSmall, modifier = Modifier.width(40.dp))
            Column(Modifier.weight(1f)) {
                Text(song.title, style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                val line = listOfNotNull(song.artistName, song.albumTitle).joinToString(", ")
                if (line.isNotEmpty()) Text(line, style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            if (song.explicit) {
                Text("Explicit", style = MaterialTheme.typography.labelMedium, modifier = Modifier.padding(horizontal = 12.dp))
            }
            if (!song.hasFile) {
                Text("Not downloaded", style = MaterialTheme.typography.labelMedium, modifier = Modifier.padding(horizontal = 12.dp))
            }
            song.durationSeconds?.let { Text(DetailViewModel.formatClock(it.toDouble()), style = MaterialTheme.typography.bodyMedium) }
        }
    }
}
