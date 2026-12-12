package com.kinora.tv.ui.components

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.focusGroup
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.focusRestorer
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Popup
import androidx.compose.ui.window.PopupProperties
import androidx.tv.material3.Border
import androidx.tv.material3.ClickableSurfaceDefaults
import androidx.tv.material3.Icon
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Surface
import androidx.tv.material3.Text
import com.kinora.tv.core.model.ViewerProfile
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.Inter
import com.kinora.tv.ui.theme.KinoraColors

/**
 * The pages of Watch mode that the bar and the profile menu open. Home, the libraries,
 * Collections, Search, Pick something, Find a line and Up Later sit on the bar, the rest in the
 * profile menu.
 */
enum class TopSection {
    Home, Movies, Shows, Music, Search, Collections, Picker, Quotes, Later, Review, Bookmarks, Clips, Parties, Settings, Profiles,
}

/** The library pages the account may open, from the same view permissions the web Watch mode checks. */
data class LibraryAccess(val movies: Boolean, val shows: Boolean, val music: Boolean) {
    companion object {
        val None = LibraryAccess(movies = false, shows = false, music = false)

        fun from(permissions: Set<String>): LibraryAccess = LibraryAccess(
            movies = "movies.view" in permissions,
            shows = "shows.view" in permissions || "anime.view" in permissions,
            music = "music.view" in permissions,
        )
    }
}

/** The signed-in account's library access, provided once by the navigation host. */
val LocalLibraryAccess = staticCompositionLocalOf { LibraryAccess.None }

/** What the bar of every Watch screen needs from the navigation host. */
data class WatchChrome(
    val profile: ViewerProfile? = null,
    val onSection: (TopSection) -> Unit = {},
    val onSwitchProfile: () -> Unit = {},
)

/** The active profile and the bar's moves, provided once by the navigation host for every Watch screen. */
val LocalWatchChrome = staticCompositionLocalOf { WatchChrome() }

private val itemShape = RoundedCornerShape(8.dp)
private val menuShape = RoundedCornerShape(12.dp)

/** The outline the web Watch mode draws around the focused control. */
@Composable
private fun accentFocusBorder(shape: RoundedCornerShape) =
    ClickableSurfaceDefaults.border(focusedBorder = Border(BorderStroke(2.dp, KinoraColors.Accent), shape = shape))

/** The web Watch mode wordmark, Kinora in bold with a white to blue gradient. */
@Composable
fun Wordmark(modifier: Modifier = Modifier, fontSize: Int = 22) {
    Text(
        "Kinora",
        modifier = modifier,
        style = TextStyle(
            fontFamily = Inter,
            fontWeight = FontWeight.Bold,
            fontSize = fontSize.sp,
            letterSpacing = (-0.02).em,
            brush = Brush.horizontalGradient(listOf(Color(0xFFFAFAFA), KinoraColors.Accent)),
        ),
    )
}

// The type of the bar's labels, small enough that the whole web bar fits one line of a TV.
private val barLabel = TextStyle(fontFamily = Inter, fontWeight = FontWeight.Medium, fontSize = 12.sp, lineHeight = 16.sp)
private val BAR_ICON = 15.dp

/**
 * The Watch mode bar, laid out as the web Watch bar on a wide screen. Home, the library sections
 * the account may view and Collections, then the search field, Pick something, Find a line, Up
 * Later and the profile avatar, whose menu holds the remaining pages. entry takes the focus when
 * the bar is entered from below. It sits on the current section, or on Home for pages that are
 * not on the bar.
 */
