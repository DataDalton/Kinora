package com.kinora.tv.core.api

import com.kinora.tv.core.playback.resolveServerLink
import okhttp3.HttpUrl

/** Artwork URLs from the paths the Watch routes return. */
object ImageUrls {
    private const val TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p"

    const val POSTER = "w342"
    const val POSTER_LARGE = "w500"
    const val STILL = "w780"
    const val BACKDROP = "w1280"
    const val PROFILE = "w185"

    /** A TMDB path at the given size, or an absolute Deezer or AniList URL as it is. */
    fun watchImage(path: String?, size: String = POSTER): String? {
        if (path.isNullOrBlank()) return null
        if (path.startsWith("http://") || path.startsWith("https://")) return path
        val separator = if (path.startsWith("/")) "" else "/"
        return "$TMDB_IMAGE_BASE/$size$separator$path"
    }

    /**
     * The picture of an episode. The TMDB still when there is one, else the frame of the
     * episode's file the server linked in frameUrl, read under the server root, else null.
     */
    fun episodeImage(stillPath: String?, frameUrl: String?, server: HttpUrl?): String? =
        watchImage(stillPath, STILL) ?: server?.let { resolveServerLink(it, frameUrl)?.toString() }
}
