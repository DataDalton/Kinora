package com.kinora.tv.ui.browse

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.requiredSize
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.wrapContentWidth
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.layout
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Text
import com.kinora.tv.core.api.ImageUrls
import com.kinora.tv.ui.components.RemoteImage
import com.kinora.tv.ui.components.WatchContentTop
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.Overscan

/**
 * Widens a line of a browse grid past the grid's side padding, so the banner runs from one edge
 * of the screen to the other while the cards keep their margins.
 */
fun Modifier.fullBleed(): Modifier = layout { measurable, constraints ->
    val extra = (Overscan.horizontal * 2).roundToPx()
    val width = constraints.maxWidth + extra
    val placeable = measurable.measure(constraints.copy(minWidth = width, maxWidth = width))
    layout(constraints.maxWidth, placeable.height) { placeable.place(-extra / 2, 0) }
}

/**
 * The banner at the top of a browse page, as on the web. Backdrops of the library drift slowly
 * behind a dark shade, under the page title and the counts line. Music shows album covers as
 * squares. The banner holds nothing that takes focus, and with no counts it shows the title alone.
 */
@Composable
fun BrowseBanner(
    title: String,
    stats: List<String>,
    images: List<String>,
    square: Boolean,
    modifier: Modifier = Modifier,
) {
    Box(modifier.fillMaxWidth().height(BANNER_HEIGHT).clipToBounds().background(KinoraColors.Surface)) {
        val urls = remember(images) { images.mapNotNull { ImageUrls.watchImage(it, ImageUrls.STILL) } }
        if (urls.isNotEmpty()) BannerCollage(urls, square)
        Box(
            Modifier
                .fillMaxSize()
                .background(
                    Brush.verticalGradient(
                        0f to Color(0f, 0f, 0f, SHADE_TOP),
                        0.55f to Color(0f, 0f, 0f, SHADE_MIDDLE),
                        1f to KinoraColors.Background,
                    ),
                )
                .background(Brush.horizontalGradient(0f to Color(0f, 0f, 0f, SHADE_LEFT), 0.75f to Color(0f, 0f, 0f, SHADE_RIGHT))),
        )
        Column(
            Modifier
                .align(Alignment.BottomStart)
                .fillMaxWidth()
                .padding(start = Overscan.horizontal, end = Overscan.horizontal, top = WatchContentTop, bottom = 20.dp),
        ) {
            Text(title, style = MaterialTheme.typography.displayMedium.copy(fontWeight = FontWeight.Bold), color = Color.White)
            if (stats.isNotEmpty()) {
                Text(
                    stats.joinToString(" · "),
                    style = MaterialTheme.typography.titleMedium,
                    color = Color.White.copy(alpha = 0.85f),
                    modifier = Modifier.padding(top = 6.dp),
                )
            }
        }
    }
}

/**
 * Two rows of tiles tilted a little, the upper one drifting left and the lower one right. The drift
 * is read only while the rows are drawn, so it moves them without composing the tiles again.
 */
@Composable
private fun BannerCollage(urls: List<String>, square: Boolean) {
    val rows = remember(urls) {
        if (urls.size > 1) {
            urls.withIndex().partition { it.index % 2 == 0 }.toList().map { half -> half.map { it.value } }
        } else {
            listOf(urls, urls)
        }
    }
    val transition = rememberInfiniteTransition(label = "banner")
    val progress = transition.animateFloat(
        initialValue = 0f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(tween(durationMillis = PAN_MILLIS, easing = LinearEasing), RepeatMode.Restart),
        label = "bannerPan",
    )
    BoxWithConstraints(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        // The collage is larger than the banner, so its tilted corners stay out of sight.
        val collageWidth = maxWidth * COLLAGE_GROWTH_X
        val collageHeight = maxHeight * COLLAGE_GROWTH_Y
        val rowHeight = (collageHeight - TILE_GAP) / 2
        val tileWidth = if (square) rowHeight else rowHeight * 16f / 9f
        Column(
            Modifier
                .requiredSize(collageWidth, collageHeight)
                .graphicsLayer {
                    rotationZ = COLLAGE_TILT
                    alpha = COLLAGE_ALPHA
                },
            verticalArrangement = Arrangement.spacedBy(TILE_GAP),
        ) {
            rows.forEachIndexed { index, row ->
                CollageTrack(row, tileWidth, rowHeight) { if (index == 0) progress.value else 1f - progress.value }
            }
        }
    }
}

/** One row holding its tiles twice, so moving it by one copy's width loops without a jump. */
@Composable
private fun CollageTrack(urls: List<String>, tileWidth: Dp, height: Dp, progress: () -> Float) {
    val copy = remember(urls) { generateSequence { urls }.flatten().take(maxOf(TILES_PER_COPY, urls.size)).toList() }
    val copyWidth = (tileWidth + TILE_GAP) * copy.size
    Box(Modifier.fillMaxWidth().height(height).clipToBounds()) {
        Row(
            Modifier
                .wrapContentWidth(Alignment.Start, unbounded = true)
                .graphicsLayer { translationX = -progress() * copyWidth.toPx() },
            horizontalArrangement = Arrangement.spacedBy(TILE_GAP),
        ) {
            (copy + copy).forEach { url ->
                RemoteImage(url, null, Modifier.size(tileWidth, height).clip(RoundedCornerShape(10.dp)))
            }
        }
    }
}

private val BANNER_HEIGHT = 240.dp
private val TILE_GAP = 10.dp
private const val TILES_PER_COPY = 10

// One loop of the drift takes four minutes, the web banner's pace.
private const val PAN_MILLIS = 240_000
private const val COLLAGE_TILT = -3f
private const val COLLAGE_ALPHA = 0.7f
private const val COLLAGE_GROWTH_X = 1.08f
private const val COLLAGE_GROWTH_Y = 1.16f

// The web shade, darker at the bottom and the left where the text sits.
private const val SHADE_TOP = 0.35f
private const val SHADE_MIDDLE = 0.6f
private const val SHADE_LEFT = 0.85f
private const val SHADE_RIGHT = 0.2f
