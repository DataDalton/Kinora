package com.kinora.tv.core.model

import com.kinora.tv.core.Fixtures
import com.kinora.tv.core.api.KinoraJson
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PlayerSettingsParsingTest {
    @Test
    fun partialSettingsFillTheDefaults() {
        val settings = KinoraJson.decodeFromString(
            PlayerSettings.serializer(),
            """{"audio":{"dialog":"high","boost":150},"music":{"repeat":"one"}}""",
        )
        assertEquals("high", settings.audio.dialog)
        assertEquals(150, settings.audio.boost)
        assertEquals(EqPresets.FLAT, settings.audio.eq.preset)
        assertEquals(PictureSettings(), settings.picture)
        assertEquals(MusicSettings.REPEAT_ONE, settings.music.repeat)
        assertFalse(settings.audio.isOff)
    }

    @Test
    fun unknownWordsAndOutOfRangeValuesNormalize() {
        val settings = KinoraJson.decodeFromString(
            PlayerSettings.serializer(),
            """{"audio":{"dialog":"loud","boost":400,"balance":-300,"delayMs":1013,"eq":{"preset":"flat","bands":[20,0,0]}},""" +
                """"picture":{"brightness":90,"aspect":"2:1"},"music":{"crossfadeSeconds":30}}""",
        ).normalized()
        assertEquals(AudioSettings.DIALOG_OFF, settings.audio.dialog)
        assertEquals(AudioSettings.MAX_BOOST, settings.audio.boost)
        assertEquals(-AudioSettings.MAX_BALANCE, settings.audio.balance)
        assertEquals(0, settings.audio.delayMs % AudioSettings.DELAY_STEP_MS)
        assertEquals(EqPresets.BAND_COUNT, settings.audio.eq.bands.size)
        assertEquals(EqPresets.MAX_GAIN, settings.audio.eq.bands.first(), 0.0)
        assertEquals(PictureSettings.MAX_BRIGHTNESS, settings.picture.brightness)
        assertEquals(PictureSettings.ASPECT_FIT, settings.picture.aspect)
        assertEquals(MusicSettings.MAX_CROSSFADE_SECONDS, settings.music.crossfadeSeconds)
    }

    @Test
    fun offIgnoresLevelingDelayAndKeepSurround() {
        assertTrue(AudioSettings(leveling = true, delayMs = 500, keepSurroundOverArc = true).isOff)
        assertFalse(AudioSettings(balance = 10).isOff)
        assertFalse(AudioSettings(eq = EqSettings("bassBoost", EqPresets.BUILT_IN.getValue("bassBoost"))).isOff)
    }

    @Test
    fun presetsMatchTheirBands() {
        val custom = listOf(EqPreset(id = "7", name = "Mine", bands = List(EqPresets.BAND_COUNT) { 1.0 }))
        assertEquals("voice", EqPresets.presetFor(EqPresets.BUILT_IN.getValue("voice"), custom))
        assertEquals("custom:7", EqPresets.presetFor(List(EqPresets.BAND_COUNT) { 1.0 }, custom))
        assertEquals(EqPresets.CUSTOM, EqPresets.presetFor(List(EqPresets.BAND_COUNT) { 2.5 }, custom))
        assertEquals(custom.single().bands, EqPresets.bandsOf("custom:7", custom))
        assertNull(EqPresets.bandsOf("custom:8", custom))
    }

    @Test
    fun presetListStopsAtTheServerLimit() {
        val bands = List(EqPresets.BAND_COUNT) { 2.0 }
        val nineteen = (1..EqPresets.MAX_CUSTOM - 1).map { EqPreset(id = "p$it", name = "Custom $it", bands = bands) }
        assertTrue(EqPresetEdits.canAdd(nineteen))
        val name = EqPresetEdits.nextName(nineteen)
        assertEquals("Custom ${EqPresets.MAX_CUSTOM}", name)
        val added = EqPresetEdits.withAdded(nineteen, name, bands)!!
        assertEquals(EqPresets.MAX_CUSTOM, added.size)
        // The new preset goes without an id for the server to assign one.
        assertFalse("id" in added.last().jsonObject)
        assertEquals("p1", added.first().jsonObject["id"]!!.jsonPrimitive.content)
        val full = nineteen + EqPreset(id = "last", name = name, bands = bands)
        assertFalse(EqPresetEdits.canAdd(full))
        assertNull(EqPresetEdits.withAdded(full, EqPresetEdits.nextName(full), bands))
    }

    @Test
    fun removingAPresetSendsTheRest() {
        val presets = listOf(EqPreset(id = "a", name = "One"), EqPreset(id = "b", name = "Two"))
        val left = EqPresetEdits.without(presets, "custom:a")
        assertEquals(listOf("b"), left.map { it.jsonObject["id"]!!.jsonPrimitive.content })
        assertEquals(2, EqPresetEdits.without(presets, "custom:zz").size)
    }

    @Test
    fun levelingTargetsMinusTwentyWithinTwelveDecibels() {
        assertEquals(10.0, Leveling.gainDb(true, StreamLoudness(integrated = -30.0))!!, 1e-9)
        assertEquals(-12.0, Leveling.gainDb(true, StreamLoudness(integrated = -2.0))!!, 1e-9)
        assertEquals(12.0, Leveling.gainDb(true, StreamLoudness(integrated = -40.0))!!, 1e-9)
        assertNull(Leveling.gainDb(false, StreamLoudness(integrated = -30.0)))
        assertNull(Leveling.gainDb(true, null))
        assertNull(Leveling.gainDb(true, StreamLoudness()))
    }

    @Test
    fun titleOverrideHoldsAudioAndPictureOnly() {
        val json = PlayerSettings(audio = AudioSettings(dialog = "low")).titleOverrideJson()
        assertEquals(setOf("audio", "picture"), json.keys)
    }

    @Test
    fun profileTakesSettingsPresetsAndANumericSubtitleStyle() {
        val profile = KinoraJson.decodeFromString(
            ViewerProfile.serializer(),
            """{"id":3,"name":"Sam","subtitleStyle":{"size":"large","sizePercent":120,"positionPercent":null,"horizontalPercent":30,"font":"serif"},""" +
                """"playerSettings":{"picture":{"contrast":10}},"eqPresets":[{"id":12,"name":"Room","bands":[1,1,1,1,1,1,1,1,1,1]}]}""",
        )
        assertEquals("120", profile.subtitleStyle["sizePercent"])
        assertEquals("serif", profile.subtitleStyle["font"])
        assertFalse("positionPercent" in profile.subtitleStyle)
        assertEquals("30", profile.subtitleStyle["horizontalPercent"])
        assertEquals(10, profile.playerSettings.picture.contrast)
        assertEquals("custom:12", profile.eqPresets.single().presetId)
    }

    @Test
    fun recordedProfileCarriesTheFullStyleAndPlayerSettings() {
        val profile = KinoraJson.decodeFromString(ViewerProfile.serializer(), Fixtures.read("profiles_active"))
        assertEquals("default", profile.subtitleStyle["font"])
        assertEquals("#000000", profile.subtitleStyle["boxColor"])
        assertEquals("75", profile.subtitleStyle["boxOpacity"])
        // Null keys follow their presets, so they are left out of the map.
        assertFalse("horizontalPercent" in profile.subtitleStyle)
        assertFalse("positionPercent" in profile.subtitleStyle)
        assertEquals(PlayerSettings(), profile.playerSettings)
        assertTrue(profile.eqPresets.isEmpty())
    }

    @Test
    fun sessionCarriesSettingsLoudnessPresetsAndFrameRate() {
        val recorded = KinoraJson.parseToJsonElement(Fixtures.read("playback_session")).jsonObject
        val video = (recorded["video"] as? JsonObject).orEmpty()
        val extended = JsonObject(
            recorded + mapOf(
                "playerSettings" to KinoraJson.parseToJsonElement("""{"audio":{"night":"strong"}}"""),
                "playerSettingsRemembered" to KinoraJson.parseToJsonElement("true"),
                "loudness" to KinoraJson.parseToJsonElement("""{"integrated":-23.5,"truePeak":-1.2,"range":7.0}"""),
                "eqPresets" to KinoraJson.parseToJsonElement("""[{"id":"a1","name":"Desk","bands":[0,0,0,0,0,0,0,0,0,3]}]"""),
                "video" to JsonObject(video + ("frameRate" to KinoraJson.parseToJsonElement("23.976"))),
            ),
        )
        val session = KinoraJson.decodeFromJsonElement(PlaybackSession.serializer(), extended)
        assertEquals("strong", session.playerSettings!!.audio.night)
        assertTrue(session.playerSettingsRemembered)
        assertEquals(-23.5, session.loudness!!.integrated!!, 0.0)
        assertEquals("Desk", session.eqPresets.single().name)
        assertEquals(23.976, session.video!!.frameRate!!, 0.0)
        // A session from a server without these fields parses with them empty.
        val older = JsonObject(recorded - setOf("playerSettings", "playerSettingsRemembered", "loudness", "eqPresets"))
        val plain = KinoraJson.decodeFromJsonElement(PlaybackSession.serializer(), older)
        assertNull(plain.playerSettings)
        assertNull(plain.loudness)
        assertFalse(plain.playerSettingsRemembered)
    }
}
