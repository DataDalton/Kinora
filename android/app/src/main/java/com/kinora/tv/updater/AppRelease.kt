package com.kinora.tv.updater

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import okhttp3.HttpUrl

/** Where a release answer came from. */
enum class ReleaseOrigin {
    Server,
    GitHub,
}

/**
 * The newest published release with an APK. sha256 is the lowercase hex digest the release
 * publishes for the APK, or null when it publishes none, in which case the APK is never installed.
 */
data class AppRelease(
    val version: String,
    val name: String?,
    val notes: String?,
    val releaseUrl: String?,
    val fileName: String,
    val downloadUrl: HttpUrl,
    val size: Long?,
    val sha256: String?,
    val origin: ReleaseOrigin,
)

/** The answer of the Kinora server's GET /api/v1/apps/android. */
@Serializable
internal data class ServerAndroidRelease(
    val available: Boolean = false,
    val version: String? = null,
    val tagName: String? = null,
    val name: String? = null,
    val notes: String? = null,
    val releaseUrl: String? = null,
    val fileName: String? = null,
    val downloadUrl: String? = null,
    val size: Long? = null,
    val sha256: String? = null,
)

/** The fields of GitHub's release object the updater reads. */
@Serializable
internal data class GitHubRelease(
    @SerialName("tag_name") val tagName: String? = null,
    val name: String? = null,
    val body: String? = null,
    @SerialName("html_url") val htmlUrl: String? = null,
    val draft: Boolean = false,
    val prerelease: Boolean = false,
    val assets: List<GitHubAsset> = emptyList(),
)

@Serializable
internal data class GitHubAsset(
    val name: String = "",
    @SerialName("browser_download_url") val downloadUrl: String? = null,
    val size: Long? = null,
    val digest: String? = null,
)

private val SHA256_HEX = Regex("^[0-9a-fA-F]{64}$")
private val SHA256_IN_TEXT = Regex("""\b([0-9a-fA-F]{64})\b""")

/** The lowercase digest when the text is exactly a SHA-256 in hex, or null. */
internal fun normalizeSha256(text: String?): String? = text?.trim()?.takeIf { SHA256_HEX.matches(it) }?.lowercase()

/** The first SHA-256 in a checksum file, in the sha256sum format or as the bare digest. */
internal fun sha256InChecksumFile(text: String): String? = SHA256_IN_TEXT.find(text)?.groupValues?.get(1)?.lowercase()

/** The digest of a GitHub asset digest field written as sha256:<hex>. */
internal fun sha256OfDigest(digest: String?): String? {
    val text = digest?.trim() ?: return null
    if (!text.startsWith("sha256:", ignoreCase = true)) return null
    return normalizeSha256(text.substring("sha256:".length))
}

/** The version of a tag such as v1.2.0, without the leading v. */
internal fun versionOfTag(tag: String?): String? = tag?.trim()?.removePrefix("v")?.removePrefix("V")?.takeIf { it.isNotEmpty() }

/**
 * The release APK among the assets, the same choice the server makes. Debug and unsigned builds
 * are used only when nothing else is there.
 */
internal fun pickApk(assets: List<GitHubAsset>): GitHubAsset? = assets
    .filter { it.name.lowercase().endsWith(".apk") }
    .minByOrNull { asset ->
        val name = asset.name.lowercase()
        (if ("debug" in name) 2 else 0) + (if ("unsigned" in name) 1 else 0)
    }

/** The .sha256 file published beside the APK, named after it with or without the .apk ending. */
internal fun checksumAssetFor(assets: List<GitHubAsset>, apkName: String): GitHubAsset? {
    val names = setOf("$apkName.sha256".lowercase(), "${apkName.removeSuffix(".apk")}.sha256".lowercase())
    return assets.firstOrNull { it.name.lowercase() in names }
}
