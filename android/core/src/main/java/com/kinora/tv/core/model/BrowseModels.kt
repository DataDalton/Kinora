package com.kinora.tv.core.model

import kotlinx.serialization.Serializable

/** The library pages of GET /watch/browse/{section}. Shows include anime. */
object BrowseSections {
    const val MOVIES = "movies"
    const val SHOWS = "shows"
    const val ALBUMS = "albums"

    /** The mediaType of /watch/shuffle that covers the section. */
    fun shuffleTypes(section: String): String = when (section) {
        MOVIES -> MediaTypes.MOVIE
        SHOWS -> "${MediaTypes.SHOW},${MediaTypes.ANIME}"
        else -> "music"
    }

    /** Movies and shows are the video sections. */
    fun isVideo(section: String): Boolean = section == MOVIES || section == SHOWS
}

/** The orders a browse page can sort by, with the names the web Watch mode shows. */
enum class BrowseSort(val key: String, val label: String) {
    Added("added", "Recently added"),
    Title("title", "Title"),
    YearDesc("yearDesc", "Newest release"),
    Year("year", "Oldest release"),
    Rating("rating", "Highest rated"),
    ;

    companion object {
        /** Albums have no rating, so their pages leave that order out. */
        fun forSection(section: String): List<BrowseSort> =
            if (section == BrowseSections.ALBUMS) entries.filter { it != Rating } else entries

        fun fromKey(key: String?): BrowseSort = entries.firstOrNull { it.key == key } ?: Added
    }
}

enum class ArtistSort(val key: String, val label: String) {
    Name("name", "Name"),
    Added("added", "Recently added"),
    ;

    companion object {
        fun fromKey(key: String?): ArtistSort = entries.firstOrNull { it.key == key } ?: Name
    }
}

/** The keys of the browse filters, as the server's query parameters name them. */
object BrowseFilterKeys {
    const val WATCH = "watch"
    const val MIN_RATING = "minRating"
    const val RUNTIME = "runtime"
    const val MAX_AGE = "maxAge"
    const val STATUS = "status"
    const val KIND = "kind"
    const val PICTURE = "picture"
    const val DECADE = "decade"

    /** The filters each section offers, in the order the web filter bar shows them. A stored value of another filter is never sent. */
    fun forSection(section: String): List<String> = when (section) {
        BrowseSections.MOVIES -> listOf(WATCH, MIN_RATING, RUNTIME, MAX_AGE, PICTURE)
        BrowseSections.SHOWS -> listOf(WATCH, KIND, STATUS, MIN_RATING, MAX_AGE, PICTURE)
        else -> listOf(DECADE)
    }
}

/**
 * Filters of a browse page, the same as the web Watch mode. Empty genres and null values filter
 * nothing. watch is unwatched, inProgress or watched. minRating is the lowest rating on the 0 to
 * 10 scale. runtime is short, standard or long (movies). maxAge is the highest age an item may
 * be rated for. status is continuing or ended and kind is show or anime (shows). picture is 4k,
 * hdr or dv. decade filters music only.
 */
@Serializable
data class BrowseFilters(
    val genres: List<String> = emptyList(),
    val decade: Int? = null,
    val watch: String? = null,
    val minRating: Int? = null,
    val runtime: String? = null,
    val maxAge: Int? = null,
    val status: String? = null,
    val kind: String? = null,
    val picture: String? = null,
) {
    val isEmpty: Boolean get() = this == BrowseFilters()

    /** The filters the section offers that hold a value, with the others cleared. */
    fun activeFor(section: String): BrowseFilters {
        val offered = BrowseFilterKeys.forSection(section).toSet()
        fun <T> keep(key: String, value: T?): T? = if (key in offered) value else null
        return BrowseFilters(
            genres = genres,
            decade = keep(BrowseFilterKeys.DECADE, decade),
            watch = keep(BrowseFilterKeys.WATCH, watch),
            minRating = keep(BrowseFilterKeys.MIN_RATING, minRating),
            runtime = keep(BrowseFilterKeys.RUNTIME, runtime),
            maxAge = keep(BrowseFilterKeys.MAX_AGE, maxAge),
            status = keep(BrowseFilterKeys.STATUS, status),
            kind = keep(BrowseFilterKeys.KIND, kind),
            picture = keep(BrowseFilterKeys.PICTURE, picture),
        )
    }

    /** True when any filter the section offers holds a value, genres included. */
    fun isFilteringIn(section: String): Boolean = !activeFor(section).isEmpty

    /** The query parameters of the filters the section offers, leaving out those without a value. */
    fun queryFor(section: String): Map<String, String?> {
        val active = activeFor(section)
        return mapOf(
            BrowseFilterKeys.WATCH to active.watch,
            BrowseFilterKeys.MIN_RATING to active.minRating?.toString(),
            BrowseFilterKeys.RUNTIME to active.runtime,
            BrowseFilterKeys.MAX_AGE to active.maxAge?.toString(),
            BrowseFilterKeys.STATUS to active.status,
            BrowseFilterKeys.KIND to active.kind,
            BrowseFilterKeys.PICTURE to active.picture,
            BrowseFilterKeys.DECADE to active.decade?.toString(),
        )
    }
}

/** The sort and filters a profile last used on one browse page, kept on this TV. */
@Serializable
data class BrowseSettings(val sort: String = BrowseSort.Added.key, val filters: BrowseFilters = BrowseFilters())

/** One page of a section. total and artistName come only with the first page. */
@Serializable
data class BrowsePage(
    val items: List<WatchCard> = emptyList(),
    val more: Boolean = false,
    val total: Int? = null,
    val artistName: String? = null,
)

@Serializable
data class BrowseGenre(val name: String, val count: Int = 0)

/** An age a section's items are rated for, with the certification most of them carry, such as PG-13. */
@Serializable
data class BrowseAgeRating(val age: Int, val label: String? = null, val count: Int = 0)

/** The genres, decades and age ratings of a section, for its filters. */
@Serializable
data class BrowseOptions(
    val genres: List<BrowseGenre> = emptyList(),
    val decades: List<Int> = emptyList(),
    val ageRatings: List<BrowseAgeRating> = emptyList(),
)

/**
 * GET /watch/browse/{section}/summary, the counts and images of a section's banner. Movies and
 * shows fill total, unwatched, inProgress, uhd, hdr and continuing, shows add shows and anime, and
 * music fills albums, artists and tracks. images are TMDB backdrop paths or AniList banner URLs,
 * or album cover URLs for music.
 */
@Serializable
data class BrowseSummary(val stats: Map<String, Int> = emptyMap(), val images: List<String> = emptyList())

@Serializable
data class BrowseArtist(val id: Long, val name: String = "", val imageUrl: String? = null, val albumCount: Int = 0)

@Serializable
data class ArtistPage(val items: List<BrowseArtist> = emptyList(), val more: Boolean = false, val total: Int? = null)
