package com.kinora.tv.player

import android.media.MediaCodecInfo.CodecProfileLevel
import androidx.media3.common.C
import androidx.media3.common.Player
import androidx.media3.common.text.Cue
import androidx.media3.extractor.text.CuesWithTiming
import com.kinora.tv.core.api.ApiException
import com.kinora.tv.core.api.UnexpectedResponseException
import com.kinora.tv.core.model.PlaybackMediaInfo
import com.kinora.tv.core.model.PlaybackSession
import com.kinora.tv.core.model.PlaybackSubtitleTrack
import com.kinora.tv.core.playback.CueTimeline
import com.kinora.tv.core.playback.TimedCues
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException
import java.lang.reflect.Proxy

class PlayerLogicTest {
    @Test
    fun dolbyVisionConstantsMapToProfileNumbers() {
        assertEquals(5, DeviceProbe.dolbyVisionProfileNumber(CodecProfileLevel.DolbyVisionProfileDvheStn))
        assertEquals(7, DeviceProbe.dolbyVisionProfileNumber(CodecProfileLevel.DolbyVisionProfileDvheDtb))
        assertEquals(8, DeviceProbe.dolbyVisionProfileNumber(CodecProfileLevel.DolbyVisionProfileDvheSt))
        assertEquals(9, DeviceProbe.dolbyVisionProfileNumber(CodecProfileLevel.DolbyVisionProfileDvavSe))
        assertEquals(0, DeviceProbe.dolbyVisionProfileNumber(CodecProfileLevel.DolbyVisionProfileDvavPer))
        assertNull(DeviceProbe.dolbyVisionProfileNumber(0))
        assertNull(DeviceProbe.dolbyVisionProfileNumber(0x30))
        assertNull(DeviceProbe.dolbyVisionProfileNumber(0x10000))
    }

    @Test
    fun eachTrackDrawsFromItsRichestLink() {
        val ass = PlaybackSubtitleTrack(3, url = "/s/3.vtt", vttUrl = "/s/3.vtt", assUrl = "/s/3.ass")
        val pgs = PlaybackSubtitleTrack(4, supUrl = "/s/4.sup")
        val text = PlaybackSubtitleTrack(5, vttUrl = "/s/5.vtt")
        val burned = PlaybackSubtitleTrack(6, codec = "dvd_subtitle")
        assertEquals(SubtitleKind.STYLED, SubtitleKind.of(ass))
        assertEquals("/s/3.ass", SubtitleKind.linkOf(ass))
        assertEquals(SubtitleKind.PICTURE, SubtitleKind.of(pgs))
        assertEquals("/s/4.sup", SubtitleKind.linkOf(pgs))
        assertEquals(SubtitleKind.TEXT, SubtitleKind.of(text))
        assertEquals("/s/5.vtt", SubtitleKind.linkOf(text))
        assertNull(SubtitleKind.of(burned))
        assertNull(SubtitleKind.linkOf(burned))
    }

    @Test
    fun parsedEventsWithoutAnEndAreLeftOut() {
        val cue = Cue.Builder().setText("line").build()
        val events = SubtitleParsing.timedEvents(
            listOf(
                CuesWithTiming(listOf(cue), 1_000_000, 2_000_000),
                CuesWithTiming(listOf(cue), C.TIME_UNSET, 2_000_000),
                CuesWithTiming(listOf(cue), 4_000_000, C.TIME_UNSET),
            ),
        )
        assertEquals(listOf(TimedCues(1_000_000, 3_000_000, listOf(cue))), events)
        val timeline = CueTimeline(events)
        // A delay of half a second moves the line later on the player's clock.
        val delayUs = 500_000L
        assertTrue(timeline.at(1_200_000 - delayUs).isEmpty())
        assertEquals(listOf(cue), timeline.at(3_400_000 - delayUs).flatMap { it.cues })
    }

    @Test
    fun libassColorsBecomeAndroidColors() {
        // libass sends RGBA with alpha as transparency, 0x00 is fully opaque.
        assertEquals(0xFFFF8000.toInt(), LibassTrack.argbOf(0xFF800000.toInt()))
        assertEquals(0x80102030.toInt(), LibassTrack.argbOf(0x1020307F))
        assertEquals(0x00FFFFFF, LibassTrack.argbOf(0xFFFFFFFF.toInt()))
    }

