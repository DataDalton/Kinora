package com.kinora.tv.core.playback

import com.kinora.tv.core.api.ServerAddress
import com.kinora.tv.core.model.PlaybackAudioTrack
import com.kinora.tv.core.model.PlaybackChapter
import com.kinora.tv.core.model.PlaybackSubtitleTrack
import com.kinora.tv.core.model.PlaybackThumbnails
import okhttp3.HttpUrl.Companion.toHttpUrl
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayOutputStream

class SeekingTest {
    @Test
    fun seeksInOneDirectionAddUpWithinTheChainTime() {
        val chain = SeekChain()
        assertEquals(10.0, chain.add(10.0, 1_000), 0.0)
        assertEquals(20.0, chain.add(10.0, 1_500), 0.0)
        assertEquals(30.0, chain.add(10.0, 2_400), 0.0)
        // A pause longer than the chain time starts a new run.
        assertEquals(10.0, chain.add(10.0, 3_500), 0.0)
        // A change of direction starts a new run.
        assertEquals(-10.0, chain.add(-10.0, 3_600), 0.0)
        assertEquals(-20.0, chain.add(-10.0, 3_700), 0.0)
        assertEquals("+30 s", seekLabel(30.0))
        assertEquals("-20 s", seekLabel(-20.0))
    }

    @Test
    fun timecodesMatchTheWebPlayer() {
        assertEquals("0:00", formatTimecode(-3.0))
        assertEquals("0:07", formatTimecode(7.9))
        assertEquals("12:05", formatTimecode(725.0))
        assertEquals("1:02:03", formatTimecode(3723.0))
        assertEquals("0:00", formatTimecode(Double.NaN))
    }

    @Test
    fun thumbnailTilesWalkTheSheetsInTimeOrder() {
        val sheets = PlaybackThumbnails(10.0, columns = 5, rows = 5, tileWidth = 320, tileHeight = 180, sheets = listOf("a.jpg", "b.jpg"))
        assertEquals(ThumbnailTile("a.jpg", 0, 0, 320, 180), thumbnailTileAt(sheets, 0.0))
        assertEquals(ThumbnailTile("a.jpg", 2 * 320, 1 * 180, 320, 180), thumbnailTileAt(sheets, 75.0))
        assertEquals(ThumbnailTile("b.jpg", 320, 0, 320, 180), thumbnailTileAt(sheets, 260.0))
        // Past the last tile the last one shows.
        assertEquals(ThumbnailTile("b.jpg", 4 * 320, 4 * 180, 320, 180), thumbnailTileAt(sheets, 99_999.0))
        assertNull(thumbnailTileAt(sheets.copy(sheets = emptyList()), 10.0))
        assertNull(thumbnailTileAt(sheets.copy(interval = 0.0), 10.0))
        assertNull(thumbnailTileAt(null, 10.0))
    }

    @Test
    fun chaptersAreFoundByTime() {
        val chapters = listOf(PlaybackChapter(0.0, 40.0, "Opening"), PlaybackChapter(40.0, null, "Rest"))
        assertEquals("Opening", chapterAt(chapters, 39.9)?.title)
        assertEquals("Rest", chapterAt(chapters, 500.0)?.title)
    }

    @Test
    fun serverLinksResolveUnderTheServerRoot() {
        val root = "http://192.168.1.20:8000/".toHttpUrl()
        assertEquals("http://192.168.1.20:8000/stream/a/file?t=x", resolveServerLink(root, "/stream/a/file?t=x").toString())
        val prefixed = "https://home.example.com/kinora/".toHttpUrl()
        assertEquals(
            "https://home.example.com/kinora/stream/a/master.m3u8?t=x",
            resolveServerLink(prefixed, "/stream/a/master.m3u8?t=x").toString(),
        )
        // The server address as setup saves it, without a trailing slash after the prefix.
        val saved = ServerAddress.normalize("https://home.example.com/kinora")!!
        assertEquals("https://home.example.com/kinora", saved.toString())
        assertEquals("https://home.example.com/kinora/stream/a/file?t=x", resolveServerLink(saved, "/stream/a/file?t=x").toString())
        assertEquals("https://image.tmdb.org/t/p/w1280/a.jpg", resolveServerLink(root, "https://image.tmdb.org/t/p/w1280/a.jpg").toString())
        assertNull(resolveServerLink(root, null))
    }

