package com.kinora.tv.player

import android.app.Application
import android.os.SystemClock
import androidx.annotation.OptIn
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.Format
import androidx.media3.common.MediaItem
import androidx.media3.common.MimeTypes
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.Timeline
import androidx.media3.common.TrackSelectionOverride
import androidx.media3.common.Tracks
import androidx.media3.common.VideoSize
import androidx.media3.common.util.UnstableApi
import androidx.media3.common.util.Util
import androidx.media3.datasource.okhttp.OkHttpDataSource
import androidx.media3.exoplayer.DecoderReuseEvaluation
import androidx.media3.exoplayer.DefaultRenderersFactory
import androidx.media3.exoplayer.ExoPlaybackException
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.SeekParameters
import androidx.media3.exoplayer.analytics.AnalyticsListener
import androidx.media3.exoplayer.audio.AudioSink
import androidx.media3.exoplayer.audio.DefaultAudioSink
import androidx.media3.exoplayer.mediacodec.MediaCodecAdapter
import com.kinora.tv.core.api.ApiException
import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.model.AudioSettings
import com.kinora.tv.core.model.Bookmark
import com.kinora.tv.core.model.BookmarkCreate
import com.kinora.tv.core.model.CinemaTrailer
import com.kinora.tv.core.model.ClipCreate
import com.kinora.tv.core.model.EqPreset
import com.kinora.tv.core.model.EqPresetEdits
import com.kinora.tv.core.model.EqPresets
import com.kinora.tv.core.model.EqSettings
import com.kinora.tv.core.model.Leveling
import com.kinora.tv.core.model.MediaTypes
import com.kinora.tv.core.model.MeshSubtitleOffset
import com.kinora.tv.core.model.MusicSettings
import com.kinora.tv.core.model.PartyMember
import com.kinora.tv.core.model.PartyReaction
import com.kinora.tv.core.model.PartySnapshot
import com.kinora.tv.core.model.PlaybackNextItem
import com.kinora.tv.core.model.PlaybackSession
import com.kinora.tv.core.model.PlaybackSubtitleTrack
import com.kinora.tv.core.model.PictureSettings
import com.kinora.tv.core.model.PlayerSettings
import com.kinora.tv.core.model.StreamLoudness
import com.kinora.tv.core.model.ProgressReport
import com.kinora.tv.core.model.RemoteNextItem
import com.kinora.tv.core.model.RemoteSkip
import com.kinora.tv.core.model.RemoteState
import com.kinora.tv.core.model.RemoteTrack
import com.kinora.tv.core.model.RemoteUpNext
import com.kinora.tv.core.model.ShowPreferencesUpdate
import com.kinora.tv.core.model.ShowSubtitleChoice
import com.kinora.tv.core.model.StoredReaction
import com.kinora.tv.core.model.SubtitleSearchResult
import com.kinora.tv.core.model.TrackLyrics
import com.kinora.tv.core.model.ViewerProfile
import com.kinora.tv.core.music.GainPlan
import com.kinora.tv.core.music.MusicPreferences
import com.kinora.tv.core.playback.AudioFallback
import com.kinora.tv.core.playback.AudioOutputInfo
import com.kinora.tv.core.party.PartyPlayer
import com.kinora.tv.core.party.PartyRoom
import com.kinora.tv.core.party.PartyRoomView
import com.kinora.tv.core.playback.EpisodeFlow
import com.kinora.tv.core.playback.EpisodeFlowPrefs
import com.kinora.tv.core.playback.EpisodeFlowState
import com.kinora.tv.core.playback.FileHealthReporter
import com.kinora.tv.core.playback.FlowAction
import com.kinora.tv.core.playback.FrameStep
import com.kinora.tv.core.playback.MusicOrder
import com.kinora.tv.core.playback.PlaybackSpeeds
import com.kinora.tv.core.playback.OffsetTarget
import com.kinora.tv.core.playback.ProgressReporter
import com.kinora.tv.core.playback.ReportedMedia
import com.kinora.tv.core.playback.SessionRequest
import com.kinora.tv.core.playback.SleepState
import com.kinora.tv.core.playback.SleepTimer
import com.kinora.tv.core.playback.StreamChoice
import com.kinora.tv.core.playback.StreamReconnect
import com.kinora.tv.core.playback.SubtitleDelays
import com.kinora.tv.core.playback.SubtitleOffsets
import com.kinora.tv.core.playback.SubtitlePick
import com.kinora.tv.core.playback.SubtitlePicks
import com.kinora.tv.core.playback.TrackLabels
import com.kinora.tv.core.playback.formatTimecode
import com.kinora.tv.core.remote.PresenceSource
import com.kinora.tv.core.remote.RemotePlayerControls
import com.kinora.tv.core.remote.asPresenceTransport
import com.kinora.tv.core.remote.dispatchRemoteCommand
import com.kinora.tv.player.audio.DecodeSwitchSink
import com.kinora.tv.player.audio.FlacDecoding
import com.kinora.tv.player.audio.SoundAudioProcessor
import com.kinora.tv.player.audio.SoundConfig
import com.kinora.tv.ui.describeError
import com.kinora.tv.ui.parties.PartiesViewModel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import java.io.IOException
import kotlin.random.Random

/** One variant of an adaptive stream as the quality menu lists it. trackIndex is its place in the video group. */
data class VideoVariant(val trackIndex: Int, val height: Int?, val bitrate: Int?)

/** The brief notice in the middle of the picture after a volume, speed or frame step. Skips, play and pause show on the control bar. */
data class Feedback(val kind: Kind, val label: String, val detail: String? = null) {
    enum class Kind { REWIND, FORWARD, VOLUME, MUTE, SPEED, CAPTIONS, BOOKMARK, SCREENSHOT }
}

/**
 * The playback times in seconds, which change on every tick. They live apart from [PlayerUiState],
 * so a tick reaches only what shows a time and never the whole player screen.
 */
data class PlaybackTime(
    val position: Double = 0.0,
    val duration: Double = 0.0,
    val buffered: Double = 0.0,
    /** The seconds until the sleep timer pauses, null while none counts. */
    val sleepSecondsLeft: Double? = null,
)

data class PlayerUiState(
    val loading: Boolean = true,
    /** The stream dropped and is being opened again. */
    val reconnecting: Boolean = false,
    val error: String? = null,
    val session: PlaybackSession? = null,
    val playing: Boolean = false,
    val paused: Boolean = true,
    val buffering: Boolean = false,
    val ended: Boolean = false,
    val choice: StreamChoice = StreamChoice(),
    val textSubtitleIndex: Int? = null,
    val subtitle: LoadedSubtitle? = null,
    val subtitleLoading: Boolean = false,
    val subtitleOffsetMs: Int = 0,
    val subtitleOffsetError: String? = null,
    /** The delays mesh members use for this release, by track key. */
    val meshOffsets: Map<String, MeshSubtitleOffset> = emptyMap(),
    val variants: List<VideoVariant> = emptyList(),
    val pinnedVariant: Int? = null,
    val playingHeight: Int? = null,
    val nextItem: PlaybackNextItem? = null,
    val showAutoplay: Boolean? = null,
    val flow: EpisodeFlowState = EpisodeFlowState(),
    val volume: Double = 1.0,
    val muted: Boolean = false,
    val feedback: Feedback? = null,
    /** Where the last skip landed, for a moment after it, so the seek bar shows its thumbnail. */
    val seekPreview: Double? = null,
    val exit: Boolean = false,
    val party: PartyRoomView? = null,
    /** The second text subtitle along the top, for language learners, and its loaded cues. */
    val secondSubtitleIndex: Int? = null,
    val secondSubtitle: LoadedSubtitle.Cues? = null,
    /** The sleep timer, and whether it just paused playback. */
    val sleepTimer: SleepTimer? = null,
    val sleepNotice: Boolean = false,
    /** The playback speed, 1 for normal, and whether the item starts over when it ends. */
    val speed: Float = 1f,
    val loop: Boolean = false,
    /** The item's bookmarks once the bookmarks page asked for them, null before. */
    val bookmarks: List<Bookmark>? = null,
    /** The lyrics of the track named by lyricsTrackId, once the lyrics page asked for them. */
    val lyrics: TrackLyrics? = null,
    val lyricsTrackId: Long? = null,
    /** The longest clip the account may cut, 0 when it may not cut clips, null until asked. */
    val clipMaxSeconds: Int? = null,
    val clipEndsHere: Boolean = true,
    val clipStatus: String? = null,
    /** The subtitle style chosen in the player, which replaces the session's until the next session. */
    val subtitleStyle: JsonObject? = null,
    /** The stats overlay over the picture and the figures it shows. */
    val statsOpen: Boolean = false,
    val stats: StatsView = StatsView(),
    /** The online subtitle search, null until it is opened, and the alignment to the audio. */
    val subtitleSearch: SubtitleSearchState? = null,
    val subtitleSync: SubtitleSyncState = SubtitleSyncState(),
    /** Cinema mode trailers playing before the movie and the one playing, null when none play. */
    val cinema: List<CinemaTrailer>? = null,
    val cinemaIndex: Int = 0,
    /** The watch party's queue, people and host pages. */
    val partyPanel: PartyPanelState = PartyPanelState(),
    /** Reactions kept from earlier parties of this item, and whether they float over the picture. */
    val storedReactions: List<StoredReaction> = emptyList(),
    val reactionReplay: Boolean = false,
    /** Whether this account may host a watch party of the item, and the start dialog's choices. */
    val canHost: Boolean = false,
    val partyStart: PartyStartState = PartyStartState(),
    /** The audio, picture and music settings in use, and whether the title keeps its own. */
    val playerSettings: PlayerSettings = PlayerSettings(),
    val settingsRemembered: Boolean = false,
    /** The profile's custom equalizer presets. */
    val eqPresets: List<EqPreset> = emptyList(),
    /** Where the sound goes, and an audio change waiting for the viewer to accept what it costs. */
    val audioOutput: AudioOutputView = AudioOutputView(),
    val pendingAudio: PendingAudio? = null,
    /** What the last screenshot did, shown on the screenshot rows. */
    val screenshotStatus: String? = null,
    /** The answer to the last change of the custom equalizer presets, such as why a save failed. */
    val eqStatus: String? = null,
    /** The width over the height of the video as drawn, 0 before the first frame. */
    val videoAspect: Float = 0f,
) {
    /** A song, which plays on into the next track of the queue without a gap. */
    val isMusic: Boolean get() = session?.media?.mediaType == MediaTypes.TRACK

    /** The TV may sleep while playback is paused or over, or shows an error. A stream on its way keeps it awake. */
    val keepsScreenOn: Boolean
        get() = when {
            error != null || ended -> false
            playing || cinema != null -> true
            session == null -> loading
            else -> !paused
        }

    val upNextImage: String? get() = nextItem?.imageUrl ?: session?.media?.backdropUrl ?: session?.media?.posterUrl

    /** A movie or an episode, which can hold bookmarks and clips and play in listen mode. */
    val isVideo: Boolean get() = session?.media?.mediaType.let { it != null && it != MediaTypes.TRACK }

    /** The subtitle style in use, the player's choice over the profile's, with the defaults filled in. */
    val effectiveSubtitleStyle: Map<String, String>
        get() {
            val chosen = (subtitleStyle ?: session?.subtitleStyle).orEmpty()
                .mapNotNull { (key, value) -> (value as? JsonPrimitive)?.contentOrNull?.let { key to it } }
            return SubtitleStyles.DEFAULT + chosen
        }

    /** The subtitle the server draws into the video, if any. */
    val burnedSubtitle: PlaybackSubtitleTrack?
        get() = session?.subtitleTracks?.firstOrNull { it.index == session.selectedSubtitleIndex && !it.drawnByPlayer }
}

/**
 * The player. Opens play sessions with the TV's capabilities, plays them in ExoPlayer, reports
 * progress, drives the skip buttons and the next episode card, and answers remote commands.
 * Audio, burned-in subtitle, quality and HDR changes open a new session at the current
 * position the way the web player does.
 *
 * Songs play with the profile's ReplayGain through [GainAudioProcessor], and the next song of
 * the queue joins ExoPlayer's playlist shortly before the current one ends, so albums play
 * without gaps. Each song still has its own play session and progress reports.
 *
 * With a partyId the player joins that watch party. The party decides the item and the
 * position, a [PartyRoom] keeps this player in step with the host, and the viewer's own play,
 * pause and seek go to the party. The host's quality is the party's, and everyone else plays at
 * most that, see [PartyQuality].
 */
