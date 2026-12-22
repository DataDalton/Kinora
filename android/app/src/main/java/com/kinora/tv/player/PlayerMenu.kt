package com.kinora.tv.player

import androidx.compose.foundation.background
import androidx.compose.foundation.focusable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SnapshotMutationPolicy
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.tv.material3.ClickableSurfaceDefaults
import androidx.tv.material3.Icon
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Surface
import androidx.tv.material3.Text
import com.kinora.tv.core.model.AudioSettings
import com.kinora.tv.core.model.Bookmark
import com.kinora.tv.core.model.EqPresets
import com.kinora.tv.core.model.MediaTypes
import com.kinora.tv.core.model.MeshSubtitleOffset
import com.kinora.tv.core.model.MusicSettings
import com.kinora.tv.core.model.PartyMember
import com.kinora.tv.core.model.PartyReactions
import com.kinora.tv.core.model.PictureSettings
import com.kinora.tv.core.model.PlaybackSubtitleTrack
import com.kinora.tv.core.model.SubtitleSearchResult
import com.kinora.tv.core.playback.SleepTimer
import com.kinora.tv.core.playback.SubtitleOffsets
import com.kinora.tv.core.playback.TrackLabels
import com.kinora.tv.core.playback.chapterAt
import com.kinora.tv.core.playback.formatTimecode
import com.kinora.tv.ui.components.tryRequestFocus
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.Overscan
import kotlinx.serialization.json.JsonObject
import kotlin.math.floor

/** The pages of the player menu. Back goes to the page that opened a page, see [parentPage], and from the main page out of the menu. */
enum class MenuPage {
    MAIN, AUDIO, SUBTITLES, SUBTITLE_DELAY, SUBTITLE_STYLE, SECOND_SUBTITLE, QUALITY, SPEED, CHAPTERS, BOOKMARKS, CLIP, SLEEP, INFO, PARTY,
    LYRICS,
    VERSIONS, SUBTITLE_SYNC, SUBTITLE_SEARCH, SUBTITLE_LANGUAGE,
    PARTY_CHAT, PARTY_PEOPLE, PARTY_REMOVE, PARTY_INVITE, PARTY_QUEUE, PARTY_QUEUE_ENTRY, PARTY_EPISODES,
    PARTY_HOST, PARTY_QR, PARTY_GUEST_COUNT, PARTY_PIN, PARTY_LEAVE, PARTY_JOINS, PARTY_END,
    PARTY_START, PARTY_START_QUEUE, PARTY_START_LEAVE, PARTY_START_PIN,
    SOUND, EQUALIZER, PICTURE, FRAME_STEP, SCREENSHOT, REMOTE_KEYS,
}

/** The page Back returns to, null for the main page, which closes the menu. */
fun parentPage(page: MenuPage): MenuPage? = when (page) {
    // Back from the lyrics returns to the track, since they are read while it plays.
    MenuPage.MAIN, MenuPage.LYRICS -> null
    MenuPage.SUBTITLE_DELAY, MenuPage.SUBTITLE_STYLE, MenuPage.SUBTITLE_SYNC, MenuPage.SUBTITLE_SEARCH -> MenuPage.SUBTITLES
    MenuPage.SUBTITLE_LANGUAGE -> MenuPage.SUBTITLE_SEARCH
    MenuPage.PARTY_CHAT, MenuPage.PARTY_PEOPLE, MenuPage.PARTY_QUEUE, MenuPage.PARTY_HOST -> MenuPage.PARTY
    MenuPage.PARTY_REMOVE, MenuPage.PARTY_INVITE -> MenuPage.PARTY_PEOPLE
    MenuPage.PARTY_EPISODES, MenuPage.PARTY_QUEUE_ENTRY -> MenuPage.PARTY_QUEUE
    MenuPage.PARTY_QR, MenuPage.PARTY_GUEST_COUNT, MenuPage.PARTY_PIN, MenuPage.PARTY_LEAVE, MenuPage.PARTY_JOINS, MenuPage.PARTY_END,
    -> MenuPage.PARTY_HOST
    MenuPage.PARTY_START_QUEUE, MenuPage.PARTY_START_LEAVE, MenuPage.PARTY_START_PIN -> MenuPage.PARTY_START
    MenuPage.EQUALIZER -> MenuPage.SOUND
    else -> MenuPage.MAIN
}

/** Whether a page belongs to the watch party, which stays open when the party moves to another item. */
fun isPartyPage(page: MenuPage): Boolean = generateSequence(page, ::parentPage).any { it == MenuPage.PARTY }

/** What the menu rows do. PlayerViewModel carries them out. */
interface PlayerMenuActions {
    fun selectAudio(index: Int)

    fun selectSubtitle(index: Int?)

    fun selectSecondSubtitle(index: Int?)

    fun nudgeSubtitleDelay(deltaMs: Int)

    fun resetSubtitleDelay()

    /** Sets the delay of the drawn subtitle, such as the one mesh members use. */
    fun setSubtitleDelay(offsetMs: Int) = Unit

    fun setSubtitleStyle(key: String, value: String)

    fun selectQuality(maxHeight: Int?)

    fun selectVariant(trackIndex: Int?)

    fun selectHdrMode(mode: String?)

    fun setSpeed(speed: Float)

    fun setLoop(loop: Boolean)

    fun setListen(listen: Boolean)

    fun seekTo(seconds: Double)

    fun setShowAutoplay(autoplay: Boolean)

    fun playNext()

    fun setSleepMinutes(minutes: Int?)

    fun setSleepAtItemEnd()

    fun addBookmark()

    fun removeBookmark(bookmark: Bookmark)

    fun setClipAnchor(endsHere: Boolean)

    fun clipSpan(seconds: Int): Pair<Double, Double>

    fun createClip(seconds: Int)

    fun sendReaction(kind: String)

    fun leaveParty()

    /** Plays another file of the item at the same position and keeps it as the profile's choice. */
    fun selectVersion(fileId: Long) {}

    fun setStatsOpen(open: Boolean) {}

    /** Searches the online providers, in the given language or the profile's when null. */
    fun searchSubtitles(language: String?) {}

    fun downloadSubtitle(result: SubtitleSearchResult) {}

    /** Aligns the text subtitle showing to the audio. */
    fun syncSubtitle() {}

    fun setReactionReplay(enabled: Boolean) {}

    /** Sends a chat line to the watch party. Returns false when it could not go out. */
    fun sendChat(text: String): Boolean = false

    /** Names the queued entry the entry page acts on. */
    fun pickQueueEntry(itemId: Long) {}

    fun playQueued(itemId: Long) {}

    fun moveQueued(itemId: Long, by: Int) {}

    fun removeQueued(itemId: Long) {}

    fun clearPartyQueue() {}

    fun playPartyNext() {}

    fun setEpisodeChoice(choice: EpisodeChoice) {}

