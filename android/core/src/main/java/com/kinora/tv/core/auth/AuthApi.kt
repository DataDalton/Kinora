package com.kinora.tv.core.auth

import com.kinora.tv.core.api.ApiException
import com.kinora.tv.core.api.ApiTransport
import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.api.ServerAddress
import com.kinora.tv.core.model.DevicePollRequest
import com.kinora.tv.core.model.DevicePollResponse
import com.kinora.tv.core.model.DeviceStartRequest
import com.kinora.tv.core.model.DeviceStartResponse
import com.kinora.tv.core.model.LogoutRequest
import com.kinora.tv.core.model.RefreshRequest
import com.kinora.tv.core.model.RegistrationStatus
import com.kinora.tv.core.model.TokenPair
import kotlinx.serialization.SerializationException
import okhttp3.HttpUrl
import okhttp3.Request
import java.io.IOException

/** The routes that need no access token. The transport behind it never adds or refreshes one. */
class AuthApi(private val transport: ApiTransport) : TokenRefresher {
    /**
     * True when the address answers like a Kinora server. Reads the public registration status,
     * which every Kinora server serves under /api/v1.
     */
    suspend fun isKinoraServer(server: HttpUrl): Boolean {
        val url = ServerAddress.endpoint(server, "auth", "registration-status").build()
        val text = try {
            transport.execute(Request.Builder().url(url).get().build())
        } catch (_: ApiException) {
            return false
        }
        return parseStatus(text) != null
    }

    private fun parseStatus(text: String): RegistrationStatus? = try {
        KinoraJson.decodeFromString(RegistrationStatus.serializer(), text)
    } catch (_: SerializationException) {
        null
    } catch (_: IllegalArgumentException) {
        null
    }

    suspend fun startDeviceSignIn(deviceName: String?, tlsRootSha256: String? = null): DeviceStartResponse = transport.post(
        transport.url("auth", "device", "start"),
        DeviceStartRequest.serializer(),
        DeviceStartRequest(deviceName, tlsRootSha256),
        DeviceStartResponse.serializer(),
    )

    suspend fun pollDeviceSignIn(deviceCode: String): DevicePollResponse = transport.post(
        transport.url("auth", "device", "poll"),
        DevicePollRequest.serializer(),
        DevicePollRequest(deviceCode),
        DevicePollResponse.serializer(),
    )

    override suspend fun refresh(refreshToken: String): TokenPair {
        val request = Request.Builder()
            .url(transport.url("auth", "refresh"))
            .post(transport.jsonBody(RefreshRequest.serializer(), RefreshRequest(refreshToken)))
            .build()
        return transport.decode(transport.execute(request), TokenPair.serializer())
    }

    /**
     * Ends this device's session on the server. Sends the refresh token so the session ends even
     * when the access token has expired. Network failures are ignored so sign-out always finishes.
     */
    suspend fun logout(accessToken: String?, refreshToken: String?) {
        val builder = Request.Builder()
            .url(transport.url("auth", "logout"))
            .post(transport.jsonBody(LogoutRequest.serializer(), LogoutRequest(refreshToken)))
        if (accessToken != null) builder.header("Authorization", "Bearer $accessToken")
        try {
            transport.send(builder.build())
        } catch (_: IOException) {
            // The tokens are cleared on this device either way.
        }
    }
}
