package com.kinora.tv.player

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.tv.material3.ClickableSurfaceDefaults
import androidx.tv.material3.Icon
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Surface
import androidx.tv.material3.Text
import com.kinora.tv.core.api.ImageUrls
import com.kinora.tv.core.model.ArrivingEntry
import com.kinora.tv.core.model.ArrivingList
import com.kinora.tv.core.model.MediaTypes
import com.kinora.tv.core.model.PartialReadiness
import com.kinora.tv.ui.components.CardShape
import com.kinora.tv.ui.components.KinoraButton
import com.kinora.tv.ui.components.ProgressBar
import com.kinora.tv.ui.components.RemoteImage
import com.kinora.tv.ui.components.focusBorder
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.theme.KinoraColors
import kotlin.math.roundToInt
import kotlinx.coroutines.delay
import java.io.IOException

/** The sentences Watch mode shows for downloads still on their way, the same words as the web Arriving soon parts. */
object ArrivingText {
    /** About 20 minutes, about 2 hours or a minute or less. */
    fun aboutTime(seconds: Double): String {
        if (seconds <= SECONDS_PER_MINUTE) return "a minute or less"
        val minutes = (seconds / SECONDS_PER_MINUTE).roundToInt()
        if (minutes < MINUTES_PER_HOUR) return "about $minutes minutes"
        val hours = (minutes / TENTHS_OF_HOUR).roundToInt() / TENTHS
        if (hours < HOURS_PER_DAY) {
            val text = if (hours % 1.0 == 0.0) hours.toInt().toString() else hours.toString()
            return if (hours == 1.0) "about 1 hour" else "about $text hours"
        }
        val days = (hours / HOURS_PER_DAY).roundToInt()
        return if (days == 1) "about 1 day" else "about $days days"
    }

    /** What an entry brings, such as Episode 6, Season 2, episodes 1 to 8 or the movie's title. */
    fun label(entry: ArrivingEntry): String {
        val episodes = entry.episodes
        if (entry.mediaType == MediaTypes.MOVIE || episodes.isEmpty()) return entry.title
        if (episodes.size == 1) return episodes[0].episode?.let { "Episode $it" } ?: entry.title
        val seasons = episodes.map { it.season }.toSet()
        val numbers = episodes.mapNotNull { it.episode }
        if (seasons.size == 1 && numbers.size == episodes.size) {
            val season = episodes[0].season
            return "${season?.let { "Season $it, " } ?: ""}episodes ${numbers.min()} to ${numbers.max()}"
        }
        return "${episodes.size} episodes"
    }

    private fun percent(entry: ArrivingEntry) = (entry.progress * PERCENT).roundToInt()

    /** How far an entry is, without what it brings, such as In about 20 minutes. */
    fun status(entry: ArrivingEntry): String = when {
        entry.state == "importing" || entry.state == "finishing" -> "Being added to the library"
        entry.secondsLeft != null && entry.state == "downloading" -> "In ${aboutTime(entry.secondsLeft ?: 0.0)}"
        entry.state == "stalled" -> "Downloading slowly, ${percent(entry)}% so far"
        entry.state == "paused" -> "Paused in the download client"
        entry.state == "queued" || entry.state == "waiting" -> "Waiting to download"
        entry.state == "error" -> "Stopped with an error"
        else -> "Downloading, ${percent(entry)}% so far"
    }

    /** The sentence Watch mode shows for an entry. */
    fun text(entry: ArrivingEntry): String {
        val what = label(entry)
        return when {
            entry.state == "importing" || entry.state == "finishing" -> "$what is being added to the library"
            entry.secondsLeft != null && entry.state == "downloading" -> "$what arriving in ${aboutTime(entry.secondsLeft ?: 0.0)}"
            entry.state == "stalled" -> "$what is downloading slowly, ${percent(entry)}% so far"
            entry.state == "paused" -> "$what is paused in the download client"
            entry.state == "queued" || entry.state == "waiting" -> "$what is waiting to download"
            entry.state == "error" -> "$what stopped with an error"
            else -> "$what is downloading, ${percent(entry)}% so far"
        }
    }