    fun queueEpisodes() {}

    /** Changes the party's rules, such as {"locked": true}. */
    fun updateParty(fields: JsonObject) {}

    fun endParty() {}

    /** Names the member the remove page asks about. */
    fun askRemoveMember(member: PartyMember) {}

    fun removeMember(memberId: Long) {}

    fun invite(userId: Long) {}

    fun replaceInviteLink() {}

    fun loadJoins() {}

    /** Opens the start dialog of a new watch party of the item playing. */
    fun openPartyStart() {}

    fun changePartyStart(transform: (PartyStartState) -> PartyStartState) {}

    fun startParty() {}

    /** Moves a party this account hosts to the item playing, and switches into it. */
    fun playInParty(partyId: Long) {}

    fun addToParty(partyId: Long) {}

    /** Changes the audio settings. A change that ends passthrough waits for confirmAudio. */
    fun changeAudio(transform: (AudioSettings) -> AudioSettings) {}

    /** Applies the waiting audio change and decodes the sound on this TV. */
    fun confirmAudio() {}

    /** Applies the waiting audio change through Keep surround over ARC. */
    fun keepSurroundInstead() {}

    fun cancelAudio() {}

    fun resetAudio() {}

    fun selectEqPreset(preset: String) {}

    fun setEqBand(index: Int, gainDb: Double) {}

    /** Saves the edited bands as a custom preset of the profile. */
    fun saveEqPreset() {}

    fun deleteEqPreset(presetId: String) {}

    fun changePicture(transform: (PictureSettings) -> PictureSettings) {}

    fun resetPicture() {}

    fun changeMusic(transform: (MusicSettings) -> MusicSettings) {}

    /** Saves the audio and picture settings with the title, or back to the profile's when off. */
    fun setSettingsRemembered(remembered: Boolean) {}

    /** Steps frames forward, or back for a negative count, and pauses. */
    fun stepFrame(frames: Int) {}

    fun takeScreenshot(subtitles: Boolean) {}
}

/**
 * One row of the menu. selected draws a check, chevron marks a row that opens a list. A row
 * with adjust shows its value between arrows, and left and right call adjust with minus one
 * and one.
 */
data class MenuItem(
    val title: String,
    val description: String? = null,
    val icon: ImageVector? = null,
    val selected: Boolean = false,
    val chevron: Boolean = false,
    val heading: Boolean = false,
    val value: String? = null,
    val adjust: ((Int) -> Unit)? = null,
    val onClick: () -> Unit = {},
)

private val HDR_OPTIONS = listOf(
    null to ("As the profile sets it" to null),
    "auto" to ("Automatic" to "HDR when this screen shows it"),
    "alwaysSdr" to ("Standard dynamic range" to null),
    "preferHdr" to ("Prefer HDR" to "HDR whenever this TV decodes it"),
)

/**
 * Treats two times as the same while the page's rows read the same at both, so the rows are made
 * again only when one of them has something new to show.
 */
fun menuTimePolicy(page: MenuPage, state: PlayerUiState) = object : SnapshotMutationPolicy<PlaybackTime> {
    private val chapters = state.session?.chapters.orEmpty()

    override fun equivalent(a: PlaybackTime, b: PlaybackTime): Boolean = when (page) {
        MenuPage.MAIN ->
            chapterAt(chapters, a.position) == chapterAt(chapters, b.position) &&
                SleepTimer.label(a.sleepSecondsLeft) == SleepTimer.label(b.sleepSecondsLeft)
        MenuPage.CHAPTERS -> chapterAt(chapters, a.position) == chapterAt(chapters, b.position)
        // Times on these pages show whole seconds.
        MenuPage.BOOKMARKS, MenuPage.CLIP -> floor(a.position) == floor(b.position) && a.duration == b.duration
        // The frame number shows only while paused.
        MenuPage.FRAME_STEP -> state.playing || a.position == b.position
        else -> true
    }
}

