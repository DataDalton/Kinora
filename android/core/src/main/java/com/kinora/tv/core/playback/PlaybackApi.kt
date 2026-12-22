package com.kinora.tv.core.playback

import com.kinora.tv.core.api.ApiTransport
import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.model.ArrivingList
import com.kinora.tv.core.model.AudioSettings
import com.kinora.tv.core.model.CinemaTrailer
import com.kinora.tv.core.model.CinemaTrailers
import com.kinora.tv.core.model.DeviceCapabilities
import com.kinora.tv.core.model.MeshSubtitleOffsets
import com.kinora.tv.core.model.PartialReadiness
import com.kinora.tv.core.model.PartialStatus
import com.kinora.tv.core.model.PlaybackSession
import com.kinora.tv.core.model.PlaybackSessionStats
import com.kinora.tv.core.model.PlaybackSubtitleTrack
import com.kinora.tv.core.model.PlaybackVersions
import com.kinora.tv.core.model.ProgressAnswer
import com.kinora.tv.core.model.ProgressReport
import com.kinora.tv.core.model.SavedSubtitleOffset
import com.kinora.tv.core.model.Screenshot
import com.kinora.tv.core.model.ShowPreferences
import com.kinora.tv.core.model.ShowPreferencesUpdate
import com.kinora.tv.core.model.StopReport
import com.kinora.tv.core.model.SubtitleSearchResult
import com.kinora.tv.core.model.SubtitleSearchResults
import com.kinora.tv.core.model.SubtitleSyncAnswer
import com.kinora.tv.core.model.VersionChoice
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.Request

/**
 * The stream choices sent with a session request. subtitleChosen marks subtitleIndex as sent,
 * so null turns subtitles off. Without it the server picks the subtitle from the profile.
 */
data class StreamChoice(
    val audioIndex: Int? = null,
    val subtitleIndex: Int? = null,
    val subtitleChosen: Boolean = false,
    val maxHeight: Int? = null,
    val hdrMode: String? = null,
    // True for listen mode, a session with the sound only. Null keeps the current choice.
    val audioOnly: Boolean? = null,
) {
    fun merge(changes: StreamChoice): StreamChoice = StreamChoice(
        audioIndex = changes.audioIndex ?: audioIndex,
        subtitleIndex = if (changes.subtitleChosen) changes.subtitleIndex else subtitleIndex,
        subtitleChosen = subtitleChosen || changes.subtitleChosen,
        maxHeight = changes.maxHeight ?: maxHeight,
        hdrMode = changes.hdrMode ?: hdrMode,
        audioOnly = changes.audioOnly ?: audioOnly,
    )
}

/** What a session plays. startPosition in seconds, null resumes from the saved progress. */
data class SessionRequest(
    val mediaType: String,
    val mediaId: Long,
    val fileId: Long? = null,
    val startPosition: Double? = null,
    val choice: StreamChoice = StreamChoice(),
    val capabilities: DeviceCapabilities,
    // True stores fileId as the profile's version choice for later items.
    val rememberVersion: Boolean = false,
    // Audio settings the server applies while it converts the sound to Dolby Digital 5.1, for Keep surround over ARC.
    val serverAudio: AudioSettings? = null,
) {
    /** The request body. Optional fields are left out unless set, and a chosen subtitle of null is sent as null. */
    fun toJson(): JsonObject = buildJsonObject {
        put("mediaType", mediaType)
        put("mediaId", mediaId)
        fileId?.let { put("fileId", it) }
        startPosition?.let { put("startPosition", it.coerceAtLeast(0.0)) }
        choice.audioIndex?.let { put("audioStreamIndex", it) }
        if (choice.subtitleChosen) {
            put("subtitleStreamIndex", choice.subtitleIndex)
        }
        choice.maxHeight?.let { put("maxHeight", it) }
        choice.hdrMode?.let { put("hdrMode", it) }
        if (choice.audioOnly == true) put("audioOnly", true)
        if (rememberVersion && fileId != null) put("rememberVersion", true)
        serverAudio?.let { put("serverAudio", KinoraJson.encodeToJsonElement(AudioSettings.serializer(), it)) }
        put("capabilities", KinoraJson.encodeToJsonElement(DeviceCapabilities.serializer(), capabilities))
    }
}

/**
 * The body of PUT /subtitles/offset, the same fields the web player sends. track is the
 * track's index as the session lists it, playSessionId names the live session the track
 * belongs to.
 */
@Serializable
data class SubtitleOffsetRequest(
    val mediaType: String,
    val mediaId: Long,
    val track: Int,
    val offsetMs: Int,
    val fileId: Long? = null,
    val playSessionId: String? = null,
)

