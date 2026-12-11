package com.kinora.tv.core.playback

import com.kinora.tv.core.model.ProgressReport
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.io.IOException

/** The position and pause state of the player a reporter reads, in seconds. */
interface ReportedMedia {
    fun position(): Double

    fun paused(): Boolean
}

/**
 * Reports a session's position the way the web player does. Every intervalMillis while
 * playing, every pausedIntervalMillis while paused, and at once on pause, seek, end and when
 * the app leaves the screen. When a report answers with stop, or an administrator stops the
 * session, reporting ends and onStopped gets the reason. [stop] ends the session on the server
 * with the last position, unless the server ended it already.
 */
class ProgressReporter(
    private val api: PlaybackApi,
    private val playSessionId: String,
    private val media: ReportedMedia,
    private val scope: CoroutineScope,
    private val onStopped: (String) -> Unit,
    private val now: () -> Long = System::currentTimeMillis,
    private val intervalMillis: Long = PROGRESS_INTERVAL_MILLIS,
    private val pausedIntervalMillis: Long = PAUSED_REPORT_INTERVAL_MILLIS,
) {
    @Volatile
    private var stopped = false

    @Volatile
    private var lastReportAt = 0L
    private var timer: Job? = null

    val isStopped: Boolean get() = stopped

    fun start() {
        if (timer != null || stopped) return
        timer = scope.launch {
            while (isActive) {
                delay(intervalMillis)
                if (media.paused() && now() - lastReportAt < pausedIntervalMillis) continue
                report()
            }
        }
    }

    /** Sends the current position now. */
    fun report(paused: Boolean = media.paused(), ended: Boolean = false) {
        if (stopped) return
        lastReportAt = now()
        val body = ProgressReport(media.position().coerceAtLeast(0.0), paused, ended)
        scope.launch {
            val answer = try {
                api.reportProgress(playSessionId, body)
            } catch (_: IOException) {
                null
            }
            if (answer?.stop == true) endedByServer(answer.reason ?: LIMIT_MESSAGE)
        }
    }

    fun onPaused(ended: Boolean) {
        if (!ended) report(paused = true)
    }

    fun onSeeked() = report()

    fun onEnded() = report(paused = true, ended = true)

    /** The app left the screen. The position is saved in case the process is closed. */
    fun onHidden() = report()

    /** An administrator ended the session. The server already ended it, so no stop call follows. */
    fun endedByServer(reason: String) {
        if (stopped) return
        stopped = true
        timer?.cancel()
        onStopped(reason)
    }

    /** Ends the session on the server with the last position. */
    fun stop() {
        timer?.cancel()
        timer = null
        if (stopped) return
        stopped = true
        val position = media.position().coerceAtLeast(0.0)
        scope.launch {
            try {
                api.stopSession(playSessionId, position)
            } catch (_: IOException) {
                // The server ends sessions without reports on its own.
            }
        }
    }

    companion object {
        const val PROGRESS_INTERVAL_MILLIS = 10_000L
        const val PAUSED_REPORT_INTERVAL_MILLIS = 60_000L
        const val LIMIT_MESSAGE = "Playback stopped because this profile reached its watch time limit."
    }
}
