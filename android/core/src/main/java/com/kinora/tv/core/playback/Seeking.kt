package com.kinora.tv.core.playback

import com.kinora.tv.core.model.PlaybackChapter
import com.kinora.tv.core.model.PlaybackThumbnails
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import kotlin.math.floor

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
