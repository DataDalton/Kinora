package com.kinora.tv.core.model

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject

/** HDR formats the screen shows or the decoders decode, in the shape the session request sends. */
@Serializable
data class HdrSupport(val hdr10: Boolean = false, val hlg: Boolean = false, val dolbyVision: Boolean = false)

/**
 * What this TV plays, sent with every session request. The server reads the codec and
 * container names, the HDR flags, maxHeight and maxAudioChannels. details carries the full
 * probe, such as Dolby Vision profiles and passthrough encodings, for servers that read it.
 */
@Serializable
data class DeviceCapabilities(
    val videoCodecs: List<String> = emptyList(),
    val audioCodecs: List<String> = emptyList(),
    val containers: List<String> = emptyList(),
    val nativeHls: Boolean = false,
    val mse: Boolean = false,
    val hdr: HdrSupport = HdrSupport(),
    val hdrDecode: HdrSupport = HdrSupport(),
    val maxHeight: Int? = null,
    val maxAudioChannels: Int = 2,
    // Whether the player takes surround FLAC and FLAC the server converted in several runs, see FlacNumbering.
    val flacStreams: Boolean = false,
    val details: CapabilityDetails? = null,
)

/** One video decoder type with the highest profile and level it reports. */
@Serializable
data class VideoDecoderDetail(
    val codec: String,
    val hardware: Boolean,
    val maxWidth: Int? = null,
    val maxHeight: Int? = null,
    val profiles: List<Int> = emptyList(),
    val maxLevel: Int? = null,
)

/** The probe behind the capabilities, kept for the server's records and the playback info panel. */
@Serializable
data class CapabilityDetails(
    val decoders: List<VideoDecoderDetail> = emptyList(),
    val dolbyVisionProfiles: List<Int> = emptyList(),
    val displayHdrTypes: List<String> = emptyList(),
    val displayWidth: Int? = null,
    val displayHeight: Int? = null,
    val refreshRates: List<Float> = emptyList(),
    val passthrough: List<String> = emptyList(),
    val maxPcmChannels: Int? = null,
)

@Serializable
data class PlaybackMediaInfo(
    val mediaType: String,
    val mediaId: Long,
    val title: String = "",
    val subtitle: String? = null,
    val posterUrl: String? = null,
    val backdropUrl: String? = null,
    // The movie or series an extra belongs to, set only for media type extra.
    val owner: PlaybackOwner? = null,
)

@Serializable
data class PlaybackOwner(val type: String, val id: Long, val title: String = "")

/** One line of a track's lyrics. time is seconds from the start for timed lyrics, null for plain ones. */
@Serializable
data class LyricsLine(val time: Double? = null, val text: String = "")

/** The answer to GET /music/tracks/{trackId}/lyrics. lines is empty when the track has none. */
@Serializable
data class TrackLyrics(val source: String? = null, val synced: Boolean = false, val lines: List<LyricsLine> = emptyList())

/** One file of a movie or episode that has several. recorded marks the file the library records for the item. */
@Serializable
data class PlaybackVersion(
    val fileId: Long,
    // Such as 4K Dolby Vision · TrueHD 7.1 Atmos · Extended · 58.2 GB.
    val label: String = "",
    val resolution: String? = null,
    val hdr: String? = null,
    val audio: String? = null,
    val edition: String? = null,
    val sizeBytes: Long? = null,
    val recorded: Boolean = false,
)

/** The picture and edition of the version a profile picked, which later items match against. */
@Serializable
data class RememberedVersion(val resolution: String? = null, val hdr: String? = null, val edition: String? = null)

/**
 * The answer to POST /playback/versions. defaultFileId is the version a session from this device
 * plays when it names no file, rememberedFileId the one matching the profile's remembered choice.
 */
@Serializable
data class PlaybackVersions(
    val mediaType: String,
    val mediaId: Long,
    val versions: List<PlaybackVersion> = emptyList(),
    val defaultFileId: Long? = null,
    val rememberedFileId: Long? = null,
    val remembered: RememberedVersion? = null,
)

/** The answer to PUT /playback/versions/{mediaType}/{mediaId}/choice. */
@Serializable
data class VersionChoice(
    val mediaType: String,
    val mediaId: Long,
    val rememberedFileId: Long? = null,
    val remembered: RememberedVersion? = null,
)

