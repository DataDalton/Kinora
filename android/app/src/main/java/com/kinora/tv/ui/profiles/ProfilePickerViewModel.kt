package com.kinora.tv.ui.profiles

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.kinora.tv.AccountSnapshot
import com.kinora.tv.core.model.ViewerProfile
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.components.MAX_PIN_LENGTH
import com.kinora.tv.ui.describeError
import com.kinora.tv.ui.describeProfileError
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.io.IOException

data class ProfilePickerState(
    val profiles: LoadState<List<ViewerProfile>> = LoadState.Loading,
    val pinFor: ViewerProfile? = null,
    val pin: String = "",
    val busy: Boolean = false,
    val error: String? = null,
    val chosen: Boolean = false,
)

/** The calls the picker makes. */
interface ProfileSteps {
    suspend fun load(): AccountSnapshot

    suspend fun select(profileId: Long, pin: String?): AccountSnapshot
}

/** Who is watching. Profiles with a PIN open the PIN pad first. */
class ProfilePickerViewModel(private val steps: ProfileSteps) : ViewModel() {
    private val state = MutableStateFlow(ProfilePickerState())
    val uiState: StateFlow<ProfilePickerState> = state.asStateFlow()

    init {
        load()
    }

    fun load() {
        state.update { it.copy(profiles = LoadState.Loading) }
        viewModelScope.launch {
            val loaded = try {
                LoadState.Ready(steps.load().profiles)
            } catch (error: IOException) {
                LoadState.Failed(describeError(error, "Profiles could not be loaded."))
            }
            state.update { it.copy(profiles = loaded) }
        }
    }

    fun choose(profile: ViewerProfile) {
        if (state.value.busy) return
        if (profile.hasPin) {
            state.update { it.copy(pinFor = profile, pin = "", error = null) }
        } else {
            select(profile, null)
        }
    }

    fun setPin(pin: String) = state.update { it.copy(pin = pin.filter(Char::isDigit).take(MAX_PIN_LENGTH), error = null) }

    /** Adds one digit. Each press updates the state on its own, so fast presses are all kept. */
    fun typeDigit(digit: Char) {
        if (!digit.isDigit()) return
        state.update { if (it.pin.length < MAX_PIN_LENGTH) it.copy(pin = it.pin + digit, error = null) else it }
    }

    fun eraseDigit() = state.update { it.copy(pin = it.pin.dropLast(1), error = null) }

    fun submitPin() {
        val current = state.value
        val profile = current.pinFor ?: return
        select(profile, current.pin)
    }

    fun cancelPin() = state.update { it.copy(pinFor = null, pin = "", error = null) }

    private fun select(profile: ViewerProfile, pin: String?) {
        state.update { it.copy(busy = true, error = null) }
        viewModelScope.launch {
            try {
                steps.select(profile.id, pin)
                state.update { it.copy(busy = false, chosen = true, pinFor = null, pin = "") }
            } catch (error: IOException) {
                state.update { it.copy(busy = false, pin = "", error = describeProfileError(error)) }
            }
        }
    }
}
