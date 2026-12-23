package com.kinora.tv.ui.detail

import android.content.ActivityNotFoundException
import android.content.Intent
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.net.toUri
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.tv.material3.Button
import androidx.tv.material3.ButtonDefaults
import androidx.tv.material3.ClickableSurfaceDefaults
import androidx.tv.material3.Icon
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Surface
import androidx.tv.material3.Text
import coil3.compose.AsyncImage
import com.kinora.tv.core.api.ImageUrls
import com.kinora.tv.core.model.MediaTypes
import com.kinora.tv.core.model.WatchCard
import com.kinora.tv.core.model.WatchDetail
import com.kinora.tv.core.model.WatchExtra
import com.kinora.tv.core.model.WatchPerson
import com.kinora.tv.core.model.WatchTrack
import com.kinora.tv.player.ArrivingBanner
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.NavTarget
import com.kinora.tv.ui.components.Backdrop
import com.kinora.tv.ui.components.DropdownOption
import com.kinora.tv.ui.components.ErrorPanel
import com.kinora.tv.ui.components.FocusMemory
import com.kinora.tv.ui.components.KinoraButton
import com.kinora.tv.ui.components.LoadingIndicator
import com.kinora.tv.ui.components.LocalLibraryAccess
import com.kinora.tv.ui.components.ProgressBar
import com.kinora.tv.ui.components.RemoteImage
import com.kinora.tv.ui.components.TvDropdown
import com.kinora.tv.ui.components.WatchCardView
import com.kinora.tv.ui.components.WatchContentTop
import com.kinora.tv.ui.components.WatchScaffold
import com.kinora.tv.ui.components.cardShapeFor
import com.kinora.tv.ui.components.focusBorder
import com.kinora.tv.ui.components.pageScroll
import com.kinora.tv.ui.components.rememberFocusMemory
import com.kinora.tv.ui.components.remembered
import com.kinora.tv.ui.components.restore
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.Overscan
import kotlinx.coroutines.delay

/**
 * The detail page as the web Watch mode lays it out. The hero carries the info line, genres,
 * keywords, tagline, overview and the play buttons with the More menu, then a series' catch-up
 * planner and playback choices. Below come the episodes or tracks, Cast, Crew, More Like This,
 * Extras, Part of, the bookmarks and clips, and the soundtrack. Up and down move between the
 * sections and left and right along one.
 */
@Composable
fun DetailScreen(viewModel: DetailViewModel, onNavigate: (NavTarget) -> Unit) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    val listState = rememberLazyListState()
    LaunchedEffect(viewModel) { viewModel.navigation.collect(onNavigate) }
    val detail = state.detail
    WatchScaffold(
        null,
        listState.pageScroll(),
        background = {
            (detail as? LoadState.Ready)?.value?.let {
                Backdrop(ImageUrls.watchImage(it.backdropPath ?: it.posterPath, ImageUrls.BACKDROP))
            }
        },
    ) {
        when (detail) {
            LoadState.Loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { LoadingIndicator() }

            is LoadState.Failed -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                ErrorPanel(detail.message, onRetry = viewModel::load)
            }

            is LoadState.Ready -> {
                DetailContent(detail.value, state, viewModel, listState)
                DetailDialogs(state.dialog, detail.value.title, DetailActions.deleteTitle(detail.value), viewModel)
            }
        }
    }
}

