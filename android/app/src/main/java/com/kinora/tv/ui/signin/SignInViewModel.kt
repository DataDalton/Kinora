package com.kinora.tv.ui.signin

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.kinora.tv.AccountSnapshot
import com.kinora.tv.core.auth.DeviceSignInState
import com.kinora.tv.ui.describeError
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import java.io.IOException

/** The sign-in screen. Done carries whether the account must pick a profile first. */
sealed interface SignInUiState {
    data class Linking(val state: DeviceSignInState) : SignInUiState

    data class Done(val needsProfile: Boolean) : SignInUiState
}

/**
 * Runs the device sign-in. An expired code is replaced by a new one at once, so the TV can be
 * left on this screen. A denied sign-in waits for the user to start again.
 */
class SignInViewModel(
    private val deviceName: String,
    private val runSignIn: (String?) -> Flow<DeviceSignInState>,
    private val loadAccount: suspend () -> AccountSnapshot,
) : ViewModel() {
    private val state = MutableStateFlow<SignInUiState>(SignInUiState.Linking(DeviceSignInState.Starting))
    val uiState: StateFlow<SignInUiState> = state.asStateFlow()
    private var job: Job? = null
    private var renewals = 0

    init {
        start()
    }

    fun start() {
        job?.cancel()
        job = viewModelScope.launch {
            runSignIn(deviceName).collect { step ->
                when (step) {
                    DeviceSignInState.Expired -> {
                        if (renewals++ < MAX_RENEWALS) {
                            start()
                        } else {
                            state.value = SignInUiState.Linking(step)
                        }
                    }

                    DeviceSignInState.Approved -> finish()

                    else -> state.value = SignInUiState.Linking(step)
                }
            }
        }
    }

    /** Starts over after a denial or failure, with a fresh allowance of renewals. */
    fun restart() {
        renewals = 0
        start()
    }

    private suspend fun finish() {
        state.value = SignInUiState.Linking(DeviceSignInState.Approved)
        state.value = try {
            SignInUiState.Done(needsProfile = loadAccount().needsChoice)
        } catch (error: IOException) {
            SignInUiState.Linking(DeviceSignInState.Failed(describeError(error)))
        }
    }

    companion object {
        // New codes made in a row on an unattended screen before it waits for a button press.
        const val MAX_RENEWALS = 6
    }
}
