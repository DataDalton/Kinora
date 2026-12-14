package com.kinora.tv.player

import android.graphics.Typeface
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlin.math.roundToInt

/**
 * The choices of the text subtitle style, the same values and labels as the web player and
 * profile editor. Each list pairs the stored value with its label. font, sizePercent and
 * positionPercent are optional keys. sizePercent is a free size that replaces the size preset,
 * and positionPercent puts the text that share of the picture height above its bottom edge in
 * place of the position preset. Either one empty follows its preset. horizontalPercent puts the
 * center of the text that share of the picture width from its left edge, empty for centered.
 */
object SubtitleStyles {
    const val BOX_COLOR_KEY = "boxColor"
    const val BOX_OPACITY_KEY = "boxOpacity"
    const val DEFAULT_BOX_COLOR = "#000000"
    const val DEFAULT_BOX_OPACITY = 75
    const val BOX_OPACITY_MAX = 100
    const val BOX_OPACITY_STEP = 5

    val DEFAULT = mapOf(
        "size" to "medium",
        "color" to "#ffffff",
        "background" to "shadow",
        "position" to "bottom",
        BOX_COLOR_KEY to DEFAULT_BOX_COLOR,
        BOX_OPACITY_KEY to DEFAULT_BOX_OPACITY.toString(),
    )

    /** The colors of the box behind the text while the background is the dark box. */
    val BOX_COLORS = listOf(
        "#000000" to "Black",
        "#404040" to "Dark gray",
        "#ffffff" to "White",
        "#ffff00" to "Yellow",
        "#0000ff" to "Blue",
        "#ff0000" to "Red",
    )

    val SIZES = listOf("small" to "Small", "medium" to "Medium", "large" to "Large", "huge" to "Huge")

    val COLORS = listOf(
        "#ffffff" to "White",
        "#ffff00" to "Yellow",
        "#00ffff" to "Cyan",
        "#00ff00" to "Green",
        "#ff80c0" to "Pink",
        "#c0c0c0" to "Gray",
    )

    val BACKGROUNDS = listOf("none" to "Plain text", "shadow" to "Outline", "box" to "Dark box")

    val POSITIONS = listOf("bottom" to "Bottom", "raised" to "Raised")

    const val FONT_KEY = "font"
    const val SIZE_PERCENT_KEY = "sizePercent"
    const val POSITION_PERCENT_KEY = "positionPercent"
    const val HORIZONTAL_PERCENT_KEY = "horizontalPercent"
    const val DEFAULT_FONT = "default"
    val FONTS = listOf(
        "default" to "Default",
        "serif" to "Serif",
        "mono" to "Monospace",
        "rounded" to "Rounded",
        "condensed" to "Condensed",
    )
    const val SIZE_PERCENT_MIN = 50
    const val SIZE_PERCENT_MAX = 300
    const val SIZE_PERCENT_STEP = 5
    const val POSITION_PERCENT_MAX = 100
    const val POSITION_PERCENT_STEP = 2
    const val HORIZONTAL_PERCENT_MAX = 100
    const val HORIZONTAL_PERCENT_STEP = 5

    /** The horizontal place of centered text, the default. */
    const val CENTER_PERCENT = 50

    /** Keys stored as numbers rather than words. */
    private val NUMBER_KEYS = setOf(SIZE_PERCENT_KEY, POSITION_PERCENT_KEY, HORIZONTAL_PERCENT_KEY, BOX_OPACITY_KEY)

    /** Text height as a share of the picture height for each size, the same as the web player. */
    private val SIZE_SHARES = mapOf("small" to 0.03f, "medium" to 0.04f, "large" to 0.052f, "huge" to 0.068f)

    /** Share of the picture height below the text for each position. */
    private const val BOTTOM_SHARE = 0.08f
    private const val RAISED_SHARE = 0.16f

    /** The text height as a share of the picture height. A free size is a percent of the medium size. */
    fun sizeFraction(style: Map<String, String>): Float {
        val medium = SIZE_SHARES.getValue("medium")
        return sizePercent(style)?.let { medium * it / PERCENT } ?: SIZE_SHARES[style["size"]] ?: medium
    }

    /** The free size in percent of the medium size, null while the size preset applies. */
    fun sizePercent(style: Map<String, String>): Int? =
        style[SIZE_PERCENT_KEY]?.toDoubleOrNull()?.toInt()?.coerceIn(SIZE_PERCENT_MIN, SIZE_PERCENT_MAX)

    /** The size in percent of the medium size, the free size or the preset's, where a free size starts from. */
    fun shownSizePercent(style: Map<String, String>): Int =
        (sizeFraction(style) / SIZE_SHARES.getValue("medium") * PERCENT).roundToInt()