/** The rows of a menu page for the player's current state and time. */
fun menuItems(
    page: MenuPage,
    state: PlayerUiState,
    viewModel: PlayerMenuActions,
    time: PlaybackTime = PlaybackTime(),
    open: (MenuPage?) -> Unit,
): List<MenuItem> {
    val session = state.session ?: return emptyList()
    return when (page) {
        MenuPage.MAIN -> buildList {
            val audioPosition = session.audioTracks.indexOfFirst { it.index == session.selectedAudioIndex }
            val audioLabel = session.audioTracks.getOrNull(audioPosition)?.let { TrackLabels.audio(it, audioPosition) } ?: "Default"
            add(MenuItem("Audio", audioLabel, PlayerIcons.AudioLines, chevron = true) { open(MenuPage.AUDIO) })
            add(MenuItem("Audio settings", soundSummary(state), PlayerIcons.SlidersHorizontal, chevron = true) { open(MenuPage.SOUND) })
            val subtitleIndex = state.burnedSubtitle?.index ?: state.textSubtitleIndex
            val subtitlePosition = session.subtitleTracks.indexOfFirst { it.index == subtitleIndex }
            val subtitleLabel =
                session.subtitleTracks.getOrNull(subtitlePosition)?.let { TrackLabels.subtitle(it, subtitlePosition) } ?: "Off"
            add(MenuItem("Subtitles", subtitleLabel, PlayerIcons.Captions, chevron = true) { open(MenuPage.SUBTITLES) })
            if (secondCandidates(state).isNotEmpty()) {
                val secondPosition = session.subtitleTracks.indexOfFirst { it.index == state.secondSubtitleIndex }
                val secondLabel =
                    session.subtitleTracks.getOrNull(secondPosition)?.let { TrackLabels.subtitle(it, secondPosition) } ?: "Off"
                add(
                    MenuItem("Second subtitle, at the top", secondLabel, PlayerIcons.Captions, chevron = true) {
                        open(MenuPage.SECOND_SUBTITLE)
                    },
                )
            }
            if (session.versions.size > 1) {
                val version = session.versions.firstOrNull { it.fileId == session.fileId }
                add(MenuItem("Version", version?.let(::versionLabel), LucideIcons.Layers, chevron = true) { open(MenuPage.VERSIONS) })
            }
            add(MenuItem("Quality", qualitySummary(state), PlayerIcons.Gauge, chevron = true) { open(MenuPage.QUALITY) })
            if (state.isVideo && !session.listen) {
                add(MenuItem("Picture", pictureSummary(state), LucideIcons.Sun, chevron = true) { open(MenuPage.PICTURE) })
            }
            if (state.party == null) {
                add(MenuItem("Speed", PlayerViewModel.speedLabel(state.speed), LucideIcons.Gauge, chevron = true) { open(MenuPage.SPEED) })
            }
            if (session.chapters.isNotEmpty()) {
                val chapter = chapterAt(session.chapters, time.position)
                add(MenuItem("Chapters", chapter?.title, PlayerIcons.ListVideo, chevron = true) { open(MenuPage.CHAPTERS) })
            }
            if (state.isVideo && !session.listen) {
                add(MenuItem("Frame step", "One frame at a time", LucideIcons.ChevronRight, chevron = true) { open(MenuPage.FRAME_STEP) })
            }
            state.showAutoplay?.let { autoplay ->
                add(
                    MenuItem(
                        "Play the next episode on its own",
                        if (autoplay) "On for this show" else "Off for this show",
                        PlayerIcons.SkipForward,
                        selected = autoplay,
                    ) { viewModel.setShowAutoplay(!autoplay) },
                )
            }
            if (state.party == null) {
                state.nextItem?.takeIf { !state.isMusic }?.let { next ->
                    add(
                        MenuItem("Play next", next.title, PlayerIcons.SkipForward) {
                            open(null)
                            viewModel.playNext()
                        },
                    )
                }
                // A song repeats by the music settings below, which hold the same choice as Loop.
                if (!state.isMusic) {
                    add(
                        MenuItem("Loop", if (state.loop) "Starts over at the end" else "Off", LucideIcons.Repeat, selected = state.loop) {
                            viewModel.setLoop(!state.loop)
                        },
                    )
                }
            }
            if (state.isMusic && state.party == null) musicItems(state, viewModel).forEach(::add)
            if (state.isVideo) {
                if (state.party == null) {
                    val listening = session.listen
                    add(
                        MenuItem(
                            "Listen mode",
                            if (listening) "Sound only, the picture is off" else "Plays the sound only",
                            LucideIcons.Headphones,
                            selected = listening,
                        ) {
                            open(null)
                            viewModel.setListen(!listening)
                        },
                    )
                }
                val count = state.bookmarks?.size
                add(
                    MenuItem("Bookmarks", count?.let { if (it == 1) "1 bookmark" else "$it bookmarks" }, LucideIcons.Bookmark, chevron = true) {
                        open(MenuPage.BOOKMARKS)
                    },
                )
                if (!session.listen && state.clipMaxSeconds != 0) {
                    add(MenuItem("Make a clip", state.clipStatus, LucideIcons.Scissors, chevron = true) { open(MenuPage.CLIP) })
                }
                if (!session.listen) {
                    add(MenuItem("Screenshot", state.screenshotStatus ?: "Saves this frame to Screenshots", PlayerIcons.Camera, chevron = true) {
                        open(MenuPage.SCREENSHOT)
                    })
                }
            }
            if (state.isMusic) {
                add(MenuItem("Lyrics", null, LucideIcons.MicVocal, chevron = true) { open(MenuPage.LYRICS) })
            }
            add(MenuItem("Sleep timer", sleepSummary(state, time.sleepSecondsLeft), LucideIcons.Moon, chevron = true) { open(MenuPage.SLEEP) })
            state.party?.let { party ->
                add(
                    MenuItem("Watch party", party.ended ?: "Hosted by ${party.party.hostName}", LucideIcons.PartyPopper, chevron = true) {
                        open(MenuPage.PARTY)
                    },
                )
            }
            if (state.party == null && state.canHost) {
                add(
                    MenuItem("Watch party", "Watch this in step with others", LucideIcons.Users, chevron = true) {
                        viewModel.openPartyStart()
                        open(MenuPage.PARTY_START)
                    },
                )
            }
            if (state.party == null && state.storedReactions.isNotEmpty()) {
                add(
                    MenuItem(
                        if (state.reactionReplay) "Party reactions on" else "Party reactions",
                        "Show reactions from parties",
                        LucideIcons.Sparkles,
                        selected = state.reactionReplay,
                    ) { viewModel.setReactionReplay(!state.reactionReplay) },
                )
            }
            add(
                MenuItem("Playback info", TrackLabels.methodLabel(session.method), LucideIcons.Info, chevron = true) {
                    open(MenuPage.INFO)
                },
            )
            add(
                MenuItem("Stats", statsRowLabel(state.statsOpen), LucideIcons.Activity, selected = state.statsOpen) {
                    viewModel.setStatsOpen(!state.statsOpen)
                },
            )
            add(MenuItem("Remote buttons", "What each button does here", LucideIcons.Tv, chevron = true) { open(MenuPage.REMOTE_KEYS) })
        }

        MenuPage.AUDIO -> session.audioTracks.mapIndexed { position, track ->
            MenuItem(TrackLabels.audio(track, position), selected = track.index == session.selectedAudioIndex) {
                if (track.index != session.selectedAudioIndex) viewModel.selectAudio(track.index)
                open(null)
            }
        }

        MenuPage.SUBTITLES -> buildList {
            val current = state.burnedSubtitle?.index ?: state.textSubtitleIndex
            add(
                MenuItem("Off", selected = current == null) {
                    viewModel.selectSubtitle(null)
                    open(null)
                },
            )
            session.subtitleTracks.forEachIndexed { position, track ->
                add(
                    MenuItem(
                        TrackLabels.subtitle(track, position),
                        TrackLabels.subtitleBadges(track).joinToString(" · ").ifEmpty { null },
                        selected = track.index == current,
                    ) {
                        viewModel.selectSubtitle(track.index)
                        open(null)
                    },
                )
            }
            // The delay and style apply to subtitles the TV draws. The server times the ones it draws into the video.
            if (state.textSubtitleIndex != null) {
                add(
                    MenuItem("Delay", delaySummary(state), LucideIcons.Clock, chevron = true) {
                        open(MenuPage.SUBTITLE_DELAY)
                    },
                )
                add(MenuItem("Style", styleSummary(state), LucideIcons.Type, chevron = true) { open(MenuPage.SUBTITLE_STYLE) })
            }
            subtitleToolItems(state, viewModel, open).forEach(::add)
        }

        MenuPage.SUBTITLE_DELAY -> delayItems(state, viewModel)

        MenuPage.SUBTITLE_STYLE -> styleItems(state, viewModel)

        MenuPage.SOUND -> soundItems(state, viewModel, open)

        MenuPage.EQUALIZER -> equalizerItems(state, viewModel)

        MenuPage.PICTURE -> pictureItems(state, viewModel)

        MenuPage.FRAME_STEP -> frameStepItems(state, time, viewModel)

        MenuPage.SCREENSHOT -> screenshotItems(state, viewModel)

        MenuPage.REMOTE_KEYS -> remoteKeyItems()

        MenuPage.SPEED -> PlayerViewModel.SPEEDS.map { speed ->
            MenuItem(PlayerViewModel.speedLabel(speed), selected = speed == state.speed) {
                viewModel.setSpeed(speed)
                open(null)
            }
        }

        MenuPage.BOOKMARKS -> bookmarkItems(state, time, viewModel)

        MenuPage.CLIP -> clipItems(state, viewModel)

        MenuPage.SECOND_SUBTITLE -> buildList {
            add(
                MenuItem("Off", selected = state.secondSubtitleIndex == null) {
                    viewModel.selectSecondSubtitle(null)
                    open(null)
                },
            )
            secondCandidates(state).forEach { (position, track) ->
                add(
                    MenuItem(TrackLabels.subtitle(track, position), selected = track.index == state.secondSubtitleIndex) {
                        viewModel.selectSecondSubtitle(track.index)
                        open(null)
                    },
                )
            }
        }

        MenuPage.SLEEP -> sleepItems(state, viewModel) { open(null) }

        MenuPage.QUALITY -> qualityItems(state, viewModel) { open(null) }

        MenuPage.CHAPTERS -> {
            val current = chapterAt(session.chapters, time.position)
            session.chapters.mapIndexed { position, chapter ->
                MenuItem(
                    chapter.title ?: "Chapter ${position + 1}",
                    formatTimecode(chapter.start),
                    selected = chapter == current,
                ) {
                    viewModel.seekTo(chapter.start)
                    open(null)
                }
            }
        }

        MenuPage.INFO -> infoItems(state)

        MenuPage.PARTY -> partyItems(state, viewModel, open)

        MenuPage.VERSIONS -> session.versions.map { version ->
            MenuItem(versionLabel(version), selected = version.fileId == session.fileId) {
                if (version.fileId != session.fileId) viewModel.selectVersion(version.fileId)
                open(null)
            }
        }

        MenuPage.SUBTITLE_SYNC -> syncItems(state, viewModel)

        MenuPage.SUBTITLE_SEARCH -> searchItems(state, viewModel, open)

        MenuPage.SUBTITLE_LANGUAGE -> languageItems(state, viewModel, open)

        MenuPage.PARTY_CHAT, MenuPage.PARTY_PIN, MenuPage.PARTY_QR, MenuPage.PARTY_START_PIN, MenuPage.LYRICS -> emptyList()

        MenuPage.PARTY_PEOPLE -> peopleItems(state, viewModel, open)

        MenuPage.PARTY_REMOVE -> removeItems(state, viewModel, open)

        MenuPage.PARTY_INVITE -> inviteItems(state, viewModel)

        MenuPage.PARTY_QUEUE -> queueItems(state, viewModel, open)

        MenuPage.PARTY_QUEUE_ENTRY -> queueEntryItems(state, viewModel, open)

        MenuPage.PARTY_EPISODES -> episodeChoiceItems(state, viewModel, open)

        MenuPage.PARTY_HOST -> hostItems(state, viewModel, open)

        MenuPage.PARTY_GUEST_COUNT -> guestCountItems(state, viewModel, open)

        MenuPage.PARTY_LEAVE -> leaveRuleItems(state, viewModel, open)

        MenuPage.PARTY_JOINS -> joinItems(state)

        MenuPage.PARTY_END -> endItems(viewModel, open)

        MenuPage.PARTY_START -> startItems(state, viewModel, open)

        MenuPage.PARTY_START_QUEUE -> startQueueItems(state, viewModel, open)

        MenuPage.PARTY_START_LEAVE -> startLeaveItems(state, viewModel, open)
    }
}