/** The video stream of a session. frameRate is in frames per second, for frame step. */
@Serializable
data class PlaybackVideoInfo(
    val codec: String? = null,
    val width: Int? = null,
    val height: Int? = null,
    val hdrType: String? = null,
    val frameRate: Double? = null,
)

@Serializable
data class PlaybackAudioTrack(
    val index: Int,
    val language: String? = null,
    val title: String? = null,
    val codec: String? = null,
    val channels: Int? = null,
    val default: Boolean = false,
)

/**
 * One subtitle track. url and vttUrl are the WebVTT link of a text track, assUrl serves an ASS
 * track as it is and supUrl a PGS track as a .sup stream. A track with none of them is an image
 * format the server draws into the video.
 */
@Serializable
data class PlaybackSubtitleTrack(
    val index: Int,
    val language: String? = null,
    val title: String? = null,
    val codec: String? = null,
    val forced: Boolean = false,
    val hearingImpaired: Boolean = false,
    val default: Boolean = false,
    val external: Boolean = false,
    val format: String? = null,
    // The stable name the server stores the track's offset under, s:<index> or f:<sidecar file name>.
    val trackKey: String? = null,
    val url: String? = null,
    val vttUrl: String? = null,
    val assUrl: String? = null,
    val supUrl: String? = null,
    val offsetMs: Int = 0,
) {
    val textUrl: String? get() = url ?: vttUrl

    /** True when the player draws the track itself, with no new stream from the server. */
    val drawnByPlayer: Boolean get() = assUrl != null || supUrl != null || textUrl != null
}

/** The answer to PUT /subtitles/offset. offsetMs is the delay the server stored, which may differ from the one sent. */
@Serializable
data class SavedSubtitleOffset(val fileId: Long? = null, val track: Int, val trackKey: String? = null, val offsetMs: Int = 0)

/** The subtitle delay mesh members agree on for one track of this release, and how many of them use it. */
@Serializable
data class MeshSubtitleOffset(val offsetMs: Int, val members: Int = 1)

/** The mesh delays of a session's tracks by track key. */
@Serializable
data class MeshSubtitleOffsets(val tracks: Map<String, MeshSubtitleOffset> = emptyMap())

/** A font attached to the media file, which ASS subtitles name in their styles. url downloads it. */
@Serializable
data class PlaybackFont(val name: String? = null, val mimetype: String? = null, val url: String)

@Serializable
data class PlaybackChapter(val start: Double, val end: Double? = null, val title: String? = null)

/** A detected part of the file in seconds, intro, recap, credits or preview. */
@Serializable
data class PlaybackMarker(val kind: String, val start: Double, val end: Double)

/**
 * Seek preview sprite sheets. Each sheet holds columns by rows tiles in time order, one tile
 * every interval seconds.
 */
@Serializable
data class PlaybackThumbnails(
    val interval: Double,
    val columns: Int,
    val rows: Int,
    val tileWidth: Int,
    val tileHeight: Int,
    val sheets: List<String> = emptyList(),
)

@Serializable
data class PlaybackNextItem(val mediaType: String, val mediaId: Long, val title: String, val imageUrl: String? = null)

@Serializable
data class PlaybackRung(val name: String, val height: Int? = null, val bitrate: Long? = null)

@Serializable
data class PlaybackQualitySource(
    val width: Int? = null,
    val height: Int? = null,
    val bitrate: Long? = null,
    val hdrType: String? = null,
    val dolbyVisionProfile: Int? = null,
)

@Serializable
data class PlaybackQualityCap(
    val maxHeight: Int? = null,
    val maxBitrate: Long? = null,
    val source: String? = null,
    val reasons: List<String> = emptyList(),
)

@Serializable
data class PlaybackQuality(
    val source: PlaybackQualitySource = PlaybackQualitySource(),
    val cap: PlaybackQualityCap? = null,
    val remote: Boolean = false,
    val rungs: List<PlaybackRung> = emptyList(),
    val toneMap: Boolean = false,
    val toneMapMethod: String? = null,
    val dolbyVisionReshape: Boolean = false,
)

