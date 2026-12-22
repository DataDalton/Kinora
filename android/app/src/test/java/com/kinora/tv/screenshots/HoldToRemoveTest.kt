package com.kinora.tv.screenshots

import android.app.Application
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.test.hasAnyDescendant
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.isFocused
import androidx.compose.ui.test.isRoot
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onFirst
import androidx.compose.ui.test.onLast
import androidx.compose.ui.test.performKeyInput
import androidx.compose.ui.test.pressKey
import coil3.SingletonImageLoader
import com.github.takahirom.roborazzi.ExperimentalRoborazziApi
import com.github.takahirom.roborazzi.captureScreenRoboImage
import com.kinora.tv.FakeServer
import com.kinora.tv.core.model.ViewerProfile
import com.kinora.tv.player.PlayQueue
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.NavTarget
import com.kinora.tv.ui.components.LibraryAccess
import com.kinora.tv.ui.components.LocalLibraryAccess
import com.kinora.tv.ui.components.LocalWatchChrome
import com.kinora.tv.ui.components.WatchChrome
import com.kinora.tv.ui.home.HomeScreen
import com.kinora.tv.ui.home.HomeViewModel
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.KinoraTheme
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.util.concurrent.CopyOnWriteArrayList

/** Holding OK on a Continue Watching card with the remote, from the press to the card leaving the row. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(application = Application::class, sdk = [36], qualifiers = "w960dp-h540dp-land-television-xxxhdpi")
class HoldToRemoveTest {
    @get:Rule
    val compose = createComposeRule()
    private val server = FakeServer()
    private val opened = CopyOnWriteArrayList<NavTarget>()

    @Before
    fun artwork() {
        SingletonImageLoader.setUnsafe { context ->
            coil3.ImageLoader.Builder(context).components { add(artworkInterceptor) }.build()
        }
    }

    @After
    fun close() = server.close()

    private fun home(vararg cards: String) {
        server.on("GET", "/watch/home") { """{"rows":[${row("continue", "Continue Watching", "continue", cards.toList())}]}""" }
    }

    private fun show() {
        val viewModel = HomeViewModel(server.api, PlayQueue())
        compose.setContent {
            KinoraTheme {
                CompositionLocalProvider(
                    LocalLibraryAccess provides LibraryAccess(movies = true, shows = true, music = true),
                    LocalWatchChrome provides WatchChrome(ViewerProfile(id = 1, name = "Alex", avatar = "rocket", color = "#3b82f6")),
                ) {
                    Box(Modifier.fillMaxSize().background(KinoraColors.Background)) { HomeScreen(viewModel) { opened += it } }
                }
            }
        }
        compose.waitForState { viewModel.uiState.value.rows is LoadState.Ready }
        settle()
    }

    private fun settle() {
        compose.waitForIdle()
        compose.mainClock.advanceTimeBy(FOCUS_SETTLE_MILLIS)
        compose.waitForIdle()
    }

    private fun page() = compose.onAllNodes(isRoot()).onFirst()

    private fun dialog() = compose.onAllNodes(isRoot()).onLast()

    private fun shown(text: String) = compose.onAllNodes(hasText(text)).fetchSemanticsNodes().isNotEmpty()

    /** The focused item, or the item whose column holds the focused picture. */
    private fun focused(text: String) =
        compose.onAllNodes(isFocused() and (hasText(text) or hasAnyDescendant(hasText(text)))).fetchSemanticsNodes().isNotEmpty()

    private fun focusedDescription(): String =
        compose.onAllNodes(isFocused()).fetchSemanticsNodes().joinToString { node -> node.config.toString() }

    @OptIn(ExperimentalRoborazziApi::class)
    @Test
    fun holdingOkOffersTheRemovalAndTheReleasePressesNothing() {
        home(filmCard(film("Tears of Steel"), 6, 0.45), episodeCard(2, 0.3))
        show()
        assertTrue(shown("Hold OK to remove"))

        page().performKeyInput {
            keyDown(Key.DirectionCenter)
            advanceEventTime(HOLD_MILLIS)
        }
        compose.waitForIdle()
        assertTrue("the dialog shows while OK is still held", shown(QUESTION))
        assertFalse("the dialog does not take the focus from the held card", focused("Cancel"))

        page().performKeyInput { keyUp(Key.DirectionCenter) }
        settle()
        assertTrue("letting go leaves the dialog open", shown(QUESTION))
        assertTrue("the focus starts on Cancel", focused("Cancel"))
        assertTrue("neither the hold nor the release played the card", opened.isEmpty())
        captureScreenRoboImage("build/outputs/roborazzi/tv-home-remove.png")

        dialog().performKeyInput { pressKey(Key.DirectionCenter) }
        settle()
        assertFalse(shown(QUESTION))
        assertTrue(server.requests.none { it.method == "DELETE" })

        // The card works as before, so one press plays it.
        page().performKeyInput { pressKey(Key.DirectionCenter) }
        settle()
        assertEquals(1, opened.size)
    }

    @Test
    fun removingMovesTheFocusToTheCardBeside() {
        val film = filmCard(film("Tears of Steel"), 6, 0.45)
        val episode = episodeCard(2, 0.3)
        home(film, episode)
        server.on("DELETE", "/playback/continue/movie/6", code = 204) { "" }
        show()
        page().performKeyInput {
            keyDown(Key.DirectionCenter)
            advanceEventTime(HOLD_MILLIS)
            keyUp(Key.DirectionCenter)
        }
        settle()
        home(episode)
        dialog().performKeyInput { pressKey(Key.DirectionRight) }
        settle()
        assertTrue("right of Cancel is Remove", focused("Remove"))
        dialog().performKeyInput { pressKey(Key.DirectionCenter) }
        compose.waitForState { server.requestsTo("/playback/continue/movie/6").isNotEmpty() && server.requestsTo("/watch/home").size == 2 }
        settle()
        assertFalse(shown(QUESTION))

        page().performKeyInput { pressKey(Key.DirectionCenter) }
        settle()
        val target = opened.single() as NavTarget.Play
        assertEquals("the episode beside the removed film has the focus: ${focusedDescription()}", "episode", target.request.mediaType)
    }
}

private const val QUESTION = "Remove from Continue Watching?"
private const val HOLD_MILLIS = 900L
