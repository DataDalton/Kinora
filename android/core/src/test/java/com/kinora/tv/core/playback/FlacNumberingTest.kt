package com.kinora.tv.core.playback

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test

class FlacNumberingTest {
    private val numbering = FlacNumbering()
    private val sound = ByteArray(40) { (it * 7).toByte() }

    /** A frame with its checksums worked out bit by bit. lengthCode 10 is 1024 samples, 12 is 4096. */
    private fun frame(number: Long, variable: Boolean = false, lengthCode: Int = 10): ByteArray {
        val head = byteArrayOf(0xFF.toByte(), if (variable) 0xF9.toByte() else 0xF8.toByte(), (lengthCode shl 4 or 0xA).toByte(), 0x5C) +
            coded(number)
        val body = head + crc(head, 8, 0x07).toByte() + sound
        val end = crc(body, 16, 0x8005)
        return body + (end shr 8).toByte() + end.toByte()
    }

    private fun coded(number: Long): ByteArray {
        if (number < 0x80) return byteArrayOf(number.toByte())
        var bytes = 2
        while (number >= 1L shl (5 * bytes + 1)) bytes++
        val first = (0xFF shl (8 - bytes)) or (number shr (6 * (bytes - 1))).toInt()
        return ByteArray(bytes) { if (it == 0) first.toByte() else (0x80 or (number shr (6 * (bytes - 1 - it))).toInt().and(0x3F)).toByte() }
    }

    private fun crc(data: ByteArray, bits: Int, polynomial: Int): Int {
        var crc = 0
        for (byte in data) {
            crc = crc xor ((byte.toInt() and 0xFF) shl (bits - 8))
            repeat(8) { crc = if (crc shr (bits - 1) and 1 == 1) (crc shl 1 xor polynomial) and ((1 shl bits) - 1) else crc shl 1 }
        }
        return crc
    }

    private fun correct(frame: ByteArray): ByteArray? {
        val data = frame.copyOf(frame.size + 5)
        return numbering.correct(data, frame.size)?.let { data.copyOf(it) }
    }

    @Test
    fun framesInOrderStayAsTheyAre() {
        for (number in 126L..130L) assertNull(correct(frame(number)))
    }

    @Test
    fun aJumpAheadIsHiddenForTheRestOfTheRun() {
        assertNull(correct(frame(4395)))
        for (number in listOf(7328L, 7329L, 70_000L, 3_000_000L)) assertArrayEquals(frame(0), correct(frame(number)))
    }

    @Test
    fun aJumpWithinShortNumbersIsHiddenToo() {
        assertNull(correct(frame(3)))
        assertArrayEquals(frame(0), correct(frame(90)))
    }

    @Test
    fun aRunThatStartsOverPlaysAsItIs() {
        assertNull(correct(frame(2437)))
        assertNull(correct(frame(0)))
        assertNull(correct(frame(1)))
    }

    @Test
    fun aFlushTakesAnyNumber() {
        assertNull(correct(frame(10)))
        numbering.reset()
        assertNull(correct(frame(5000)))
        assertNull(correct(frame(5001)))
    }

    @Test
    fun framesCountedInSamplesMoveByTheirLength() {
        assertNull(correct(frame(0, variable = true)))
        assertNull(correct(frame(1024, variable = true, lengthCode = 12)))
        assertNull(correct(frame(5120, variable = true)))
        assertArrayEquals(frame(0, variable = true), correct(frame(9000, variable = true)))
    }

    @Test
    fun damagedOrForeignDataIsLeftAlone() {
        assertNull(correct(frame(1)))
        val damaged = frame(500).also { it[20] = (it[20] + 1).toByte() }
        assertNull(correct(damaged))
        assertNull(correct(ByteArray(64)))
        assertNull(correct(ByteArray(3)))
        assertNotNull(correct(frame(500)))
    }

    @Test
    fun theLargestNumberIsRead() {
        assertNull(correct(frame(0, variable = true)))
        assertEquals(frame(0, variable = true).size, correct(frame((1L shl 36) - 1, variable = true))?.size)
    }
}
