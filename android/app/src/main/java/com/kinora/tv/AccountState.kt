package com.kinora.tv

import com.kinora.tv.core.api.KinoraApi
import com.kinora.tv.core.model.ViewerProfile
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** The profiles of the signed-in account, the one this TV watches as, and the account's permissions. */
data class AccountSnapshot(
    val active: ViewerProfile,
    val profiles: List<ViewerProfile>,
    val permissions: Set<String> = emptySet(),
) {
    /** True when the session should ask who is watching before showing Watch mode. */
    val needsChoice: Boolean get() = profiles.size > 1 && active.chosen != true

    /**
     * True while a kids profile watches and the account has a profile of another kind, the rule
     * the server applies to profile management and device approval. Settings that leave Watch
     * mode, such as sign-out and the server address, stay locked then.
     */
    val kidsLocked: Boolean get() = active.isKids && profiles.any { !it.isKids }
}

/** Reads the account's profiles and keeps the latest answer for every screen. */
class AccountState(private val api: KinoraApi) {
    private val state = MutableStateFlow<AccountSnapshot?>(null)

    val snapshot: StateFlow<AccountSnapshot?> = state.asStateFlow()

    suspend fun refresh(): AccountSnapshot = coroutineScope {
        val active = async { api.activeProfile() }
        val profiles = async { api.profiles() }
        val user = async { api.currentUser() }
        AccountSnapshot(active.await(), profiles.await(), user.await().permissions.toSet()).also { state.value = it }
    }

    /** Watches as the profile, then reads the account again so every screen sees the new profile. */
    suspend fun select(profileId: Long, pin: String?): AccountSnapshot {
        api.selectProfile(profileId, pin)
        return refresh()
    }

    fun clear() {
        state.value = null
    }
}
