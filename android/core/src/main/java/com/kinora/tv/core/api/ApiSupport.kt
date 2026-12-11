package com.kinora.tv.core.api

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import okhttp3.Response
import java.io.IOException

/** The JSON settings every API call reads and writes with. Unknown fields are skipped so newer servers still parse. */
val KinoraJson: Json = Json {
    ignoreUnknownKeys = true
    explicitNulls = false
    encodeDefaults = true
    coerceInputValues = true
}

/**
 * A response the server answered with an error status. detail is the server's own message,
 * and retryAfterSeconds comes from the Retry-After header of a 429.
 */
class ApiException(val status: Int, val detail: String?, val retryAfterSeconds: Long? = null) :
    IOException("HTTP $status${detail?.let { ". $it" } ?: ""}") {
    val isUnauthorized: Boolean get() = status == 401
    val isNotFound: Boolean get() = status == 404
    val isRateLimited: Boolean get() = status == 429
}

/**
 * The message of a FastAPI error body. detail is a string for raised errors and a list of
 * objects with msg for validation errors.
 */
fun errorDetailOf(body: String?): String? {
    if (body.isNullOrBlank()) return null
    val root = try {
        KinoraJson.parseToJsonElement(body) as? JsonObject
    } catch (_: IllegalArgumentException) {
        null
    } ?: return null
    return when (val detail = root["detail"]) {
        is JsonPrimitive -> detail.contentOrNull?.takeIf { it.isNotBlank() }
        is JsonArray -> detail.firstOrNull()?.jsonObject?.get("msg")?.let { (it as? JsonPrimitive)?.contentOrNull }
        else -> null
    }
}

/** Seconds of a Retry-After header holding a number, or null. */
fun retryAfterOf(response: Response): Long? = response.header("Retry-After")?.trim()?.toLongOrNull()?.takeIf { it > 0 }