@Composable
fun TopBar(current: TopSection?, entry: FocusRequester, modifier: Modifier = Modifier) {
    val chrome = LocalWatchChrome.current
    val access = LocalLibraryAccess.current
    var menuOpen by remember { mutableStateOf(false) }
    val onBar = current in BAR_SECTIONS
    Row(
        modifier.fillMaxWidth().focusRestorer(entry).focusGroup(),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(0.dp),
    ) {
        Wordmark(Modifier.padding(end = 8.dp), fontSize = 17)
        val item: @Composable (String, ImageVector, TopSection) -> Unit = { label, icon, section ->
            val selected = current == section
            val takesEntry = selected || (!onBar && section == TopSection.Home)
            TopBarItem(label, icon, selected, if (takesEntry) Modifier.focusRequester(entry) else Modifier) { chrome.onSection(section) }
        }
        item("Home", LucideIcons.House, TopSection.Home)
        if (access.movies) item("Movies", LucideIcons.Film, TopSection.Movies)
        if (access.shows) item("Shows", LucideIcons.MonitorPlay, TopSection.Shows)
        if (access.music) item("Music", LucideIcons.Music, TopSection.Music)
        item("Collections", LucideIcons.Library, TopSection.Collections)
        SearchItem(
            selected = current == TopSection.Search,
            modifier = Modifier
                .padding(horizontal = 4.dp)
                .weight(1f)
                .then(if (current == TopSection.Search) Modifier.focusRequester(entry) else Modifier),
            onClick = { chrome.onSection(TopSection.Search) },
        )
        item("Pick something", LucideIcons.Dices, TopSection.Picker)
        item("Find a line", LucideIcons.Quote, TopSection.Quotes)
        item("Up Later", LucideIcons.Bookmark, TopSection.Later)
        ProfileButton(
            profile = chrome.profile,
            menuOpen = menuOpen,
            onOpen = { menuOpen = true },
            onClose = { menuOpen = false },
            onSwitchProfile = chrome.onSwitchProfile,
            onSection = chrome.onSection,
        )
    }
}

private val BAR_SECTIONS = setOf(
    TopSection.Home, TopSection.Movies, TopSection.Shows, TopSection.Music, TopSection.Collections,
    TopSection.Search, TopSection.Picker, TopSection.Quotes, TopSection.Later,
)

@Composable
private fun TopBarItem(label: String, icon: ImageVector, selected: Boolean, modifier: Modifier, onClick: () -> Unit) {
    Surface(
        onClick = onClick,
        modifier = modifier,
        shape = ClickableSurfaceDefaults.shape(itemShape),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1f),
        border = accentFocusBorder(itemShape),
        colors = ClickableSurfaceDefaults.colors(
            containerColor = if (selected) Color.White.copy(alpha = 0.15f) else Color.Transparent,
            contentColor = if (selected) Color.White else Color.White.copy(alpha = 0.7f),
            focusedContainerColor = Color.White.copy(alpha = if (selected) 0.15f else 0.1f),
            focusedContentColor = Color.White,
        ),
    ) {
        Row(
            Modifier.padding(horizontal = 5.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Icon(icon, contentDescription = null, modifier = Modifier.size(BAR_ICON))
            Text(label, style = barLabel, maxLines = 1, softWrap = false)
        }
    }
}

