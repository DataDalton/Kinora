package com.kinora.tv.player

import android.app.Activity
import android.app.Application
import android.content.Context
import android.content.ContextWrapper
import android.view.KeyEvent
import android.view.SurfaceView
import androidx.activity.compose.BackHandler
import androidx.annotation.OptIn
import androidx.compose.foundation.background
import androidx.compose.foundation.focusable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableDoubleStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.nativeKeyCode
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.graphics.toColorInt
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.LifecycleStartEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.media3.common.util.UnstableApi
import androidx.media3.ui.AspectRatioFrameLayout
import androidx.media3.ui.CaptionStyleCompat
import androidx.media3.ui.PlayerView
import androidx.media3.ui.SubtitleView
import com.kinora.tv.KinoraApplication
import com.kinora.tv.core.model.PartyClosing
import com.kinora.tv.core.model.PlaybackSession
import com.kinora.tv.ui.components.ErrorPanel
import com.kinora.tv.ui.components.KinoraButton
import com.kinora.tv.ui.components.LoadingIndicator
import com.kinora.tv.ui.components.tryRequestFocus
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.Overscan
import kotlinx.coroutines.delay
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/** Seconds a left or right press seeks, the same as the web player's arrow keys. */
private const val SKIP_SECONDS = 10.0

/** Time without input before the controls fade during playback. */
private const val CONTROLS_HIDE_MILLIS = 3000L

/** How often the countdown to a watch party's end is read again. */
private const val CLOSING_TICK_MILLIS = 1000L

/**
 * The player route. The app opens it with the item to play and the play queue holds the items
 * after it. OK plays and pauses, or presses the skip button while one shows, left and right seek
 * with the overlay, up opens the menu, down shows the controls, and Back closes menus and cards
 * before it leaves the player. The host of a watch party is asked what happens to the party
 * before the player closes.
 */
