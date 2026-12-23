package com.kinora.tv.core.model

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject

/** Media types of Watch cards. Movies, shows, anime and albums have a detail page. */
object MediaTypes {
    const val MOVIE = "movie"
    const val SHOW = "show"
    const val ANIME = "anime"
    const val ALBUM = "album"
    const val EPISODE = "episode"
    const val ANIME_EPISODE = "anime_episode"
    const val TRACK = "track"
    const val EXTRA = "extra"

    val detailTypes = setOf(MOVIE, SHOW, ANIME, ALBUM)
    val playableTypes = setOf(MOVIE, EPISODE, ANIME_EPISODE, TRACK, EXTRA)

    fun hasDetail(mediaType: String): Boolean = mediaType in detailTypes

    fun isPlayable(mediaType: String): Boolean = mediaType in playableTypes
}

/** Saved progress of an item in seconds. */
@Serializable
data class CardProgress(val position: Double, val duration: Double, val watched: Boolean) {
    /**
     * True when playback continues at the position, the rule of the server's resumeFrom. A watched
     * movie or episode keeps its watched mark and still continues while it is played again.
     */
    val resumable: Boolean get() = duration > 0 && position >= MIN_RESUME_SECONDS && position < duration * WATCHED_FRACTION

    /** Share played from 0 to 1, or null when there is nothing to continue. */
    fun fraction(): Float? = if (resumable) (position / duration).toFloat() else null

    companion object {
        private const val MIN_RESUME_SECONDS = 60.0
        private const val WATCHED_FRACTION = 0.9
    }
}

/** The series an episode card belongs to. type is show or anime. */
@Serializable
data class ShowRef(val type: String, val id: Long, val title: String? = null)

@Serializable
data class WatchCard(
    val mediaType: String,
    val id: Long,
    val title: String = "",
    val subtitle: String? = null,
    val year: Int? = null,
    val posterPath: String? = null,
    val backdropPath: String? = null,
    val stillPath: String? = null,
    // A stream link of a frame of the episode's file, for an episode without a still.
    val frameUrl: String? = null,
    val progress: CardProgress? = null,
    val playable: Boolean = false,
    val badge: String? = null,
    val show: ShowRef? = null,
) {
    /** The detail page of the card, the series for an episode, or null for cards that only play. */
    fun detailTarget(): Pair<String, Long>? = when {
        MediaTypes.hasDetail(mediaType) -> mediaType to id
        show != null && (mediaType == MediaTypes.EPISODE || mediaType == MediaTypes.ANIME_EPISODE) -> show.type to show.id
        else -> null
    }
}

/**
 * A home row. kind is continue, nextup, catchup, later, coming, recent, collection, because, pick
 * or genre. Rows of other kinds show as plain poster rows.
 */
@Serializable
data class WatchRow(
    val id: String,
    val title: String = "",
    val kind: String = "",
    val items: List<WatchCard> = emptyList(),
    val more: Boolean = false,
) {
    companion object {
        const val KIND_CONTINUE = "continue"
        const val KIND_NEXT_UP = "nextup"
        const val KIND_COMING = "coming"
        const val KIND_RECENT = "recent"
        const val KIND_COLLECTION = "collection"
        const val KIND_GENRE = "genre"
        const val KIND_CATCH_UP = "catchup"
        const val KIND_LATER = "later"
        const val KIND_BECAUSE = "because"
        const val KIND_PICK = "pick"
    }
}

@Serializable
data class WatchHome(val rows: List<WatchRow> = emptyList())

@Serializable
data class WatchRowPage(val items: List<WatchCard> = emptyList(), val more: Boolean = false)

@Serializable
data class WatchPerson(val id: Long? = null, val name: String, val character: String? = null, val profilePath: String? = null)

@Serializable
data class WatchEpisode(
    val id: Long,
    val mediaType: String,
    val seasonNumber: Int = 0,
    val episodeNumber: Int? = null,
    val title: String = "",
    val overview: String? = null,
    val stillPath: String? = null,
    // A stream link of a frame of the episode's file, for an episode without a still.
    val frameUrl: String? = null,
    // Minutes.
    val runtime: Int? = null,
    val airDate: String? = null,
    val progress: CardProgress? = null,
    val playable: Boolean = false,
    // The episode's versions when it has two or more files, else empty.
    val versions: List<PlaybackVersion> = emptyList(),
    val extras: List<WatchExtra> = emptyList(),
)

