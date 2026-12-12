package com.kinora.tv.screenshots

import android.app.Application
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.isFocused
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performKeyInput
import androidx.compose.ui.test.pressKey
import coil3.SingletonImageLoader
import com.kinora.tv.FakeServer
import com.kinora.tv.core.model.BrowseSections
import com.kinora.tv.core.model.ViewerProfile
import com.kinora.tv.player.PlayQueue
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.browse.BrowseViewModel
import com.kinora.tv.ui.browse.LibraryScreen
import com.kinora.tv.ui.browse.Noun
import com.kinora.tv.ui.components.LibraryAccess
import com.kinora.tv.ui.components.LocalLibraryAccess
import com.kinora.tv.ui.components.LocalWatchChrome
import com.kinora.tv.ui.components.TopSection
import com.kinora.tv.ui.components.WatchChrome
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.KinoraTheme
import org.junit.After
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/** The remote moving between the top bar and a page, down the page, up to the bar and down again. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(application = Application::class, sdk = [36], qualifiers = "w960dp-h540dp-land-television-xxxhdpi")
class BarFocusTest {
    @get:Rule
    val compose = createComposeRule()
    private val server = FakeServer()
    private val profile = ViewerProfile(id = 1, name = "Alex", avatar = "rocket", color = "#3b82f6")

    @Before
    fun artwork() {
        SingletonImageLoader.setUnsafe { context ->
            coil3.ImageLoader.Builder(context).components { add(artworkInterceptor) }.build()
        }
    }

    @After
    fun close() = server.close()

    private fun movies(): BrowseViewModel {
        server.on("GET", "/watch/browse/movies/summary") {
            """{"stats":{"total":1204,"unwatched":312,"inProgress":4,"uhd":96,"hdr":41},"images":[]}"""
        }
        server.on("GET", "/watch/browse/movies/options") { """{"genres":$FILM_GENRES,"decades":[2000,2010,2020],"ageRatings":[]}""" }
        val many = films + films.map { it.copy(title = "${it.title} Returns") } + films.map { it.copy(title = "${it.title} Forever") }
        server.on("GET", "/watch/browse/movies") { """{"items":[${filmCards(many)}],"more":false,"total":${many.size}}""" }
        return BrowseViewModel(server.api, PlayQueue(), ShotSettings(emptyMap()), 1, BrowseSections.MOVIES)
    }

    private fun press(key: Key) {
        compose.onRoot().performKeyInput { pressKey(key) }
        compose.waitForIdle()
        compose.mainClock.advanceTimeBy(FOCUS_SETTLE_MILLIS)
        compose.waitForIdle()
    }

    private fun focused(label: String) = compose.onAllNodes(hasText(label) and isFocused()).fetchSemanticsNodes().isNotEmpty()

    @Test
    fun downFromTheBarReturnsToThePage() {
        val viewModel = movies()
        compose.setContent {
            KinoraTheme {
                CompositionLocalProvider(
                    LocalLibraryAccess provides LibraryAccess(movies = true, shows = true, music = true),
                    LocalWatchChrome provides WatchChrome(profile),
                ) {
                    Box(Modifier.fillMaxSize().background(KinoraColors.Background)) {
                        LibraryScreen(viewModel, TopSection.Movies, "Movies", LucideIcons.Film, Noun("movie", "movies")) {}
                    }
                }
            }
        }
        compose.waitForState { viewModel.uiState.value.items is LoadState.Ready && viewModel.uiState.value.summary != null }
        compose.mainClock.advanceTimeBy(FOCUS_SETTLE_MILLIS)
        compose.waitForIdle()
        assertTrue("the page opens on its sort control", focused(SORT_LABEL))

        // Down the grid far enough that the page scrolls and the bar slides away.
        repeat(3) { press(Key.DirectionDown) }
        assertFalse(focused(SORT_LABEL))
        var presses = 0
        while (!focused(SORT_LABEL) && presses < MAX_PRESSES) {
            press(Key.DirectionUp)
            presses++
        }
        // The first press can land on the sort control before the page has scrolled back to its top.
        while (!focused("Movies") && presses < MAX_PRESSES) {
            press(Key.DirectionUp)
            presses++
        }
        assertTrue("up from the first line reaches the current section on the bar", focused("Movies"))

        press(Key.DirectionDown)
        assertTrue("down from the bar returns to the item the page was left on", focused(SORT_LABEL))
    }
}

private const val SORT_LABEL = "Recently added"
private const val MAX_PRESSES = 12
