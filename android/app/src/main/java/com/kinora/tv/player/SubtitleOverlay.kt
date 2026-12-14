package com.kinora.tv.player

import android.graphics.Typeface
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

/**
 * Draws the chosen subtitle track over the video on every display frame, at the playback
 * position moved by the track's delay. Text, picture and fallback SSA cues go to a
 * SubtitleView, ASS tracks rendered by libass to an [AssOverlayView]. Both sit in the player's
 * content frame, so they cover the picture and keep its aspect ratio. A second text track, for
 * language learners, draws along the top in [topView]. A left to right place from the
 * subtitle style moves text cues sideways, see [setHorizontal].
 */
@OptIn(UnstableApi::class)
class SubtitleOverlay(private val player: Player, playerView: PlayerView) : Choreographer.FrameCallback {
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
            if (horizontalPercent != null && (right - left != oldRight - oldLeft || bottom - top != oldBottom - oldTop)) refreshCues()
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
    }

    private fun refreshCues() {
        showEvents(shownEvents)
        shownTop = emptyList()
    }

    /** Shows this text track along the top from the next frame, null for none, with its delay. */
    fun setSecondSource(next: LoadedSubtitle.Cues?, offsetMs: Int) {
        secondOffsetMs = offsetMs.toLong()
        if (next === second) return
        second = next
        shownTop = emptyList()
        topView.setCues(emptyList())
    }

    /** Shows this track from the next frame, null for none. */
    fun setSource(next: LoadedSubtitle?) {
        if (next === source) return
        source = next
        usingFallback = false
        showEvents(emptyList())
        assView.track = (next as? LoadedSubtitle.Styled)?.track
        lastRenderedMs = Long.MIN_VALUE
    }

    /** The delay of the shown track. Positive values show the text later. */
    fun setOffset(milliseconds: Int) {
        if (milliseconds.toLong() == offsetMs) return
        offsetMs = milliseconds.toLong()
        lastRenderedMs = Long.MIN_VALUE
    }

    fun start() {
        if (running) return
        running = true
        Choreographer.getInstance().postFrameCallback(this)
    }

    fun stop() {
        running = false
        Choreographer.getInstance().removeFrameCallback(this)
    }

    override fun doFrame(frameTimeNanos: Long) {
        if (!running) return
        draw(player.currentPosition - offsetMs)
        drawTop(player.currentPosition - secondOffsetMs)
        Choreographer.getInstance().postFrameCallback(this)
    }

    private fun draw(timeMs: Long) {
        when (val current = source) {
            null -> Unit

            is LoadedSubtitle.Cues -> showCuesAt(current.timeline, timeMs)

            is LoadedSubtitle.Styled -> {
                if (current.track.failed) {
                    if (!usingFallback) {
                        // libass failed, so the rest of the track draws with Media3's SSA parser.
                        usingFallback = true
                        assView.track = null
                    }
                    showCuesAt(current.fallback, timeMs)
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
                if (current.track.requestFrame(timeMs) { assView.postInvalidateOnAnimation() }) lastRenderedMs = timeMs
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
        /** Share of the picture height above the second subtitle. */
        const val TOP_LINE_FRACTION = 0.05f

        /** Media3's subtitle painter pads each side of a text block by this share of the text size. */
        const val INNER_PADDING_RATIO = 0.125f

        /** Extra width for styled spans and rounding, so a pushed block never touches the edge. */
        const val MEASURE_SLACK_PX = 4f
    }
}
