package com.kinora.tv.ui.detail

import com.kinora.tv.core.model.CatchupPlan
import com.kinora.tv.core.model.MediaInfoAudioTrack
import com.kinora.tv.core.model.MediaInfoFile
import com.kinora.tv.core.model.MediaInfoSubtitleTrack
import com.kinora.tv.core.model.MediaTypes
import com.kinora.tv.core.model.PlaylistList
import com.kinora.tv.core.model.PlaylistSummary
import com.kinora.tv.core.model.SeriesMark
import com.kinora.tv.core.model.ShowPreferences
import com.kinora.tv.core.model.ShowSubtitleChoice
import com.kinora.tv.core.model.WatchDetail
import com.kinora.tv.core.model.WatchEpisode
import com.kinora.tv.core.model.WatchExtra
import com.kinora.tv.core.model.WatchSeason
import com.kinora.tv.core.playback.TrackLabels
import com.kinora.tv.ui.components.WatchDates
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import java.util.Date

/** What a More menu entry does when selected. */
enum class MenuAction { Collections, Tracks, MediaInfo, Markers, Delete, Watched, MarkWatched, MarkUnwatched, PlayFromStart, Version, Extra, Playlist }

/** One entry of a More menu. extra is set for an entry that plays an episode's extra, and mark for one that marks many episodes. */
data class MenuEntry(
    val key: String,
    val label: String,
    val action: MenuAction,
    val danger: Boolean = false,
    val extra: WatchExtra? = null,
    val mark: SeriesMark? = null,
)

/** The menu a More button opened, the title's own, the album listening panel's, the season's shown or one episode's. */
sealed interface MenuTarget {
    data object Title : MenuTarget

    data object Listening : MenuTarget

    data object Season : MenuTarget

    data class Episode(val episode: WatchEpisode) : MenuTarget
}

/** A part of the info line under the title. boxed parts, the certification and badges, draw in an outlined box. */
data class InfoPart(val text: String, val boxed: Boolean = false, val star: Boolean = false)

/** One choice of a dropdown in the audio and subtitles dialog. */
data class TrackOption(val value: String, val label: String)

/** The entries and logic of the detail page's menus, dialogs and info line, the same as the web detail page. */
object DetailActions {
    /** Keywords shown before the chip that shows the rest. */
    const val KEYWORDS_SHOWN = 8

    const val PROFILE_CHOICE = "profile"
    const val SUBTITLES_OFF = "off"

    /** "1h 52m", "2h" or "48m" from minutes, null for none. */
    fun formatRuntime(minutes: Int?): String? {
        if (minutes == null || minutes <= 0) return null
        val hours = minutes / 60
        val rest = minutes % 60
        return when {
            hours == 0 -> "${rest}m"
            rest == 0 -> "${hours}h"
            else -> "${hours}h ${rest}m"
        }
    }

    /** Where Play on a movie continues, or null when it starts from the beginning. */
    fun resumeAt(detail: WatchDetail): Double? = detail.progress?.takeIf { it.resumable }?.position

    /** Seconds left to play from where the profile would start, for the Ends at time. */
    fun remainingSeconds(detail: WatchDetail): Double? {
        val total = detail.duration ?: detail.runtime?.takeIf { it > 0 }?.let { it * 60.0 } ?: return null
        if (total <= 0) return null
        val from = if (detail.mediaType == MediaTypes.MOVIE) {
            resumeAt(detail) ?: 0.0
        } else {
            detail.next?.resumePosition ?: 0.0
        }
        return (total - from).coerceAtLeast(0.0)
    }

    /** Ends at 9:41 PM, from the wall clock, or null when the title cannot play or a series has nothing next. */
    fun endsAt(detail: WatchDetail, nowMillis: Long): String? {
        val left = remainingSeconds(detail) ?: return null
        if (!detail.playable) return null
        if (detail.mediaType != MediaTypes.MOVIE && detail.next == null && detail.again == null) return null
        return "Ends at " + WatchDates.formatInstant(Date(nowMillis + (left * 1000).toLong()), "h:mm a")
    }

    /** Year, certification, runtime, rating and badges in the web order. Ends at follows them on screen. */
    fun infoParts(detail: WatchDetail): List<InfoPart> = buildList {
        detail.year?.let { add(InfoPart(it.toString())) }
        detail.certification?.let { add(InfoPart(it, boxed = true)) }
        formatRuntime(detail.runtime)?.let { add(InfoPart(it)) }
        detail.rating?.takeIf { it > 0 }?.let { add(InfoPart("%.1f".format(it), star = true)) }
        detail.badges.forEach { add(InfoPart(it, boxed = true)) }
    }

