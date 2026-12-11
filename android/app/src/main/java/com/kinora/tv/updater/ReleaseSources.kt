package com.kinora.tv.updater

import com.kinora.tv.core.api.ApiException
import com.kinora.tv.core.api.ApiTransport
import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.api.ServerProvider
import com.kinora.tv.core.api.UnexpectedResponseException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.runInterruptible
import kotlinx.serialization.SerializationException
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.IOException

/** Reads the newest release with an APK. Answers null when the repository has none yet, throws IOException when it cannot tell. */
fun interface ReleaseSource {
    suspend fun latest(): AppRelease?
}

/**
 * The release the Kinora server reports at GET /api/v1/apps/android. The server reads it from
 * GitHub and caches it, so every TV in the house shares one GitHub request.
 */
class ServerReleaseSource(private val transport: ApiTransport, private val serverProvider: ServerProvider) : ReleaseSource {
    override suspend fun latest(): AppRelease? {
        val answer = transport.get(transport.url("apps", "android"), ServerAndroidRelease.serializer())
        if (!answer.available) return null
        val version = versionOfTag(answer.version ?: answer.tagName) ?: throw UnexpectedResponseException("The release has no version")
        val downloadUrl = answer.downloadUrl?.toHttpUrlOrNull() ?: throw UnexpectedResponseException("The release has no download address")
        if (!downloadUrl.isHttps && !isOnServer(downloadUrl)) {
            throw UnexpectedResponseException("The release download address is not secure")
        }
        return AppRelease(
            version = version,
            name = answer.name,
            notes = answer.notes,
            releaseUrl = answer.releaseUrl,
            fileName = answer.fileName ?: downloadUrl.pathSegments.lastOrNull().orEmpty(),
            downloadUrl = downloadUrl,
            size = answer.size,
            sha256 = normalizeSha256(answer.sha256),
            origin = ReleaseOrigin.Server,
        )
    }

    /** A plain http address is accepted only on the Kinora server itself, which the app already talks to that way. */
    private fun isOnServer(url: HttpUrl): Boolean {
        val server = serverProvider.server() ?: return false
        return url.host.equals(server.host, ignoreCase = true) && url.port == server.port
    }
}

/**
 * The latest release of a GitHub repository written as owner/name, read from GitHub's public
 * releases API. Download addresses must use https unless allowPlainHttp is set for a test server.
 */
class GitHubReleaseSource(
    private val client: OkHttpClient,
    private val repository: String,
    private val apiRoot: HttpUrl = GITHUB_API.toHttpUrl(),
    private val allowPlainHttp: Boolean = false,
) : ReleaseSource {
    override suspend fun latest(): AppRelease? {
        val (owner, name) = repository.split('/').takeIf { it.size == 2 && it.all(String::isNotBlank) }
            ?: throw IOException("The release repository $repository is not written as owner/name")
        val url = apiRoot.newBuilder().addPathSegments("repos").addPathSegment(owner).addPathSegment(name)
            .addPathSegments("releases/latest").build()
        val request = Request.Builder().url(url)
            .header("Accept", "application/vnd.github+json")
            .header("X-GitHub-Api-Version", GITHUB_API_VERSION)
            .build()
        val text = runInterruptible(Dispatchers.IO) {
            client.newCall(request).execute().use { response ->
                // GitHub answers 404 when the repository has no published release yet.
                if (response.code == 404) return@runInterruptible null
                if (!response.isSuccessful) throw ApiException(response.code, null)
                response.body.string()
            }
        } ?: return null
        val release = try {
            KinoraJson.decodeFromString(GitHubRelease.serializer(), text)
        } catch (error: SerializationException) {
            throw UnexpectedResponseException("GitHub sent a release this app does not understand", error)
        } catch (error: IllegalArgumentException) {
            throw UnexpectedResponseException("GitHub sent a release this app does not understand", error)
        }
        if (release.draft || release.prerelease) return null
        val version = versionOfTag(release.tagName) ?: return null
        val apk = pickApk(release.assets) ?: return null
        val downloadUrl = apk.downloadUrl?.let(::acceptedUrl) ?: return null
        val sha256 = sha256OfDigest(apk.digest) ?: checksumAssetFor(release.assets, apk.name)
            ?.downloadUrl
            ?.let(::acceptedUrl)
            ?.let { readChecksum(it) }
        return AppRelease(
            version = version,
            name = release.name ?: release.tagName,
            notes = release.body,
            releaseUrl = release.htmlUrl,
            fileName = apk.name,
            downloadUrl = downloadUrl,
            size = apk.size,
            sha256 = sha256,
            origin = ReleaseOrigin.GitHub,
        )
    }

    private fun acceptedUrl(text: String): HttpUrl? = text.toHttpUrlOrNull()?.takeIf { it.isHttps || allowPlainHttp }

    /** The digest in the checksum file, or null when it cannot be read. The APK is then left unverified and is not installed. */
    private suspend fun readChecksum(url: HttpUrl): String? = try {
        runInterruptible(Dispatchers.IO) {
            client.newCall(Request.Builder().url(url).build()).execute().use { response ->
                if (response.isSuccessful) sha256InChecksumFile(response.body.string()) else null
            }
        }
    } catch (_: IOException) {
        null
    }

    companion object {
        const val GITHUB_API = "https://api.github.com/"
        private const val GITHUB_API_VERSION = "2022-11-28"
    }
}

/**
 * Picks the release source. The Kinora server answers first, because the app is signed in to
 * it and it caches GitHub's answer. GitHub answers when the server cannot, such as before
 * sign-in or on a server without the apps route. When the server's release lacks a digest,
 * GitHub's digest for the same version fills it in.
 */
class ReleaseChecker(private val primary: ReleaseSource, private val fallback: ReleaseSource) {
    suspend fun latest(): AppRelease? {
        val fromPrimary = try {
            primary.latest()
        } catch (_: IOException) {
            return fallback.latest()
        }
        if (fromPrimary == null || fromPrimary.sha256 != null) return fromPrimary
        val fromFallback = try {
            fallback.latest()
        } catch (_: IOException) {
            null
        }
        return if (fromFallback?.sha256 != null && fromFallback.version == fromPrimary.version) fromFallback else fromPrimary
    }
}
