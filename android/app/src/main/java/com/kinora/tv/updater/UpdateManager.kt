package com.kinora.tv.updater

import android.content.Context
import android.content.pm.PackageInstaller
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.longPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import com.kinora.tv.BuildConfig
import com.kinora.tv.core.KinoraClient
import com.kinora.tv.core.api.ApiTransport
import com.kinora.tv.core.api.ServerProvider
import com.kinora.tv.ui.describeError
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.flow.filter
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import java.io.File
import java.io.IOException

private val Context.updateDataStore: DataStore<Preferences> by preferencesDataStore(name = "updates")

/** Where an update stands. */
sealed interface UpdateStatus {
    data object Idle : UpdateStatus

    data object Checking : UpdateStatus

    /** total is null when the download size is unknown. */
    data class Downloading(val bytes: Long, val total: Long?) : UpdateStatus

    /** The verified APK waits for permission to install apps. */
    data object NeedsPermission : UpdateStatus

    data object Installing : UpdateStatus

    data class Failed(val message: String) : UpdateStatus
}

/**
 * The updater's state. available is the newest release when it is later than this app, and
 * offer is the same release unless the viewer skipped its version.
 */
data class UpdateState(
    val currentVersion: String,
    val storeName: String? = null,
    val latest: AppRelease? = null,
    val available: AppRelease? = null,
    val skippedVersion: String? = null,
    val lastCheckedAt: Long? = null,
    val checkError: String? = null,
    val status: UpdateStatus = UpdateStatus.Idle,
    val bannerSeenVersion: String? = null,
) {
    /** False for a store install, which the store keeps up to date. */
    val enabled: Boolean get() = storeName == null

    val offer: AppRelease? get() = available?.takeIf { it.version != skippedVersion }

    /** The release the Home banner announces, shown once per version while the app runs. */
    val bannerOffer: AppRelease? get() = offer?.takeIf { it.version != bannerSeenVersion }
}

/**
 * Checks for a newer release when the app starts and once a day after that, downloads the APK
 * with progress, checks its SHA-256, and installs it. Nothing unverified is installed.
 */
class UpdateManager(private val context: Context, private val client: KinoraClient, private val scope: CoroutineScope) {
    private val store = context.updateDataStore
    private val installerPackage = InstallSource.installerOf(context)
    private val serverProvider = ServerProvider { client.server.value }
    private val checker = ReleaseChecker(
        primary = ServerReleaseSource(ApiTransport(client.signedInClient, serverProvider), serverProvider),
        fallback = GitHubReleaseSource(client.httpClient, BuildConfig.RELEASE_REPOSITORY),
    )

    // The APK comes from GitHub or the Kinora server without the access token, which stays with the Kinora API.
    private val downloader = ApkDownloader(client.httpClient, File(context.filesDir, DOWNLOAD_FOLDER))
    private val installer = ApkInstaller(context)
    private val state = MutableStateFlow(
        UpdateState(currentVersion = BuildConfig.VERSION_NAME, storeName = InstallSource.storeName(installerPackage)),
    )
    private var work: Job? = null
    private var downloaded: File? = null

    val uiState: StateFlow<UpdateState> = state.asStateFlow()

    /** Starts the start-up check and the daily checks. A store install only removes old downloads. */
    fun start() {
        scope.launch {
            val preferences = store.data.first()
            state.update { it.copy(skippedVersion = preferences[SKIPPED_KEY], lastCheckedAt = preferences[CHECKED_KEY]) }
            if (!state.value.enabled) {
                downloader.clear()
                return@launch
            }
            // Gives the start screen a moment to load the saved server and session, so the first check can ask the server.
            withTimeoutOrNull(SESSION_WAIT_MILLIS) { client.session.tokens.first { it != null } }
            check()
            // A check made before sign-in could not ask the Kinora server, so every sign-in checks again.
            launch {
                client.session.tokens.map { it != null }.distinctUntilChanged().drop(1).filter { it }.collect { check() }
            }
            while (true) {
                delay(TICK_MILLIS)
                val last = state.value.lastCheckedAt ?: 0L
                if (System.currentTimeMillis() - last >= CHECK_INTERVAL_MILLIS) check()
            }
        }
    }

    /** Asks for the newest release now. Does nothing while a download or install runs. */
    fun checkNow() {
        scope.launch { check() }
    }

    private suspend fun check() {
        val current = state.value
        if (!current.enabled || (current.status != UpdateStatus.Idle && current.status !is UpdateStatus.Failed)) return
        state.update { it.copy(status = UpdateStatus.Checking) }
        val now = System.currentTimeMillis()
        try {
            val latest = checker.latest()
            val available = latest?.takeIf { AppVersion.isNewer(it.version, BuildConfig.VERSION_NAME) }
            if (available == null) downloader.clear()
            store.edit { it[CHECKED_KEY] = now }
            state.update {
                it.copy(latest = latest, available = available, lastCheckedAt = now, checkError = null, status = UpdateStatus.Idle)
            }
        } catch (error: CancellationException) {
            throw error
        } catch (error: IOException) {
            state.update {
                it.copy(
                    lastCheckedAt = now,
                    checkError = "The newest version could not be read. ${describeError(error)}",
                    status = UpdateStatus.Idle,
                )
            }
        }
    }

