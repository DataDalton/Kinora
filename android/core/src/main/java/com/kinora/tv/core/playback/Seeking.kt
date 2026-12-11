package com.kinora.tv.core.playback

import com.kinora.tv.core.model.PlaybackChapter
import com.kinora.tv.core.model.PlaybackThumbnails
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import kotlin.math.abs
import kotlin.math.floor
import kotlin.math.roundToLong

/**
 * Adds up seeks in the same direction made within chainMillis of the last one, so the overlay
 * shows +30 s after three presses of right the way the web player does.
 */
class SeekChain(private val chainMillis: Long = SEEK_CHAIN_MILLIS) {
    private var direction = 0
    private var total = 0.0
    private var lastAt = Long.MIN_VALUE

    /** Counts a seek of the given seconds at the given time and returns the signed total of the run. */
    fun add(seconds: Double, nowMillis: Long): Double {
        val step = if (seconds < 0) -1 else 1
        total = if (step == direction && nowMillis - lastAt < chainMillis) total + abs(seconds) else abs(seconds)
        direction = step
        lastAt = nowMillis
        return step * total
    }

    companion object {
        const val SEEK_CHAIN_MILLIS = 1000L
    }
}

/** "+10 s" or "-30 s" from a signed number of seconds. */
fun seekLabel(seconds: Double): String {
    val rounded = abs(seconds).roundToLong()
    return "${if (seconds < 0) "-" else "+"}$rounded s"
}

/** 1:02:03 or 2:03, the way the web player writes times. */
fun formatTimecode(seconds: Double): String {
    val total = if (seconds.isFinite() && seconds > 0) floor(seconds).toLong() else 0L
    val hours = total / 3600
    val minutes = (total % 3600) / 60
    val secs = total % 60
    return if (hours > 0) {
        "$hours:${minutes.toString().padStart(2, '0')}:${secs.toString().padStart(2, '0')}"
    } else {
        "$minutes:${secs.toString().padStart(2, '0')}"
    }
}

/** A sprite tile, its sheet URL and its pixel rectangle inside the sheet. */
data class ThumbnailTile(val url: String, val x: Int, val y: Int, val width: Int, val height: Int)

/**
 * The tile showing the given time. Tile n of the file is tile n mod (columns * rows) of sheet n
 * div (columns * rows). Null without usable sheets.
 */
fun thumbnailTileAt(thumbnails: PlaybackThumbnails?, time: Double): ThumbnailTile? {
    if (thumbnails == null || thumbnails.sheets.isEmpty()) return null
    if (!(thumbnails.interval > 0) || thumbnails.columns < 1 || thumbnails.rows < 1) return null
    val perSheet = thumbnails.columns * thumbnails.rows
    val lastTile = thumbnails.sheets.size * perSheet - 1
    val tile = floor(time.coerceAtLeast(0.0) / thumbnails.interval).toInt().coerceIn(0, lastTile)
    val inSheet = tile % perSheet
    return ThumbnailTile(
        url = thumbnails.sheets[tile / perSheet],
        x = (inSheet % thumbnails.columns) * thumbnails.tileWidth,
        y = (inSheet / thumbnails.columns) * thumbnails.tileHeight,
        width = thumbnails.tileWidth,
        height = thumbnails.tileHeight,
    )
}

/** The chapter playing at the given time, or null. */
fun chapterAt(chapters: List<PlaybackChapter>, time: Double): PlaybackChapter? =
    chapters.lastOrNull { time >= it.start && (it.end == null || time < it.end) }

/**
 * A link from a session answer as a full URL. The server sends paths such as
 * /stream/abc/file?t=token, which are read under the server root, so a server behind a path
 * prefix keeps its prefix. Full URLs, such as TMDB artwork, stay as they are.
 */
fun resolveServerLink(server: HttpUrl, link: String?): HttpUrl? {
    if (link.isNullOrBlank()) return null
    link.toHttpUrlOrNull()?.let { return it }
    // A saved root such as https://example.com/kinora has no trailing slash, and a relative
    // link would replace its last segment, so the root is read as a folder.
    val folder = if (server.encodedPath.endsWith("/")) server else server.newBuilder().addPathSegment("").build()
    return folder.resolve(link.trimStart('/'))
}
