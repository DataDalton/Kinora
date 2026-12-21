package com.kinora.tv.ui.components

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.tv.material3.Border
import androidx.tv.material3.Button
import androidx.tv.material3.ButtonDefaults
import androidx.tv.material3.ClickableSurfaceDefaults
import androidx.tv.material3.Icon
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Text
import coil3.compose.AsyncImage
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors
import okhttp3.HttpUrl

/** The focus ring every focusable card and tile shows, thick enough to see from across a room. */
@Composable
fun focusBorder(shape: RoundedCornerShape = RoundedCornerShape(10.dp)) = ClickableSurfaceDefaults.border(
    focusedBorder = Border(BorderStroke(3.dp, KinoraColors.FocusBorder), shape = shape),
)

/** Moves the focus to the requester. Does nothing when its node is not on screen yet. */
fun FocusRequester.tryRequestFocus() {
    try {
        requestFocus()
    } catch (_: IllegalStateException) {
        // The node is not attached, the focus stays where it is.
    }
}

/**
 * Moves the focus to the requester once a lazy list has placed its node, asking again on each of
 * the next few frames until focused reports that it arrived. The first request waits one frame,
 * so a control composed in the same frame is already listening for focus and draws its focused look.
 */
suspend fun FocusRequester.requestFocusWhenPlaced(focused: () -> Boolean) {
    withFrameNanos { }
    repeat(FOCUS_FRAME_ATTEMPTS) {
        if (focused()) return
        tryRequestFocus()
        withFrameNanos { }
    }
}

private const val FOCUS_FRAME_ATTEMPTS = 10

@Composable
fun LoadingIndicator(modifier: Modifier = Modifier, size: Dp = 48.dp) {
    val transition = rememberInfiniteTransition(label = "spinner")
    val angle = transition.animateFloat(
        initialValue = 0f,
        targetValue = 360f,
        animationSpec = infiniteRepeatable(tween(durationMillis = 900, easing = LinearEasing), RepeatMode.Restart),
        label = "spinnerAngle",
    )
    Icon(
        imageVector = LucideIcons.LoaderCircle,
        contentDescription = "Loading",
        tint = KinoraColors.Muted,
        modifier = modifier.size(size).graphicsLayer { rotationZ = angle.value },
    )
}

@Composable
fun FullScreenLoading() {
    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        LoadingIndicator()
    }
}

/** A message with a Try again button that takes the focus, so one press retries. */
@Composable
fun ErrorPanel(message: String, onRetry: (() -> Unit)?, modifier: Modifier = Modifier) {
    val focus = remember { FocusRequester() }
    Column(
        modifier = modifier.fillMaxWidth().padding(24.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Icon(LucideIcons.CircleAlert, contentDescription = null, tint = KinoraColors.Danger, modifier = Modifier.size(40.dp))
        Text(
            text = message,
            style = MaterialTheme.typography.titleMedium,
            color = KinoraColors.Text,
            textAlign = TextAlign.Center,
        )
        if (onRetry != null) {
            KinoraButton(text = "Try again", icon = LucideIcons.RefreshCw, onClick = onRetry, modifier = Modifier.focusRequester(focus))
            LaunchedEffect(Unit) { focus.tryRequestFocus() }
        }
    }
}

@Composable
fun KinoraButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    icon: ImageVector? = null,
    enabled: Boolean = true,
    primary: Boolean = false,
) {
    Button(
        onClick = onClick,
        modifier = modifier,
        enabled = enabled,
        colors = if (primary) {
            ButtonDefaults.colors(
                containerColor = KinoraColors.Accent,
                contentColor = Color.White,
                focusedContainerColor = Color.White,
                focusedContentColor = Color.Black,
            )
        } else {
            ButtonDefaults.colors(
                containerColor = KinoraColors.SurfaceRaised,
                contentColor = KinoraColors.Text,
                focusedContainerColor = Color.White,
                focusedContentColor = Color.Black,
            )
        },
        contentPadding = PaddingValues(horizontal = 20.dp, vertical = 10.dp),
    ) {
        if (icon != null) {
            Icon(icon, contentDescription = null, modifier = Modifier.size(20.dp))
            Spacer(Modifier.width(10.dp))
        }
        Text(text = text, style = MaterialTheme.typography.titleSmall)
    }
}

/** An image from a URL, with a plain dark box while it loads or when there is none. */
@Composable
fun RemoteImage(url: String?, contentDescription: String?, modifier: Modifier = Modifier, contentScale: ContentScale = ContentScale.Crop) {
    Box(modifier.background(KinoraColors.SurfaceRaised)) {
        if (url != null) {
            AsyncImage(
                model = url,
                contentDescription = contentDescription,
                contentScale = contentScale,
                modifier = Modifier.fillMaxSize(),
            )
        }
    }
}

/** The signed-in server's root, provided by the navigation host, for reading links the server sends as paths. */
val LocalServer = compositionLocalOf<HttpUrl?> { null }

@Composable
fun rememberServer(): HttpUrl? = LocalServer.current

/** A thin bar showing how much of an item was watched. */
@Composable
fun ProgressBar(fraction: Float, modifier: Modifier = Modifier) {
    Box(
        modifier
            .fillMaxWidth()
            .height(4.dp)
            .clip(RoundedCornerShape(2.dp))
            .background(Color.White.copy(alpha = 0.25f)),
    ) {
        Box(
            Modifier
                .fillMaxWidth(fraction.coerceIn(0f, 1f))
                .height(4.dp)
                .background(KinoraColors.Accent),
        )
    }
}

/** A short line of status text with an icon, used for notices such as a bedtime block. */
@Composable
fun Notice(text: String, icon: ImageVector, modifier: Modifier = Modifier, color: Color = KinoraColors.Muted) {
    Row(modifier, verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, contentDescription = null, tint = color, modifier = Modifier.size(20.dp))
        Spacer(Modifier.width(8.dp))
        Text(text, style = MaterialTheme.typography.bodyLarge, color = color)
    }
}