    @Test
    fun libassRendersLargeAreasAtTheLimitWithTheSameShape() {
        assertEquals(1920 to 1080, LibassTrack.renderSize(1920, 1080))
        assertEquals(1280 to 534, LibassTrack.renderSize(1280, 534))
        assertEquals(1920 to 1080, LibassTrack.renderSize(3840, 2160))
        assertEquals(0 to 0, LibassTrack.renderSize(0, 1080))
        val (width, height) = LibassTrack.renderSize(3840, 1600)
        assertTrue(width.toLong() * height <= 1920L * 1080)
        assertEquals(0, width % 2)
        assertEquals(2.4, width.toDouble() / height, 0.01)
    }

    @Test
    fun aByteOrderMarkIsLeftOutForLibass() {
        val marked = byteArrayOf(0xEF.toByte(), 0xBB.toByte(), 0xBF.toByte()) + "[Script Info]".toByteArray()
        assertEquals("[Script Info]", String(LibassTrack.withoutByteOrderMark(marked)))
        val plain = "[Script Info]".toByteArray()
        assertTrue(plain === LibassTrack.withoutByteOrderMark(plain))
    }

    @Test
    fun sessionErrorsUseTheWebPlayersWords() {
        assertEquals("Bedtime started.", PlayerViewModel.describePlaybackError(ApiException(403, "Bedtime started.")))
        assertEquals("Your account does not have permission to play this.", PlayerViewModel.describePlaybackError(ApiException(403, null)))
        assertEquals(
            "The server is busy converting other streams. Try again in a moment.",
            PlayerViewModel.describePlaybackError(ApiException(409, "x")),
        )
        assertEquals("There is no playable file for this item.", PlayerViewModel.describePlaybackError(ApiException(404, null)))
        assertEquals("Playback could not start.", PlayerViewModel.describePlaybackError(UnexpectedResponseException("bad")))
        assertEquals(
            "The server can't be reached. Check that it is running and that this TV is connected to the network.",
            PlayerViewModel.describePlaybackError(IOException()),
        )
        assertEquals(
            PlayerViewModel.describePlaybackError(IOException()),
            PlayerViewModel.describePlaybackError(ApiException(502, null)),
        )
    }

    @Test
    fun thePlayButtonPausesOnlyWhatPlaysOrIsOnItsWay() {
        fun pauses(state: Int, playWhenReady: Boolean = true, suppression: Int = 0, reconnecting: Boolean = false): Boolean {
            val player = Proxy.newProxyInstance(javaClass.classLoader, arrayOf(Player::class.java)) { _, method, _ ->
                when (method.name) {
                    "getPlayWhenReady" -> playWhenReady
                    "getPlaybackState" -> state
                    "getPlaybackSuppressionReason" -> suppression
                    else -> error(method.name)
                }
            } as Player
            return PlayerViewModel.pausesOnToggle(player, reconnecting)
        }
        assertTrue(pauses(Player.STATE_READY))
        assertTrue(pauses(Player.STATE_BUFFERING))
        assertFalse(pauses(Player.STATE_READY, playWhenReady = false))
        assertFalse(pauses(Player.STATE_ENDED))
        assertFalse(pauses(Player.STATE_READY, suppression = Player.PLAYBACK_SUPPRESSION_REASON_TRANSIENT_AUDIO_FOCUS_LOSS))
        // A failed player is idle, and so is one whose stream reconnects.
        assertFalse(pauses(Player.STATE_IDLE))
        assertTrue(pauses(Player.STATE_IDLE, reconnecting = true))
        assertFalse(pauses(Player.STATE_IDLE, playWhenReady = false, reconnecting = true))
    }

    @Test
    fun theScreenStaysOnOnlyWhilePlayingOrOnTheWay() {
        val session = PlaybackSession(playSessionId = "s", streamUrl = "/s", media = PlaybackMediaInfo("movie", 1))
        val opening = PlayerUiState()
        assertTrue(opening.keepsScreenOn)
        assertFalse(opening.copy(loading = false, error = "No").keepsScreenOn)
        val playing = opening.copy(session = session, loading = false, playing = true, paused = false)
        assertTrue(playing.keepsScreenOn)
        assertTrue(playing.copy(playing = false, buffering = true).keepsScreenOn)
        assertFalse(playing.copy(playing = false, paused = true).keepsScreenOn)
        assertFalse(playing.copy(playing = false, ended = true).keepsScreenOn)
        // A stream that reconnects keeps the screen on only for someone waiting to watch on.
        assertTrue(playing.copy(playing = false, loading = true, reconnecting = true).keepsScreenOn)
        assertFalse(playing.copy(playing = false, paused = true, loading = true, reconnecting = true).keepsScreenOn)
    }
}