    /** The distance of the text from the bottom in percent of the picture height, null while the position preset applies. */
    fun positionPercent(style: Map<String, String>): Int? =
        style[POSITION_PERCENT_KEY]?.toDoubleOrNull()?.toInt()?.coerceIn(0, POSITION_PERCENT_MAX)

    /** The share of the picture height below the text. */
    fun bottomFraction(style: Map<String, String>): Float =
        positionPercent(style)?.let { it / PERCENT } ?: if (style["position"] == "raised") RAISED_SHARE else BOTTOM_SHARE

    /** The distance from the bottom in percent, the free one or the preset's, where a free distance starts from. */
    fun shownPositionPercent(style: Map<String, String>): Int = (bottomFraction(style) * PERCENT).roundToInt()

    /** Where the center of the text sits, in percent of the picture width from the left, null while centered. */
    fun horizontalPercent(style: Map<String, String>): Int? =
        style[HORIZONTAL_PERCENT_KEY]?.toDoubleOrNull()?.toInt()?.coerceIn(0, HORIZONTAL_PERCENT_MAX)

    /** The left to right place in words, Centered while the default applies. */
    fun horizontalLabel(percent: Int?): String = when {
        percent == null || percent == CENTER_PERCENT -> "Centered"
        percent < CENTER_PERCENT -> "$percent% from the left"
        else -> "${HORIZONTAL_PERCENT_MAX - percent}% from the right"
    }

    /**
     * The center of a text block as a share of the parent width, so the block of textWidth sits
     * at percent and is pushed inward where it would cross an edge. The width is the one the text
     * has when centered, so moving it never wraps it more. A block as wide as the parent stays
     * centered.
     */
    fun centerFraction(percent: Int, textWidth: Float, parentWidth: Float): Float {
        val wanted = percent / PERCENT
        if (parentWidth <= 0f) return wanted
        val half = (textWidth / parentWidth / 2f).coerceIn(0f, 0.5f)
        return wanted.coerceIn(half, 1f - half)
    }

    /** True while the text sits on a box, the only case the box color and opacity apply. */
    fun boxed(style: Map<String, String>): Boolean = style["background"] == "box"

    /** The box color as #rrggbb, the default for anything else. */
    fun boxColor(style: Map<String, String>): String =
        style[BOX_COLOR_KEY]?.lowercase()?.takeIf { HEX_COLOR.matches(it) } ?: DEFAULT_BOX_COLOR

    /** The box opacity in percent. */
    fun boxOpacity(style: Map<String, String>): Int =
        style[BOX_OPACITY_KEY]?.toDoubleOrNull()?.toInt()?.coerceIn(0, BOX_OPACITY_MAX) ?: DEFAULT_BOX_OPACITY

    /** The box as an ARGB color, transparent unless the background is the box. */
    fun boxArgb(style: Map<String, String>): Int {
        if (!boxed(style)) return 0
        val rgb = boxColor(style).substring(1).toInt(HEX_RADIX)
        val alpha = (boxOpacity(style) * FULL_ALPHA / PERCENT).roundToInt()
        return (alpha shl ALPHA_SHIFT) or rgb
    }

    fun boxColorLabel(color: String): String = BOX_COLORS.firstOrNull { it.first == color }?.second ?: color

    fun font(style: Map<String, String>): String = style[FONT_KEY]?.takeIf { value -> FONTS.any { it.first == value } } ?: DEFAULT_FONT

    /**
     * The typeface of a font choice, null for the default. Android TV has no rounded system
     * family, so rounded uses the medium weight sans serif, the closest system look.
     */
    fun typeface(font: String): Typeface? = when (font) {
        "serif" -> Typeface.SERIF
        "mono" -> Typeface.MONOSPACE
        "rounded" -> Typeface.create("sans-serif-medium", Typeface.NORMAL)
        "condensed" -> Typeface.create("sans-serif-condensed", Typeface.NORMAL)
        else -> null
    }

    /** The style as the profile stores it, numbers as numbers and an empty height as null. */
    fun toJson(style: Map<String, String>): JsonObject = JsonObject(
        style.mapValues { (key, value) ->
            if (key in NUMBER_KEYS) value.toDoubleOrNull()?.toInt()?.let(::JsonPrimitive) ?: JsonNull else JsonPrimitive(value)
        },
    )

    private const val PERCENT = 100f
    private val HEX_COLOR = Regex("^#[0-9a-f]{6}$")
    private const val HEX_RADIX = 16
    private const val FULL_ALPHA = 255
    private const val ALPHA_SHIFT = 24
}
