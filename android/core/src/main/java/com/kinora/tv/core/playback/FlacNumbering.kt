package com.kinora.tv.core.playback

/**
 * Hides jumps in the numbers of FLAC frames from Android's decoder. Every frame carries its
 * number. A stream converted in several runs, as happens after a skip, counts from zero again
 * in each run, so the numbers can jump ahead where two runs meet. The decoder takes that for
 * missing frames, tries to fill the gap with silence, and stops. A frame that jumps ahead gets
 * the number zero, which never looks like a gap. The sound in it stays as it is.
 */
class FlacNumbering {
    /** The highest number the next frame can have without looking like a gap, null before the first frame. */
    private var next: Long? = null

    /** The decoder was flushed, and takes any number for its next frame. */
    fun reset() {
        next = null
    }

    /**
     * Corrects the frame in the first size bytes of data and returns its new size, which is at
     * most a few bytes smaller. Null when the frame stays as it is, as does anything that is not
     * one whole frame.
     */
    fun correct(data: ByteArray, size: Int): Int? {
        val header = FlacHeader.read(data, size) ?: return null
        val expected = next
        if (expected == null || header.number <= expected) {
            next = header.number + header.step
            return null
        }
        if (crc16(data, size - FOOTER_BYTES) != data.short(size - FOOTER_BYTES)) return null
        next = header.step
        // The number takes one byte once it is zero, and the rest of the frame moves up behind it.
        val removed = header.numberBytes - 1
        data[NUMBER_OFFSET] = 0
        data.copyInto(data, NUMBER_OFFSET + 1, NUMBER_OFFSET + header.numberBytes, size)
        val crcOffset = header.bytes - removed - 1
        data[crcOffset] = crc8(data, crcOffset).toByte()
        val end = size - removed
        val crc = crc16(data, end - FOOTER_BYTES)
        data[end - FOOTER_BYTES] = (crc shr BYTE_BITS).toByte()
        data[end - 1] = crc.toByte()
        return end
    }

    /**
     * The start of a frame. number counts frames, or samples in a stream whose frames differ in
     * length, and step is how far it moves per frame. bytes is the length up to and with the
     * header's own checksum.
     */
    private class FlacHeader(val number: Long, val numberBytes: Int, val step: Long, val bytes: Int) {
        companion object {
            fun read(data: ByteArray, size: Int): FlacHeader? {
                if (size < SMALLEST_FRAME || data.byte(0) != SYNC || data.byte(1) and VARIABLE.inv() != SYNC_END) return null
                val first = data.byte(NUMBER_OFFSET)
                val ones = Integer.numberOfLeadingZeros(first.inv() shl INT_TOP_BYTE)
                if (ones == 1 || ones > LONGEST_NUMBER) return null
                val numberBytes = ones.coerceAtLeast(1)
                var number = (first and (0xFF shr (ones + 1).coerceAtMost(BYTE_BITS))).toLong()
                for (index in 1 until numberBytes) number = (number shl CONTINUED_BITS) or (data.byte(NUMBER_OFFSET + index) and 0x3F).toLong()

                val lengthCode = data.byte(2) shr 4
                val rateCode = data.byte(2) and 0xF
                val lengthOffset = NUMBER_OFFSET + numberBytes
                val lengthBytes = if (lengthCode == LENGTH_IN_8_BITS) 1 else if (lengthCode == LENGTH_IN_16_BITS) 2 else 0
                val rateBytes = if (rateCode == RATE_IN_8_BITS) 1 else if (rateCode in RATE_IN_16_BITS) 2 else 0
                val crcOffset = lengthOffset + lengthBytes + rateBytes
                if (crcOffset + 1 + FOOTER_BYTES >= size || crc8(data, crcOffset) != data.byte(crcOffset)) return null

                val samples = when (lengthCode) {
                    0 -> return null
                    1 -> 192
                    in 2..5 -> 576 shl (lengthCode - 2)
                    LENGTH_IN_8_BITS -> data.byte(lengthOffset) + 1
                    LENGTH_IN_16_BITS -> data.short(lengthOffset) + 1
                    else -> 256 shl (lengthCode - 8)
                }
                val step = if (data.byte(1) and VARIABLE != 0) samples.toLong() else 1L
                return FlacHeader(number, numberBytes, step, crcOffset + 1)
            }
        }
    }

    private companion object {
        const val SYNC = 0xFF
        const val SYNC_END = 0xF8

        /** Set in the second byte when frames differ in length. */
        const val VARIABLE = 1
        const val NUMBER_OFFSET = 4
        const val LONGEST_NUMBER = 7
        const val CONTINUED_BITS = 6
        const val INT_TOP_BYTE = 24
        const val BYTE_BITS = 8
        const val FOOTER_BYTES = 2
        const val SMALLEST_FRAME = 10
        const val LENGTH_IN_8_BITS = 6
        const val LENGTH_IN_16_BITS = 7
        const val RATE_IN_8_BITS = 12
        val RATE_IN_16_BITS = 13..14

        val CRC8 = IntArray(256) { start ->
            (0 until BYTE_BITS).fold(start) { crc, _ -> if (crc and 0x80 != 0) (crc shl 1 xor 0x07) and 0xFF else crc shl 1 }
        }
        val CRC16 = IntArray(256) { start ->
            (0 until BYTE_BITS).fold(start shl BYTE_BITS) { crc, _ -> if (crc and 0x8000 != 0) (crc shl 1 xor 0x8005) and 0xFFFF else crc shl 1 }
        }

        fun ByteArray.byte(index: Int): Int = this[index].toInt() and 0xFF

        fun ByteArray.short(index: Int): Int = (byte(index) shl BYTE_BITS) or byte(index + 1)

        fun crc8(data: ByteArray, end: Int): Int {
            var crc = 0
            for (index in 0 until end) crc = CRC8[crc xor data.byte(index)]
            return crc
        }

        fun crc16(data: ByteArray, end: Int): Int {
            var crc = 0
            for (index in 0 until end) crc = (crc shl BYTE_BITS and 0xFFFF) xor CRC16[(crc shr BYTE_BITS) xor data.byte(index)]
            return crc
        }
    }
}
