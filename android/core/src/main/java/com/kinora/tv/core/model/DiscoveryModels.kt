package com.kinora.tv.core.model

import kotlinx.serialization.Serializable

/** A mood of the picker, such as light with the label Light and fun. */
@Serializable
data class PickerMood(val key: String, val label: String = "")

/** GET /watch/picker/options. types lists only the libraries the account may view. */
@Serializable
data class PickerOptions(
    val types: List<String> = emptyList(),
    val genres: List<String> = emptyList(),
    val moods: List<PickerMood> = emptyList(),
    val keywords: List<String> = emptyList(),
)

/**
 * The filters of Pick something. Zero and null mean any. mediaType may name shows and anime
 * together as show,anime. collection keeps only titles of that collection. row names a quick
 * pick home row whose own filter applies instead of all the others.
 */
data class PickerFilters(
    val mediaType: String? = null,
    val maxMinutes: Int = 0,
    val genre: String? = null,
    val mood: String? = null,
    val minRating: Int = 0,
    val unseen: Boolean = false,
    val keywords: List<String> = emptyList(),
    val collection: Long? = null,
    val row: String? = null,
) {
    val isEmpty: Boolean get() = this == PickerFilters()
}

/** GET /watch/picker, a page of titles that fit the filters, in an order fixed for the day. */
@Serializable
data class PickerPage(val items: List<WatchCard> = emptyList(), val more: Boolean = false)

/** One spoken line of GET /watch/quotes. position is where playback starts, a moment before the line. */
@Serializable
data class QuoteResult(
    val card: WatchCard,
    val text: String = "",
    val before: String? = null,
    val after: String? = null,
    val language: String? = null,
    val startSeconds: Double = 0.0,
    val endSeconds: Double = 0.0,
    val position: Double = 0.0,
    val time: String = "",
)

/** GET /watch/quotes. exact is false when no line holds the words in the order typed. */
@Serializable
data class QuoteResults(val query: String = "", val exact: Boolean = true, val results: List<QuoteResult> = emptyList())

/** A title on Up Later. card is null for a title that is not in the library. */
@Serializable
data class LaterEntry(
    val id: Long,
    val mediaType: String,
    val mediaId: Long? = null,
    val externalId: Long? = null,
    val title: String = "",
    val year: Int? = null,
    val posterPath: String? = null,
    val addedAt: String? = null,
    val card: WatchCard? = null,
    val requestStatus: String? = null,
)

@Serializable
data class LaterList(val entries: List<LaterEntry> = emptyList())

/** GET /watch/later/state. */
@Serializable
data class LaterState(val listed: Boolean = false)

/** POST /watch/later. id is a library id, externalId a provider id for a title not in the library. */
@Serializable
data class LaterAdd(
    val mediaType: String,
    val id: Long? = null,
    val externalId: Long? = null,
    val title: String? = null,
    val year: Int? = null,
    val posterPath: String? = null,
)

@Serializable
data class CatchupPremiere(val date: String, val season: Int = 0, val episode: Int = 0)

@Serializable
data class CatchupEpisode(val mediaType: String, val id: Long, val code: String = "", val title: String? = null)

/** A plan to catch up on a series before a date, usually the premiere of its next season. */
@Serializable
data class CatchupPlan(
    val seriesType: String,
    val seriesId: Long,
    val title: String = "",
    val posterPath: String? = null,
    val backdropPath: String? = null,
    val premiere: CatchupPremiere? = null,
    val targetDate: String? = null,
    val daysLeft: Int? = null,
    val episodesLeft: Int = 0,
    val episodesAired: Int = 0,
    val missingFiles: Int = 0,
    val perDay: Int = 0,
    val dueToday: Int = 0,
    val watchedToday: Int = 0,
    val nextEpisodes: List<CatchupEpisode> = emptyList(),
    val done: Boolean = false,
    val planned: Boolean = false,
)

@Serializable
data class CatchupList(val plans: List<CatchupPlan> = emptyList())

/** A title of the year in review. episodes is set for series only. */
@Serializable
data class ReviewTitle(
    val mediaType: String,
    val id: Long,
    val title: String = "",
    val posterPath: String? = null,
    val hours: Double = 0.0,
    val episodes: Int? = null,
)

@Serializable
data class ReviewGenre(val name: String, val hours: Double = 0.0, val share: Double = 0.0)

@Serializable
data class ReviewSong(
    val id: Long,
    val title: String = "",
    val artist: String? = null,
    val albumId: Long? = null,
    val coverUrl: String? = null,
    val plays: Int = 0,
)

@Serializable
data class ReviewArtist(val name: String, val plays: Int = 0)

