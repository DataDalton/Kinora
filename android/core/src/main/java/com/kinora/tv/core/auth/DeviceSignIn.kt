package com.kinora.tv.core.auth

import com.kinora.tv.core.api.ApiException
import com.kinora.tv.core.model.DevicePollResponse
import com.kinora.tv.core.model.DeviceStartResponse
import com.kinora.tv.core.model.TokenPair
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import java.io.IOException

/** Steps of signing the TV in by approval from a signed-in phone. */
sealed interface DeviceSignInState {
    data object Starting : DeviceSignInState

    /** The code is shown and polled. problem is set while the server cannot be reached. */
    data class Waiting(val link: DeviceStartResponse, val problem: String? = null) : DeviceSignInState

    data object Approved : DeviceSignInState

    data object Denied : DeviceSignInState

    data object Expired : DeviceSignInState

    data class Failed(val message: String, val retryAfterSeconds: Long? = null) : DeviceSignInState
}

/** The two calls the flow needs, so tests can answer them without a server. */
interface DeviceSignInCalls {
    suspend fun start(deviceName: String?): DeviceStartResponse

    suspend fun poll(deviceCode: String): DevicePollResponse
}

/**
 * The calls through this API. rootFingerprint gives the fingerprint the connection in use was
 * verified against, null away from a local address.
 */
fun AuthApi.deviceSignInCalls(rootFingerprint: () -> String? = { null }): DeviceSignInCalls = object : DeviceSignInCalls {
    override suspend fun start(deviceName: String?) = startDeviceSignIn(deviceName, rootFingerprint())

    override suspend fun poll(deviceCode: String) = pollDeviceSignIn(deviceCode)
}

/**
 * Starts a device link and polls it at the server's interval until it is approved, denied or
 * expires. slow_down adds SLOW_DOWN_STEP_SECONDS to the interval, a 429 waits for its
 * Retry-After, and network errors keep polling while showing the problem. An approved answer is
 * handed to accept, which keeps the server's addresses and root certificate and returns a message
 * when the answer cannot be trusted. Approval then stores the token pair in the session.
 */
class DeviceSignIn(
    private val calls: DeviceSignInCalls,
    private val session: SessionManager,
    private val accept: suspend (DevicePollResponse) -> String? = { null },
) {
    fun run(deviceName: String?): Flow<DeviceSignInState> = flow {
        emit(DeviceSignInState.Starting)
        val link = try {
            calls.start(deviceName)
        } catch (error: ApiException) {
            emit(DeviceSignInState.Failed(startMessage(error), error.retryAfterSeconds))
            return@flow
        } catch (_: IOException) {
            emit(DeviceSignInState.Failed(START_UNREACHABLE))
            return@flow
        }
        emit(DeviceSignInState.Waiting(link))

        var intervalSeconds = link.interval.coerceAtLeast(1).toLong()
        var waitedSeconds = 0L
        var problem: String? = null
        var nextWaitSeconds = intervalSeconds
        while (true) {
            if (waitedSeconds + nextWaitSeconds > link.expiresIn) {
                emit(DeviceSignInState.Expired)
                return@flow
            }
            delay(nextWaitSeconds * 1000)
            waitedSeconds += nextWaitSeconds
            nextWaitSeconds = intervalSeconds
            val answer = try {
                calls.poll(link.deviceCode)
            } catch (error: ApiException) {
                if (error.isRateLimited) {
                    nextWaitSeconds = maxOf(intervalSeconds, error.retryAfterSeconds ?: intervalSeconds)
                    continue
                }
                problem = error.detail ?: UNREACHABLE
                emit(DeviceSignInState.Waiting(link, problem))
                continue
            } catch (_: IOException) {
                problem = UNREACHABLE
                emit(DeviceSignInState.Waiting(link, problem))
                continue
            }
            if (problem != null) {
                problem = null
                emit(DeviceSignInState.Waiting(link))
            }
            when (answer.status) {
                DevicePollResponse.STATUS_PENDING -> intervalSeconds = maxOf(intervalSeconds, answer.interval.toLong())

                DevicePollResponse.STATUS_SLOW_DOWN -> {
                    intervalSeconds = maxOf(intervalSeconds + SLOW_DOWN_STEP_SECONDS, answer.interval.toLong())
                    nextWaitSeconds = intervalSeconds
                }

                DevicePollResponse.STATUS_APPROVED -> {
                    val access = answer.accessToken
                    val refresh = answer.refreshToken
                    val refusal = if (access == null || refresh == null) NO_TOKENS else accept(answer)
                    if (refusal != null || access == null || refresh == null) {
                        emit(DeviceSignInState.Failed(refusal ?: NO_TOKENS))
                    } else {
                        session.signIn(TokenPair(access, refresh))
                        emit(DeviceSignInState.Approved)
                    }
                    return@flow
                }

                DevicePollResponse.STATUS_CERTIFICATE_MISMATCH -> {
                    emit(DeviceSignInState.Failed(CERTIFICATE_MISMATCH))
                    return@flow
                }

                DevicePollResponse.STATUS_DENIED -> {
                    emit(DeviceSignInState.Denied)
                    return@flow
                }

                else -> {
                    emit(DeviceSignInState.Expired)
                    return@flow
                }
            }
        }
    }

    private fun startMessage(error: ApiException): String = when {
        error.isRateLimited -> "Too many sign-in codes were requested. Wait a few minutes and try again."
        error.isNotFound -> "This server does not offer TV sign-in. Update Kinora on the server."
        else -> error.detail ?: "The sign-in code could not be created."
    }

    companion object {
        const val SLOW_DOWN_STEP_SECONDS = 5L
        const val UNREACHABLE = "The server could not be reached. Still trying."
        const val START_UNREACHABLE = "The server could not be reached."
        const val NO_TOKENS = "The server approved the sign-in without sending tokens."
        const val CERTIFICATE_MISMATCH =
            "This TV reached the server with a certificate that is not the server's, so someone on the network may be " +
                "intercepting it. Check the network, then connect to the server again."
    }
}
