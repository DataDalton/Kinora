package com.kinora.tv.core.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** The token pair of POST /auth/refresh, in the snake_case names the server uses there. */
@Serializable
data class TokenPair(
    @SerialName("access_token") val accessToken: String,
    @SerialName("refresh_token") val refreshToken: String,
    @SerialName("token_type") val tokenType: String = "bearer",
)

@Serializable
data class RefreshRequest(@SerialName("refresh_token") val refreshToken: String)

@Serializable
data class LogoutRequest(@SerialName("refresh_token") val refreshToken: String? = null)

/**
 * Body of POST /auth/device/start. The server reads a name from the User-Agent when deviceName is
 * null. tlsRootSha256 is the fingerprint of the root certificate a connection to a local address
 * was verified against, which the server compares with its own.
 */
@Serializable
data class DeviceStartRequest(val deviceName: String? = null, val tlsRootSha256: String? = null)

/** Answer of POST /auth/device/start. qrCode is a PNG data URL of verificationUrlComplete, or null. */
@Serializable
data class DeviceStartResponse(
    val deviceCode: String,
    val userCode: String,
    val deviceName: String,
    val verificationUrl: String,
    val verificationUrlComplete: String,
    val qrCode: String? = null,
    val expiresIn: Int,
    val interval: Int,
)

@Serializable
data class DevicePollRequest(val deviceCode: String)

/**
 * Answer of POST /auth/device/poll. Tokens, the server id, its addresses and its root certificate
 * come only with the approved status.
 */
@Serializable
data class DevicePollResponse(
    val status: String,
    val interval: Int = DEFAULT_POLL_INTERVAL_SECONDS,
    val accessToken: String? = null,
    val refreshToken: String? = null,
    val serverId: String? = null,
    val localAddresses: List<String>? = null,
    val publicAddress: String? = null,
    val rootCertificate: String? = null,
    val rootCertificateSha256: String? = null,
) {
    companion object {
        const val DEFAULT_POLL_INTERVAL_SECONDS = 5
        const val STATUS_PENDING = "pending"
        const val STATUS_SLOW_DOWN = "slow_down"
        const val STATUS_APPROVED = "approved"
        const val STATUS_DENIED = "denied"
        const val STATUS_EXPIRED = "expired"

        /** The TV reported a root certificate that is not the server's. */
        const val STATUS_CERTIFICATE_MISMATCH = "certificate_mismatch"
    }
}

/** Answer of GET /auth/registration-status, read to confirm an address belongs to a Kinora server. */
@Serializable
data class RegistrationStatus(val enabled: Boolean)

/** A permission group the account belongs to, as GET /auth/me lists it. */
@Serializable
data class UserGroup(
    val id: Long,
    val name: String,
    val displayName: String? = null,
    val description: String? = null,
    val color: String? = null,
    val priority: Int? = null,
)

/** The signed-in account as GET /auth/me returns it. */
@Serializable
data class CurrentUser(
    val id: Long,
    val username: String,
    val isActive: Boolean = true,
    val groups: List<UserGroup> = emptyList(),
    val permissions: List<String> = emptyList(),
    val createdAt: String? = null,
    val updatedAt: String? = null,
    val sessionId: String? = null,
    val canApproveRequests: Boolean = false,
    val canRequestMedia: Boolean = false,
    val mediaPermissionPrefixes: Map<String, String> = emptyMap(),
    val email: String? = null,
)
