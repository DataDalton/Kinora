package com.kinora.tv.ui

import com.kinora.tv.AccountSnapshot
import com.kinora.tv.MainThreadRule
import com.kinora.tv.await
import com.kinora.tv.core.api.ApiException
import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.auth.DeviceSignInState
import com.kinora.tv.core.discovery.AddressSource
import com.kinora.tv.core.discovery.FindOutcome
import com.kinora.tv.core.discovery.SavedServer
import com.kinora.tv.core.discovery.ServerConnection
import com.kinora.tv.core.model.DeviceStartResponse
import com.kinora.tv.core.model.ViewerProfile
import com.kinora.tv.fixture
import com.kinora.tv.ui.profiles.ProfilePickerViewModel
import com.kinora.tv.ui.profiles.ProfileSteps
import com.kinora.tv.ui.settings.SettingsSteps
import com.kinora.tv.ui.settings.SettingsViewModel
import com.kinora.tv.ui.setup.StartState
import com.kinora.tv.ui.setup.StartSteps
import com.kinora.tv.ui.setup.StartViewModel
import com.kinora.tv.ui.signin.SignInUiState
import com.kinora.tv.ui.signin.SignInViewModel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.flowOf
import kotlinx.serialization.builtins.ListSerializer
import okhttp3.HttpUrl.Companion.toHttpUrl
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import java.io.IOException
import java.util.concurrent.atomic.AtomicInteger

class ProfileAndSignInViewModelTest {
    @get:Rule
    val main = MainThreadRule()

    private val profiles = KinoraJson.decodeFromString(ListSerializer(ViewerProfile.serializer()), fixture("profiles"))
    private val active = KinoraJson.decodeFromString(ViewerProfile.serializer(), fixture("profiles_active"))
    private val kidsActive = KinoraJson.decodeFromString(ViewerProfile.serializer(), fixture("profiles_active_kids"))
    private val snapshot = AccountSnapshot(active, profiles)

    @Test
    fun theAccountAsksWhoIsWatchingUntilAProfileIsChosen() {
        assertTrue(snapshot.needsChoice)
        assertFalse(AccountSnapshot(active.copy(chosen = true), profiles).needsChoice)
        assertFalse(AccountSnapshot(active, profiles.take(1)).needsChoice)
        assertFalse(snapshot.kidsLocked)
        assertTrue(AccountSnapshot(kidsActive, profiles).kidsLocked)
        assertFalse(AccountSnapshot(kidsActive, listOf(profiles[2])).kidsLocked)
    }

    private class Steps(private val snapshot: AccountSnapshot, private val failure: (String?) -> Exception?) : ProfileSteps {
        val selected = mutableListOf<Pair<Long, String?>>()

        override suspend fun load() = snapshot

        override suspend fun select(profileId: Long, pin: String?): AccountSnapshot {
            selected += profileId to pin
            failure(pin)?.let { throw it }
            return snapshot
        }
    }

    @Test
    fun aProfileWithoutPinIsChosenAtOnce() {
        val steps = Steps(snapshot) { null }
        val viewModel = ProfilePickerViewModel(steps)
        viewModel.uiState.await { it.profiles is LoadState.Ready }
        viewModel.choose(profiles[0])
        viewModel.uiState.await { it.chosen }
        assertEquals(listOf(profiles[0].id to null), steps.selected)
    }

    @Test
    fun aPinProfileOpensThePadAndExplainsAWrongPin() {
        val steps = Steps(snapshot) { pin -> if (pin == "1234") null else ApiException(403, "The PIN is wrong.") }
        val viewModel = ProfilePickerViewModel(steps)
        viewModel.uiState.await { it.profiles is LoadState.Ready }
        viewModel.choose(profiles[1])
        assertEquals(profiles[1], viewModel.uiState.value.pinFor)
        viewModel.setPin("12a99")
        assertEquals("1299", viewModel.uiState.value.pin)
        "123456789".forEach(viewModel::typeDigit)
        assertEquals("12991234", viewModel.uiState.value.pin)
        viewModel.eraseDigit()
        assertEquals("1299123", viewModel.uiState.value.pin)
        viewModel.submitPin()
        val refused = viewModel.uiState.await { it.error != null }
        assertEquals("That PIN is wrong.", refused.error)
        assertEquals("", refused.pin)
        viewModel.setPin("1234")
        viewModel.submitPin()
        viewModel.uiState.await { it.chosen }
        assertNull(viewModel.uiState.value.pinFor)
    }

    @Test
    fun tooManyWrongPinsSayHowLongToWait() {
        val steps = Steps(snapshot) { ApiException(429, "Too many", 90) }
        val viewModel = ProfilePickerViewModel(steps)
        viewModel.uiState.await { it.profiles is LoadState.Ready }
        viewModel.choose(profiles[1])
        viewModel.setPin("0000")
        viewModel.submitPin()
        assertEquals("Too many tries. Wait 2 minutes and try again.", viewModel.uiState.await { it.error != null }.error)
    }

    private val link = KinoraJson.decodeFromString(DeviceStartResponse.serializer(), fixture("device_start"))

    @Test
    fun anApprovedSignInLoadsTheAccountAndAsksForAProfile() {
        val viewModel = SignInViewModel(
            "SHIELD",
            { flowOf(DeviceSignInState.Starting, DeviceSignInState.Waiting(link), DeviceSignInState.Approved) },
            { snapshot },
        )
        assertEquals(SignInUiState.Done(needsProfile = true), viewModel.uiState.await { it is SignInUiState.Done })
    }

