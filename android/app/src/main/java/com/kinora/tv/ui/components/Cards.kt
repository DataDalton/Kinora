package com.kinora.tv.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.tv.material3.ClickableSurfaceDefaults
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Surface
import androidx.tv.material3.Text
import com.kinora.tv.core.api.ImageUrls
import com.kinora.tv.core.model.MediaTypes
import com.kinora.tv.core.model.WatchCard
import com.kinora.tv.ui.theme.KinoraColors

/** Poster cards are tall, wide cards show an episode still, frame or backdrop, square cards show album covers. */
enum class CardShape(val width: Dp, val aspect: Float) {
    Poster(140.dp, 2f / 3f),
    Wide(240.dp, 16f / 9f),
    Square(160.dp, 1f),
}

/** Continue, next up and catch up rows show stills, albums are square, everything else is a poster. */
fun cardShapeFor(card: WatchCard, rowKind: String?): CardShape = when {
    rowKind == "continue" || rowKind == "nextup" || rowKind == "catchup" -> CardShape.Wide
    card.mediaType == MediaTypes.ALBUM || card.mediaType == MediaTypes.TRACK -> CardShape.Square
    card.mediaType == MediaTypes.EPISODE || card.mediaType == MediaTypes.ANIME_EPISODE -> CardShape.Wide
    else -> CardShape.Poster
}

private val cardCorner = RoundedCornerShape(10.dp)

/**
 * One title. onHold runs while OK is still held down and onHoldEnd once it is let go or the focus
 * leaves the card. The release has to reach the card, so whatever onHold opens takes the focus
 * only after onHoldEnd.
 */
@Composable
fun WatchCardView(
    card: WatchCard,
    shape: CardShape,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    onHold: (() -> Unit)? = null,
    onHoldEnd: () -> Unit = {},
) {
    val server = rememberServer()
    val imageUrl = if (shape == CardShape.Wide) {
        ImageUrls.episodeImage(card.stillPath, card.frameUrl, server)
            ?: ImageUrls.watchImage(card.backdropPath ?: card.posterPath, ImageUrls.STILL)
    } else {
        ImageUrls.watchImage(card.posterPath, ImageUrls.POSTER)
    }
    val holdEnd = if (onHold == null) {
        Modifier
    } else {
        Modifier.onFocusChanged { if (!it.hasFocus) onHoldEnd() }.onPreviewKeyEvent { event ->
            if (event.type == KeyEventType.KeyUp) onHoldEnd()
            false
        }
    }
    Column(modifier.then(holdEnd).width(shape.width)) {
        Surface(
            onClick = onClick,
            onLongClick = onHold,
            shape = ClickableSurfaceDefaults.shape(cardCorner),
            scale = ClickableSurfaceDefaults.scale(focusedScale = 1.08f),
            border = focusBorder(cardCorner),
            colors = ClickableSurfaceDefaults.colors(containerColor = KinoraColors.SurfaceRaised),
            modifier = Modifier.fillMaxWidth().aspectRatio(shape.aspect),
        ) {
            RemoteImage(imageUrl, card.title, Modifier.fillMaxSize())
            if (imageUrl == null) {
                Text(
                    text = card.title,
                    style = MaterialTheme.typography.titleSmall,
                    color = KinoraColors.Text,
                    modifier = Modifier.align(Alignment.Center).padding(12.dp),
                    maxLines = 3,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            card.badge?.let { badge ->
                Text(
                    text = badge,
                    style = MaterialTheme.typography.labelMedium,
                    color = Color.White,
                    modifier = Modifier
                        .align(Alignment.TopStart)
                        .padding(8.dp)
                        .background(Color.Black.copy(alpha = 0.7f), RoundedCornerShape(6.dp))
                        .padding(horizontal = 8.dp, vertical = 3.dp),
                )
            }
            card.progress?.fraction()?.let { fraction ->
                ProgressBar(fraction, Modifier.align(Alignment.BottomCenter).padding(8.dp))
            }
        }
        // Episodes lead with their show, then the episode code and name, as the web cards do.
        val showTitle = card.show?.title
        Text(
            text = showTitle ?: card.title,
            style = MaterialTheme.typography.titleSmall,
            color = KinoraColors.Text,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(top = 8.dp),
        )
        val secondLine = when {
            showTitle != null -> card.subtitle ?: card.title
            card.subtitle != null -> card.subtitle
            card.year != null -> card.year.toString()
            else -> null
        }
        if (secondLine != null) {
            Text(
                text = secondLine,
                style = MaterialTheme.typography.bodySmall,
                color = KinoraColors.Muted,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
    }
}
