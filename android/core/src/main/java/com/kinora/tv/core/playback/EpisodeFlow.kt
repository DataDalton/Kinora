package com.kinora.tv.core.playback

import com.kinora.tv.core.model.PlaybackMarker
import com.kinora.tv.core.model.PlaybackNextItem

/** Marker rules shared with the web player. */
object Markers {
    /** Without a credits marker the next episode card appears this long before the end. */
    const val UP_NEXT_LEAD_SECONDS = 30.0

    /** Seconds the next episode card counts down before the next episode starts. */
    const val UP_NEXT_COUNTDOWN_SECONDS = 10

    /** Episodes in a row without input before the player asks whether anyone is watching. */
    const val DEFAULT_STILL_WATCHING_AFTER = 3

    /** A marker shorter than this is ignored. */
    private const val MIN_MARKER_SECONDS = 1.0

    val SKIP_LABELS = mapOf(
        "intro" to "Skip intro",
        "recap" to "Skip recap",
        "credits" to "Skip credits",
        "preview" to "Skip preview",
    )

    fun usable(markers: List<PlaybackMarker>): List<PlaybackMarker> = markers
        .filter { it.start.isFinite() && it.end.isFinite() && it.end - it.start >= MIN_MARKER_SECONDS }
        .sortedBy { it.start }

    fun at(markers: List<PlaybackMarker>, time: Double): PlaybackMarker? = markers.firstOrNull { time >= it.start && time < it.end }

    /**
     * Where the next episode card appears. The first credits marker starting in the second half
     * wins, otherwise UP_NEXT_LEAD_SECONDS before the end. Null while the duration is unknown.
     */
    fun upNextStart(markers: List<PlaybackMarker>, duration: Double): Double? {
        if (!(duration > 0)) return null
        val credits = markers.firstOrNull { it.kind == "credits" && it.start > duration / 2 && it.start < duration }
        return credits?.start ?: (duration - UP_NEXT_LEAD_SECONDS).coerceAtLeast(0.0)
    }
}

/** The profile settings that decide what the player does on its own. stillWatchingAfter 0 never asks. */
data class EpisodeFlowPrefs(
    val autoSkipIntro: Boolean = false,
    val autoSkipCredits: Boolean = false,
    val stillWatchingAfter: Int = Markers.DEFAULT_STILL_WATCHING_AFTER,
)

/**
 * Counts the episodes started on their own in a row, across player screens for as long as the
 * app runs. Any key press sets it back to zero.
 */
class AutoplayStreak {
    @Volatile
    var count: Int = 0
        private set

    fun increment() {
        count += 1
    }

    fun reset() {
        count = 0
    }
}

/** What the player shows. upNextSeconds is null when the card has no countdown. */
data class EpisodeFlowState(
    val skipMarker: PlaybackMarker? = null,
    val upNext: PlaybackNextItem? = null,
    val upNextSeconds: Int? = null,
    val stillWatching: Boolean = false,
)

/** Something the flow asks the player to do. */
sealed interface FlowAction {
    data class Seek(val seconds: Double) : FlowAction

    data class PlayNext(val item: PlaybackNextItem) : FlowAction

    data object Pause : FlowAction
}

/**
 * Skip buttons, automatic skips, the next episode card with its countdown, and the still
 * watching prompt, driven by the playing position. The player calls [update] as the position
 * moves and [tick] once a second, and carries out the returned actions. The rules match the
 * web player's useEpisodeFlow.
 */
class EpisodeFlow(private val streak: AutoplayStreak, private var prefs: EpisodeFlowPrefs = EpisodeFlowPrefs()) {
    private var markers: List<PlaybackMarker> = emptyList()
    private var nextItem: PlaybackNextItem? = null
    private var autoplay = true
    private var mediaKey: String? = null
    private var position = 0.0
    private var duration = 0.0
    private var playing = false
    private var ended = false
    private var dismissed = false
    private var stillWatching = false
    private var cardShown = false
    private var secondsLeft: Int? = null
    private val autoSkipped = mutableSetOf<String>()

    var state: EpisodeFlowState = EpisodeFlowState()
        private set

    fun setPrefs(value: EpisodeFlowPrefs) {
        prefs = value
    }