/** Text tracks that can show along the top, with their place in the session's list. The main subtitle is left out. */
private fun secondCandidates(state: PlayerUiState): List<Pair<Int, PlaybackSubtitleTrack>> {
    val session = state.session ?: return emptyList()
    val main = state.burnedSubtitle?.index ?: state.textSubtitleIndex
    return session.subtitleTracks.withIndex()
        .filter { (_, track) -> track.textUrl != null && track.index != main }
        .map { (position, track) -> position to track }
}

private fun itemEndLabel(state: PlayerUiState): String = when (state.session?.media?.mediaType) {
    MediaTypes.MOVIE -> "At the end of this movie"
    MediaTypes.TRACK -> "At the end of this song"
    else -> "At the end of this episode"
}

fun sleepSummary(state: PlayerUiState, secondsLeft: Double?): String = when (val timer = state.sleepTimer) {
    null -> "Off"
    SleepTimer.ItemEnd -> SleepTimer.label(secondsLeft) ?: itemEndLabel(state)
    is SleepTimer.Minutes -> SleepTimer.label(secondsLeft) ?: "In ${timer.minutes} minutes"
}

private fun minutesLabel(minutes: Int): String = when {
    minutes % 60 != 0 -> "In $minutes minutes"
    minutes == 60 -> "In 1 hour"
    else -> "In ${minutes / 60} hours"
}

/** The sleep timer page. The volume fades over the last seconds and playback pauses. */
private fun sleepItems(state: PlayerUiState, viewModel: PlayerMenuActions, close: () -> Unit): List<MenuItem> = buildList {
    val timer = state.sleepTimer
    add(
        MenuItem("Off", selected = timer == null) {
            viewModel.setSleepMinutes(null)
            close()
        },
    )
    SleepTimer.MINUTES.forEach { minutes ->
        add(
            MenuItem(minutesLabel(minutes), selected = (timer as? SleepTimer.Minutes)?.minutes == minutes) {
                viewModel.setSleepMinutes(minutes)
                close()
            },
        )
    }
    add(
        MenuItem(itemEndLabel(state), "Stops before the next one starts", selected = timer == SleepTimer.ItemEnd) {
            viewModel.setSleepAtItemEnd()
            close()
        },
    )
}

