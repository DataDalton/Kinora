package com.kinora.tv.core.auth

import com.kinora.tv.core.api.ApiException
import com.kinora.tv.core.model.TokenPair
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.io.IOException

/** Exchanges a refresh token for a new pair. Throws ApiException when the server refuses it. */
fun interface TokenRefresher {
    suspend fun refresh(refreshToken: String): TokenPair
}

/**
 * Holds the signed-in token pair and replaces it when the access token expires. One refresh
 * runs at a time, and every request that failed with the same expired token waits for it and
 * then uses its result, the way the web client shares one refresh.
 */
class SessionManager(private val store: TokenStore, private val refresher: TokenRefresher) {
    private val mutex = Mutex()
    private val tokenState = MutableStateFlow<TokenPair?>(null)
    private val signedOutEvents = MutableSharedFlow<Unit>(extraBufferCapacity = 1)

    val tokens: StateFlow<TokenPair?> = tokenState.asStateFlow()

    /** Fires when the server refused the refresh token, so the app returns to sign-in. */
    val signedOut: SharedFlow<Unit> = signedOutEvents.asSharedFlow()

    val isSignedIn: Boolean get() = tokenState.value != null

    /** Reads the stored pair. Call once at start before any request. */
    suspend fun load() {
        tokenState.value = store.read()
    }

    fun accessToken(): String? = tokenState.value?.accessToken

    fun refreshToken(): String? = tokenState.value?.refreshToken

    suspend fun signIn(tokens: TokenPair) = mutex.withLock {
        store.write(tokens)
        tokenState.value = tokens
    }

    /** Forgets the tokens on this device without telling the server. */
    suspend fun clear() = mutex.withLock {
        store.write(null)
        tokenState.value = null
    }

    /**
     * A working access token after the server refused failedAccessToken. When another refresh
     * already replaced that token, the newer one is returned without asking the server again.
     * Null when there is no session, the server refused the refresh token, or it could not be reached.
     */
    suspend fun refresh(failedAccessToken: String?): String? = mutex.withLock {
        val current = tokenState.value ?: return@withLock null
        if (failedAccessToken != null && current.accessToken != failedAccessToken) {
            return@withLock current.accessToken
        }
        try {
            val fresh = refresher.refresh(current.refreshToken)
            store.write(fresh)
            tokenState.value = fresh
            fresh.accessToken
        } catch (error: ApiException) {
            if (error.status == 401 || error.status == 403) {
                store.write(null)
                tokenState.value = null
                signedOutEvents.tryEmit(Unit)
            }
            null
        } catch (_: IOException) {
            null
        }
    }
}
