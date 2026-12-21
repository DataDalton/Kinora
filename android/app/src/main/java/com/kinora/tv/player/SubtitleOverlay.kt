package com.kinora.tv.player

import android.graphics.Typeface
import android.os.Handler
import android.os.Looper
import android.text.TextPaint
import android.view.Choreographer
import android.view.View
import android.view.ViewGroup
import androidx.annotation.OptIn
import androidx.media3.common.Player
import androidx.media3.common.text.Cue
import androidx.media3.common.util.UnstableApi
import androidx.media3.ui.AspectRatioFrameLayout
import androidx.media3.ui.PlayerView
import androidx.media3.ui.SubtitleView
import com.kinora.tv.core.playback.CueTimeline
import com.kinora.tv.core.playback.TimedCues
import kotlin.math.roundToInt

/** Runs a frame callback with a display frame, on the main thread. */
interface FrameScheduler {
    /** Runs the callback with the next frame, or with the first one after delayMs. */
    fun post(callback: Choreographer.FrameCallback, delayMs: Long)

    fun remove(callback: Choreographer.FrameCallback)
}

private object DisplayFrames : FrameScheduler {
    override fun post(callback: Choreographer.FrameCallback, delayMs: Long) =
        Choreographer.getInstance().postFrameCallbackDelayed(callback, delayMs)

    override fun remove(callback: Choreographer.FrameCallback) = Choreographer.getInstance().removeFrameCallback(callback)
}

/**
 * Draws the chosen subtitle track over the video at the playback position moved by the track's
 * delay. A libass track draws on every display frame while it plays, since its lines can move.
 * Cues draw when one starts or ends. Nothing runs without a track or while paused, until the
 * player, the track, its delay, the style or the size changes, see [refresh]. Text, picture and
 * fallback SSA cues go to a SubtitleView, ASS tracks rendered by libass to an [AssOverlayView].
 * Both sit in the player's content frame, so they cover the picture and keep its aspect ratio. A
 * second text track, for language learners, draws along the top in [topView]. A left to right place
 * from the subtitle style moves text cues sideways, see [setHorizontal].
 */
