package com.kinora.tv.core.playback

import java.io.ByteArrayOutputStream

/** One PGS display set, its segments without the per segment PG headers, shown at timeUs. */
class SupDisplaySet(val timeUs: Long, val data: ByteArray) {
    /** Whether the set places any picture. One without a picture clears the screen. */
    val hasPictures: Boolean get() = data.size > OBJECT_COUNT_AT && data[OBJECT_COUNT_AT].toInt() != 0

    private companion object {
        /** The object count in the presentation segment, after the 3 byte type and length and 10 bytes of fields. */
        const val OBJECT_COUNT_AT = 13
    }
}

/**
 * Splits a .sup stream into display sets. Each segment in the file starts with a 13 byte
 * header of the PG magic, a 90 kHz presentation time, a decode time, the segment type and the
 * payload length. A display set runs from its presentation composition segment to its end
 * segment, and is kept as type, length and payload triples, the sample layout of PGS in
 * Matroska that Media3's PGS parser reads.
 */
object SupFile {
    private const val HEADER_BYTES = 13
    private const val MAGIC_P = 'P'.code
    private const val MAGIC_G = 'G'.code
    private const val PRESENTATION_SEGMENT = 0x16
    private const val END_SEGMENT = 0x80
    private const val CLOCK_HZ = 90_000L
    private const val MICROS = 1_000_000L

    fun isSup(header: ByteArray): Boolean = header.size >= 2 && header[0].toInt() == MAGIC_P && header[1].toInt() == MAGIC_G

    fun parse(bytes: ByteArray): List<SupDisplaySet> {
        val sets = mutableListOf<SupDisplaySet>()
        var current: ByteArrayOutputStream? = null
        var currentTimeUs = 0L
        var offset = 0
        while (offset + HEADER_BYTES <= bytes.size) {
            if (bytes[offset].toInt() != MAGIC_P || bytes[offset + 1].toInt() != MAGIC_G) break
            val pts = readUInt32(bytes, offset + 2)
            val type = bytes[offset + 10].toInt() and 0xFF
            val length = ((bytes[offset + 11].toInt() and 0xFF) shl 8) or (bytes[offset + 12].toInt() and 0xFF)
            val payloadStart = offset + HEADER_BYTES
            if (payloadStart + length > bytes.size) break
            if (type == PRESENTATION_SEGMENT || current == null) {
                current = ByteArrayOutputStream()
                currentTimeUs = pts * MICROS / CLOCK_HZ
            }
            current.write(type)
            current.write(length shr 8)
            current.write(length and 0xFF)
            current.write(bytes, payloadStart, length)
            if (type == END_SEGMENT) {
                sets += SupDisplaySet(currentTimeUs, current.toByteArray())
                current = null
            }
            offset = payloadStart + length
        }
        return sets
    }

    private fun readUInt32(bytes: ByteArray, at: Int): Long = ((bytes[at].toLong() and 0xFF) shl 24) or
        ((bytes[at + 1].toLong() and 0xFF) shl 16) or
        ((bytes[at + 2].toLong() and 0xFF) shl 8) or
        (bytes[at + 3].toLong() and 0xFF)
}