@Composable
private fun DetailContent(detail: WatchDetail, state: DetailState, viewModel: DetailViewModel, listState: LazyListState) {
    val memory = rememberFocusMemory()
    val firstButton = remember { FocusRequester() }
    LaunchedEffect(detail.id) {
        memory.restore(firstButton)
        // The first button sits on the opening screen, so the page stays at its top and the bar shows.
        if (memory.key?.startsWith(HERO_KEY) != false) listState.scrollToItem(0)
    }
    val access = LocalLibraryAccess.current
    val season = detail.seasons.getOrNull(state.seasonIndex) ?: detail.seasons.firstOrNull()

    LazyColumn(
        state = listState,
        contentPadding = PaddingValues(top = WatchContentTop + 8.dp, bottom = Overscan.vertical + 24.dp),
        verticalArrangement = Arrangement.spacedBy(28.dp),
        modifier = Modifier.fillMaxSize(),
    ) {
        item(key = "hero") { Hero(detail, state, viewModel, memory, firstButton) }
        if (season != null) {
            item(key = "episodesHeader") {
                EpisodesHeader(
                    detail = detail,
                    seasonIndex = state.seasonIndex,
                    onSelect = viewModel::selectSeason,
                    memory = memory,
                    menuOpen = state.menu == MenuTarget.Season,
                    menuEntries = DetailActions.seasonEntries(detail, season),
                    onOpenMenu = { viewModel.openMenu(MenuTarget.Season) },
                    onCloseMenu = viewModel::closeMenu,
                    onMenuSelect = { viewModel.select(MenuTarget.Season, it) },
                )
            }
            items(season.episodes, key = { "episode:${it.mediaType}:${it.id}" }) { episode ->
                val target = MenuTarget.Episode(episode)
                EpisodeRow(
                    episode = episode,
                    marking = state.markingEpisode == episode.id,
                    menuOpen = (state.menu as? MenuTarget.Episode)?.episode?.id == episode.id,
                    menuEntries = DetailActions.episodeEntries(detail, episode),
                    memory = memory,
                    onPlay = { viewModel.playEpisode(episode) },
                    onToggleWatched = { viewModel.toggleEpisodeWatched(episode) },
                    onOpenMenu = { viewModel.openMenu(target) },
                    onCloseMenu = viewModel::closeMenu,
                    onSelect = { viewModel.select(target, it) },
                )
            }
            // The season's own extras follow its episodes and change with the season picked.
            seasonExtraGroups(season.extras).forEach { (heading, extras) ->
                item(key = "seasonExtras:${season.seasonNumber}:$heading") {
                    ExtrasRow(heading, extras, extrasBackdrop(detail), memory, viewModel::playExtra)
                }
            }
        }
        state.listening?.let { listening ->
            item(key = "listening") {
                ListeningPanel(
                    title = detail.title,
                    listening = listening,
                    saving = state.listeningSaving,
                    memory = memory,
                    menuOpen = state.menu == MenuTarget.Listening,
                    menuEntries = viewModel.menuEntries(MenuTarget.Listening),
                    onLike = viewModel::toggleLike,
                    onRate = viewModel::rate,
                    onOpenMenu = { viewModel.openMenu(MenuTarget.Listening) },
                    onCloseMenu = viewModel::closeMenu,
                    onSelect = { viewModel.select(MenuTarget.Listening, it) },
                )
            }
        }
        if (detail.tracks.isNotEmpty()) {
            item(key = "tracksTitle") { SectionTitle("Tracks") }
            items(detail.tracks, key = { "track:${it.id}" }) { track ->
                TrackRow(track, detail.artist, Modifier.remembered(memory, "track:${track.id}")) { viewModel.playTrack(track) }
            }
        }
        if (detail.mediaType == MediaTypes.ALBUM && state.soundtrackFor.isNotEmpty()) {
            item(key = "soundtrackFor") {
                SoundtrackFor(state.soundtrackFor, memory) { title -> viewModel.openTitle(title.mediaType, title.id) }
            }
        }
        if (detail.topCast.isNotEmpty()) {
            item(key = "cast") { Cast(detail, memory, viewModel::openPerson) }
        }
        if (detail.directors.isNotEmpty() || detail.writers.isNotEmpty() || detail.studios.isNotEmpty()) {
            item(key = "crew") { Crew(detail, memory, viewModel::openPerson) }
        }
        if (state.similar.isNotEmpty()) {
            item(key = "similar") { MoreLikeThis(state.similar, memory, viewModel::open) }
        }
        val ownExtras = WatchExtra.groups(detail.extras.filter { it.seasonNumber == null })
        if (ownExtras.isNotEmpty()) {
            item(key = "extrasTitle") { SectionTitle("Extras") }
            ownExtras.forEach { (heading, extras) ->
                item(key = "extras:$heading") { ExtrasRow(heading, extras, extrasBackdrop(detail), memory, viewModel::playExtra) }
            }
        }
        if (detail.collections.isNotEmpty()) {
            item(key = "collections") { PartOf(detail, memory, viewModel::openCollection) }
        }
        if (state.moments.bookmarks.isNotEmpty() || state.moments.clips.isNotEmpty()) {
            item(key = "moments") { Moments(state.moments.bookmarks, state.moments.clips, memory, viewModel::playBookmark) { viewModel.openClips() } }
        }
        if (access.music && state.soundtracks.isNotEmpty()) {
            item(key = "soundtrack") { SoundtrackRow(state.soundtracks, memory) { viewModel.openTitle(MediaTypes.ALBUM, it) } }
        }
    }
}