@Serializable
data class WatchSeason(
    val seasonNumber: Int,
    val title: String? = null,
    val episodes: List<WatchEpisode> = emptyList(),
    // The extras in the season's folder, in display order.
    val extras: List<WatchExtra> = emptyList(),
)

/**
 * A trailer, featurette, deleted scene or other bonus video beside a movie or series. It plays as
 * media type extra with its id. seasonNumber is null for the title's own extras, group names the
 * folder below the extras folder, and thumbnailUrl is a frame of the file once it was probed.
 */
@Serializable
data class WatchExtra(
    val id: Long,
    val kind: String = KIND_OTHER,
    val title: String = "",
    val seasonNumber: Int? = null,
    val group: String? = null,
    val episodeId: Long? = null,
    val durationSeconds: Double? = null,
    val thumbnailUrl: String? = null,
) {
    companion object {
        const val KIND_TRAILER = "trailer"
        const val KIND_OTHER = "other"

        /** Headings of each kind, in the order the groups show. */
        val KIND_HEADINGS = listOf(
            KIND_TRAILER to "Trailers",
            "featurette" to "Featurettes",
            "behindTheScenes" to "Behind the scenes",
            "deletedScene" to "Deleted scenes",
            "interview" to "Interviews",
            "scene" to "Scenes",
            "short" to "Shorts",
            KIND_OTHER to "Other extras",
        )

        private fun seasonName(seasonNumber: Int) = if (seasonNumber == 0) "Specials" else "Season $seasonNumber"

        private fun kindGroups(extras: List<WatchExtra>, heading: (String, String?) -> String): List<Pair<String, List<WatchExtra>>> =
            KIND_HEADINGS.flatMap { (kind, kindHeading) ->
                val ofKind = extras.filter { it.kind == kind }
                val loose = ofKind.filter { it.group.isNullOrEmpty() }
                val looseGroup = if (loose.isEmpty()) emptyList() else listOf(heading(kindHeading, null) to loose)
                val named = ofKind.mapNotNull { it.group?.takeIf(String::isNotEmpty) }.distinct().map { name ->
                    heading(kindHeading, name) to ofKind.filter { it.group == name }
                }
                looseGroup + named
            }

        /**
         * The title's own extras grouped by kind and subfolder, then each season's extras in one group
         * per season, with a season's subfolders as groups of their own, as the web page groups them.
         */
        fun groups(extras: List<WatchExtra>): List<Pair<String, List<WatchExtra>>> {
            val own = kindGroups(extras.filter { it.seasonNumber == null }) { kindHeading, group -> group ?: kindHeading }
            val seasons = extras.mapNotNull { it.seasonNumber }.distinct().sorted().flatMap { season ->
                val ofSeason = extras.filter { it.seasonNumber == season }
                val loose = ofSeason.filter { it.group.isNullOrEmpty() }
                val looseGroup = if (loose.isEmpty()) emptyList() else listOf(seasonName(season) to loose)
                looseGroup + kindGroups(ofSeason.filter { !it.group.isNullOrEmpty() }) { _, group -> "$group (${seasonName(season)})" }
            }
            return own + seasons
        }
    }
}

/** What the detail page's More menu may offer. Kids profiles get none. */
@Serializable
data class WatchDetailActions(
    val canDelete: Boolean = false,
    val canDownload: Boolean = false,
    val canAnalyze: Boolean = false,
    val canEditCollections: Boolean = false,
)

@Serializable
data class WatchTrack(
    val id: Long,
    val title: String = "",
    val trackNumber: Int? = null,
    val discNumber: Int? = null,
    // Seconds.
    val duration: Int? = null,
    val artist: String? = null,
    val explicit: Boolean = false,
    val playable: Boolean = false,
)

/** The episode that plays next for a series, with the position it resumes at. */
@Serializable
data class WatchNext(val mediaType: String, val id: Long, val title: String = "", val resumePosition: Double = 0.0)

@Serializable
data class CollectionRef(val id: Long, val name: String = "")

