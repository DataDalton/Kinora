package com.kinora.tv.player

import android.app.Application
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.size
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Composer
import androidx.compose.runtime.CompositionTracer
import androidx.compose.runtime.InternalComposeTracingApi
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.toPixelMap
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.assertHeightIsEqualTo
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.captureToImage
import androidx.compose.ui.test.getUnclippedBoundsInRoot
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.kinora.tv.core.model.LyricsLine
import com.kinora.tv.core.model.PlaybackChapter
import com.kinora.tv.core.model.PlaybackMediaInfo
import com.kinora.tv.core.model.PlaybackSession
import com.kinora.tv.core.model.PlaybackThumbnails
import com.kinora.tv.core.model.TrackLyrics
import com.kinora.tv.core.playback.SleepTimer
import com.kinora.tv.ui.theme.KinoraTheme
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.update
import okhttp3.HttpUrl.Companion.toHttpUrl
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.lang.reflect.Proxy

/**
 * Counts the player's composables that run when only the playback time moves, which happens
 * several times a second. The Compose compiler reports every function body that runs, and says
 * nothing for one that is skipped.
 */
@OptIn(InternalComposeTracingApi::class)
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(application = Application::class, sdk = [36], qualifiers = "w960dp-h540dp-land-television-hdpi")
class PlayerTickCostTest {
    @get:Rule
    val compose = createComposeRule()

    /** The names of the player's composables that ran, once per run. */
    private val composed = mutableListOf<String>()
    private val time = mutableStateOf(PlaybackTime(position = 100.0, duration = 1000.0, buffered = 200.0))
    private val state = PlayerUiState(
        loading = false,
        playing = true,
        paused = false,
        session = PlaybackSession(
            playSessionId = "tick",
            streamUrl = "/stream",
            duration = 1000.0,
            media = PlaybackMediaInfo("episode", 1, "Title"),
            chapters = listOf(PlaybackChapter(0.0, 400.0, "Arrival"), PlaybackChapter(400.0, 1000.0, "The capsule")),
        ),
        sleepTimer = SleepTimer.Minutes(30, 0L),
        bookmarks = emptyList(),
    )
    private val actions = Proxy.newProxyInstance(javaClass.classLoader, arrayOf(PlayerMenuActions::class.java)) { proxy, method, arguments ->
        when (method.name) {
            "equals" -> proxy === arguments[0]
            "hashCode" -> System.identityHashCode(proxy)
            else -> null
        }
    } as PlayerMenuActions

    @Before
    fun trace() = Composer.setTracer(object : CompositionTracer {
        override fun isTraceInProgress() = true

        override fun traceEventStart(key: Int, dirty1: Int, dirty2: Int, info: String) {
            if (info.startsWith("com.kinora.tv.player.")) composed += info.substringBefore(" (").removePrefix("com.kinora.tv.player.")
        }

        override fun traceEventEnd() = Unit
    })

    @After
    fun stopTracing() = Composer.setTracer(object : CompositionTracer {
        override fun isTraceInProgress() = false

        override fun traceEventStart(key: Int, dirty1: Int, dirty2: Int, info: String) = Unit

        override fun traceEventEnd() = Unit
    })

    private fun show(content: @Composable () -> Unit) {
        compose.setContent { KinoraTheme { content() } }
        compose.waitForIdle()
        assertTrue("the compiler reports the player's composables", composed.isNotEmpty())
        composed.clear()
    }

    private fun composedBy(change: () -> Unit): List<String> {
        composed.clear()
        compose.runOnIdle(change)
        compose.waitForIdle()
        return composed.toList()
    }

    private fun moveTo(position: Double) {
        time.value = time.value.copy(position = position, buffered = position + 100)
    }

    @Test
    fun aTickComposesNothingOfTheControlsUntilAShownSecondChanges() {
        show { ControlsBar(state, { time.value }, server = null) }
        assertEquals(emptyList<String>(), composedBy { moveTo(100.25) })
        assertEquals(listOf("TimeText"), composedBy { moveTo(101.0) })
        compose.onNodeWithText("1:41 / 16:40").assertIsDisplayed()
    }

    @Test
    fun theControlsShowTheNextChapterAndTheSleepTimer() {
        time.value = time.value.copy(sleepSecondsLeft = 600.0)
        show { ControlsBar(state, { time.value }, server = null) }
        compose.onNodeWithText("Arrival").assertIsDisplayed()
        compose.onNodeWithText("10 min left").assertIsDisplayed()
        compose.runOnIdle { moveTo(400.0) }
        compose.onNodeWithText("The capsule").assertIsDisplayed()
        compose.runOnIdle { time.value = time.value.copy(sleepSecondsLeft = 30.0) }
        compose.onNodeWithText("30 s left").assertIsDisplayed()
    }

    @Test
    fun theSeekBarMovesWithoutComposing() {
        show {
            Box(Modifier.testTag("bar").size(800.dp, 6.dp)) {
                SeekBar({ time.value }, emptyList(), emptyList(), null, null, null, null)
            }
        }
        val before = filledPixels()
        assertEquals(emptyList<String>(), composedBy { moveTo(500.0) })
        val after = filledPixels()
        assertTrue("the played part grew from $before to $after", after > before * 4)
    }

