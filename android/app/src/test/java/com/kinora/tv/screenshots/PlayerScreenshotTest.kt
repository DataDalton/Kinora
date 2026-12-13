package com.kinora.tv.screenshots

import android.app.Application
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performKeyInput
import androidx.compose.ui.test.pressKey
import androidx.compose.ui.unit.dp
import coil3.SingletonImageLoader
import com.github.takahirom.roborazzi.captureRoboImage
import com.kinora.tv.core.model.ArrivingEntry
import com.kinora.tv.core.model.ArrivingEpisode
import com.kinora.tv.core.model.ArrivingList
import com.kinora.tv.core.model.Bookmark
import com.kinora.tv.core.model.CinemaTrailer
import com.kinora.tv.core.model.LyricsLine
import com.kinora.tv.core.model.PartialReadiness
import com.kinora.tv.core.model.PartyChatMessage
import com.kinora.tv.core.model.PartyClosing
import com.kinora.tv.core.model.PartyInfo
import com.kinora.tv.core.model.PartyInviteLink
import com.kinora.tv.core.model.PartyItemCard
import com.kinora.tv.core.model.PartyMe
import com.kinora.tv.core.model.PartyMember
import com.kinora.tv.core.model.PartyQueueItem
import com.kinora.tv.core.model.PartyQueueView
import com.kinora.tv.core.model.PartyReaction
import com.kinora.tv.core.model.PartyRules
import com.kinora.tv.core.model.PartyState
import com.kinora.tv.core.model.PlaybackAudioTrack
import com.kinora.tv.core.model.PlaybackChapter
import com.kinora.tv.core.model.PlaybackMediaInfo
import com.kinora.tv.core.model.PlaybackNextItem
import com.kinora.tv.core.model.PlaybackSession
import com.kinora.tv.core.model.PlaybackSessionStats
import com.kinora.tv.core.model.PlaybackSubtitleTrack
import com.kinora.tv.core.model.PlaybackVersion
import com.kinora.tv.core.model.PlaybackVideoInfo
import com.kinora.tv.core.model.StatsOutput
import com.kinora.tv.core.model.StatsSourceVideo
import com.kinora.tv.core.model.StoredReaction
import com.kinora.tv.core.model.SubtitleSearchResult
import com.kinora.tv.core.model.TrackLyrics
import com.kinora.tv.core.model.ViewerProfile
import com.kinora.tv.core.party.PartyRoomView
import com.kinora.tv.core.playback.SubtitleSyncJob
import com.kinora.tv.core.playback.SyncState
import com.kinora.tv.player.ArrivingBanner
import com.kinora.tv.player.CinemaPreroll
import com.kinora.tv.player.ControlsBar
import com.kinora.tv.player.EpisodeChoice
import com.kinora.tv.player.HostLeaveDialog
import com.kinora.tv.player.LocalStats
import com.kinora.tv.player.MenuPage
import com.kinora.tv.player.PartyClosingBanner
import com.kinora.tv.player.PartyOverlay
import com.kinora.tv.player.PartyPanelState
import com.kinora.tv.player.PartyStartState
import com.kinora.tv.player.PlayerMenuActions
import com.kinora.tv.player.PlayerPagePanel
import com.kinora.tv.player.PlayerUiState
import com.kinora.tv.player.PlayerViewModel
import com.kinora.tv.player.ReplayOverlay
import com.kinora.tv.player.StatsCorner
import com.kinora.tv.player.StatsHistory
import com.kinora.tv.player.StatsView
import com.kinora.tv.player.SubtitleSearchState
import com.kinora.tv.player.SubtitleSyncState
import com.kinora.tv.player.menuItems
import com.kinora.tv.player.statsSections
import com.kinora.tv.ui.components.LibraryAccess
import com.kinora.tv.ui.components.LocalLibraryAccess
import com.kinora.tv.ui.components.LocalWatchChrome
import com.kinora.tv.ui.components.RemoteImage
import com.kinora.tv.ui.components.WatchChrome
import com.kinora.tv.ui.theme.KinoraTheme
import com.kinora.tv.ui.theme.Overscan
import kotlinx.coroutines.flow.MutableSharedFlow
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * The player pages added for versions, stats, online subtitles, cinema mode, the watch party's
 * chat, queue and settings, the reaction replay and playing while downloading, drawn the same
 * way as TvScreenshotTest.
 */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(application = Application::class, sdk = [36], qualifiers = "w960dp-h540dp-land-television-xxxhdpi")