/** Size, color, background and position of the text subtitles. Rows stay open so several parts can change in a row. */
private fun styleItems(state: PlayerUiState, viewModel: PlayerMenuActions): List<MenuItem> = buildList {
    val style = state.effectiveSubtitleStyle
    val groups = listOf(
        Triple("Size", "size", SubtitleStyles.SIZES),
        Triple("Color", "color", SubtitleStyles.COLORS),
        Triple("Background", "background", SubtitleStyles.BACKGROUNDS),
        Triple("Position", "position", SubtitleStyles.POSITIONS),
    )
    groups.forEach { (title, key, options) ->
        add(MenuItem(title, heading = true))
        options.forEach { (value, label) ->
            add(MenuItem(label, selected = style[key].equals(value, ignoreCase = true)) { viewModel.setSubtitleStyle(key, value) })
        }
        if (key == "background" && SubtitleStyles.boxed(style)) {
            // Left and right step through the swatches, OK moves to the next one.
            val boxColor = SubtitleStyles.boxColor(style)
            val colors = SubtitleStyles.BOX_COLORS.map { it.first }
            add(
                valueItem(
                    "Box color",
                    SubtitleStyles.boxColorLabel(boxColor),
                    PlayerIcons.Palette,
                    { viewModel.setSubtitleStyle(SubtitleStyles.BOX_COLOR_KEY, cycle(colors, boxColor)) },
                ) { step -> viewModel.setSubtitleStyle(SubtitleStyles.BOX_COLOR_KEY, stepIn(colors, boxColor, step)) },
            )
            val opacity = SubtitleStyles.boxOpacity(style)
            add(
                valueItem(
                    "Box opacity",
                    "$opacity%",
                    PlayerIcons.Contrast,
                    { viewModel.setSubtitleStyle(SubtitleStyles.BOX_OPACITY_KEY, SubtitleStyles.DEFAULT_BOX_OPACITY.toString()) },
                ) { step ->
                    val next = (opacity + step * SubtitleStyles.BOX_OPACITY_STEP).coerceIn(0, SubtitleStyles.BOX_OPACITY_MAX)
                    viewModel.setSubtitleStyle(SubtitleStyles.BOX_OPACITY_KEY, next.toString())
                },
            )
        }
        if (key == "size") {
            val free = SubtitleStyles.sizePercent(style)
            add(
                valueItem(
                    "Free size",
                    free?.let { "$it%" } ?: "By the size",
                    LucideIcons.Type,
                    { viewModel.setSubtitleStyle(SubtitleStyles.SIZE_PERCENT_KEY, "") },
                ) { step ->
                    val from = free ?: SubtitleStyles.shownSizePercent(style)
                    val next = (from + step * SubtitleStyles.SIZE_PERCENT_STEP).coerceIn(SubtitleStyles.SIZE_PERCENT_MIN, SubtitleStyles.SIZE_PERCENT_MAX)
                    viewModel.setSubtitleStyle(SubtitleStyles.SIZE_PERCENT_KEY, next.toString())
                },
            )
        }
        if (key == "position") {
            val free = SubtitleStyles.positionPercent(style)
            add(
                valueItem(
                    "Height",
                    free?.let { "$it% from the bottom" } ?: "By the position",
                    LucideIcons.ArrowLeftRight,
                    { viewModel.setSubtitleStyle(SubtitleStyles.POSITION_PERCENT_KEY, "") },
                ) { step ->
                    val from = free ?: SubtitleStyles.shownPositionPercent(style)
                    val next = (from + step * SubtitleStyles.POSITION_PERCENT_STEP).coerceIn(0, SubtitleStyles.POSITION_PERCENT_MAX)
                    viewModel.setSubtitleStyle(SubtitleStyles.POSITION_PERCENT_KEY, next.toString())
                },
            )
            // OK goes back to centered, left and right move the text across the picture.
            val across = SubtitleStyles.horizontalPercent(style)
            add(
                valueItem(
                    "Left to right",
                    SubtitleStyles.horizontalLabel(across),
                    LucideIcons.ArrowLeftRight,
                    { viewModel.setSubtitleStyle(SubtitleStyles.HORIZONTAL_PERCENT_KEY, "") },
                ) { step ->
                    val from = across ?: SubtitleStyles.CENTER_PERCENT
                    val next = (from + step * SubtitleStyles.HORIZONTAL_PERCENT_STEP).coerceIn(0, SubtitleStyles.HORIZONTAL_PERCENT_MAX)
                    viewModel.setSubtitleStyle(SubtitleStyles.HORIZONTAL_PERCENT_KEY, next.toString())
                },
            )
        }
    }
    add(MenuItem("Font", heading = true))
    val font = SubtitleStyles.font(style)
    SubtitleStyles.FONTS.forEach { (value, label) ->
        add(MenuItem(label, selected = font == value) { viewModel.setSubtitleStyle(SubtitleStyles.FONT_KEY, value) })
    }
    add(MenuItem("Saved to this profile", "Styled and picture subtitles keep the look of the file", heading = true))
}

/** What the audio settings row says, the settings that are on or Off. */
private fun soundSummary(state: PlayerUiState): String {
    val audio = state.playerSettings.audio
    val parts = listOfNotNull(
        "Clear dialog".takeIf { audio.dialog != "off" },
        "Night mode".takeIf { audio.night != "off" },
        "Leveling".takeIf { audio.leveling },
        EqPresets.label(audio.eq.preset, state.eqPresets).takeIf { !audio.eq.isFlat },
        "Boost ${audio.boost}%".takeIf { audio.boost != 100 },
        SoundLabels.DOWNMIX[audio.downmix].takeIf { audio.downmix != AudioSettings.DOWNMIX_AUTO },
        SoundLabels.balance(audio.balance).takeIf { audio.balance != 0 },
        SoundLabels.delay(audio.delayMs).takeIf { audio.delayMs != 0 },
        "Surround over ARC".takeIf { audio.keepSurroundOverArc },
    )
    return parts.joinToString(" · ").ifEmpty { "Off" }
}

private fun pictureSummary(state: PlayerUiState): String {
    val picture = state.playerSettings.picture
    val parts = listOfNotNull(
        "Brightness ${SoundLabels.signed(picture.brightness)}".takeIf { picture.brightness != 0 },
        "Contrast ${SoundLabels.signed(picture.contrast)}".takeIf { picture.contrast != 0 },
        "Saturation ${SoundLabels.signed(picture.saturation)}".takeIf { picture.saturation != 0 },
        SoundLabels.ASPECT[picture.aspect],
    )
    return parts.joinToString(" · ")
}

private fun styleSummary(state: PlayerUiState): String {
    val style = state.effectiveSubtitleStyle
    fun label(options: List<Pair<String, String>>, key: String) = options.firstOrNull { it.first.equals(style[key], ignoreCase = true) }?.second
    return listOfNotNull(label(SubtitleStyles.SIZES, "size"), label(SubtitleStyles.COLORS, "color")).joinToString(" · ")
}

/** Bookmark this moment, then the item's bookmarks to jump to, then the same list to remove from. */
private fun bookmarkItems(state: PlayerUiState, time: PlaybackTime, viewModel: PlayerMenuActions): List<MenuItem> = buildList {
    add(MenuItem("Bookmark this moment", formatTimecode(time.position), LucideIcons.BookMarked) { viewModel.addBookmark() })
    val bookmarks = state.bookmarks
    when {
        bookmarks == null -> add(MenuItem("Loading bookmarks", heading = true))
        bookmarks.isEmpty() -> add(MenuItem("No bookmarks yet", "Saved moments of this title show here", heading = true))
        else -> {
            add(MenuItem("Jump to", heading = true))
            bookmarks.forEach { bookmark ->
                add(MenuItem(formatTimecode(bookmark.position), bookmark.note, LucideIcons.Play) { viewModel.seekTo(bookmark.position) })
            }
            add(MenuItem("Remove", heading = true))
            bookmarks.forEach { bookmark ->
                add(MenuItem("Remove ${formatTimecode(bookmark.position)}", bookmark.note, LucideIcons.Trash2) { viewModel.removeBookmark(bookmark) })
            }
        }
    }
}

