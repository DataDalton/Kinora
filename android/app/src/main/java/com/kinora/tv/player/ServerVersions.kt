package com.kinora.tv.player

import android.content.Context
import com.kinora.tv.core.model.PlaybackVersions
import com.kinora.tv.ui.detail.VersionSource
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/** The server's versions of an item for this TV, read with the same capabilities a session sends. */
class ServerVersions(context: Context) : VersionSource {
    private val app = context.applicationContext

    override suspend fun versions(mediaType: String, mediaId: Long): PlaybackVersions {
        val capabilities = withContext(Dispatchers.Default) { DeviceProbe.capabilities(app) }
        return PlayerServices.get(app).playback.versions(mediaType, mediaId, capabilities)
    }

    override suspend fun choose(mediaType: String, mediaId: Long, fileId: Long?) {
        PlayerServices.get(app).playback.saveVersionChoice(mediaType, mediaId, fileId)
    }
}
