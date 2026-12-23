package com.kinora.tv.player.audio

import android.media.MediaFormat
import androidx.annotation.OptIn
import androidx.media3.common.util.ThrowingRunnable
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.mediacodec.MediaCodecAdapter
import com.kinora.tv.core.playback.FlacNumbering
import java.nio.ByteBuffer

private const val BYTES_PER_SAMPLE = 3

// Encoders keep a frame under this part of a second.
private const val FRAMES_PER_SECOND = 8

/** The size of the largest FLAC frame to expect, one of 24 bit samples that did not compress at all. */
fun flacInputBytes(channels: Int, sampleRate: Int): Int = channels * BYTES_PER_SAMPLE * (sampleRate / FRAMES_PER_SECOND)

/**
 * Opens FLAC decoders so surround tracks and streams converted in several runs play. The usual
 * input buffer is too small for the largest frame of a surround track, so a larger one is asked
 * for, and [FlacCodec] corrects the frame numbers. Other formats open as they are.
 */
@OptIn(UnstableApi::class)
class FlacDecoding(private val codecs: MediaCodecAdapter.Factory) : MediaCodecAdapter.Factory {
    override fun createAdapter(configuration: MediaCodecAdapter.Configuration): MediaCodecAdapter {
        if (!isFlac(configuration.mediaFormat)) return codecs.createAdapter(configuration)
        makeRoom(configuration.mediaFormat)
        return FlacCodec(codecs.createAdapter(configuration))
    }

    companion object {
        private fun isFlac(format: MediaFormat) = format.getString(MediaFormat.KEY_MIME) == MediaFormat.MIMETYPE_AUDIO_FLAC

        fun makeRoom(format: MediaFormat) {
            if (!isFlac(format)) return
            val needed = flacInputBytes(
                format.getInteger(MediaFormat.KEY_CHANNEL_COUNT),
                format.getInteger(MediaFormat.KEY_SAMPLE_RATE),
            )
            val key = MediaFormat.KEY_MAX_INPUT_SIZE
            if (!format.containsKey(key) || format.getInteger(key) < needed) format.setInteger(key, needed)
        }
    }
}

/** A FLAC decoder whose frames go through [FlacNumbering] first. */
@OptIn(UnstableApi::class)
class FlacCodec(private val codec: MediaCodecAdapter) : MediaCodecAdapter by codec {
    private val numbering = FlacNumbering()
    private var frame = ByteArray(0)

    /** The buffer handed out last, which ExoPlayer fills and queues before it asks for another. */
    private var input: ByteBuffer? = null

    override fun getInputBuffer(index: Int): ByteBuffer? = codec.getInputBuffer(index).also { input = it }

    override fun queueInputBuffer(index: Int, offset: Int, size: Int, presentationTimeUs: Long, flags: Int) {
        val corrected = if (size > 0) correct(offset, size) else size
        codec.queueInputBuffer(index, offset, corrected, presentationTimeUs, flags)
    }

    private fun correct(offset: Int, size: Int): Int {
        val buffer = input?.duplicate() ?: return size
        if (frame.size < size) frame = ByteArray(size)
        buffer.limit(offset + size).position(offset)
        buffer.get(frame, 0, size)
        val corrected = numbering.correct(frame, size) ?: return size
        buffer.position(offset)
        buffer.put(frame, 0, corrected)
        return corrected
    }

    override fun flush() {
        numbering.reset()
        codec.flush()
    }

    // Kotlin delegation leaves out the methods Java gives a default body.
    override fun <E : Exception> useBuffer(runnable: ThrowingRunnable<E>) = codec.useBuffer(runnable)

    override fun registerOnBufferAvailableListener(listener: MediaCodecAdapter.OnBufferAvailableListener): Boolean =
        codec.registerOnBufferAvailableListener(listener)
}
