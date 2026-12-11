package com.kinora.tv.player

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Text
import com.kinora.tv.core.model.PlaybackSession
import com.kinora.tv.core.model.PlaybackSessionStats
import com.kinora.tv.core.model.PlaybackSubtitleTrack
import com.kinora.tv.core.playback.TrackLabels
import com.kinora.tv.ui.theme.KinoraColors
import com.kinora.tv.ui.theme.Overscan

/**
 * Figures the TV reads from its own decoder and buffer. throughput is the bits per second
 * arriving, null before the first measure.
 */
data class LocalStats(
    val width: Int = 0,
    val height: Int = 0,
    val dropped: Int? = null,
    val rendered: Int? = null,
    val bufferSeconds: Double = 0.0,
    val throughput: Long? = null,
)

/** The recent throughput and buffer samples the sparklines draw, one per local refresh. */
data class StatsHistory(val throughput: List<Long?> = emptyList(), val buffer: List<Double> = emptyList()) {
    fun add(local: LocalStats): StatsHistory = StatsHistory(
        (throughput + local.throughput).takeLast(HISTORY_LENGTH),
        (buffer + local.bufferSeconds).takeLast(HISTORY_LENGTH),
    )

    companion object {
        /** Samples kept for the sparklines, a minute at one refresh a second. */
        const val HISTORY_LENGTH = 60
    }
}

/** What the stats overlay shows, the server's figures beside the TV's own. playingBitrate is the rate of the variant playing. */
data class StatsView(
    val stats: PlaybackSessionStats? = null,
    val local: LocalStats? = null,
    val history: StatsHistory = StatsHistory(),
    val playingBitrate: Long? = null,
)

/** A sparkline under a row, the values with the floor its scale never drops below. */
data class StatsChart(val values: List<Double?>, val floor: Double, val color: Color, val caption: String)

data class StatsRow(val label: String, val value: String?, val chart: StatsChart? = null)

data class StatsSection(val name: String, val color: Color, val rows: List<StatsRow>)

/** The figures of the stats overlay in the sections and order of the web player's overlay. */
object PlayerStats {
    const val LOCAL_REFRESH_MILLIS = 1000L
    const val SERVER_REFRESH_MILLIS = 5000L
    private const val BUFFER_SCALE_FLOOR_SECONDS = 30.0
    private const val THROUGHPUT_FLOOR = 1_000_000.0

    private val PLAYBACK = Color(0xFF38BDF8)
    private val VIDEO = Color(0xFFA78BFA)
    private val AUDIO = Color(0xFFF472B6)
    private val NETWORK = Color(0xFF34D399)
    private val SERVER = Color(0xFFFBBF24)

    /** The colours of the play methods, from a straight copy to a full conversion. */
    fun methodColor(method: String): Color = when (method) {
        "direct" -> Color(0xFF4ADE80)
        "transcode" -> Color(0xFFFBBF24)
        else -> Color(0xFF60A5FA)
    }

    private val CONTAINER_NAMES = mapOf(
        "matroska,webm" to "Matroska (MKV)",
        "matroska" to "Matroska (MKV)",
        "webm" to "WebM",
        "mov,mp4,m4a,3gp,3g2,mj2" to "MP4",
        "mp4" to "MP4",
        "mpegts" to "MPEG-TS",
        "avi" to "AVI",
    )
    private val TONE_MAP_LABELS = mapOf(
        "bt.2390" to "BT.2390",
        "bt.2446a" to "BT.2446 method A",
        "spline" to "Spline",
        "hable" to "Hable",
        "mobius" to "Mobius",
        "reinhard" to "Reinhard",
    )
    private val HDR_LABELS = mapOf("HDR10" to "HDR10", "HDR10+" to "HDR10+", "HLG" to "HLG", "DV" to "Dolby Vision")

    fun containerLabel(container: String?): String? = container?.let { CONTAINER_NAMES[it] ?: it }

    fun hdrLabel(hdrType: String?, dolbyVisionProfile: Int?): String? = when {
        hdrType == null || hdrType == "SDR" -> null
        dolbyVisionProfile != null && dolbyVisionProfile > 0 -> "Dolby Vision profile $dolbyVisionProfile"
        else -> HDR_LABELS[hdrType] ?: hdrType
    }

    fun heightLabel(height: Int?): String? = height?.takeIf { it > 0 }?.let { if (it >= UHD_HEIGHT) "4K" else "${it}p" }

    fun rateLabel(bitsPerSecond: Long?): String? = bitsPerSecond?.takeIf { it > 0 }?.let(::bitrateLabel)

    fun fpsLabel(fps: Double?): String? = fps?.takeIf { it > 0 }?.let {
        if (it % 1.0 == 0.0) "${it.toLong()} fps" else "%.3f fps".format(it)
    }

    private fun joined(vararg parts: String?): String = parts.filter { !it.isNullOrEmpty() }.joinToString(" · ")

