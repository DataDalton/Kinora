package com.kinora.tv.player

/**
 * The choices of the text subtitle style, the same values and labels as the web player and
 * profile editor. Each list pairs the stored value with its label.
 */
object SubtitleStyles {
    val DEFAULT = mapOf("size" to "medium", "color" to "#ffffff", "background" to "shadow", "position" to "bottom")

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
}
