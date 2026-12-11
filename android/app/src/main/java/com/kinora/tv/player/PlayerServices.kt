package com.kinora.tv.player

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.compose.LifecycleStartEffect
import com.kinora.tv.KinoraApplication
import com.kinora.tv.core.KinoraClient
import com.kinora.tv.core.api.ApiTransport
import com.kinora.tv.core.api.ServerProvider
import com.kinora.tv.core.model.RemoteState
import com.kinora.tv.core.playback.AutoplayStreak
import com.kinora.tv.core.playback.PlaybackApi
import com.kinora.tv.core.remote.PresenceIdentity
import com.kinora.tv.core.remote.PresenceSource
import com.kinora.tv.core.remote.RemotePresence
import com.kinora.tv.core.remote.asPresenceTransport
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.asSharedFlow

/** The player's process wide objects, made on first use from the application's container. */
class PlayerServices private constructor(app: KinoraApplication) {
    val client: KinoraClient = app.container.client
    val playback = PlaybackApi(ApiTransport(client.signedInClient, ServerProvider { client.server.value }))
    val settings = PlayerSettings(app)
    val streak = AutoplayStreak()

    /** Runs progress reports and stop calls, which outlive the player screen that started them. */
    val reportScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    val presence = TvPresence(client, app.container.deviceName, CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate))

    companion object {
        @Volatile
        private var instance: PlayerServices? = null

        fun get(context: Context): PlayerServices = instance ?: synchronized(this) {
            instance ?: PlayerServices(context.applicationContext as KinoraApplication).also { instance = it }
        }
    }
}

/**
 * This TV as a play-on device of the account. The app claims it with an idle source while it
 * is on screen, so a phone can start something here, and the player claims it with a higher
 * priority while it plays. Claims made before [start] wait for it.
 */
class TvPresence(private val client: KinoraClient, private val deviceName: String, private val scope: CoroutineScope) {
    private var presence: RemotePresence? = null
    private val claims = mutableMapOf<PresenceSource, () -> Unit>()
    private val loads = MutableSharedFlow<PlayerRequest>(extraBufferCapacity = 1)

    /** Items a remote asked to play while no player is open. */
    val loadRequests: SharedFlow<PlayerRequest> = loads.asSharedFlow()

    /** The source that stands for the app while nothing plays. It answers load commands. */
    val idleSource = PresenceSource(PresenceSource.PRIORITY_IDLE, { RemoteState.IDLE }) { command ->
        val type = command.mediaType
        val id = command.mediaId
        if (command.command == "load" && type != null && id != null) loads.tryEmit(PlayerRequest(type, id, command.position))
    }

    /** Registers with the server once the device id is known. Call on the main thread. */
    suspend fun start() {
        if (presence != null) return
        val identity = PresenceIdentity(client.preferences.deviceId(), deviceName)
        val created = RemotePresence(identity, client.realtime.asPresenceTransport(), scope)
        presence = created
        created.start()
        claims.keys.toList().forEach { claims[it] = created.claim(it) }
    }

    fun stop() {
        presence?.stop()
        presence = null
        claims.keys.toList().forEach { claims[it] = {} }
    }

    /** Claims the device for the source. Returns the release function. */
    fun claim(source: PresenceSource): () -> Unit {
        claims[source] = presence?.claim(source) ?: {}
        return {
            claims.remove(source)?.invoke()
        }
    }

    fun notifyChanged(source: PresenceSource) {
        presence?.notifyChanged(source)
    }
}

/**
 * Registers this TV as a play-on device while the app is signed in and on screen, and opens
 * the player for items a remote asks to play while no player is open.
 */
@Composable
fun TvPresenceEffect(signedIn: Boolean, onLoad: (PlayerRequest) -> Unit) {
    val context = LocalContext.current
    val presence = remember { PlayerServices.get(context).presence }
    val load by rememberUpdatedState(onLoad)
    LaunchedEffect(signedIn) {
        if (signedIn) presence.start() else presence.stop()
    }
    LaunchedEffect(presence) { presence.loadRequests.collect { load(it) } }
    LifecycleStartEffect(presence) {
        val release = presence.claim(presence.idleSource)
        onStopOrDispose { release() }
    }
}
