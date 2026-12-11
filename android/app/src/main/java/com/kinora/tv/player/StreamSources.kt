package com.kinora.tv.player

import androidx.annotation.OptIn
import androidx.media3.common.MediaItem
import androidx.media3.common.MimeTypes
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.DataSource
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.exoplayer.source.MediaSource
import com.kinora.tv.core.model.PlaybackSession
import com.kinora.tv.core.playback.resolveServerLink
import okhttp3.HttpUrl

/**
 * The media source of a session, the stream as a file or as HLS. Subtitles load beside it
 * through [SubtitleLoader] and draw in [SubtitleOverlay], which applies each track's delay.
 */
@OptIn(UnstableApi::class)
object StreamSources {
    fun build(session: PlaybackSession, server: HttpUrl, dataSources: DataSource.Factory): MediaSource {
        val streamUri = resolveServerLink(server, session.streamUrl)?.toString() ?: session.streamUrl
        val item = MediaItem.Builder()
            .setUri(streamUri)
            .setMediaId(session.playSessionId)
            .setMimeType(if (session.isHls) MimeTypes.APPLICATION_M3U8 else null)
            .build()
        return DefaultMediaSourceFactory(dataSources).createMediaSource(item)
    }
}