/** The playback routes under /api/v1/playback that the player calls. */
class PlaybackApi(private val transport: ApiTransport) {
    suspend fun createSession(request: SessionRequest): PlaybackSession {
        val url = transport.url("playback", "sessions")
        val body = transport.jsonBody(JsonObject.serializer(), request.toJson())
        return transport.decode(transport.execute(Request.Builder().url(url).post(body).build()), PlaybackSession.serializer())
    }

    /**
     * A session on the file of a release that is still downloading, in the shape of a normal
     * session with partial set. Throws ApiException 409 while not enough of the file arrived.
     */
    suspend fun createPartialSession(request: SessionRequest): PlaybackSession {
        val url = transport.url("library-tie-ins", "partial", "sessions")
        val body = transport.jsonBody(JsonObject.serializer(), request.toJson())
        return transport.decode(transport.execute(Request.Builder().url(url).post(body).build()), PlaybackSession.serializer())
    }

    /** Asks the download client for the start of the file first, and reports whether enough is there to play. */
    suspend fun preparePartial(mediaType: String, mediaId: Long): PartialReadiness {
        val url = transport.url("library-tie-ins", "partial", "prepare")
        val json = buildJsonObject {
            put("mediaType", mediaType)
            put("mediaId", mediaId)
        }
        val body = transport.jsonBody(JsonObject.serializer(), json)
        return transport.decode(transport.execute(Request.Builder().url(url).post(body).build()), PartialReadiness.serializer())
    }

    suspend fun partialStatus(playSessionId: String): PartialStatus =
        transport.get(transport.url("library-tie-ins", "partial", "sessions", playSessionId), PartialStatus.serializer())

    /** Downloads of monitored items still on their way, all of them or those of one movie, show or anime. */
    suspend fun arriving(mediaType: String? = null, mediaId: Long? = null): ArrivingList = transport.get(
        transport.url(
            "library-tie-ins",
            "arriving",
            query = mapOf("mediaType" to mediaType, "mediaId" to mediaId?.toString()),
        ),
        ArrivingList.serializer(),
    )

    /** The server's live figures of a session, for the stats overlay. */
    suspend fun sessionStats(playSessionId: String): PlaybackSessionStats =
        transport.get(transport.url("playback", "sessions", playSessionId, "stats"), PlaybackSessionStats.serializer())

    /** The trailers cinema mode plays before the movie, empty when the profile has it off. */
    suspend fun cinemaTrailers(movieId: Long): List<CinemaTrailer> =
        transport.get(transport.url("playback", "cinema", movieId.toString()), CinemaTrailers.serializer()).trailers

    /** Subtitles the online providers list for the item's file in one language, best match first. */
    suspend fun searchSubtitles(mediaType: String, mediaId: Long, language: String): List<SubtitleSearchResult> = transport.get(
        transport.url(
            "subtitles",
            "search",
            query = mapOf("mediaType" to mediaType, "mediaId" to mediaId.toString(), "language" to language),
        ),
        SubtitleSearchResults.serializer(),
    ).results

    /** Saves a search result next to the file. The live session gains the track, which the answer holds. */
    suspend fun downloadSubtitle(mediaType: String, mediaId: Long, resultId: String, playSessionId: String?): PlaybackSubtitleTrack {
        val url = transport.url("subtitles", "download")
        val json = buildJsonObject {
            put("mediaType", mediaType)
            put("mediaId", mediaId)
            put("resultId", resultId)
            playSessionId?.let { put("playSessionId", it) }
        }
        val body = transport.jsonBody(JsonObject.serializer(), json)
        return transport.decode(transport.execute(Request.Builder().url(url).post(body).build()), PlaybackSubtitleTrack.serializer())
    }

    /** Queues an alignment of a text track to the audio. [subtitleSyncStatus] follows it. */
    suspend fun startSubtitleSync(target: OffsetTarget, track: Int): SubtitleSyncAnswer {
        val url = transport.url("subtitles", "sync")
        val json = buildJsonObject {
            put("mediaType", target.mediaType)
            put("mediaId", target.mediaId)
            target.fileId?.let { put("fileId", it) }
            target.playSessionId?.let { put("playSessionId", it) }
            put("track", track)
        }
        val body = transport.jsonBody(JsonObject.serializer(), json)
        return transport.decode(transport.execute(Request.Builder().url(url).post(body).build()), SubtitleSyncAnswer.serializer())
    }

    suspend fun subtitleSyncStatus(taskId: String): SubtitleSyncAnswer =
        transport.get(transport.url("subtitles", "sync", taskId), SubtitleSyncAnswer.serializer())

