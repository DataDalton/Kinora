package com.kinora.tv.core.playback

import com.kinora.tv.core.api.ApiException
import com.kinora.tv.core.model.PlaybackSession
import com.kinora.tv.core.model.PlaybackSubtitleTrack

/**
 * The subtitle the viewer picked while playing, or off, kept so every new stream of the item
 * shows the same one. Track indexes belong to one file, so another version or part of the item
 * finds the track by its language and kind. The web player follows the same rules.
 */
sealed interface SubtitlePick {
    data object Off : SubtitlePick

    data class Track(val fileId: Long?, val track: PlaybackSubtitleTrack) : SubtitlePick

    companion object {
        fun of(session: PlaybackSession, track: PlaybackSubtitleTrack?): SubtitlePick = if (track == null) Off else Track(session.fileId, track)
    }
}

/** A session opened with the viewer's pick. pick names the track of the file that opened, and drawnIndex the track the player draws. */
data class OpenedSession(val session: PlaybackSession, val pick: SubtitlePick?, val drawnIndex: Int?)

object SubtitlePicks {
    private const val BAD_REQUEST = 400

    /** The choice a request for the given file sends. Without a known track index the server picks the subtitle. */
    fun request(choice: StreamChoice, pick: SubtitlePick?, fileId: Long?): StreamChoice = when {
        pick is SubtitlePick.Off -> choice.copy(subtitleIndex = null, subtitleChosen = true)

        pick is SubtitlePick.Track && fileId != null && pick.fileId == fileId ->
            choice.copy(subtitleIndex = pick.track.index, subtitleChosen = true)

        else -> choice.copy(subtitleIndex = null, subtitleChosen = false)
    }

    /** The track of a new session that stands for the pick, or null when it has none like it. */
    fun match(pick: SubtitlePick, session: PlaybackSession): PlaybackSubtitleTrack? {
        if (pick !is SubtitlePick.Track) return null
        val wanted = pick.track
        if (pick.fileId == session.fileId) {
            val same = session.subtitleTracks.firstOrNull {
                if (wanted.trackKey != null) it.trackKey == wanted.trackKey else it.index == wanted.index
            }
            if (same != null) return same
        }
        return session.subtitleTracks.filter { it.language == wanted.language }.maxByOrNull { track ->
            (if (track.forced == wanted.forced) 4 else 0) +
                (if (track.hearingImpaired == wanted.hearingImpaired) 2 else 0) +
                (if (track.title == wanted.title) 1 else 0)
        }
    }

    /** The session's selected subtitle when the player draws it, null when the picture carries it or none is selected. */
    fun drawnIndex(session: PlaybackSession): Int? = selected(session)?.takeIf { it.drawnByPlayer }?.index

    private fun selected(session: PlaybackSession): PlaybackSubtitleTrack? =
        session.subtitleTracks.firstOrNull { it.index == session.selectedSubtitleIndex }

    /**
     * Opens a session that shows the viewer's pick. open asks the server for a session with the
     * given choices, and discard ends one that needs another track in its picture. fileId is
     * the file the session is expected to play, when known.
     */
    suspend fun open(
        choice: StreamChoice,
        pick: SubtitlePick?,
        fileId: Long?,
        discard: (PlaybackSession) -> Unit,
        open: suspend (StreamChoice) -> PlaybackSession,
    ): OpenedSession {
        val requested = request(choice, pick, fileId)
        val session = try {
            open(requested)
        } catch (error: ApiException) {
            // The server picked another version, or the track's file is gone.
            if (requested.subtitleIndex == null || error.status != BAD_REQUEST) throw error
            open(request(choice, null, null))
        }
        val wanted = pick?.let { match(it, session) } ?: return OpenedSession(session, pick, drawnIndex(session))
        val current = SubtitlePick.of(session, wanted)
        if (wanted.index == session.selectedSubtitleIndex) return OpenedSession(session, current, drawnIndex(session))
        if (wanted.drawnByPlayer && selected(session)?.drawnByPlayer != false) return OpenedSession(session, current, wanted.index)
        discard(session)
        val again = open(choice.copy(subtitleIndex = wanted.index, subtitleChosen = true))
        return OpenedSession(again, current, drawnIndex(again))
    }
}