class PlayerScreenshotTest {
    @get:Rule
    val compose = createComposeRule()
    private val profile = ViewerProfile(id = 1, name = "Alex", avatar = "rocket", color = "#3b82f6")

    @Before
    fun artwork() {
        SingletonImageLoader.setUnsafe { context ->
            coil3.ImageLoader.Builder(context).components { add(artworkInterceptor) }.build()
        }
    }

    private fun show(content: @Composable () -> Unit) {
        compose.setContent {
            KinoraTheme {
                CompositionLocalProvider(
                    LocalLibraryAccess provides LibraryAccess(movies = true, shows = true, music = true),
                    LocalWatchChrome provides WatchChrome(profile),
                ) {
                    Box(Modifier.fillMaxSize()) { content() }
                }
            }
        }
    }

    private fun save(name: String) {
        compose.waitForIdle()
        compose.mainClock.advanceTimeBy(FOCUS_SETTLE_MILLIS)
        compose.onRoot().captureRoboImage("build/outputs/roborazzi/$name.png")
    }

    /** The Pioneer One episode of TvScreenshotTest, paused partway, with two versions of its file. */
    private fun playerState(): PlayerUiState {
        val session = PlaybackSession(
            playSessionId = "shot",
            fileId = 801,
            streamUrl = "/stream",
            duration = 2100.0,
            media = PlaybackMediaInfo("episode", 702, "The Man From Mars", "Pioneer One · S1E2", backdropUrl = "$TMDB_IMAGES$PIONEER_EPISODE_TWO"),
            video = PlaybackVideoInfo("h264", 1920, 1080, "SDR"),
            audioTracks = listOf(PlaybackAudioTrack(1, "eng", "Stereo", "aac", 2, default = true)),
            subtitleTracks = listOf(
                PlaybackSubtitleTrack(4, "eng", null, "subrip", url = "/subs/4.srt"),
                PlaybackSubtitleTrack(6, "spa", null, "subrip", url = "/subs/6.srt"),
            ),
            chapters = listOf(PlaybackChapter(0.0, 420.0, "Arrival"), PlaybackChapter(420.0, 1300.0, "The capsule")),
            selectedAudioIndex = 1,
            selectedSubtitleIndex = 4,
            next = PlaybackNextItem("episode", 703, "S1E3 Alone in the Night"),
            versions = listOf(
                PlaybackVersion(801, "1080p · SDR · AAC 2.0 · 1.4 GB", resolution = "1080p", recorded = true),
                PlaybackVersion(802, "720p · SDR · AAC 2.0 · 700 MB", resolution = "720p"),
            ),
        )
        return PlayerUiState(
            loading = false,
            session = session,
            playing = false,
            paused = true,
            position = 812.0,
            duration = 2100.0,
            buffered = 1100.0,
            textSubtitleIndex = 4,
            nextItem = session.next,
            bookmarks = emptyList(),
            clipMaxSeconds = 60,
        )
    }

    private val noActions = object : PlayerMenuActions {
        override fun selectAudio(index: Int) = Unit

        override fun selectSubtitle(index: Int?) = Unit

        override fun selectSecondSubtitle(index: Int?) = Unit

        override fun nudgeSubtitleDelay(deltaMs: Int) = Unit

        override fun resetSubtitleDelay() = Unit

        override fun setSubtitleStyle(key: String, value: String) = Unit

        override fun selectQuality(maxHeight: Int?) = Unit

        override fun selectVariant(trackIndex: Int?) = Unit

        override fun selectHdrMode(mode: String?) = Unit

        override fun setSpeed(speed: Float) = Unit

        override fun setLoop(loop: Boolean) = Unit

        override fun setListen(listen: Boolean) = Unit

        override fun seekTo(seconds: Double) = Unit

        override fun setShowAutoplay(autoplay: Boolean) = Unit

        override fun playNext() = Unit

        override fun setSleepMinutes(minutes: Int?) = Unit

        override fun setSleepAtItemEnd() = Unit

        override fun addBookmark() = Unit

        override fun removeBookmark(bookmark: Bookmark) = Unit

        override fun setClipAnchor(endsHere: Boolean) = Unit

        override fun clipSpan(seconds: Int) = PlayerViewModel.clipSpan(812.0, seconds, true, 2100.0)

        override fun createClip(seconds: Int) = Unit

        override fun sendReaction(kind: String) = Unit

        override fun leaveParty() = Unit
    }