    /**
     * The versions of a movie or episode, with the one a session from this device plays when it names
     * no file. mediaType is movie, episode or anime_episode.
     */
    suspend fun versions(mediaType: String, mediaId: Long, capabilities: DeviceCapabilities, hdrMode: String? = null): PlaybackVersions {
        val url = transport.url("playback", "versions")
        val json = buildJsonObject {
            put("mediaType", mediaType)
            put("mediaId", mediaId)
            hdrMode?.let { put("hdrMode", it) }
            put("capabilities", KinoraJson.encodeToJsonElement(DeviceCapabilities.serializer(), capabilities))
        }
        val body = transport.jsonBody(JsonObject.serializer(), json)
        return transport.decode(transport.execute(Request.Builder().url(url).post(body).build()), PlaybackVersions.serializer())
    }

    /** Remembers fileId as the profile's version for items like this one. Null forgets the choice. */
    suspend fun saveVersionChoice(mediaType: String, mediaId: Long, fileId: Long?): VersionChoice {
        val url = transport.url("playback", "versions", mediaType, mediaId.toString(), "choice")
        val body = transport.jsonBody(JsonObject.serializer(), buildJsonObject { put("fileId", fileId?.let(::JsonPrimitive) ?: JsonNull) })
        return transport.decode(transport.execute(Request.Builder().url(url).put(body).build()), VersionChoice.serializer())
    }

    /** Sends one progress report. Returns the server's stop answer, or null to keep playing. */
    suspend fun reportProgress(playSessionId: String, report: ProgressReport): ProgressAnswer? {
        val url = transport.url("playback", "sessions", playSessionId, "progress")
        val body = transport.jsonBody(ProgressReport.serializer(), report)
        val text = transport.execute(Request.Builder().url(url).post(body).build())
        if (text.isBlank()) return null
        val answer = transport.decode(text, ProgressAnswer.serializer())
        return answer.takeIf { it.stop }
    }

    suspend fun stopSession(playSessionId: String, position: Double) {
        val url = transport.url("playback", "sessions", playSessionId, "stop")
        val body = transport.jsonBody(StopReport.serializer(), StopReport(position.coerceAtLeast(0.0)))
        transport.send(Request.Builder().url(url).post(body).build())
    }

    /** Sends one playback problem of a session's file, see [FileHealthReporter]. */
    suspend fun reportProblem(report: HealthReport) {
        val url = transport.url("library-tie-ins", "health", "reports")
        val body = transport.jsonBody(HealthReport.serializer(), report)
        transport.send(Request.Builder().url(url).post(body).build())
    }

    /** Stores the named choices for the show or anime. kind is show, anime, episode or anime_episode. */
    suspend fun saveShowPreferences(kind: String, id: Long, update: ShowPreferencesUpdate): ShowPreferences {
        val url = transport.url("playback", "show-preferences", kind, id.toString())
        val body = transport.jsonBody(ShowPreferencesUpdate.serializer(), update)
        return transport.decode(transport.execute(Request.Builder().url(url).put(body).build()), ShowPreferences.serializer())
    }

    /**
     * Saves the frame at position of the session's original file to the account's screenshots.
     * subtitles burns in the subtitle stream subtitleIndex, the one the player shows.
     */
    suspend fun screenshot(playSessionId: String, position: Double, subtitles: Boolean, subtitleIndex: Int? = null): Screenshot {
        val url = transport.url("playback", "sessions", playSessionId, "screenshot")
        val json = buildJsonObject {
            put("position", position.coerceAtLeast(0.0))
            put("subtitles", subtitles)
            if (subtitles && subtitleIndex != null) put("subtitleIndex", subtitleIndex)
        }
        val body = transport.jsonBody(JsonObject.serializer(), json)
        return transport.decode(transport.execute(Request.Builder().url(url).post(body).build()), Screenshot.serializer())
    }

    /** The subtitle delays mesh members agree on for the tracks of the file a session plays. */
    suspend fun meshSubtitleOffsets(playSessionId: String): MeshSubtitleOffsets = transport.get(
        transport.url("library-tie-ins", "subtitle-offsets", query = mapOf("playSessionId" to playSessionId)),
        MeshSubtitleOffsets.serializer(),
    )

    /** Stores the profile's subtitle delay for one track of the file. The answer holds the delay the server kept. */
    suspend fun saveSubtitleOffset(request: SubtitleOffsetRequest): SavedSubtitleOffset {
        val url = transport.url("subtitles", "offset")
        val body = transport.jsonBody(SubtitleOffsetRequest.serializer(), request)
        return transport.decode(transport.execute(Request.Builder().url(url).put(body).build()), SavedSubtitleOffset.serializer())
    }
}