private fun extrasBackdrop(detail: WatchDetail): String? = ImageUrls.watchImage(detail.backdropPath ?: detail.posterPath, "w780")

// Focus memory keys of the hero start with this, so returning to one keeps the page at its top.
private const val HERO_KEY = "hero:"

@Composable
private fun Hero(detail: WatchDetail, state: DetailState, viewModel: DetailViewModel, memory: FocusMemory, firstButton: FocusRequester) {
    val series = detail.mediaType == MediaTypes.SHOW || detail.mediaType == MediaTypes.ANIME
    // The hero fills the first screen, so the sections below start out of sight as on the web page.
    Column(
        Modifier
            .padding(horizontal = Overscan.horizontal)
            .fillMaxWidth()
            .heightIn(min = HERO_HEIGHT),
        verticalArrangement = Arrangement.Bottom,
    ) {
        TitleOrLogo(detail)
        detail.artist?.let {
            Text(it, style = MaterialTheme.typography.titleLarge, color = Color.White.copy(alpha = 0.8f), modifier = Modifier.padding(top = 4.dp))
        }
        Spacer(Modifier.height(10.dp))
        InfoLine(detail)
        if (detail.genres.isNotEmpty()) {
            Spacer(Modifier.height(8.dp))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                detail.genres.forEach { GenreChip(it) }
            }
        }
        if (detail.keywords.isNotEmpty()) {
            Spacer(Modifier.height(8.dp))
            Keywords(detail, state.allKeywords, memory, viewModel)
        }
        detail.tagline?.takeIf { it.isNotBlank() }?.let {
            Spacer(Modifier.height(8.dp))
            Text(it, style = MaterialTheme.typography.titleMedium, fontStyle = FontStyle.Italic, color = Color.White.copy(alpha = 0.9f))
        }
        detail.overview?.let {
            Spacer(Modifier.height(8.dp))
            // The text keeps to the left of the picture while the buttons below may use the full width.
            Text(
                it,
                style = MaterialTheme.typography.bodyLarge,
                color = KinoraColors.Text,
                maxLines = 3,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.fillMaxWidth(HERO_TEXT_SHARE),
            )
        }
        detail.progress?.fraction()?.let {
            Spacer(Modifier.height(12.dp))
            ProgressBar(it, Modifier.width(320.dp))
        }
        Spacer(Modifier.height(18.dp))
        PlayButtons(detail, state, viewModel, memory, firstButton)
        if (viewModel.showsArriving) {
            ArrivingBanner(
                load = viewModel::arriving,
                prepare = viewModel::preparePartial,
                onPlay = viewModel::playWhileDownloading,
                modifier = Modifier.padding(top = 16.dp),
            )
        }
        if (!detail.playable) {
            Spacer(Modifier.height(12.dp))
            Text("Nothing of this title can play yet.", style = MaterialTheme.typography.titleSmall, color = KinoraColors.Muted)
        }
        (state.message ?: state.version?.error)?.let {
            Spacer(Modifier.height(12.dp))
            Text(it, style = MaterialTheme.typography.titleSmall, color = KinoraColors.Danger)
        }
        val plan = state.catchup
        if (series && plan != null && DetailActions.showsPlanner(plan)) {
            Spacer(Modifier.height(16.dp))
            CatchupPlanner(
                plan,
                state.catchupDay,
                state.catchupBusy,
                state.catchupError,
                memory,
                viewModel::pickCatchupDay,
                viewModel::saveCatchup,
                viewModel::removeCatchup,
            )
        }
        val preferences = state.preferences
        if (series && preferences != null) {
            Spacer(Modifier.height(16.dp))
            ShowPlaybackChoices(preferences, state.preferencesBusy, memory, viewModel::setAutoplay, viewModel::forgetTracks)
        }
    }
}

@Composable
private fun TitleOrLogo(detail: WatchDetail) {
    val logo = ImageUrls.watchImage(detail.logoPath, "w500")
    var logoFailed by remember(logo) { mutableStateOf(false) }
    if (logo != null && !logoFailed) {
        AsyncImage(
            model = logo,
            contentDescription = detail.title,
            contentScale = ContentScale.Fit,
            alignment = Alignment.CenterStart,
            onError = { logoFailed = true },
            modifier = Modifier.height(88.dp).fillMaxWidth(HERO_TEXT_SHARE * 0.7f),
        )
    } else {
        Text(
            detail.title,
            style = MaterialTheme.typography.displaySmall,
            color = KinoraColors.Text,
            maxLines = 2,
            modifier = Modifier.fillMaxWidth(HERO_TEXT_SHARE),
        )
    }
}

