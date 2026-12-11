package com.kinora.tv.player

import androidx.media3.common.PlaybackException
import androidx.media3.datasource.HttpDataSource
import com.kinora.tv.core.playback.FileHealthReporter

/** How the file health reports name player errors the file may cause. */
object FileHealthKinds {
    /**
     * The report kind of a player error, or null for errors the file does not cause, such as
     * network trouble, an ended session or a codec this TV lacks. A broken container and a
     * stream segment the server failed to make count as segment problems.
     */
    fun of(errorCode: Int, httpStatus: Int?): String? = when {
        errorCode == PlaybackException.ERROR_CODE_DECODING_FAILED -> FileHealthReporter.DECODE
        errorCode == PlaybackException.ERROR_CODE_PARSING_CONTAINER_MALFORMED -> FileHealthReporter.SEGMENT
        errorCode == PlaybackException.ERROR_CODE_IO_BAD_HTTP_STATUS && (httpStatus ?: 0) >= SERVER_ERROR -> FileHealthReporter.SEGMENT
        else -> null
    }

    fun of(error: PlaybackException): String? =
        of(error.errorCode, (error.cause as? HttpDataSource.InvalidResponseCodeException)?.responseCode)

    private const val SERVER_ERROR = 500
}