@Serializable
data class ShowSubtitleChoice(
    val enabled: Boolean,
    val language: String? = null,
    val forced: Boolean = false,
    val hearingImpaired: Boolean = false,
)

/** The profile's choices for the show or anime of an episode. */
@Serializable
data class ShowPreferences(
    val showType: String,
    val showId: Long,
    val autoplayNext: Boolean? = null,
    val profileAutoplayNext: Boolean = true,
    val effectiveAutoplayNext: Boolean = true,
    val audioLanguage: String? = null,
    val subtitle: ShowSubtitleChoice? = null,
    // The title's override of the audio and picture settings, null when it has none.
    val playerSettings: JsonObject? = null,
)

/** Fields left null keep their stored value on the server. */
@Serializable
data class ShowPreferencesUpdate(
    val autoplayNext: Boolean? = null,
    val audioLanguage: String? = null,
    val subtitle: ShowSubtitleChoice? = null,
)

/** The answer to POST /playback/sessions. */
@Serializable
data class PlaybackSession(
    val playSessionId: String,
    val fileId: Long? = null,
    val method: String = "direct",
    val reasons: List<String> = emptyList(),
    val streamType: String = STREAM_FILE,
    val streamUrl: String,
    val duration: Double = 0.0,
    val startPosition: Double = 0.0,
    val media: PlaybackMediaInfo,
    val video: PlaybackVideoInfo? = null,
    val audioTracks: List<PlaybackAudioTrack> = emptyList(),
    val subtitleTracks: List<PlaybackSubtitleTrack> = emptyList(),
    val chapters: List<PlaybackChapter> = emptyList(),
    val markers: List<PlaybackMarker> = emptyList(),
    val thumbnails: PlaybackThumbnails? = null,
    val selectedAudioIndex: Int? = null,
    val selectedSubtitleIndex: Int? = null,
    val next: PlaybackNextItem? = null,
    val quality: PlaybackQuality? = null,
    val autoplayNext: Boolean? = null,
    val showPreferences: ShowPreferences? = null,
    val fontsUrl: String? = null,
    val fonts: List<PlaybackFont> = emptyList(),
    val subtitleStyle: JsonObject? = null,
    // True for an audio-only session the web player opens in listen mode.
    val listen: Boolean = false,
    // The profile's ambient light and hide spoilers settings, for the player's own use.
    val ambientMode: Boolean = false,
    val spoilerFree: Boolean = false,
    // Every version of the item when it has two or more files.
    val versions: List<PlaybackVersion> = emptyList(),
    // The file of the next part when this file is one part of an episode split over several files.
    val nextPartFileId: Long? = null,
    // How much of a downloading release is there, set only on a play while downloading session.
    val partial: PartialReadiness? = null,
    // The profile's player settings merged with the title's override, and whether the title has one.
    val playerSettings: PlayerSettings? = null,
    val playerSettingsRemembered: Boolean = false,
    // The measured loudness of the selected audio stream, null until it is measured.
    val loudness: StreamLoudness? = null,
    // The profile's custom equalizer presets.
    val eqPresets: List<EqPreset> = emptyList(),
) {
    val isHls: Boolean get() = streamType == STREAM_HLS

    companion object {
        const val STREAM_FILE = "file"
        const val STREAM_HLS = "hls"
    }
}

/** The 200 answer of a progress report. stop ends playback with reason shown to the viewer. */
@Serializable
data class ProgressAnswer(val stop: Boolean = false, val reason: String? = null)

@Serializable
data class ProgressReport(val position: Double, val paused: Boolean, val ended: Boolean = false)

@Serializable
data class StopReport(val position: Double)

/** The source video as the server probed it, in the answer of GET /playback/sessions/{id}/stats. */
@Serializable
data class StatsSourceVideo(
    val codec: String? = null,
    val profile: String? = null,
    val width: Int? = null,
    val height: Int? = null,
    val fps: Double? = null,
    val pixFmt: String? = null,
    val hdrType: String? = null,
)