    /** The episode a series menu acts on, the next one to play, else the first with a file. */
    fun menuEpisode(detail: WatchDetail): WatchEpisode? {
        val episodes = detail.seasons.flatMap { it.episodes }
        val next = detail.next
        return episodes.firstOrNull { next != null && it.id == next.id && it.mediaType == next.mediaType }
            ?: episodes.firstOrNull { it.playable }
    }

    /** The file the title's Media info and track choices read, a movie or the menu's episode. */
    fun fileTarget(detail: WatchDetail): Pair<String, Long>? = if (detail.mediaType == MediaTypes.MOVIE) {
        if (detail.playable) MediaTypes.MOVIE to detail.id else null
    } else {
        menuEpisode(detail)?.let { it.mediaType to it.id }
    }

    /** The title Media info shows, with the episode's code for a series. */
    fun fileTitle(detail: WatchDetail): String {
        if (detail.mediaType == MediaTypes.MOVIE) return detail.title
        val episode = menuEpisode(detail) ?: return detail.title
        return "${detail.title}, ${episodeLabel(episode)}"
    }

    fun episodeLabel(episode: WatchEpisode): String = "S${episode.seasonNumber}E${episode.episodeNumber ?: 0} ${episode.title}"

    /**
     * The title's More menu, in the web order: Add to collection, Audio and subtitles, Media info,
     * marking every episode of a series, Find intro and credits and Delete. Download to device is left out on the TV, which keeps no
     * downloads of its own. An album has the music menu instead.
     */
    fun titleEntries(detail: WatchDetail): List<MenuEntry> {
        if (detail.mediaType == MediaTypes.ALBUM) return albumEntries(detail)
        val actions = detail.actions
        val episode = if (detail.mediaType == MediaTypes.MOVIE) null else menuEpisode(detail)
        return buildList {
            if (actions.canEditCollections) add(MenuEntry("collections", "Add to collection", MenuAction.Collections))
            if (fileTarget(detail) != null) {
                add(MenuEntry("tracks", "Audio and subtitles", MenuAction.Tracks))
                add(MenuEntry("info", "Media info", MenuAction.MediaInfo))
            }
            if (detail.mediaType != MediaTypes.MOVIE) {
                val all = detail.seasons.flatMap { it.episodes }
                addAll(markEntries(detail, all, "Mark all as watched", "Mark all as unwatched") { it })
            }
            if (actions.canAnalyze && (detail.playable || episode != null)) {
                add(MenuEntry("markers", "Find intro and credits", MenuAction.Markers))
            }
            if (actions.canDelete) add(MenuEntry("delete", "Delete", MenuAction.Delete, danger = true))
        }
    }

    /** The More menu beside the season dropdown. */
    fun seasonEntries(detail: WatchDetail, season: WatchSeason): List<MenuEntry> =
        markEntries(detail, season.episodes, "Mark season as watched", "Mark season as unwatched") {
            it.copy(seasonNumber = season.seasonNumber)
        }

    /**
     * The entries that mark episodes watched and unwatched, without the one that would change
     * nothing. Episodes still to air do not count. scope narrows the mark to a season or an episode.
     */
    private fun markEntries(
        detail: WatchDetail,
        episodes: List<WatchEpisode>,
        watchedLabel: String,
        unwatchedLabel: String,
        scope: (SeriesMark) -> SeriesMark,
    ): List<MenuEntry> {
        val today = WatchDates.today()
        val out = episodes.filter { episode -> episode.playable || WatchDates.day(episode.airDate)?.let { it <= today } == true }
        val seen = out.count { it.progress?.watched == true }
        return buildList {
            if (seen < out.size) {
                add(
                    MenuEntry(
                        "markWatched",
                        watchedLabel,
                        MenuAction.MarkWatched,
                        mark = scope(SeriesMark(detail.mediaType, detail.id, watched = true)),
                    ),
                )
            }
            if (seen > 0) {
                add(
                    MenuEntry(
                        "markUnwatched",
                        unwatchedLabel,
                        MenuAction.MarkUnwatched,
                        mark = scope(SeriesMark(detail.mediaType, detail.id, watched = false)),
                    ),
                )
            }
        }
    }