    /** The picture, the controls, an overlay and the menu page when one is given. */
    private fun showPlayer(state: PlayerUiState, page: MenuPage?, overlay: @Composable () -> Unit = {}) {
        show {
            Box(Modifier.fillMaxSize()) {
                RemoteImage(state.session?.media?.backdropUrl, contentDescription = null, modifier = Modifier.fillMaxSize())
                ControlsBar(state, preview = null, server = null, modifier = Modifier.align(Alignment.BottomCenter))
                overlay()
                page?.let { PlayerPagePanel(it, state, noActions, Modifier.align(Alignment.CenterEnd)) {} }
            }
        }
    }

    private fun party(isHost: Boolean): PartyRoomView = PartyRoomView(
        party = PartyInfo(
            41,
            title = "Pioneer One · S1E2",
            mediaType = "episode",
            mediaId = 702,
            hostName = "Alex",
            quality = "720",
            rules = PartyRules(allowGuests = true, guestControl = false, quality = "720", maxGuests = 8, locked = false, hasPin = true),
        ),
        me = PartyMe(1, kind = if (isHost) PartyMember.KIND_HOST else PartyMember.KIND_MEMBER, name = "Alex", canControl = isHost, isHost = isHost),
        state = PartyState(),
        members = listOf(
            PartyMember(1, PartyMember.KIND_HOST, "Alex", joined = true, watching = true),
            PartyMember(2, PartyMember.KIND_MEMBER, "Robin", joined = true, watching = true),
            PartyMember(3, PartyMember.KIND_GUEST, "Sam", joined = true, watching = false),
        ),
        chat = listOf(
            PartyChatMessage(1, 2, "Robin", "member", "The capsule scene is next"),
            PartyChatMessage(2, 1, "Alex", "host", "Pausing for snacks in five minutes"),
            PartyChatMessage(3, 3, "Sam", "guest", "Ready when you are"),
        ),
    )

    private fun queue(): PartyQueueView = PartyQueueView(
        partyId = 41,
        isHost = true,
        queue = (3..5).map { number ->
            PartyQueueItem(
                id = number.toLong(),
                position = number - 3,
                mediaType = "episode",
                mediaId = 700L + number,
                item = PartyItemCard("episode", 700L + number, pioneerEpisodes[number - 1], "Pioneer One S1E$number"),
            )
        },
        upNext = PartyItemCard("episode", 703, pioneerEpisodes[2], "Pioneer One S1E3"),
    )

    @Test
    fun playerVersions() {
        showPlayer(playerState(), MenuPage.VERSIONS)
        save("tv-player-versions")
    }

    /** Timed lyrics mark the line at the playing position and keep it in view. */
    @Test
    fun playerLyrics() {
        val lines = listOf(
            "Lanterns on the harbor wall",
            "Counting boats that never call",
            "The tide keeps time without a sound",
            "And every wave comes back around",
            "",
            "Hold the light and hold it high",
            "Till the morning finds the sky",
            "Hold the light, the night is long",
            "We will carry on the song",
        ).mapIndexed { index, text -> LyricsLine(time = 12.0 + index * 4.0, text = text) }
        val base = playerState()
        val session = base.session!!.copy(
            media = PlaybackMediaInfo("track", 9101, "Harbor Lights", "Open Air · Coastline", backdropUrl = base.session!!.media.backdropUrl),
            subtitleTracks = emptyList(),
            chapters = emptyList(),
            versions = emptyList(),
            next = null,
        )
        val state = base.copy(
            session = session,
            position = 33.0,
            lyrics = TrackLyrics(source = "sidecar", synced = true, lines = lines),
            lyricsTrackId = 9101,
        )
        showPlayer(state, MenuPage.LYRICS)
        save("tv-player-lyrics")
    }

