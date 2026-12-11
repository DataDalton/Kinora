package com.kinora.tv.core.playback

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.Serializable
import java.io.IOException

/** One playback problem the file of a session may cause, the body of POST /library-tie-ins/health/reports. */
@Serializable
data class HealthReport(
    val playSessionId: String,
    val kind: String,
    val client: String = "tv",
    val position: Double? = null,
    val detail: String? = null,
)

/**
 * Reports the problems a session's file may cause, the same kinds the web player reports, so
 * a release that fails for several viewers gets flagged for its replacement. Each kind is
 * sent once per session. A stall is buffering that lasts [stallMillis] while the player should
 * play, leaving out the buffering a seek causes. A report that cannot be sent is dropped.
 */
class FileHealthReporter(
    private val playSessionId: String,
    private val scope: CoroutineScope,
    private val send: suspend (HealthReport) -> Unit,
    private val stallMillis: Long = STALL_REPORT_MILLIS,
) {
    private val reported = mutableSetOf<String>()
    private var stallJob: Job? = null
    private var seeking = false
    private var stopped = false

    fun onProblem(kind: String, position: Double, detail: String?) {
        if (stopped || !reported.add(kind)) return
        val report = HealthReport(playSessionId, kind, position = position.coerceAtLeast(0.0), detail = detail?.take(DETAIL_MAX_CHARS))
        scope.launch {
            try {
                send(report)
            } catch (_: IOException) {
                // A lost report only delays a flag.
            }
        }
    }

    /** The player waits for data while it should play. position reads the position when the stall is reported. */
    fun onBuffering(position: () -> Double) {
        if (stopped || seeking || stallJob != null || STALL in reported) return
        stallJob = scope.launch {
            delay(stallMillis)
            stallJob = null
            onProblem(STALL, position(), "waited for data")
        }
    }

    /** The player plays, paused or ended, so a pending stall is not one. */
    fun onSettled() {
        seeking = false
        cancelStall()
    }

    fun onSeeked() {
        seeking = true
        cancelStall()
    }

    fun stop() {
        stopped = true
        cancelStall()
    }

    private fun cancelStall() {
        stallJob?.cancel()
        stallJob = null
    }

    companion object {
        const val DECODE = "decode"
        const val SEGMENT = "segment"
        const val STALL = "stall"
        const val STALL_REPORT_MILLIS = 20_000L
        const val DETAIL_MAX_CHARS = 200
    }
}
