package com.kinora.tv.ui.profiles

import com.kinora.tv.core.model.AudioSettings
import com.kinora.tv.core.model.PlayerSettings
import com.kinora.tv.core.model.ViewerProfile
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ProfileBodyTest {
    private val profile = ViewerProfile(
        id = 4,
        name = "Sam",
        subtitleStyle = mapOf("size" to "large"),
        playerSettings = PlayerSettings(audio = AudioSettings(night = "light")),
    )

    @Test
    fun renameLeavesStyleAndPlayerSettingsOut() {
        val draft = ProfileDraft.of(profile).copy(name = "Samantha")
        val body = ManageProfilesViewModel.body(draft, creating = false)
        assertEquals("Samantha", body["name"]!!.jsonPrimitive.content)
        assertFalse("subtitleStyle" in body)
        assertFalse("playerSettings" in body)
    }

    @Test
    fun changedStyleGoesWithoutThePlayerSettings() {
        val draft = ProfileDraft.of(profile).let { it.copy(subtitleStyle = it.subtitleStyle + ("color" to "#ffff00")) }
        val body = ManageProfilesViewModel.body(draft, creating = false)
        assertEquals("#ffff00", body["subtitleStyle"]!!.jsonObject["color"]!!.jsonPrimitive.content)
        assertFalse("playerSettings" in body)
    }

    @Test
    fun leftToRightTravelsWithTheStyleAndResetsAsNull() {
        val moved = ProfileDraft.of(profile).let { it.copy(subtitleStyle = it.subtitleStyle + ("horizontalPercent" to "30")) }
        val sent = ManageProfilesViewModel.body(moved, creating = false)["subtitleStyle"]!!.jsonObject
        assertEquals(30, sent["horizontalPercent"]!!.jsonPrimitive.content.toInt())
        val stored = profile.copy(subtitleStyle = profile.subtitleStyle + ("horizontalPercent" to "30"))
        val centered = ProfileDraft.of(stored).let { it.copy(subtitleStyle = it.subtitleStyle + ("horizontalPercent" to "")) }
        val reset = ManageProfilesViewModel.body(centered, creating = false)["subtitleStyle"]!!.jsonObject
        assertEquals(JsonNull, reset["horizontalPercent"])
    }

    @Test
    fun boxColorAndOpacityTravelWithTheStyle() {
        val draft = ProfileDraft.of(profile).let {
            it.copy(subtitleStyle = it.subtitleStyle + mapOf("background" to "box", "boxColor" to "#ffff00", "boxOpacity" to "50"))
        }
        val sent = ManageProfilesViewModel.body(draft, creating = false)["subtitleStyle"]!!.jsonObject
        assertEquals("#ffff00", sent["boxColor"]!!.jsonPrimitive.content)
        assertEquals(50, sent["boxOpacity"]!!.jsonPrimitive.content.toInt())
    }

    @Test
    fun changedPlayerSettingsGoWithoutTheStyle() {
        val draft = ProfileDraft.of(profile).let { it.copy(playerSettings = it.playerSettings.copy(audio = AudioSettings(boost = 150))) }
        val body = ManageProfilesViewModel.body(draft, creating = false)
        assertTrue("playerSettings" in body)
        assertEquals(150, body["playerSettings"]!!.jsonObject["audio"]!!.jsonObject["boost"]!!.jsonPrimitive.content.toInt())
        assertFalse("subtitleStyle" in body)
    }

    @Test
    fun aChangeUndoneInTheSameEditSendsNothing() {
        val opened = ProfileDraft.of(profile)
        val draft = opened.copy(playerSettings = PlayerSettings()).copy(playerSettings = opened.playerSettings)
        assertFalse("playerSettings" in ManageProfilesViewModel.body(draft, creating = false))
    }

    @Test
    fun aNewProfileLeavesBothForTheFollowUp() {
        val draft = ProfileDraft(name = "New").copy(playerSettings = PlayerSettings(audio = AudioSettings(boost = 120)))
        val body = ManageProfilesViewModel.body(draft, creating = true)
        assertFalse("subtitleStyle" in body)
        assertFalse("playerSettings" in body)
    }
}
