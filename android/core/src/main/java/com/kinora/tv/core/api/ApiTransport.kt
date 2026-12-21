package com.kinora.tv.core.api

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.runInterruptible
import kotlinx.coroutines.withContext
import kotlinx.serialization.DeserializationStrategy
import kotlinx.serialization.SerializationException
import kotlinx.serialization.SerializationStrategy
import okhttp3.HttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import java.io.IOException

/** The server root the app is set up for. */
fun interface ServerProvider {
    fun server(): HttpUrl?
}

/** Thrown when a call is made before a server address is set. */
class NoServerException : IOException("No Kinora server is set up")

/** Thrown when the server answered with a body that does not match the expected shape. */
class UnexpectedResponseException(message: String, cause: Throwable? = null) : IOException(message, cause)

/** Sends requests with one OkHttp client and turns the answers into models or ApiException. */
class ApiTransport(private val client: OkHttpClient, private val serverProvider: ServerProvider) {
    /** The route's address. Null query values are left out, and each value of a repeated key is sent as its own pair. */
    fun url(
        vararg segments: String,
        query: Map<String, String?> = emptyMap(),
        repeated: Map<String, List<String>> = emptyMap(),
    ): HttpUrl {
        val server = serverProvider.server() ?: throw NoServerException()
        val builder = ServerAddress.endpoint(server, *segments)
        query.forEach { (name, value) -> if (value != null) builder.addQueryParameter(name, value) }
        repeated.forEach { (name, values) -> values.forEach { builder.addQueryParameter(name, it) } }
        return builder.build()
    }

    suspend fun <T> get(url: HttpUrl, deserializer: DeserializationStrategy<T>): T =
        decode(execute(Request.Builder().url(url).get().build()), deserializer)

    suspend fun <B, T> post(url: HttpUrl, bodySerializer: SerializationStrategy<B>, body: B, deserializer: DeserializationStrategy<T>): T =
        decode(execute(Request.Builder().url(url).post(jsonBody(bodySerializer, body)).build()), deserializer)

    /** Sends a request whose answer has no body worth reading, such as a 204. */
    suspend fun send(request: Request) {
        execute(request)
    }

    fun <B> jsonBody(serializer: SerializationStrategy<B>, body: B): RequestBody =
        KinoraJson.encodeToString(serializer, body).toRequestBody(JSON_TYPE)

    fun emptyJsonBody(): RequestBody = "{}".toRequestBody(JSON_TYPE)

    /**
     * The body text of a successful answer. Error statuses throw ApiException with the server's
     * detail. The call and the body read both run on an IO thread, because the body streams in
     * after the headers. A blocking call also stays clear of OkHttp's per-host request limit,
     * which matters for the token refresh that runs while other requests wait for it.
     */
    suspend fun execute(request: Request): String = runInterruptible(Dispatchers.IO) { client.newCall(request).execute().use(::bodyOf) }

    private fun bodyOf(response: Response): String {
        val text = response.body.string()
        if (!response.isSuccessful) {
            throw ApiException(response.code, errorDetailOf(text), retryAfterOf(response))
        }
        return text
    }

    /** Reads an answer into its model on a background thread, since a long list takes several frames to read. */
    suspend fun <T> decode(text: String, deserializer: DeserializationStrategy<T>): T =
        withContext(Dispatchers.Default) { decodeNow(text, deserializer) }

    private fun <T> decodeNow(text: String, deserializer: DeserializationStrategy<T>): T = try {
        KinoraJson.decodeFromString(deserializer, text)
    } catch (error: SerializationException) {
        throw UnexpectedResponseException("The server sent an answer this app does not understand", error)
    } catch (error: IllegalArgumentException) {
        throw UnexpectedResponseException("The server sent an answer this app does not understand", error)
    }

    companion object {
        val JSON_TYPE = "application/json".toMediaType()
    }
}