    /** One item of a download the viewer may play while it downloads. */
    data class PlayTarget(val mediaType: String, val id: Long, val label: String)

    /** The movie, or up to MAX_PLAY_TARGETS episodes without a file yet, each with its button label. */
    fun playTargets(entry: ArrivingEntry): List<PlayTarget> {
        if (entry.mediaType == MediaTypes.MOVIE) return listOf(PlayTarget(MediaTypes.MOVIE, entry.mediaId, "Play while downloading"))
        return entry.episodes.filter { !it.hasFile }.take(MAX_PLAY_TARGETS).map { episode ->
            val label = if (entry.episodes.size == 1 || episode.episode == null) {
                "Play while downloading"
            } else {
                "Play episode ${episode.episode} while downloading"
            }
            PlayTarget(episode.mediaType, episode.id, label)
        }
    }

    /** Whether the entry offers to play, which needs the account's setting and a download that is moving. */
    fun canPlay(list: ArrivingList, entry: ArrivingEntry): Boolean =
        list.playWhileDownloading && (entry.state == "downloading" || entry.state == "stalled")

    /** The corner badge of an Arriving soon card, the share downloaded or Adding once it is imported. */
    fun badge(entry: ArrivingEntry): String =
        if (entry.state == "importing" || entry.state == "finishing") "Adding" else "${percent(entry)}%"

    /** The line under an Arriving soon card, the status for a movie and what arrives with its status otherwise. */
    fun cardLine(entry: ArrivingEntry): String =
        if (entry.mediaType == MediaTypes.MOVIE) status(entry) else "${label(entry)}, ${status(entry).lowercase()}"

    /** The notice while a play request waits for enough of the file. */
    fun waitingNotice(readiness: PartialReadiness): String =
        readiness.secondsUntilReady?.let { "Starts once enough has arrived, in ${aboutTime(it)}" } ?: "Starts once enough has arrived"

    private const val SECONDS_PER_MINUTE = 60.0
    private const val MINUTES_PER_HOUR = 60
    private const val TENTHS_OF_HOUR = 6.0
    private const val TENTHS = 10.0
    private const val HOURS_PER_DAY = 24.0
    private const val PERCENT = 100
    private const val MAX_PLAY_TARGETS = 6
}

/** How often a play request that waits for enough of the file asks again. */
const val PREPARE_RETRY_MILLIS = 5_000L

/** How often arriving entries are read again while shown. */
const val ARRIVING_REFRESH_MILLIS = 15_000L

/**
 * Asks the server to fetch the start of the file until enough of it is there, then calls onReady.
 * Returns the error message when the server refuses, null once it was ready.
 */
suspend fun waitForPartial(
    prepare: suspend () -> PartialReadiness,
    onWaiting: (String) -> Unit,
    onReady: () -> Unit,
): String? {
    while (true) {
        val readiness = try {
            prepare()
        } catch (error: IOException) {
            return messageOf(error, "Playing while downloading could not start.")
        }
        if (readiness.ready) {
            onReady()
            return null
        }
        onWaiting(ArrivingText.waitingNotice(readiness))
        delay(PREPARE_RETRY_MILLIS)
    }
}

/**
 * What of an item is still downloading, for its detail page, the web ArrivingBanner. Each entry
 * shows its sentence and progress, and the items of a moving download offer to play while it
 * downloads once enough has arrived. load reads the entries of the item, and play opens the player.
 */
@Composable
fun ArrivingBanner(
    load: suspend () -> ArrivingList,
    prepare: suspend (String, Long) -> PartialReadiness,
    onPlay: (PlayerRequest) -> Unit,
    modifier: Modifier = Modifier,
) {
    var list by remember { mutableStateOf<ArrivingList?>(null) }
    val read by rememberUpdatedState(load)
    LaunchedEffect(Unit) {
        while (true) {
            try {
                list = read()
            } catch (_: IOException) {
                // The banner keeps the last answer and asks again on the next round.
            }
            delay(ARRIVING_REFRESH_MILLIS)
        }
    }
    val current = list ?: return
    if (current.entries.isEmpty()) return
    Column(modifier, verticalArrangement = Arrangement.spacedBy(14.dp)) {
        current.entries.forEach { entry ->
            Column(Modifier.widthIn(max = 720.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(PlayerIcons.CloudDownload, contentDescription = null, tint = KinoraColors.Accent, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(8.dp))
                    Text(ArrivingText.text(entry), style = MaterialTheme.typography.bodyLarge, color = KinoraColors.Text)
                }
                ProgressBar(entry.progress.toFloat(), Modifier.fillMaxWidth())
                if (ArrivingText.canPlay(current, entry)) {
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        ArrivingText.playTargets(entry).forEach { target ->
                            PlayWhileDownloadingButton(target, prepare, onPlay)
                        }
                    }
                }
            }
        }
    }
}

