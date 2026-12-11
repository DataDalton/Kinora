package com.kinora.tv.ui.parties

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.kinora.tv.core.api.ApiException
import com.kinora.tv.core.model.PartyInfo
import com.kinora.tv.core.party.PartyApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.io.IOException

/**
 * The parties page. pinFor is the party waiting for its PIN, joining the party being joined,
 * and joined the party to open in the player, cleared by [opened].
 */
data class PartiesUiState(
    val loading: Boolean = true,
    val error: String? = null,
    val parties: List<PartyInfo> = emptyList(),
    val pinFor: PartyInfo? = null,
    val pin: String = "",
    val joining: Long? = null,
    val joinError: String? = null,
    val joined: PartyInfo? = null,
)

/** Lists the account's active watch parties and invites and joins one as a member. */
class PartiesViewModel(private val api: PartyApi) : ViewModel() {
    private val state = MutableStateFlow(PartiesUiState())
    val uiState: StateFlow<PartiesUiState> = state.asStateFlow()

    fun load() {
        state.update { it.copy(loading = it.parties.isEmpty(), error = null) }
        viewModelScope.launch {
            try {
                val found = api.list()
                state.update { it.copy(loading = false, parties = ordered(found.parties.filter { party -> party.active })) }
            } catch (error: IOException) {
                state.update { it.copy(loading = false, error = describe(error, "The watch parties could not be loaded.")) }
            }
        }
    }

    /** Joins at once, or asks for the PIN first when the party has one and no invite lets this account skip it. */
    fun choose(party: PartyInfo) {
        if (state.value.joining != null) return
        if (needsPin(party)) {
            state.update { it.copy(pinFor = party, pin = "", joinError = null) }
        } else {
            join(party, null)
        }
    }

    fun setPin(value: String) {
        state.update { it.copy(pin = value.filter(Char::isDigit).take(MAX_PIN_LENGTH), joinError = null) }
    }

    fun submitPin() {
        val party = state.value.pinFor ?: return
        join(party, state.value.pin)
    }

    fun cancelPin() {
        state.update { it.copy(pinFor = null, pin = "", joinError = null) }
    }

    /** The player opened the joined party. */
    fun opened() {
        state.update { it.copy(joined = null) }
    }

    private fun join(party: PartyInfo, pin: String?) {
        state.update { it.copy(joining = party.id, joinError = null) }
        viewModelScope.launch {
            try {
                val snapshot = api.join(party.id, pin)
                state.update { it.copy(joining = null, pinFor = null, pin = "", joined = snapshot.party) }
            } catch (error: IOException) {
                val message = describe(error, "The watch party could not be joined.")
                state.update { it.copy(joining = null, joinError = message) }
                if (error is ApiException && error.status == GONE) load()
            }
        }
    }

    companion object {
        const val MAX_PIN_LENGTH = 8
        private const val GONE = 410

        fun needsPin(party: PartyInfo): Boolean = party.hasPin && !party.invited && !party.joined && !party.isHost

        /** Invites first, then parties already joined, then the rest, newest first within each. */
        fun ordered(parties: List<PartyInfo>): List<PartyInfo> = parties.sortedWith(
            compareBy<PartyInfo> {
                when {
                    it.invited && !it.joined -> 0
                    it.joined || it.isHost -> 1
                    else -> 2
                }
            }.thenByDescending { it.createdAt.orEmpty() },
        )

        /** The line under a party in the list. */
        fun describeParty(party: PartyInfo): String {
            val parts = mutableListOf("Hosted by ${party.hostName}")
            when {
                party.isHost -> parts += "You host it"
                party.joined -> parts += "Joined"
                party.invited -> parts += "You are invited"
            }
            if (party.watching > 0) parts += if (party.watching == 1) "1 watching" else "${party.watching} watching"
            if (party.locked && !party.invited && !party.joined && !party.isHost) parts += "Locked"
            return parts.joinToString(" · ")
        }

        fun describe(error: IOException, fallback: String): String = when {
            error is ApiException && error.isRateLimited -> error.detail ?: "Too many tries. Wait a moment and try again."
            error is ApiException -> error.detail ?: fallback
            else -> "The server could not be reached. Check the connection and try again."
        }
    }
}