    @Test
    fun playerStats() {
        var history = StatsHistory()
        val bitrates = listOf(18L, 22L, 25L, 21L, 30L, 28L, 26L, 31L, 27L, 24L, 29L, 33L)
        bitrates.forEachIndexed { index, megabits ->
            history = history.add(LocalStats(1920, 1080, 0, 4000 + index * 24, 12.0 + index, megabits * 1_000_000))
        }
        val local = LocalStats(1920, 1080, 2, 4320, 23.5, 29_000_000)
        val stats = PlaybackSessionStats(
            playSessionId = "shot",
            method = "direct",
            container = "MKV",
            sourceBitrate = 8_400_000,
            video = StatsSourceVideo(codec = "h264", profile = "High", width = 1920, height = 1080, fps = 23.976, pixFmt = "yuv420p"),
            output = StatsOutput(videoAction = "copy", videoCodec = "h264", audioAction = "copy", audioCodec = "aac", audioChannels = 2),
        )
        val state = playerState().copy(statsOpen = true, stats = StatsView(stats, local, history, playingBitrate = 8_400_000))
        showPlayer(state, null) { StatsCorner(statsSections(state, state.session!!), "direct") }
        save("tv-player-stats")
    }

    @Test
    fun playerSubtitleSearch() {
        val results = listOf(
            SubtitleSearchResult("a", "opensubtitles", "en", "Pioneer.One.S01E02.720p.HDTV", score = 92.0, matchesRelease = true),
            SubtitleSearchResult("b", "podnapisi", "en", "Pioneer.One.S01E02.The.Man.From.Mars", hearingImpaired = true, score = 71.0),
            SubtitleSearchResult("c", "opensubtitles", "en", null, forced = true, score = 40.0),
        )
        val search = SubtitleSearchState("en", loading = false, results = results, downloading = "b", downloaded = setOf("a"))
        showPlayer(playerState().copy(subtitleSearch = search), MenuPage.SUBTITLE_SEARCH)
        save("tv-player-subtitle-search")
    }

    @Test
    fun playerSubtitleSync() {
        val sync = SubtitleSyncState(SubtitleSyncJob("t1", SyncState.RUNNING, 0.4, null, null))
        showPlayer(playerState().copy(subtitleSync = sync), MenuPage.SUBTITLE_SYNC)
        save("tv-player-subtitle-sync")
    }

    @Test
    fun playerCinemaPreroll() {
        val trailers = listOf(
            CinemaTrailer("movie", 1, "Sintel", "trailer1", film("Sintel").backdropPath),
            CinemaTrailer("movie", 2, "Big Buck Bunny", "trailer2", film("Big Buck Bunny").backdropPath),
        )
        show {
            CinemaPreroll(trailers, 0, onNext = {}, onDone = {}, frame = { trailer, _, modifier ->
                RemoteImage("${TMDB_IMAGES}t/p/original${trailer.backdropPath}", contentDescription = null, modifier = modifier)
            })
        }
        save("tv-player-cinema")
    }

    @Test
    fun playerPartyChat() {
        showPlayer(playerState().copy(party = party(isHost = false)), MenuPage.PARTY_CHAT)
        save("tv-player-party-chat")
    }

    @Test
    fun playerPartyQueue() {
        val state = playerState().copy(party = party(isHost = true), partyPanel = PartyPanelState(queue = queue()))
        showPlayer(state, MenuPage.PARTY_QUEUE)
        save("tv-player-party-queue")
    }

    @Test
    fun playerPartyHost() {
        val link = PartyInviteLink("https://kinora.example/party/41.k3yZ")
        val state = playerState().copy(party = party(isHost = true), partyPanel = PartyPanelState(queue = queue(), inviteLink = link))
        showPlayer(state, MenuPage.PARTY_HOST)
        save("tv-player-party-host")
    }

    @Test
    fun playerPartyStart() {
        // A host who already runs a party sees it first, then the choices of a new one.
        val running = PartyInfo(id = 41, title = "Sintel", mediaType = "movie", mediaId = 4, hostName = "Alex", isHost = true)
        val start = PartyStartState(hosted = listOf(running), queueChoice = EpisodeChoice.Season)
        val state = playerState().copy(canHost = true, partyStart = start)
        // Options offers the start only to an account that may host.
        assertTrue(menuItems(MenuPage.MAIN, state, noActions) {}.any { it.title == "Watch party" })
        assertTrue(menuItems(MenuPage.MAIN, playerState(), noActions) {}.none { it.title == "Watch party" })
        showPlayer(state, MenuPage.PARTY_START)
        save("tv-player-party-start")
    }

