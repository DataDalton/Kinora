package com.kinora.tv.player

import android.app.Application
import android.graphics.Bitmap
import android.os.Looper
import android.view.Choreographer
import android.view.View
import androidx.annotation.OptIn
import androidx.media3.common.FlagSet
import androidx.media3.common.PlaybackParameters
import androidx.media3.common.Player
import androidx.media3.common.VideoSize
import androidx.media3.common.text.Cue
import androidx.media3.common.util.UnstableApi
import androidx.media3.ui.PlayerView
import androidx.media3.ui.SubtitleView
import com.kinora.tv.core.playback.CueTimeline
import com.kinora.tv.core.playback.SupDisplaySet
import com.kinora.tv.core.playback.TimedCues
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Runnable
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotSame
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.lang.reflect.Proxy
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.coroutines.CoroutineContext

/** When the subtitle overlay asks for frames, and that every change still shows at once. */
@OptIn(UnstableApi::class)
@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class, sdk = [36])
class SubtitleOverlayTest {
    private class FakeFrames : FrameScheduler {
        var delayMs: Long? = null
        private var pending: Choreographer.FrameCallback? = null

        override fun post(callback: Choreographer.FrameCallback, delayMs: Long) {
            pending = callback
            this.delayMs = delayMs
        }

        override fun remove(callback: Choreographer.FrameCallback) {
            pending = null
            delayMs = null
        }

        fun run() {
            val callback = checkNotNull(pending) { "No frame was asked for" }
            pending = null
            delayMs = null
            callback.doFrame(0)
        }

        /** Runs frames until none is asked for, and returns how many ran. */
        fun runAll(): Int {
            var count = 0
            while (pending != null) {
                run()
                check(++count < 100) { "The overlay keeps asking for frames" }
            }
            return count
        }
    }

    private class FakePlayer {
        var positionMs = 0L
        var playing = true
        var speed = 1f
        val listeners = mutableListOf<Player.Listener>()
        val player = Proxy.newProxyInstance(javaClass.classLoader, arrayOf(Player::class.java)) { _, method, arguments ->
            when (method.name) {
                "getCurrentPosition" -> positionMs
                "isPlaying" -> playing
                "getPlaybackParameters" -> PlaybackParameters(speed)
                "getVideoSize" -> VideoSize(1920, 1080)
                "addListener" -> listeners.add(arguments[0] as Player.Listener).let { }
                "removeListener" -> listeners.remove(arguments[0] as Player.Listener).let { }
                else -> error("Unexpected call to ${method.name}")
            }
        } as Player

        fun announce() = listeners.toList().forEach { it.onEvents(player, Player.Events(FlagSet.Builder().build())) }

        fun seekTo(milliseconds: Long) {
            positionMs = milliseconds
            announce()
        }

        fun pause() {
            playing = false
            announce()
        }
    }

    private class FakeTrack : StyledTrack {
        override var failed = false
        var busy = false
        val rendered = mutableListOf<Long>()
        var ready: () -> Unit = {}

        override fun setSizes(areaWidth: Int, areaHeight: Int, videoWidth: Int, videoHeight: Int) = Unit

        override fun requestFrame(timeMs: Long, onReady: () -> Unit): Boolean {
            if (busy || failed) return false
            rendered += timeMs
            ready = onReady
            return true
        }

        override fun currentPicture(): Bitmap? = null

        override fun release() = Unit
    }

    /** Runs work only when told to, like a decoder that is still busy. */
    private class HeldDispatcher : CoroutineDispatcher() {
        private val held = ArrayDeque<Runnable>()

        override fun dispatch(context: CoroutineContext, block: Runnable) {
            held += block
        }

        fun runAll() {
            while (held.isNotEmpty()) held.removeFirst().run()
        }
    }

    private val frames = FakeFrames()
    private val player = FakePlayer()
    private val playerView = PlayerView(RuntimeEnvironment.getApplication())
    private val overlay = SubtitleOverlay(player.player, playerView, frames)

