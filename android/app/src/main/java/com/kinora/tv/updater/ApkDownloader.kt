package com.kinora.tv.updater

import com.kinora.tv.core.api.ApiException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.File
import java.io.IOException
import java.security.MessageDigest

/** The release publishes no SHA-256 for its APK, so the APK cannot be checked and is not downloaded. */
class UnverifiedReleaseException : IOException("The release publishes no checksum for its APK")

/** The downloaded APK does not match the SHA-256 the release publishes. The file is deleted. */
class ChecksumMismatchException(val expected: String, val actual: String) :
    IOException("The downloaded APK has SHA-256 $actual where the release publishes $expected")

/**
 * Downloads release APKs into one folder of app storage and checks each against its published
 * SHA-256. The folder holds at most the latest download, every other file is removed first.
 */
class ApkDownloader(private val client: OkHttpClient, private val directory: File) {
    /**
     * The verified APK of the release, downloaded unless a verified copy is already there.
     * onProgress receives the bytes written and the total when the server sends one.
     * Throws UnverifiedReleaseException without a published digest and ChecksumMismatchException
     * when the file does not match it.
     */
    suspend fun download(release: AppRelease, onProgress: (Long, Long?) -> Unit = { _, _ -> }): File = withContext(Dispatchers.IO) {
        val expected = release.sha256 ?: throw UnverifiedReleaseException()
        val target = fileFor(release)
        clear(keep = target)
        if (target.isFile && sha256Of(target) == expected) return@withContext target
        target.delete()

        val partial = File(directory, target.name + PARTIAL_SUFFIX)
        val digest = MessageDigest.getInstance("SHA-256")
        val request = Request.Builder().url(release.downloadUrl).header("Accept", "application/octet-stream").build()
        try {
            client.newCall(request).execute().use { response ->
                if (!response.isSuccessful) throw ApiException(response.code, null)
                val body = response.body
                val total = body.contentLength().takeIf { it > 0 } ?: release.size
                var written = 0L
                var reported = -1L
                body.byteStream().use { input ->
                    partial.outputStream().use { output ->
                        val buffer = ByteArray(BUFFER_BYTES)
                        while (true) {
                            ensureActive()
                            val count = input.read(buffer)
                            if (count < 0) break
                            output.write(buffer, 0, count)
                            digest.update(buffer, 0, count)
                            written += count
                            // Reports about every percent, or every buffer when the total is unknown.
                            if (total == null || written - reported >= total / PROGRESS_STEPS || written == total) {
                                reported = written
                                onProgress(written, total)
                            }
                        }
                    }
                }
            }
            val actual = digest.digest().toHex()
            if (actual != expected) throw ChecksumMismatchException(expected, actual)
            if (!partial.renameTo(target)) throw IOException("The downloaded APK could not be saved")
            target
        } finally {
            partial.delete()
        }
    }

    /** True when the file exists and matches the digest. Checked again right before installing. */
    fun isVerified(file: File, expectedSha256: String?): Boolean =
        expectedSha256 != null && file.isFile && sha256Of(file) == expectedSha256.lowercase()

    /** Removes every download except keep. */
    fun clear(keep: File? = null) {
        directory.mkdirs()
        directory.listFiles()?.forEach { if (it != keep) it.deleteRecursively() }
    }

    /** The file a release downloads to, named after its version. */
    fun fileFor(release: AppRelease): File {
        val safeVersion = release.version.replace(Regex("[^0-9A-Za-z.+-]"), "_")
        return File(directory, "kinora-tv-$safeVersion.apk")
    }

    companion object {
        private const val BUFFER_BYTES = 64 * 1024
        private const val PROGRESS_STEPS = 100
        private const val PARTIAL_SUFFIX = ".part"

        fun sha256Of(file: File): String {
            val digest = MessageDigest.getInstance("SHA-256")
            file.inputStream().use { input ->
                val buffer = ByteArray(BUFFER_BYTES)
                while (true) {
                    val count = input.read(buffer)
                    if (count < 0) break
                    digest.update(buffer, 0, count)
                }
            }
            return digest.digest().toHex()
        }

        private const val HEX_DIGITS = "0123456789abcdef"

        private fun ByteArray.toHex(): String = buildString(size * 2) {
            for (byte in this@toHex) {
                val value = byte.toInt() and 0xFF
                append(HEX_DIGITS[value ushr 4])
                append(HEX_DIGITS[value and 0x0F])
            }
        }
    }
}
