package com.kinora.tv.player

import android.content.Context
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.view.Surface
import android.view.SurfaceHolder
import android.view.SurfaceView
import android.view.Window
import androidx.annotation.OptIn
import androidx.media3.common.Format
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.video.VideoFrameMetadataListener
import com.kinora.tv.core.playback.FrameRateMatching
import com.kinora.tv.core.playback.FrameRates

/**
 * Matches the screen to the video's frame rate. Media3 reports the format of every frame it is
 * about to show, and each new frame rate is applied on the main thread. In SEAMLESS mode the
 * rate goes to Surface.setFrameRate, which the system uses where the screen switches without a
 * blank. In SWITCH mode the window asks for the display mode whose refresh rate the frame rate
 * divides. [release] gives the screen back its own rate.
 */
@OptIn(UnstableApi::class)
class FrameRateMatcher(private val context: Context, private val window: Window?, private val mode: FrameRateMatching) :
    VideoFrameMetadataListener {
    private val main = Handler(Looper.getMainLooper())
    private var surfaceView: SurfaceView? = null

    @Volatile
    private var reportedRate = 0f
    private var appliedRate = 0f
    private var switchedMode = false

    private val surfaceCallback = object : SurfaceHolder.Callback {
        override fun surfaceCreated(holder: SurfaceHolder) {
            if (appliedRate > 0f) setSurfaceRate(holder.surface, appliedRate)
        }

        override fun surfaceChanged(holder: SurfaceHolder, format: Int, width: Int, height: Int) = Unit

        override fun surfaceDestroyed(holder: SurfaceHolder) = Unit
    }

    /** The view the video draws on. Its surface receives the frame rate. */
    fun attach(view: SurfaceView?) {
        surfaceView?.holder?.removeCallback(surfaceCallback)
        surfaceView = view
        view?.holder?.addCallback(surfaceCallback)
        if (appliedRate > 0f) apply(appliedRate)
    }

    override fun onVideoFrameAboutToBeRendered(
        presentationTimeUs: Long,
        releaseTimeNs: Long,
        format: Format,
        mediaFormat: android.media.MediaFormat?,
    ) {
        val rate = format.frameRate
        if (rate <= 0f || rate == reportedRate) return
        reportedRate = rate
        main.post { apply(rate) }
    }

    private fun apply(rate: Float) {
        appliedRate = rate
        when (mode) {
            FrameRateMatching.OFF -> Unit
            FrameRateMatching.SEAMLESS -> surfaceView?.holder?.surface?.let { setSurfaceRate(it, rate) }
            FrameRateMatching.SWITCH -> switchMode(rate)
        }
    }

    private fun setSurfaceRate(surface: Surface, rate: Float) {
        if (mode != FrameRateMatching.SEAMLESS || !surface.isValid) return
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                surface.setFrameRate(rate, Surface.FRAME_RATE_COMPATIBILITY_FIXED_SOURCE, Surface.CHANGE_FRAME_RATE_ONLY_IF_SEAMLESS)
            } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                surface.setFrameRate(rate, Surface.FRAME_RATE_COMPATIBILITY_FIXED_SOURCE)
            }
        } catch (_: IllegalStateException) {
            // The surface was released while the rate was on its way.
        }
    }

    private fun switchMode(rate: Float) {
        val target = window ?: return
        val (modes, current) = DeviceProbe.displayModes(context)
        val chosen = FrameRates.pickMode(modes, current, rate) ?: return
        if (chosen.id == current?.id && !switchedMode) return
        val attributes = target.attributes
        attributes.preferredDisplayModeId = chosen.id
        target.attributes = attributes
        switchedMode = true
    }

    /** Clears the requested rate and display mode. */
    fun release() {
        main.removeCallbacksAndMessages(null)
        surfaceView?.holder?.removeCallback(surfaceCallback)
        if (mode == FrameRateMatching.SEAMLESS && appliedRate > 0f && Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            surfaceView?.holder?.surface?.takeIf { it.isValid }?.let {
                try {
                    it.setFrameRate(0f, Surface.FRAME_RATE_COMPATIBILITY_DEFAULT)
                } catch (_: IllegalStateException) {
                    // The surface is already gone.
                }
            }
        }
        if (switchedMode) {
            window?.let { target ->
                val attributes = target.attributes
                attributes.preferredDisplayModeId = 0
                target.attributes = attributes
            }
            switchedMode = false
        }
        surfaceView = null
        appliedRate = 0f
        reportedRate = 0f
    }
}
