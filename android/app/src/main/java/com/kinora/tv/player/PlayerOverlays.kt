package com.kinora.tv.player

import android.graphics.Bitmap
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.blur
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.layout
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.tv.material3.Icon
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Text
import coil3.SingletonImageLoader
import coil3.request.CachePolicy
import coil3.request.ImageRequest
import coil3.request.allowHardware
import coil3.request.bitmapConfig
import coil3.toBitmap
import com.kinora.tv.core.model.PlaybackChapter
import com.kinora.tv.core.model.PlaybackMarker
import com.kinora.tv.core.model.PlaybackNextItem
import com.kinora.tv.core.model.PlaybackThumbnails
import com.kinora.tv.core.playback.Markers
import com.kinora.tv.core.playback.StreamReconnect
import com.kinora.tv.core.playback.chapterAt
import com.kinora.tv.core.playback.formatTimecode
import com.kinora.tv.core.playback.resolveServerLink
import com.kinora.tv.core.playback.thumbnailTileAt
import com.kinora.tv.ui.components.KinoraButton
import com.kinora.tv.ui.components.RemoteImage
import com.kinora.tv.ui.components.tryRequestFocus
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.Overscan
import okhttp3.HttpUrl
import kotlin.math.roundToInt

private val panelShape = RoundedCornerShape(12.dp)
private val overlayBackground = Color.Black.copy(alpha = 0.7f)

/**
 * The title, seek bar and times along the bottom of the picture. The parts that show a time read
 * it on their own, so playback moving on leaves the rest of the bar as it is.
 */
