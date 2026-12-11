package com.kinora.tv.core.discovery

import com.kinora.tv.core.api.ApiException
import com.kinora.tv.core.api.ApiTransport
import com.kinora.tv.core.api.NoServerException
import com.kinora.tv.core.api.ServerAddress
import kotlinx.serialization.Serializable
import okhttp3.HttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import java.util.concurrent.TimeUnit

/**
 * What a server says about itself at /api/v1/server/identity. serverId stays the same for the
 * life of the install, while the addresses follow the server's network. rootCertificate is the
 * PEM of the root certificate the local addresses are served under, and rootCertificateSha256
 * its fingerprint. Both are null while the server cannot read it.
 */
@Serializable
data class ServerIdentity(
    val serverId: String,
    val name: String = "",
    val version: String = "",
    val localAddresses: List<String> = emptyList(),
    val publicAddress: String? = null,
    val rootCertificate: String? = null,
    val rootCertificateSha256: String? = null,
)

/** Asks a server root who it is. */
fun interface IdentityProbe {
    /**
     * The identity the root answers with, or null when it answers 404, which older Kinora
     * servers do. Throws IOException when the root cannot be reached within timeoutMillis, and
     * ApiException or UnexpectedResponseException when it answers something else.
     */
    suspend fun identity(server: HttpUrl, timeoutMillis: Long): ServerIdentity?
}

/**
 * Reads the identity route with a client that carries no access token. The client given here
 * must be one without the token interceptor, and the request also drops any Authorization header.
 */
class IdentityApi(private val client: OkHttpClient) : IdentityProbe {
    override suspend fun identity(server: HttpUrl, timeoutMillis: Long): ServerIdentity? {
        val timed = client.newBuilder()
            .connectTimeout(timeoutMillis, TimeUnit.MILLISECONDS)
            .readTimeout(timeoutMillis, TimeUnit.MILLISECONDS)
            .callTimeout(timeoutMillis, TimeUnit.MILLISECONDS)
            .build()
        val transport = ApiTransport(timed) { throw NoServerException() }
        val request = Request.Builder()
            .url(ServerAddress.endpoint(server, *IDENTITY_PATH).build())
            .removeHeader(AUTHORIZATION)
            .get()
            .build()
        val text = try {
            transport.execute(request)
        } catch (error: ApiException) {
            if (error.isNotFound) return null
            throw error
        }
        val identity = transport.decode(text, ServerIdentity.serializer())
        if (identity.serverId.isBlank()) return null
        return identity
    }

    companion object {
        private val IDENTITY_PATH = arrayOf("server", "identity")
        private const val AUTHORIZATION = "Authorization"
    }
}