    /** The episodes from the first one to this one, among the regular episodes or the specials. */
    private fun episodesUpTo(detail: WatchDetail, episode: WatchEpisode): List<WatchEpisode> {
        val number = episode.episodeNumber ?: 0
        return detail.seasons.flatMap { it.episodes }.filter { other ->
            (other.seasonNumber == 0) == (episode.seasonNumber == 0) &&
                (
                    other.seasonNumber < episode.seasonNumber ||
                        (other.seasonNumber == episode.seasonNumber && (other.episodeNumber ?: 0) <= number)
                    )
        }
    }

    /**
     * One episode's More menu. It holds watched, everything up to here, Play from start, Media info,
     * Choose version for an episode with several files, the episode's extras named with their
     * group, then Find intro and credits.
     */
    fun episodeEntries(detail: WatchDetail, episode: WatchEpisode): List<MenuEntry> = buildList {
        val watched = episode.progress?.watched == true
        add(MenuEntry("watched", if (watched) "Mark as unwatched" else "Mark as watched", MenuAction.Watched))
        // The first episode has nothing before it, so the entry above covers it.
        val upToHere = episodesUpTo(detail, episode)
        if (upToHere.size > 1) {
            addAll(markEntries(detail, upToHere, "Mark watched up to here", "Mark unwatched up to here") { it.copy(upToEpisodeId = episode.id) })
        }
        if (episode.playable) {
            add(MenuEntry("restart", "Play from start", MenuAction.PlayFromStart))
            add(MenuEntry("info", "Media info", MenuAction.MediaInfo))
        }
        if (episode.playable && episode.versions.size > 1) add(MenuEntry("version", "Choose version", MenuAction.Version))
        episode.extras.forEach { extra ->
            val label = extra.group?.takeIf { it.isNotEmpty() }?.let { "$it, ${extra.title}" } ?: extra.title
            add(MenuEntry("extra:${extra.id}", label, MenuAction.Extra, extra = extra))
        }
        if (episode.playable && detail.actions.canAnalyze) add(MenuEntry("markers", "Find intro and credits", MenuAction.Markers))
    }

    /**
     * The music menu of an album, Add to playlist when one of its songs can play. The web adds
     * Go to artist only where the page knows the artist's id, which the album page does not pass.
     */
    fun albumEntries(detail: WatchDetail): List<MenuEntry> =
        if (detail.tracks.any { it.playable }) listOf(MenuEntry("playlist", "Add to playlist", MenuAction.Playlist)) else emptyList()

    /** The playlists songs can be added to. Smart playlists fill themselves. */
    fun editablePlaylists(list: PlaylistList): List<PlaylistSummary> = (list.own + list.shared).filter { it.canEdit && it.kind == "manual" }

    /** Added 2 songs to Road trip. 1 song was already there. */
    fun playlistResult(name: String, added: Int, skipped: Int): String = buildString {
        append(if (added == 1) "Added 1 song to $name." else "Added $added songs to $name.")
        if (skipped > 0) append(if (skipped == 1) " 1 song was already there." else " $skipped songs were already there.")
    }

    /** 1 song or 12 songs, the size of a playlist in the dialog. */
    fun songCount(count: Int): String = if (count == 1) "1 song" else "$count songs"

    /** Delete movie, Delete show or Delete anime. */
    fun deleteTitle(detail: WatchDetail): String = "Delete " + when (detail.mediaType) {
        MediaTypes.MOVIE -> "movie"
        MediaTypes.ANIME -> "anime"
        else -> "show"
    }

    // Audio and subtitles

    private fun trackLanguage(language: String?): String = TrackLabels.languageName(language) ?: language ?: "Unknown language"

    private fun subtitleKey(language: String?, forced: Boolean, hearingImpaired: Boolean): String =
        "${TrackLabels.languageName(language) ?: language.orEmpty()}|${if (forced) 1 else 0}|${if (hearingImpaired) 1 else 0}"

    /** The stored audio choice as the dialog's value, the language name or the profile default. */
    fun storedAudio(preferences: ShowPreferences?): String =
        preferences?.audioLanguage?.let { TrackLabels.languageName(it) ?: it } ?: PROFILE_CHOICE

    fun storedSubtitle(preferences: ShowPreferences?): String {
        val subtitle = preferences?.subtitle ?: return PROFILE_CHOICE
        if (!subtitle.enabled) return SUBTITLES_OFF
        return subtitleKey(subtitle.language, subtitle.forced, subtitle.hearingImpaired)
    }