@Composable
fun ControlsBar(state: PlayerUiState, time: () -> PlaybackTime, server: HttpUrl?, modifier: Modifier = Modifier) {
    val session = state.session ?: return
    val previewTime = state.seekPreview?.takeIf { session.thumbnails != null && server != null }
    Column(
        modifier
            .fillMaxWidth()
            .background(Brush.verticalGradient(listOf(Color.Transparent, Color.Black.copy(alpha = 0.85f))))
            .padding(horizontal = Overscan.horizontal, vertical = Overscan.vertical),
    ) {
        // The seek preview shows in place of the title. The title keeps its space, so nothing on the bar moves.
        Column(Modifier.alpha(if (previewTime == null) 1f else 0f)) {
            Text(
                session.media.title,
                style = MaterialTheme.typography.headlineSmall,
                color = KinoraColors.Text,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            val chapterTitle by remember(session, time) { derivedStateOf { chapterAt(session.chapters, time().position)?.title } }
            val line = listOfNotNull(session.media.subtitle, chapterTitle).joinToString(" · ")
            if (line.isNotEmpty()) {
                Text(
                    line,
                    style = MaterialTheme.typography.titleSmall,
                    color = KinoraColors.Muted,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
        Spacer(Modifier.height(16.dp))
        // Hide spoilers blurs the previews of moments not reached yet, as the web player does.
        val blurPreview by remember(session, previewTime, time) {
            derivedStateOf { session.spoilerFree && previewTime != null && previewTime > time().position }
        }
        SeekBar(
            time = time,
            chapters = session.chapters,
            markers = remember(session) { Markers.usable(session.markers) },
            previewTime = previewTime,
            chapterTitle = previewTime?.let { chapterAt(session.chapters, it)?.title },
            thumbnails = session.thumbnails,
            server = server,
            blurPreview = blurPreview,
        )
        Spacer(Modifier.height(8.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(
                if (state.playing) PlayerIcons.Pause else LucideIcons.Play,
                contentDescription = if (state.playing) "Playing" else "Paused",
                tint = KinoraColors.Text,
                modifier = Modifier.size(20.dp),
            )
            Spacer(Modifier.width(12.dp))
            TimeText(time)
            Spacer(Modifier.weight(1f))
            val sleepLabel by remember(state, time) { derivedStateOf { sleepSummary(state, time().sleepSecondsLeft) } }
            barTags(state, sleepLabel).forEach { (icon, label) ->
                Icon(icon, contentDescription = null, tint = KinoraColors.Text, modifier = Modifier.size(16.dp))
                Spacer(Modifier.width(6.dp))
                Text(label, style = MaterialTheme.typography.labelLarge, color = KinoraColors.Text)
                Spacer(Modifier.width(18.dp))
            }
            Text("Up for options", style = MaterialTheme.typography.labelLarge, color = KinoraColors.Muted)
        }
    }
}

/** The position and the duration, composed again once a shown second changes. */
@Composable
private fun TimeText(time: () -> PlaybackTime) {
    val text by remember(time) { derivedStateOf { time().let { "${formatTimecode(it.position)} / ${formatTimecode(it.duration)}" } } }
    Text(text, style = MaterialTheme.typography.titleSmall, color = KinoraColors.Text)
}

/** What the bar notes beside the times, such as the speed or the sleep timer, when they differ from normal playback. */
private fun barTags(state: PlayerUiState, sleepLabel: String): List<Pair<ImageVector, String>> = buildList {
    if (state.session?.listen == true) add(LucideIcons.Headphones to "Listen mode")
    if (state.speed != 1f) add(LucideIcons.Gauge to PlayerViewModel.speedLabel(state.speed))
    if (state.loop) add(LucideIcons.Repeat to "Loop")
    if (state.sleepTimer != null) add(LucideIcons.Moon to sleepLabel)
}

/**
 * The seek bar with the buffered range, chapter ticks and marked parts. A preview time shows
 * the thumbnail from the sprite sheets above its spot on the bar, without adding to the height
 * of the bar. The bar reads the time only while it draws, so playback moving on draws it again
 * without composing or measuring anything.
 */
@Composable
fun SeekBar(
    time: () -> PlaybackTime,
    chapters: List<PlaybackChapter>,
    markers: List<PlaybackMarker>,
    previewTime: Double?,
    chapterTitle: String?,
    thumbnails: PlaybackThumbnails?,
    server: HttpUrl?,
    blurPreview: Boolean = false,
) {
    BoxWithConstraints(Modifier.fillMaxWidth()) {
        if (previewTime != null && thumbnails != null && server != null) {
            val duration by remember(time) { derivedStateOf { time().duration } }
            val tileWidth = 240.dp
            val tileHeight = tileWidth * (thumbnails.tileHeight.toFloat() / thumbnails.tileWidth.coerceAtLeast(1))
            val left = (maxWidth * barFraction(previewTime, duration) - tileWidth / 2)
                .coerceIn(0.dp, (maxWidth - tileWidth).coerceAtLeast(0.dp))
            Column(
                Modifier
                    .layout { measurable, constraints ->
                        val preview = measurable.measure(constraints.copy(minHeight = 0, maxHeight = Constraints.Infinity))
                        layout(preview.width, 0) {
                            preview.placeRelative(left.roundToPx(), -preview.height - PREVIEW_GAP.roundToPx())
                        }
                    }
                    .width(tileWidth),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                val tile = Modifier.width(tileWidth).height(tileHeight)
                ThumbnailImage(thumbnails, previewTime, server, if (blurPreview) tile.blur(SPOILER_BLUR) else tile)
                Spacer(Modifier.height(6.dp))
                Text(
                    formatTimecode(previewTime),
                    style = MaterialTheme.typography.titleMedium,
                    color = KinoraColors.Text,
                )
                chapterTitle?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = KinoraColors.Muted, maxLines = 1) }
            }
        }
        Canvas(
            Modifier
                .fillMaxWidth()
                .height(6.dp)
                .clip(RoundedCornerShape(3.dp))
                .background(Color.White.copy(alpha = 0.25f)),
        ) {
            val now = time()
            fun part(start: Double, end: Double, color: Color) {
                val from = barFraction(start, now.duration)
                drawBarPart(size.width * from, size.width * (barFraction(end, now.duration) - from), color)
            }
            part(0.0, now.buffered, Color.White.copy(alpha = 0.35f))
            markers.forEach { part(it.start, it.end, markerColor) }
            part(0.0, now.position, KinoraColors.Accent)
            chapters.forEach { chapter ->
                if (chapter.start > 0) drawBarPart(size.width * barFraction(chapter.start, now.duration), 2.dp.toPx(), Color.Black)
            }
        }
    }
}

/** The space between the seek preview and the bar under it. */
private val PREVIEW_GAP = 16.dp

private val markerColor = Color(0xFFFACC15).copy(alpha = 0.6f)

/** Where the time sits on the bar, from 0 to 1. */
private fun barFraction(time: Double, duration: Double): Float = if (duration > 0) (time / duration).toFloat().coerceIn(0f, 1f) else 0f

/** Fills a full height part of the bar on whole pixels, measured from the side the bar starts at. */
private fun DrawScope.drawBarPart(start: Float, width: Float, color: Color) {
    val wide = width.roundToInt().toFloat()
    val offset = start.roundToInt().toFloat()
    val left = if (layoutDirection == LayoutDirection.Rtl) size.width - offset - wide else offset
    if (wide > 0f) drawRect(color, Offset(left, 0f), Size(wide, size.height))
}

/** One tile of a sprite sheet. Sheets load once through the app's image loader and are cropped as drawn. */
@Composable
fun ThumbnailImage(thumbnails: PlaybackThumbnails, time: Double, server: HttpUrl, modifier: Modifier = Modifier) {
    val tile = thumbnailTileAt(thumbnails, time) ?: return
    val url = resolveServerLink(server, tile.url)?.toString() ?: return
    val context = LocalContext.current
    var sheet by remember(url) { mutableStateOf(SheetCache.get(url)) }
    LaunchedEffect(url) {
        if (sheet != null) return@LaunchedEffect
        val request = ImageRequest.Builder(context)
            .data(url)
            .allowHardware(false)
            .bitmapConfig(Bitmap.Config.RGB_565)
            // SheetCache alone decides how long a decoded sheet stays in memory.
            .memoryCachePolicy(CachePolicy.DISABLED)
            .build()
        val bitmap: Bitmap? = SingletonImageLoader.get(context).execute(request).image?.toBitmap()
        if (bitmap != null) sheet = SheetCache.put(url, bitmap.asImageBitmap())
    }
    Box(
        modifier.clip(RoundedCornerShape(6.dp)).background(KinoraColors.SurfaceRaised).border(2.dp, Color.White, RoundedCornerShape(6.dp)),
    ) {
        val image = sheet ?: return@Box
        Canvas(Modifier.fillMaxSize()) {
            drawImage(
                image,
                srcOffset = IntOffset(tile.x, tile.y),
                srcSize = IntSize(tile.width.coerceAtMost(image.width - tile.x), tile.height.coerceAtMost(image.height - tile.y)),
                dstSize = IntSize(size.width.toInt(), size.height.toInt()),
            )
        }
    }
}

/**
 * The sprite sheets shown last. A decoded sheet holds many tiles and takes a lot of memory for a
 * TV, so only the current one and its neighbour are kept, and none once the player closes.
 */
object SheetCache {
    private const val MAX_SHEETS = 2
    private val sheets = LinkedHashMap<String, ImageBitmap>(MAX_SHEETS, 0.75f, true)

    @Synchronized
    fun get(url: String): ImageBitmap? = sheets[url]

    @Synchronized
    fun put(url: String, image: ImageBitmap): ImageBitmap {
        sheets[url] = image
        while (sheets.size > MAX_SHEETS) sheets.remove(sheets.keys.first())
        return image
    }

    @Synchronized
    fun clear() = sheets.clear()
}

/** The brief notice in the middle of the picture, such as the new volume or speed. */
@Composable
fun FeedbackOverlay(feedback: Feedback, modifier: Modifier = Modifier) {
    val icon = when (feedback.kind) {
        Feedback.Kind.REWIND -> PlayerIcons.Rewind
        Feedback.Kind.FORWARD -> PlayerIcons.FastForward
        Feedback.Kind.VOLUME -> PlayerIcons.Volume2
        Feedback.Kind.MUTE -> PlayerIcons.VolumeX
        Feedback.Kind.SPEED -> LucideIcons.Gauge
        Feedback.Kind.CAPTIONS -> LucideIcons.Captions
        Feedback.Kind.BOOKMARK -> LucideIcons.BookMarked
        Feedback.Kind.SCREENSHOT -> PlayerIcons.Camera
    }
    Column(
        modifier.clip(panelShape).background(overlayBackground).padding(horizontal = 28.dp, vertical = 20.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Icon(icon, contentDescription = null, tint = KinoraColors.Text, modifier = Modifier.size(48.dp))
        Text(feedback.label, style = MaterialTheme.typography.headlineSmall, color = KinoraColors.Text)
        feedback.detail?.let { Text(it, style = MaterialTheme.typography.titleMedium, color = KinoraColors.Muted) }
    }
}

/** Says the sleep timer paused playback. It goes once playback starts again. */
@Composable
fun SleepNotice(modifier: Modifier = Modifier) {
    Row(
        modifier.clip(panelShape).background(overlayBackground).padding(horizontal = 22.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(LucideIcons.Moon, contentDescription = null, tint = KinoraColors.Text, modifier = Modifier.size(22.dp))
        Spacer(Modifier.width(10.dp))
        Text("The sleep timer paused playback", style = MaterialTheme.typography.titleMedium, color = KinoraColors.Text)
    }
}

/** Says under the spinner that a dropped stream is being opened again. */
@Composable
fun ReconnectingNotice(modifier: Modifier = Modifier) {
    Text(
        StreamReconnect.RECONNECTING_MESSAGE,
        style = MaterialTheme.typography.titleMedium,
        color = KinoraColors.Text,
        modifier = modifier.clip(panelShape).background(overlayBackground).padding(horizontal = 22.dp, vertical = 12.dp),
    )
}

/** The Skip intro, recap, credits or preview button. OK presses it while it shows. */
@Composable
fun SkipButton(marker: PlaybackMarker, modifier: Modifier = Modifier) {
    Row(
        modifier.clip(RoundedCornerShape(10.dp)).background(Color.White).padding(horizontal = 22.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(PlayerIcons.SkipForward, contentDescription = null, tint = Color.Black, modifier = Modifier.size(22.dp))
        Spacer(Modifier.width(10.dp))
        Text(Markers.SKIP_LABELS[marker.kind] ?: "Skip", style = MaterialTheme.typography.titleMedium, color = Color.Black)
    }
}

/**
 * The next episode card with its artwork, title, countdown, Play now and Cancel. It takes the
 * focus when it shows and again when takeFocus turns on, and leaves it alone while the menu
 * or a prompt holds it.
 */
@Composable
fun UpNextCard(
    item: PlaybackNextItem,
    imageUrl: String?,
    secondsLeft: Int?,
    onPlayNow: () -> Unit,
    onCancel: () -> Unit,
    modifier: Modifier = Modifier,
    takeFocus: Boolean = true,
    hideImage: Boolean = false,
) {
    val playFocus = remember { FocusRequester() }
    LaunchedEffect(item, takeFocus) { if (takeFocus) playFocus.tryRequestFocus() }
    Column(modifier.width(360.dp).clip(panelShape).background(KinoraColors.Surface)) {
        Box(Modifier.fillMaxWidth().aspectRatio(16f / 9f)) {
            // Hide spoilers blurs the next episode's picture, which has not been watched yet.
            RemoteImage(
                imageUrl,
                contentDescription = null,
                modifier = Modifier.fillMaxSize().then(if (hideImage) Modifier.blur(SPOILER_BLUR) else Modifier),
            )
            if (secondsLeft != null) {
                val progress = (Markers.UP_NEXT_COUNTDOWN_SECONDS - secondsLeft).toFloat() / Markers.UP_NEXT_COUNTDOWN_SECONDS
                Box(Modifier.align(Alignment.BottomStart).fillMaxWidth(progress).height(4.dp).background(KinoraColors.Accent))
            }
        }
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(
                if (secondsLeft != null) "Up next in $secondsLeft ${if (secondsLeft == 1) "second" else "seconds"}" else "Up next",
                style = MaterialTheme.typography.labelLarge,
                color = KinoraColors.Muted,
            )
            Text(
                item.title,
                style = MaterialTheme.typography.titleMedium,
                color = KinoraColors.Text,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
            Spacer(Modifier.height(6.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                KinoraButton(
                    "Play now",
                    onClick = onPlayNow,
                    icon = LucideIcons.Play,
                    primary = true,
                    modifier = Modifier.focusRequester(playFocus),
                )
                KinoraButton("Cancel", onClick = onCancel)
            }
        }
    }
}

/** Asks whether anyone is watching before another episode starts on its own. */
@Composable
fun StillWatchingDialog(item: PlaybackNextItem?, onKeepWatching: () -> Unit, onStop: () -> Unit, modifier: Modifier = Modifier) {
    val keepFocus = remember { FocusRequester() }
    LaunchedEffect(Unit) { keepFocus.tryRequestFocus() }
    Box(modifier.fillMaxSize().background(Color.Black.copy(alpha = 0.6f)), contentAlignment = Alignment.Center) {
        Column(
            Modifier.width(520.dp).clip(panelShape).background(KinoraColors.Surface).padding(28.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Text("Are you still watching?", style = MaterialTheme.typography.headlineSmall, color = KinoraColors.Text)
            item?.let { Text("Up next is ${it.title}.", style = MaterialTheme.typography.bodyLarge, color = KinoraColors.Muted) }
            Spacer(Modifier.height(4.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                KinoraButton(
                    "Keep watching",
                    onClick = onKeepWatching,
                    icon = PlayerIcons.SkipForward,
                    primary = true,
                    modifier = Modifier.focusRequester(keepFocus),
                )
                KinoraButton("Stop watching", onClick = onStop)
            }
        }
    }
}

/** The dialog after the end of an item when the next one waits, the web player's Up next dialog. */
@Composable
fun EndedDialog(item: PlaybackNextItem, onPlayNext: () -> Unit, onBack: () -> Unit, modifier: Modifier = Modifier) {
    val playFocus = remember { FocusRequester() }
    LaunchedEffect(item) { playFocus.tryRequestFocus() }
    Box(modifier.fillMaxSize().background(Color.Black.copy(alpha = 0.6f)), contentAlignment = Alignment.Center) {
        Column(
            Modifier.width(520.dp).clip(panelShape).background(KinoraColors.Surface).padding(28.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Text("Up next", style = MaterialTheme.typography.headlineSmall, color = KinoraColors.Text)
            Text(item.title, style = MaterialTheme.typography.bodyLarge, color = KinoraColors.Muted, maxLines = 2, overflow = TextOverflow.Ellipsis)
            Spacer(Modifier.height(4.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                KinoraButton(
                    "Play next episode",
                    onClick = onPlayNext,
                    icon = PlayerIcons.SkipForward,
                    primary = true,
                    modifier = Modifier.focusRequester(playFocus),
                )
                KinoraButton("Back", onClick = onBack)
            }
        }
    }
}

/** The poster over the black picture of listen mode, with a line saying why the picture is off. */
@Composable
fun ListenPoster(imageUrl: String?, modifier: Modifier = Modifier) {
    Column(modifier, horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(16.dp)) {
        RemoteImage(imageUrl, contentDescription = null, modifier = Modifier.width(180.dp).aspectRatio(2f / 3f).clip(panelShape))
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(LucideIcons.Headphones, contentDescription = null, tint = KinoraColors.Text, modifier = Modifier.size(20.dp))
            Spacer(Modifier.width(8.dp))
            Text(
                "Listen mode plays the sound only, so the screen can stay off",
                style = MaterialTheme.typography.titleMedium,
                color = KinoraColors.Text,
            )
        }
    }
}

private val SPOILER_BLUR = 24.dp

/** A short message over the picture, such as why playback stopped. */
@Composable
fun PlayerMessage(text: String, modifier: Modifier = Modifier) {
    Text(
        text,
        style = MaterialTheme.typography.titleMedium,
        color = KinoraColors.Text,
        textAlign = TextAlign.Center,
        modifier = modifier.clip(panelShape).background(overlayBackground).padding(horizontal = 20.dp, vertical = 12.dp),
    )
}
