package com.kinora.tv.player

import com.kinora.tv.core.api.KinoraApi
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import java.io.IOException

/**
 * Saves the player settings changed in the player, to the profile or to the title's override.
 * A run of changes, such as several presses of right on one row, sends one request once they
 * stop. The scope outlives the player, so the last change is saved after it closes. Calls come
 * from the main thread.
 */
class PlayerSettingsSaver(private val scope: CoroutineScope, private val api: KinoraApi) {
    private val pending = mutableMapOf<String, Job>()

    /** Saves blocks of the profile's settings, such as {"audio": {...}, "picture": {...}}. */
    fun saveProfile(profileId: Long, blocks: JsonObject) {
        later("profile:$profileId:${blocks.keys.sorted().joinToString(",")}") {
            api.updateProfile(profileId, JsonObject(mapOf("playerSettings" to blocks)))
        }
    }

    /** Saves the audio and picture override of a title. kind and id name it the way show preferences do. */
    fun saveTitle(kind: String, id: Long, override: JsonObject) {
        later("title:$kind:$id") { api.saveShowPreferences(kind, id, JsonObject(mapOf("playerSettings" to override))) }
    }

    /** Forgets the title's override, so it plays with the profile's settings again. */
    fun forgetTitle(kind: String, id: Long) {
        later("title:$kind:$id", 0) {
            api.saveShowPreferences(kind, id, JsonObject(mapOf<String, JsonElement>("playerSettings" to JsonNull)))
        }
    }

    private fun later(key: String, waitMillis: Long = SAVE_DELAY_MILLIS, block: suspend () -> Unit) {
        pending.remove(key)?.cancel()
        pending[key] = scope.launch {
            delay(waitMillis)
            try {
                block()
            } catch (_: IOException) {
                // The settings apply to this player even when they could not be saved.
            }
        }
    }

    companion object {
        /** How long after the last change of a run the settings are sent. */
        const val SAVE_DELAY_MILLIS = 700L
    }
}