@OptIn(UnstableApi::class)
class PlayerViewModel(
    private val app: Application,
    private val services: PlayerServices,
    private val playQueue: PlayQueue,
    private val profile: () -> ViewerProfile?,
    initial: PlayerRequest,
) : ViewModel(), PlayerMenuActions {
    private val state = MutableStateFlow(PlayerUiState())
    val uiState: StateFlow<PlayerUiState> = state.asStateFlow()
    private val time = MutableStateFlow(PlaybackTime())
    val playbackTime: StateFlow<PlaybackTime> = time.asStateFlow()

    // Stream, subtitle and font links carry their own short-lived token, so they go without the access token.
    private val dataSources = OkHttpDataSource.Factory(services.client.httpClient)
    private val subtitleLoader = SubtitleLoader(services.client.httpClient)
    private var subtitleJob: Job? = null
    private var secondJob: Job? = null

    /** The share of the volume the sleep timer lets through, 1 until it fades. */
    private var sleepFactor = 1.0

    /** The file the loaded subtitle belongs to, as media type, id and file id. */
    private var loadedFileKey: String? = null
    private val delays = SubtitleDelays(services.playback::saveSubtitleOffset, viewModelScope) { syncSubtitleOffset() }
    private val gainProcessor = GainAudioProcessor()
    private val soundProcessor = SoundAudioProcessor()

    /** The sink that turns passthrough off while the audio settings need decoded sound, set as the player is built. */
    private var decodeSink: DecodeSwitchSink? = null

    /** The audio route read with the last session request, and the audio codecs this TV decodes. */
    private var audioRoute: AudioOutputInfo? = null
    private var audioDecoders: Set<String> = emptySet()

    /** True while the playing track goes to the TV or receiver untouched. */
    private var passthroughActive = false

    /** The audio settings the server applies to the current session for Keep surround over ARC, null when it applies none. */
    private var sessionServerAudio: AudioSettings? = null
    private var serverAudioJob: Job? = null

    /** The loudness of each session's audio stream by play session id, for leveling. */
    private val loudness = mutableMapOf<String, StreamLoudness?>()

    /** The item whose settings the state holds, so a new session of the same item keeps the viewer's changes. */
    private var settingsKey: String? = null
    private var musicLoaded = false
    private var effectsOn = false
    private val saver = PlayerSettingsSaver(services.reportScope, services.client.api)

    /** The song queue and the songs heard in this pass of a shuffle. */
    private var musicQueueIds: List<Long> = emptyList()
    private var musicPlayed: Set<Long> = emptySet()

    /** The end of the last song while the next fades in, and the share of the volume the next song has reached. */
    private var tail: CrossfadeTail? = null
    private var fadeInJob: Job? = null
    private var crossfadeFactor = 1.0

    /** ReplayGain plans by play session id, and the session whose audio the decoder reads now. */
    private val gainPlans = mutableMapOf<String, GainPlan>()
    private var audioSessionId: String? = null
    private var gainMode: String? = null
    val player: ExoPlayer = buildPlayer()
    private val flow = EpisodeFlow(services.streak)
    private var item = initial
    private var requestSeq = 0
    private var reporter: ProgressReporter? = null
    private var health: FileHealthReporter? = null
    private var feedbackJob: Job? = null
    private var seekPreviewJob: Job? = null
    private var autoplayChoice: Pair<String, Boolean>? = null
    private var clipJob: Job? = null

    /** The subtitle shown before the captions key turned them off, to bring back with the next press. */
    private var lastSubtitleIndex: Int? = null

    /** The subtitle the viewer picked for this item, or off, null while the server's pick stands. */
    private var subtitlePick: SubtitlePick? = null

    /** When the last session that answered 410 was opened again, see [recoverStream]. */
    private var lastRenewalAt = 0L
    private val reconnect = StreamReconnect(viewModelScope, SystemClock::elapsedRealtime) { reopenStream() }

    /** The audio formats this TV failed to play, which the server then converts. */
    private val audioFallback = AudioFallback(SystemClock::elapsedRealtime)

    /** The next song's session, already in the playlist after the playing one. */
    private var upcoming: PlaybackSession? = null
    private var upcomingJob: Job? = null

    private var room: PartyRoom? = null

    /** Whether this viewer picked a quality of their own in the party, so a change of the host's only lowers it. */
    private var pickedOwnQuality = false

    /** The party quality this player last followed. */
    private var followedPartyQuality: String? = null
    private val subtitleTools = SubtitleTools(services.playback, viewModelScope, ::addSubtitleTrack)
    private val partyTools = PartyTools(services.client.parties, viewModelScope) { room?.partyId }
    private val partyStarter = PartyStarter(services.client.parties, viewModelScope) { snapshot -> enterParty(snapshot) }
    private var statsJob: Job? = null
    private var partialJob: Job? = null

    /** The bits per second the network delivered by ExoPlayer's last estimate, null before it has one. */
    @Volatile
    private var bandwidth: Long? = null

    /** The item whose stored reactions were read, and the position the replay last passed. */
    private var reactionsFor: String? = null
    private var replayPosition = 0.0

    /** True while the app is off screen, when a watch party leaves the player alone. */
    private var hidden = false
    private var partyReadyFor: String? = null
    private val reactionEvents = MutableSharedFlow<PartyReaction>(extraBufferCapacity = REACTION_BUFFER)

    /** Reactions from the watch party, to float over the picture. */
    val partyReactions: SharedFlow<PartyReaction> = reactionEvents.asSharedFlow()

    @Volatile
    private var reportedPosition = 0.0

    @Volatile
    private var reportedPaused = true

    private val reportedMedia = object : ReportedMedia {
        override fun position(): Double = reportedPosition

        override fun paused(): Boolean = reportedPaused
    }

    /** This player as the TV's play-on device. */
    val presenceSource = PresenceSource(PresenceSource.PRIORITY_PLAYER, ::remoteState) { command ->
        dispatchRemoteCommand(command, remoteControls)
    }

    init {
        // The address stays put while this player is open, see LocalReturn.
        services.client.setPlayerOpen(true)
        player.addListener(PlayerEvents())
        player.addAnalyticsListener(GainSwitcher())
        player.addAnalyticsListener(BandwidthListener())
        player.addAnalyticsListener(AudioRouteListener())
        player.addAnalyticsListener(AudioFailureListener())
        viewModelScope.launch { positionLoop() }
        viewModelScope.launch { subtitleTools.search.collect { search -> state.update { it.copy(subtitleSearch = search) } } }
        viewModelScope.launch { subtitleTools.sync.collect { sync -> state.update { it.copy(subtitleSync = sync) } } }
        viewModelScope.launch { partyTools.panel.collect { panel -> state.update { it.copy(partyPanel = panel) } } }
        viewModelScope.launch { partyStarter.start.collect { start -> state.update { it.copy(partyStart = start) } } }
        viewModelScope.launch {
            services.settings.statsOverlay.collect { open ->
                if (open != state.value.statsOpen || (open && statsJob == null)) followStats(open)
            }
        }
        viewModelScope.launch { countdownLoop() }
        // The account's socket opens again as soon as the server answers.
        viewModelScope.launch { services.client.realtime.opened.collect { reconnect.tryNow() } }
        viewModelScope.launch {
            services.client.realtime.messages.collect { message ->
                if ((message["type"] as? JsonPrimitive)?.contentOrNull != "playback_stopped") return@collect
                val id = (message["playSessionId"] as? JsonPrimitive)?.contentOrNull
                if (id != null && id == state.value.session?.playSessionId) {
                    val reason = (message["reason"] as? JsonPrimitive)?.contentOrNull ?: "An administrator stopped this playback."
                    reporter?.endedByServer(reason)
                }
            }
        }
        val partyId = initial.partyId
        if (partyId != null) joinParty(partyId) else startSolo(initial.startPosition)
    }

    private fun buildPlayer(): ExoPlayer {
        // Media3 sends AC3, E-AC3, Atmos, TrueHD and DTS untouched when the audio route takes
        // them, and decodes them otherwise. Float output stays off so passthrough is never skipped.
        // The decode switch turns passthrough off only while the audio settings process the sound.
        val renderers = object : DefaultRenderersFactory(app) {
            override fun getCodecAdapterFactory(): MediaCodecAdapter.Factory = FlacDecoding(super.getCodecAdapterFactory())

            override fun buildAudioSink(
                context: android.content.Context,
                enableFloatOutput: Boolean,
                enableAudioTrackPlaybackParams: Boolean,
            ): AudioSink = DecodeSwitchSink(
                DefaultAudioSink.Builder(context)
                    .setEnableFloatOutput(false)
                    .setAudioProcessors(arrayOf(gainProcessor, soundProcessor))
                    .build(),
            ).also { decodeSink = it }
        }.setEnableDecoderFallback(true)
        val attributes = AudioAttributes.Builder().setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_MOVIE).build()
        return ExoPlayer.Builder(app, renderers)
            .setAudioAttributes(attributes, true)
            .setHandleAudioBecomingNoisy(true)
            .setVideoChangeFrameRateStrategy(C.VIDEO_CHANGE_FRAME_RATE_STRATEGY_OFF)
            .build()
    }

    // Sessions

    /**
     * Plays the cinema mode trailers first when the profile asks for them before a movie that
     * starts on its own, the same rule as the web player, and then opens the movie.
     */
    private fun startSolo(startPosition: Double?) {
        val wanted = profile()?.cinemaTrailers ?: 0
        if (item.mediaType != MediaTypes.MOVIE || startPosition != null || wanted <= 0 || item.whileDownloading) {
            openSession(StreamChoice(), startPosition)
            return
        }
        state.update { it.copy(loading = true, error = null) }
        viewModelScope.launch {
            val trailers = try {
                services.playback.cinemaTrailers(item.mediaId)
            } catch (_: IOException) {
                emptyList()
            }
            if (trailers.isEmpty()) {
                openSession(StreamChoice(), null)
            } else {
                state.update { it.copy(cinema = trailers, cinemaIndex = 0, loading = false) }
            }
        }
    }

    /** The next trailer of cinema mode, or the movie after the last one. */
    fun nextTrailer() {
        val trailers = state.value.cinema ?: return
        if (state.value.cinemaIndex + 1 < trailers.size) {
            state.update { it.copy(cinemaIndex = it.cinemaIndex + 1) }
        } else {
            finishCinema()
        }
    }

    /** Skips the remaining trailers and starts the movie. */
    fun finishCinema() {
        if (state.value.cinema == null) return
        state.update { it.copy(cinema = null, cinemaIndex = 0) }
        openSession(StreamChoice(), null)
    }

    /**
     * Opens a session. rememberVersion stores the requested file as the profile's version
     * choice, which only a pick from the version page does. The viewer's subtitle pick goes
     * along, and keepPaused leaves a paused player paused.
     */
    private fun openSession(choice: StreamChoice, startPosition: Double?, rememberVersion: Boolean = false, keepPaused: Boolean = false) {
        val seq = ++requestSeq
        state.update { it.copy(loading = true, error = null) }
        val request = item
        val pick = subtitlePick
        val playingFile = state.value.session?.takeIf { it.media.mediaType == request.mediaType && it.media.mediaId == request.mediaId }?.fileId
        viewModelScope.launch {
            val capabilities = withContext(Dispatchers.Default) {
                audioRoute = DeviceProbe.audioRoute(app)
                audioDecoders = DeviceProbe.audioDecoders()
                DeviceProbe.capabilities(app)
            }.let(audioFallback::narrow)
            val convertsToDolby = request.mediaType != MediaTypes.TRACK && !audioFallback.refuses(SERVER_AUDIO_CODEC)
            val serverAudio = if (!convertsToDolby) null else AudioRouting.serverAudioFor(settingsFor(request), audioRoute)
            val opened = try {
                SubtitlePicks.open(choice, pick, request.fileId ?: playingFile, ::discardSession) { wanted ->
                    val body = SessionRequest(
                        request.mediaType,
                        request.mediaId,
                        request.fileId,
                        startPosition,
                        wanted,
                        capabilities,
                        rememberVersion,
                        serverAudio,
                    )
                    if (request.whileDownloading && request.mediaType != MediaTypes.TRACK) {
                        openPartial(body) { seq == requestSeq }
                    } else {
                        services.playback.createSession(body)
                    }
                }
            } catch (error: IOException) {
                if (seq == requestSeq) onOpenFailed(error)
                return@launch
            }
            val created = opened.session
            if (seq != requestSeq) {
                discardSession(created)
                return@launch
            }
            // A pick made while the session opened stays the one to show next.
            if (subtitlePick == pick) subtitlePick = opened.pick
            attach(created, choice, opened.drawnIndex, serverAudio = serverAudio, keepPaused = keepPaused)
        }
    }

    /** A stream that played keeps trying while the server can't be reached. Everything else shows why nothing opened. */
    private fun onOpenFailed(error: IOException) {
        val message = describePlaybackError(error)
        when {
            state.value.session != null && StreamReconnect.isServerUnreachable(error) -> reconnectLater(false, message)
            reconnect.failing && StreamReconnect.isServerFailure(error) -> reconnectLater(true, message)
            else -> showError(message)
        }
    }

    private fun showError(message: String) {
        reconnect.cancel()
        state.update { it.copy(loading = false, reconnecting = false, error = message) }
    }

    /** Ends a session nobody watched, at the position it started from. */
    private fun discardSession(session: PlaybackSession) {
        services.reportScope.launch {
            try {
                services.playback.stopSession(session.playSessionId, session.startPosition)
            } catch (_: IOException) {
                // The server ends abandoned sessions on its own.
            }
        }
    }

    /** The settings a session request for the item goes with, the ones in use for the same item, else the profile's. */
    private fun settingsFor(request: PlayerRequest): PlayerSettings {
        if (settingsKey == "${request.mediaType}:${request.mediaId}") return state.value.playerSettings
        return profile()?.playerSettings ?: PlayerSettings()
    }

    /**
     * Opens a session on a release that is still downloading. The server answers 409 until
     * enough of the file is there, so the start of the file is asked for again until it is,
     * while current holds.
     */
    private suspend fun openPartial(body: SessionRequest, current: () -> Boolean): PlaybackSession {
        while (true) {
            try {
                return services.playback.createPartialSession(body)
            } catch (error: ApiException) {
                if (error.status != CONFLICT || !current()) throw error
            }
            val readiness = services.playback.preparePartial(body.mediaType, body.mediaId)
            if (!readiness.ready) delay(PREPARE_RETRY_MILLIS)
        }
    }

    /**
     * Asks the server every PARTIAL_STATUS_MILLIS whether the downloading release was added to
     * the library, and moves to the library file at the same position once it was.
     */
    private suspend fun followPartial(session: PlaybackSession) {
        while (true) {
            delay(PARTIAL_STATUS_MILLIS)
            val status = try {
                services.playback.partialStatus(session.playSessionId)
            } catch (_: IOException) {
                continue
            }
            if (state.value.session?.playSessionId != session.playSessionId) return
            if (status.imported) {
                item = item.copy(whileDownloading = false)
                openSession(state.value.choice, player.currentPosition / 1000.0)
                return
            }
        }
    }

    /**
     * Continues a stream that stopped loading. The server is asked about the session first. One it
     * ended after a long pause opens again at the same position, at most once per
     * RENEW_INTERVAL_MILLIS, and one an administrator or a watch limit ended shows the reason. A
     * lost connection or a server that restarts is tried again with growing waits, and so is a
     * stream that stops while the server still answers. False for an error a new stream does
     * not help.
     */
    private fun recoverStream(error: PlaybackException): Boolean {
        val session = state.value.session ?: return false
        if (error.errorCode !in STREAM_ERRORS) return false
        val position = time.value.position
        val failure = "This TV could not play the stream. ${error.errorCodeName}"
        state.update { it.copy(loading = true, error = null) }
        viewModelScope.launch {
            val problem = try {
                val stop = services.playback.reportProgress(session.playSessionId, ProgressReport(position, paused = true))
                if (stop != null) {
                    if (state.value.session?.playSessionId == session.playSessionId) {
                        showError(stop.reason ?: "An administrator stopped this playback.")
                    }
                    return@launch
                }
                null
            } catch (problem: IOException) {
                problem
            }
            if (state.value.session?.playSessionId != session.playSessionId) return@launch
            val now = SystemClock.elapsedRealtime()
            when {
                (problem as? ApiException)?.status == GONE -> if (now - lastRenewalAt < RENEW_INTERVAL_MILLIS) {
                    showError(failure)
                } else {
                    lastRenewalAt = now
                    reopenStream()
                }

                problem != null && StreamReconnect.isServerUnreachable(problem) ->
                    reconnectLater(false, StreamReconnect.UNREACHABLE_MESSAGE)

                problem == null || StreamReconnect.isServerFailure(problem) -> reconnectLater(true, failure)

                else -> showError(failure)
            }
        }
        return true
    }

    /**
     * Follows a decision about failing audio. The stream opens again at the same position with its
     * audio converted, or the player says that nothing is left to try.
     */
    private fun followAudioFallback(step: AudioFallback.Step) {
        if (step == AudioFallback.Step.KEEP) return
        player.stop()
        if (step == AudioFallback.Step.REOPEN) reopenStream() else showError(AudioFallback.FAILED_MESSAGE)
    }

    /** Continues after an error of the audio decoder or output. False when it was another error, or no format is left. */
    private fun recoverAudio(error: PlaybackException): Boolean {
        val session = state.value.session ?: return false
        val failure = (error as? ExoPlaybackException)?.takeIf { it.type == ExoPlaybackException.TYPE_RENDERER } ?: return false
        val mimeType = failure.rendererFormat?.sampleMimeType
        if (!MimeTypes.isAudio(mimeType)) return false
        val step = audioFallback.onAudioFailure(session.playSessionId, DeviceProbe.audioCodecName(mimeType))
        if (step == AudioFallback.Step.GIVE_UP) return false
        followAudioFallback(step)
        return true
    }

    /** Plans the next attempt to open the stream, or shows the message once there were enough. */
    private fun reconnectLater(serverAnswered: Boolean, message: String) {
        if (reconnect.schedule(serverAnswered)) {
            state.update { it.copy(loading = true, reconnecting = true, error = null) }
        } else {
            showError(message)
        }
    }

    /** A new session where playback stopped, or where the party is by now. */
    private fun reopenStream() = openSession(state.value.choice, room?.currentPosition() ?: time.value.position, keepPaused = !player.playWhenReady)

    /**
     * Shows a session. continuing marks the next song, which already plays from the playlist,
     * so the player keeps its stream. textIndex is the subtitle the player draws.
     */
    private fun attach(
        session: PlaybackSession,
        choice: StreamChoice,
        textIndex: Int?,
        continuing: Boolean = false,
        serverAudio: AudioSettings? = null,
        keepPaused: Boolean = false,
    ) {
        reporter?.stop()
        val server = services.client.server.value ?: return
        if (!continuing) dropUpcoming()
        val queued = playQueue.next(session.media.mediaType, session.media.mediaId)
        val next = when {
            room != null -> null
            session.media.mediaType == MediaTypes.TRACK -> musicNext(session, advance = true)
            else -> queued?.let { PlaybackNextItem(it.mediaType, it.mediaId, it.title) } ?: session.next
        }
        // A part of an episode in several files goes on with the next part, so no next item card shows for it.
        val nextCard = next.takeIf { session.nextPartFileId == null }
        val music = session.media.mediaType == MediaTypes.TRACK
        val showKey = session.showPreferences?.let { "${it.showType}:${it.showId}" }
        val autoplay = autoplayChoice?.takeIf { it.first == showKey }?.second
            ?: session.autoplayNext ?: session.showPreferences?.effectiveAutoplayNext ?: true
        reconnect.opened()
        reportedPosition = session.startPosition
        reportedPaused = keepPaused
        time.update { it.copy(position = session.startPosition, duration = session.duration) }
        state.update {
            it.copy(
                session = session,
                choice = choice,
                textSubtitleIndex = textIndex,
                ended = false,
                variants = emptyList(),
                pinnedVariant = null,
                meshOffsets = emptyMap(),
                nextItem = next,
                showAutoplay = if (showKey != null) autoplay else null,
                reconnecting = false,
                error = null,
            )
        }
        profile()?.let {
            // A party member follows the host through intros and credits instead of skipping alone.
            val following = room?.isHost == false
            flow.setPrefs(EpisodeFlowPrefs(it.autoSkipIntro && !following, it.autoSkipCredits && !following, it.stillWatchingAfter))
        }
        // Songs run into the next one from the playlist, so the next episode card never shows for them.
        // A sleep timer that ends with this item keeps the next one from starting.
        val nextPlays = autoplay && state.value.sleepTimer != SleepTimer.ItemEnd && !state.value.loop
        flow.setItem("${session.media.mediaType}:${session.media.mediaId}", session.markers, if (music) null else nextCard, nextPlays)
        delays.reset(
            OffsetTarget(session.media.mediaType, session.media.mediaId, session.fileId, session.playSessionId),
            session.subtitleTracks,
        )
        loadMeshOffsets(session)
        loadSubtitle()
        loadSecondSubtitle()
        loadGain(session)
        adoptSettings(session)
        loudness[session.playSessionId] = session.loudness
        if (!continuing) {
            sessionServerAudio = serverAudio
            passthroughActive = false
            applyPicture(allowReprepare = false)
            applyAudio(allowReprepare = false)
            applyMusicMode()
            player.setMediaSource(StreamSources.build(session, server, dataSources), (session.startPosition * 1000).toLong())
            player.prepare()
            player.playWhenReady = room?.view?.value?.let { it.ended != null || !it.state.paused } ?: !keepPaused
        }
        reporter = ProgressReporter(services.playback, session.playSessionId, reportedMedia, services.reportScope, onStopped = { reason ->
            viewModelScope.launch {
                player.pause()
                showError(reason)
            }
        }).also { it.start() }
        health?.stop()
        health = FileHealthReporter(session.playSessionId, viewModelScope, services.playback::reportProblem)
        partialJob?.cancel()
        partialJob = if (session.partial != null) viewModelScope.launch { followPartial(session) } else null
        loadStoredReactions(session)
        services.presence.notifyChanged(presenceSource)
    }

    /** Reads the reactions earlier parties left on the item, for the replay. A party shows its own instead. */
    private fun loadStoredReactions(session: PlaybackSession) {
        val media = session.media
        val key = "${media.mediaType}:${media.mediaId}"
        if (room != null || !state.value.isVideo || media.mediaType == MediaTypes.EXTRA) {
            reactionsFor = null
            state.update { it.copy(storedReactions = emptyList(), canHost = false) }
            return
        }
        if (reactionsFor == key) return
        reactionsFor = key
        replayPosition = session.startPosition
        state.update { it.copy(storedReactions = emptyList(), canHost = false) }
        viewModelScope.launch {
            val found = try {
                services.client.parties.storedReactions(media.mediaType, media.mediaId)
            } catch (_: IOException) {
                return@launch
            }
            if (reactionsFor != key) return@launch
            state.update { it.copy(storedReactions = found.reactions, reactionReplay = found.showReactions, canHost = found.canHost) }
        }
    }

    /** Opens another item in this player, the next episode or one a remote asked for. */
    fun load(mediaType: String, mediaId: Long, position: Double?) {
        endCrossfade()
        reconnect.cancel()
        subtitlePick = null
        reporter?.stop()
        reporter = null
        health?.stop()
        health = null
        dropUpcoming()
        player.stop()
        subtitleJob?.cancel()
        secondJob?.cancel()
        state.value.subtitle?.release()
        loadedFileKey = null
        partialJob?.cancel()
        subtitleTools.reset()
        item = PlayerRequest(mediaType, mediaId, position, partyId = item.partyId)
        player.repeatMode = Player.REPEAT_MODE_OFF
        // Listen mode carries on into the next episode, the way the web player keeps it for the tab.
        val listen = state.value.choice.audioOnly == true && mediaType != MediaTypes.TRACK
        val maxHeight = partySessionHeight()
        state.update {
            it.copy(
                session = null,
                reconnecting = false,
                subtitle = null,
                secondSubtitle = null,
                secondSubtitleIndex = null,
                flow = EpisodeFlowState(),
                feedback = null,
                loop = false,
                bookmarks = null,
                clipStatus = null,
            )
        }
        openSession(StreamChoice(audioOnly = listen.takeIf { it }, maxHeight = maxHeight), position)
    }

    fun retry() {
        val partyId = item.partyId
        if (partyId != null && room == null) {
            joinParty(partyId)
            return
        }
        reconnect.cancel()
        val position = room?.currentPosition() ?: reportedPosition.takeIf { state.value.session != null }
        openSession(state.value.choice, position)
    }

    /** A new stream from the server at the current position with the changed choices. */
    private fun changeStream(changes: StreamChoice) {
        openSession(state.value.choice.merge(changes), player.currentPosition / 1000.0)
    }

    // Gapless songs and ReplayGain

    /** Opens the next song's session and queues it after the playing one, once per song. */
    private fun prefetchNext(current: PlaybackSession) {
        if (room != null || upcoming != null || upcomingJob?.isActive == true) return
        val next = state.value.nextItem?.takeIf { it.mediaType == MediaTypes.TRACK } ?: return
        val server = services.client.server.value ?: return
        val seq = requestSeq
        upcomingJob = viewModelScope.launch {
            val capabilities = audioFallback.narrow(withContext(Dispatchers.Default) { DeviceProbe.capabilities(app) })
            val created = try {
                services.playback.createSession(SessionRequest(next.mediaType, next.mediaId, null, 0.0, StreamChoice(), capabilities))
            } catch (_: IOException) {
                // The song still follows when this one ends, through a fresh session.
                return@launch
            }
            if (seq != requestSeq || state.value.session?.playSessionId != current.playSessionId) {
                stopRemoteSession(created)
                return@launch
            }
            upcoming = created
            loadGain(created)
            loudness[created.playSessionId] = created.loudness
            player.addMediaSource(StreamSources.build(created, server, dataSources))
        }
    }

    /** The playlist moved on to the queued song. Its session takes over and the finished song is reported as ended. */
    private fun promote(next: PlaybackSession) {
        val finished = state.value.session
        reporter?.let { previous ->
            reportedPosition = finished?.duration?.takeIf { it > 0 } ?: reportedPosition
            reportedPaused = true
            previous.onEnded()
            // The finished song's stream stays open while its end fades out on the crossfade player.
            val fading = tail?.let { (state.value.playerSettings.music.crossfadeSeconds + 1) * 1000L }
            if (fading == null) {
                previous.stop()
            } else {
                viewModelScope.launch {
                    delay(fading)
                    previous.stop()
                }
            }
        }
        reporter = null
        while (player.currentMediaItemIndex > 0) player.removeMediaItem(0)
        services.streak.reset()
        item = PlayerRequest(next.media.mediaType, next.media.mediaId, 0.0)
        attach(next, StreamChoice(), SubtitlePicks.drawnIndex(next), continuing = true)
    }

    /** Forgets the queued song, ending its session on the server. */
    private fun dropUpcoming() {
        upcomingJob?.cancel()
        upcomingJob = null
        upcoming?.let(::stopRemoteSession)
        upcoming = null
    }

    private fun stopRemoteSession(session: PlaybackSession) {
        services.reportScope.launch {
            try {
                services.playback.stopSession(session.playSessionId, 0.0)
            } catch (_: IOException) {
                // The server ends abandoned sessions on its own.
            }
        }
    }

    /** Looks up the ReplayGain of a song for the profile's mode. Videos and failed lookups play unchanged. */
    private fun loadGain(session: PlaybackSession) {
        if (session.media.mediaType != MediaTypes.TRACK) return
        val id = session.playSessionId
        if (id in gainPlans) return
        viewModelScope.launch {
            val plan = try {
                val mode = gainMode ?: services.client.music.preferences().replayGainMode.also { gainMode = it }
                if (mode ==
                    MusicPreferences.MODE_OFF
                ) {
                    GainPlan.NONE
                } else {
                    GainPlan.of(services.client.music.trackGain(session.media.mediaId))
                }
            } catch (_: IOException) {
                GainPlan.NONE
            }
            gainPlans[id] = plan
            if (audioSessionId == id) gainProcessor.setPlan(plan)
        }
    }

    // Watch party

    private fun joinParty(partyId: Long) {
        state.update { it.copy(loading = true, error = null) }
        viewModelScope.launch {
            val snapshot = try {
                services.client.parties.get(partyId).let { found -> if (found.me == null) services.client.parties.join(partyId) else found }
            } catch (error: IOException) {
                state.update { it.copy(loading = false, error = PartiesViewModel.describe(error, "The watch party could not be joined.")) }
                return@launch
            }
            enterParty(snapshot)
        }
    }

    /** Keeps this player in step with a party it joined or started, and opens the party's item at its position. */
    private fun enterParty(snapshot: PartySnapshot) {
        val partyId = snapshot.party.id
        val created = PartyRoom(snapshot, services.client.realtime.asPresenceTransport(), viewModelScope)
        room = created
        // The party sets the speed while it keeps everyone in step, and shows its own reactions.
        reactionsFor = null
        state.update { it.copy(speed = 1f, loop = false, storedReactions = emptyList(), canHost = false) }
        player.setPlaybackSpeed(1f)
        player.repeatMode = Player.REPEAT_MODE_OFF
        if (item.mediaType != snapshot.party.mediaType || item.mediaId != snapshot.party.mediaId) subtitlePick = null
        item = PlayerRequest(snapshot.party.mediaType, snapshot.party.mediaId, partyId = partyId)
        // Everyone starts at the party's quality, which for the host is the quality it chose last.
        pickedOwnQuality = false
        followedPartyQuality = snapshot.party.quality
        state.update { it.copy(pinnedVariant = null) }
        if (!hidden) created.attach(partyPlayer)
        created.start()
        viewModelScope.launch { created.reactions.collect { reactionEvents.emit(it) } }
        viewModelScope.launch { created.view.collect(::onPartyView) }
        viewModelScope.launch { created.queueChanges.collect { if (state.value.partyPanel.queue != null) partyTools.loadQueue() } }
        openSession(StreamChoice(maxHeight = PartyQuality.height(snapshot.party.quality)), created.currentPosition())
    }

    /** The height cap of the next item's session, the party's quality as this viewer follows it, null outside a party. */
    private fun partySessionHeight(): Int? {
        val view = room?.view?.value ?: return null
        val current = state.value.choice.maxHeight
        if (view.me.isHost) return current
        return PartyQuality.follow(PartyQuality.height(view.party.quality), current, pickedOwnQuality)
    }

    /** The height of the pinned variant of an adaptive stream, null while it adapts. */
    private fun pinnedHeight(): Int? {
        val current = state.value
        return current.pinnedVariant?.let { index -> current.variants.firstOrNull { it.trackIndex == index }?.height }
    }

    /**
     * The host changed the party's quality. A viewer who never picked their own follows it, and
     * one above it comes down to it, both at the same position. While a session opens the change
     * waits for the next update of the party.
     */
    private fun followPartyQuality(view: PartyRoomView) {
        if (view.party.quality == followedPartyQuality) return
        if (!view.me.isHost && state.value.session == null) return
        followedPartyQuality = view.party.quality
        if (view.me.isHost) return
        val effective = pinnedHeight() ?: state.value.choice.maxHeight
        val target = PartyQuality.follow(PartyQuality.height(view.party.quality), effective, pickedOwnQuality)
        if (target == effective) return
        state.update { it.copy(pinnedVariant = null) }
        openSession(state.value.choice.copy(maxHeight = target), player.currentPosition / 1000.0)
    }

    /**
     * The viewer picked a quality in the player's menu during a party. The host's pick becomes
     * the party's quality, saved only when it changed. height is the cap picked, null for
     * automatic or the original.
     */
    private fun onQualityPicked(height: Int?) {
        val view = room?.view?.value?.takeIf { it.ended == null } ?: return
        if (!view.me.isHost) {
            pickedOwnQuality = true
            return
        }
        val value = PartyQuality.valueFor(height)
        if (value == view.party.quality) return
        partyTools.update(JsonObject(mapOf("quality" to (value?.let(::JsonPrimitive) ?: JsonNull))))
    }

    // Starting a party from the player

    /** Opens the start dialog with fresh choices. Playback pauses while the host decides, as on the web. */
    override fun openPartyStart() {
        player.pause()
        partyStarter.open()
    }

    override fun changePartyStart(transform: (PartyStartState) -> PartyStartState) = partyStarter.change(transform)

    override fun startParty() {
        val media = state.value.session?.media ?: return
        val quality = PartyQuality.valueFor(pinnedHeight() ?: state.value.choice.maxHeight)
        partyStarter.begin(media.mediaType, media.mediaId, player.currentPosition / 1000.0, quality)
    }

    override fun playInParty(partyId: Long) {
        val media = state.value.session?.media ?: return
        partyStarter.playIn(partyId, media.mediaType, media.mediaId)
    }

    override fun addToParty(partyId: Long) {
        val media = state.value.session?.media ?: return
        partyStarter.addTo(partyId, media.mediaType, media.mediaId)
    }

    /** Follows the party to another item when the host moves it, and plays at normal speed once it ends. */
    private fun onPartyView(view: PartyRoomView) {
        val previous = state.value.party
        state.update { it.copy(party = view) }
        if (view.ended != null) {
            if (previous?.ended == null) player.setPlaybackSpeed(1f)
            return
        }
        val party = view.party
        val moved =
            party.mediaType.isNotEmpty() && party.mediaId > 0 && (party.mediaType != item.mediaType || party.mediaId != item.mediaId)
        if (moved) {
            // The next item's session opens at the quality this viewer follows.
            followedPartyQuality = party.quality
            load(party.mediaType, party.mediaId, room?.currentPosition())
            return
        }
        followPartyQuality(view)
    }

    /** Seconds until the party ends by its countdown, null while none runs. */
    fun partyClosingSecondsLeft(): Double? = room?.closingSecondsLeft()

    /** Answers the party's question whether anyone is still watching. */
    fun answerStillWatching() {
        room?.sendHere()
    }

    /** The host ends the party for everyone, then the player closes. A failure stays on the leave dialog. */
    fun endPartyAndExit() = partyTools.end { requestExit() }

    /** The host leaves the party running for everyone else, turning off its end when the host leaves, then the player closes. */
    fun keepPartyAndExit() {
        val endsOnLeave = room?.view?.value?.party?.rules?.endWhenHostLeaves ?: true
        if (!endsOnLeave) {
            requestExit()
            return
        }
        partyTools.update(JsonObject(mapOf("endWhenHostLeaves" to JsonPrimitive(false)))) { requestExit() }
    }

    /** Clears a failure the leave dialog shows, when it opens again. */
    fun clearPartyError() = partyTools.clearError()

    override fun sendReaction(kind: String) {
        room?.sendReaction(kind)
    }

    /** Leaves the watch party and closes the player. The host ends a party from the web app instead. */
    override fun leaveParty() {
        val current = room ?: return
        current.stop()
        room = null
        if (!current.isHost) {
            services.reportScope.launch {
                try {
                    services.client.parties.leave(current.partyId)
                } catch (_: IOException) {
                    // The membership stays until the party ends, which changes nothing for this TV.
                }
            }
        }
        requestExit()
    }

    override fun sendChat(text: String): Boolean = room?.sendChat(text) == true

    fun loadPartyQueue() = partyTools.loadQueue()

    fun loadInviteLink() = partyTools.loadInviteLink()

    fun loadInvitable() = partyTools.loadInvitable()

    override fun loadJoins() = partyTools.loadJoins()

    override fun pickQueueEntry(itemId: Long) = partyTools.pickEntry(itemId)

    override fun playQueued(itemId: Long) = partyTools.playQueued(itemId)

    override fun moveQueued(itemId: Long, by: Int) = partyTools.moveQueued(itemId, by)

    override fun removeQueued(itemId: Long) = partyTools.removeQueued(itemId)

    override fun clearPartyQueue() = partyTools.clearQueue()

    override fun playPartyNext() = partyTools.playNext()

    override fun setEpisodeChoice(choice: EpisodeChoice) = partyTools.setEpisodeChoice(choice)

    override fun queueEpisodes() = partyTools.queueEpisodes()

    override fun updateParty(fields: JsonObject) = partyTools.update(fields)

    override fun endParty() = partyTools.end()

    override fun askRemoveMember(member: PartyMember) = partyTools.askRemove(member)

    override fun removeMember(memberId: Long) = partyTools.removeMember(memberId)

    override fun invite(userId: Long) = partyTools.invite(userId)

    override fun replaceInviteLink() = partyTools.replaceInviteLink()

    /** Turns the replay of reactions from earlier parties on or off for the profile, as the web toggle does. */
    override fun setReactionReplay(enabled: Boolean) {
        state.update { it.copy(reactionReplay = enabled) }
        replayPosition = player.currentPosition / 1000.0
        viewModelScope.launch {
            val saved = try {
                services.client.parties.setReactionReplay(enabled)
            } catch (_: IOException) {
                !enabled
            }
            state.update { it.copy(reactionReplay = saved) }
        }
    }

    /** ExoPlayer as the party room sees it. The room changes the stream directly, so nothing comes back to the party. */
    private val partyPlayer = object : PartyPlayer {
        override val ready: Boolean
            get() = state.value.session != null &&
                (player.playbackState == Player.STATE_READY || player.playbackState == Player.STATE_BUFFERING)
        override val steady: Boolean get() = state.value.session != null && player.playbackState == Player.STATE_READY
        override val position: Double get() = player.currentPosition / 1000.0
        override val paused: Boolean get() = !player.playWhenReady
        override val rate: Double get() = player.playbackParameters.speed.toDouble()
        override val duration: Double? get() = player.duration.takeIf { it != C.TIME_UNSET && it > 0 }?.let { it / 1000.0 }

        override fun play() {
            // Between items the next session sets the stream, so only the wish to play is kept.
            if (state.value.session != null && player.playbackState == Player.STATE_IDLE && !state.value.reconnecting) player.prepare()
            player.playWhenReady = true
        }

        override fun pause() = player.pause()

        override fun seekTo(seconds: Double) {
            player.seekTo((seconds.coerceAtLeast(0.0) * 1000).toLong())
        }

        override fun setRate(rate: Double) = player.setPlaybackSpeed(rate.toFloat())
    }

    // Playback controls

    fun togglePlay() {
        if (pausesOnToggle(player, state.value.reconnecting)) pause() else play()
    }

    fun play() {
        if (player.playbackState == Player.STATE_ENDED) player.seekTo(0)
        // A stream that reconnects starts from its new session.
        if (player.playbackState == Player.STATE_IDLE && !state.value.reconnecting) player.prepare()
        player.play()
        room?.userAction(PartyRoom.REASON_PLAY)
    }

    fun pause() {
        endCrossfade()
        player.pause()
        room?.userAction(PartyRoom.REASON_PAUSE)
    }

    /** A seek the viewer chose, such as a chapter. In a party it moves everyone who follows. */
    override fun seekTo(seconds: Double) {
        seekPlayer(seconds)
        room?.userAction(PartyRoom.REASON_SEEK)
    }

    private fun seekPlayer(seconds: Double) {
        val duration = time.value.duration.takeIf { it > 0 } ?: Double.MAX_VALUE
        val target = seconds.coerceIn(0.0, duration)
        player.seekTo((target * 1000).toLong())
        reportedPosition = target
        time.update { it.copy(position = target) }
        state.update { it.copy(ended = false) }
    }

    /** Seeks by the given seconds and shows on the seek bar where it lands. */
    fun seekBy(seconds: Double) {
        val target = (player.currentPosition / 1000.0 + seconds).coerceAtLeast(0.0)
        seekPlayer(target)
        showSeekPreview()
        room?.userAction(PartyRoom.REASON_SEEK)
    }

    private fun remoteSeek(seconds: Double) {
        seekTo(seconds)
        showSeekPreview()
    }

    private fun showSeekPreview() {
        val landed = time.value.position
        state.update { it.copy(seekPreview = landed) }
        seekPreviewJob?.cancel()
        seekPreviewJob = viewModelScope.launch {
            delay(FEEDBACK_MILLIS)
            state.update { it.copy(seekPreview = null) }
        }
    }

    fun setVolume(volume: Double, muted: Boolean) {
        state.update { it.copy(volume = volume, muted = muted) }
        applyVolume()
        val label = if (muted || volume <= 0) "Muted" else "${(volume * 100).toInt()}%"
        showFeedback(Feedback(if (muted || volume <= 0) Feedback.Kind.MUTE else Feedback.Kind.VOLUME, label))
        services.presence.notifyChanged(presenceSource)
    }

    /** The chosen volume, lowered by the sleep timer while it fades. */
    private fun applyVolume() {
        val current = state.value
        player.volume = if (current.muted) 0f else (current.volume * sleepFactor * crossfadeFactor).toFloat()
    }

    // Sleep timer

    /** Pauses after the given minutes, null to turn the timer off. */
    override fun setSleepMinutes(minutes: Int?) {
        val timer = minutes?.let { SleepTimer.minutes(it, System.currentTimeMillis()) }
        changeSleepTimer(timer)
    }

    /** Pauses at the end of the item playing, at its credits when it has them. */
    override fun setSleepAtItemEnd() = changeSleepTimer(SleepTimer.ItemEnd)

    private fun changeSleepTimer(timer: SleepTimer?) {
        val wasItemEnd = state.value.sleepTimer == SleepTimer.ItemEnd
        time.update { it.copy(sleepSecondsLeft = null) }
        state.update { it.copy(sleepTimer = timer, sleepNotice = false) }
        if (timer == SleepTimer.ItemEnd) {
            flow.setAutoplay(false)
        } else if (wasItemEnd) {
            flow.setAutoplay(state.value.showAutoplay ?: true)
        }
        if (timer == null) {
            sleepFactor = 1.0
            applyVolume()
        }
        state.update { it.copy(flow = flow.state) }
    }

    /** Fades the volume as the timer runs out and pauses once it has. */
    private fun tickSleep(session: PlaybackSession, position: Double, duration: Double) {
        val timer = state.value.sleepTimer ?: return
        val end = SleepTimer.itemEnd(session.markers, position, duration)
        val sleep = SleepState.of(timer, System.currentTimeMillis(), position, end)
        if (sleep.done) {
            player.pause()
            sleepFactor = 1.0
            time.update { it.copy(sleepSecondsLeft = null) }
            state.update { it.copy(sleepTimer = null, sleepNotice = true) }
            applyVolume()
            if (timer == SleepTimer.ItemEnd) flow.setAutoplay(state.value.showAutoplay ?: true)
            return
        }
        if (sleep.volumeFactor != sleepFactor) {
            sleepFactor = sleep.volumeFactor
            applyVolume()
        }
        time.update { it.copy(sleepSecondsLeft = sleep.secondsLeft) }
    }

    private fun showFeedback(feedback: Feedback) {
        state.update { it.copy(feedback = feedback) }
        feedbackJob?.cancel()
        feedbackJob = viewModelScope.launch {
            delay(FEEDBACK_MILLIS)
            state.update { it.copy(feedback = null) }
        }
    }

    /** A key was pressed, so someone is watching. */
    fun userInput() = flow.userInput()

    // Speed, loop and listen mode

    /** Plays faster or slower. A watch party keeps its own speed, so the choice is not offered there. */
    override fun setSpeed(speed: Float) {
        if (room != null) return
        player.setPlaybackSpeed(speed)
        state.update { it.copy(speed = speed) }
        showFeedback(Feedback(Feedback.Kind.SPEED, if (speed == 1f) "Normal speed" else "Speed ${speedLabel(speed)}"))
    }

    /** Starts the item over when it ends. The next episode waits while it loops. */
    override fun setLoop(loop: Boolean) {
        player.repeatMode = if (loop) Player.REPEAT_MODE_ONE else Player.REPEAT_MODE_OFF
        state.update { it.copy(loop = loop) }
        val autoplay = !loop && state.value.sleepTimer != SleepTimer.ItemEnd && (state.value.showAutoplay ?: true)
        flow.setAutoplay(autoplay)
        state.update { it.copy(flow = flow.state) }
    }

    /** Opens a session with the sound only, or with the picture again, at the current position. */
    override fun setListen(listen: Boolean) {
        if (!state.value.isVideo) return
        changeStream(StreamChoice(audioOnly = listen))
    }

    /**
     * Turns subtitles off, or back on with the track shown last, else the profile's language, else
     * the first track. The captions key of the remote does this.
     */
    fun toggleCaptions() {
        val current = state.value
        val session = current.session ?: return
        val showing = current.burnedSubtitle?.index ?: current.textSubtitleIndex
        if (showing != null) {
            lastSubtitleIndex = showing
            selectSubtitle(null)
            showFeedback(Feedback(Feedback.Kind.CAPTIONS, "Subtitles off"))
            return
        }
        val tracks = session.subtitleTracks
        val language = profile()?.subtitleLanguage
        val target = tracks.firstOrNull { it.index == lastSubtitleIndex }
            ?: language?.let { wanted -> tracks.firstOrNull { it.language == wanted && !it.forced } }
            ?: tracks.firstOrNull()
        if (target == null) {
            showFeedback(Feedback(Feedback.Kind.CAPTIONS, "No subtitles"))
            return
        }
        selectSubtitle(target.index)
        showFeedback(Feedback(Feedback.Kind.CAPTIONS, "Subtitles on", TrackLabels.subtitle(target, tracks.indexOf(target))))
    }

    /** Changes one part of the text subtitle style and saves it to the profile, as the web player does. */
    override fun setSubtitleStyle(key: String, value: String) {
        val updated = state.value.effectiveSubtitleStyle + (key to value)
        val json = SubtitleStyles.toJson(updated)
        state.update { it.copy(subtitleStyle = json) }
        val profileId = profile()?.id ?: return
        services.reportScope.launch {
            try {
                services.client.api.updateProfile(profileId, JsonObject(mapOf("subtitleStyle" to json)))
            } catch (_: IOException) {
                // The style applies to this player even when the profile could not be saved.
            }
        }
    }

    // Audio, picture and music settings

    /**
     * Takes the settings of a new item from its session, the profile's settings merged with the
     * title's override. A new session of the same item, such as after a quality change, keeps
     * the settings in use, and so do the songs that follow each other. The music settings
     * belong to the profile and stay as they are once read.
     */
    private fun adoptSettings(session: PlaybackSession) {
        val media = session.media
        val key = "${media.mediaType}:${media.mediaId}"
        val songAfterSong = media.mediaType == MediaTypes.TRACK && settingsKey?.startsWith("${MediaTypes.TRACK}:") == true
        val presets = session.eqPresets.ifEmpty { profile()?.eqPresets.orEmpty() }
        if (settingsKey != key && !songAfterSong) {
            val base = (session.playerSettings ?: profile()?.playerSettings ?: PlayerSettings()).normalized()
            val music = if (musicLoaded) state.value.playerSettings.music else base.music
            musicLoaded = true
            state.update {
                it.copy(
                    playerSettings = base.copy(music = music),
                    settingsRemembered = session.playerSettingsRemembered,
                    pendingAudio = null,
                    screenshotStatus = null,
                    eqStatus = null,
                    eqPresets = presets,
                )
            }
        } else {
            state.update { it.copy(eqPresets = presets) }
        }
        settingsKey = key
    }

    /** Applies new settings at once and saves them, to the title while it remembers its own, else to the profile. */
    private fun applySettings(next: PlayerSettings, save: Boolean = true) {
        val previous = state.value.playerSettings
        state.update { it.copy(playerSettings = next, pendingAudio = null) }
        if (next.audio != previous.audio) applyAudio(allowReprepare = true)
        if (next.picture != previous.picture) applyPicture(allowReprepare = true)
        if (next.music != previous.music) {
            applyMusicMode()
            refreshMusicNext()
        }
        if (!save) return
        val profileId = profile()?.id
        if (next.audio != previous.audio || next.picture != previous.picture) {
            val target = titleTarget()
            if (state.value.settingsRemembered && target != null) {
                saver.saveTitle(target.first, target.second, next.titleOverrideJson())
            } else if (profileId != null) {
                val blocks = next.titleOverrideJson()
                saver.saveProfile(profileId, blocks)
            }
        }
        if (next.music != previous.music && profileId != null) {
            val music = KinoraJson.encodeToJsonElement(MusicSettings.serializer(), next.music)
            saver.saveProfile(profileId, JsonObject(mapOf("music" to music)))
        }
    }

    /** The show, anime or movie the title's own settings are kept under, null for a song or an extra. */
    private fun titleTarget(): Pair<String, Long>? {
        val session = state.value.session ?: return null
        session.showPreferences?.let { return it.showType to it.showId }
        return if (session.media.mediaType == MediaTypes.MOVIE) MediaTypes.MOVIE to session.media.mediaId else null
    }

    /** The sound chain's settings for a session's audio. A session the server processes keeps only the delay here. */
    private fun soundConfigFor(playSessionId: String?): SoundConfig {
        val audio = state.value.playerSettings.audio
        if (sessionServerAudio != null) return SoundConfig(AudioSettings(delayMs = audio.delayMs))
        return SoundConfig(audio, Leveling.gainDb(audio.leveling, playSessionId?.let(loudness::get)))
    }

    private fun updateSound() = soundProcessor.setConfig(soundConfigFor(audioSessionId ?: state.value.session?.playSessionId))

    /**
     * Puts the audio settings on the player. Passthrough turns off while processing is on and on
     * again once it is off, a downmix that changes the channel count configures the sink again,
     * and a change while Keep surround over ARC is on opens a session with it. allowReprepare is
     * false while a session is about to start, which prepares the player anyway.
     */
    private fun applyAudio(allowReprepare: Boolean) {
        val settings = state.value.playerSettings
        val music = state.value.session?.media?.mediaType == MediaTypes.TRACK
        val wanted = if (music) null else AudioRouting.serverAudioFor(settings, audioRoute)
        if (allowReprepare && state.value.session != null && wanted != sessionServerAudio) scheduleServerAudioSession()
        updateSound()
        val sink = decodeSink
        val decode = AudioRouting.shouldDecode(settings.audio, sessionServerAudio != null)
        var reprepare = false
        if (sink != null && sink.decodeOnly != decode) {
            sink.decodeOnly = decode
            reprepare = if (decode) passthroughActive else player.audioFormat?.sampleMimeType in BITSTREAM_MIMES
        }
        val configured = soundProcessor.configuredOutputChannels
        if (!passthroughActive && configured > 0 && soundProcessor.outputChannelsFor(soundConfigFor(null)) != configured) reprepare = true
        if (reprepare && allowReprepare) reprepare()
        refreshAudioOutput()
    }

    /** Opens a session at the current position once audio changes rest, with the settings Keep surround over ARC sends. */
    private fun scheduleServerAudioSession() {
        serverAudioJob?.cancel()
        serverAudioJob = viewModelScope.launch {
            delay(SERVER_AUDIO_DELAY_MILLIS)
            openSession(state.value.choice, player.currentPosition / 1000.0)
        }
    }

    /** Prepares the player again at the same place, so the renderers read the sink's formats and the effects anew. */
    private fun reprepare() {
        if (player.mediaItemCount == 0 || player.playbackState == Player.STATE_IDLE) return
        val index = player.currentMediaItemIndex
        val position = player.currentPosition
        val playing = player.playWhenReady
        player.stop()
        player.seekTo(index, position)
        player.prepare()
        player.playWhenReady = playing
    }

    private fun refreshAudioOutput() {
        val session = state.value.session ?: return
        val track = session.audioTracks.firstOrNull { it.index == session.selectedAudioIndex } ?: session.audioTracks.singleOrNull()
        val view = AudioRouting.view(
            track,
            player.audioFormat?.sampleMimeType,
            passthroughActive,
            audioRoute,
            audioDecoders,
            sessionServerAudio != null,
        )
        if (view != state.value.audioOutput) state.update { it.copy(audioOutput = view) }
    }

    /**
     * Puts the color settings on the video as effects. The first effect needs the player
     * prepared again, after that they change in place. Songs and listen mode have no picture.
     */
    private fun applyPicture(allowReprepare: Boolean) {
        val current = state.value
        val effects = if (current.isVideo && current.session?.listen != true) PictureLook.effects(current.playerSettings.picture) else emptyList()
        val on = effects.isNotEmpty()
        if (!on && !effectsOn) return
        player.setVideoEffects(effects)
        val turnedOn = on && !effectsOn
        effectsOn = on
        if (turnedOn && allowReprepare) reprepare()
    }

    /** Puts repeat on the player for a song. Repeat every song with nothing queued repeats the one song. */
    private fun applyMusicMode() {
        if (!state.value.isMusic || room != null) return
        val music = state.value.playerSettings.music
        val one = music.repeat == MusicSettings.REPEAT_ONE ||
            (music.repeat == MusicSettings.REPEAT_ALL && state.value.nextItem == null)
        player.repeatMode = if (one) Player.REPEAT_MODE_ONE else Player.REPEAT_MODE_OFF
        state.update { it.copy(loop = one) }
    }

    /**
     * The song after the session's in the queue by the music settings, or the server's next song
     * when the queue does not hold it. advance marks the session's song as heard for the shuffle.
     */
    private fun musicNext(session: PlaybackSession, advance: Boolean): PlaybackNextItem? {
        val entries = playQueue.entries.value.filter { it.mediaType == MediaTypes.TRACK }
        val ids = entries.map { it.mediaId }
        val current = session.media.mediaId
        if (current !in ids) return session.next
        if (ids != musicQueueIds) {
            musicQueueIds = ids
            musicPlayed = setOf(current)
        } else if (advance) {
            musicPlayed = MusicOrder.afterPlaying(ids, musicPlayed, current)
        }
        val music = state.value.playerSettings.music
        val nextId = MusicOrder.next(ids, current, music, musicPlayed, Random::nextInt) ?: return null
        val entry = entries.first { it.mediaId == nextId }
        return PlaybackNextItem(MediaTypes.TRACK, entry.mediaId, entry.title)
    }

    /** Picks the next song again after the repeat or shuffle changed, and drops a queued song that no longer follows. */
    private fun refreshMusicNext() {
        val session = state.value.session ?: return
        if (!state.value.isMusic || room != null) return
        val next = musicNext(session, advance = false)
        if (next == state.value.nextItem) return
        state.update { it.copy(nextItem = next) }
        if (upcoming != null && upcoming?.media?.mediaId != next?.mediaId) {
            val after = player.currentMediaItemIndex + 1
            if (player.mediaItemCount > after) player.removeMediaItems(after, player.mediaItemCount)
            dropUpcoming()
        }
        applyMusicMode()
    }

    /**
     * Starts the crossfade into the queued song once the playing one is within the crossfade of
     * its end. The main player moves on to the next song and fades it in, and [CrossfadeTail]
     * plays the rest of this one fading out.
     */
    private fun maybeCrossfade(session: PlaybackSession, position: Double, duration: Double) {
        val seconds = state.value.playerSettings.music.crossfadeSeconds
        if (!state.value.isMusic || seconds <= 0 || tail != null || room != null || !player.isPlaying) return
        if (player.repeatMode != Player.REPEAT_MODE_OFF || upcoming == null) return
        if (player.mediaItemCount <= player.currentMediaItemIndex + 1) return
        val left = duration - position
        if (left > seconds || left < MIN_CROSSFADE_SECONDS) return
        val server = services.client.server.value ?: return
        tail = CrossfadeTail(
            app,
            viewModelScope,
            session,
            server,
            dataSources,
            player.currentPosition,
            gainPlans[session.playSessionId] ?: GainPlan.NONE,
            soundConfigFor(session.playSessionId),
            player.volume,
            left,
        ) { tail = null }
        crossfadeFactor = 0.0
        applyVolume()
        player.seekToNextMediaItem()
        fadeInJob?.cancel()
        fadeInJob = viewModelScope.launch {
            val steps = (left * 1000 / FADE_STEP_MILLIS).toInt().coerceAtLeast(1)
            for (step in 1..steps) {
                delay(FADE_STEP_MILLIS)
                crossfadeFactor = Crossfade.fadeIn(step.toDouble() / steps).toDouble()
                applyVolume()
            }
            crossfadeFactor = 1.0
            applyVolume()
        }
    }

    /** Ends a crossfade at once, with the next song at full volume. */
    private fun endCrossfade() {
        tail?.release()
        tail = null
        fadeInJob?.cancel()
        fadeInJob = null
        if (crossfadeFactor != 1.0) {
            crossfadeFactor = 1.0
            applyVolume()
        }
    }

    override fun changeAudio(transform: (AudioSettings) -> AudioSettings) {
        val settings = state.value.playerSettings
        val audio = transform(settings.audio).normalized()
        if (audio == settings.audio) return
        val output = state.value.audioOutput
        val throughServer = AudioRouting.serverAudioFor(settings.copy(audio = audio), audioRoute) != null
        if (settings.audio.isOff && !audio.isOff && output.passthrough && !throughServer) {
            val costs = AudioRouting.costs(output)
            if (costs.isNotEmpty()) {
                state.update { it.copy(pendingAudio = PendingAudio(audio, costs, output.offersKeepSurround, output.canDecode)) }
                return
            }
        }
        applySettings(settings.copy(audio = audio))
    }

    override fun confirmAudio() {
        val pending = state.value.pendingAudio ?: return
        applySettings(state.value.playerSettings.copy(audio = pending.audio))
    }

    override fun keepSurroundInstead() {
        val pending = state.value.pendingAudio ?: return
        applySettings(state.value.playerSettings.copy(audio = pending.audio.copy(keepSurroundOverArc = true)))
    }

    override fun cancelAudio() = state.update { it.copy(pendingAudio = null) }

    override fun resetAudio() = applySettings(state.value.playerSettings.copy(audio = AudioSettings()))

    override fun selectEqPreset(preset: String) {
        val bands = EqPresets.bandsOf(preset, state.value.eqPresets) ?: return
        changeAudio { it.copy(eq = EqSettings(preset, bands)) }
    }

    override fun setEqBand(index: Int, gainDb: Double) {
        if (index !in 0 until EqPresets.BAND_COUNT) return
        changeAudio { audio ->
            val bands = audio.eq.normalized().bands.toMutableList().also { it[index] = steppedGain(gainDb) }
            audio.copy(eq = EqSettings(EqPresets.presetFor(bands, state.value.eqPresets), bands))
        }
    }

    /** Saves the bands as a new custom preset named Custom and a number, and picks it. A full list saves nothing. */
    override fun saveEqPreset() {
        val existing = state.value.eqPresets
        val name = EqPresetEdits.nextName(existing)
        val list = EqPresetEdits.withAdded(existing, name, state.value.playerSettings.audio.eq.bands)
        if (list == null) {
            state.update { it.copy(eqStatus = EQ_LIST_FULL) }
            return
        }
        sendEqPresets(list, "The preset could not be saved.") { saved ->
            saved.lastOrNull { it.name == name }?.let { selectEqPreset(it.presetId) }
            "Saved as $name"
        }
    }

    /** Removes a custom preset from the profile. Bands in use stay as they are, as a custom setting. */
    override fun deleteEqPreset(presetId: String) {
        val removed = state.value.eqPresets.firstOrNull { it.presetId == presetId } ?: return
        sendEqPresets(EqPresetEdits.without(state.value.eqPresets, presetId), "The preset could not be removed.") { saved ->
            val audio = state.value.playerSettings.audio
            if (audio.eq.preset == presetId) {
                changeAudio { it.copy(eq = EqSettings(EqPresets.presetFor(it.eq.bands, saved), it.eq.bands)) }
            }
            "Removed ${removed.name}"
        }
    }

    /** Sends the profile's whole preset list and shows the answer, the server's reason when it refuses. */
    private fun sendEqPresets(list: JsonArray, failure: String, onSaved: (List<EqPreset>) -> String) {
        val profileId = profile()?.id
        if (profileId == null) {
            state.update { it.copy(eqStatus = failure) }
            return
        }
        state.update { it.copy(eqStatus = "Saving") }
        viewModelScope.launch {
            val saved = try {
                services.client.api.updateProfile(profileId, JsonObject(mapOf("eqPresets" to list))).eqPresets
            } catch (error: IOException) {
                state.update { it.copy(eqStatus = describeError(error, failure)) }
                return@launch
            }
            state.update { it.copy(eqPresets = saved) }
            val status = onSaved(saved)
            state.update { it.copy(eqStatus = status) }
        }
    }

    override fun changePicture(transform: (PictureSettings) -> PictureSettings) {
        val settings = state.value.playerSettings
        val picture = transform(settings.picture).normalized()
        if (picture != settings.picture) applySettings(settings.copy(picture = picture))
    }

    override fun resetPicture() = applySettings(state.value.playerSettings.copy(picture = PictureSettings()))

    override fun changeMusic(transform: (MusicSettings) -> MusicSettings) {
        val settings = state.value.playerSettings
        val music = transform(settings.music).normalized()
        if (music != settings.music) applySettings(settings.copy(music = music))
    }

    /**
     * Keeps the audio and picture settings with the title, or forgets them. Forgetting goes back
     * to the profile's settings, read fresh from the server.
     */
    override fun setSettingsRemembered(remembered: Boolean) {
        val target = titleTarget() ?: return
        state.update { it.copy(settingsRemembered = remembered) }
        if (remembered) {
            saver.saveTitle(target.first, target.second, state.value.playerSettings.titleOverrideJson())
            return
        }
        saver.forgetTitle(target.first, target.second)
        viewModelScope.launch {
            val profileSettings = try {
                services.client.api.activeProfile().playerSettings
            } catch (_: IOException) {
                return@launch
            }
            val current = state.value.playerSettings
            applySettings(profileSettings.normalized().copy(music = current.music), save = false)
        }
    }

    // Frame step and screenshots

    /** Seeks exactly frames frames on from the frame showing, at the session's frame rate, and pauses. */
    override fun stepFrame(frames: Int) {
        val session = state.value.session ?: return
        if (!state.value.isVideo || frames == 0) return
        endCrossfade()
        if (player.playWhenReady) {
            player.pause()
            room?.userAction(PartyRoom.REASON_PAUSE)
        }
        val fps = FrameStep.fps(session.video?.frameRate)
        val target = FrameStep.targetMs(player.currentPosition, fps, frames)
        player.setSeekParameters(SeekParameters.EXACT)
        seekPlayer(target / 1000.0)
        room?.userAction(PartyRoom.REASON_SEEK)
        val frame = FrameStep.frameAt(target, fps)
        showFeedback(
            Feedback(
                if (frames < 0) Feedback.Kind.REWIND else Feedback.Kind.FORWARD,
                if (frames < 0) "Previous frame" else "Next frame",
                "${formatTimecode(target / 1000.0)} · frame $frame",
            ),
        )
    }

    /** Saves the frame playing now from the original file to the account's screenshots. */
    override fun takeScreenshot(subtitles: Boolean) {
        val session = state.value.session ?: return
        val position = player.currentPosition / 1000.0
        state.update { it.copy(screenshotStatus = "Saving the frame") }
        viewModelScope.launch {
            val status = try {
                val showing = state.value.textSubtitleIndex ?: state.value.burnedSubtitle?.index
                services.playback.screenshot(session.playSessionId, position, subtitles && showing != null, showing)
                "Saved to Screenshots"
            } catch (error: IOException) {
                (error as? ApiException)?.detail ?: "The screenshot could not be saved."
            }
            state.update { it.copy(screenshotStatus = status) }
            showFeedback(Feedback(Feedback.Kind.SCREENSHOT, status, formatTimecode(position)))
        }
    }

    // Remote buttons

    /** Moves the drawn subtitle's delay by deltaMs from a remote button and shows where it is. */
    fun nudgeSubtitleDelayFromRemote(deltaMs: Int) {
        val index = state.value.textSubtitleIndex
        if (index == null) {
            showFeedback(Feedback(Feedback.Kind.CAPTIONS, "No subtitle to move"))
            return
        }
        val offset = if (deltaMs == 0) delays.set(index, 0) else delays.nudge(index, deltaMs)
        showFeedback(Feedback(Feedback.Kind.CAPTIONS, "Subtitle delay", SubtitleOffsets.format(offset)))
    }

    /** One speed step faster or slower from a remote button. */
    fun stepSpeed(direction: Int) {
        if (room != null) return
        setSpeed(if (direction == 0) 1f else PlaybackSpeeds.step(state.value.speed, direction))
    }

    // Bookmarks and clips

    /** Loads the bookmarks of the playing item for the bookmarks page. */
    fun loadBookmarks() {
        val media = state.value.session?.media ?: return
        viewModelScope.launch {
            val list = try {
                services.client.api.bookmarks(media.mediaType, media.mediaId)
            } catch (_: IOException) {
                emptyList()
            }
            if (state.value.session?.media == media) state.update { it.copy(bookmarks = list.sortedBy(Bookmark::position)) }
        }
    }

    /**
     * Reads the lyrics of the track playing now, unless they are already held for it. A track
     * the server cannot read lyrics for shows as one without lyrics.
     */
    fun loadLyrics() {
        val media = state.value.session?.media?.takeIf { it.mediaType == MediaTypes.TRACK } ?: return
        if (state.value.lyricsTrackId == media.mediaId) return
        state.update { it.copy(lyrics = null, lyricsTrackId = media.mediaId) }
        viewModelScope.launch {
            val lyrics = try {
                services.client.api.trackLyrics(media.mediaId)
            } catch (_: IOException) {
                TrackLyrics()
            }
            if (state.value.lyricsTrackId == media.mediaId) state.update { it.copy(lyrics = lyrics) }
        }
    }

    /** Saves the moment playing now as a bookmark. */
    override fun addBookmark() {
        val media = state.value.session?.media ?: return
        val position = player.currentPosition / 1000.0
        viewModelScope.launch {
            try {
                val saved = services.client.api.addBookmark(BookmarkCreate(media.mediaType, media.mediaId, position))
                state.update { current ->
                    current.copy(bookmarks = (current.bookmarks.orEmpty() + saved).sortedBy(Bookmark::position))
                }
                showFeedback(Feedback(Feedback.Kind.BOOKMARK, "Bookmarked", formatTimecode(position)))
            } catch (_: IOException) {
                showFeedback(Feedback(Feedback.Kind.BOOKMARK, "The bookmark could not be saved"))
            }
        }
    }

    override fun removeBookmark(bookmark: Bookmark) {
        viewModelScope.launch {
            try {
                services.client.api.deleteBookmark(bookmark.id)
                state.update { current -> current.copy(bookmarks = current.bookmarks?.filterNot { it.id == bookmark.id }) }
            } catch (_: IOException) {
                showFeedback(Feedback(Feedback.Kind.BOOKMARK, "The bookmark could not be removed"))
            }
        }
    }

    /** Asks the server how long a clip this account may cut, for the clip page. */
    fun loadClipLimits() {
        if (state.value.clipMaxSeconds != null) return
        viewModelScope.launch {
            val max = try {
                services.client.api.clips().let { if (it.canCreate) it.maxSeconds else 0 }
            } catch (_: IOException) {
                null
            }
            state.update { it.copy(clipMaxSeconds = max, clipStatus = if (max == null) "Clips could not be loaded." else it.clipStatus) }
        }
    }

    override fun setClipAnchor(endsHere: Boolean) = state.update { it.copy(clipEndsHere = endsHere) }

    /** The start and length of a clip of the given seconds around the moment playing now. */
    override fun clipSpan(seconds: Int): Pair<Double, Double> {
        val current = state.value
        return clipSpan(player.currentPosition / 1000.0, seconds, current.clipEndsHere, time.value.duration)
    }

    /** Cuts a clip and follows it until the server has made it. */
    override fun createClip(seconds: Int) {
        val session = state.value.session ?: return
        if (clipJob?.isActive == true) return
        val (start, length) = clipSpan(seconds)
        state.update { it.copy(clipStatus = "Cutting the clip") }
        clipJob = viewModelScope.launch {
            try {
                var clip = services.client.api.createClip(
                    ClipCreate(session.media.mediaType, session.media.mediaId, start, length, session.fileId),
                )
                while (clip.queued) {
                    state.update { it.copy(clipStatus = "Cutting the clip, ${(clip.progress * 100).toInt()}%") }
                    delay(CLIP_POLL_MILLIS)
                    clip = services.client.api.clip(clip.id)
                }
                val status = if (clip.ready) "The clip is ready. It is on the Clips page." else clip.error ?: "The clip could not be cut."
                state.update { it.copy(clipStatus = status) }
            } catch (error: IOException) {
                state.update { it.copy(clipStatus = (error as? ApiException)?.detail ?: "The clip could not be cut.") }
            }
        }
    }

    /** Plays the next item now, from the menu or the dialog after the end. */
    override fun playNext() {
        val next = state.value.nextItem ?: return
        services.streak.reset()
        load(next.mediaType, next.mediaId, null)
    }

    // Tracks

    override fun selectAudio(index: Int) {
        val session = state.value.session ?: return
        session.audioTracks.firstOrNull { it.index == index }?.language?.let { remember(ShowPreferencesUpdate(audioLanguage = it)) }
        changeStream(StreamChoice(audioIndex = index))
    }

    override fun selectSubtitle(index: Int?) {
        val session = state.value.session ?: return
        val chosen = index?.let { wanted -> session.subtitleTracks.firstOrNull { it.index == wanted } }
        subtitlePick = SubtitlePick.of(session, chosen)
        if (index == null) {
            remember(ShowPreferencesUpdate(subtitle = ShowSubtitleChoice(enabled = false)))
        } else if (chosen?.language != null) {
            remember(ShowPreferencesUpdate(subtitle = ShowSubtitleChoice(true, chosen.language, chosen.forced, chosen.hearingImpaired)))
        }
        if (chosen != null && !chosen.drawnByPlayer) {
            changeStream(StreamChoice())
            return
        }
        if (state.value.burnedSubtitle != null) {
            // The picture carries the current subtitle, so a clean stream is needed.
            changeStream(StreamChoice())
            return
        }
        state.update { it.copy(textSubtitleIndex = chosen?.index) }
        loadSubtitle()
        services.presence.notifyChanged(presenceSource)
    }

    /** Caps the stream at a height, null for the original. */
    override fun selectQuality(maxHeight: Int?) {
        onQualityPicked(maxHeight)
        state.update { it.copy(pinnedVariant = null) }
        if (maxHeight == null) {
            openSession(state.value.choice.copy(maxHeight = null), player.currentPosition / 1000.0)
        } else {
            changeStream(StreamChoice(maxHeight = maxHeight))
        }
    }

    /** Pins one variant of an adaptive stream, null for automatic. */
    override fun selectVariant(trackIndex: Int?) {
        onQualityPicked(trackIndex?.let { index -> state.value.variants.firstOrNull { it.trackIndex == index }?.height })
        state.update { it.copy(pinnedVariant = trackIndex) }
        applyTrackSelection(player.currentTracks)
    }

    /** HDR mode for this session in place of the profile's, null to follow the profile. */
    override fun selectHdrMode(mode: String?) {
        openSession(state.value.choice.copy(hdrMode = mode), player.currentPosition / 1000.0)
    }

    /** Plays another file of the item at the same position, the web version picker. The audio choice belongs to the old file. */
    override fun selectVersion(fileId: Long) {
        if (state.value.session?.fileId == fileId) return
        item = item.copy(fileId = fileId)
        val choice = state.value.choice.copy(audioIndex = null)
        openSession(choice, player.currentPosition / 1000.0, rememberVersion = true)
    }

    // Stats overlay

    override fun setStatsOpen(open: Boolean) {
        followStats(open)
        services.reportScope.launch { services.settings.setStatsOverlay(open) }
    }

    /** Reads the TV's own figures every LOCAL_REFRESH_MILLIS and the server's every SERVER_REFRESH_MILLIS while the overlay shows. */
    private fun followStats(open: Boolean) {
        statsJob?.cancel()
        statsJob = null
        state.update { it.copy(statsOpen = open, stats = StatsView()) }
        if (!open) return
        statsJob = viewModelScope.launch {
            launch {
                while (isActive) {
                    readServerStats()
                    delay(PlayerStats.SERVER_REFRESH_MILLIS)
                }
            }
            while (isActive) {
                readLocalStats()
                delay(PlayerStats.LOCAL_REFRESH_MILLIS)
            }
        }
    }

    private suspend fun readServerStats() {
        val id = state.value.session?.playSessionId ?: return
        val stats = try {
            services.playback.sessionStats(id)
        } catch (_: IOException) {
            return
        }
        state.update { it.copy(stats = it.stats.copy(stats = stats)) }
    }

    private fun readLocalStats() {
        val format = player.videoFormat
        val counters = player.videoDecoderCounters?.also { it.ensureUpdated() }
        val local = LocalStats(
            width = format?.width?.takeIf { it > 0 } ?: 0,
            height = format?.height?.takeIf { it > 0 } ?: 0,
            dropped = counters?.droppedBufferCount,
            rendered = counters?.renderedOutputBufferCount,
            bufferSeconds = ((player.bufferedPosition - player.currentPosition) / 1000.0).coerceAtLeast(0.0),
            throughput = bandwidth,
        )
        val playingBitrate = format?.bitrate?.takeIf { it > 0 }?.toLong()
        state.update { it.copy(stats = it.stats.copy(local = local, history = it.stats.history.add(local), playingBitrate = playingBitrate)) }
    }

    // Online subtitles and sync

    override fun searchSubtitles(language: String?) {
        val media = state.value.session?.media ?: return
        val code = language ?: SubtitleLanguages.searchCode(profile()?.subtitleLanguage)
        subtitleTools.search(media.mediaType, media.mediaId, code)
    }

    override fun downloadSubtitle(result: SubtitleSearchResult) {
        val session = state.value.session ?: return
        subtitleTools.download(session.media.mediaType, session.media.mediaId, result, session.playSessionId)
    }

    override fun syncSubtitle() {
        val session = state.value.session ?: return
        val index = state.value.textSubtitleIndex ?: return
        val target = OffsetTarget(session.media.mediaType, session.media.mediaId, session.fileId, session.playSessionId)
        subtitleTools.startSync(session.media.mediaType, target, index)
    }

    /** A downloaded or aligned track joins the session's list and shows. */
    private fun addSubtitleTrack(track: PlaybackSubtitleTrack) {
        val session = state.value.session ?: return
        val tracks = session.subtitleTracks.filterNot { it.index == track.index } + track
        // A track that replaces the loaded one under the same index is read again.
        if (state.value.subtitle?.trackIndex == track.index) loadedFileKey = null
        state.update { it.copy(session = session.copy(subtitleTracks = tracks)) }
        selectSubtitle(track.index)
    }

    override fun setShowAutoplay(autoplay: Boolean) {
        val prefs = state.value.session?.showPreferences ?: return
        autoplayChoice = "${prefs.showType}:${prefs.showId}" to autoplay
        state.update { it.copy(showAutoplay = autoplay) }
        flow.setAutoplay(autoplay)
        remember(ShowPreferencesUpdate(autoplayNext = autoplay))
    }

    private fun remember(update: ShowPreferencesUpdate) {
        val prefs = state.value.session?.showPreferences ?: return
        services.reportScope.launch {
            try {
                services.playback.saveShowPreferences(prefs.showType, prefs.showId, update)
            } catch (_: IOException) {
                // The choice applies to this session even when it could not be saved.
            }
        }
    }

    // Subtitles

    /** Loads the subtitle the player draws, or clears it when the chosen track is off or burned in. */
    private fun loadSubtitle() {
        val current = state.value
        val session = current.session ?: return
        val track = current.textSubtitleIndex?.let { wanted -> session.subtitleTracks.firstOrNull { it.index == wanted } }
        val loaded = current.subtitle
        if (track != null && loaded?.trackIndex == track.index && sameFiles(session)) {
            syncSubtitleOffset()
            return
        }
        subtitleJob?.cancel()
        loaded?.release()
        state.update { it.copy(subtitle = null, subtitleLoading = track != null) }
        syncSubtitleOffset()
        val server = services.client.server.value
        if (track == null || server == null) return
        subtitleJob = viewModelScope.launch {
            val result = try {
                subtitleLoader.load(track, server, session.fonts)
            } catch (_: IOException) {
                null
            }
            if (state.value.session?.playSessionId != session.playSessionId || state.value.textSubtitleIndex != track.index) {
                result?.release()
                return@launch
            }
            loadedFileKey = fileKey(session)
            state.update { it.copy(subtitle = result, subtitleLoading = false) }
        }
    }

    /** Shows a second text subtitle along the top, null for none. */
    override fun selectSecondSubtitle(index: Int?) {
        state.update { it.copy(secondSubtitleIndex = index) }
        loadSecondSubtitle()
    }

    /** Loads the second subtitle's WebVTT, or clears it when it is off or not in this session. */
    private fun loadSecondSubtitle() {
        val current = state.value
        val session = current.session ?: return
        val track = current.secondSubtitleIndex?.let { wanted ->
            session.subtitleTracks.firstOrNull { it.index == wanted && it.textUrl != null }
        }
        if (track != null && current.secondSubtitle?.trackIndex == track.index && sameFiles(session)) return
        secondJob?.cancel()
        state.update { it.copy(secondSubtitle = null) }
        val server = services.client.server.value
        if (track == null || server == null) return
        secondJob = viewModelScope.launch {
            val result = try {
                subtitleLoader.loadText(track, server)
            } catch (_: IOException) {
                null
            }
            if (state.value.session?.playSessionId != session.playSessionId || state.value.secondSubtitleIndex != track.index) return@launch
            state.update { it.copy(secondSubtitle = result) }
        }
    }

    private fun fileKey(session: PlaybackSession) = "${session.media.mediaType}:${session.media.mediaId}:${session.fileId}"

    /** A new session of the same file keeps the loaded subtitle, since its tracks are the same. */
    private fun sameFiles(session: PlaybackSession) = loadedFileKey == fileKey(session)

    /** Reads the delays mesh members use for this release. A failed read leaves the delay page without them. */
    private fun loadMeshOffsets(session: PlaybackSession) {
        if (session.subtitleTracks.none { it.trackKey != null }) return
        viewModelScope.launch {
            val found = try {
                services.playback.meshSubtitleOffsets(session.playSessionId).tracks
            } catch (_: IOException) {
                return@launch
            }
            state.update { if (it.session?.playSessionId == session.playSessionId) it.copy(meshOffsets = found) else it }
        }
    }

    private fun syncSubtitleOffset() {
        val index = state.value.textSubtitleIndex
        val offset = index?.let(delays::offsetOf) ?: 0
        state.update { it.copy(subtitleOffsetMs = offset, subtitleOffsetError = delays.error) }
    }

    /** Moves the delay of the drawn subtitle by deltaMs. Positive values show the text later. */
    override fun nudgeSubtitleDelay(deltaMs: Int) {
        val index = state.value.textSubtitleIndex ?: return
        delays.nudge(index, deltaMs)
    }

    override fun resetSubtitleDelay() = setSubtitleDelay(0)

    override fun setSubtitleDelay(offsetMs: Int) {
        val index = state.value.textSubtitleIndex ?: return
        delays.set(index, offsetMs)
    }

    /**
     * Shows the chosen subtitle and hides the rest, plays the audio track the server picked
     * when the file carries several, and pins a video variant when one is chosen.
     */
    private fun applyTrackSelection(tracks: Tracks) {
        val current = state.value
        val session = current.session ?: return
        val builder = player.trackSelectionParameters.buildUpon()
        // Subtitles draw in SubtitleOverlay, so Media3 renders no text track of its own.
        builder.clearOverridesOfType(C.TRACK_TYPE_TEXT).setTrackTypeDisabled(C.TRACK_TYPE_TEXT, true)
        // A file played as it is holds every audio track in the order the server lists them.
        val audioGroups = tracks.groups.filter { it.type == C.TRACK_TYPE_AUDIO }
        val audioOrdinal = session.audioTracks.indexOfFirst { it.index == session.selectedAudioIndex }
        builder.clearOverridesOfType(C.TRACK_TYPE_AUDIO)
        if (audioOrdinal >= 0 && audioGroups.size == session.audioTracks.size && audioGroups.size > 1) {
            builder.setOverrideForType(TrackSelectionOverride(audioGroups[audioOrdinal].mediaTrackGroup, 0))
        }
        val videoGroup = tracks.groups.firstOrNull { it.type == C.TRACK_TYPE_VIDEO }
        builder.clearOverridesOfType(C.TRACK_TYPE_VIDEO)
        val pinned = current.pinnedVariant
        if (videoGroup != null && pinned != null && pinned < videoGroup.length) {
            builder.setOverrideForType(TrackSelectionOverride(videoGroup.mediaTrackGroup, pinned))
        }
        val parameters = builder.build()
        if (parameters != player.trackSelectionParameters) player.trackSelectionParameters = parameters
        val variants = if (videoGroup != null && videoGroup.length > 1) {
            (0 until videoGroup.length).map { index ->
                val format = videoGroup.getTrackFormat(index)
                VideoVariant(index, format.height.takeIf { it > 0 }, format.bitrate.takeIf { it > 0 })
            }
        } else {
            emptyList()
        }
        if (variants != current.variants) state.update { it.copy(variants = variants) }
    }

    // Episode flow

    fun skipMarker() {
        flow.skip()?.let {
            run(listOf(it))
            room?.userAction(PartyRoom.REASON_SEEK)
        }
    }

    fun playNextNow() {
        val next = state.value.nextItem
        if (state.value.isMusic && next != null) {
            services.streak.reset()
            load(next.mediaType, next.mediaId, null)
            return
        }
        run(flow.playNow())
    }

    fun cancelNext() {
        flow.cancelNext()
        state.update { it.copy(flow = flow.state) }
        services.presence.notifyChanged(presenceSource)
    }

    fun keepWatching() = run(flow.keepWatching())

    fun dismissStillWatching() {
        flow.dismissStillWatching()
        state.update { it.copy(flow = flow.state) }
    }

    fun requestExit() = state.update { it.copy(exit = true) }

    private fun run(actions: List<FlowAction>) {
        for (action in actions) {
            when (action) {
                is FlowAction.Seek -> seekPlayer(action.seconds)
                is FlowAction.PlayNext -> load(action.item.mediaType, action.item.mediaId, null)
                FlowAction.Pause -> player.pause()
            }
        }
        state.update { it.copy(flow = flow.state) }
        services.presence.notifyChanged(presenceSource)
    }

    private suspend fun positionLoop() {
        while (viewModelScope.isActive) {
            delay(POSITION_TICK_MILLIS)
            val session = state.value.session ?: continue
            val position = player.currentPosition / 1000.0
            val duration = player.duration.takeIf { it != C.TIME_UNSET && it > 0 }?.let { it / 1000.0 } ?: session.duration
            // A part that ends goes on with the next part, so the item has not ended.
            val ended = player.playbackState == Player.STATE_ENDED && session.nextPartFileId == null
            reportedPosition = position
            reportedPaused = !player.playWhenReady || ended
            val actions = flow.update(position, duration, player.isPlaying, ended)
            time.update { it.copy(position = position, duration = duration, buffered = player.bufferedPosition / 1000.0) }
            state.update {
                it.copy(
                    playingHeight = player.videoFormat?.height?.takeIf { height -> height > 0 },
                    flow = flow.state,
                )
            }
            if (actions.isNotEmpty()) run(actions)
            maybeCrossfade(session, position, duration)
            replayReactions(position)
            tickSleep(session, position, duration)
            if (state.value.isMusic && duration > 0 && duration - position <= PREFETCH_LEAD_SECONDS) prefetchNext(session)
            services.presence.notifyChanged(presenceSource)
        }
    }

    /** Floats the stored reactions playback just passed, while the replay is on outside a party. */
    private fun replayReactions(position: Double) {
        val current = state.value
        if (room == null && current.reactionReplay && current.cinema == null) {
            ReactionReplay.due(current.storedReactions, replayPosition, position).forEach {
                reactionEvents.tryEmit(PartyReaction(it.kind, it.position))
            }
        }
        replayPosition = position
    }

    private suspend fun countdownLoop() {
        while (viewModelScope.isActive) {
            delay(COUNTDOWN_TICK_MILLIS)
            val actions = flow.tick()
            if (actions.isNotEmpty()) {
                run(actions)
            } else if (flow.state != state.value.flow) {
                state.update { it.copy(flow = flow.state) }
                services.presence.notifyChanged(presenceSource)
            }
        }
    }

    /**
     * The app left the screen. Playback pauses and the position is saved. A watch party stops
     * steering this player, so the party playing on does not start it again in the background.
     */
    fun onHidden() {
        hidden = true
        room?.detach()
        // Pausing a playing video reports the position already.
        val wasPlaying = player.playWhenReady
        player.pause()
        if (!wasPlaying) reporter?.onHidden()
    }

    /** The app is on screen again. A watch party takes the player back to its position and play state. */
    fun onShown() {
        if (!hidden) return
        hidden = false
        room?.attach(partyPlayer)
    }

    override fun onCleared() {
        SheetCache.clear()
        endCrossfade()
        statsJob?.cancel()
        partialJob?.cancel()
        room?.stop()
        room = null
        dropUpcoming()
        reporter?.stop()
        reporter = null
        reconnect.cancel()
        health?.stop()
        health = null
        subtitleJob?.cancel()
        secondJob?.cancel()
        state.value.subtitle?.release()
        player.release()
        services.client.setPlayerOpen(false)
    }

    // Remote control

    private val remoteControls = object : RemotePlayerControls {
        override val playingItem: Pair<String, Long>?
            get() = state.value.session?.media?.let { it.mediaType to it.mediaId }
        override val nextItem: PlaybackNextItem? get() = state.value.nextItem
        override val volume: Double get() = state.value.volume
        override val muted: Boolean get() = state.value.muted

        override fun play() = this@PlayerViewModel.play()

        override fun pause() = this@PlayerViewModel.pause()

        override fun seek(seconds: Double) = remoteSeek(seconds)

        override fun stop() = requestExit()

        override fun playNext(item: PlaybackNextItem) {
            services.streak.reset()
            load(item.mediaType, item.mediaId, null)
        }

        override fun setVolume(volume: Double, muted: Boolean) = this@PlayerViewModel.setVolume(volume, muted)

        override fun selectAudio(index: Int) = this@PlayerViewModel.selectAudio(index)

        override fun selectSubtitle(index: Int?) = this@PlayerViewModel.selectSubtitle(index)

        override fun cancelNext() = this@PlayerViewModel.cancelNext()

        override fun load(mediaType: String, mediaId: Long, position: Double?) = this@PlayerViewModel.load(mediaType, mediaId, position)
    }

    private fun remoteState(): RemoteState {
        val current = state.value
        val session = current.session ?: return RemoteState.IDLE
        val flowState = current.flow
        val times = time.value
        return RemoteState(
            playing = !current.ended,
            mediaType = session.media.mediaType,
            mediaId = session.media.mediaId,
            title = session.media.title,
            position = times.position,
            duration = times.duration,
            paused = !current.playing,
            volume = current.volume,
            muted = current.muted,
            subtitle = session.media.subtitle,
            imageUrl = session.media.backdropUrl ?: session.media.posterUrl,
            audioTracks = session.audioTracks.mapIndexed { position, track ->
                RemoteTrack(track.index, TrackLabels.audio(track, position))
            },
            subtitleTracks = session.subtitleTracks.mapIndexed { position, track ->
                RemoteTrack(track.index, TrackLabels.subtitle(track, position))
            },
            audioIndex = session.selectedAudioIndex,
            subtitleIndex = current.burnedSubtitle?.index ?: current.textSubtitleIndex,
            next = current.nextItem?.let { RemoteNextItem(it.mediaType, it.mediaId, it.title) },
            skip = flowState.skipMarker?.let { RemoteSkip(it.kind, it.end) },
            upNext = flowState.upNext?.let { RemoteUpNext(it.title, current.upNextImage, flowState.upNextSeconds) },
        )
    }

    private inner class PlayerEvents : Player.Listener {
        override fun onIsPlayingChanged(isPlaying: Boolean) {
            state.update { it.copy(playing = isPlaying, sleepNotice = it.sleepNotice && !isPlaying) }
            services.presence.notifyChanged(presenceSource)
        }

        override fun onPlayWhenReadyChanged(playWhenReady: Boolean, reason: Int) {
            reportedPaused = !playWhenReady
            state.update { it.copy(paused = !playWhenReady) }
            // Unplugged headphones and another app taking the sound pause for the viewer, so the party hears of it too.
            if (!playWhenReady && reason in SYSTEM_PAUSES) room?.userAction(PartyRoom.REASON_PAUSE)
            if (!playWhenReady) reporter?.onPaused(ended = player.playbackState == Player.STATE_ENDED)
            if (!playWhenReady) health?.onSettled()
        }

        override fun onPlaybackStateChanged(playbackState: Int) {
            val playSessionId = state.value.session?.playSessionId
            if (playbackState == Player.STATE_READY && room != null && playSessionId != null && partyReadyFor != playSessionId) {
                partyReadyFor = playSessionId
                room?.onPlayerReady()
            }
            val ended = playbackState == Player.STATE_ENDED
            state.update {
                it.copy(
                    buffering = playbackState == Player.STATE_BUFFERING,
                    loading = if (playbackState == Player.STATE_READY || ended) false else it.loading,
                    ended = ended,
                )
            }
            if (playbackState == Player.STATE_BUFFERING && player.playWhenReady) {
                health?.onBuffering { time.value.position }
            } else {
                health?.onSettled()
            }
            // An episode in parts goes on with its next part instead of ending, the same as the web player.
            val nextPart = state.value.session?.nextPartFileId
            if (ended && nextPart != null) {
                item = item.copy(fileId = nextPart)
                openSession(state.value.choice, 0.0)
                return
            }
            if (ended) {
                reportedPaused = true
                reporter?.onEnded()
                // In a watch party the server moves on to what plays next, or counts down to the party's end.
                state.value.session?.media?.let { media -> room?.itemFinished(media.mediaType, media.mediaId) }
                // A song whose follower could not be queued in time still leads to the next one.
                val next = state.value.nextItem
                if (state.value.isMusic && room == null && next != null) {
                    load(next.mediaType, next.mediaId, null)
                    return
                }
                val actions = flow.update(time.value.position, time.value.duration, false, true)
                run(actions)
            }
        }

        override fun onPositionDiscontinuity(oldPosition: Player.PositionInfo, newPosition: Player.PositionInfo, reason: Int) {
            if (reason == Player.DISCONTINUITY_REASON_SEEK) {
                reportedPosition = newPosition.positionMs / 1000.0
                reporter?.onSeeked()
                health?.onSeeked()
            }
        }

        override fun onTracksChanged(tracks: Tracks) = applyTrackSelection(tracks)

        override fun onVideoSizeChanged(videoSize: VideoSize) {
            val aspect = if (videoSize.height > 0) videoSize.width * videoSize.pixelWidthHeightRatio / videoSize.height else 0f
            if (aspect != state.value.videoAspect) state.update { it.copy(videoAspect = aspect) }
        }

        override fun onMediaItemTransition(mediaItem: MediaItem?, reason: Int) {
            val next = upcoming ?: return
            if (mediaItem?.mediaId != next.playSessionId) return
            upcoming = null
            promote(next)
        }

        override fun onPlayerError(error: PlaybackException) {
            if (recoverStream(error) || recoverAudio(error)) return
            FileHealthKinds.of(error)?.let { health?.onProblem(it, time.value.position, error.errorCodeName) }
            showError("This TV could not play the stream. ${error.errorCodeName}")
        }
    }

    /** Switches the ReplayGain plan when the decoder starts on the next song of the playlist. */
    private inner class GainSwitcher : AnalyticsListener {
        override fun onAudioInputFormatChanged(
            eventTime: AnalyticsListener.EventTime,
            format: Format,
            decoderReuseEvaluation: DecoderReuseEvaluation?,
        ) {
            val timeline = eventTime.timeline
            if (eventTime.windowIndex !in 0 until timeline.windowCount) return
            val id = timeline.getWindow(eventTime.windowIndex, Timeline.Window()).mediaItem.mediaId
            audioSessionId = id
            gainProcessor.setPlan(gainPlans[id] ?: GainPlan.NONE)
            updateSound()
            refreshAudioOutput()
        }
    }

    /** Notes whether the audio track the sink opened carries decoded sound or passes through. */
    private inner class AudioRouteListener : AnalyticsListener {
        override fun onAudioTrackInitialized(eventTime: AnalyticsListener.EventTime, audioTrackConfig: AudioSink.AudioTrackConfig) {
            passthroughActive = !Util.isEncodingLinearPcm(audioTrackConfig.encoding)
            refreshAudioOutput()
        }
    }

    /** Hears of the input an audio decoder rejects, which ExoPlayer skips without failing. */
    private inner class AudioFailureListener : AnalyticsListener {
        override fun onAudioCodecError(eventTime: AnalyticsListener.EventTime, audioCodecError: Exception) {
            val session = state.value.session ?: return
            val codec = DeviceProbe.audioCodecName(player.audioFormat?.sampleMimeType)
            followAudioFallback(audioFallback.onDecoderRestart(session.playSessionId, codec))
        }
    }

    /** Keeps ExoPlayer's estimate of the network's speed for the stats overlay. */
    private inner class BandwidthListener : AnalyticsListener {
        override fun onBandwidthEstimate(
            eventTime: AnalyticsListener.EventTime,
            totalLoadTimeMs: Int,
            totalBytesLoaded: Long,
            bitrateEstimate: Long,
        ) {
            bandwidth = bitrateEstimate.takeIf { it > 0 }
        }
    }

    companion object {
        const val FEEDBACK_MILLIS = 800L
        private const val REACTION_BUFFER = 16
        private const val GONE = 410
        private const val CONFLICT = 409

        /** How often a session on a downloading release asks whether the import finished, the same as the web player. */
        const val PARTIAL_STATUS_MILLIS = 10_000L
        private const val RENEW_INTERVAL_MILLIS = 60_000L

        /** The player errors of a stream that stopped loading, which a new session may continue. */
        val STREAM_ERRORS = setOf(
            PlaybackException.ERROR_CODE_IO_UNSPECIFIED,
            PlaybackException.ERROR_CODE_IO_NETWORK_CONNECTION_FAILED,
            PlaybackException.ERROR_CODE_IO_NETWORK_CONNECTION_TIMEOUT,
            PlaybackException.ERROR_CODE_IO_BAD_HTTP_STATUS,
        )

        /** What the server converts to when it applies the audio settings itself. */
        private const val SERVER_AUDIO_CODEC = "ac3"

        /** Why ExoPlayer pauses on its own. */
        private val SYSTEM_PAUSES = setOf(
            Player.PLAY_WHEN_READY_CHANGE_REASON_AUDIO_FOCUS_LOSS,
            Player.PLAY_WHEN_READY_CHANGE_REASON_AUDIO_BECOMING_NOISY,
        )

        /** The next song's session opens this long before the playing one ends. */
        const val PREFETCH_LEAD_SECONDS = 30.0
        private const val POSITION_TICK_MILLIS = 250L
        private const val COUNTDOWN_TICK_MILLIS = 1000L
        private const val CLIP_POLL_MILLIS = 2000L

        /** The speeds of the speed page, a quarter apart from 0.25 to 3, the same as the web player. */
        val SPEEDS = PlaybackSpeeds.ALL

        /** Clip lengths in seconds the clip page offers, up to the account's limit. */
        val CLIP_LENGTHS = listOf(5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 300, 600)

        fun speedLabel(speed: Float): String = PlaybackSpeeds.label(speed)

        /** How far a press of the remote's subtitle delay buttons moves the subtitle. */
        const val DELAY_KEY_STEP_MS = 100

        /** How long audio changes rest before a Keep surround over ARC session opens with them. */
        private const val SERVER_AUDIO_DELAY_MILLIS = 1200L

        /** The shortest end of a song worth a crossfade. */
        private const val MIN_CROSSFADE_SECONDS = 1.0
        /** Audio formats a sink can pass through as a bitstream, the ones decoding replaces. */
        private val BITSTREAM_MIMES = setOf(
            MimeTypes.AUDIO_AC3,
            MimeTypes.AUDIO_E_AC3,
            MimeTypes.AUDIO_E_AC3_JOC,
            MimeTypes.AUDIO_AC4,
            MimeTypes.AUDIO_DTS,
            MimeTypes.AUDIO_DTS_HD,
            MimeTypes.AUDIO_TRUEHD,
        )
        /** Shown when a save would pass the server's preset limit. */
        val EQ_LIST_FULL = "The list is full at ${EqPresets.MAX_CUSTOM} presets. Remove one first."

        private const val FADE_STEP_MILLIS = 50L

        /**
         * Where a clip starts and how long it runs. It ends or starts at the moment and stays
         * inside the item, the same rule as the web clip panel.
         */
        fun clipSpan(position: Double, seconds: Int, endsHere: Boolean, duration: Double): Pair<Double, Double> {
            val end = if (duration > 0) duration else position + seconds
            val wanted = if (endsHere) position - seconds else position
            val start = wanted.coerceAtMost((end - seconds).coerceAtLeast(0.0)).coerceAtLeast(0.0)
            return start to minOf(seconds.toDouble(), end - start)
        }

        /**
         * Whether the play button pauses. That is while the video plays or loads, and while a dropped
         * stream reconnects. A finished, failed or interrupted video plays instead.
         */
        fun pausesOnToggle(player: Player, reconnecting: Boolean): Boolean =
            player.playWhenReady &&
                player.playbackSuppressionReason == Player.PLAYBACK_SUPPRESSION_REASON_NONE &&
                player.playbackState != Player.STATE_ENDED &&
                (player.playbackState != Player.STATE_IDLE || reconnecting)

        /** A plain message for a failed session request, the same words as the web player. */
        fun describePlaybackError(error: IOException): String {
            if (StreamReconnect.isServerUnreachable(error)) return StreamReconnect.UNREACHABLE_MESSAGE
            if (error is ApiException) {
                return when (error.status) {
                    403 -> error.detail ?: "Your account does not have permission to play this."
                    409 -> "The server is busy converting other streams. Try again in a moment."
                    404 -> "There is no playable file for this item."
                    410 -> "This playback session has ended. Start it again to keep watching."
                    else -> error.detail ?: "Playback could not start."
                }
            }
            return "Playback could not start."
        }
    }
}
