package com.kinora.tv.core.api

import com.kinora.tv.core.model.WatchCard
import kotlinx.serialization.json.Json
import okhttp3.HttpUrl.Companion.toHttpUrl
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class ImageUrlsTest {
    private val frame = "/stream/frames/5/720.webp?v=key&t=token"

    @Test
    fun episodesShowTheirStillFirstAndTheFrameOfTheirFileWithoutOne() {
        val server = "https://media.example/kinora".toHttpUrl()
        assertEquals(
            "https://image.tmdb.org/t/p/w780/still.jpg",
            ImageUrls.episodeImage("/still.jpg", frame, server),
        )
        assertEquals(
            "https://media.example/kinora/stream/frames/5/720.webp?v=key&t=token",
            ImageUrls.episodeImage(null, frame, server),
        )
        assertNull(ImageUrls.episodeImage(null, null, server))
        assertNull(ImageUrls.episodeImage(null, frame, null))
    }

    @Test
    fun cardsCarryTheFrameLink() {
        val strict = Json(from = KinoraJson) { ignoreUnknownKeys = false }
        val card = strict.decodeFromString(
            WatchCard.serializer(),
            """{"mediaType": "episode", "id": 5, "title": "Show", "stillPath": null, "frameUrl": "$frame", "playable": true}""",
        )
        assertEquals(frame, card.frameUrl)
    }
}
