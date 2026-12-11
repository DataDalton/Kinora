package com.kinora.tv.ui.browse

import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.model.BrowseSettings
import kotlinx.coroutines.flow.first
import kotlinx.serialization.SerializationException
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject

/** The sort and filters each profile last used on each browse page of this TV. */
interface BrowseSettingsStore {
    suspend fun read(profileId: Long?, page: String, defaults: BrowseSettings): BrowseSettings

    suspend fun write(profileId: Long?, page: String, settings: BrowseSettings)
}

private val Context.browseDataStore: DataStore<Preferences> by preferencesDataStore(name = "browse")

/** Keeps the settings as JSON in DataStore, one key per profile and page. */
class DataStoreBrowseSettings(context: Context) : BrowseSettingsStore {
    private val store = context.applicationContext.browseDataStore

    override suspend fun read(profileId: Long?, page: String, defaults: BrowseSettings): BrowseSettings {
        val raw = store.data.first()[key(profileId, page)] ?: return defaults
        return decodeStoredSettings(raw, defaults)
    }

    override suspend fun write(profileId: Long?, page: String, settings: BrowseSettings) {
        store.edit { it[key(profileId, page)] = KinoraJson.encodeToString(BrowseSettings.serializer(), settings) }
    }

    private fun key(profileId: Long?, page: String) = stringPreferencesKey("${profileId ?: "none"}.$page")
}

/**
 * Reads stored settings, moving the filters of older versions onto the ones the server now takes.
 * unwatched becomes the Unwatched watch state, and a 4K resolution or HDR becomes the picture
 * filter, HDR first since it is the narrower. 1080p and 720p have no match and are dropped. A
 * value that cannot be read at all starts the page over from the defaults.
 */
fun decodeStoredSettings(raw: String, defaults: BrowseSettings): BrowseSettings = try {
    val root = KinoraJson.parseToJsonElement(raw).jsonObject
    val filters = root["filters"] as? JsonObject
    val migrated = if (filters == null) root else JsonObject(root + ("filters" to migrateFilters(filters)))
    KinoraJson.decodeFromJsonElement(BrowseSettings.serializer(), migrated)
} catch (_: SerializationException) {
    defaults
} catch (_: IllegalArgumentException) {
    defaults
}

private fun migrateFilters(filters: JsonObject): JsonObject {
    val unwatched = (filters["unwatched"] as? JsonPrimitive)?.booleanOrNull == true
    val hdr = (filters["hdr"] as? JsonPrimitive)?.booleanOrNull == true
    val uhd = (filters["resolution"] as? JsonPrimitive)?.contentOrNull == LEGACY_UHD
    val moved = filters - setOf("unwatched", "hdr", "resolution")
    val watch = if (unwatched && moved["watch"] == null) mapOf("watch" to JsonPrimitive("unwatched")) else emptyMap()
    val picture = when {
        moved["picture"] != null -> null
        hdr -> "hdr"
        uhd -> "4k"
        else -> null
    }
    return JsonObject(moved + watch + (picture?.let { mapOf("picture" to JsonPrimitive(it)) } ?: emptyMap()))
}

// The resolution key older versions stored for 4K.
private const val LEGACY_UHD = "2160p"