/** GET /watch/review, one profile's year. Months, hours and weekdays hold hours, Monday first. */
@Serializable
data class YearReview(
    val year: Int,
    val hoursWatched: Double = 0.0,
    val hoursListened: Double = 0.0,
    val moviesFinished: Int = 0,
    val episodesFinished: Int = 0,
    val songsPlayed: Int = 0,
    val topShows: List<ReviewTitle> = emptyList(),
    val topMovies: List<ReviewTitle> = emptyList(),
    val topGenres: List<ReviewGenre> = emptyList(),
    val topSongs: List<ReviewSong> = emptyList(),
    val topArtists: List<ReviewArtist> = emptyList(),
    val months: List<Double> = emptyList(),
    val busiestMonth: Int? = null,
    val hoursByHour: List<Double> = emptyList(),
    val hoursByWeekday: List<Double> = emptyList(),
    val empty: Boolean = false,
    val profileId: Long? = null,
    val profileName: String? = null,
    val shared: Boolean = false,
    val final: Boolean = false,
    val years: List<Int> = emptyList(),
)

@Serializable
data class ReviewShare(val shared: Boolean)

/** A saved moment. The recent list adds the title, show, episode code and picture. */
@Serializable
data class Bookmark(
    val id: Long,
    val mediaType: String,
    val mediaId: Long,
    val position: Double = 0.0,
    val note: String? = null,
    val createdAt: String? = null,
    val title: String? = null,
    val showTitle: String? = null,
    val episodeCode: String? = null,
    val imagePath: String? = null,
)

@Serializable
data class BookmarkList(val bookmarks: List<Bookmark> = emptyList(), val more: Boolean = false)

/** POST /playback/bookmarks. */
@Serializable
data class BookmarkCreate(val mediaType: String, val mediaId: Long, val position: Double, val note: String? = null)

@Serializable
data class ClipPerson(val id: Long, val username: String = "")

/** An open share link of a clip. path is relative to the server. */
@Serializable
data class ClipLink(val path: String, val expiresAt: String? = null)

/** A cut clip. status is queued, ready or failed, and progress runs from 0 to 1 while queued. */
@Serializable
data class Clip(
    val id: Long,
    val title: String? = null,
    val mediaType: String = "",
    val mediaId: Long = 0,
    val itemTitle: String? = null,
    val showTitle: String? = null,
    val episodeCode: String? = null,
    val imagePath: String? = null,
    val start: Double = 0.0,
    val duration: Double = 0.0,
    val status: String = "queued",
    val progress: Double = 0.0,
    val error: String? = null,
    val sizeBytes: Long? = null,
    val createdAt: String? = null,
    val owner: String? = null,
    val mine: Boolean = false,
    val fileUrl: String? = null,
    val sharedWith: List<ClipPerson> = emptyList(),
    val link: ClipLink? = null,
) {
    val queued: Boolean get() = status == "queued"
    val ready: Boolean get() = status == "ready"
    val failed: Boolean get() = status == "failed"
}

/** GET /playback/clips. */
@Serializable
data class ClipList(
    val mine: List<Clip> = emptyList(),
    val shared: List<Clip> = emptyList(),
    val maxSeconds: Int = 60,
    val canCreate: Boolean = false,
)

@Serializable
data class ClipPeople(val users: List<ClipPerson> = emptyList())

/** POST /playback/clips. */
@Serializable
data class ClipCreate(val mediaType: String, val mediaId: Long, val start: Double, val duration: Double, val fileId: Long? = null)

@Serializable
data class ClipLinkRequest(val hours: Int)

@Serializable
data class ClipShareRequest(val userId: Long)

/** One moment of POST /playback/frames. */
@Serializable
data class FrameMoment(val mediaType: String, val mediaId: Long, val at: Double)

@Serializable
data class FrameRequest(val items: List<FrameMoment>)

/** Stream links of the frames in request order, null where the item has no picture. */
@Serializable
data class FrameLinks(val frames: List<String?> = emptyList())

@Serializable
data class PersonInfo(
    val source: String = "tmdb",
    val id: Long,
    val name: String = "",
    val profilePath: String? = null,
    val biography: String? = null,
    val knownFor: String? = null,
    val birthday: String? = null,
)

/** A title of a person's filmography. libraryId is set when the title is in the library. */
@Serializable
data class FilmographyEntry(
    val mediaType: String,
    val externalId: Long,
    val title: String = "",
    val year: Int? = null,
    val posterPath: String? = null,
    val overview: String? = null,
    val role: String? = null,
    val libraryId: Long? = null,
    val requestStatus: String? = null,
    val requestable: Boolean = false,
)

/** GET /watch/people/{source}/{id}. providerReached is false when the filmography could not be read. */
@Serializable
data class PersonPage(
    val person: PersonInfo,
    val library: List<WatchCard> = emptyList(),
    val filmography: List<FilmographyEntry> = emptyList(),
    val providerReached: Boolean = true,
)

/** GET /watch/similar/{mediaType}/{id}. */
@Serializable
data class SimilarTitles(val items: List<WatchCard> = emptyList())

/** POST /playback/watched. */
@Serializable
data class WatchedMark(val mediaType: String, val mediaId: Long, val watched: Boolean)

/** POST /playback/watched/series. The whole series without a season or an episode, else that season or everything up to that episode. */
@Serializable
data class SeriesMark(
    val showType: String,
    val showId: Long,
    val watched: Boolean,
    val seasonNumber: Int? = null,
    val upToEpisodeId: Long? = null,
)