    @Test
    fun theSeekPreviewLeavesTheBarWhereItWas() {
        val server = "http://kinora.invalid".toHttpUrl()
        val thumbnails = PlaybackThumbnails(interval = 10.0, columns = 5, rows = 5, tileWidth = 320, tileHeight = 180, sheets = listOf("/sheet.jpg"))
        val preview = mutableStateOf<Double?>(null)
        show {
            Column {
                Box(Modifier.testTag("bar")) { SeekBar({ time.value }, emptyList(), emptyList(), preview.value, "Arrival", thumbnails, server) }
                Box(Modifier.testTag("controls")) {
                    val session = checkNotNull(state.session).copy(thumbnails = thumbnails)
                    ControlsBar(state.copy(session = session, seekPreview = preview.value), { time.value }, server)
                }
            }
        }
        val before = compose.onNodeWithTag("controls").getUnclippedBoundsInRoot()
        compose.runOnIdle { preview.value = 300.0 }
        compose.waitForIdle()
        compose.onNodeWithTag("bar").assertHeightIsEqualTo(6.dp)
        assertEquals(before, compose.onNodeWithTag("controls").getUnclippedBoundsInRoot())
    }

    /** How many pixels along the middle of the bar have the color of the played part. */
    private fun filledPixels(): Int {
        val pixels = compose.onNodeWithTag("bar").captureToImage().toPixelMap()
        val row = pixels.height / 2
        val played = pixels[4, row]
        return (4 until pixels.width).takeWhile { pixels[it, row] == played }.size
    }

    @Test
    fun aTickComposesNoMenuRowUntilItsTextChanges() {
        show { PlayerPagePanel(MenuPage.MAIN, state, { time.value }, actions, Modifier) {} }
        assertEquals(emptyList<String>(), composedBy { moveTo(120.0) })
        val rows = composedBy { moveTo(450.0) }.count { it == "MenuRow" }
        assertEquals("only the chapters row reads differently", 1, rows)
    }

    @Test
    fun theBookmarksPageFollowsTheSecondWithOneRow() {
        show { PlayerPagePanel(MenuPage.BOOKMARKS, state, { time.value }, actions, Modifier) {} }
        assertEquals(emptyList<String>(), composedBy { moveTo(100.5) })
        assertEquals(1, composedBy { moveTo(101.0) }.count { it == "MenuRow" })
        compose.onNodeWithText("1:41").assertIsDisplayed()
    }

    @Test
    fun aNewStateComposesOnlyTheMenuRowsThatReadDifferently() {
        val shown = mutableStateOf(state)
        show { PlayerPagePanel(MenuPage.MAIN, shown.value, { time.value }, actions, Modifier) {} }
        assertEquals(0, composedBy { shown.value = state.copy(playingHeight = 720) }.count { it == "MenuRow" })
        assertEquals(1, composedBy { shown.value = state.copy(speed = 1.5f) }.count { it == "MenuRow" })
    }

    @Test
    fun aMenuRowCallsTheLatestActionOfItsItem() {
        val calls = mutableListOf<Int>()
        val version = mutableStateOf(1)
        show {
            val now = version.value
            PlayerMenuPanel(MenuPage.MAIN, listOf(MenuItem("Row") { calls += now }), refocusKey = null)
        }
        assertEquals(0, composedBy { version.value = 2 }.count { it == "MenuRow" })
        compose.onNodeWithText("Row").performSemanticsAction(SemanticsActions.OnClick)
        assertEquals(listOf(2), calls)
    }

    @Test
    fun theLyricsComposeOnlyWhenTheNextLineIsSung() {
        val lyrics = TrackLyrics(synced = true, lines = List(5) { LyricsLine(time = 100.0 + it * 10, text = "Line $it") })
        show { LyricsPanel(lyrics, { time.value.position }) }
        assertEquals(emptyList<String>(), composedBy { moveTo(105.0) })
        assertTrue(composedBy { moveTo(111.0) }.isNotEmpty())
    }

    /** The two flows collected the way the player screen does it. A tick writes both, and the state stays equal. */
    @Test
    fun aTickDoesNotRunTheCollectorOfTheState() {
        val states = MutableStateFlow(state)
        val times = MutableStateFlow(time.value)
        var screens = 0
        compose.setContent {
            KinoraTheme {
                val shown by states.collectAsStateWithLifecycle()
                screens++
                val now = times.collectAsStateWithLifecycle()
                ControlsBar(shown, { now.value }, server = null)
            }
        }
        compose.waitForIdle()
        screens = 0
        assertEquals(
            listOf("TimeText"),
            composedBy {
                times.update { it.copy(position = 130.0) }
                states.update { it.copy(playingHeight = it.playingHeight, flow = it.flow.copy()) }
            },
        )
        assertEquals(0, screens)
        compose.onNodeWithText("2:10 / 16:40").assertIsDisplayed()
    }
}
