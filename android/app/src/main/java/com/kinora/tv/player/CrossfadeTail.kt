package com.kinora.tv.player

import android.content.Context
import androidx.annotation.OptIn
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.DataSource
import androidx.media3.exoplayer.DefaultRenderersFactory
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.audio.AudioSink
import androidx.media3.exoplayer.audio.DefaultAudioSink
import androidx.media3.exoplayer.mediacodec.MediaCodecAdapter
import com.kinora.tv.core.model.PlaybackSession
import com.kinora.tv.core.music.GainPlan
import com.kinora.tv.player.audio.FlacDecoding
import com.kinora.tv.player.audio.SoundAudioProcessor
import com.kinora.tv.player.audio.SoundConfig
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import okhttp3.HttpUrl

/**
 * The end of a song while the next one fades in, for music crossfade. The main player moves on
 * to the next song, and this second player plays the rest of the finished one from where it
 * was, fading out over the crossfade and releasing itself at the end. It has its own
 * ReplayGain and sound settings, so the song sounds the same while it fades.
 */
@OptIn(UnstableApi::class)
class CrossfadeTail(
    context: Context,
    private val scope: CoroutineScope,
    session: PlaybackSession,
    server: HttpUrl,
    dataSources: DataSource.Factory,
    positionMs: Long,
    plan: GainPlan,
    sound: SoundConfig,
    private val startVolume: Float,
    private val seconds: Double,
    private val onDone: () -> Unit,
) {
    private val player: ExoPlayer
    private var job: Job? = null

    init {
        val gain = GainAudioProcessor().also { it.setPlan(plan) }
        val processor = SoundAudioProcessor().also { it.setConfig(sound) }
        val renderers = object : DefaultRenderersFactory(context) {
            override fun getCodecAdapterFactory(): MediaCodecAdapter.Factory = FlacDecoding(super.getCodecAdapterFactory())

            override fun buildAudioSink(
                context: Context,
                enableFloatOutput: Boolean,
                enableAudioTrackPlaybackParams: Boolean,
            ): AudioSink = DefaultAudioSink.Builder(context).setEnableFloatOutput(false).setAudioProcessors(arrayOf(gain, processor)).build()
        }
        val attributes = AudioAttributes.Builder().setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_MUSIC).build()
        // The tail never takes audio focus, which the main player holds.
        player = ExoPlayer.Builder(context, renderers).setAudioAttributes(attributes, false).build()
        player.volume = startVolume
        player.setMediaSource(StreamSources.build(session, server, dataSources), positionMs)
        player.prepare()
        player.play()
        job = scope.launch { fade() }
    }

    private suspend fun fade() {
        val steps = (seconds * 1000 / STEP_MILLIS).toInt().coerceAtLeast(1)
        for (step in 1..steps) {
            if (!scope.isActive) break
            delay(STEP_MILLIS)
            player.volume = startVolume * Crossfade.fadeOut(step.toDouble() / steps)
        }
        release()
    }

    /** Stops the tail at once, such as when the viewer pauses or leaves the player. */
    fun release() {
        if (released) return
        released = true
        job?.cancel()
        job = null
        player.release()
        onDone()
    }

    private var released = false

    private companion object {
        const val STEP_MILLIS = 50L
    }
}

/** The volume curves of a crossfade, equal power so the loudness holds through the overlap. */
object Crossfade {
    /** The share of the volume of the incoming song at progress, from 0 to 1. */
    fun fadeIn(progress: Double): Float = kotlin.math.sin(progress.coerceIn(0.0, 1.0) * Math.PI / 2).toFloat()

    /** The share of the volume of the outgoing song at progress, from 0 to 1. */
    fun fadeOut(progress: Double): Float = kotlin.math.cos(progress.coerceIn(0.0, 1.0) * Math.PI / 2).toFloat()
}
