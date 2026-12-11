package com.kinora.tv.player

import android.util.Log
import androidx.annotation.OptIn
import androidx.media3.common.C
import androidx.media3.common.text.Cue
import androidx.media3.common.util.UnstableApi
import androidx.media3.extractor.text.CuesWithTiming
import androidx.media3.extractor.text.SubtitleParser
import androidx.media3.extractor.text.pgs.PgsParser
import androidx.media3.extractor.text.ssa.SsaParser
import androidx.media3.extractor.text.webvtt.WebvttParser
import com.kinora.tv.core.model.PlaybackFont
import com.kinora.tv.core.model.PlaybackSubtitleTrack
import com.kinora.tv.core.playback.CueTimeline
import com.kinora.tv.core.playback.SupFile
import com.kinora.tv.core.playback.TimedCues
import com.kinora.tv.core.playback.resolveServerLink
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.runInterruptible
import kotlinx.coroutines.withContext
import okhttp3.HttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.IOException

/** How the player draws a subtitle track, from the links the session gives it. */
enum class SubtitleKind {
    /** ASS through libass with the file's fonts, Media3's SSA parser when libass fails. */
    STYLED,

    /** PGS pictures from a .sup stream. */
    PICTURE,

    /** WebVTT text. */
    TEXT,
    ;

    companion object {
        /** The kind for a track, null when the server draws it into the video. */
        fun of(track: PlaybackSubtitleTrack): SubtitleKind? = when {
            track.assUrl != null -> STYLED
            track.supUrl != null -> PICTURE
            track.textUrl != null -> TEXT
            else -> null
        }

        fun linkOf(track: PlaybackSubtitleTrack): String? = when (of(track)) {
            STYLED -> track.assUrl
            PICTURE -> track.supUrl
            TEXT -> track.textUrl
            null -> null
        }
    }
}

/**
 * A loaded subtitle track, ready to draw. The player moves its clock by the track's delay, so
 * a delay change never loads the file again.
 */
sealed class LoadedSubtitle {
    abstract val trackIndex: Int

    /** Cues from one of Media3's parsers, drawn by a SubtitleView. */
    class Cues(override val trackIndex: Int, val timeline: CueTimeline<Cue>) : LoadedSubtitle()

    /** An ASS track drawn by libass, with Media3's cues of the same file for when libass fails. */
    class Styled(override val trackIndex: Int, val track: LibassTrack, private val fallbackSource: ByteArray) : LoadedSubtitle() {
        val fallback: CueTimeline<Cue> by lazy { SubtitleParsing.ssa(fallbackSource) }

        override fun release() = track.release()
    }

    /** Frees the native objects behind the track. */
    open fun release() = Unit
}

/** Turns subtitle files into cue timelines with Media3's parsers. */
@OptIn(UnstableApi::class)
object SubtitleParsing {
    fun webvtt(bytes: ByteArray): CueTimeline<Cue> = CueTimeline(timed(WebvttParser(), bytes))

    fun ssa(bytes: ByteArray): CueTimeline<Cue> = CueTimeline(timed(SsaParser(), bytes))

    /** Each PGS display set shows until the next one, which clears or replaces it. */
    fun pgs(bytes: ByteArray): CueTimeline<Cue> {
        val parser = PgsParser()
        val sets = SupFile.parse(bytes).map { set ->
            val cues = mutableListOf<Cue>()
            parser.parse(set.data, 0, set.data.size, SubtitleParser.OutputOptions.allCues()) { cues += it.cues }
            set.timeUs to cues.toList()
        }
        return CueTimeline.sequential(sets)
    }

    private fun timed(parser: SubtitleParser, bytes: ByteArray): List<TimedCues<Cue>> {
        val events = mutableListOf<CuesWithTiming>()
        parser.parse(bytes, 0, bytes.size, SubtitleParser.OutputOptions.allCues()) { events += it }
        return timedEvents(events)
    }