    private fun cue(text: String) = Cue.Builder().setText(text).build()

    private fun timeline(vararg lines: Triple<Long, Long, String>) =
        CueTimeline(lines.map { (start, end, text) -> TimedCues(start * 1000, end * 1000, listOf(cue(text))) })

    private fun textTrack(vararg lines: Triple<Long, Long, String>) = LoadedSubtitle.Cues(1, timeline(*lines))

    private fun shown(view: SubtitleView = overlay.subtitleView): List<String> {
        val field = SubtitleView::class.java.getDeclaredField("cues").apply { isAccessible = true }
        return (field.get(view) as List<*>).map { (it as Cue).text.toString() }
    }

    private fun layout(width: Int, height: Int) {
        playerView.measure(
            View.MeasureSpec.makeMeasureSpec(width, View.MeasureSpec.EXACTLY),
            View.MeasureSpec.makeMeasureSpec(height, View.MeasureSpec.EXACTLY),
        )
        playerView.layout(0, 0, width, height)
    }

    @Test
    fun withoutATrackNoFrameIsAskedFor() {
        overlay.start()
        player.announce()
        assertNull(frames.delayMs)
        overlay.setSource(textTrack(Triple(0, 1000, "line")))
        assertEquals(0L, frames.delayMs)
        frames.run()
        assertEquals(listOf("line"), shown())
        overlay.setSource(null)
        assertNull(frames.delayMs)
        assertEquals(emptyList<String>(), shown())
    }

    @Test
    fun playingCuesWaitForTheNextStartOrEnd() {
        overlay.setSource(textTrack(Triple(5000, 5400, "line")))
        overlay.start()
        frames.run()
        assertEquals("a long gap is looked at again now and then", 1000L, frames.delayMs)
        player.positionMs = 4500
        frames.run()
        assertEquals(450L, frames.delayMs)
        player.positionMs = 4960
        frames.run()
        assertEquals("every frame is drawn close to the start", 0L, frames.delayMs)
        player.positionMs = 5000
        frames.run()
        assertEquals(listOf("line"), shown())
        assertEquals(350L, frames.delayMs)
        player.positionMs = 5400
        frames.run()
        assertEquals(emptyList<String>(), shown())
    }

    @Test
    fun theWaitFollowsTheSpeedAndTheDelay() {
        overlay.setSource(textTrack(Triple(5000, 6000, "line")))
        overlay.setOffset(200)
        overlay.start()
        player.positionMs = 4400
        player.speed = 2f
        frames.run()
        // The delay puts the start at 5200, which double speed reaches in half the time.
        assertEquals(350L, frames.delayMs)
    }

    @Test
    fun aPausedPlayerStopsAskingAndASeekStillShows() {
        overlay.setSource(textTrack(Triple(5000, 6000, "line")))
        overlay.start()
        player.pause()
        frames.runAll()
        assertEquals(emptyList<String>(), shown())
        player.seekTo(5500)
        assertEquals(0L, frames.delayMs)
        frames.run()
        assertEquals(listOf("line"), shown())
        frames.runAll()
        player.playing = true
        player.announce()
        frames.run()
        assertEquals(450L, frames.delayMs)
    }

    @Test
    fun aPausedPlayerDrawsChangesOfTheTrackDelayStyleAndSize() {
        layout(960, 540)
        overlay.setSource(textTrack(Triple(5000, 6000, "line")))
        overlay.start()
        player.pause()
        player.seekTo(4800)
        frames.runAll()
        assertEquals(emptyList<String>(), shown())
        overlay.setOffset(-300)
        frames.runAll()
        assertEquals(listOf("line"), shown())
        overlay.setHorizontal(20, null, 0.05f)
        assertEquals(0L, frames.delayMs)
        frames.runAll()
        layout(1280, 720)
        assertEquals(0L, frames.delayMs)
        frames.runAll()
        overlay.setSource(textTrack(Triple(0, 9000, "other")))
        frames.runAll()
        assertEquals(listOf("other"), shown())
    }