    /** Downloads and checks the offered release, then installs it or asks for permission to install apps. */
    fun downloadAndInstall() {
        val release = state.value.available ?: return
        if (work?.isActive == true) return
        work = scope.launch {
            try {
                state.update { it.copy(status = UpdateStatus.Downloading(0, release.size)) }
                // Reads the release again, so a retry uses the current download address and checksum.
                val fresh = try {
                    checker.latest()?.takeIf { AppVersion.isNewer(it.version, BuildConfig.VERSION_NAME) }
                } catch (_: IOException) {
                    null
                }
                val target = fresh ?: release
                if (fresh != null) state.update { it.copy(latest = fresh, available = fresh) }
                val file = downloader.download(target) { bytes, total ->
                    state.update { it.copy(status = UpdateStatus.Downloading(bytes, total)) }
                }
                downloaded = file
                installIfAllowed(target, file)
            } catch (error: CancellationException) {
                state.update { it.copy(status = UpdateStatus.Idle) }
                throw error
            } catch (_: UnverifiedReleaseException) {
                fail(
                    "This release publishes no checksum for its APK, so Kinora does not install it. " +
                        "Install it from the TV app page in Kinora instead.",
                )
            } catch (_: ChecksumMismatchException) {
                fail("The download did not match the release checksum and was deleted. Try again.")
            } catch (error: IOException) {
                fail("The download stopped. ${describeError(error, "Try again.")}")
            }
        }
    }

    /** Stops a running download. The partial file is removed. */
    fun cancelDownload() {
        work?.cancel()
    }

    /** Called when the app comes back to the front, so an install continues once the permission is granted. */
    fun onResume() {
        val release = state.value.available ?: return
        val file = downloaded ?: return
        if (state.value.status == UpdateStatus.NeedsPermission && installer.canInstall()) {
            work = scope.launch { installIfAllowed(release, file) }
        }
    }

    /** Opens the settings screen for installing unknown apps. Returns false when the TV has none. */
    fun openPermissionSettings(): Boolean = installer.openPermissionSettings()

    private suspend fun installIfAllowed(release: AppRelease, file: File) {
        if (!installer.canInstall()) {
            state.update { it.copy(status = UpdateStatus.NeedsPermission) }
            return
        }
        // The file is checked again right before it is handed to Android.
        if (!downloader.isVerified(file, release.sha256)) {
            file.delete()
            downloaded = null
            fail("The downloaded file changed after it was checked and was deleted. Try again.")
            return
        }
        state.update { it.copy(status = UpdateStatus.Installing) }
        try {
            installer.install(file)
        } catch (error: CancellationException) {
            throw error
        } catch (error: Exception) {
            fail("Android refused the install. ${error.message.orEmpty()}".trim())
        }
    }

    /** The install session's outcome, from UpdateInstallReceiver. */
    fun onInstallResult(status: Int, message: String?) {
        val text = when (status) {
            PackageInstaller.STATUS_SUCCESS -> {
                downloader.clear()
                state.update { it.copy(status = UpdateStatus.Idle) }
                return
            }

            PackageInstaller.STATUS_FAILURE_ABORTED -> {
                state.update { it.copy(status = UpdateStatus.Idle) }
                return
            }

            PackageInstaller.STATUS_FAILURE_CONFLICT, PackageInstaller.STATUS_FAILURE_INCOMPATIBLE ->
                "This version cannot replace the installed app, usually because it is signed with another key. " +
                    "Uninstall Kinora, then install the new version from the TV app page in Kinora."

            PackageInstaller.STATUS_FAILURE_STORAGE -> "The TV has no room for the update. Free some space and try again."

            PackageInstaller.STATUS_FAILURE_BLOCKED -> "The TV blocked the install. Check that Kinora may install unknown apps."

            else -> listOfNotNull("The update could not be installed.", message?.takeIf { it.isNotBlank() }).joinToString(" ")
        }
        fail(text)
    }

    /** Hides the banner and the offer for this version until a later one comes out. */
    fun skip(version: String) {
        scope.launch {
            store.edit { it[SKIPPED_KEY] = version }
            work?.cancel()
            downloader.clear()
            downloaded = null
            state.update { it.copy(skippedVersion = version, status = UpdateStatus.Idle) }
        }
    }

    /** Hides the Home banner for this version until the app starts again. */
    fun markBannerSeen(version: String) {
        state.update { it.copy(bannerSeenVersion = version) }
    }

    /** Offers the skipped version again. */
    fun unskip() {
        scope.launch {
            store.edit { it.remove(SKIPPED_KEY) }
            state.update { it.copy(skippedVersion = null) }
        }
    }

    private fun fail(message: String) {
        state.update { it.copy(status = UpdateStatus.Failed(message)) }
    }

    companion object {
        private const val DOWNLOAD_FOLDER = "updates"
        private const val SESSION_WAIT_MILLIS = 20_000L
        private const val TICK_MILLIS = 60L * 60 * 1000
        private const val CHECK_INTERVAL_MILLIS = 24L * 60 * 60 * 1000
        private val SKIPPED_KEY = stringPreferencesKey("skippedVersion")
        private val CHECKED_KEY = longPreferencesKey("lastCheckedAt")
    }
}