/** Year, certification, runtime, rating, badges and Ends at, the web info line. */
@Composable
private fun InfoLine(detail: WatchDetail) {
    var now by remember { mutableLongStateOf(System.currentTimeMillis()) }
    LaunchedEffect(Unit) {
        while (true) {
            delay(CLOCK_TICK_MILLIS)
            now = System.currentTimeMillis()
        }
    }
    val endsAt = DetailActions.endsAt(detail, now)
    FlowRow(
        horizontalArrangement = Arrangement.spacedBy(12.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
        itemVerticalAlignment = Alignment.CenterVertically,
    ) {
        DetailActions.infoParts(detail).forEach { part ->
            when {
                part.boxed -> OutlinedBadge(part.text)
                part.star -> Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(LucideIcons.Star, contentDescription = "Rating", tint = STAR_YELLOW, modifier = Modifier.size(16.dp))
                    Spacer(Modifier.width(4.dp))
                    Text(part.text, style = MaterialTheme.typography.titleMedium, color = Color.White.copy(alpha = 0.8f))
                }

                else -> Text(part.text, style = MaterialTheme.typography.titleMedium, color = Color.White.copy(alpha = 0.8f))
            }
        }
        endsAt?.let { Text(it, style = MaterialTheme.typography.titleMedium, color = Color.White.copy(alpha = 0.8f)) }
    }
}

// The Ends at time is read again this often, as on the web page.
private const val CLOCK_TICK_MILLIS = 30_000L
internal val STAR_YELLOW = Color(0xFFEAB308)

/** The first keywords and a +N chip that shows the rest. Each opens browse filtered to that keyword. */
@Composable
private fun Keywords(detail: WatchDetail, all: Boolean, memory: FocusMemory, viewModel: DetailViewModel) {
    val shown = if (all) detail.keywords else detail.keywords.take(DetailActions.KEYWORDS_SHOWN)
    val hidden = detail.keywords.size - shown.size
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        shown.forEach { keyword ->
            KeywordChip(keyword, strong = false, Modifier.remembered(memory, "keyword:$keyword")) { viewModel.openKeyword(keyword) }
        }
        if (hidden > 0) {
            KeywordChip("+$hidden", strong = true, Modifier.remembered(memory, "keyword:more"), onClick = viewModel::showAllKeywords)
        }
    }
}

/**
 * The hero's buttons in the web order: play or resume, Play from start, Shuffle, Trailer,
 * watched, Up Later, the version dropdown, then the More menu.
 */