    @Test
    fun theSecondTrackDrawsAloneAndFollowsItsOwnDelay() {
        overlay.start()
        player.pause()
        player.seekTo(4800)
        val second = textTrack(Triple(5000, 6000, "top"))
        overlay.setSecondSource(second, 0)
        frames.runAll()
        assertEquals(emptyList<String>(), shown(overlay.topView))
        overlay.setSecondSource(second, -300)
        frames.runAll()
        assertEquals(listOf("top"), shown(overlay.topView))
        overlay.setSecondSource(second, -300)
        assertNull("the same track and delay change nothing", frames.delayMs)
    }

    @Test
    fun aPausedSeekShowsAPictureOnceItIsDecoded() {
        val decoder = HeldDispatcher()
        val sets = listOf(SupDisplaySet(1_000_000, ByteArray(14).also { it[13] = 1 }))
        val pictures = PictureCues(CueTimeline.sequential(sets.map { it.timeUs to listOf(it) }), decoder) { listOf(cue("picture")) }
        overlay.setSource(LoadedSubtitle.Pictures(1, pictures))
        overlay.start()
        player.pause()
        player.seekTo(2000)
        frames.runAll()
        assertEquals(emptyList<String>(), shown())
        decoder.runAll()
        shadowOf(Looper.getMainLooper()).idle()
        frames.run()
        assertEquals(listOf("picture"), shown())
    }

    @Test
    fun aStyledTrackRendersEveryFrameWhilePlaying() {
        val track = FakeTrack()
        overlay.setSource(LoadedSubtitle.Styled(1, track) { timeline() })
        overlay.start()
        repeat(5) { frame ->
            player.positionMs = frame * 16L
            frames.run()
            assertEquals(0L, frames.delayMs)
        }
        assertEquals(listOf(0L, 16L, 32L, 48L, 64L), track.rendered)
    }

    @Test
    fun aStyledTrackThatWasBusyStillRendersTheMomentAPausedSeekLandedOn() {
        val track = FakeTrack()
        overlay.setSource(LoadedSubtitle.Styled(1, track) { timeline() })
        overlay.start()
        player.pause()
        frames.runAll()
        track.rendered.clear()
        track.busy = true
        player.seekTo(7000)
        repeat(60) { frames.run() }
        track.busy = false
        frames.runAll()
        assertEquals("the moment renders once", listOf(7000L), track.rendered)
    }

    @Test
    fun aStyledTrackThatFailsWhilePausedDrawsItsFallbackParsedOffTheMainThread() {
        val track = FakeTrack()
        val parsed = CountDownLatch(1)
        var parser: Thread? = null
        overlay.setSource(
            LoadedSubtitle.Styled(1, track) {
                parser = Thread.currentThread()
                timeline(Triple(0, 1000, "fallback")).also { parsed.countDown() }
            },
        )
        overlay.start()
        player.pause()
        frames.runAll()
        assertNull("nothing is parsed while libass works", parser)
        track.failed = true
        track.ready()
        shadowOf(Looper.getMainLooper()).idle()
        frames.runAll()
        assertTrue(parsed.await(5, TimeUnit.SECONDS))
        // The overlay hears of it from the parsing thread, just after the parser returns.
        val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(5)
        while (frames.delayMs == null && System.nanoTime() < deadline) {
            Thread.sleep(5)
            shadowOf(Looper.getMainLooper()).idle()
        }
        frames.runAll()
        assertEquals(listOf("fallback"), shown())
        assertNotSame(Looper.getMainLooper().thread, parser)
    }

    @Test
    fun aStoppedOverlayLeavesThePlayerAlone() {
        overlay.setSource(textTrack(Triple(0, 1000, "line")))
        overlay.start()
        overlay.stop()
        assertNull(frames.delayMs)
        assertTrue(player.listeners.isEmpty())
        overlay.setOffset(100)
        assertNull(frames.delayMs)
        overlay.start()
        assertEquals(0L, frames.delayMs)
        assertEquals(1, player.listeners.size)
    }
}