    /** The audio languages of the file, one per language, after Profile default. A stored language the file lacks still shows. */
    fun audioOptions(file: MediaInfoFile?, current: String): List<TrackOption> {
        val names = file?.audioTracks.orEmpty().map { trackLanguage(it.language) }.distinct()
        val options = listOf(TrackOption(PROFILE_CHOICE, "Profile default")) + names.map { TrackOption(it, it) }
        return if (options.any { it.value == current }) options else options + TrackOption(current, current)
    }

    fun subtitleOptions(file: MediaInfoFile?, current: String, stored: ShowPreferences?): List<TrackOption> {
        val tracks = file?.subtitleTracks.orEmpty().distinctBy { subtitleKey(it.language, it.forced, it.hearingImpaired) }
        val options = listOf(TrackOption(PROFILE_CHOICE, "Profile default"), TrackOption(SUBTITLES_OFF, "Off")) +
            tracks.map { TrackOption(subtitleKey(it.language, it.forced, it.hearingImpaired), subtitleLabel(it)) }
        if (options.any { it.value == current }) return options
        val label = stored?.subtitle?.let { trackLanguage(it.language) } ?: "Stored"
        return options + TrackOption(current, label)
    }

    private fun subtitleLabel(track: MediaInfoSubtitleTrack): String = listOfNotNull(
        trackLanguage(track.language),
        "forced".takeIf { track.forced },
        "SDH".takeIf { track.hearingImpaired },
    ).joinToString(", ")

    /** The body of the save, the language code of the picked audio and the picked subtitle, null for the profile default. */
    fun trackUpdate(file: MediaInfoFile?, audio: String, subtitle: String, stored: ShowPreferences?): JsonObject {
        val audioCode: JsonElement = if (audio == PROFILE_CHOICE) {
            JsonNull
        } else {
            val track = file?.audioTracks?.firstOrNull { trackLanguage(it.language) == audio }
            JsonPrimitive(track?.language ?: stored?.audioLanguage?.takeIf { storedAudio(stored) == audio } ?: audio)
        }
        val subtitleChoice: JsonElement = when (subtitle) {
            PROFILE_CHOICE -> JsonNull
            SUBTITLES_OFF -> subtitleJson(ShowSubtitleChoice(enabled = false))
            else -> {
                val track = file?.subtitleTracks?.firstOrNull { subtitleKey(it.language, it.forced, it.hearingImpaired) == subtitle }
                when {
                    track != null -> subtitleJson(ShowSubtitleChoice(true, track.language, track.forced, track.hearingImpaired))
                    stored?.subtitle != null -> subtitleJson(stored.subtitle!!)
                    else -> JsonNull
                }
            }
        }
        return JsonObject(mapOf("audioLanguage" to audioCode, "subtitle" to subtitleChoice))
    }

    private fun subtitleJson(choice: ShowSubtitleChoice): JsonObject = if (!choice.enabled) {
        JsonObject(mapOf("enabled" to JsonPrimitive(false)))
    } else {
        JsonObject(
            mapOf(
                "enabled" to JsonPrimitive(true),
                "language" to (choice.language?.let(::JsonPrimitive) ?: JsonNull),
                "forced" to JsonPrimitive(choice.forced),
                "hearingImpaired" to JsonPrimitive(choice.hearingImpaired),
            ),
        )
    }

    /** Remembered audio and subtitles of a show, such as Audio Japanese, Subtitles English (SDH). */
    fun rememberedTracks(preferences: ShowPreferences): List<String> = listOfNotNull(
        preferences.audioLanguage?.let { "Audio ${TrackLabels.languageName(it) ?: it}" },
        preferences.subtitle?.let { subtitle ->
            if (!subtitle.enabled) {
                "Subtitles off"
            } else {
                val flags = listOfNotNull("forced".takeIf { subtitle.forced }, "SDH".takeIf { subtitle.hearingImpaired })
                val language = TrackLabels.languageName(subtitle.language) ?: subtitle.language ?: "Unknown"
                "Subtitles $language" + if (flags.isEmpty()) "" else " (${flags.joinToString(", ")})"
            }
        },
    )

    // Media info

    fun formatBitrate(bitsPerSecond: Long?): String? {
        if (bitsPerSecond == null || bitsPerSecond <= 0) return null
        return if (bitsPerSecond >= 1_000_000) "%.1f Mbps".format(bitsPerSecond / 1_000_000.0) else "${bitsPerSecond / 1000} kbps"
    }

