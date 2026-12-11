package com.kinora.tv.navigation

import kotlinx.serialization.Serializable

/** Reads the saved server and session and opens the first screen that fits. */
@Serializable
data object StartRoute

@Serializable
data object ServerSetupRoute

@Serializable
data object SignInRoute

/** Who is watching. switching is true when opened from Watch mode, so Back returns there. */
@Serializable
data class ProfilesRoute(val switching: Boolean = false)

@Serializable
data object HomeRoute

@Serializable
data class DetailRoute(val mediaType: String, val id: Long)

@Serializable
data object SearchRoute

/**
 * Every movie. genre, keyword and sort open the page filtered or sorted, as the links of home rows
 * and detail pages do. A genre or sort given here replaces the stored one for this visit only.
 */
@Serializable
data class MoviesRoute(val genre: String? = null, val keyword: String? = null, val sort: String? = null)

/** Every show and anime series, with the same opening filters as MoviesRoute. */
@Serializable
data class ShowsRoute(val genre: String? = null, val keyword: String? = null, val sort: String? = null)

/** Music with its Albums, Artists and Playlists tabs. sort opens the albums in that order. */
@Serializable
data class MusicRoute(val sort: String? = null)

/** The albums of one artist. name shows until the server names the artist itself. */
@Serializable
data class ArtistAlbumsRoute(val id: Long, val name: String)

@Serializable
data class PlaylistRoute(val id: Long)

@Serializable
data object CollectionsRoute

@Serializable
data class CollectionRoute(val id: Long)

@Serializable
data object SettingsRoute

/**
 * The player. startPositionMillis null lets the server resume from saved progress, and fileId
 * null lets the server pick the file. partyId follows a watch party the account joined.
 * whileDownloading plays a release that is still downloading.
 */
@Serializable
data class PlayerRoute(
    val mediaType: String,
    val mediaId: Long,
    val startPositionMillis: Long? = null,
    val fileId: Long? = null,
    val partyId: Long? = null,
    val whileDownloading: Boolean = false,
)

/** The account's active watch parties and invites. */
@Serializable
data object PartiesRoute

/** A cast or crew member. source is tmdb or anilist. */
@Serializable
data class PersonRoute(val source: String, val id: Long)

/**
 * Pick something. row picks from one home row. scope and value narrow the pick to a genre,
 * collection, keyword or series, as the web picker's context does, and mediaType narrows the
 * types within it.
 */
@Serializable
data class PickerRoute(
    val row: String? = null,
    val scope: String? = null,
    val value: String? = null,
    val mediaType: String? = null,
)

/** Find a line, the search of spoken lines. */
@Serializable
data object QuotesRoute

@Serializable
data object LaterRoute

@Serializable
data object ReviewRoute

@Serializable
data object BookmarksRoute

@Serializable
data object ClipsRoute

/** The list of the account's profiles with their editor. */
@Serializable
data object ManageProfilesRoute