    @Test
    fun anExpiredCodeIsReplacedByANewOne() {
        val runs = AtomicInteger()
        val viewModel = SignInViewModel(
            "SHIELD",
            { name ->
                assertEquals("SHIELD", name)
                if (runs.incrementAndGet() < 3) {
                    flowOf(DeviceSignInState.Waiting(link), DeviceSignInState.Expired)
                } else {
                    flowOf(DeviceSignInState.Waiting(link))
                }
            },
            { snapshot },
        )
        // Equal states are not emitted twice, so the run count is polled.
        val deadline = System.currentTimeMillis() + 5000
        while (runs.get() < 3 && System.currentTimeMillis() < deadline) Thread.sleep(20)
        Thread.sleep(100)
        assertEquals(3, runs.get())
        assertEquals(SignInUiState.Linking(DeviceSignInState.Waiting(link)), viewModel.uiState.value)
    }

    @Test
    fun aDeclinedSignInWaitsForTryAgain() {
        val viewModel = SignInViewModel("SHIELD", { flowOf(DeviceSignInState.Denied) }, { snapshot })
        assertEquals(
            SignInUiState.Linking(DeviceSignInState.Denied),
            viewModel.uiState.await { it == SignInUiState.Linking(DeviceSignInState.Denied) },
        )
    }

    private fun start(hasServer: Boolean, hasSession: Boolean, account: () -> AccountSnapshot): StartState {
        val viewModel = StartViewModel(
            object : StartSteps {
                override suspend fun load() = hasServer to hasSession

                override suspend fun account() = account()

                override suspend fun shouldAskLocalNetwork() = false

                override suspend fun localNetworkAsked() = Unit
            },
        )
        return viewModel.uiState.await { it != StartState.Checking }
    }

    @Test
    fun startPicksTheFirstScreen() {
        assertEquals(StartState.NeedsServer, start(false, false) { snapshot })
        assertEquals(StartState.NeedsSignIn, start(true, false) { snapshot })
        assertEquals(StartState.NeedsProfile, start(true, true) { snapshot })
        assertEquals(StartState.Ready, start(true, true) { AccountSnapshot(active.copy(chosen = true), profiles) })
        assertEquals(StartState.NeedsSignIn, start(true, true) { throw ApiException(401, "expired") })
        assertEquals(StartState.Failed("The server could not be reached."), start(true, true) { throw IOException("down") })
    }

    private class FakeSettings(private val account: AccountSnapshot) : SettingsSteps {
        var signedOut = false

        val connection = MutableStateFlow(
            ServerConnection("http://kinora.lan/".toHttpUrl(), SavedServer(address = "http://kinora.lan", source = AddressSource.Typed)),
        )

        override fun connection() = connection

        override suspend fun findServer() = FindOutcome.NotFound

        override suspend fun username() = "watch-viewer"

        override suspend fun account() = account

        override suspend fun signOut() {
            signedOut = true
        }
    }

    @Test
    fun aKidsProfileCannotSignOut() {
        val steps = FakeSettings(AccountSnapshot(kidsActive, profiles))
        val viewModel = SettingsViewModel(steps)
        viewModel.uiState.await { it.account != null && it.username != null }
        viewModel.signOut()
        Thread.sleep(200)
        assertFalse(steps.signedOut)
    }

    @Test
    fun anAdultProfileSignsOut() {
        val steps = FakeSettings(snapshot)
        val viewModel = SettingsViewModel(steps)
        assertEquals("http://kinora.lan", viewModel.uiState.value.server)
        viewModel.uiState.await { it.account != null && it.username != null }
        viewModel.signOut()
        viewModel.uiState.await { it.signedOut }
        assertTrue(steps.signedOut)
    }

    @Test
    fun settingsFollowsAnAddressSwitchMadeInTheBackground() {
        val steps = FakeSettings(snapshot)
        val viewModel = SettingsViewModel(steps)
        assertEquals("Typed address", viewModel.uiState.value.serverSource)
        steps.connection.value = ServerConnection(
            "https://watch.example.com/".toHttpUrl(),
            SavedServer(address = "https://watch.example.com", source = AddressSource.Public, serverId = "server-1"),
        )
        val state = viewModel.uiState.await { it.server == "https://watch.example.com" }
        assertEquals("Public address", state.serverSource)
    }

    @Test
    fun startAsksForLocalNetworkAccessOnceBeforeLoading() {
        var asked = false
        var loads = 0
        val viewModel = StartViewModel(
            object : StartSteps {
                override suspend fun load(): Pair<Boolean, Boolean> {
                    loads++
                    return true to false
                }

                override suspend fun account() = snapshot

                override suspend fun shouldAskLocalNetwork() = !asked

                override suspend fun localNetworkAsked() {
                    asked = true
                }
            },
        )
        assertEquals(StartState.NeedsLocalNetwork, viewModel.uiState.await { it != StartState.Checking })
        assertEquals(0, loads)
        viewModel.localNetworkAnswered()
        assertEquals(StartState.NeedsSignIn, viewModel.uiState.await { it == StartState.NeedsSignIn })
        assertTrue(asked)
    }
}
