package com.kinora.tv.core.model

import com.kinora.tv.core.api.KinoraJson
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject

@Serializable
data class PlaylistOwner(val userId: Long? = null, val username: String = "", val profileName: String? = null) {
    val displayName: String get() = profileName ?: username
}

/** A music playlist as GET /music/playlists lists it. */
@Serializable
data class PlaylistSummary(
    val id: Long,
    val name: String = "",
    val description: String? = null,
    val kind: String = "manual",
    val trackCount: Int = 0,
    // Seconds. Smart playlists leave it out.
    val durationSeconds: Int? = null,
    val coverUrls: List<String> = emptyList(),
    val isOwner: Boolean = true,
    val owner: PlaylistOwner = PlaylistOwner(),
    // Whether the profile may add songs to it, its own or one shared for editing.
    val canEdit: Boolean = false,
)

/** The profile's own playlists and the ones other accounts share with it. */
@Serializable
data class PlaylistList(val own: List<PlaylistSummary> = emptyList(), val shared: List<PlaylistSummary> = emptyList())

/** A song of a playlist. hasFile is false for a song not downloaded yet. */
@Serializable
data class PlaylistTrack(
    val id: Long,
    val title: String = "",
    // Seconds.
    val durationSeconds: Int? = null,
    val artistName: String? = null,
    val albumTitle: String? = null,
    val coverUrl: String? = null,
    val explicit: Boolean = false,
    val hasFile: Boolean = false,
)

/**
 * GET /music/playlists/{id}. Manual playlists list entries that hold their song under track,
 * smart playlists list the songs themselves, so tracks reads both shapes.
 */
@Serializable
data class PlaylistDetail(
    val id: Long,
    val name: String = "",
    val description: String? = null,
    val kind: String = "manual",
    val trackCount: Int = 0,
    val durationSeconds: Int? = null,
    val coverUrls: List<String> = emptyList(),
    val isOwner: Boolean = true,
    val owner: PlaylistOwner = PlaylistOwner(),
    private val tracks: List<JsonObject> = emptyList(),
) {
    val songs: List<PlaylistTrack> by lazy {
        tracks.map { entry ->
            val song = (entry["track"] as? JsonObject) ?: entry
            KinoraJson.decodeFromJsonElement(PlaylistTrack.serializer(), song)
        }
    }
}