@OptIn(UnstableApi::class)
@Composable
fun PlayerScreen(request: PlayerRequest, playQueue: PlayQueue, onExit: () -> Unit) {
    val context = LocalContext.current
    val services = remember { PlayerServices.get(context) }
    val container = remember { (context.applicationContext as KinoraApplication).container }
    val viewModel = viewModel {
        PlayerViewModel(context.applicationContext as Application, services, playQueue, {
            container.account.snapshot.value?.active
        }, request)
    }
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    val server by services.client.server.collectAsStateWithLifecycle()
    val frameRateMode by services.settings.frameRateMatching.collectAsStateWithLifecycle(initialValue = null)

    var controlsVisible by remember { mutableStateOf(true) }
    var menuPage by remember { mutableStateOf<MenuPage?>(null) }
    var leaveAsked by remember { mutableStateOf(false) }
    var lastInputAt by remember { mutableLongStateOf(System.currentTimeMillis()) }
    val rootFocus = remember { FocusRequester() }

    LaunchedEffect(state.exit) { if (state.exit) onExit() }

    // This player is the TV's play-on device while the app is on screen.
    LifecycleStartEffect(viewModel) {
        val release = services.presence.claim(viewModel.presenceSource)
        onStopOrDispose { release() }
    }
    LifecycleEventEffect(Lifecycle.Event.ON_STOP) { viewModel.onHidden() }
    LifecycleEventEffect(Lifecycle.Event.ON_START) { viewModel.onShown() }

    val matcher = remember(frameRateMode) {
        frameRateMode?.let { FrameRateMatcher(context, context.findActivity()?.window, it) }
    }
    var surfaceView by remember { mutableStateOf<SurfaceView?>(null) }
    var overlay by remember { mutableStateOf<SubtitleOverlay?>(null) }
    var aspectApplier by remember { mutableStateOf<AspectApplier?>(null) }
    // Subtitles draw while the player is on screen.
    LifecycleStartEffect(overlay) {
        overlay?.start()
        onStopOrDispose { overlay?.stop() }
    }
    LaunchedEffect(overlay, state.subtitle, state.subtitleOffsetMs) {
        overlay?.setSource(state.subtitle)
        overlay?.setOffset(state.subtitleOffsetMs)
    }
    val secondOffsetMs = state.session?.subtitleTracks?.firstOrNull { it.index == state.secondSubtitleIndex }?.offsetMs ?: 0
    LaunchedEffect(overlay, state.secondSubtitle, secondOffsetMs) {
        overlay?.setSecondSource(state.secondSubtitle, secondOffsetMs)
    }
    DisposableEffect(matcher, surfaceView) {
        matcher?.attach(surfaceView)
        matcher?.let { viewModel.player.setVideoFrameMetadataListener(it) }
        onDispose {
            matcher?.let {
                viewModel.player.clearVideoFrameMetadataListener(it)
                it.release()
            }
        }
    }

    // A skip shows on the seek bar, also one sent from another device.
    LaunchedEffect(state.seekPreview) {
        if (state.seekPreview != null) {
            controlsVisible = true
            lastInputAt = System.currentTimeMillis()
        }
    }

    // The controls fade after a moment of playback without input, and stay while paused or in the menu.
    LaunchedEffect(controlsVisible, state.playing, lastInputAt, menuPage) {
        if (controlsVisible && state.playing && menuPage == null) {
            delay(CONTROLS_HIDE_MILLIS)
            controlsVisible = false
        }
    }

    val flow = state.flow
    val cardOpen = flow.upNext != null
    val promptOpen = flow.stillWatching
    // After the end with the next item waiting and nothing playing it on its own, a dialog offers it.
    val endedOpen = state.ended && !state.isMusic && state.nextItem != null && !cardOpen && !promptOpen &&
        state.party == null && state.error == null
    val playingKey = state.session?.media?.let { "${it.mediaType}:${it.mediaId}" }
    val party = state.party
    val hosting = party != null && party.me.isHost && party.ended == null
    // The leave dialog shows only while this viewer hosts a party that runs.
    val hostLeaveOpen = leaveAsked && hosting
    val closing = party?.closing?.takeIf { party.ended == null }
    val canQueue = hosting
    // The countdown banner holds a button for the idle question, and for a host after the last item.
    val closingFocusable = closing != null && (closing.reason == PartyClosing.REASON_IDLE || canQueue)
    var closingSeconds by remember { mutableDoubleStateOf(0.0) }
    LaunchedEffect(closing) {
        while (closing != null) {
            closingSeconds = viewModel.partyClosingSecondsLeft() ?: 0.0
            delay(CLOSING_TICK_MILLIS)
        }
    }
    // The root takes the focus back whenever a menu, card, prompt or banner closes, and when another item starts.
    LaunchedEffect(menuPage, cardOpen, promptOpen, endedOpen, state.error, playingKey, closingFocusable, hostLeaveOpen) {
        val free = menuPage == null && !cardOpen && !promptOpen && !endedOpen && state.error == null
        if (free && !closingFocusable && !hostLeaveOpen) rootFocus.tryRequestFocus()
    }
    // The menu shows the bookmark count and the clip row once the server has answered for this item.
    LaunchedEffect(menuPage, playingKey) {
        if (menuPage == null || !state.isVideo) return@LaunchedEffect
        viewModel.loadClipLimits()
        if (state.bookmarks == null) viewModel.loadBookmarks()
    }
    // Another item, such as the next episode started on its own, has other tracks, so an open menu goes back to its main page.
    // The lyrics stay open and follow the next track.
    LaunchedEffect(playingKey) {
        val page = menuPage
        if (playingKey != null && page != null && page != MenuPage.LYRICS && !isPartyPage(page)) menuPage = MenuPage.MAIN
    }
    LaunchedEffect(menuPage, playingKey) {
        if (menuPage == MenuPage.LYRICS) viewModel.loadLyrics()
    }
    // Party pages read what they list from the server when they open.
    LaunchedEffect(menuPage) {
        when (menuPage) {
            MenuPage.PARTY, MenuPage.PARTY_QUEUE -> viewModel.loadPartyQueue()
            MenuPage.PARTY_HOST -> viewModel.loadInviteLink()
            MenuPage.PARTY_INVITE -> viewModel.loadInvitable()
            MenuPage.PARTY_JOINS -> viewModel.loadJoins()
            else -> Unit
        }
    }
    // A party started from the menu closes the start pages once the player is in it.
    val inParty = state.party != null
    LaunchedEffect(inParty) {
        if (inParty && menuPage?.let { it == MenuPage.PARTY_START || parentPage(it) == MenuPage.PARTY_START } == true) menuPage = null
    }
    // The still watching prompt takes over from an open menu.
    LaunchedEffect(promptOpen) {
        if (promptOpen) menuPage = null
    }

    val handleBack: () -> Unit = {
        viewModel.userInput()
        val page = menuPage
        when {
            state.cinema != null -> viewModel.finishCinema()
            page != null -> menuPage = parentPage(page)
            hostLeaveOpen -> leaveAsked = false
            promptOpen -> viewModel.dismissStillWatching()
            cardOpen -> viewModel.cancelNext()
            endedOpen -> onExit()
            controlsVisible && state.error == null && state.session != null -> controlsVisible = false
            hosting -> {
                viewModel.clearPartyError()
                leaveAsked = true
            }
            else -> onExit()
        }
    }
    // Back with nothing focused, such as before the first frame takes the focus.
    BackHandler(onBack = handleBack)

    val handleKey: (Int) -> Boolean = handle@{ code ->
        lastInputAt = System.currentTimeMillis()
        viewModel.userInput()
        if (menuPage != null || promptOpen || endedOpen || hostLeaveOpen || state.error != null || state.cinema != null) return@handle false
        when (code) {
            KeyEvent.KEYCODE_DPAD_CENTER, KeyEvent.KEYCODE_ENTER, KeyEvent.KEYCODE_NUMPAD_ENTER -> {
                // OK presses the focused card or banner button.
                if (cardOpen || closingFocusable) return@handle false
                val marker = flow.skipMarker
                if (marker != null) viewModel.skipMarker() else viewModel.togglePlay()
                controlsVisible = true
            }

            KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE, KeyEvent.KEYCODE_HEADSETHOOK, KeyEvent.KEYCODE_SPACE -> {
                viewModel.togglePlay()
                controlsVisible = true
            }

            KeyEvent.KEYCODE_MEDIA_PLAY -> {
                viewModel.play()
                controlsVisible = true
            }

            KeyEvent.KEYCODE_MEDIA_PAUSE -> {
                viewModel.pause()
                controlsVisible = true
            }

            KeyEvent.KEYCODE_DPAD_LEFT, KeyEvent.KEYCODE_MEDIA_REWIND -> {
                if (cardOpen && code == KeyEvent.KEYCODE_DPAD_LEFT) return@handle false
                viewModel.seekBy(-SKIP_SECONDS)
                controlsVisible = true
            }

            KeyEvent.KEYCODE_DPAD_RIGHT, KeyEvent.KEYCODE_MEDIA_FAST_FORWARD -> {
                if (cardOpen && code == KeyEvent.KEYCODE_DPAD_RIGHT) return@handle false
                viewModel.seekBy(SKIP_SECONDS)
                controlsVisible = true
            }

            KeyEvent.KEYCODE_DPAD_UP, KeyEvent.KEYCODE_MENU -> {
                menuPage = MenuPage.MAIN
                controlsVisible = true
            }

            KeyEvent.KEYCODE_DPAD_DOWN -> controlsVisible = true

            KeyEvent.KEYCODE_MEDIA_NEXT -> if (state.nextItem != null) viewModel.playNextNow()

            KeyEvent.KEYCODE_CAPTIONS -> viewModel.toggleCaptions()

            // Spare remote buttons for subtitle delay, speed and frame step, listed on the menu's Remote buttons page.
            KeyEvent.KEYCODE_CHANNEL_UP, KeyEvent.KEYCODE_PAGE_UP, KeyEvent.KEYCODE_6 ->
                viewModel.nudgeSubtitleDelayFromRemote(PlayerViewModel.DELAY_KEY_STEP_MS)

            KeyEvent.KEYCODE_CHANNEL_DOWN, KeyEvent.KEYCODE_PAGE_DOWN, KeyEvent.KEYCODE_4 ->
                viewModel.nudgeSubtitleDelayFromRemote(-PlayerViewModel.DELAY_KEY_STEP_MS)

            KeyEvent.KEYCODE_5 -> viewModel.nudgeSubtitleDelayFromRemote(0)

            KeyEvent.KEYCODE_1 -> viewModel.stepSpeed(-1)

            KeyEvent.KEYCODE_2 -> viewModel.stepSpeed(0)

            KeyEvent.KEYCODE_3 -> viewModel.stepSpeed(1)

            KeyEvent.KEYCODE_MEDIA_STEP_BACKWARD -> viewModel.stepFrame(-1)

            KeyEvent.KEYCODE_MEDIA_STEP_FORWARD -> viewModel.stepFrame(1)

            else -> return@handle false
        }
        true
    }

    Box(
        Modifier
            .fillMaxSize()
            .background(Color.Black)
            .onPreviewKeyEvent { event ->
                // Back is taken here before a focused menu row sees it. Compose otherwise spends
                // the first press on moving the focus out of the row, and only the second one
                // would close the menu.
                if (event.key == Key.Back) {
                    if (event.type == KeyEventType.KeyUp) handleBack()
                    return@onPreviewKeyEvent true
                }
                if (event.type != KeyEventType.KeyDown) return@onPreviewKeyEvent false
                handleKey(event.key.nativeKeyCode)
            }
            .focusRequester(rootFocus)
            .focusable(),
    ) {
        // The update block runs again only when one of these changes, not on every tick of the position.
        val subtitleStyle = remember(state.subtitleStyle, state.session?.subtitleStyle) { state.effectiveSubtitleStyle }
        val aspectChoice = state.playerSettings.picture.aspect
        val videoAspect = state.videoAspect
        val keepScreenOn = state.keepsScreenOn
        AndroidView(
            factory = { viewContext ->
                PlayerView(viewContext).apply {
                    useController = false
                    isFocusable = false
                    setShutterBackgroundColor(android.graphics.Color.BLACK)
                    setKeepContentOnPlayerReset(true)
                    resizeMode = AspectRatioFrameLayout.RESIZE_MODE_FIT
                    player = viewModel.player
                    surfaceView = videoSurfaceView as? SurfaceView
                    overlay = SubtitleOverlay(viewModel.player, this)
                    aspectApplier = AspectApplier(this)
                }
            },
            update = { view ->
                view.keepScreenOn = keepScreenOn
                overlay?.let {
                    applySubtitleStyle(it.subtitleView, subtitleStyle)
                    applySubtitleStyle(it.topView, subtitleStyle)
                    it.setHorizontal(
                        SubtitleStyles.horizontalPercent(subtitleStyle),
                        SubtitleStyles.typeface(SubtitleStyles.font(subtitleStyle)),
                        SubtitleStyles.sizeFraction(subtitleStyle),
                    )
                }
                aspectApplier?.set(aspectChoice, videoAspect)
            },
            onRelease = { view -> view.player = null },
            modifier = Modifier.fillMaxSize(),
        )

        state.session?.takeIf { it.listen }?.let { session ->
            ListenPoster(session.media.posterUrl ?: session.media.backdropUrl, Modifier.align(Alignment.Center))
        }

        val showControls = (controlsVisible || !state.playing || menuPage != null) && state.session != null && state.error == null
        if (showControls) {
            // Read through a lambda, so a tick reaches only the parts of the bar that show a time.
            val time = viewModel.playbackTime.collectAsStateWithLifecycle()
            ControlsBar(
                state = state,
                time = { time.value },
                server = server,
                modifier = Modifier.align(Alignment.BottomCenter),
            )
        }

        state.feedback?.let { FeedbackOverlay(it, Modifier.align(Alignment.Center)) }

        if (state.sleepNotice && !state.playing && state.error == null) {
            SleepNotice(Modifier.align(Alignment.TopCenter).padding(top = Overscan.vertical))
        }

        if (state.error == null && (state.loading || state.buffering) && state.feedback == null && state.seekPreview == null) {
            LoadingIndicator(Modifier.align(Alignment.Center), size = 64.dp)
            if (state.reconnecting) ReconnectingNotice(Modifier.align(Alignment.Center).padding(top = 140.dp))
        }

        val bottomPadding = if (showControls) 150.dp else Overscan.vertical
        flow.skipMarker?.let { marker ->
            if (!cardOpen) {
                SkipButton(marker, Modifier.align(Alignment.BottomEnd).padding(end = Overscan.horizontal, bottom = bottomPadding))
            }
        }
        flow.upNext?.let { next ->
            UpNextCard(
                item = next,
                imageUrl = state.upNextImage,
                secondsLeft = flow.upNextSeconds,
                onPlayNow = viewModel::playNextNow,
                onCancel = viewModel::cancelNext,
                takeFocus = menuPage == null && !promptOpen,
                hideImage = state.session?.spoilerFree == true,
                modifier = Modifier.align(Alignment.BottomEnd).padding(end = Overscan.horizontal, bottom = bottomPadding),
            )
        }

        party?.let { view ->
            PartyOverlay(
                view,
                viewModel.partyReactions,
                showChat = menuPage != MenuPage.PARTY && menuPage != MenuPage.PARTY_CHAT,
                banner = closing?.let { countdown ->
                    {
                        PartyClosingBanner(
                            countdown,
                            closingSeconds,
                            canQueue = canQueue,
                            onHere = viewModel::answerStillWatching,
                            onAddSomething = {
                                menuPage = MenuPage.PARTY_QUEUE
                                controlsVisible = true
                            },
                            takeFocus = menuPage == null && !promptOpen && !hostLeaveOpen && state.error == null,
                        )
                    }
                },
            )
        }
        if (state.party == null && state.reactionReplay) ReplayOverlay(viewModel.partyReactions)

        state.session?.takeIf { state.statsOpen }?.let { session ->
            val sections = remember(session, state.stats, state.speed, state.textSubtitleIndex, state.burnedSubtitle) {
                statsSections(state, session)
            }
            StatsCorner(sections, session.method)
        }

        menuPage?.let { page ->
            val time = viewModel.playbackTime.collectAsStateWithLifecycle()
            PlayerPagePanel(page, state, { time.value }, viewModel, Modifier.align(Alignment.CenterEnd)) { next -> menuPage = next }
        }

        state.cinema?.let { trailers ->
            CinemaPreroll(trailers, state.cinemaIndex, onNext = viewModel::nextTrailer, onDone = viewModel::finishCinema)
        }

        if (endedOpen) {
            state.nextItem?.let { next -> EndedDialog(next, onPlayNext = viewModel::playNext, onBack = onExit) }
        }

        if (hostLeaveOpen && party != null) {
            HostLeaveDialog(
                endWhenHostLeaves = party.party.rules?.endWhenHostLeaves ?: true,
                error = state.partyPanel.error,
                onEnd = viewModel::endPartyAndExit,
                onKeepRunning = viewModel::keepPartyAndExit,
                onStay = { leaveAsked = false },
            )
        }

        if (promptOpen) {
            StillWatchingDialog(state.nextItem, onKeepWatching = viewModel::keepWatching, onStop = viewModel::requestExit)
        }

        state.error?.let { message ->
            Column(
                Modifier.align(Alignment.Center).background(Color.Black.copy(alpha = 0.7f)).padding(Overscan.padding),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                ErrorPanel(message, onRetry = viewModel::retry)
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    KinoraButton("Back", icon = LucideIcons.X, onClick = onExit)
                }
            }
        }
    }
}

