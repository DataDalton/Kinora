package com.kinora.tv.player

import androidx.media3.common.PlaybackException
import com.kinora.tv.core.playback.FileHealthReporter
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class FileHealthKindsTest {
    @Test
    fun errorsTheFileMayCauseHaveAKind() {
        assertEquals(FileHealthReporter.DECODE, FileHealthKinds.of(PlaybackException.ERROR_CODE_DECODING_FAILED, null))
        assertEquals(FileHealthReporter.SEGMENT, FileHealthKinds.of(PlaybackException.ERROR_CODE_PARSING_CONTAINER_MALFORMED, null))
        assertEquals(FileHealthReporter.SEGMENT, FileHealthKinds.of(PlaybackException.ERROR_CODE_IO_BAD_HTTP_STATUS, 500))
    }

    @Test
    fun networkTroubleAndMissingCodecsHaveNone() {
        assertNull(FileHealthKinds.of(PlaybackException.ERROR_CODE_IO_BAD_HTTP_STATUS, 410))
        assertNull(FileHealthKinds.of(PlaybackException.ERROR_CODE_IO_BAD_HTTP_STATUS, null))
        assertNull(FileHealthKinds.of(PlaybackException.ERROR_CODE_IO_NETWORK_CONNECTION_FAILED, null))
        assertNull(FileHealthKinds.of(PlaybackException.ERROR_CODE_DECODING_FORMAT_UNSUPPORTED, null))
        assertNull(FileHealthKinds.of(PlaybackException.ERROR_CODE_DECODER_INIT_FAILED, null))
    }
}