    /**
     * The sections of the overlay. subtitle is the track showing and drawing how it is drawn,
     * playingBitrate the rate of the variant playing now when the stream reports one.
     */
    fun sections(
        session: PlaybackSession,
        view: StatsView,
        subtitle: PlaybackSubtitleTrack?,
        subtitleDrawing: String?,
        speed: Float,
        playingBitrate: Long?,
    ): List<StatsSection> {
        val stats = view.stats?.takeIf { it.playSessionId.isEmpty() || it.playSessionId == session.playSessionId }
        val local = view.local
        val quality = session.quality
        val source = stats?.video
        val output = stats?.output
        val videoConverted = output?.videoAction == "convert"
        val audioConverted = output?.audioAction == "convert"
        val hdr = hdrLabel(source?.hdrType ?: session.video?.hdrType ?: quality?.source?.hdrType, quality?.source?.dolbyVisionProfile)
        val toneMapping = when {
            quality?.toneMap == true -> joined(
                "To SDR",
                quality.toneMapMethod?.let { TONE_MAP_LABELS[it] ?: it },
                if (quality.dolbyVisionReshape) "Dolby Vision reshaped" else null,
            )
            hdr != null -> "Off, HDR sent as is"
            else -> null
        }
        val currentBitrate = playingBitrate ?: quality?.rungs?.firstOrNull()?.bitrate
        val sourceBitrate = stats?.sourceBitrate ?: quality?.source?.bitrate
        val latestThroughput = view.history.throughput.lastOrNull { it != null }
        val audioPosition = session.audioTracks.indexOfFirst { it.index == session.selectedAudioIndex }
        val audio = session.audioTracks.getOrNull(audioPosition)
        val width = source?.width ?: session.video?.width
        val height = source?.height ?: session.video?.height
        val subtitlePosition = session.subtitleTracks.indexOf(subtitle)
        return listOf(
            StatsSection(
                "Playback",
                PLAYBACK,
                listOf(
                    StatsRow("Method", joined(TrackLabels.methodLabel(session.method), session.reasons.joinToString(", ").ifEmpty { null })),
                    StatsRow("Delivery", if (session.isHls) "HLS segments" else "Whole file"),
                    StatsRow("Container", containerLabel(stats?.container)),
                    StatsRow(
                        "Subtitles",
                        subtitle?.let { joined(TrackLabels.subtitle(it, subtitlePosition.coerceAtLeast(0)), it.format, subtitleDrawing) } ?: "Off",
                    ),
                    StatsRow("Speed", if (speed == 1f) null else PlayerViewModel.speedLabel(speed)),
                ),
            ),
            StatsSection(
                "Video",
                VIDEO,
                listOf(
                    StatsRow(
                        "In",
                        joined(
                            (source?.codec ?: session.video?.codec)?.uppercase(),
                            source?.profile,
                            if (width != null && height != null) "${width}x$height" else null,
                            fpsLabel(source?.fps),
                            source?.pixFmt,
                        ).ifEmpty { null },
                    ),
                    StatsRow(
                        "Out",
                        when {
                            output == null -> null
                            videoConverted -> joined(
                                "Converted to ${output.videoCodec?.uppercase() ?: "H264"}",
                                heightLabel(output.height),
                                rateLabel(output.bitrate),
                                if (output.burnSubtitle) "subtitles drawn in" else null,
                            )
                            output.videoAction == "copy" -> "Copied as is"
                            else -> null
                        },
                    ),
                    StatsRow("Decoded", local?.takeIf { it.width > 0 }?.let { "${it.width}x${it.height}" }),
                    StatsRow("HDR", hdr ?: if (session.video != null) "SDR" else null),
                    StatsRow("Tone map", toneMapping),
                    StatsRow("Frames", local?.rendered?.let { "${local.dropped ?: 0} dropped of $it" }),
                ),
            ),
            StatsSection(
                "Audio",
                AUDIO,
                listOf(
                    StatsRow("In", audio?.let { joined(TrackLabels.audio(it, audioPosition), if (it.default) "default" else null) }),
                    StatsRow(
                        "Out",
                        when {
                            output != null && audioConverted -> joined(
                                "Converted to ${output.audioCodec?.uppercase() ?: "AAC"}",
                                TrackLabels.channelLabel(output.audioChannels),
                                rateLabel(output.audioBitrate),
                            )
                            output?.audioAction == "copy" -> "Copied as is"
                            else -> null
                        },
                    ),
                ),
            ),
            StatsSection(
                "Network",
                NETWORK,
                listOf(
                    StatsRow(
                        "Bitrate",
                        joined(rateLabel(currentBitrate)?.let { "$it now" }, rateLabel(sourceBitrate)?.let { "$it source" }).ifEmpty { null },
                    ),
                    StatsRow(
                        "Throughput",
                        joined(
                            if (latestThroughput == 0L) "Idle, enough is buffered" else rateLabel(latestThroughput),
                            if (quality?.remote == true) "away from home" else null,
                        ).ifEmpty { "Measuring" },
                        StatsChart(
                            view.history.throughput.map { it?.toDouble() },
                            currentBitrate?.toDouble() ?: THROUGHPUT_FLOOR,
                            NETWORK,
                            "Last minute",
                        ),
                    ),
                    StatsRow(
                        "Buffer",
                        local?.let { "%.1f s ahead".format(it.bufferSeconds) },
                        StatsChart(view.history.buffer, BUFFER_SCALE_FLOOR_SECONDS, PLAYBACK, "Last minute"),
                    ),
                ),
            ),
            StatsSection(
                "Server",
                SERVER,
                listOf(
                    StatsRow(
                        "Encoder",
                        when {
                            videoConverted -> stats?.encoder?.label ?: "Starting"
                            output != null -> "None, the video is not converted"
                            else -> null
                        },
                    ),
                    StatsRow("Session", session.playSessionId),
                ),
            ),
        )
    }