private fun clipLengthLabel(seconds: Int): String = when {
    seconds < 60 -> "$seconds seconds"
    seconds == 60 -> "1 minute"
    seconds % 60 == 0 -> "${seconds / 60} minutes"
    else -> "${seconds / 60} min ${seconds % 60} s"
}

/** Where the clip sits around the moment, then one row per length that cuts it. */
private fun clipItems(state: PlayerUiState, viewModel: PlayerMenuActions): List<MenuItem> = buildList {
    state.clipStatus?.let { add(MenuItem(it, heading = true)) }
    val max = state.clipMaxSeconds
    if (max == null) {
        add(MenuItem("Loading", "Checking how long a clip can be", heading = true))
        return@buildList
    }
    add(MenuItem("Ends at this moment", selected = state.clipEndsHere) { viewModel.setClipAnchor(true) })
    add(MenuItem("Starts at this moment", selected = !state.clipEndsHere) { viewModel.setClipAnchor(false) })
    add(MenuItem("Length", "Choosing a length cuts the clip. Find it on the Clips page.", heading = true))
    PlayerViewModel.CLIP_LENGTHS.filter { it <= max }.forEach { seconds ->
        val (start, length) = viewModel.clipSpan(seconds)
        add(
            MenuItem(clipLengthLabel(seconds), "${formatTimecode(start)} to ${formatTimecode(start + length)}", LucideIcons.Scissors) {
                viewModel.createClip(seconds)
            },
        )
    }
}

/**
 * The party page. Chat, the people, the queue and, for the host, the party's settings open
 * their own pages, the tabs of the web party panel. Reactions send without closing the menu.
 */
private fun partyItems(state: PlayerUiState, viewModel: PlayerMenuActions, open: (MenuPage?) -> Unit): List<MenuItem> {
    val view = state.party ?: return emptyList()
    return buildList {
        add(MenuItem(view.party.title, view.ended ?: "Hosted by ${view.party.hostName}", heading = true))
        val lastLine = view.chat.lastOrNull()?.let { "${it.author ?: "Someone"}: ${it.text}" }
        add(MenuItem("Chat", lastLine ?: "No messages yet", PlayerIcons.MessageCircle, chevron = true) { open(MenuPage.PARTY_CHAT) })
        val watching = view.members.count { it.watching }
        add(MenuItem("People", if (watching == 1) "1 watching now" else "$watching watching now", LucideIcons.Users, chevron = true) {
            open(MenuPage.PARTY_PEOPLE)
        })
        add(MenuItem("Queue", state.partyPanel.queue?.let(::queueSummary), PlayerIcons.ListVideo, chevron = true) { open(MenuPage.PARTY_QUEUE) })
        if (view.me.isHost && view.ended == null) {
            add(MenuItem("Party settings", "Guests, access and leaving", LucideIcons.Settings2, chevron = true) { open(MenuPage.PARTY_HOST) })
        }
        if (view.ended == null) {
            add(MenuItem("Send a reaction", heading = true))
            PartyReactions.KINDS.forEach { kind ->
                add(MenuItem(PartyReactions.LABELS[kind] ?: kind, icon = reactionLook(kind).icon) { viewModel.sendReaction(kind) })
            }
        }
        if (!view.me.isHost) {
            add(
                MenuItem("Leave the party", "Stops following the host and closes the player", LucideIcons.LogOut) {
                    viewModel.leaveParty()
                },
            )
        }
    }
}

/** Steps of the delay page in milliseconds. The rows stay open, so a run of presses moves the delay further. */
private val DELAY_STEPS = listOf(DELAY_FINE_MS, DELAY_COARSE_MS)
private const val DELAY_FINE_MS = SubtitleOffsets.STEP_MS
private const val DELAY_COARSE_MS = 500

/** The delay mesh members use for the drawn subtitle, rounded to the steps of the player. Null without one. */
private fun meshDelay(state: PlayerUiState): MeshSubtitleOffset? {
    val track = state.session?.subtitleTracks?.firstOrNull { it.index == state.textSubtitleIndex }
    val found = track?.trackKey?.let(state.meshOffsets::get) ?: return null
    return found.copy(offsetMs = SubtitleOffsets.clamp(found.offsetMs))
}

private fun delaySummary(state: PlayerUiState): String {
    val current = SubtitleOffsets.format(state.subtitleOffsetMs)
    val mesh = meshDelay(state)?.takeIf { it.offsetMs != state.subtitleOffsetMs } ?: return current
    return "$current, mesh members use ${SubtitleOffsets.format(mesh.offsetMs)}"
}

private fun delayItems(state: PlayerUiState, viewModel: PlayerMenuActions): List<MenuItem> = buildList {
    add(
        MenuItem(
            SubtitleOffsets.format(state.subtitleOffsetMs),
            state.subtitleOffsetError ?: "Saved for this file and profile",
            heading = true,
        ),
    )
    // The row stays once its delay is in use, so the focus keeps its place.
    meshDelay(state)?.let { mesh ->
        val members = if (mesh.members == 1) "A mesh member uses this" else "${mesh.members} mesh members use this"
        add(
            MenuItem(
                "Use ${SubtitleOffsets.format(mesh.offsetMs)}",
                "$members for this release",
                LucideIcons.Users,
                selected = mesh.offsetMs == state.subtitleOffsetMs,
            ) { viewModel.setSubtitleDelay(mesh.offsetMs) },
        )
    }
    DELAY_STEPS.forEach { step ->
        add(
            MenuItem("Show ${SubtitleOffsets.format(step).removePrefix("+")} later", icon = PlayerIcons.FastForward) {
                viewModel.nudgeSubtitleDelay(step)
            },
        )
    }
    DELAY_STEPS.forEach { step ->
        add(
            MenuItem("Show ${SubtitleOffsets.format(step).removePrefix("+")} earlier", icon = PlayerIcons.Rewind) {
                viewModel.nudgeSubtitleDelay(-step)
            },
        )
    }
    add(MenuItem("Reset to ${SubtitleOffsets.format(0)}", icon = LucideIcons.RotateCcw) { viewModel.resetSubtitleDelay() })
}

private fun qualitySummary(state: PlayerUiState): String {
    val pinned = state.pinnedVariant?.let { index -> state.variants.firstOrNull { it.trackIndex == index } }
    return when {
        pinned?.height != null -> "${pinned.height}p"
        state.variants.size > 1 -> "Automatic" + (state.playingHeight?.let { " · ${it}p" } ?: "")
        else -> state.choice.maxHeight?.let(TrackLabels::qualityLabel) ?: "Original"
    }
}

/** The height the party caps this viewer at, the host's quality. Null for the host, outside a party and without a cap. */
fun partyQualityCap(state: PlayerUiState): Int? {
    val party = state.party?.takeIf { !it.me.isHost && it.ended == null } ?: return null
    return PartyQuality.height(party.party.quality)
}

/**
 * The quality page. In a watch party a viewer other than the host sees only the choices at or
 * below the host's quality.
 */
