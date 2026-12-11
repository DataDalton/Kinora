package com.kinora.tv.core.auth

import com.kinora.tv.core.Fixtures
import com.kinora.tv.core.TestServer
import com.kinora.tv.core.api.ApiException
import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.model.DevicePollResponse
import com.kinora.tv.core.model.DeviceStartResponse
import com.kinora.tv.core.model.TokenPair
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.currentTime
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException

@OptIn(ExperimentalCoroutinesApi::class)
class DeviceSignInTest {
    private val link = KinoraJson.decodeFromString(DeviceStartResponse.serializer(), Fixtures.read("device_start"))

    /** Answers polls from a script and records the virtual time of each poll. */
    private inner class ScriptedCalls(
        private val scope: TestScope,
        private val answers: MutableList<() -> DevicePollResponse>,
        private val startError: Exception? = null,
    ) : DeviceSignInCalls {
        val pollTimes = mutableListOf<Long>()
        var startedWith: String? = null

        override suspend fun start(deviceName: String?): DeviceStartResponse {
            startedWith = deviceName
            startError?.let { throw it }
            return link
        }

        override suspend fun poll(deviceCode: String): DevicePollResponse {
            assertEquals(link.deviceCode, deviceCode)
            pollTimes += scope.currentTime
            return answers.removeAt(0)()
        }
    }

    private fun status(status: String, interval: Int = 5) = { DevicePollResponse(status, interval) }

    @Test
    fun pendingThenApprovedStoresTheTokens() = runTest {
        val store = MemoryTokenStore()
        val session = SessionManager(store) { error("No refresh expected") }
        val calls = ScriptedCalls(
            this,
            mutableListOf(status("pending"), { DevicePollResponse("approved", 5, "access", "refresh") }),
        )
        val states = DeviceSignIn(calls, session).run("SHIELD").toList()
        assertEquals("SHIELD", calls.startedWith)
        assertEquals(
            listOf(DeviceSignInState.Starting, DeviceSignInState.Waiting(link), DeviceSignInState.Approved),
            states,
        )
        assertEquals(listOf(5_000L, 10_000L), calls.pollTimes)
        assertEquals(TokenPair("access", "refresh"), store.read())
        assertEquals("access", session.accessToken())
    }

    @Test
    fun slowDownLengthensTheInterval() = runTest {
        val calls = ScriptedCalls(
            this,
            mutableListOf(status("slow_down"), status("pending"), status("denied")),
        )
        val states = DeviceSignIn(calls, SessionManager(MemoryTokenStore()) { error("unused") }).run(null).toList()
        assertEquals(DeviceSignInState.Denied, states.last())
        assertEquals(listOf(5_000L, 15_000L, 25_000L), calls.pollTimes)
    }

    @Test
    fun rateLimitedPollsWaitForRetryAfter() = runTest {
        val calls = ScriptedCalls(
            this,
            mutableListOf({ throw ApiException(429, "Too many", 30) }, status("expired")),
        )
        val states = DeviceSignIn(calls, SessionManager(MemoryTokenStore()) { error("unused") }).run(null).toList()
        assertEquals(DeviceSignInState.Expired, states.last())
        assertEquals(listOf(5_000L, 35_000L), calls.pollTimes)
    }

    @Test
    fun networkErrorsShowAProblemAndKeepPolling() = runTest {
        val calls = ScriptedCalls(
            this,
            mutableListOf({ throw IOException("offline") }, status("pending"), status("denied")),
        )
        val states = DeviceSignIn(calls, SessionManager(MemoryTokenStore()) { error("unused") }).run(null).toList()
        assertEquals(
            listOf(
                DeviceSignInState.Starting,
                DeviceSignInState.Waiting(link),
                DeviceSignInState.Waiting(link, DeviceSignIn.UNREACHABLE),
                DeviceSignInState.Waiting(link),
                DeviceSignInState.Denied,
            ),
            states,
        )
    }

    @Test
    fun theCodeExpiresWhenItsLifetimeRunsOut() = runTest {
        val answers = MutableList(200) { status("pending") }
        val calls = ScriptedCalls(this, answers)
        val states = DeviceSignIn(calls, SessionManager(MemoryTokenStore()) { error("unused") }).run(null).toList()
        assertEquals(DeviceSignInState.Expired, states.last())
        assertEquals(link.expiresIn / link.interval, calls.pollTimes.size)
        assertTrue(calls.pollTimes.last() <= link.expiresIn * 1000L)
    }

    @Test
    fun aFailedStartExplainsTheRateLimit() = runTest {
        val calls = ScriptedCalls(this, mutableListOf(), startError = ApiException(429, "Too many", 300))
        val last = DeviceSignIn(calls, SessionManager(MemoryTokenStore()) { error("unused") }).run(null).toList().last()
        assertEquals(DeviceSignInState.Failed("Too many sign-in codes were requested. Wait a few minutes and try again.", 300), last)
    }

    @Test
    fun theFlowRunsAgainstTheServerRoutes() = runBlocking {
        TestServer(tokens = null).use { test ->
            test.fixture("device_start")
            test.fixture("device_poll_approved")
            val approved = KinoraJson.decodeFromString(DevicePollResponse.serializer(), Fixtures.read("device_poll_approved"))
            val signIn = DeviceSignIn(test.authApi.deviceSignInCalls(), test.session)
            // The recorded start asks for five seconds between polls, so this test waits that long once.
            val states = signIn.run("SHIELD").toList()
            assertEquals(DeviceSignInState.Approved, states.last())
            val start = test.server.takeRequest()
            assertEquals("/api/v1/auth/device/start", start.url.encodedPath)
            assertEquals("""{"deviceName":"SHIELD"}""", start.body!!.utf8())
            val poll = test.server.takeRequest()
            assertEquals("/api/v1/auth/device/poll", poll.url.encodedPath)
            assertEquals("""{"deviceCode":"${link.deviceCode}"}""", poll.body!!.utf8())
            assertEquals(TokenPair(approved.accessToken!!, approved.refreshToken!!), test.store.read())
            assertNull(test.server.takeRequest(1, java.util.concurrent.TimeUnit.MILLISECONDS))
        }
    }

    @Test
    fun aCertificateMismatchStopsWithoutTokens() = runTest {
        val store = MemoryTokenStore()
        val calls = ScriptedCalls(this, mutableListOf(status("pending"), status(DevicePollResponse.STATUS_CERTIFICATE_MISMATCH)))
        val states = DeviceSignIn(calls, SessionManager(store) { error("unused") }).run(null).toList()
        assertEquals(DeviceSignInState.Failed(DeviceSignIn.CERTIFICATE_MISMATCH), states.last())
        assertNull(store.read())
    }

    @Test
    fun anApprovalTheTvCannotTrustIsNotSignedIn() = runTest {
        val store = MemoryTokenStore()
        val approved = DevicePollResponse("approved", 5, "access", "refresh", rootCertificateSha256 = "ab".repeat(32))
        val calls = ScriptedCalls(this, mutableListOf({ approved }))
        val handed = mutableListOf<DevicePollResponse>()
        val signIn = DeviceSignIn(calls, SessionManager(store) { error("unused") }) { answer ->
            handed += answer
            DeviceSignIn.CERTIFICATE_MISMATCH
        }
        val states = signIn.run(null).toList()
        assertEquals(listOf(approved), handed)
        assertEquals(DeviceSignInState.Failed(DeviceSignIn.CERTIFICATE_MISMATCH), states.last())
        assertNull("No tokens are kept from an answer the TV refused", store.read())
    }
}
