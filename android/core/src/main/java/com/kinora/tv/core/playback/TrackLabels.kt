package com.kinora.tv.core.playback

import com.kinora.tv.core.model.PlaybackAudioTrack
import com.kinora.tv.core.model.PlaybackSubtitleTrack
import java.util.Locale

/** Track names in the words the web player uses. */
object TrackLabels {
    /** The English name of a language code from the file, such as jpn or en. */
    fun languageName(code: String?): String? {
        if (code.isNullOrBlank() || code == "und") return null
        val lower = code.lowercase()
        val tag = BIBLIOGRAPHIC[lower] ?: THREE_LETTER[lower] ?: lower
        val name = Locale.forLanguageTag(tag).getDisplayLanguage(Locale.ENGLISH)
        return if (name.isNullOrBlank() || name.equals(tag, ignoreCase = true)) code.uppercase() else name
    }

    /** Two letter codes by their three letter terminology codes, such as jpn for ja. */
    private val THREE_LETTER: Map<String, String> by lazy {
        Locale.getISOLanguages().mapNotNull { two ->
            try {
                Locale.forLanguageTag(two).isO3Language to two
            } catch (_: java.util.MissingResourceException) {
                null
            }
        }.toMap()
    }

    /** Three letter bibliographic codes files often carry, which differ from the terminology codes. */
    private val BIBLIOGRAPHIC = mapOf(
        "alb" to "sq", "arm" to "hy", "baq" to "eu", "bur" to "my", "chi" to "zh", "cze" to "cs", "dut" to "nl",
        "fre" to "fr", "geo" to "ka", "ger" to "de", "gre" to "el", "ice" to "is", "mac" to "mk", "mao" to "mi",
        "may" to "ms", "per" to "fa", "rum" to "ro", "slo" to "sk", "tib" to "bo", "wel" to "cy",
    )

    fun channelLabel(channels: Int?): String? = when (channels) {
        null, 0 -> null
        1 -> "Mono"
        2 -> "Stereo"
        6 -> "5.1"
        8 -> "7.1"
        else -> "$channels channels"
    }

    fun audio(track: PlaybackAudioTrack, position: Int): String {
        val language = languageName(track.language)
        val title = track.title?.takeIf { it != language }
        return listOfNotNull(language, title, track.codec?.uppercase(), channelLabel(track.channels))
            .joinToString(" · ")
            .ifEmpty { "Track ${position + 1}" }
    }

    fun subtitle(track: PlaybackSubtitleTrack, position: Int): String {
        val language = languageName(track.language)
        val title = track.title?.takeIf { it != language }
        return listOfNotNull(
            language,
            title,
            if (track.forced) "Forced" else null,
            if (track.external) "External" else null,
        ).joinToString(" · ").ifEmpty { "Subtitles ${position + 1}" }
    }

    /** Short tags shown beside a subtitle in the menu. */
    fun subtitleBadges(track: PlaybackSubtitleTrack): List<String> = buildList {
        if (track.hearingImpaired || HEARING_IMPAIRED.containsMatchIn(track.title.orEmpty())) add("SDH")
        when {
            track.assUrl != null -> add("Styled")
            track.supUrl != null -> add("Picture")
            !track.drawnByPlayer -> add("Drawn by the server")
        }
    }

    private val HEARING_IMPAIRED = Regex("\\b(sdh|cc|hearing impaired)\\b", RegexOption.IGNORE_CASE)

    fun methodLabel(method: String): String = when (method) {
        "direct" -> "Direct play"
        "remux" -> "Remux"
        "audio" -> "Audio conversion"
        "transcode" -> "Conversion"
        else -> method
    }

    fun qualityLabel(height: Int): String = if (height == 2160) "4K (2160p)" else "${height}p"

    /** Height caps offered in the quality menu, highest first. */
    val QUALITY_HEIGHTS = listOf(2160, 1080, 720, 480)
}