    /** Events with a start and an end. A parser's event without a duration has nothing to show. */
    fun timedEvents(events: List<CuesWithTiming>): List<TimedCues<Cue>> = events.mapNotNull { event ->
        val start = event.startTimeUs.takeIf { it != C.TIME_UNSET } ?: return@mapNotNull null
        val end = event.endTimeUs.takeIf { it != C.TIME_UNSET } ?: return@mapNotNull null
        TimedCues(start, end, event.cues)
    }
}

/**
 * Downloads subtitle files and the fonts ASS tracks use. Fonts are kept by link, since every
 * track of a file shares them.
 */
class SubtitleLoader(private val client: OkHttpClient) {
    private val fonts = mutableMapOf<String, ByteArray>()

    /** Loads the track for drawing. Throws IOException when a file cannot be downloaded. */
    suspend fun load(track: PlaybackSubtitleTrack, server: HttpUrl, sessionFonts: List<PlaybackFont>): LoadedSubtitle? {
        val kind = SubtitleKind.of(track) ?: return null
        val link = resolveServerLink(server, SubtitleKind.linkOf(track)) ?: return null
        val bytes = download(link)
        val fontFiles = if (kind == SubtitleKind.STYLED) fontsFor(server, sessionFonts) else emptyList()
        // A load cancelled while parsing drops the result at the end of withContext, so the
        // libass track it made is freed here rather than left with its native objects and thread.
        var parsed: LoadedSubtitle? = null
        return try {
            withContext(Dispatchers.Default) { parse(track.index, kind, bytes, fontFiles).also { parsed = it } }
        } catch (error: CancellationException) {
            parsed?.release()
            throw error
        }
    }

    /**
     * Loads the WebVTT version of a text track for the second subtitle along the top. Null when
     * the track has no text version or cannot be parsed. Throws IOException when it cannot be downloaded.
     */
    suspend fun loadText(track: PlaybackSubtitleTrack, server: HttpUrl): LoadedSubtitle.Cues? {
        val link = resolveServerLink(server, track.textUrl) ?: return null
        val bytes = download(link)
        return withContext(Dispatchers.Default) {
            try {
                LoadedSubtitle.Cues(track.index, SubtitleParsing.webvtt(bytes))
            } catch (error: RuntimeException) {
                Log.w(TAG, "Subtitle track ${track.index} could not be parsed", error)
                null
            }
        }
    }

    private suspend fun fontsFor(server: HttpUrl, sessionFonts: List<PlaybackFont>): List<Pair<String, ByteArray>> =
        sessionFonts.mapNotNull { font ->
            val url = resolveServerLink(server, font.url) ?: return@mapNotNull null
            val data = fonts[font.url] ?: try {
                download(url).also { fonts[font.url] = it }
            } catch (_: IOException) {
                // A missing font falls back to the closest one libass finds, the rest of the track still draws.
                null
            }
            data?.let { (font.name ?: url.pathSegments.last()) to it }
        }

    /** Parses the file. A file Media3 cannot read gives null, so the player shows no subtitle. */
    private fun parse(index: Int, kind: SubtitleKind, bytes: ByteArray, fontFiles: List<Pair<String, ByteArray>>): LoadedSubtitle? = try {
        when (kind) {
            SubtitleKind.TEXT -> LoadedSubtitle.Cues(index, SubtitleParsing.webvtt(bytes))

            SubtitleKind.PICTURE -> LoadedSubtitle.Cues(index, SubtitleParsing.pgs(bytes))

            SubtitleKind.STYLED -> {
                val native = LibassTrack.open(bytes, fontFiles)
                if (native != null) {
                    LoadedSubtitle.Styled(index, native, bytes)
                } else {
                    LoadedSubtitle.Cues(index, SubtitleParsing.ssa(bytes))
                }
            }
        }
    } catch (error: RuntimeException) {
        Log.w(TAG, "Subtitle track $index could not be parsed", error)
        null
    }

    private suspend fun download(url: HttpUrl): ByteArray = runInterruptible(Dispatchers.IO) {
        client.newCall(Request.Builder().url(url).get().build()).execute().use { response ->
            if (!response.isSuccessful) throw IOException("HTTP ${response.code} for a subtitle file")
            response.body.bytes()
        }
    }

    private companion object {
        const val TAG = "KinoraSubtitles"
    }
}
