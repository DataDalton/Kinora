package com.kinora.tv.player

import com.kinora.tv.core.model.AudioSettings
import com.kinora.tv.core.model.PictureSettings
import com.kinora.tv.core.model.PlaybackAudioTrack
import com.kinora.tv.core.model.PlayerSettings
import com.kinora.tv.core.playback.AudioOutputInfo
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PlayerSettingsLogicTest {
    private val arc = AudioOutputInfo(passthrough = setOf("ac3"), maxPcmChannels = 2)
    private val receiver = AudioOutputInfo(passthrough = setOf("ac3", "eac3", "truehd"), maxPcmChannels = 8)
    private val atmosTrack = PlaybackAudioTrack(index = 1, codec = "eac3", title = "English Dolby Atmos", channels = 6)

    @Test
    fun aspectScalesTheFittedSurface() {
        val wide = 2.39f
        val screen = 16f / 9
        assertEquals(1f to 1f, PictureLook.surfaceScale(PictureSettings.ASPECT_FIT, wide, screen))
        val (fillX, fillY) = PictureLook.surfaceScale(PictureSettings.ASPECT_FILL, wide, screen)
        assertEquals(fillX, fillY)
        assertEquals(wide / screen, fillY, 1e-4f)
        val (stretchX, stretchY) = PictureLook.surfaceScale(PictureSettings.ASPECT_STRETCH, wide, screen)
        assertEquals(1f, stretchX, 1e-4f)
        assertEquals(wide / screen, stretchY, 1e-4f)
        assertEquals(PictureLook.ZOOM to PictureLook.ZOOM, PictureLook.surfaceScale(PictureSettings.ASPECT_ZOOM, wide, screen))
        // Forcing 4:3 on a 16:9 picture narrows it to the 4:3 share of the screen width.
        val (forcedX, forcedY) = PictureLook.surfaceScale("4:3", screen, screen)
        assertEquals((4f / 3) / screen, forcedX, 1e-4f)
        assertEquals(1f, forcedY, 1e-4f)
        assertEquals(1f to 1f, PictureLook.surfaceScale(PictureSettings.ASPECT_FILL, 0f, screen))
    }

    @Test
    fun picturesAtDefaultAddNoEffects() {
        assertTrue(PictureLook.effects(PictureSettings(aspect = PictureSettings.ASPECT_ZOOM)).isEmpty())
        assertEquals(1, PictureLook.effects(PictureSettings(brightness = 10)).size)
        assertEquals(3, PictureLook.effects(PictureSettings(brightness = 10, contrast = -5, saturation = 20)).size)
    }

    @Test
    fun atmosComesFromTheCodecTitleOrFormat() {
        assertTrue(AudioRouting.isAtmos(atmosTrack, null))
        assertTrue(AudioRouting.isAtmos(PlaybackAudioTrack(index = 0, codec = "truehd"), "audio/eac3-joc"))
        assertFalse(AudioRouting.isAtmos(PlaybackAudioTrack(index = 0, codec = "ac3", title = "Surround"), "audio/ac3"))
    }

    @Test
    fun passthroughCostsNameWhatDecodingDrops() {
        val onArc = AudioRouting.view(atmosTrack, null, passthrough = true, route = arc, decoders = setOf("eac3"), serverAudio = false)
        assertEquals(listOf(AudioRouting.COST_ATMOS, AudioRouting.COST_STEREO), AudioRouting.costs(onArc))
        assertTrue(onArc.offersKeepSurround)
        val onReceiver = AudioRouting.view(atmosTrack, null, passthrough = true, route = receiver, decoders = setOf("eac3"), serverAudio = false)
        assertEquals(listOf(AudioRouting.COST_ATMOS), AudioRouting.costs(onReceiver))
        assertFalse(onReceiver.offersKeepSurround)
        val trueHd = PlaybackAudioTrack(index = 2, codec = "truehd", channels = 8)
        val noDecoder = AudioRouting.view(trueHd, null, passthrough = true, route = receiver, decoders = setOf("ac3"), serverAudio = false)
        assertTrue(AudioRouting.COST_NO_DECODER in AudioRouting.costs(noDecoder))
    }

    @Test
    fun decodingAndServerAudioFollowTheSettings() {
        assertFalse(AudioRouting.shouldDecode(AudioSettings(), serverAudio = false))
        assertFalse(AudioRouting.shouldDecode(AudioSettings(leveling = true, delayMs = 100), serverAudio = false))
        assertTrue(AudioRouting.shouldDecode(AudioSettings(night = "light"), serverAudio = false))
        assertFalse(AudioRouting.shouldDecode(AudioSettings(night = "light"), serverAudio = true))
        val keep = PlayerSettings(audio = AudioSettings(night = "light", keepSurroundOverArc = true))
        assertEquals(keep.audio, AudioRouting.serverAudioFor(keep, arc))
        assertNull(AudioRouting.serverAudioFor(keep, receiver))
        assertNull(AudioRouting.serverAudioFor(PlayerSettings(), arc))
    }

    @Test
    fun subtitleLeftToRightReadsClampsAndLabels() {
        assertNull(SubtitleStyles.horizontalPercent(SubtitleStyles.DEFAULT))
        assertNull(SubtitleStyles.horizontalPercent(mapOf("horizontalPercent" to "")))
        assertEquals(20, SubtitleStyles.horizontalPercent(mapOf("horizontalPercent" to "20")))
        assertEquals(100, SubtitleStyles.horizontalPercent(mapOf("horizontalPercent" to "140")))
        assertEquals(0, SubtitleStyles.horizontalPercent(mapOf("horizontalPercent" to "-5")))
        assertEquals("Centered", SubtitleStyles.horizontalLabel(null))
        assertEquals("Centered", SubtitleStyles.horizontalLabel(50))
        assertEquals("20% from the left", SubtitleStyles.horizontalLabel(20))
        assertEquals("15% from the right", SubtitleStyles.horizontalLabel(85))
        val json = SubtitleStyles.toJson(mapOf("horizontalPercent" to "35"))
        assertEquals(JsonPrimitive(35), json["horizontalPercent"])
        assertEquals(JsonNull, SubtitleStyles.toJson(mapOf("horizontalPercent" to ""))["horizontalPercent"])
    }

    /** A packed ARGB color, written out since the Android color helpers are stubs in unit tests. */
    private fun argb(alpha: Int, red: Int, green: Int, blue: Int): Int = (alpha shl 24) or (red shl 16) or (green shl 8) or blue

    @Test
    fun boxColorAndOpacityApplyOnlyToTheBox() {
        val box = SubtitleStyles.DEFAULT + ("background" to "box")
        // The defaults give black at three quarters, the box before these keys existed.
        assertEquals(argb(191, 0, 0, 0), SubtitleStyles.boxArgb(box))
        val blue = box + mapOf("boxColor" to "#0000FF", "boxOpacity" to "40")
        assertEquals(argb(102, 0, 0, 255), SubtitleStyles.boxArgb(blue))
        assertEquals(0, SubtitleStyles.boxArgb(SubtitleStyles.DEFAULT + mapOf("boxColor" to "#ff0000")))
        assertEquals(SubtitleStyles.DEFAULT_BOX_COLOR, SubtitleStyles.boxColor(mapOf("boxColor" to "red")))
        assertEquals(SubtitleStyles.BOX_OPACITY_MAX, SubtitleStyles.boxOpacity(mapOf("boxOpacity" to "130")))
        assertEquals(SubtitleStyles.DEFAULT_BOX_OPACITY, SubtitleStyles.boxOpacity(emptyMap()))
        val json = SubtitleStyles.toJson(mapOf("boxColor" to "#404040", "boxOpacity" to "55"))
        assertEquals(JsonPrimitive("#404040"), json["boxColor"])
        assertEquals(JsonPrimitive(55), json["boxOpacity"])
    }

    @Test
    fun movedTextIsPushedInwardToStayOnThePicture() {
        val parent = 1000f
        // A narrow block sits where it is asked.
        assertEquals(0.2f, SubtitleStyles.centerFraction(20, 100f, parent), 1e-6f)
        assertEquals(0.5f, SubtitleStyles.centerFraction(50, 100f, parent), 1e-6f)
        // A wider block at an edge moves in until its edge meets the picture's.
        assertEquals(0.15f, SubtitleStyles.centerFraction(0, 300f, parent), 1e-6f)
        assertEquals(0.85f, SubtitleStyles.centerFraction(100, 300f, parent), 1e-6f)
        assertEquals(0.3f, SubtitleStyles.centerFraction(10, 600f, parent), 1e-6f)
        // A block as wide as the picture stays centered whatever the place.
        assertEquals(0.5f, SubtitleStyles.centerFraction(0, parent, parent), 1e-6f)
        assertEquals(0.5f, SubtitleStyles.centerFraction(100, parent * 2, parent), 1e-6f)
        // Before the view has a size the place is used as it is.
        assertEquals(0.7f, SubtitleStyles.centerFraction(70, 300f, 0f), 1e-6f)
    }

    @Test
    fun subtitleStyleSizesHeightsAndJson() {
        assertEquals(0.052f, SubtitleStyles.sizeFraction(SubtitleStyles.DEFAULT + ("size" to "large")), 1e-6f)
        val free = SubtitleStyles.DEFAULT + mapOf("size" to "large", "sizePercent" to "150")
        assertEquals(0.04f * 1.5f, SubtitleStyles.sizeFraction(free), 1e-5f)
        assertEquals(130, SubtitleStyles.shownSizePercent(SubtitleStyles.DEFAULT + ("size" to "large")))
        assertEquals(0.08f, SubtitleStyles.bottomFraction(SubtitleStyles.DEFAULT), 1e-6f)
        assertEquals(0.16f, SubtitleStyles.bottomFraction(SubtitleStyles.DEFAULT + ("position" to "raised")), 1e-6f)
        assertEquals(0.3f, SubtitleStyles.bottomFraction(SubtitleStyles.DEFAULT + ("positionPercent" to "30")), 1e-6f)
        assertEquals(SubtitleStyles.SIZE_PERCENT_MAX, SubtitleStyles.sizePercent(mapOf("sizePercent" to "900")))
        assertEquals(SubtitleStyles.DEFAULT_FONT, SubtitleStyles.font(mapOf("font" to "comic")))
        assertEquals("condensed", SubtitleStyles.font(mapOf("font" to "condensed")))
        val json = SubtitleStyles.toJson(mapOf("size" to "small", "sizePercent" to "120", "positionPercent" to ""))
        assertEquals(JsonPrimitive("small"), json["size"])
        assertEquals(JsonPrimitive(120), json["sizePercent"])
        assertEquals(JsonNull, json["positionPercent"])
    }
}