    fun formatBytes(bytes: Long?): String? {
        if (bytes == null || bytes <= 0) return null
        val units = listOf("B", "KB", "MB", "GB", "TB")
        var value = bytes.toDouble()
        var unit = 0
        while (value >= 1024 && unit < units.lastIndex) {
            value /= 1024
            unit++
        }
        return if (unit == 0) "$bytes B" else "%.1f %s".format(value, units[unit])
    }

    /** The rows of one file in the web order, the empty ones left out. */
    fun infoRows(file: MediaInfoFile): List<Pair<String, String>> {
        val video = file.video
        val resolution = when {
            video?.width != null && video.height != null ->
                "${video.width} x ${video.height}" + (video.resolution?.let { " ($it)" } ?: "")
            else -> video?.resolution
        }
        val hdr = video?.let { picture ->
            picture.hdr?.let { "$it" + (picture.dolbyVisionProfile?.let { profile -> ", profile $profile" } ?: "") } ?: "SDR"
        }
        val frameRate = video?.frameRate?.let { rate -> (if (rate % 1.0 == 0.0) rate.toLong().toString() else rate.toString()) + " fps" }
        return listOf(
            "Path" to file.path,
            "Container" to file.container,
            "Size" to formatBytes(file.size),
            "Length" to file.duration?.takeIf { it > 0 }?.let { DetailViewModel.formatClock(it) },
            "Bitrate" to formatBitrate(file.bitrate),
            "Video codec" to video?.let { listOfNotNull(it.codec, it.profile).joinToString(" ").ifEmpty { null } },
            "Resolution" to resolution,
            "HDR format" to hdr,
            "Bit depth" to video?.bitDepth?.let { "$it bit" },
            "Frame rate" to frameRate,
        ).mapNotNull { (key, value) -> value?.let { key to it } }
    }

    fun audioLine(track: MediaInfoAudioTrack): String {
        val language = trackLanguage(track.language)
        return listOfNotNull(
            language,
            track.title?.takeIf { it != language },
            listOfNotNull(track.codec, track.channelLayout).joinToString(" ").ifEmpty { null },
            track.profile,
            formatBitrate(track.bitrate),
            "default".takeIf { track.default },
        ).joinToString(", ")
    }

    fun subtitleLine(track: MediaInfoSubtitleTrack): String {
        val language = trackLanguage(track.language)
        return listOfNotNull(
            language,
            track.title?.takeIf { it != language },
            track.codec,
            "forced".takeIf { track.forced },
            "SDH".takeIf { track.hearingImpaired },
            "separate file".takeIf { track.external },
            "default".takeIf { track.default },
        ).joinToString(", ")
    }

    /** Main version, Version 2 and so on when a title has several files, else nothing. */
    fun versionLabel(index: Int, count: Int): String? = when {
        count < 2 -> null
        index == 0 -> "Main version"
        else -> "Version ${index + 1}"
    }

    // Catch-up plan

    /** Whether the planner shows. Without a plan it shows only when a new season is on the calendar and episodes are left. */
    fun showsPlanner(plan: CatchupPlan?): Boolean = plan != null && (plan.planned || (plan.premiere != null && !plan.done))

    fun planSummary(plan: CatchupPlan): String {
        if (plan.done) return "All caught up."
        val episodes = if (plan.episodesLeft == 1) "1 episode" else "${plan.episodesLeft} episodes"
        val days = plan.daysLeft
        if (days == null || days <= 0) return "$episodes left to watch."
        val perDay = if (plan.perDay == 1) "1 episode a day" else "${plan.perDay} episodes a day"
        return "$episodes left, about $perDay."
    }

    /** A YYYY-MM-DD day as Tuesday, March 4. */
    fun planDate(day: String?): String = WatchDates.day(day)?.let { WatchDates.formatDay(it, "EEEE, MMMM d") }.orEmpty()

    /**
     * The days a plan may finish by, as YYYY-MM-DD in date order, the stored day and the premiere
     * among whole weeks from today. The remote picks one from a list instead of typing a date.
     */
    fun planDays(plan: CatchupPlan, today: Long): List<String> {
        val weeks = PLAN_WEEKS.map { WatchDates.formatDay(today + it * DAYS_A_WEEK, "yyyy-MM-dd") }
        return (listOfNotNull(plan.targetDate?.take(DAY_LENGTH), plan.premiere?.date?.take(DAY_LENGTH)) + weeks).distinct().sorted()
    }

    private val PLAN_WEEKS = listOf(1, 2, 3, 4, 6, 8, 12)
    private const val DAYS_A_WEEK = 7
    private const val DAY_LENGTH = 10
}