/** The search field of the web bar. It opens the Search page, where typing starts. */
@Composable
private fun SearchItem(selected: Boolean, modifier: Modifier, onClick: () -> Unit) {
    Surface(
        onClick = onClick,
        modifier = modifier,
        shape = ClickableSurfaceDefaults.shape(itemShape),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1f),
        border = ClickableSurfaceDefaults.border(
            border = Border(BorderStroke(1.dp, Color.White.copy(alpha = if (selected) 0.2f else 0.1f)), shape = itemShape),
            focusedBorder = Border(BorderStroke(2.dp, KinoraColors.Accent), shape = itemShape),
        ),
        colors = ClickableSurfaceDefaults.colors(
            containerColor = Color.White.copy(alpha = if (selected) 0.15f else 0.1f),
            contentColor = if (selected) Color.White else Color.White.copy(alpha = 0.7f),
            focusedContainerColor = Color.White.copy(alpha = 0.15f),
            focusedContentColor = Color.White,
        ),
    ) {
        Row(
            Modifier.fillMaxWidth().padding(horizontal = 7.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Icon(LucideIcons.Search, contentDescription = null, modifier = Modifier.size(BAR_ICON))
            Text(
                "Search movies, shows and music",
                style = barLabel.copy(fontWeight = FontWeight.Normal),
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
    }
}

@Composable
private fun ProfileButton(
    profile: ViewerProfile?,
    menuOpen: Boolean,
    onOpen: () -> Unit,
    onClose: () -> Unit,
    onSwitchProfile: () -> Unit,
    onSection: (TopSection) -> Unit,
) {
    Box {
        Surface(
            onClick = onOpen,
            modifier = Modifier.semantics { contentDescription = profile?.let { "Profile ${it.name}" } ?: "Profile" },
            shape = ClickableSurfaceDefaults.shape(itemShape),
            scale = ClickableSurfaceDefaults.scale(focusedScale = 1f),
            border = accentFocusBorder(itemShape),
            colors = ClickableSurfaceDefaults.colors(
                containerColor = Color.Transparent,
                focusedContainerColor = Color.White.copy(alpha = 0.1f),
            ),
        ) {
            ProfileAvatar(profile ?: DEFAULT_PROFILE, AVATAR_SIZE, Modifier.padding(3.dp))
        }
        if (menuOpen) {
            val drop = with(LocalDensity.current) { MENU_DROP.roundToPx() }
            Popup(
                alignment = Alignment.TopEnd,
                offset = IntOffset(0, drop),
                onDismissRequest = onClose,
                properties = PopupProperties(focusable = true),
            ) {
                ProfileMenu(
                    profile = profile,
                    onSwitchProfile = {
                        onClose()
                        onSwitchProfile()
                    },
                    onSection = { section ->
                        onClose()
                        onSection(section)
                    },
                )
            }
        }
    }
}

/** An entry of the profile menu. */
private data class MenuEntry(val label: String, val icon: ImageVector, val section: TopSection)

/**
 * The entries of the web profile menu that apply to a TV, in the web order, with Settings last.
 * A kids profile cannot manage profiles.
 */
private fun menuEntries(profile: ViewerProfile?): List<MenuEntry> = buildList {
    if (profile?.isKids != true) add(MenuEntry("Manage profiles", LucideIcons.Settings2, TopSection.Profiles))
    add(MenuEntry("Up Later", LucideIcons.Bookmark, TopSection.Later))
    add(MenuEntry("Pick something", LucideIcons.Dices, TopSection.Picker))
    add(MenuEntry("Find a line", LucideIcons.Quote, TopSection.Quotes))
    add(MenuEntry("Year in review", LucideIcons.Sparkles, TopSection.Review))
    add(MenuEntry("Bookmarks", LucideIcons.BookMarked, TopSection.Bookmarks))
    add(MenuEntry("Clips", LucideIcons.Scissors, TopSection.Clips))
    add(MenuEntry("Watch parties", LucideIcons.Users, TopSection.Parties))
    add(MenuEntry("Settings", LucideIcons.Settings, TopSection.Settings))
}

@Composable
private fun ProfileMenu(profile: ViewerProfile?, onSwitchProfile: () -> Unit, onSection: (TopSection) -> Unit) {
    val first = remember { FocusRequester() }
    var firstFocused by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { first.requestFocusWhenPlaced { firstFocused } }
    Column(
        Modifier
            .width(MENU_WIDTH)
            .background(KinoraColors.Surface, menuShape)
            .border(1.dp, KinoraColors.SurfaceRaised, menuShape)
            .verticalScroll(rememberScrollState())
            .padding(6.dp),
    ) {
        if (profile != null) {
            Row(
                Modifier.padding(horizontal = 10.dp, vertical = 8.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                ProfileAvatar(profile, MENU_AVATAR_SIZE)
                Text(
                    profile.name,
                    style = MaterialTheme.typography.titleSmall,
                    color = KinoraColors.Text,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            Box(Modifier.padding(bottom = 4.dp).fillMaxWidth().height(1.dp).background(KinoraColors.SurfaceRaised))
        }
        MenuItem(
            "Switch profile",
            LucideIcons.ArrowLeftRight,
            Modifier.focusRequester(first).onFocusChanged { if (it.isFocused) firstFocused = true },
            onSwitchProfile,
        )
        menuEntries(profile).forEach { entry -> MenuItem(entry.label, entry.icon, Modifier) { onSection(entry.section) } }
    }
}

@Composable
private fun MenuItem(label: String, icon: ImageVector, modifier: Modifier, onClick: () -> Unit) {
    Surface(
        onClick = onClick,
        modifier = modifier.fillMaxWidth(),
        shape = ClickableSurfaceDefaults.shape(itemShape),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1f),
        border = accentFocusBorder(itemShape),
        colors = ClickableSurfaceDefaults.colors(
            containerColor = Color.Transparent,
            contentColor = KinoraColors.Text,
            focusedContainerColor = KinoraColors.SurfaceRaised,
            focusedContentColor = KinoraColors.Text,
        ),
    ) {
        Row(
            Modifier.padding(horizontal = 10.dp, vertical = 7.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Icon(icon, contentDescription = null, modifier = Modifier.size(16.dp))
            Text(label, style = barLabel.copy(fontSize = 13.sp, fontWeight = FontWeight.Normal))
        }
    }
}

private val AVATAR_SIZE = 28.dp
private val MENU_AVATAR_SIZE = 32.dp

// The width of the web profile menu.
private val MENU_WIDTH = 240.dp

// The menu opens below the bar, as the web profile menu does.
private val MENU_DROP = 40.dp

private val DEFAULT_PROFILE = ViewerProfile(id = 0, name = "", avatar = "user", color = "#3b82f6")
