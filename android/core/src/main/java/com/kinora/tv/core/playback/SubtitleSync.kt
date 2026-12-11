package com.kinora.tv.core.playback

import com.kinora.tv.core.model.PlaybackSubtitleTrack
import com.kinora.tv.core.model.SubtitleSyncAnswer

/** Where an alignment of a subtitle to the audio stands. */
enum class SyncState { RUNNING, DONE, FAILED }

/**
 * A subtitle alignment as the player follows it, the same reading as the web player's
 * normalizeSyncJob. progress runs from 0 to 1 and is null while the server reports none.
 */
data class SubtitleSyncJob(
    val taskId: String,
    val state: SyncState,
    val progress: Double?,
    val track: PlaybackSubtitleTrack?,
    val error: String?,
) {
    companion object {
        private val DONE_STATES = setOf("done", "success", "succeeded", "completed", "complete")
        private val FAILED_STATES = setOf("failed", "failure", "error", "revoked")

        /** Reads a start or status answer. taskId is used when the answer names none, as status answers do. */
        fun of(answer: SubtitleSyncAnswer, taskId: String): SubtitleSyncJob {
            val status = answer.status.orEmpty().lowercase()
            val state = when (status) {
                in DONE_STATES -> SyncState.DONE
                in FAILED_STATES -> SyncState.FAILED
                else -> SyncState.RUNNING
            }
            val raw = answer.progress
            val progress = when {
                state == SyncState.DONE -> 1.0
                raw == null || !raw.isFinite() -> null
                raw > 1 -> (raw / PERCENT).coerceIn(0.0, 1.0)
                else -> raw.coerceIn(0.0, 1.0)
            }
            return SubtitleSyncJob(
                taskId = answer.taskId?.takeIf { it.isNotEmpty() } ?: taskId,
                state = state,
                progress = progress,
                track = answer.track,
                error = answer.error?.takeIf { it.isNotEmpty() } ?: answer.detail?.takeIf { it.isNotEmpty() },
            )
        }

        private const val PERCENT = 100.0
    }
}