    private const val UHD_HEIGHT = 2000
}

private val statsShape = RoundedCornerShape(12.dp)

/**
 * The stats overlay in the top left corner, kept above the controls along the bottom. A long
 * overlay is cut at that edge.
 */
@Composable
fun StatsCorner(sections: List<StatsSection>, method: String) {
    Box(Modifier.fillMaxSize().padding(top = Overscan.vertical, start = Overscan.horizontal, bottom = STATS_BOTTOM_CLEARANCE)) {
        StatsOverlay(sections, method)
    }
}

/** Room left free under the overlay for the title and seek bar of the controls. */
private val STATS_BOTTOM_CLEARANCE = 170.dp

/**
 * Live figures about the stream in the player's top left corner, in compact monospace text,
 * the web player's stats overlay. Rows without a value are left out.
 */
@Composable
fun StatsOverlay(sections: List<StatsSection>, method: String, modifier: Modifier = Modifier) {
    Column(
        modifier
            .width(520.dp)
            .background(Color(0xCC0A0C10), statsShape)
            .border(1.dp, Color.White.copy(alpha = 0.1f), statsShape)
            .verticalScroll(rememberScrollState())
            .padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        sections.forEach { section ->
            val rows = section.rows.filter { !it.value.isNullOrEmpty() }
            if (rows.isEmpty()) return@forEach
            Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(section.name.uppercase(), style = MaterialTheme.typography.labelSmall, color = section.color)
                rows.forEach { row ->
                    val methodRow = row.label == "Method" && section.name == "Playback"
                    StatsLine(row, if (methodRow) PlayerStats.methodColor(method) else null)
                }
            }
        }
    }
}

@Composable
private fun StatsLine(row: StatsRow, valueColor: Color?) {
    Row(verticalAlignment = Alignment.Top) {
        Text(
            row.label,
            fontFamily = FontFamily.Monospace,
            fontSize = 11.sp,
            color = KinoraColors.Muted,
            modifier = Modifier.width(84.dp),
        )
        Column(Modifier.weight(1f)) {
            Text(row.value.orEmpty(), fontFamily = FontFamily.Monospace, fontSize = 11.sp, color = valueColor ?: Color.White)
            row.chart?.let { chart ->
                Spacer(Modifier.height(3.dp))
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Sparkline(chart, Modifier.size(width = 200.dp, height = 22.dp))
                    Spacer(Modifier.width(8.dp))
                    Text(chart.caption, fontSize = 10.sp, color = KinoraColors.Muted)
                }
            }
        }
    }
}

/** A small boxed chart of the recent values. The scale never drops below the chart's floor. */
@Composable
private fun Sparkline(chart: StatsChart, modifier: Modifier = Modifier) {
    Canvas(modifier.border(1.dp, Color.White.copy(alpha = 0.12f), RoundedCornerShape(4.dp)).padding(2.dp)) {
        val values = chart.values
        if (values.size < 2) return@Canvas
        val top = maxOf(chart.floor, values.maxOf { it ?: 0.0 })
        val span = maxOf(values.size - 1, MIN_SPARKLINE_SPAN)
        val path = Path()
        var started = false
        values.forEachIndexed { index, value ->
            if (value == null) {
                started = false
                return@forEachIndexed
            }
            val point = Offset(size.width * index / span, size.height * (1f - (value / top).toFloat().coerceIn(0f, 1f)))
            if (started) path.lineTo(point.x, point.y) else path.moveTo(point.x, point.y)
            started = true
        }
        drawPath(path, chart.color, style = Stroke(width = 1.5.dp.toPx()))
    }
}

// The fewest sample gaps a sparkline spreads across its width.
private const val MIN_SPARKLINE_SPAN = 10

/** Whether the stats overlay shows over the picture, kept on this TV the way the web player keeps it per browser. */
fun statsRowLabel(open: Boolean): String = if (open) "Shown over the picture" else "Off"