    /**
     * The item playing. Another item starts with a fresh card and prompt, a new session of the
     * same item, such as after a quality change, keeps the dismissal.
     */
    fun setItem(key: String, markers: List<PlaybackMarker>, next: PlaybackNextItem?, autoplay: Boolean) {
        if (key != mediaKey) {
            mediaKey = key
            dismissed = false
            stillWatching = false
        }
        this.markers = Markers.usable(markers)
        this.nextItem = next
        this.autoplay = autoplay
        refresh()
    }

    fun setAutoplay(value: Boolean) {
        autoplay = value
        if (!value) {
            secondsLeft = null
        } else if (cardShown && secondsLeft == null) {
            secondsLeft = Markers.UP_NEXT_COUNTDOWN_SECONDS
        }
        refresh()
    }

    /** The position, duration and play state changed. Returns automatic skips to carry out. */
    fun update(position: Double, duration: Double, playing: Boolean, ended: Boolean): List<FlowAction> {
        this.position = position
        this.duration = duration
        this.playing = playing
        this.ended = ended
        val start = cardStart()
        // Seeking back before the card shows it again when the position returns.
        if (dismissed && start != null && !ended && position < start - REARM_MARGIN_SECONDS) dismissed = false
        val actions = mutableListOf<FlowAction>()
        val active = Markers.at(markers, position)
        val key = mediaKey
        if (active != null && key != null) {
            val skipKey = "$key|${active.kind}:${active.start}"
            if (skipKey !in autoSkipped) {
                val opening = active.kind == "intro" || active.kind == "recap"
                if (opening && prefs.autoSkipIntro) {
                    autoSkipped += skipKey
                    actions += FlowAction.Seek(active.end)
                } else if (active.kind == "credits" && prefs.autoSkipCredits) {
                    autoSkipped += skipKey
                    val next = nextItem
                    if (next != null && autoplay) {
                        actions += startNext(automatic = true)
                    } else {
                        actions += FlowAction.Seek(active.end)
                    }
                }
            }
        }
        refresh()
        return actions
    }

    /** One second passed. Counts the card down while the video plays or has ended. */
    fun tick(): List<FlowAction> {
        val left = secondsLeft ?: return emptyList()
        if (left <= 0 || !(playing || ended) || !cardShown) return emptyList()
        val next = left - 1
        secondsLeft = next
        val actions = if (next == 0) startNext(automatic = true) else emptyList()
        refresh()
        return actions
    }

    fun skip(): FlowAction? = state.skipMarker?.let { FlowAction.Seek(it.end) }

    fun playNow(): List<FlowAction> {
        val actions = startNext(automatic = false)
        refresh()
        return actions
    }

    fun cancelNext() {
        dismissed = true
        secondsLeft = null
        refresh()
    }

    fun keepWatching(): List<FlowAction> {
        stillWatching = false
        val actions = startNext(automatic = false)
        refresh()
        return actions
    }

    fun dismissStillWatching() {
        stillWatching = false
        dismissed = true
        refresh()
    }

    /** A key was pressed, so someone is watching. */
    fun userInput() = streak.reset()

    private fun startNext(automatic: Boolean): List<FlowAction> {
        val next = nextItem ?: return emptyList()
        if (automatic) {
            val limit = prefs.stillWatchingAfter
            if (limit > 0 && streak.count >= limit) {
                stillWatching = true
                secondsLeft = null
                return listOf(FlowAction.Pause)
            }
            streak.increment()
        } else {
            streak.reset()
        }
        return listOf(FlowAction.PlayNext(next))
    }

    private fun cardStart(): Double? = if (nextItem != null) Markers.upNextStart(markers, duration) else null

    private fun refresh() {
        val start = cardStart()
        val inRange = start != null && (ended || position >= start)
        val showCard = inRange && !dismissed && !stillWatching && nextItem != null
        // The countdown starts each time the card appears and stops when it goes.
        if (showCard != cardShown) {
            cardShown = showCard
            secondsLeft = if (showCard && autoplay) Markers.UP_NEXT_COUNTDOWN_SECONDS else null
        }
        val active = Markers.at(markers, position)
        // The card offers the next episode during the credits, so Skip credits shows only without it.
        val skipMarker = if (active != null && !(active.kind == "credits" && showCard)) active else null
        state = EpisodeFlowState(
            skipMarker = skipMarker,
            upNext = if (showCard) nextItem else null,
            upNextSeconds = if (showCard && autoplay) secondsLeft else null,
            stillWatching = stillWatching,
        )
    }

    companion object {
        /** A seek back this far before the card's start shows a dismissed card again later. */
        const val REARM_MARGIN_SECONDS = 1.0
    }
}