@Composable
private fun PlayButtons(detail: WatchDetail, state: DetailState, viewModel: DetailViewModel, memory: FocusMemory, firstButton: FocusRequester) {
    val context = LocalContext.current
    var notice by remember { mutableStateOf<String?>(null) }
    val actions = DetailViewModel.playActions(detail)
    val series = detail.mediaType == MediaTypes.SHOW || detail.mediaType == MediaTypes.ANIME
    // The first button takes the focus when the page opens.
    var firstTaken = false
    fun mark(key: String): Modifier {
        val first = !firstTaken
        firstTaken = true
        return Modifier.remembered(memory, "$HERO_KEY$key").then(if (first) Modifier.focusRequester(firstButton) else Modifier)
    }
    // The buttons wrap to a second line when a title has more than fit across.
    FlowRow(
        horizontalArrangement = Arrangement.spacedBy(12.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
        itemVerticalAlignment = Alignment.CenterVertically,
    ) {
        actions.forEachIndexed { index, action ->
            KinoraButton(
                text = action.label,
                icon = if (index == 0) LucideIcons.Play else LucideIcons.RotateCcw,
                onClick = { viewModel.play(action) },
                primary = index == 0,
                modifier = mark("play$index"),
            )
        }
        if (series && detail.playable) {
            KinoraButton(
                text = "Shuffle",
                icon = LucideIcons.Shuffle,
                onClick = viewModel::shuffle,
                enabled = !state.shuffling,
                modifier = mark("shuffle"),
            )
        }
        if (detail.mediaType == MediaTypes.ALBUM && detail.tracks.any { it.playable }) {
            KinoraButton(
                text = "Play album",
                icon = LucideIcons.Play,
                primary = true,
                onClick = { detail.tracks.firstOrNull { it.playable }?.let(viewModel::playTrack) },
                modifier = mark("album"),
            )
            KinoraButton(text = "Shuffle", icon = LucideIcons.Shuffle, onClick = viewModel::shuffle, modifier = mark("shuffle"))
        }
        val trailerExtra = detail.trailerExtraId
        if (trailerExtra != null) {
            // A trailer in the title's own folder plays in the player before the online one.
            KinoraButton(
                text = "Trailer",
                icon = LucideIcons.Film,
                onClick = { viewModel.playExtra(WatchExtra(trailerExtra, WatchExtra.KIND_TRAILER)) },
                modifier = mark("trailer"),
            )
        } else {
            detail.trailerKey?.let { key ->
                KinoraButton(
                    text = "Trailer",
                    icon = LucideIcons.Film,
                    onClick = {
                        val intent = Intent(Intent.ACTION_VIEW, "https://www.youtube.com/watch?v=$key".toUri())
                        try {
                            context.startActivity(intent)
                        } catch (_: ActivityNotFoundException) {
                            notice = "No app on this TV can play the trailer."
                        }
                    },
                    modifier = mark("trailer"),
                )
            }
        }
        if (detail.mediaType == MediaTypes.MOVIE) {
            WatchedButton(detail.progress?.watched == true, !state.busy, mark("watched"), viewModel::toggleWatched)
        }
        state.listed?.let { listed ->
            KinoraButton(
                text = if (listed) "On Up Later" else "Up Later",
                icon = if (listed) LucideIcons.BookMarked else LucideIcons.Bookmark,
                onClick = viewModel::toggleLater,
                enabled = !state.busy,
                modifier = mark("later"),
            )
        }
        state.version?.takeIf { it.versions.size > 1 }?.let { version ->
            VersionDropdown(version, viewModel::chooseVersion, mark("version"))
        }
        MoreButton(
            "More for ${detail.title}",
            state.menu == MenuTarget.Title,
            DetailActions.titleEntries(detail),
            { viewModel.openMenu(MenuTarget.Title) },
            viewModel::closeMenu,
            { viewModel.select(MenuTarget.Title, it) },
            modifier = mark("more"),
        )
    }
    notice?.let {
        Spacer(Modifier.height(12.dp))
        Text(it, style = MaterialTheme.typography.titleSmall, color = KinoraColors.Danger)
    }
}

/** Mark watched, or Watched with the accent check once the movie is watched. */
@Composable
private fun WatchedButton(watched: Boolean, enabled: Boolean, modifier: Modifier, onClick: () -> Unit) {
    if (!watched) {
        KinoraButton(text = "Mark watched", icon = LucideIcons.Eye, onClick = onClick, enabled = enabled, modifier = modifier)
        return
    }
    Button(
        onClick = onClick,
        enabled = enabled,
        modifier = modifier,
        colors = ButtonDefaults.colors(
            containerColor = KinoraColors.SurfaceRaised,
            contentColor = KinoraColors.Text,
            focusedContainerColor = Color.White,
            focusedContentColor = Color.Black,
        ),
        contentPadding = PaddingValues(horizontal = 20.dp, vertical = 10.dp),
    ) {
        WatchedMark(20.dp)
        Spacer(Modifier.width(10.dp))
        Text("Watched", style = MaterialTheme.typography.titleSmall)
    }
}

// The hero's height, the first screen below the bar, so the hero sits low over the backdrop.
private val HERO_HEIGHT = 380.dp

/** The share of the page width the hero text takes, leaving the right side to the backdrop. */
private const val HERO_TEXT_SHARE = 0.62f

@Composable
private fun TrackRow(track: WatchTrack, albumArtist: String?, modifier: Modifier, onClick: () -> Unit) {
    val shape = RoundedCornerShape(8.dp)
    Surface(
        onClick = onClick,
        enabled = track.playable,
        shape = ClickableSurfaceDefaults.shape(shape),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1.01f),
        colors = ClickableSurfaceDefaults.colors(
            containerColor = Color.Transparent,
            contentColor = KinoraColors.Text,
            focusedContainerColor = Color.White,
            focusedContentColor = Color.Black,
        ),
        modifier = modifier.padding(horizontal = Overscan.horizontal).fillMaxWidth(0.7f),
    ) {
        Row(Modifier.padding(horizontal = 16.dp, vertical = 10.dp).heightIn(min = 32.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(track.trackNumber?.toString().orEmpty(), style = MaterialTheme.typography.titleSmall, modifier = Modifier.width(40.dp))
            Column(Modifier.weight(1f)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(track.title, style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    if (track.explicit) {
                        Spacer(Modifier.width(8.dp))
                        Text("E", style = MaterialTheme.typography.labelSmall, modifier = Modifier.padding(horizontal = 4.dp))
                    }
                }
                track.artist?.takeIf { it != albumArtist }?.let { Text(it, style = MaterialTheme.typography.bodySmall, maxLines = 1) }
            }
            track.duration?.let { Text(DetailViewModel.formatClock(it.toDouble()), style = MaterialTheme.typography.bodyMedium) }
            Spacer(Modifier.width(12.dp))
            Icon(LucideIcons.Play, contentDescription = null, modifier = Modifier.size(18.dp))
        }
    }
}

/** The cast, each a round photo that opens the person's page when the server knows who it is. */
@Composable
private fun Cast(detail: WatchDetail, memory: FocusMemory, onPerson: (Long) -> Unit) {
    Column {
        SectionTitle("Cast")
        LazyRow(
            contentPadding = PaddingValues(horizontal = Overscan.horizontal, vertical = 8.dp),
            horizontalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            itemsIndexed(detail.topCast, key = { index, person -> "$index:${person.id}:${person.name}" }) { index, person ->
                PersonTile(person, Modifier.remembered(memory, "cast:$index")) { person.id?.let(onPerson) }
            }
        }
    }
}

@Composable
private fun PersonTile(person: WatchPerson, modifier: Modifier, onClick: () -> Unit) {
    Column(Modifier.width(112.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Surface(
            onClick = onClick,
            shape = ClickableSurfaceDefaults.shape(CircleShape),
            border = focusBorder(RoundedCornerShape(50)),
            scale = ClickableSurfaceDefaults.scale(focusedScale = 1.08f),
            colors = ClickableSurfaceDefaults.colors(containerColor = KinoraColors.SurfaceRaised),
            modifier = modifier.size(88.dp),
        ) {
            RemoteImage(ImageUrls.watchImage(person.profilePath, ImageUrls.PROFILE), person.name, Modifier.fillMaxSize())
            if (person.profilePath == null) {
                Icon(LucideIcons.User, contentDescription = null, tint = KinoraColors.Muted, modifier = Modifier.align(Alignment.Center).size(36.dp))
            }
        }
        Text(
            person.name,
            style = MaterialTheme.typography.labelLarge,
            color = KinoraColors.Text,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(top = 8.dp),
        )
        person.character?.let {
            Text(it, style = MaterialTheme.typography.labelMedium, color = KinoraColors.Muted, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}

@Composable
private fun MoreLikeThis(cards: List<WatchCard>, memory: FocusMemory, onOpen: (WatchCard) -> Unit) {
    Column {
        SectionTitle("More Like This")
        LazyRow(
            contentPadding = PaddingValues(horizontal = Overscan.horizontal, vertical = 12.dp),
            horizontalArrangement = Arrangement.spacedBy(20.dp),
        ) {
            items(cards, key = { "${it.mediaType}:${it.id}" }) { card ->
                WatchCardView(
                    card,
                    cardShapeFor(card, null),
                    onClick = { onOpen(card) },
                    modifier = Modifier.remembered(memory, "similar:${card.mediaType}:${card.id}"),
                )
            }
        }
    }
}

/** The value of the version dropdown that forgets the remembered version. File ids start at one. */
private const val AUTOMATIC_VERSION = 0L

/** The version Play and Resume start, as the web detail page's version dropdown offers it. */
@Composable
private fun VersionDropdown(version: VersionChoiceState, onChoose: (Long?) -> Unit, modifier: Modifier) {
    val options = version.versions.map { DropdownOption(it.fileId, it.label) } +
        if (version.remembered) listOf(DropdownOption(AUTOMATIC_VERSION, "Choose automatically")) else emptyList()
    TvDropdown(
        options,
        version.fileId ?: version.versions.first().fileId,
        onSelect = { onChoose(it.takeIf { fileId -> fileId != AUTOMATIC_VERSION }) },
        modifier = modifier,
        icon = LucideIcons.Layers,
        enabled = !version.saving,
        width = 420.dp,
    )
}
