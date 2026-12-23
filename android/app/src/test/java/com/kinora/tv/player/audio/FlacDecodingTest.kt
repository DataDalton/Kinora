package com.kinora.tv.player.audio

import android.app.Application
import android.media.MediaCodec
import android.media.MediaFormat
import androidx.annotation.OptIn
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.mediacodec.MediaCodecAdapter
import java.lang.reflect.Proxy
import java.nio.ByteBuffer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@OptIn(UnstableApi::class)
@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class, sdk = [36])
class FlacDecodingTest {
    private fun roomFor(mime: String, channels: Int, given: Int? = null): MediaFormat {
        val format = MediaFormat.createAudioFormat(mime, 48_000, channels)
        given?.let { format.setInteger(MediaFormat.KEY_MAX_INPUT_SIZE, it) }
        FlacDecoding.makeRoom(format)
        return format
    }

    @Test
    fun aSurroundTrackGetsRoomForAFrameThatDidNotCompress() {
        val longestFrame = 4608 * 6 * 3
        assertTrue(roomFor(MediaFormat.MIMETYPE_AUDIO_FLAC, 6).getInteger(MediaFormat.KEY_MAX_INPUT_SIZE) > longestFrame)
    }

    @Test
    fun aSmallerSizeIsRaisedAndALargerOneStays() {
        val needed = flacInputBytes(channels = 6, sampleRate = 48_000)
        assertEquals(needed, roomFor(MediaFormat.MIMETYPE_AUDIO_FLAC, 6, given = 4096).getInteger(MediaFormat.KEY_MAX_INPUT_SIZE))
        assertEquals(needed * 2, roomFor(MediaFormat.MIMETYPE_AUDIO_FLAC, 6, given = needed * 2).getInteger(MediaFormat.KEY_MAX_INPUT_SIZE))
    }

    /** Queues the frame with this number the way ExoPlayer does, and returns the size the decoder got. */
    private fun queue(codec: MediaCodecAdapter, buffer: ByteBuffer, number: Int): Int {
        val frame = FRAMES.getValue(number)
        codec.getInputBuffer(0)
        buffer.clear()
        buffer.put(frame)
        codec.queueInputBuffer(0, 0, frame.size, 0L, 0)
        return queued.last()
    }

    private val queued = mutableListOf<Int>()

    @Test
    fun theCodecQueuesCorrectedFramesAndStartsOverAfterAFlush() {
        val buffer = ByteBuffer.allocateDirect(64)
        val calls = mutableListOf<String>()
        val inner = Proxy.newProxyInstance(javaClass.classLoader, arrayOf(MediaCodecAdapter::class.java)) { _, method, arguments ->
            calls += method.name
            when (method.name) {
                "getInputBuffer" -> buffer
                "queueInputBuffer" -> {
                    queued += arguments[2] as Int
                    null
                }
                "registerOnBufferAvailableListener" -> true
                else -> null
            }
        } as MediaCodecAdapter
        val codec = FlacCodec(inner)
        assertEquals(FRAMES.getValue(1).size, queue(codec, buffer, 1))
        assertEquals("the longer number is gone", FRAMES.getValue(1).size, queue(codec, buffer, 300))
        assertEquals(0, buffer.get(4).toInt())
        codec.flush()
        assertEquals(FRAMES.getValue(300).size, queue(codec, buffer, 300))
        codec.queueInputBuffer(0, 0, 0, 0L, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
        assertEquals(0, queued.last())
        val listener = MediaCodecAdapter.OnBufferAvailableListener::class.java
        assertTrue(codec.registerOnBufferAvailableListener(listener.cast(Proxy.newProxyInstance(listener.classLoader, arrayOf(listener)) { _, _, _ -> null })!!))
        assertTrue("flush reaches the decoder", "flush" in calls)
    }

    @Test
    fun otherFormatsKeepTheirSize() {
        assertFalse(roomFor(MediaFormat.MIMETYPE_AUDIO_AAC, 6).containsKey(MediaFormat.KEY_MAX_INPUT_SIZE))
    }

    private companion object {
        /** Whole FLAC frames by their number, with a few bytes for the sound. */
        val FRAMES = mapOf(
            1 to "fff8aa5c01b20102030405060708587d",
            300 to "fff8aa5cc4acf60102030405060708db5e",
        ).mapValues { (_, hex) -> hex.chunked(2).map { it.toInt(16).toByte() }.toByteArray() }
    }
}
