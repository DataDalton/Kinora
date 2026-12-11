package com.kinora.tv.core.playback

import kotlin.math.abs
import kotlin.math.roundToInt

/** How the player matches the screen's refresh rate to the video's frame rate. */
enum class FrameRateMatching(val key: String, val label: String) {
    OFF("off", "Off"),

    /** Surface.setFrameRate, which changes the rate only where the screen switches without a blank. */
    SEAMLESS("seamless", "When seamless"),

    /** Switches the display mode to a refresh rate the frame rate divides, which may blank the screen briefly. */
    SWITCH("switch", "Switch display mode"),
    ;

    companion object {
        fun fromKey(key: String?): FrameRateMatching = entries.firstOrNull { it.key == key } ?: SEAMLESS
    }
}

/** A display mode with its id from Display.Mode.getModeId. */
data class DisplayModeOption(val id: Int, val width: Int, val height: Int, val refreshRate: Float)

object FrameRates {
    /** Relative difference under which two rates count as equal, so 23.976 and 23.98 match. */
    private const val TOLERANCE = 0.0005

    /** True when the screen offers more than one refresh rate at the current resolution, so a mode switch can help. */
    fun canSwitch(modes: List<DisplayModeOption>, current: DisplayModeOption?): Boolean {
        if (current == null) return false
        return modes.filter {
            it.width == current.width && it.height == current.height
        }.map { it.refreshRate.roundToTenths() }.distinct().size >
            1
    }

    /**
     * The mode at the current resolution whose refresh rate is the lowest whole multiple of the
     * frame rate, such as 23.976 Hz or 47.952 Hz for 23.976 fps film. Null when none fits or
     * the frame rate is unknown.
     */
    fun pickMode(modes: List<DisplayModeOption>, current: DisplayModeOption?, frameRate: Float): DisplayModeOption? {
        if (current == null || !(frameRate > 0f)) return null
        return modes
            .filter { it.width == current.width && it.height == current.height }
            .filter { isMultiple(it.refreshRate, frameRate) }
            .minByOrNull { it.refreshRate }
    }

    fun isMultiple(refreshRate: Float, frameRate: Float): Boolean {
        if (!(refreshRate > 0f) || !(frameRate > 0f)) return false
        val ratio = refreshRate / frameRate
        val whole = ratio.roundToInt()
        return whole >= 1 && abs(ratio - whole) / whole < TOLERANCE
    }

    private fun Float.roundToTenths(): Int = (this * 10).roundToInt()
}