/** GET /watch/item/{mediaType}/{id}. The summary form leaves out every field after logoPath. */
@Serializable
data class WatchDetail(
    val mediaType: String,
    val id: Long,
    val title: String = "",
    val overview: String? = null,
    val year: Int? = null,
    val backdropPath: String? = null,
    val posterPath: String? = null,
    val logoPath: String? = null,
    // Minutes.
    val runtime: Int? = null,
    val genres: List<String> = emptyList(),
    val keywords: List<String> = emptyList(),
    val certification: String? = null,
    val rating: Double? = null,
    val trailerKey: String? = null,
    val topCast: List<WatchPerson> = emptyList(),
    val directors: List<WatchPerson> = emptyList(),
    val studios: List<String> = emptyList(),
    val seasons: List<WatchSeason> = emptyList(),
    val tracks: List<WatchTrack> = emptyList(),
    val artist: String? = null,
    val progress: CardProgress? = null,
    val next: WatchNext? = null,
    // The first episode of a series with nothing left to watch. Absent from older servers.
    val again: WatchNext? = null,
    val collections: List<CollectionRef> = emptyList(),
    val playable: Boolean = true,
    val inLibrary: Boolean = true,
    val tagline: String? = null,
    // Picture then sound badges of the main file, such as 4K, Dolby Vision, Atmos and 5.1.
    val badges: List<String> = emptyList(),
    // Seconds of the main file, or of the next episode's file, when it was probed.
    val duration: Double? = null,
    val writers: List<WatchPerson> = emptyList(),
    val actions: WatchDetailActions = WatchDetailActions(),
    // The movie's versions when it has two or more files, else empty.
    val versions: List<PlaybackVersion> = emptyList(),
    // The title's own extras, then those of each season, in display order.
    val extras: List<WatchExtra> = emptyList(),
    // The first local trailer among the title's own extras, which the Trailer button plays.
    val trailerExtraId: Long? = null,
)

/** A title the user may request, from the metadata providers. requestStatus is the latest request's state. */
@Serializable
data class RequestableResult(
    val mediaType: String,
    val externalId: Long,
    val title: String,
    val year: Int? = null,
    val posterPath: String? = null,
    val overview: String? = null,
    val requestStatus: String? = null,
    val requestable: Boolean = true,
) {
    /** True when a new request may be made, which is when none exists or the last one was denied or cancelled. */
    fun canRequestAgain(): Boolean = requestStatus == null || requestStatus == "denied" || requestStatus == "cancelled"
}

@Serializable
data class WatchSearchResults(val library: List<WatchCard> = emptyList(), val requestable: List<RequestableResult> = emptyList())

@Serializable
data class WatchShuffle(val items: List<WatchCard> = emptyList())

@Serializable
data class WatchCollection(
    val id: Long,
    val name: String = "",
    val description: String? = null,
    val kind: String = "manual",
    val itemCount: Int = 0,
    val pinned: Boolean = false,
    val posterPath: String? = null,
    val backdropPath: String? = null,
    val isSystem: Boolean = false,
    val sort: String? = null,
    val rules: JsonObject? = null,
    val seasonalStart: String? = null,
    val seasonalEnd: String? = null,
    val canEdit: Boolean = false,
)

@Serializable
data class WatchCollectionList(val collections: List<WatchCollection> = emptyList())

@Serializable
data class WatchCollectionItems(
    val collection: WatchCollection? = null,
    val items: List<WatchCard> = emptyList(),
    val more: Boolean = false,
)

/** Scopes of GET /watch/random and /watch/shuffle. */
object RandomScopes {
    const val LIBRARY = "library"
    const val GENRE = "genre"
    const val COLLECTION = "collection"
    const val SHOW = "show"
    const val ANIME = "anime"
    const val ARTIST = "artist"

    /** The shuffle scope and value of a genre or collection row, from ids such as genre:Action and collection:4. */
    fun forRow(rowId: String): Pair<String, String>? {
        val separator = rowId.indexOf(':')
        if (separator < 0) return null
        val prefix = rowId.substring(0, separator)
        val value = rowId.substring(separator + 1)
        return if (prefix == GENRE || prefix == COLLECTION) prefix to value else null
    }
}
