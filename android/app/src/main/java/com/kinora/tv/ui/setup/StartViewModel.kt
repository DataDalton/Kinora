package com.kinora.tv.ui.setup

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.kinora.tv.AccountSnapshot
import com.kinora.tv.core.api.ApiException
import com.kinora.tv.ui.describeError
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import java.io.IOException

/** The first screen to open. */
sealed interface StartState {
    data object Checking : StartState

    /** The local network permission is asked for before the saved server is searched for. */
    data object NeedsLocalNetwork : StartState

    data object NeedsServer : StartState

    data object NeedsSignIn : StartState

    data object NeedsProfile : StartState

    data object Ready : StartState

    data class Failed(val message: String) : StartState
}

/** The steps the start screen runs, so tests can answer them without a device. */
interface StartSteps {
    /** Reads the saved server and tokens. Returns whether a server is set and whether a session exists. */
    suspend fun load(): Pair<Boolean, Boolean>

    suspend fun account(): AccountSnapshot

    /** True when the local network permission is missing and has not been asked for yet. */
    suspend fun shouldAskLocalNetwork(): Boolean

    /** Remembers that the permission was asked for, whatever the answer. */
    suspend fun localNetworkAsked()
}

/** Reads the saved server and session and picks the first screen. */
class StartViewModel(private val steps: StartSteps) : ViewModel() {
    private val state = MutableStateFlow<StartState>(StartState.Checking)
    val uiState: StateFlow<StartState> = state.asStateFlow()

    init {
        check()
    }

    fun check() {
        state.value = StartState.Checking
        viewModelScope.launch {
            if (steps.shouldAskLocalNetwork()) {
                state.value = StartState.NeedsLocalNetwork
                return@launch
            }
            state.value = try {
                val (hasServer, hasSession) = steps.load()
                when {
                    !hasServer -> StartState.NeedsServer
                    !hasSession -> StartState.NeedsSignIn
                    steps.account().needsChoice -> StartState.NeedsProfile
                    else -> StartState.Ready
                }
            } catch (error: ApiException) {
                if (error.isUnauthorized) StartState.NeedsSignIn else StartState.Failed(describeError(error))
            } catch (error: IOException) {
                StartState.Failed(describeError(error))
            }
        }
    }

    /** Continues the start once the permission request was answered. */
    fun localNetworkAnswered() {
        viewModelScope.launch {
            steps.localNetworkAsked()
            check()
        }
    }
}