/** One card of the Watch home's Arriving soon row, the poster with the share downloaded, which opens the item. */
@Composable
fun ArrivingCard(entry: ArrivingEntry, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val image = ImageUrls.watchImage(entry.posterPath, ImageUrls.POSTER)
    Column(modifier.width(CardShape.Poster.width)) {
        Surface(
            onClick = onClick,
            shape = ClickableSurfaceDefaults.shape(arrivingCorner),
            scale = ClickableSurfaceDefaults.scale(focusedScale = 1.08f),
            border = focusBorder(arrivingCorner),
            colors = ClickableSurfaceDefaults.colors(containerColor = KinoraColors.SurfaceRaised),
            modifier = Modifier.fillMaxWidth().aspectRatio(CardShape.Poster.aspect),
        ) {
            if (image != null) {
                RemoteImage(image, entry.title, Modifier.fillMaxSize())
            } else {
                Icon(
                    LucideIcons.Film,
                    contentDescription = null,
                    tint = KinoraColors.Muted,
                    modifier = Modifier.align(Alignment.Center).size(40.dp),
                )
            }
            Text(
                ArrivingText.badge(entry),
                style = MaterialTheme.typography.labelMedium,
                color = Color.White,
                modifier = Modifier
                    .align(Alignment.TopStart)
                    .padding(8.dp)
                    .background(Color.Black.copy(alpha = 0.7f), RoundedCornerShape(6.dp))
                    .padding(horizontal = 8.dp, vertical = 3.dp),
            )
            Box(Modifier.align(Alignment.BottomCenter).fillMaxWidth().height(6.dp).background(Color.Black.copy(alpha = 0.6f))) {
                Box(Modifier.fillMaxHeight().fillMaxWidth(entry.progress.toFloat().coerceIn(0f, 1f)).background(KinoraColors.Accent))
            }
        }
        Text(
            entry.title,
            style = MaterialTheme.typography.titleSmall,
            color = KinoraColors.Text,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(top = 8.dp),
        )
        Text(
            ArrivingText.cardLine(entry),
            style = MaterialTheme.typography.bodySmall,
            color = KinoraColors.Muted,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

private val arrivingCorner = RoundedCornerShape(10.dp)

/** Plays one item of a downloading release once enough of it is there, asking again until then. Select again cancels. */
@Composable
fun PlayWhileDownloadingButton(
    target: ArrivingText.PlayTarget,
    prepare: suspend (String, Long) -> PartialReadiness,
    onPlay: (PlayerRequest) -> Unit,
) {
    var waiting by remember { mutableStateOf(false) }
    var notice by remember { mutableStateOf<String?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    val play by rememberUpdatedState(onPlay)
    LaunchedEffect(waiting) {
        if (!waiting) return@LaunchedEffect
        val failure = waitForPartial(
            prepare = { prepare(target.mediaType, target.id) },
            onWaiting = { notice = it },
            onReady = {
                waiting = false
                play(PlayerRequest(target.mediaType, target.id, whileDownloading = true))
            },
        )
        if (failure != null) {
            waiting = false
            notice = null
            error = failure
        }
    }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        KinoraButton(
            if (waiting) "Cancel" else target.label,
            icon = if (waiting) null else LucideIcons.Play,
            onClick = {
                error = null
                notice = null
                waiting = !waiting
            },
        )
        (error ?: notice.takeIf { waiting })?.let {
            Text(it, style = MaterialTheme.typography.bodySmall, color = if (error != null) KinoraColors.Danger else KinoraColors.Muted)
        }
    }
}
