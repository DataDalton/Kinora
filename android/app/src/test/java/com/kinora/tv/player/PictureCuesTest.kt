package com.kinora.tv.player

import com.kinora.tv.core.playback.CueTimeline
import com.kinora.tv.core.playback.SupDisplaySet
import kotlinx.coroutines.Dispatchers
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

class PictureCuesTest {
    private fun set(second: Int, pictures: Int = 1) = SupDisplaySet(
        second * 1_000_000L,
        ByteArray(14).also { it[13] = pictures.toByte() },
    )

    private fun cues(sets: List<SupDisplaySet>, decodes: MutableList<Long>) = PictureCues(
        CueTimeline.sequential(sets.map { it.timeUs to (if (it.hasPictures) listOf(it) else emptyList()) }),
        Dispatchers.Unconfined,
    ) { set ->
        decodes += set.timeUs / 1_000_000
        listOf("picture ${set.timeUs / 1_000_000}")
    }

    @Test
    fun onlyTheShownPictureAndTheNextAreDecoded() {
        val decodes = mutableListOf<Long>()
        val pictures = cues((0 until 1000).map { set(it) }, decodes)
        pictures.at(500_000)
        val shown = pictures.at(600_000)
        assertEquals("picture 0", shown.single().cues.single())
        assertSame("the same list comes back while nothing changes", shown, pictures.at(700_000))
        assertEquals(listOf(0L, 1L), decodes)
        assertEquals("picture 1", pictures.at(1_100_000).single().cues.single())
        assertEquals(listOf(0L, 1L, 2L), decodes)
    }

    @Test
    fun aSetWithoutPicturesClearsTheScreen() {
        val decodes = mutableListOf<Long>()
        assertTrue(set(0).hasPictures)
        assertFalse(set(0, pictures = 0).hasPictures)
        val pictures = cues(listOf(set(1), set(3, pictures = 0), set(5)), decodes)
        assertTrue(pictures.at(0).isEmpty())
        assertEquals("picture 1", pictures.at(2_000_000).single().cues.single())
        assertTrue(pictures.at(4_000_000).isEmpty())
        assertEquals("picture 5", pictures.at(6_000_000).single().cues.single())
    }

    @Test
    fun aPictureDroppedFromMemoryDecodesAgain() {
        val decodes = mutableListOf<Long>()
        val pictures = cues((0 until 20).map { set(it) }, decodes)
        for (second in 0 until 20) pictures.at(second * 1_000_000L)
        decodes.clear()
        pictures.at(0)
        assertEquals("picture 0", pictures.at(100).single().cues.single())
        assertTrue(0L in decodes)
    }

    @Test
    fun aSeekFromOneGapToAnotherDecodesThePictureAfterIt() {
        val decodes = mutableListOf<Long>()
        val sets = listOf(set(1), set(2, pictures = 0), set(5), set(6, pictures = 0), set(9))
        val pictures = cues(sets, decodes)
        assertTrue(pictures.at(3_000_000).isEmpty())
        assertTrue(pictures.at(7_000_000).isEmpty())
        assertEquals(listOf(5L, 9L), decodes)
    }

    @Test
    fun aDecodedPictureIsAnnounced() {
        val pictures = cues(listOf(set(1), set(3)), mutableListOf())
        var announced = 0
        pictures.onReady = { announced++ }
        pictures.at(1_500_000)
        assertEquals(2, announced)
        pictures.at(1_600_000)
        assertEquals(2, announced)
    }
}
