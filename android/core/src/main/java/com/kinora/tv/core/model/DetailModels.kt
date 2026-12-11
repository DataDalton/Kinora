package com.kinora.tv.core.model

import kotlinx.serialization.Serializable

/** The picture of one file, from GET /watch/media-info. Bit rates are bits a second. */
@Serializable
data class MediaInfoVideo(
    val codec: String? = null,
    val profile: String? = null,
    val width: Int? = null,
    val height: Int? = null,
    val resolution: String? = null,
    val hdr: String? = null,
    val dolbyVisionProfile: Int? = null,
    val bitDepth: Int? = null,
    val frameRate: Double? = null,
    val bitrate: Long? = null,
)

@Serializable
data class MediaInfoAudioTrack(
    val index: Int = 0,
    val language: String? = null,
    val title: String? = null,
    val codec: String? = null,
    val profile: String? = null,
    val channels: Int? = null,
    val channelLayout: String? = null,
    val bitrate: Long? = null,
    val default: Boolean = false,
)

@Serializable
data class MediaInfoSubtitleTrack(
    val index: Int = 0,
    val language: String? = null,
    val title: String? = null,
    val codec: String? = null,
    val forced: Boolean = false,
    val hearingImpaired: Boolean = false,
    val default: Boolean = false,
    val external: Boolean = false,
)

/** One version of a movie or episode. path is sent only to accounts that may manage the library. size is bytes, duration seconds. */
@Serializable
data class MediaInfoFile(
    val fileId: Long? = null,
    val fileName: String? = null,
    val path: String? = null,
    val container: String? = null,
    val size: Long? = null,
    val duration: Double? = null,
    val bitrate: Long? = null,
    val badges: List<String> = emptyList(),
    val video: MediaInfoVideo? = null,
    val audioTracks: List<MediaInfoAudioTrack> = emptyList(),
    val subtitleTracks: List<MediaInfoSubtitleTrack> = emptyList(),
)

/** GET /watch/media-info/{mediaType}/{id}, every version with the main one first. */
@Serializable
data class MediaInfo(val mediaType: String = "", val id: Long = 0, val files: List<MediaInfoFile> = emptyList())

/** GET /watch/item/{mediaType}/{id}/moments, the profile's bookmarks and the account's clips of a title. */
@Serializable
data class TitleMoments(val bookmarks: List<Bookmark> = emptyList(), val clips: List<Clip> = emptyList())

/** The answer of POST /media-analysis/{mediaType}/{id}. files counts the files queued. */
@Serializable
data class AnalysisStart(val queued: Boolean = false, val files: Int? = null)

@Serializable
data class StoredMarker(
    val kind: String = "",
    val start: Double = 0.0,
    val end: Double = 0.0,
    val confidence: Double? = null,
    val source: String? = null,
)

@Serializable
data class AnalysisThumbnails(val interval: Double = 0.0)

@Serializable
data class AnalysisState(
    val analyzedAt: String? = null,
    val error: String? = null,
    val stale: Boolean = false,
    val thumbnailsRequestedAt: String? = null,
    val thumbnailsError: String? = null,
)

@Serializable
data class AnalyzedFile(
    val fileId: Long = 0,
    val path: String = "",
    val markers: List<StoredMarker> = emptyList(),
    val thumbnails: AnalysisThumbnails? = null,
    val analysis: AnalysisState = AnalysisState(),
)

/** GET /media-analysis/{mediaType}/{id}, the intro, recap and credits markers found in each file. */
@Serializable
data class ItemAnalysis(val mediaType: String = "", val mediaId: Long = 0, val files: List<AnalyzedFile> = emptyList())

/** A soundtrack album of a movie or show, from GET /music/soundtracks/{mediaType}/{id}. */
@Serializable
data class SoundtrackAlbum(
    val id: Long,
    val title: String = "",
    val artistName: String? = null,
    val coverUrl: String? = null,
    val coverXlUrl: String? = null,
    val year: Int? = null,
)

@Serializable
data class SoundtrackAlbums(val albums: List<SoundtrackAlbum> = emptyList())

/** A movie or show an album is the soundtrack of, from GET /music/albums/{id}/soundtrack-for. */
@Serializable
data class SoundtrackTitle(
    val mediaType: String,
    val id: Long,
    val title: String = "",
    val year: Int? = null,
    val posterPath: String? = null,
)

@Serializable
data class SoundtrackTitles(val titles: List<SoundtrackTitle> = emptyList())

/** A title a manual collection holds, the body of POST /watch/collections/{id}/items. */
@Serializable
data class CollectionItemRef(val mediaType: String, val id: Long)

/** POST /watch/collections making a manual collection that holds the given titles. */
@Serializable
data class CollectionCreate(val name: String, val kind: String = "manual", val items: List<CollectionItemRef> = emptyList())

/** PUT /watch/catchup/{seriesType}/{seriesId}. A null date lets the server pick the premiere. */
@Serializable
data class CatchupSave(val targetDate: String? = null)

/** The profile's like, rating from 1 to 5, plays and last play of a track or album. */
@Serializable
data class ListeningState(
    val liked: Boolean = false,
    val rating: Int? = null,
    val playCount: Int = 0,
    val lastPlayedAt: String? = null,
)

/** GET /music/listening, the listening of the named tracks and albums keyed by id. */
@Serializable
data class ListeningMap(
    val tracks: Map<String, ListeningState> = emptyMap(),
    val albums: Map<String, ListeningState> = emptyMap(),
)

/** The answer of PUT /music/ratings/{mediaType}/{id}. */
@Serializable
data class RatingAnswer(val liked: Boolean = false, val rating: Int? = null)

/** POST /music/playlists making an empty private manual playlist. */
@Serializable
data class PlaylistCreate(val name: String, val kind: String = "manual", val visibility: String = "private")

/** POST /music/playlists/{id}/tracks adding every track of an album, the ones already there skipped. */
@Serializable
data class PlaylistAlbumAdd(val albumId: Long, val skipDuplicates: Boolean = true)

/** The songs added to a playlist and the ones skipped as already there. */
@Serializable
data class PlaylistAddAnswer(val added: Int = 0, val skipped: Int = 0)
