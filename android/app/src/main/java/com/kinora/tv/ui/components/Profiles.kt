package com.kinora.tv.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.tv.material3.ClickableSurfaceDefaults
import androidx.tv.material3.Icon
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Surface
import androidx.tv.material3.Text
import com.kinora.tv.core.model.ViewerProfile
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors

/** The lucide icon of a profile avatar name, the same set the server accepts. */
fun avatarIcon(name: String): ImageVector = when (name) {
    "smile" -> LucideIcons.Smile
    "star" -> LucideIcons.Star
    "heart" -> LucideIcons.Heart
    "cat" -> LucideIcons.Cat
    "dog" -> LucideIcons.Dog
    "rabbit" -> LucideIcons.Rabbit
    "bird" -> LucideIcons.Bird
    "fish" -> LucideIcons.Fish
    "rocket" -> LucideIcons.Rocket
    "ghost" -> LucideIcons.Ghost
    "crown" -> LucideIcons.Crown
    "gamepad-2" -> LucideIcons.Gamepad2
    "music" -> LucideIcons.Music
    "sun" -> LucideIcons.Sun
    "moon" -> LucideIcons.Moon
    "flower" -> LucideIcons.Flower
    "zap" -> LucideIcons.Zap
    else -> LucideIcons.User
}

/** A #rrggbb profile color, or the default blue when it does not parse. */
fun profileColor(hex: String): Color {
    val digits = hex.removePrefix("#")
    val value = digits.toLongOrNull(16)
    return if (digits.length == 6 && value != null) Color(0xFF000000 or value) else Color(0xFF3B82F6)
}

/**
 * A rounded tile in the profile color with the avatar icon in white, drawn as the web Watch mode
 * draws it. The color fades to partly transparent toward the lower right corner.
 */
@Composable
fun ProfileAvatar(profile: ViewerProfile, size: Dp, modifier: Modifier = Modifier) {
    val color = profileColor(profile.color)
    Box(
        modifier
            .size(size)
            .background(Brush.linearGradient(listOf(color, color.copy(alpha = AVATAR_FADE_ALPHA))), RoundedCornerShape(size * AVATAR_CORNER)),
        contentAlignment = Alignment.Center,
    ) {
        Icon(avatarIcon(profile.avatar), contentDescription = null, tint = Color.White, modifier = Modifier.size(size * AVATAR_ICON))
    }
}

// The proportions and fade of the web ProfileAvatar.
private const val AVATAR_CORNER = 0.22f
private const val AVATAR_ICON = 0.55f
private const val AVATAR_FADE_ALPHA = 0.7f

/**
 * A PIN pad for the remote. The digit keys of the remote type as well. Each key press is
 * reported on its own, so presses faster than a redraw all count. A PIN has 4 to 8 digits,
 * the same rule the server applies.
 */
@Composable
fun PinPad(
    pinLength: Int,
    onDigit: (Char) -> Unit,
    onErase: () -> Unit,
    onSubmit: () -> Unit,
    busy: Boolean,
    modifier: Modifier = Modifier,
) {
    val firstKey = remember { FocusRequester() }
    LaunchedEffect(Unit) { firstKey.tryRequestFocus() }
    val currentLength by rememberUpdatedState(pinLength)
    val currentBusy by rememberUpdatedState(busy)

    fun type(digit: Char) {
        if (!currentBusy) onDigit(digit)
    }

    fun erase() {
        if (!currentBusy) onErase()
    }

    Column(
        modifier.onPreviewKeyEvent { event ->
            if (event.type != KeyEventType.KeyDown) return@onPreviewKeyEvent false
            val digit = digitOf(event.key)
            when {
                digit != null -> {
                    type(digit)
                    true
                }

                event.key == Key.Backspace || event.key == Key.Delete -> {
                    erase()
                    true
                }

                else -> false
            }
        },
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp), modifier = Modifier.height(24.dp)) {
            repeat(maxOf(MIN_PIN_LENGTH, pinLength)) { index ->
                Box(
                    Modifier
                        .size(18.dp)
                        .background(if (index < pinLength) KinoraColors.Text else KinoraColors.SurfaceRaised, CircleShape),
                )
            }
        }
        val rows = listOf("123", "456", "789")
        rows.forEachIndexed { rowIndex, digits ->
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                digits.forEachIndexed { index, digit ->
                    PadKey(
                        label = digit.toString(),
                        onClick = { type(digit) },
                        modifier = if (rowIndex == 0 && index == 0) Modifier.focusRequester(firstKey) else Modifier,
                    )
                }
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            PadKey(icon = LucideIcons.Delete, label = "Delete", onClick = ::erase)
            PadKey(label = "0", onClick = { type('0') })
            PadKey(icon = LucideIcons.Check, label = "OK", onClick = { if (!currentBusy && currentLength >= MIN_PIN_LENGTH) onSubmit() })
        }
    }
}

@Composable
private fun PadKey(label: String, onClick: () -> Unit, modifier: Modifier = Modifier, icon: ImageVector? = null) {
    val shape = RoundedCornerShape(12.dp)
    Surface(
        onClick = onClick,
        modifier = modifier.size(width = 88.dp, height = 64.dp),
        shape = ClickableSurfaceDefaults.shape(shape),
        border = focusBorder(shape),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1.08f),
        colors = ClickableSurfaceDefaults.colors(
            containerColor = KinoraColors.SurfaceRaised,
            contentColor = KinoraColors.Text,
            focusedContainerColor = Color.White,
            focusedContentColor = Color.Black,
        ),
    ) {
        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            if (icon != null) {
                Icon(icon, contentDescription = label, modifier = Modifier.size(26.dp))
            } else {
                Text(label, style = MaterialTheme.typography.headlineSmall, textAlign = TextAlign.Center)
            }
        }
    }
}

private fun digitOf(key: Key): Char? = when (key) {
    Key.Zero, Key.NumPad0 -> '0'
    Key.One, Key.NumPad1 -> '1'
    Key.Two, Key.NumPad2 -> '2'
    Key.Three, Key.NumPad3 -> '3'
    Key.Four, Key.NumPad4 -> '4'
    Key.Five, Key.NumPad5 -> '5'
    Key.Six, Key.NumPad6 -> '6'
    Key.Seven, Key.NumPad7 -> '7'
    Key.Eight, Key.NumPad8 -> '8'
    Key.Nine, Key.NumPad9 -> '9'
    else -> null
}

const val MIN_PIN_LENGTH = 4
const val MAX_PIN_LENGTH = 8