    @Test
    fun displayModesArePickedByWholeMultiplesOfTheFrameRate() {
        val modes = listOf(
            DisplayModeOption(1, 3840, 2160, 60f),
            DisplayModeOption(2, 3840, 2160, 59.94f),
            DisplayModeOption(3, 3840, 2160, 50f),
            DisplayModeOption(4, 3840, 2160, 23.976f),
            DisplayModeOption(5, 3840, 2160, 24f),
            DisplayModeOption(6, 1920, 1080, 23.976f),
        )
        val current = modes.first()
        assertEquals(4, FrameRates.pickMode(modes, current, 23.976f)?.id)
        assertEquals(5, FrameRates.pickMode(modes, current, 24f)?.id)
        assertEquals(3, FrameRates.pickMode(modes, current, 25f)?.id)
        assertEquals(2, FrameRates.pickMode(modes, current, 29.97f)?.id)
        assertEquals(1, FrameRates.pickMode(modes, current, 30f)?.id)
        assertNull(FrameRates.pickMode(modes, current, 0f))
        assertNull(FrameRates.pickMode(listOf(DisplayModeOption(1, 1920, 1080, 60f)), current, 24f))
        assertTrue(FrameRates.canSwitch(modes, current))
        assertFalse(FrameRates.canSwitch(listOf(current), current))
        assertEquals(FrameRateMatching.SEAMLESS, FrameRateMatching.fromKey(null))
        assertEquals(FrameRateMatching.SWITCH, FrameRateMatching.fromKey("switch"))
    }

    private fun segment(out: ByteArrayOutputStream, ptsTicks: Long, type: Int, payload: ByteArray) {
        out.write('P'.code)
        out.write('G'.code)
        for (shift in listOf(24, 16, 8, 0)) out.write(((ptsTicks shr shift) and 0xFF).toInt())
        repeat(4) { out.write(0) }
        out.write(type)
        out.write(payload.size shr 8)
        out.write(payload.size and 0xFF)
        out.write(payload)
    }

    @Test
    fun supFilesSplitIntoDisplaySetsWithoutTheirHeaders() {
        val out = ByteArrayOutputStream()
        segment(out, 90_000, 0x16, byteArrayOf(1, 2, 3))
        segment(out, 90_000, 0x14, byteArrayOf(4))
        segment(out, 90_000, 0x80, ByteArray(0))
        segment(out, 270_000, 0x16, byteArrayOf(9))
        segment(out, 270_000, 0x80, ByteArray(0))
        val bytes = out.toByteArray()
        assertTrue(SupFile.isSup(bytes))
        val sets = SupFile.parse(bytes)
        assertEquals(listOf(1_000_000L, 3_000_000L), sets.map { it.timeUs })
        assertArrayEquals(byteArrayOf(0x16, 0, 3, 1, 2, 3, 0x14, 0, 1, 4, 0x80.toByte(), 0, 0), sets[0].data)
        // A cut off file keeps the complete sets.
        assertEquals(1, SupFile.parse(bytes.copyOf(bytes.size - 5)).size)
        assertFalse(SupFile.isSup(byteArrayOf(1, 2)))
    }

    @Test
    fun trackLabelsMatchTheWebPlayer() {
        assertEquals("English · AAC · Stereo", TrackLabels.audio(PlaybackAudioTrack(1, "eng", codec = "aac", channels = 2), 0))
        assertEquals("Japanese · Commentary · AC3 · 5.1", TrackLabels.audio(PlaybackAudioTrack(2, "jpn", "Commentary", "ac3", 6), 1))
        assertEquals("Track 3", TrackLabels.audio(PlaybackAudioTrack(3), 2))
        assertEquals("English · Forced · External", TrackLabels.subtitle(PlaybackSubtitleTrack(1, "en", forced = true, external = true), 0))
        assertEquals("Subtitles 2", TrackLabels.subtitle(PlaybackSubtitleTrack(1, "und"), 1))
        assertEquals(listOf("SDH", "Picture"), TrackLabels.subtitleBadges(PlaybackSubtitleTrack(4, hearingImpaired = true, supUrl = "x")))
        assertEquals(listOf("Drawn by the server"), TrackLabels.subtitleBadges(PlaybackSubtitleTrack(5)))
        assertEquals("4K (2160p)", TrackLabels.qualityLabel(2160))
    }
}
