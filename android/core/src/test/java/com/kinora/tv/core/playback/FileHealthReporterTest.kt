package com.kinora.tv.core.playback

import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Test
import java.io.IOException

@OptIn(ExperimentalCoroutinesApi::class)
class FileHealthReporterTest {
    @Test
    fun eachKindIsReportedOncePerSession() = runTest {
        val sent = mutableListOf<HealthReport>()
        val health = FileHealthReporter("s1", backgroundScope, { sent.add(it) })
        health.onProblem(FileHealthReporter.DECODE, 12.5, "ERROR_CODE_DECODING_FAILED")
        health.onProblem(FileHealthReporter.DECODE, 14.0, "again")
        health.onProblem(FileHealthReporter.SEGMENT, -1.0, "x".repeat(500))
        runCurrent()
        assertEquals(listOf(FileHealthReporter.DECODE, FileHealthReporter.SEGMENT), sent.map { it.kind })
        assertEquals(HealthReport("s1", "decode", "tv", 12.5, "ERROR_CODE_DECODING_FAILED"), sent[0])
        assertEquals(0.0, sent[1].position!!, 0.0)
        assertEquals(FileHealthReporter.DETAIL_MAX_CHARS, sent[1].detail!!.length)
    }

    @Test
    fun onlyLongBufferingOutsideSeeksIsAStall() = runTest {
        val sent = mutableListOf<HealthReport>()
        val health = FileHealthReporter("s2", backgroundScope, { sent.add(it) }, stallMillis = 1000)
        health.onBuffering { 30.0 }
        advanceTimeBy(900)
        health.onSettled()
        advanceTimeBy(2000)
        health.onSeeked()
        health.onBuffering { 40.0 }
        advanceTimeBy(2000)
        assertEquals(emptyList<HealthReport>(), sent)
        health.onSettled()
        health.onBuffering { 50.0 }
        advanceTimeBy(1001)
        runCurrent()
        assertEquals(listOf(HealthReport("s2", "stall", "tv", 50.0, "waited for data")), sent)
        health.onBuffering { 60.0 }
        advanceTimeBy(5000)
        assertEquals(1, sent.size)
    }

    @Test
    fun aLostReportAndAStoppedReporterSendNothingMore() = runTest {
        var attempts = 0
        val health = FileHealthReporter("s3", backgroundScope, {
            attempts++
            throw IOException("offline")
        })
        health.onProblem(FileHealthReporter.DECODE, 1.0, null)
        runCurrent()
        health.stop()
        health.onProblem(FileHealthReporter.SEGMENT, 1.0, null)
        health.onBuffering { 1.0 }
        advanceTimeBy(FileHealthReporter.STALL_REPORT_MILLIS * 2)
        assertEquals(1, attempts)
    }
}
