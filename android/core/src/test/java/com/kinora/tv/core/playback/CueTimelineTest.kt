package com.kinora.tv.core.playback

import org.junit.Assert.assertEquals
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

class CueTimelineTest {
    private fun texts(events: List<TimedCues<String>>) = events.flatMap { it.cues }

    @Test
    fun overlappingEventsShowTogetherInStartOrder() {
        val timeline = CueTimeline(
            listOf(
                TimedCues(5_000_000, 9_000_000, listOf("b")),
                TimedCues(2_000_000, 30_000_000, listOf("a")),
                TimedCues(12_000_000, 14_000_000, listOf("c")),
                TimedCues(15_000_000, 15_000_000, listOf("empty")),
            ),
        )
        assertTrue(timeline.at(1_999_999).isEmpty())
        assertEquals(listOf("a"), texts(timeline.at(2_000_000)))
        assertEquals(listOf("a", "b"), texts(timeline.at(6_000_000)))
        assertEquals(listOf("a"), texts(timeline.at(9_000_000)))
        assertEquals(listOf("a", "c"), texts(timeline.at(13_000_000)))
        assertEquals(listOf("a"), texts(timeline.at(15_000_000)))
        assertTrue(timeline.at(30_000_000).isEmpty())
    }

    @Test
    fun theSameEventsComeBackAsTheSameList() {
        val timeline = CueTimeline(listOf(TimedCues(0, 1_000_000, listOf("a"))))
        val first = timeline.at(100)
        assertSame(first, timeline.at(200))
        assertTrue(timeline.at(2_000_000).isEmpty())
    }

    @Test
    fun aDelayShiftsTheClockTheTimelineIsAskedWith() {
        val timeline = CueTimeline(listOf(TimedCues(10_000_000, 12_000_000, listOf("line"))))
        val delayUs = 1_500_000L
        assertTrue(timeline.at(10_500_000 - delayUs).isEmpty())
        assertEquals(listOf("line"), texts(timeline.at(11_600_000 - delayUs)))
        // A negative delay shows the line before its own time, and positions before zero find nothing.
        assertEquals(listOf("line"), texts(timeline.at(9_000_000 + 1_000_000)))
        assertTrue(timeline.at(0 - 5_000_000).isEmpty())
    }

    @Test
    fun pictureEventsShowUntilTheNextOneAndEmptyOnesClear() {
        val timeline = CueTimeline.sequential(
            listOf(
                3_000_000L to listOf("first"),
                1_000_000L to listOf("zero"),
                5_000_000L to emptyList(),
                8_000_000L to listOf("last"),
            ),
        )
        assertEquals(listOf("zero"), texts(timeline.at(2_000_000)))
        assertEquals(listOf("first"), texts(timeline.at(4_999_999)))
        assertTrue(timeline.at(6_000_000).isEmpty())
        assertEquals(listOf("last"), texts(timeline.at(Long.MAX_VALUE - 1)))
        assertTrue(timeline.at(Long.MIN_VALUE).isEmpty())
    }

    @Test
    fun theNextChangeIsTheNextStartOrEnd() {
        val timeline = CueTimeline(
            listOf(TimedCues(2_000_000, 9_000_000, listOf("a")), TimedCues(5_000_000, 7_000_000, listOf("b"))),
        )
        assertEquals(2_000_000, timeline.nextChange(0))
        assertEquals(5_000_000, timeline.nextChange(2_000_000))
        assertEquals(7_000_000, timeline.nextChange(5_000_000))
        assertEquals(9_000_000, timeline.nextChange(7_000_000))
        assertEquals(Long.MAX_VALUE, timeline.nextChange(9_000_000))
    }

    @Test
    fun askingForTheNextChangeLeavesTheShownListAsItIs() {
        val timeline = CueTimeline(listOf(TimedCues(0, 1_000_000, listOf("a"))))
        val shown = timeline.at(100)
        timeline.nextChange(5_000_000)
        assertSame(shown, timeline.at(200))
    }
}