/** The stats overlay's sections for the playing session. */
fun statsSections(state: PlayerUiState, session: PlaybackSession): List<StatsSection> {
    val subtitle = state.burnedSubtitle ?: session.subtitleTracks.firstOrNull { it.index == state.textSubtitleIndex }
    return PlayerStats.sections(session, state.stats, subtitle, subtitle?.let(::subtitleDrawing), state.speed, state.stats.playingBitrate)
}

/**
 * One page of the player menu. Chat, the PIN and the guest link QR code are panels of their
 * own, every other page is a list of rows, made again when the state changes or when time moves
 * on to something the page shows.
 */
@Composable
fun PlayerPagePanel(
    page: MenuPage,
    state: PlayerUiState,
    time: () -> PlaybackTime,
    viewModel: PlayerMenuActions,
    modifier: Modifier,
    open: (MenuPage?) -> Unit,
) {
    val party = state.party
    when {
        page == MenuPage.PARTY_CHAT && party != null -> PartyChatPanel(party, viewModel::sendChat, viewModel::sendReaction, modifier)
        page == MenuPage.PARTY_PIN && party != null -> PartyPinPanel(
            party.party.rules?.hasPin == true,
            onSet = { pin ->
                viewModel.updateParty(JsonObject(mapOf("pin" to JsonPrimitive(pin))))
                open(MenuPage.PARTY_HOST)
            },
            modifier = modifier,
        )
        page == MenuPage.PARTY_QR -> PartyQrPanel(state.partyPanel.inviteLink, modifier)
        page == MenuPage.LYRICS -> LyricsPanel(
            state.lyrics.takeIf { state.lyricsTrackId == state.session?.media?.mediaId },
            { time().position },
            modifier,
        )
        page == MenuPage.PARTY_START_PIN -> PartyPinPanel(
            state.partyStart.pin.isNotEmpty(),
            onSet = { pin ->
                viewModel.changePartyStart { it.copy(pin = pin) }
                open(MenuPage.PARTY_START)
            },
            modifier = modifier,
            newParty = true,
        )
        else -> {
            val shownTime by remember(page, state, time) { derivedStateOf(menuTimePolicy(page, state)) { time() } }
            PlayerMenuPanel(page, menuItems(page, state, viewModel, shownTime, open), state.session?.playSessionId, modifier)
        }
    }
}

/**
 * The profile's text subtitle style on the subtitle view. Sizes and heights are shares of the
 * picture height, the same as the web player.
 */
@OptIn(UnstableApi::class)
private fun applySubtitleStyle(view: SubtitleView, style: Map<String, String>) {
    val color = style["color"]?.let { runCatching { it.toColorInt() }.getOrNull() } ?: android.graphics.Color.WHITE
    val background = style["background"]
    val boxColor = SubtitleStyles.boxArgb(style)
    val edge = if (background == "none") CaptionStyleCompat.EDGE_TYPE_NONE else CaptionStyleCompat.EDGE_TYPE_OUTLINE
    val typeface = SubtitleStyles.typeface(SubtitleStyles.font(style))
    view.setStyle(CaptionStyleCompat(color, boxColor, android.graphics.Color.TRANSPARENT, edge, android.graphics.Color.BLACK, typeface))
    view.setFractionalTextSize(SubtitleStyles.sizeFraction(style))
    view.setBottomPaddingFraction(SubtitleStyles.bottomFraction(style))
}

private tailrec fun Context.findActivity(): Activity? = when (this) {
    is Activity -> this
    is ContextWrapper -> baseContext.findActivity()
    else -> null
}
