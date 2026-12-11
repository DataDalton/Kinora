package com.kinora.tv.core.api

import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

/** Turns what the user types for the server into the base URL the API paths are added to. */
object ServerAddress {
    const val API_PREFIX = "api/v1"

    /**
     * The server root for text such as 192.168.1.20, kinora.lan:8080 or https://watch.example.com/.
     * Text without a scheme gets http. A path typed after the host is kept, so Kinora behind a
     * path prefix works, and a trailing /api/v1 is removed. Null when it is not a usable address.
     */
    fun normalize(input: String): HttpUrl? {
        var text = input.trim()
        if (text.isEmpty() || text.any { it.isWhitespace() }) return null
        if (!text.contains("://")) text = "http://$text"
        val parsed = text.toHttpUrlOrNull() ?: return null
        if (parsed.host.isBlank()) return null
        val segments = parsed.pathSegments.filter { it.isNotEmpty() }.toMutableList()
        if (segments.size >= 2 && segments[segments.size - 2] == "api" && segments.last() == "v1") {
            segments.removeAt(segments.size - 1)
            segments.removeAt(segments.size - 1)
        }
        val builder = parsed.newBuilder().query(null).fragment(null).encodedPath("/")
        segments.forEach { builder.addPathSegment(it) }
        return builder.build()
    }

    /** The URL of an API path under a server root, such as watch, home for /api/v1/watch/home. */
    fun endpoint(server: HttpUrl, vararg segments: String): HttpUrl.Builder {
        val builder = server.newBuilder().query(null)
        API_PREFIX.split('/').forEach { builder.addPathSegment(it) }
        segments.forEach { builder.addPathSegment(it) }
        return builder
    }

    /** The server root as text without a trailing slash, for display. */
    fun display(server: HttpUrl): String = server.toString().removeSuffix("/")
}