/** What the server sends. videoAction and audioAction are copy or convert, null before the stream starts. */
@Serializable
data class StatsOutput(
    val videoAction: String? = null,
    val videoCodec: String? = null,
    val height: Int? = null,
    val bitrate: Long? = null,
    val toneMap: Boolean = false,
    val burnSubtitle: Boolean = false,
    val audioAction: String? = null,
    val audioCodec: String? = null,
    val audioChannels: Int? = null,
    val audioBitrate: Long? = null,
)

/** Where the video conversion runs. location is gpu, cpu or remote. */
@Serializable
data class StatsEncoder(val location: String? = null, val hardware: String? = null, val worker: String? = null, val label: String? = null)

/** The server's side of the live stats overlay. container holds ffprobe's names, such as matroska,webm. */
@Serializable
data class PlaybackSessionStats(
    val playSessionId: String = "",
    val method: String = "direct",
    val streamType: String = PlaybackSession.STREAM_FILE,
    val container: String? = null,
    val sourceBitrate: Long? = null,
    val video: StatsSourceVideo? = null,
    val output: StatsOutput = StatsOutput(),
    val encoder: StatsEncoder? = null,
)

/** A trailer of an unwatched library title that cinema mode plays before a movie. trailerKey is a YouTube video id. */
@Serializable
data class CinemaTrailer(
    val mediaType: String,
    val id: Long,
    val title: String = "",
    val trailerKey: String,
    val backdropPath: String? = null,
    val posterPath: String? = null,
)

@Serializable
data class CinemaTrailers(val trailers: List<CinemaTrailer> = emptyList())

/** One subtitle an online provider lists. matchesRelease is true when it was made for this exact release of the file. */
@Serializable
data class SubtitleSearchResult(
    val id: String,
    val provider: String = "",
    val language: String? = null,
    val releaseName: String? = null,
    val hearingImpaired: Boolean = false,
    val forced: Boolean = false,
    val score: Double? = null,
    val matchesRelease: Boolean = false,
)

@Serializable
data class SubtitleSearchResults(val results: List<SubtitleSearchResult> = emptyList())

/**
 * A subtitle alignment as the server reports it. status is queued, running, done or failed.
 * progress may be a share or a percentage, and track holds the aligned track once it is done.
 */
@Serializable
data class SubtitleSyncAnswer(
    val taskId: String? = null,
    val status: String? = null,
    val progress: Double? = null,
    val track: PlaybackSubtitleTrack? = null,
    val error: String? = null,
    val detail: String? = null,
)

/** How much of a downloading release is on disk, and whether enough is there to start. */
@Serializable
data class PartialReadiness(
    val hash: String = "",
    val ready: Boolean = false,
    val complete: Boolean = false,
    val size: Long = 0,
    val presentBytes: Long = 0,
    val startBytes: Long = 0,
    val prefixBytes: Long = 0,
    val secondsUntilReady: Double? = null,
    val progress: Double = 0.0,
    val subtitleBytes: Long? = null,
)

/** The answer of GET /library-tie-ins/partial/sessions/{id}. imported turns true once the library file exists. */
@Serializable
data class PartialStatus(
    val imported: Boolean = false,
    val status: String? = null,
    val progress: Double? = null,
    val subtitleBytes: Long? = null,
)

/** One episode of a downloading release. mediaType is episode or anime_episode. */
@Serializable
data class ArrivingEpisode(
    val mediaType: String = MEDIA_EPISODE,
    val id: Long,
    val season: Int? = null,
    val episode: Int? = null,
    val title: String? = null,
    val hasFile: Boolean = false,
) {
    companion object {
        const val MEDIA_EPISODE = "episode"
    }
}

/**
 * A download of a monitored item still on its way. state is queued, waiting, downloading,
 * stalled, paused, importing, finishing or error, progress runs from 0 to 1.
 */
@Serializable
data class ArrivingEntry(
    val hash: String,
    val mediaType: String,
    val mediaId: Long,
    val title: String = "",
    val posterPath: String? = null,
    val episodes: List<ArrivingEpisode> = emptyList(),
    val progress: Double = 0.0,
    val state: String = "",
    val secondsLeft: Double? = null,
    val speed: Double = 0.0,
)

/** The answer of GET /library-tie-ins/arriving. playWhileDownloading is the account's setting. */
@Serializable
data class ArrivingList(val entries: List<ArrivingEntry> = emptyList(), val playWhileDownloading: Boolean = false)