private fun qualityItems(state: PlayerUiState, viewModel: PlayerMenuActions, close: () -> Unit): List<MenuItem> {
    val session = state.session ?: return emptyList()
    val sourceHeight = session.video?.height
    val cap = partyQualityCap(state)
    return buildList {
        cap?.let { add(MenuItem("The party plays up to ${TrackLabels.qualityLabel(it)}", heading = true)) }
        val ladder = state.variants.size > 1
        if (ladder) {
            add(
                MenuItem("Automatic", "Follows the connection's speed", selected = state.pinnedVariant == null) {
                    viewModel.selectVariant(null)
                    close()
                },
            )
            state.variants.filter { PartyQuality.allows(cap, it.height) }.sortedByDescending { it.bitrate ?: 0 }.forEach { variant ->
                add(
                    MenuItem(
                        variant.height?.let { "${it}p" } ?: "Variant ${variant.trackIndex + 1}",
                        variant.bitrate?.let { bitrateLabel(it.toLong()) },
                        selected = state.pinnedVariant == variant.trackIndex,
                    ) {
                        viewModel.selectVariant(variant.trackIndex)
                        close()
                    },
                )
            }
        }
        if (PartyQuality.allows(cap, sourceHeight)) {
            add(
                MenuItem(
                    "Original",
                    sourceHeight?.let { "${it}p source" },
                    selected = !ladder && state.choice.maxHeight == null,
                ) {
                    viewModel.selectQuality(null)
                    close()
                },
            )
        }
        val heights = (TrackLabels.QUALITY_HEIGHTS + listOfNotNull(cap)).distinct().sortedDescending()
        heights.filter { (sourceHeight == null || it < sourceHeight) && PartyQuality.allows(cap, it) }.forEach { height ->
            add(
                MenuItem(
                    TrackLabels.qualityLabel(height),
                    if (ladder) "Starts a new stream at this size" else null,
                    selected = !ladder && state.choice.maxHeight == height,
                ) {
                    viewModel.selectQuality(height)
                    close()
                },
            )
        }
        val hdrSource = session.video?.hdrType?.let { it != "SDR" } == true
        if (hdrSource) {
            add(MenuItem("HDR", heading = true))
            HDR_OPTIONS.forEach { (mode, labels) ->
                add(
                    MenuItem(labels.first, labels.second, selected = state.choice.hdrMode == mode) {
                        viewModel.selectHdrMode(mode)
                        close()
                    },
                )
            }
        }
        session.quality?.cap?.reasons?.forEach { add(MenuItem(it, heading = true)) }
    }
}

private fun infoItems(state: PlayerUiState): List<MenuItem> {
    val session = state.session ?: return emptyList()
    return buildList {
        add(MenuItem(TrackLabels.methodLabel(session.method), session.reasons.joinToString(" ").ifEmpty { null }, heading = true))
        session.video?.let { video ->
            val size = if (video.width != null && video.height != null) "${video.width}x${video.height}" else null
            val parts = listOfNotNull(video.codec?.uppercase(), size, video.hdrType?.takeIf { it != "SDR" })
            add(MenuItem("Video", parts.joinToString(" · ").ifEmpty { null }, heading = true))
        }
        state.playingHeight?.let { add(MenuItem("Playing", "${it}p", heading = true)) }
        val audioPosition = session.audioTracks.indexOfFirst { it.index == session.selectedAudioIndex }
        session.audioTracks.getOrNull(audioPosition)?.let { add(MenuItem("Audio", TrackLabels.audio(it, audioPosition), heading = true)) }
        val subtitle = state.burnedSubtitle ?: session.subtitleTracks.firstOrNull { it.index == state.textSubtitleIndex }
        subtitle?.let { add(MenuItem("Subtitles", subtitleDrawing(it), heading = true)) }
        if (session.partial != null) add(MenuItem("Playing while it downloads", "Switches to the library file once it is added", heading = true))
        session.quality?.cap?.let { cap ->
            cap.reasons.forEach { add(MenuItem("Quality limit", it, heading = true)) }
        }
    }
}

/** How a subtitle track reaches the screen. */
fun subtitleDrawing(track: PlaybackSubtitleTrack): String = when {
    track.assUrl != null -> "Styled subtitles drawn by the TV"
    track.supUrl != null -> "Picture subtitles drawn by the TV"
    track.textUrl != null -> "Text subtitles drawn by the TV"
    else -> "Drawn into the video by the server"
}

fun bitrateLabel(bitsPerSecond: Long): String = if (bitsPerSecond >= 1_000_000) {
    "%.1f Mbps".format(bitsPerSecond / 1_000_000.0)
} else {
    "${bitsPerSecond / 1000} kbps"
}

/**
 * The menu panel along the right edge. A list page focuses its chosen row, the main page and
 * lists without a choice focus their first row. A page without rows, such as while the next
 * item loads, keeps the focus on the panel itself, so the remote never loses it. refocusKey
 * names the playing session, and a new one puts the focus back on a row once the rows exist.
 */
@Composable
fun PlayerMenuPanel(page: MenuPage, items: List<MenuItem>, refocusKey: Any?, modifier: Modifier = Modifier) {
    // Pages whose rows stay open focus their first row, so a choice does not move the focus away from the row pressed.
    val chosen = if (page in STAY_OPEN_PAGES) -1 else items.indexOfFirst { it.selected && !it.heading }
    val focusIndex = chosen.takeIf { it >= 0 } ?: items.indexOfFirst { !it.heading }
    val focus = remember(page) { FocusRequester() }
    LaunchedEffect(page, focusIndex, refocusKey) { focus.tryRequestFocus() }
    Column(
        modifier
            .fillMaxHeight()
            .width(420.dp)
            .background(KinoraColors.Background.copy(alpha = 0.94f))
            .padding(top = Overscan.vertical, bottom = Overscan.vertical, start = 24.dp, end = Overscan.horizontal),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            if (page != MenuPage.MAIN) {
                Icon(PlayerIcons.ChevronLeft, contentDescription = null, tint = KinoraColors.Muted, modifier = Modifier.size(22.dp))
                Spacer(Modifier.width(6.dp))
            }
            Text(menuTitle(page), style = MaterialTheme.typography.headlineSmall, color = KinoraColors.Text)
        }
        Spacer(Modifier.size(16.dp))
        // Every row is composed, so the focused row exists even far down a long chapter list.
        val holder = if (focusIndex < 0) Modifier.focusRequester(focus).focusable() else Modifier
        Column(holder.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            if (items.isEmpty()) MenuHeading(MenuItem("Loading", "The options show once the stream is ready"))
            items.forEachIndexed { index, item ->
                if (item.heading) {
                    MenuHeading(item)
                } else {
                    MenuItemRow(item, if (index == focusIndex) Modifier.focusRequester(focus) else Modifier)
                }
            }
        }
    }
}

