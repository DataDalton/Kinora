package com.kinora.tv

import android.app.Application
import android.os.Build
import coil3.ImageLoader
import coil3.PlatformContext
import coil3.SingletonImageLoader
import coil3.network.okhttp.OkHttpNetworkFetcherFactory
import coil3.request.crossfade
import com.kinora.tv.core.KinoraClient
import com.kinora.tv.player.PlayQueue
import com.kinora.tv.ui.browse.BrowseSettingsStore
import com.kinora.tv.ui.browse.DataStoreBrowseSettings
import com.kinora.tv.ui.discovery.DataStoreRecentQuotes
import com.kinora.tv.ui.discovery.RecentQuoteStore
import com.kinora.tv.updater.UpdateManager
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob

/** Holds the objects that live as long as the process. Screens reach them through [container]. */
class KinoraApplication :
    Application(),
    SingletonImageLoader.Factory {
    lateinit var container: AppContainer
        private set

    /** The in-app updater, which checks for a newer release on start and once a day. */
    lateinit var updates: UpdateManager
        private set

    override fun onCreate() {
        super.onCreate()
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
        val client = KinoraClient.create(this, userAgent(), scope)
        container = AppContainer(
            client,
            AccountState(client.api),
            PlayQueue(),
            DataStoreBrowseSettings(this),
            DataStoreRecentQuotes(this),
            deviceName(),
        )
        updates = UpdateManager(this, client, scope).also { it.start() }
    }

    /** Artwork loads through the app's OkHttp client, so it shares the connection pool and User-Agent. */
    override fun newImageLoader(context: PlatformContext): ImageLoader = ImageLoader.Builder(context)
        .components { add(OkHttpNetworkFetcherFactory(callFactory = { container.client.httpClient })) }
        .crossfade(true)
        .build()

    /**
     * Names the app, Android and the device model, with the Android TV marker the server uses
     * to show the sign-in as a TV.
     */
    private fun userAgent(): String =
        "Kinora/${BuildConfig.VERSION_NAME} (Linux; Android ${Build.VERSION.RELEASE}; Android TV; ${Build.MODEL})"

    /** The name the server lists this TV under, such as NVIDIA SHIELD Android TV. */
    private fun deviceName(): String {
        val manufacturer = Build.MANUFACTURER.orEmpty().replaceFirstChar { it.uppercase() }
        val model = Build.MODEL.orEmpty()
        val name = if (model.startsWith(manufacturer, ignoreCase = true)) model else "$manufacturer $model"
        return name.trim().ifEmpty { "Android TV" }.take(DEVICE_NAME_MAX_LENGTH)
    }

    companion object {
        private const val DEVICE_NAME_MAX_LENGTH = 200
    }
}

/** The process wide objects the view models are built from. */
class AppContainer(
    val client: KinoraClient,
    val account: AccountState,
    val playQueue: PlayQueue,
    val browseSettings: BrowseSettingsStore,
    val recentQuotes: RecentQuoteStore,
    val deviceName: String,
)
