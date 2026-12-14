package com.kinora.tv.player

import android.view.View
import android.view.ViewGroup
import androidx.annotation.OptIn
import androidx.media3.common.Effect
import androidx.media3.common.util.UnstableApi
import androidx.media3.effect.Brightness
import androidx.media3.effect.Contrast
import androidx.media3.effect.HslAdjustment
import androidx.media3.ui.AspectRatioFrameLayout
import androidx.media3.ui.PlayerView
import com.kinora.tv.core.model.PictureSettings

/**
 * The picture settings on the video. Brightness, contrast and saturation run as Media3 video
 * effects, only while one of them is off its default. The aspect modes scale the video surface
 * inside the player's content frame, which keeps its fit to the picture, so subtitles stay on
 * screen in every mode.
 */
@OptIn(UnstableApi::class)
object PictureLook {
    /** The video effects for the settings, empty at the defaults. */
    fun effects(picture: PictureSettings): List<Effect> = buildList {
        if (picture.brightness != 0) add(Brightness(picture.brightness / PERCENT))
        if (picture.contrast != 0) add(Contrast(picture.contrast / PERCENT))
        if (picture.saturation != 0) add(HslAdjustment.Builder().adjustSaturation(picture.saturation.toFloat()).build())
    }

    /**
     * The horizontal and vertical scale of the video surface for an aspect mode. videoAspect is
     * the width over the height of the video as it is drawn to fit, viewAspect the same of the
     * screen area. The surface starts at the fitted size, so fit is one in both directions.
     */
    fun surfaceScale(aspect: String, videoAspect: Float, viewAspect: Float): Pair<Float, Float> {
        if (videoAspect <= 0f || viewAspect <= 0f) return 1f to 1f
        // The fitted size as shares of the view's width and height.
        val fitWidth = if (videoAspect > viewAspect) 1f else videoAspect / viewAspect
        val fitHeight = if (videoAspect > viewAspect) viewAspect / videoAspect else 1f
        return when (aspect) {
            PictureSettings.ASPECT_FILL -> maxOf(1f / fitWidth, 1f / fitHeight).let { it to it }
            PictureSettings.ASPECT_STRETCH -> 1f / fitWidth to 1f / fitHeight
            PictureSettings.ASPECT_ZOOM -> ZOOM to ZOOM
            else -> FORCED_ASPECTS[aspect]?.let { target ->
                val width = if (target > viewAspect) 1f else target / viewAspect
                val height = if (target > viewAspect) viewAspect / target else 1f
                width / fitWidth to height / fitHeight
            } ?: (1f to 1f)
        }
    }

    private const val PERCENT = 100f

    /** How much zoom enlarges the fitted picture, enough to take the bars off a wide film inside a 16:9 frame. */
    const val ZOOM = 4f / 3f
    private val FORCED_ASPECTS = mapOf("4:3" to 4f / 3f, "16:9" to 16f / 9f, "21:9" to 21f / 9f)
}

/**
 * Applies an aspect mode to a player view. It scales the video surface and lets it reach past
 * the content frame, and applies again whenever the view or the video changes size.
 */
@OptIn(UnstableApi::class)
class AspectApplier(private val playerView: PlayerView) : View.OnLayoutChangeListener {
    private var aspect = PictureSettings.ASPECT_FIT
    private var videoAspect = 0f

    init {
        playerView.resizeMode = AspectRatioFrameLayout.RESIZE_MODE_FIT
        playerView.clipChildren = false
        playerView.findViewById<ViewGroup>(androidx.media3.ui.R.id.exo_content_frame)?.clipChildren = false
        playerView.addOnLayoutChangeListener(this)
    }

    fun set(mode: String, video: Float) {
        if (mode == aspect && video == videoAspect) return
        aspect = mode
        videoAspect = video
        apply()
    }

    override fun onLayoutChange(view: View, left: Int, top: Int, right: Int, bottom: Int, oldLeft: Int, oldTop: Int, oldRight: Int, oldBottom: Int) {
        if (right - left != oldRight - oldLeft || bottom - top != oldBottom - oldTop) apply()
    }

    private fun apply() {
        val surface = playerView.videoSurfaceView ?: return
        val width = playerView.width
        val height = playerView.height
        if (width <= 0 || height <= 0) return
        val (scaleX, scaleY) = PictureLook.surfaceScale(aspect, videoAspect, width.toFloat() / height)
        surface.scaleX = scaleX
        surface.scaleY = scaleY
    }
}
