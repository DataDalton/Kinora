package com.kinora.tv.screenshots

import android.app.Application
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performKeyInput
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.test.pressKey
import androidx.compose.ui.test.requestFocus
import coil3.SingletonImageLoader
import com.github.takahirom.roborazzi.ExperimentalRoborazziApi
import com.github.takahirom.roborazzi.captureRoboImage
import com.github.takahirom.roborazzi.captureScreenRoboImage
import com.kinora.tv.FakeServer
import com.kinora.tv.core.model.BrowseFilters
import com.kinora.tv.core.model.BrowseSections
import com.kinora.tv.core.model.BrowseSettings
import com.kinora.tv.core.model.ViewerProfile
import com.kinora.tv.player.PlayQueue
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.browse.BrowseLink
import com.kinora.tv.ui.browse.BrowseViewModel
import com.kinora.tv.ui.browse.LibraryScreen
import com.kinora.tv.ui.browse.Noun
import com.kinora.tv.ui.collections.CollectionScreen
import com.kinora.tv.ui.collections.CollectionViewModel
import com.kinora.tv.ui.components.LibraryAccess
import com.kinora.tv.ui.components.LocalLibraryAccess
import com.kinora.tv.ui.components.LocalWatchChrome
import com.kinora.tv.ui.components.TopSection
import com.kinora.tv.ui.components.WatchChrome
import com.kinora.tv.ui.discovery.PickerScreen
import com.kinora.tv.ui.discovery.PickerStart
import com.kinora.tv.ui.discovery.PickerViewModel
import com.kinora.tv.ui.home.HomeScreen
import com.kinora.tv.ui.home.HomeViewModel
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.search.SearchScreen
import com.kinora.tv.ui.search.SearchViewModel
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.KinoraTheme
import org.junit.After
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * The browse pages with their banner and filters, the home row buttons, search with its type
 * chips, and the picker opened from a collection, drawn the same way as TvScreenshotTest.
 */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(application = Application::class, sdk = [36], qualifiers = "w960dp-h540dp-land-television-xxxhdpi")
class BrowseScreenshotTest {
    @get:Rule
    val compose = createComposeRule()
    private val server = FakeServer()
    private val playQueue = PlayQueue()
    private val profile = ViewerProfile(id = 1, name = "Alex", avatar = "rocket", color = "#3b82f6")

    @Before
    fun artwork() {
        SingletonImageLoader.setUnsafe { context ->
            coil3.ImageLoader.Builder(context).components { add(artworkInterceptor) }.build()
        }
    }

    @After
    fun close() = server.close()

    private fun show(content: @Composable () -> Unit) {
        compose.setContent {
            KinoraTheme {
                CompositionLocalProvider(
                    LocalLibraryAccess provides LibraryAccess(movies = true, shows = true, music = true),
                    LocalWatchChrome provides WatchChrome(profile),
                ) {
                    Box(Modifier.fillMaxSize().background(KinoraColors.Background)) { content() }
                }
            }
        }
    }

    private fun save(name: String) {
        compose.waitForIdle()
        compose.mainClock.advanceTimeBy(FOCUS_SETTLE_MILLIS)
        compose.onRoot().captureRoboImage("build/outputs/roborazzi/$name.png")
    }

    @OptIn(ExperimentalRoborazziApi::class)
    private fun saveScreen(name: String) {
        compose.waitForIdle()
        compose.mainClock.advanceTimeBy(FOCUS_SETTLE_MILLIS)
        captureScreenRoboImage("build/outputs/roborazzi/$name.png")
    }

    private fun movies(settings: BrowseSettings? = null, link: BrowseLink = BrowseLink()): BrowseViewModel {
        val backdrops = films.joinToString(",") { "\"${it.backdropPath}\"" }
        server.on("GET", "/watch/browse/movies/summary") {
            """{"stats":{"total":1204,"unwatched":312,"inProgress":4,"uhd":96,"hdr":41},"images":[$backdrops]}"""
        }
        server.on("GET", "/watch/browse/movies/options") {
            """{"genres":$FILM_GENRES,"decades":[2000,2010,2020],
               "ageRatings":[{"age":0,"label":"G","count":3},{"age":10,"label":"PG","count":4},{"age":13,"label":"PG-13","count":2}]}"""
        }
        val animation = films.filter { "Animation" in it.genres }
        server.on("GET", "/watch/browse/movies") { """{"items":[${filmCards(animation)}],"more":false,"total":${animation.size}}""" }
        val saved = settings?.let { mapOf(BrowseSections.MOVIES to it) }.orEmpty()
        return BrowseViewModel(server.api, playQueue, ShotSettings(saved), 1, BrowseSections.MOVIES, link = link)
    }

    private fun waitForBrowse(viewModel: BrowseViewModel) = compose.waitForState {
        val state = viewModel.uiState.value
        state.items is LoadState.Ready && state.summary != null && state.options.genres.isNotEmpty()
    }

    @Test
    fun browseBannerAndFilters() {
        val viewModel = movies(BrowseSettings("added", BrowseFilters(genres = listOf("Animation"), watch = "unwatched", picture = "4k")))
        show { LibraryScreen(viewModel, TopSection.Movies, "Movies", LucideIcons.Film, Noun("movie", "movies")) {} }
        waitForBrowse(viewModel)
        save("tv-browse-banner")
    }

