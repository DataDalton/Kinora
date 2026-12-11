package com.kinora.tv.updater

import com.kinora.tv.core.api.ApiTransport
import com.kinora.tv.core.api.ServerProvider
import kotlinx.coroutines.runBlocking
import mockwebserver3.Dispatcher
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import mockwebserver3.RecordedRequest
import okhttp3.HttpUrl
import okhttp3.OkHttpClient
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException
import java.util.concurrent.ConcurrentLinkedQueue

class ReleaseSourcesTest {
    private val apkSha = "a".repeat(64)
    private val fileSha = "b".repeat(64)

    /** Answers by path, records every request and answers 404 for anything else. */
    private class RoutedServer : AutoCloseable {
        val server = MockWebServer()
        val routes = mutableMapOf<String, MockResponse>()
        val paths = ConcurrentLinkedQueue<String>()

        init {
            server.dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse {
                    paths += request.url.encodedPath
                    return routes[request.url.encodedPath] ?: MockResponse.Builder().code(404).body("""{"detail":"Not Found"}""").build()
                }
            }
            server.start()
        }

        fun on(path: String, body: String, code: Int = 200) {
            routes[path] = MockResponse.Builder().code(code).body(body).build()
        }

        val root: HttpUrl get() = server.url("/")

        override fun close() = server.close()
    }

    private val kinora = RoutedServer()
    private val github = RoutedServer()
    private val client = OkHttpClient()

    @After
    fun closeServers() {
        kinora.close()
        github.close()
    }

    private fun serverSource(provider: ServerProvider = ServerProvider { kinora.root }) =
        ServerReleaseSource(ApiTransport(client, provider), provider)

    private fun gitHubSource() = GitHubReleaseSource(client, "owner/repo", github.root, allowPlainHttp = true)

    private fun checker() = ReleaseChecker(serverSource(), gitHubSource())

    private fun serverRelease(
        version: String = "1.4.0",
        sha256: String? = apkSha,
        downloadUrl: String = "https://github.com/o/r/a.apk",
    ): String =
        """
        {"repository":"owner/repo","releasesUrl":"https://github.com/owner/repo/releases","available":true,
         "version":"$version","tagName":"v$version","name":"Kinora $version","publishedAt":"2026-11-30T10:00:00Z",
         "releaseUrl":"https://github.com/owner/repo/releases/tag/v$version","fileName":"kinora-tv-$version.apk",
         "downloadUrl":"$downloadUrl","size":1234,"sha256":${sha256?.let { "\"$it\"" } ?: "null"},
         "notes":"Notes","qrCode":null,"shortPath":"/tv","checkedAt":"2026-11-30T10:00:00Z"}
        """.trimIndent()

    private fun gitHubRelease(version: String = "1.4.0", digest: String? = "sha256:$apkSha", extraAssets: String = ""): String {
        val base = github.root.toString().trimEnd('/')
        val digestField = digest?.let { ""","digest":"$it"""" } ?: ""
        return """
            {"tag_name":"v$version","name":"Kinora v$version","body":"GitHub notes","html_url":"https://github.com/owner/repo/releases/tag/v$version",
             "draft":false,"prerelease":false,"assets":[
               {"name":"kinora-tv-$version-debug.apk","browser_download_url":"$base/dl/debug.apk","size":99},
               {"name":"kinora-tv-$version.apk","browser_download_url":"$base/dl/kinora-tv-$version.apk","size":1234$digestField}
               $extraAssets
             ]}
        """.trimIndent()
    }

    @Test
    fun theKinoraServerAnswersFirst() = runBlocking {
        kinora.on("/api/v1/apps/android", serverRelease())
        github.on("/repos/owner/repo/releases/latest", gitHubRelease(version = "9.9.9"))

        val release = checker().latest()!!

        assertEquals(ReleaseOrigin.Server, release.origin)
        assertEquals("1.4.0", release.version)
        assertEquals(apkSha, release.sha256)
        assertEquals("kinora-tv-1.4.0.apk", release.fileName)
        assertTrue(github.paths.isEmpty())
    }

    @Test
    fun gitHubAnswersWhenTheServerFails() = runBlocking {
        kinora.on("/api/v1/apps/android", """{"detail":"GitHub could not be reached"}""", code = 502)
        github.on("/repos/owner/repo/releases/latest", gitHubRelease())

        val release = checker().latest()!!

        assertEquals(ReleaseOrigin.GitHub, release.origin)
        assertEquals("1.4.0", release.version)
        assertEquals("GitHub notes", release.notes)
        // The signed release APK wins over the debug build.
        assertEquals("kinora-tv-1.4.0.apk", release.fileName)
        assertEquals(apkSha, release.sha256)
    }

    @Test
    fun gitHubAnswersForAServerWithoutTheAppsRoute() = runBlocking {
        github.on("/repos/owner/repo/releases/latest", gitHubRelease())
        assertEquals(ReleaseOrigin.GitHub, checker().latest()!!.origin)
        assertEquals(listOf("/api/v1/apps/android"), kinora.paths.toList())
    }

    @Test
    fun gitHubAnswersBeforeAServerIsSetUp() = runBlocking {
        github.on("/repos/owner/repo/releases/latest", gitHubRelease())
        val release = ReleaseChecker(serverSource(ServerProvider { null }), gitHubSource()).latest()!!
        assertEquals(ReleaseOrigin.GitHub, release.origin)
    }

    @Test
    fun theServerSayingNoReleaseIsFinal() = runBlocking {
        kinora.on(
            "/api/v1/apps/android",
            """{"repository":"owner/repo","releasesUrl":"x","available":false,"shortPath":"/tv","checkedAt":"x"}""",
        )
        github.on("/repos/owner/repo/releases/latest", gitHubRelease())
        assertNull(checker().latest())
        assertTrue(github.paths.isEmpty())
    }

    @Test
    fun gitHubFillsInAMissingServerDigestForTheSameVersion() = runBlocking {
        kinora.on("/api/v1/apps/android", serverRelease(sha256 = null))
        github.on("/repos/owner/repo/releases/latest", gitHubRelease())
        val release = checker().latest()!!
        assertEquals(ReleaseOrigin.GitHub, release.origin)
        assertEquals(apkSha, release.sha256)
    }

    @Test
    fun aServerReleaseWithoutDigestStaysUnverifiedWhenGitHubDiffers() = runBlocking {
        kinora.on("/api/v1/apps/android", serverRelease(sha256 = null))
        github.on("/repos/owner/repo/releases/latest", gitHubRelease(version = "1.5.0"))
        val release = checker().latest()!!
        assertEquals(ReleaseOrigin.Server, release.origin)
        assertNull(release.sha256)
    }

    @Test
    fun bothFailingThrows() {
        kinora.on("/api/v1/apps/android", "{}", code = 500)
        github.on("/repos/owner/repo/releases/latest", "{}", code = 403)
        try {
            runBlocking { checker().latest() }
            throw AssertionError("Expected an IOException")
        } catch (_: IOException) {
        }
    }

    @Test
    fun gitHubWithoutReleasesAnswersNull() = runBlocking {
        kinora.on("/api/v1/apps/android", "{}", code = 502)
        assertNull(checker().latest())
    }

    @Test
    fun gitHubReadsTheChecksumFileWhenTheAssetHasNoDigest() = runBlocking {
        val base = github.root.toString().trimEnd('/')
        val checksumAsset = """,{"name":"kinora-tv-1.4.0.apk.sha256","browser_download_url":"$base/dl/sum","size":90}"""
        github.on("/repos/owner/repo/releases/latest", gitHubRelease(digest = null, extraAssets = checksumAsset))
        github.on("/dl/sum", "$fileSha  kinora-tv-1.4.0.apk\n")
        assertEquals(fileSha, gitHubSource().latest()!!.sha256)
    }

    @Test
    fun gitHubPrefersTheAssetDigestOverTheChecksumFile() = runBlocking {
        val base = github.root.toString().trimEnd('/')
        val checksumAsset = """,{"name":"kinora-tv-1.4.0.sha256","browser_download_url":"$base/dl/sum","size":90}"""
        github.on("/repos/owner/repo/releases/latest", gitHubRelease(extraAssets = checksumAsset))
        github.on("/dl/sum", fileSha)
        assertEquals(apkSha, gitHubSource().latest()!!.sha256)
        assertTrue("/dl/sum" !in github.paths)
    }

    @Test
    fun gitHubPlainHttpDownloadsAreRefusedOutsideTests() = runBlocking {
        github.on("/repos/owner/repo/releases/latest", gitHubRelease())
        assertNull(GitHubReleaseSource(client, "owner/repo", github.root).latest())
    }

    @Test
    fun serverPlainHttpDownloadsAreAcceptedOnlyFromTheServerItself() = runBlocking {
        val onServer = kinora.root.resolve("/files/kinora.apk").toString()
        kinora.on("/api/v1/apps/android", serverRelease(downloadUrl = onServer))
        assertEquals(onServer, serverSource().latest()!!.downloadUrl.toString())

        kinora.on("/api/v1/apps/android", serverRelease(downloadUrl = "http://elsewhere.example/kinora.apk"))
        try {
            serverSource().latest()
            throw AssertionError("Expected an IOException")
        } catch (_: IOException) {
        }
    }

    @Test
    fun malformedDigestsAreDropped() {
        assertNull(sha256OfDigest("sha512:" + "a".repeat(64)))
        assertNull(sha256OfDigest("sha256:xyz"))
        assertEquals(apkSha, sha256OfDigest("SHA256:" + apkSha.uppercase()))
        assertNull(normalizeSha256("abc"))
    }
}