    @Test
    fun playerPartyClosing() {
        // The host's last item ended with nothing queued, so the party counts down and offers the queue.
        val view = party(isHost = true).copy(closing = PartyClosing(PartyClosing.REASON_FINISHED, 0.0))
        val state = playerState().copy(party = view)
        showPlayer(state, null) {
            PartyOverlay(view, MutableSharedFlow(), showChat = false, banner = {
                PartyClosingBanner(view.closing!!, 544.0, canQueue = true, onHere = {}, onAddSomething = {}, takeFocus = true)
            })
        }
        save("tv-player-party-closing")
    }

    @Test
    fun playerPartyStillWatching() {
        val view = party(isHost = false).copy(closing = PartyClosing(PartyClosing.REASON_IDLE, 0.0))
        showPlayer(playerState().copy(party = view), null) {
            PartyOverlay(view, MutableSharedFlow(), showChat = false, banner = {
                PartyClosingBanner(view.closing!!, 312.0, canQueue = false, onHere = {}, onAddSomething = {}, takeFocus = true)
            })
        }
        save("tv-player-party-still-watching")
    }

    @Test
    fun playerPartyHostLeaves() {
        showPlayer(playerState().copy(party = party(isHost = true)), null) {
            HostLeaveDialog(endWhenHostLeaves = true, error = null, onEnd = {}, onKeepRunning = {}, onStay = {})
        }
        save("tv-player-party-leave")
    }

    @OptIn(ExperimentalTestApi::class)
    @Test
    fun playerReactionReplay() {
        val reactions = MutableSharedFlow<PartyReaction>(replay = 4)
        val stored = listOf(StoredReaction("laugh", 800.0), StoredReaction("heart", 805.0))
        val state = playerState().copy(storedReactions = stored, reactionReplay = true)
        showPlayer(state, MenuPage.MAIN) { ReplayOverlay(reactions) }
        // Moves the focus down to the reaction replay row so the list scrolls to it.
        val row = menuItems(MenuPage.MAIN, state, noActions) {}.indexOfFirst { it.title == "Party reactions on" }
        repeat(row) {
            compose.onRoot().performKeyInput { pressKey(Key.DirectionDown) }
            compose.waitForIdle()
        }
        compose.mainClock.autoAdvance = false
        listOf("laugh", "heart", "fire").forEach { reactions.tryEmit(PartyReaction(it, 812.0)) }
        compose.mainClock.advanceTimeBy(REACTION_RISE_MILLIS)
        compose.onRoot().captureRoboImage("build/outputs/roborazzi/tv-player-reaction-replay.png")
    }

    @Test
    fun playWhileDownloading() {
        val sintel = film("Sintel")
        val entry = ArrivingEntry(
            hash = "h",
            mediaType = "show",
            mediaId = 70,
            title = "Pioneer One",
            episodes = listOf(
                ArrivingEpisode(id = 705, season = 1, episode = 5, title = pioneerEpisodes[4]),
                ArrivingEpisode(id = 706, season = 1, episode = 6, title = pioneerEpisodes[5]),
            ),
            progress = 0.38,
            state = "downloading",
            secondsLeft = 1260.0,
        )
        val list = ArrivingList(listOf(entry), playWhileDownloading = true)
        show {
            Box(Modifier.fillMaxSize()) {
                RemoteImage("${TMDB_IMAGES}t/p/original${sintel.backdropPath}", contentDescription = null, modifier = Modifier.fillMaxSize())
                ArrivingBanner(
                    load = { list },
                    prepare = { _, _ -> PartialReadiness(ready = false, secondsUntilReady = 90.0) },
                    onPlay = {},
                    modifier = Modifier.align(Alignment.BottomStart).padding(start = Overscan.horizontal, bottom = 48.dp),
                )
            }
        }
        save("tv-player-play-while-downloading")
    }

    companion object {
        private const val REACTION_RISE_MILLIS = 1200L
    }
}
