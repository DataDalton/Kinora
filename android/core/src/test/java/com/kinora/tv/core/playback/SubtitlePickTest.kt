package com.kinora.tv.core.playback

import com.kinora.tv.core.api.ApiException
import com.kinora.tv.core.model.PlaybackMediaInfo
import com.kinora.tv.core.model.PlaybackSession
import com.kinora.tv.core.model.PlaybackSubtitleTrack
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SubtitlePickTest {
    private val english = PlaybackSubtitleTrack(2, language = "eng", trackKey = "s:2", url = "/2.vtt")
    private val german = PlaybackSubtitleTrack(3, language = "ger", trackKey = "s:3", url = "/3.vtt")
    private val burned = PlaybackSubtitleTrack(4, language = "fre", trackKey = "s:4")
    private val discarded = mutableListOf<PlaybackSession>()
    private val requests = mutableListOf<StreamChoice>()

    private fun session(id: String, fileId: Long, selected: Int?, vararg tracks: PlaybackSubtitleTrack) =
        PlaybackSession(
            playSessionId = id,
            streamUrl = "/$id",
            fileId = fileId,
            media = PlaybackMediaInfo("movie", 1),
            subtitleTracks = tracks.toList(),
            selectedSubtitleIndex = selected,
        )

    private fun open(pick: SubtitlePick?, fileId: Long?, answer: (StreamChoice) -> PlaybackSession): OpenedSession = runBlocking {
        SubtitlePicks.open(StreamChoice(maxHeight = 720), pick, fileId, { discarded += it }) { choice ->
            requests += choice
            answer(choice)
        }
    }

    @Test
    fun offStaysOffInANewStream() {
        val opened = open(SubtitlePick.Off, 1) { session("a", 1, null, english, german) }
        assertEquals(StreamChoice(maxHeight = 720, subtitleIndex = null, subtitleChosen = true), requests.single())
        assertNull(opened.drawnIndex)
        assertEquals(SubtitlePick.Off, opened.pick)
    }

    @Test
    fun aTrackOfTheSameFileIsAskedForByItsIndex() {
        val opened = open(SubtitlePick.Track(1, german), 1) { session("a", 1, it.subtitleIndex, english, german) }
        assertEquals(3, requests.single().subtitleIndex)
        assertEquals(3, opened.drawnIndex)
    }

    @Test
    fun withoutAPickTheServerDecides() {
        val opened = open(null, 1) { session("a", 1, 2, english, german) }
        assertEquals(StreamChoice(maxHeight = 720), requests.single())
        assertEquals(2, opened.drawnIndex)
        assertNull(opened.pick)
    }

    @Test
    fun anotherFileFindsTheTrackByLanguageAndKind() {
        val signs = PlaybackSubtitleTrack(7, language = "ger", forced = true, trackKey = "s:7", url = "/7.vtt")
        val full = PlaybackSubtitleTrack(8, language = "ger", trackKey = "s:8", url = "/8.vtt")
        val opened = open(SubtitlePick.Track(1, german), 2) { session("b", 2, 6, english.copy(index = 6), signs, full) }
        assertTrue(!requests.single().subtitleChosen)
        assertEquals(8, opened.drawnIndex)
        assertEquals(SubtitlePick.Track(2, full), opened.pick)
        assertTrue(discarded.isEmpty())
    }

    @Test
    fun aTrackDrawnIntoThePictureOpensASecondSession() {
        val opened = open(SubtitlePick.Track(1, burned), 2) { choice ->
            if (choice.subtitleChosen) session("c", 2, choice.subtitleIndex, english, burned) else session("b", 2, 2, english, burned)
        }
        assertEquals(listOf("b"), discarded.map { it.playSessionId })
        assertEquals("c", opened.session.playSessionId)
        assertNull(opened.drawnIndex)
    }

    @Test
    fun aRefusedTrackFallsBackToTheServersPick() {
        val opened = open(SubtitlePick.Track(1, german), 1) { choice ->
            if (choice.subtitleChosen) throw ApiException(400, "No such subtitle") else session("b", 2, 2, english)
        }
        assertEquals(2, requests.size)
        assertEquals(2, opened.drawnIndex)
    }
}
