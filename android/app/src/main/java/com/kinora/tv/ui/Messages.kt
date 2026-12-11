package com.kinora.tv.ui

import com.kinora.tv.core.api.ApiException
import com.kinora.tv.core.api.NoServerException
import com.kinora.tv.core.api.UnexpectedResponseException
import java.io.IOException

/** Plain text for a failed call, using the server's own message when it sent one. */
fun describeError(error: Throwable, fallback: String = "Something went wrong. Try again."): String = when (error) {
    is ApiException -> when {
        error.isRateLimited -> tooManyTries(error.retryAfterSeconds)
        error.status == 401 -> "This TV is signed out. Sign in again."
        error.status >= 500 -> "The server ran into a problem. Try again in a moment."
        else -> error.detail ?: fallback
    }

    is NoServerException -> "No server is set up yet."

    is UnexpectedResponseException -> "The server sent an answer this app does not understand. Update Kinora on the server or the TV."

    is IOException -> "The server could not be reached."

    else -> fallback
}

/** Plain text for a refused PIN or profile choice, matching the web Watch mode. */
fun describeProfileError(error: Throwable): String = when {
    error is ApiException && error.isRateLimited -> tooManyTries(error.retryAfterSeconds)
    error is ApiException && (error.status == 401 || error.status == 403) -> "That PIN is wrong."
    else -> describeError(error, "The profile could not be opened.")
}

fun tooManyTries(retryAfterSeconds: Long?): String = if (retryAfterSeconds != null && retryAfterSeconds > 0) {
    "Too many tries. Wait ${formatWait(retryAfterSeconds)} and try again."
} else {
    "Too many tries. Wait a moment and try again."
}

fun formatWait(seconds: Long): String {
    if (seconds < 60) return "$seconds seconds"
    val minutes = (seconds + 59) / 60
    return if (minutes == 1L) "1 minute" else "$minutes minutes"
}
