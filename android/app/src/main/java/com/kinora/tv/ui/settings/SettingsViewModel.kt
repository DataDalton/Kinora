package com.kinora.tv.ui.settings

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.kinora.tv.AccountSnapshot
import com.kinora.tv.core.api.ServerAddress
import com.kinora.tv.core.discovery.AddressSource
import com.kinora.tv.core.discovery.FindOutcome
import com.kinora.tv.core.discovery.ServerConnection
import com.kinora.tv.ui.describeError
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.io.IOException

data class SettingsState(
    val server: String = "",
    val serverSource: String = "",
    val finding: Boolean = false,
    val findMessage: String? = null,
    val username: String? = null,
    val account: AccountSnapshot? = null,
    val signingOut: Boolean = false,
    val signedOut: Boolean = false,
    val error: String? = null,
)

/** The calls the settings screen makes. */
interface SettingsSteps {
    /** The address in use and how it was found, which changes when the client switches address. */
    fun connection(): StateFlow<ServerConnection>

    /** Looks for the server at its local addresses, its public address and on the network. */
    suspend fun findServer(): FindOutcome

    suspend fun username(): String

    suspend fun account(): AccountSnapshot

    suspend fun signOut()
}

/** Server, account and sign-out. Sign-out and the server address are locked for a kids profile. */
class SettingsViewModel(private val steps: SettingsSteps) : ViewModel() {
    private val state = MutableStateFlow(withConnection(SettingsState(), steps.connection().value))
    val uiState: StateFlow<SettingsState> = state.asStateFlow()

    init {
        viewModelScope.launch {
            steps.connection().collect { connection -> state.update { withConnection(it, connection) } }
        }
        viewModelScope.launch {
            try {
                val account = steps.account()
                state.update { it.copy(account = account, username = steps.username()) }
            } catch (error: IOException) {
                state.update { it.copy(error = describeError(error)) }
            }
        }
    }

    val locked: Boolean get() = state.value.account?.kidsLocked == true

    /** Runs the address search again and shows the address it ended with. */
    fun findServer() {
        if (state.value.finding) return
        state.update { it.copy(finding = true, findMessage = null) }
        viewModelScope.launch {
            val outcome = steps.findServer()
            val current = withConnection(state.value, steps.connection().value)
            val server = current.server
            val message = when (outcome) {
                FindOutcome.Found -> "Kinora answered at $server."
                FindOutcome.NotFound -> "No address answered. Check that the server is running and the TV is online."
                FindOutcome.Unsupported -> "This server does not report its id. Update Kinora on the server to find it again automatically."
            }
            state.update {
                withConnection(it, steps.connection().value).copy(finding = false, findMessage = message)
            }
        }
    }

    fun signOut() {
        val current = state.value
        // Waits for the account, so a kids profile cannot sign out before the lock is known.
        if (locked || current.signingOut || (current.account == null && current.error == null)) return
        state.update { it.copy(signingOut = true) }
        viewModelScope.launch {
            steps.signOut()
            state.update { it.copy(signingOut = false, signedOut = true) }
        }
    }

    companion object {
        /** state with the address and source of connection. */
        fun withConnection(state: SettingsState, connection: ServerConnection): SettingsState = state.copy(
            server = connection.address?.let(ServerAddress::display).orEmpty(),
            serverSource = sourceLabel(connection.source),
        )

        /** The words the settings screen shows for how the address was found. */
        fun sourceLabel(source: AddressSource?): String = when (source) {
            AddressSource.Local -> "Local network"
            AddressSource.Public -> "Public address"
            AddressSource.Discovered -> "Found on the network"
            AddressSource.Typed -> "Typed address"
            null -> ""
        }
    }
}