    @Test
    fun browseFilterMenuOpen() {
        val viewModel = movies(BrowseSettings("added", BrowseFilters(genres = listOf("Animation"))))
        show { LibraryScreen(viewModel, TopSection.Movies, "Movies", LucideIcons.Film, Noun("movie", "movies")) {} }
        waitForBrowse(viewModel)
        compose.onNode(hasText("Any age rating") and hasClickAction()).performSemanticsAction(SemanticsActions.OnClick)
        compose.waitForState { compose.onAllNodes(hasText("PG-13 and under")).fetchSemanticsNodes().isNotEmpty() }
        saveScreen("tv-browse-filter-open")
    }

    @Test
    fun browseByKeyword() {
        val viewModel = movies(link = BrowseLink(keyword = "dragon"))
        show { LibraryScreen(viewModel, TopSection.Movies, "Movies", LucideIcons.Film, Noun("movie", "movies")) {} }
        waitForBrowse(viewModel)
        save("tv-browse-keyword")
    }

    private fun home(): HomeViewModel {
        val animation = films.filter { "Animation" in it.genres }
        val rows = listOf(
            row("continue", "Continue Watching", "continue", listOf(filmCard(film("Tears of Steel"), 6, 0.45), episodeCard(2, 0.3))),
            row("recent-movies", "Recently Added Movies", "recent", films.mapIndexed { index, film -> filmCard(film, index + 1) }),
            row("genre:Animation", "Animation", "genre", animation.map { filmCard(it, films.indexOf(it) + 1) }),
        )
        server.on("GET", "/watch/home") { """{"rows":[${rows.joinToString(",")}]}""" }
        val viewModel = HomeViewModel(server.api, playQueue)
        show { HomeScreen(viewModel) {} }
        compose.waitForState { viewModel.uiState.value.rows is LoadState.Ready }
        compose.waitForIdle()
        return viewModel
    }

    @Test
    fun homeRowSeeAllFocused() {
        home()
        compose.onAllNodes(hasContentDescription("See all") and hasClickAction())[0].requestFocus()
        save("tv-home-row-see-all")
    }

    @Test
    fun homeRowShuffleFocused() {
        home()
        // The genre row starts below the screen, so the remote moves down to it before its Shuffle takes focus.
        val shuffle = hasContentDescription("Shuffle") and hasClickAction()
        repeat(MAX_DOWN_PRESSES) {
            if (compose.onAllNodes(shuffle).fetchSemanticsNodes().isEmpty()) {
                compose.onRoot().performKeyInput { pressKey(Key.DirectionDown) }
                compose.waitForIdle()
            }
        }
        compose.onNode(shuffle).requestFocus()
        save("tv-home-row-shuffle")
    }

    @Test
    fun searchWithTypeChips() {
        server.on("GET", "/watch/search") {
            val library = films.filter { it.year >= 2010 }.mapIndexed { index, film -> filmCard(film, index + 1) }
            """{"library":[${library.joinToString(",")}],"requestable":[
                 {"mediaType":"movie","externalId":1177628,"title":"Wing It!","year":2023,"posterPath":"/kVRGAgqUC2u75pLsXgDj14tOsRJ.jpg",
                  "overview":"An uptight engineer gets an unwelcome visit from a farm animal.","requestStatus":null,"requestable":true}]}"""
        }
        val viewModel = SearchViewModel(server.api)
        viewModel.setQuery("Blender")
        viewModel.setType("movie")
        show { SearchScreen(viewModel) {} }
        compose.waitForState { viewModel.uiState.value.searched && !viewModel.uiState.value.searching }
        save("tv-search-chips")
    }

    @Test
    fun pickerInContext() {
        server.on("GET", "/watch/picker/options") {
            """{"types":["movie","show","anime"],"genres":["Animation","Comedy","Fantasy","Science Fiction"],
               "moods":[{"key":"light","label":"Light and fun"},{"key":"tense","label":"Tense"}],
               "keywords":["dragon","robots","space","friendship","forest"]}"""
        }
        server.on("GET", "/watch/picker") { """{"items":[${filmCards(films)}],"more":true}""" }
        server.on("GET", "/watch/collections") {
            """{"collections":[{"id":1,"name":"Blender open films","kind":"manual","itemCount":9}]}"""
        }
        val viewModel = PickerViewModel(server.api, playQueue, PickerStart(scope = "collection", value = "1"))
        show { PickerScreen(viewModel) {} }
        compose.waitForState { viewModel.uiState.value.items is LoadState.Ready && viewModel.uiState.value.collectionName != null }
        save("tv-picker-context")
    }

    @Test
    fun collectionPage() {
        server.on("GET", "/watch/collections/1/items") {
            """{"collection":{"id":1,"name":"Blender open films","description":"Every open movie of the Blender Studio.",
               "kind":"manual","itemCount":9,"pinned":true},"items":[${filmCards(films)}],"more":false}"""
        }
        val viewModel = CollectionViewModel(server.api, playQueue, 1)
        show { CollectionScreen(viewModel) {} }
        compose.waitForState { viewModel.uiState.value.items is LoadState.Ready }
        save("tv-collection")
    }
}

// Enough presses to pass every header and card row above the genre row.
private const val MAX_DOWN_PRESSES = 8