private val STAY_OPEN_PAGES = setOf(
    MenuPage.MAIN, MenuPage.PARTY, MenuPage.SUBTITLE_STYLE, MenuPage.BOOKMARKS, MenuPage.CLIP, MenuPage.SUBTITLE_SEARCH,
    MenuPage.SUBTITLE_SYNC, MenuPage.PARTY_PEOPLE, MenuPage.PARTY_INVITE, MenuPage.PARTY_QUEUE, MenuPage.PARTY_HOST,
    MenuPage.PARTY_START, MenuPage.SOUND, MenuPage.EQUALIZER, MenuPage.PICTURE, MenuPage.FRAME_STEP, MenuPage.SCREENSHOT,
    MenuPage.REMOTE_KEYS,
)

fun menuTitle(page: MenuPage): String = when (page) {
    MenuPage.MAIN -> "Options"
    MenuPage.AUDIO -> "Audio"
    MenuPage.SUBTITLES -> "Subtitles"
    MenuPage.SUBTITLE_DELAY -> "Subtitle delay"
    MenuPage.SUBTITLE_STYLE -> "Subtitle style"
    MenuPage.SPEED -> "Speed"
    MenuPage.BOOKMARKS -> "Bookmarks"
    MenuPage.LYRICS -> "Lyrics"
    MenuPage.CLIP -> "Make a clip"
    MenuPage.SECOND_SUBTITLE -> "Second subtitle"
    MenuPage.QUALITY -> "Quality"
    MenuPage.CHAPTERS -> "Chapters"
    MenuPage.SLEEP -> "Sleep timer"
    MenuPage.INFO -> "Playback info"
    MenuPage.PARTY -> "Watch party"
    MenuPage.VERSIONS -> "Version"
    MenuPage.SUBTITLE_SYNC -> "Sync to audio"
    MenuPage.SUBTITLE_SEARCH -> "Search online"
    MenuPage.SUBTITLE_LANGUAGE -> "Search language"
    MenuPage.PARTY_CHAT -> "Chat"
    MenuPage.PARTY_PEOPLE -> "People"
    MenuPage.PARTY_REMOVE -> "Remove from the party"
    MenuPage.PARTY_INVITE -> "Invite people"
    MenuPage.PARTY_QUEUE -> "Queue"
    MenuPage.PARTY_QUEUE_ENTRY -> "Queued title"
    MenuPage.PARTY_EPISODES -> "Episodes to queue"
    MenuPage.PARTY_HOST -> "Party settings"
    MenuPage.PARTY_QR -> "Guest link"
    MenuPage.PARTY_GUEST_COUNT -> "Most guests"
    MenuPage.PARTY_PIN -> "PIN"
    MenuPage.PARTY_LEAVE -> "When I leave"
    MenuPage.PARTY_JOINS -> "Join log"
    MenuPage.PARTY_END -> "End the watch party"
    MenuPage.PARTY_START -> "Start a watch party"
    MenuPage.PARTY_START_QUEUE -> "Episodes to queue"
    MenuPage.PARTY_START_LEAVE -> "When I leave"
    MenuPage.PARTY_START_PIN -> "PIN"
    MenuPage.SOUND -> "Audio settings"
    MenuPage.EQUALIZER -> "Equalizer"
    MenuPage.PICTURE -> "Picture"
    MenuPage.FRAME_STEP -> "Frame step"
    MenuPage.SCREENSHOT -> "Screenshot"
    MenuPage.REMOTE_KEYS -> "Remote buttons"
}

@Composable
private fun MenuHeading(item: MenuItem) {
    Column(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 6.dp)) {
        Text(item.title, style = MaterialTheme.typography.titleSmall, color = KinoraColors.Text)
        item.description?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted) }
    }
}

/**
 * One row of the list. An item brings new lambdas each time the rows are made, so they are called
 * through its latest version and [MenuRow] sees only what it draws.
 */
@Composable
private fun MenuItemRow(item: MenuItem, modifier: Modifier) {
    val latest = rememberUpdatedState(item)
    val adjust = remember<(Int) -> Unit> { { step -> latest.value.adjust?.invoke(step) } }
    MenuRow(
        title = item.title,
        description = item.description,
        icon = item.icon,
        selected = item.selected,
        chevron = item.chevron,
        value = item.value,
        onClick = remember { { latest.value.onClick() } },
        adjust = adjust.takeIf { item.adjust != null },
        modifier = modifier,
    )
}

/** A row as drawn. It composes again only when one of the values it shows changes. */
@Composable
internal fun MenuRow(
    title: String,
    description: String?,
    icon: ImageVector?,
    selected: Boolean,
    chevron: Boolean,
    value: String?,
    onClick: () -> Unit,
    adjust: ((Int) -> Unit)?,
    modifier: Modifier = Modifier,
) {
    // Left and right change the value of an adjustable row in place of moving the focus.
    val adjustKeys = if (adjust == null) {
        Modifier
    } else {
        Modifier.onPreviewKeyEvent { event ->
            val step = when (event.key) {
                Key.DirectionLeft -> -1
                Key.DirectionRight -> 1
                else -> return@onPreviewKeyEvent false
            }
            if (event.type == KeyEventType.KeyDown) adjust(step)
            true
        }
    }
    Surface(
        onClick = onClick,
        shape = ClickableSurfaceDefaults.shape(RoundedCornerShape(8.dp)),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1f),
        colors = ClickableSurfaceDefaults.colors(
            containerColor = Color.Transparent,
            contentColor = KinoraColors.Text,
            focusedContainerColor = Color.White,
            focusedContentColor = Color.Black,
        ),
        modifier = modifier.then(adjustKeys).fillMaxWidth(),
    ) {
        Row(Modifier.padding(horizontal = 12.dp, vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
            val leading = icon ?: if (selected) LucideIcons.Check else null
            if (leading != null) {
                Icon(leading, contentDescription = null, modifier = Modifier.size(22.dp))
            } else {
                Spacer(Modifier.size(22.dp))
            }
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Text(title, style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                description?.let {
                    Text(it, style = MaterialTheme.typography.bodySmall, maxLines = 2, overflow = TextOverflow.Ellipsis)
                }
            }
            value?.let {
                Icon(PlayerIcons.ChevronLeft, contentDescription = null, modifier = Modifier.size(18.dp))
                Text(it, style = MaterialTheme.typography.titleSmall, maxLines = 1, modifier = Modifier.padding(horizontal = 4.dp))
                Icon(LucideIcons.ChevronRight, contentDescription = "Left and right change it", modifier = Modifier.size(18.dp))
            }
            if (icon != null && selected) Icon(LucideIcons.Check, contentDescription = null, modifier = Modifier.size(20.dp))
            if (chevron) Icon(LucideIcons.ChevronRight, contentDescription = null, modifier = Modifier.size(20.dp))
        }
    }
}