@OptIn(UnstableApi::class)
class SubtitleOverlay(
    private val player: Player,
    playerView: PlayerView,
    private val frames: FrameScheduler = DisplayFrames,
) : Choreographer.FrameCallback {
    val subtitleView = SubtitleView(playerView.context)
    val topView = SubtitleView(playerView.context)
    private val assView = AssOverlayView(playerView.context)
    private var second: LoadedSubtitle.Cues? = null
    private var secondOffsetMs = 0L
    private var shownTop: List<TimedCues<Cue>> = emptyList()
    private var source: LoadedSubtitle? = null
    private var offsetMs = 0L
    private var shownEvents: List<TimedCues<Cue>> = emptyList()
    private var lastRenderedMs = Long.MIN_VALUE
    private var running = false

    /** The frames still drawn while paused, since the position can move a little after a pause or a seek. */
    private var settleFrames = 0

    /** True while libass was busy with an older frame, so the wanted one has to be asked for again. */
    private var frameRefused = false
    private val main = Handler(Looper.getMainLooper())
    private val onSourceReady: () -> Unit = { main.post(::refresh) }
    private val playerEvents = object : Player.Listener {
        // Play, pause, seeks, speed and video size changes all arrive here.
        override fun onEvents(player: Player, events: Player.Events) = refresh()
    }
    private var usingFallback = false
    private var horizontalPercent: Int? = null
    private val measurePaint = TextPaint(TextPaint.ANTI_ALIAS_FLAG)
    private var sizeFraction = 0f

    init {
        // Media3's own subtitle view stays empty, since the player draws every track here.
        playerView.subtitleView?.visibility = View.GONE
        val frame = playerView.findViewById<AspectRatioFrameLayout>(androidx.media3.ui.R.id.exo_content_frame)
        val parent: ViewGroup = frame ?: playerView
        val match = ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
        parent.addView(assView, match)
        parent.addView(subtitleView, match)
        parent.addView(topView, match)
        // A new size changes where a moved cue fits, so the shown cues are placed again.
        subtitleView.addOnLayoutChangeListener { _, left, top, right, bottom, oldLeft, oldTop, oldRight, oldBottom ->
            if (right - left == oldRight - oldLeft && bottom - top == oldBottom - oldTop) return@addOnLayoutChangeListener
            if (horizontalPercent != null) refreshCues()
            // libass renders at the size of the area, which all three views share.
            refresh()
        }
    }

    /**
     * Places text cues with their center at percent of the picture width, pushed inward to stay
     * on the picture, or centered as the file sets them when percent is null. typeface and
     * sizeFraction are the style's, used to measure the text the way the subtitle view draws it.
     */
    fun setHorizontal(percent: Int?, typeface: Typeface?, sizeFraction: Float) {
        if (percent == horizontalPercent && typeface == measurePaint.typeface && sizeFraction == this.sizeFraction) return
        horizontalPercent = percent
        measurePaint.typeface = typeface
        this.sizeFraction = sizeFraction
        refreshCues()
        refresh()
    }

    private fun refreshCues() {
        showEvents(shownEvents)
        shownTop = emptyList()
    }

    /** Shows this text track along the top from the next frame, null for none, with its delay. */
    fun setSecondSource(next: LoadedSubtitle.Cues?, offsetMs: Int) {
        if (next === second && offsetMs.toLong() == secondOffsetMs) return
        secondOffsetMs = offsetMs.toLong()
        if (next !== second) {
            second = next
            shownTop = emptyList()
            topView.setCues(emptyList())
        }
        refresh()
    }

    /** Shows this track from the next frame, null for none. */
    fun setSource(next: LoadedSubtitle?) {
        if (next === source) return
        source?.onReady = null
        source = next
        next?.onReady = onSourceReady
        usingFallback = false
        showEvents(emptyList())
        assView.track = (next as? LoadedSubtitle.Styled)?.track
        refresh()
    }

    /** The delay of the shown track. Positive values show the text later. */
    fun setOffset(milliseconds: Int) {
        if (milliseconds.toLong() == offsetMs) return
        offsetMs = milliseconds.toLong()
        refresh()
    }

    fun start() {
        if (running) return
        running = true
        player.addListener(playerEvents)
        refresh()
    }

    fun stop() {
        if (!running) return
        running = false
        player.removeListener(playerEvents)
        frames.remove(this)
    }

    /** Draws with the next frame, whatever the overlay was waiting for. */
    private fun refresh() {
        if (!running) return
        lastRenderedMs = Long.MIN_VALUE
        settleFrames = SETTLE_FRAMES
        frames.remove(this)
        if (source != null || second != null) frames.post(this, 0)
    }

    override fun doFrame(frameTimeNanos: Long) {
        if (!running) return
        draw(player.currentPosition - offsetMs)
        drawTop(player.currentPosition - secondOffsetMs)
        val delayMs = nextFrameDelayMs() ?: return
        frames.post(this, delayMs)
    }

    /** How long the picture on screen stays right, null until something other than time changes it. */
    private fun nextFrameDelayMs(): Long? {
        if (!player.isPlaying) {
            if (settleFrames > 0) settleFrames--
            return if (settleFrames > 0 || frameRefused) 0 else null
        }
        val current = source
        if (current is LoadedSubtitle.Styled && !current.track.failed) return 0
        val position = player.currentPosition
        val untilChangeMs = minOf(
            untilChange(position - offsetMs) { time ->
                when (current) {
                    is LoadedSubtitle.Cues -> current.timeline.nextChange(time)
                    is LoadedSubtitle.Pictures -> current.cues.nextChange(time)
                    is LoadedSubtitle.Styled -> current.fallback.timeline()?.nextChange(time)
                    null -> null
                }
            },
            untilChange(position - secondOffsetMs) { time -> second?.timeline?.nextChange(time) },
        )
        // The position is read again shortly before the change, so it shows with its own frame.
        val speed = player.playbackParameters.speed.coerceAtLeast(MIN_SPEED)
        return ((untilChangeMs / speed).toLong() - WAKE_LEAD_MS).coerceIn(0, MAX_WAIT_MS)
    }

    /** The playback time until a track changes, Long.MAX_VALUE when it never does. */
    private inline fun untilChange(timeMs: Long, nextChangeUs: (Long) -> Long?): Long {
        val change = nextChangeUs(timeMs * 1000)?.takeIf { it != Long.MAX_VALUE } ?: return Long.MAX_VALUE
        return change / 1000 - timeMs
    }

    private fun draw(timeMs: Long) {
        frameRefused = false
        when (val current = source) {
            null -> Unit

            is LoadedSubtitle.Cues -> showCuesAt(current.timeline, timeMs)

            is LoadedSubtitle.Pictures -> {
                val events = current.cues.at(timeMs * 1000)
                if (events !== shownEvents) showEvents(events)
            }

            is LoadedSubtitle.Styled -> {
                if (current.track.failed) {
                    if (!usingFallback) {
                        // libass failed, so the rest of the track draws with Media3's SSA parser.
                        usingFallback = true
                        assView.track = null
                    }
                    current.fallback.timeline()?.let { showCuesAt(it, timeMs) }
                    return
                }
                if (timeMs == lastRenderedMs) return
                val video = player.videoSize
                val width = assView.width
                val height = assView.height
                current.track.setSizes(
                    width,
                    height,
                    video.width.takeIf { it > 0 } ?: width,
                    video.height.takeIf { it > 0 } ?: height,
                )
                val taken = current.track.requestFrame(timeMs) {
                    assView.postInvalidateOnAnimation()
                    // A paused player asks for no more frames, so the fallback is started from here.
                    if (current.track.failed) onSourceReady()
                }
                if (taken) lastRenderedMs = timeMs else frameRefused = !current.track.failed
            }
        }
    }

    private fun showCuesAt(timeline: CueTimeline<Cue>, timeMs: Long) {
        val events = timeline.at(timeMs * 1000)
        if (events !== shownEvents) showEvents(events)
    }

    private fun drawTop(timeMs: Long) {
        val timeline = second?.timeline ?: return
        val events = timeline.at(timeMs * 1000)
        if (events === shownTop) return
        shownTop = events
        topView.setCues(events.flatMap { it.cues }.map { placed(atTop(it), topView) })
    }

    /** The cue moved to the top of the picture, whatever line its file gave it. */
    private fun atTop(cue: Cue): Cue = cue.buildUpon()
        .setLine(TOP_LINE_FRACTION, Cue.LINE_TYPE_FRACTION)
        .setLineAnchor(Cue.ANCHOR_TYPE_START)
        .build()

    private fun showEvents(events: List<TimedCues<Cue>>) {
        shownEvents = events
        subtitleView.setCues(events.flatMap { it.cues }.map { placed(it, subtitleView) })
    }

    /**
     * The cue moved sideways to the style's place. Picture cues and cues with their own width
     * keep the file's placement. The text is measured at the width it has when centered, so a
     * moved cue never wraps more than a centered one.
     */
    private fun placed(cue: Cue, view: SubtitleView): Cue {
        val percent = horizontalPercent ?: return cue
        val text = cue.text
        if (cue.bitmap != null || text == null || cue.size != Cue.DIMEN_UNSET) return cue
        val parentWidth = (view.width - view.paddingLeft - view.paddingRight).toFloat()
        val parentHeight = (view.height - view.paddingTop - view.paddingBottom).toFloat()
        var textWidth = 0f
        if (parentWidth > 0f && parentHeight > 0f) {
            measurePaint.textSize = sizeFraction * parentHeight
            val padding = (measurePaint.textSize * INNER_PADDING_RATIO).roundToInt() * 2f
            val available = parentWidth - padding
            val widest = text.toString().split('\n').maxOf { line -> measurePaint.measureText(line) }
            textWidth = minOf(widest, available) + padding + MEASURE_SLACK_PX
        }
        val center = SubtitleStyles.centerFraction(percent, textWidth, parentWidth)
        return cue.buildUpon().setPosition(center).setPositionAnchor(Cue.ANCHOR_TYPE_MIDDLE).build()
    }

    private companion object {
        /** Frames drawn after a change while paused. */
        const val SETTLE_FRAMES = 15

        /** How long before a cue starts or ends the overlay goes back to drawing every frame. */
        const val WAKE_LEAD_MS = 50L

        /** The longest wait between two looks at the position. */
        const val MAX_WAIT_MS = 1000L

        /** Keeps the wait finite, whatever speed the player reports. */
        const val MIN_SPEED = 0.1f

        /** Share of the picture height above the second subtitle. */
        const val TOP_LINE_FRACTION = 0.05f

        /** Media3's subtitle painter pads each side of a text block by this share of the text size. */
        const val INNER_PADDING_RATIO = 0.125f

        /** Extra width for styled spans and rounding, so a pushed block never touches the edge. */
        const val MEASURE_SLACK_PX = 4f
    }
}
