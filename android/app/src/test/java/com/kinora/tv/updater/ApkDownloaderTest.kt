package com.kinora.tv.updater

import kotlinx.coroutines.runBlocking
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import okhttp3.OkHttpClient
import okio.Buffer
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.security.MessageDigest
import kotlin.random.Random

class ApkDownloaderTest {
    @get:Rule
    val temp = TemporaryFolder()

    private val server = MockWebServer().apply { start() }
    private val apk = Random(7).nextBytes(300_000)
    private val apkSha = MessageDigest.getInstance("SHA-256").digest(apk).joinToString("") { "%02x".format(it) }

    @After
    fun close() = server.close()

    private fun release(sha256: String? = apkSha, version: String = "1.4.0") = AppRelease(
        version = version,
        name = null,
        notes = null,
        releaseUrl = null,
        fileName = "kinora-tv-$version.apk",
        downloadUrl = server.url("/kinora-tv-$version.apk"),
        size = apk.size.toLong(),
        sha256 = sha256,
        origin = ReleaseOrigin.GitHub,
    )

    private fun serveApk(bytes: ByteArray = apk) = server.enqueue(MockResponse.Builder().body(Buffer().write(bytes)).build())

    private fun downloader(directory: File = temp.root.resolve("updates")) = ApkDownloader(OkHttpClient(), directory)

    @Test
    fun downloadsAndVerifiesWithProgress() = runBlocking {
        serveApk()
        val progress = mutableListOf<Pair<Long, Long?>>()
        val file = downloader().download(release()) { bytes, total -> progress += bytes to total }

        assertArrayEquals(apk, file.readBytes())
        assertEquals("kinora-tv-1.4.0.apk", file.name)
        assertEquals(apk.size.toLong() to apk.size.toLong(), progress.last())
        assertTrue(progress.size > 10)
        assertTrue(progress.zipWithNext().all { (a, b) -> b.first > a.first })
        assertTrue(downloader().isVerified(file, apkSha))
    }

    @Test
    fun aMismatchedDownloadIsDeleted() = runBlocking {
        serveApk(apk.copyOf().also { it[1000] = (it[1000] + 1).toByte() })
        val directory = temp.root.resolve("updates")
        try {
            downloader(directory).download(release())
            throw AssertionError("Expected a checksum mismatch")
        } catch (error: ChecksumMismatchException) {
            assertEquals(apkSha, error.expected)
        }
        assertEquals(emptyList<String>(), directory.list()!!.toList())
    }

    @Test
    fun aReleaseWithoutDigestIsNeverDownloaded() = runBlocking {
        try {
            downloader().download(release(sha256 = null))
            throw AssertionError("Expected the unverified release to be refused")
        } catch (_: UnverifiedReleaseException) {
        }
        assertEquals(0, server.requestCount)
    }

    @Test
    fun aFailedRequestLeavesNoFile() = runBlocking {
        server.enqueue(MockResponse.Builder().code(404).build())
        val directory = temp.root.resolve("updates")
        try {
            downloader(directory).download(release())
            throw AssertionError("Expected the download to fail")
        } catch (_: java.io.IOException) {
        }
        assertEquals(emptyList<String>(), directory.list()!!.toList())
    }

    @Test
    fun onlyTheLatestDownloadIsKept() = runBlocking {
        val directory = temp.root.resolve("updates").apply { mkdirs() }
        File(directory, "kinora-tv-1.3.0.apk").writeBytes(byteArrayOf(1, 2, 3))
        File(directory, "kinora-tv-1.3.5.apk.part").writeBytes(byteArrayOf(4))
        serveApk()
        val file = downloader(directory).download(release())
        assertEquals(listOf(file.name), directory.list()!!.toList())
    }

    @Test
    fun aVerifiedCopyIsReusedWithoutDownloading() = runBlocking {
        serveApk()
        val first = downloader().download(release())
        val second = downloader().download(release())
        assertEquals(first, second)
        assertEquals(1, server.requestCount)
    }

    @Test
    fun aChangedFileFailsTheCheckBeforeInstall() = runBlocking {
        serveApk()
        val file = downloader().download(release())
        file.appendBytes(byteArrayOf(0))
        assertFalse(downloader().isVerified(file, apkSha))
        assertFalse(downloader().isVerified(file, null))
    }

    @Test
    fun theDigestMatchesAKnownValue() {
        val file = temp.newFile().apply { writeText("abc") }
        assertEquals("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", ApkDownloader.sha256Of(file))
    }
}
