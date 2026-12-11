package com.kinora.tv.navigation

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.navigation.NavHostController
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.rememberNavController
import androidx.navigation.toRoute
import com.kinora.tv.AccountSnapshot
import com.kinora.tv.AppContainer
import com.kinora.tv.BuildConfig
import com.kinora.tv.KinoraApplication
import com.kinora.tv.core.api.ServerAddress
import com.kinora.tv.core.discovery.AddressSource
import com.kinora.tv.core.discovery.FindOutcome
import com.kinora.tv.core.discovery.ServerConnection
import com.kinora.tv.core.discovery.ServerIdentity
import com.kinora.tv.core.model.BrowseSections
import com.kinora.tv.core.model.ViewerProfile
import com.kinora.tv.player.PlayerRequest
import com.kinora.tv.player.PlayerScreen
import com.kinora.tv.player.PlayerServices
import com.kinora.tv.player.ServerVersions
import com.kinora.tv.player.TvPresenceEffect
import com.kinora.tv.ui.NavTarget
import com.kinora.tv.ui.browse.ArtistAlbumsScreen
import com.kinora.tv.ui.browse.ArtistsViewModel
import com.kinora.tv.ui.browse.BrowseLink
import com.kinora.tv.ui.browse.BrowseViewModel
import com.kinora.tv.ui.browse.LibraryScreen
import com.kinora.tv.ui.browse.MusicScreen
import com.kinora.tv.ui.browse.Noun
import com.kinora.tv.ui.browse.PlaylistScreen
import com.kinora.tv.ui.browse.PlaylistViewModel
import com.kinora.tv.ui.browse.PlaylistsViewModel
import com.kinora.tv.ui.collections.CollectionScreen
import com.kinora.tv.ui.collections.CollectionViewModel
import com.kinora.tv.ui.collections.CollectionsScreen
import com.kinora.tv.ui.collections.CollectionsViewModel
import com.kinora.tv.ui.components.LibraryAccess
import com.kinora.tv.ui.components.LocalLibraryAccess
import com.kinora.tv.ui.components.LocalServer
import com.kinora.tv.ui.components.LocalWatchChrome
import com.kinora.tv.ui.components.TopSection
import com.kinora.tv.ui.components.WatchChrome
import com.kinora.tv.ui.detail.DetailScreen
import com.kinora.tv.ui.detail.DetailViewModel
import com.kinora.tv.ui.discovery.BookmarksScreen
import com.kinora.tv.ui.discovery.BookmarksViewModel
import com.kinora.tv.ui.discovery.ClipsScreen
import com.kinora.tv.ui.discovery.ClipsViewModel
import com.kinora.tv.ui.discovery.LaterScreen
import com.kinora.tv.ui.discovery.LaterViewModel
import com.kinora.tv.ui.discovery.PickerScreen
import com.kinora.tv.ui.discovery.PickerStart
import com.kinora.tv.ui.discovery.PickerViewModel
import com.kinora.tv.ui.discovery.QuotesScreen
import com.kinora.tv.ui.discovery.QuotesViewModel
import com.kinora.tv.ui.discovery.ReviewScreen
import com.kinora.tv.ui.discovery.ReviewViewModel
import com.kinora.tv.ui.home.HomeScreen
import com.kinora.tv.ui.home.HomeViewModel
import com.kinora.tv.ui.icons.LucideIcons
import com.kinora.tv.ui.parties.PartiesScreen
import com.kinora.tv.ui.parties.PartiesViewModel
import com.kinora.tv.ui.person.PersonScreen
import com.kinora.tv.ui.person.PersonViewModel
import com.kinora.tv.ui.profiles.ManageProfilesScreen
import com.kinora.tv.ui.profiles.ManageProfilesViewModel
import com.kinora.tv.ui.profiles.ProfilePickerScreen
import com.kinora.tv.ui.profiles.ProfilePickerViewModel
import com.kinora.tv.ui.profiles.ProfileSteps
import com.kinora.tv.ui.search.SearchScreen
import com.kinora.tv.ui.search.SearchViewModel
import com.kinora.tv.ui.settings.SettingsScreen
import com.kinora.tv.ui.settings.SettingsSteps
import com.kinora.tv.ui.settings.SettingsViewModel
import com.kinora.tv.ui.setup.ServerSetupScreen
import com.kinora.tv.ui.setup.ServerSetupSteps
import com.kinora.tv.ui.setup.ServerSetupViewModel
import com.kinora.tv.ui.setup.StartScreen
import com.kinora.tv.ui.setup.StartState
import com.kinora.tv.ui.setup.StartSteps
import com.kinora.tv.ui.setup.StartViewModel
import com.kinora.tv.ui.signin.SignInScreen
import com.kinora.tv.ui.signin.SignInViewModel
import com.kinora.tv.ui.theme.Overscan
import com.kinora.tv.updater.UpdateBanner
import com.kinora.tv.updater.UpdateManager
import com.kinora.tv.updater.UpdateSection
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import okhttp3.HttpUrl
import java.io.IOException

/** Every screen of the app and the moves between them. */
@Composable
fun KinoraNavHost(container: AppContainer) {
    val nav = rememberNavController()
    val client = container.client
    val account by container.account.snapshot.collectAsStateWithLifecycle()
    val profile = account?.active
    val scope = rememberCoroutineScope()
    val updates = (LocalContext.current.applicationContext as KinoraApplication).updates

    // The server refused the refresh token, so this TV is signed out everywhere.
    LaunchedEffect(Unit) {
        client.session.signedOut.collect {
            client.realtime.stop()
            container.account.clear()
            nav.navigate(SignInRoute) { popUpTo(0) }
        }
    }
    // The realtime socket runs while a session exists, and this TV is a play-on device on it.
    val tokens by client.session.tokens.collectAsStateWithLifecycle()
    LaunchedEffect(tokens != null) {
        if (tokens != null) client.realtime.start() else client.realtime.stop()
    }
    TvPresenceEffect(signedIn = tokens != null) { request ->
        container.playQueue.clear()
        nav.navigate(request.toRoute())
    }

    val onSection: (TopSection) -> Unit = { section -> nav.openSection(section) }
    val onSwitchProfile: () -> Unit = { nav.navigate(ProfilesRoute(switching = true)) }
    val onNavigate: (NavTarget) -> Unit = { target -> nav.openTarget(target, container) }
    val refreshAccount: () -> Unit = {
        scope.launch {
            try {
                container.account.refresh()
            } catch (_: IOException) {
                // The last known profile stays on screen.
            }
        }
    }

    val access = account?.permissions?.let(LibraryAccess::from) ?: LibraryAccess.None
    val server by client.server.collectAsStateWithLifecycle()
    val chrome = WatchChrome(profile, onSection, onSwitchProfile)
    CompositionLocalProvider(LocalLibraryAccess provides access, LocalServer provides server, LocalWatchChrome provides chrome) {
        Screens(container, nav, profile, updates, onNavigate, refreshAccount)
    }
}

@Composable
private fun Screens(
    container: AppContainer,
    nav: NavHostController,
    profile: ViewerProfile?,
    updates: UpdateManager,
    onNavigate: (NavTarget) -> Unit,
    refreshAccount: () -> Unit,
) {
    val client = container.client
    NavHost(navController = nav, startDestination = StartRoute) {
        composable<StartRoute> {
            val viewModel = viewModel {
                StartViewModel(
                    object : StartSteps {
                        override suspend fun load(): Pair<Boolean, Boolean> {
                            client.load()
                            return (client.server.value != null) to client.session.isSignedIn
                        }

                        override suspend fun account(): AccountSnapshot = container.account.refresh()

                        override suspend fun shouldAskLocalNetwork() = client.shouldAskLocalNetwork()

                        override suspend fun localNetworkAsked() = client.localNetworkAsked()
                    },
                )
            }
            StartScreen(
                viewModel,
                onDestination = { destination ->
                    val route: Any = when (destination) {
                        StartState.NeedsServer -> ServerSetupRoute
                        StartState.NeedsSignIn -> SignInRoute
                        StartState.NeedsProfile -> ProfilesRoute()
                        else -> HomeRoute
                    }
                    nav.navigate(route) { popUpTo(0) }
                },
                onChangeServer = { nav.navigate(ServerSetupRoute) },
            )
        }

        composable<ServerSetupRoute> {
            val viewModel = viewModel {
                ServerSetupViewModel(
                    object : ServerSetupSteps {
                        override fun hasLocalNetworkAccess() = client.localNetwork.isGranted()

                        override fun discover() = client.discovery.discover()

                        override suspend fun identity(server: HttpUrl) = client.identity(server)

                        override suspend fun isKinoraServer(server: HttpUrl) = client.authApi.isKinoraServer(server)

                        override suspend fun inspectLocal(server: HttpUrl) = client.inspectLocal(server)

                        override suspend fun publicRootSha256(publicAddress: HttpUrl, serverId: String) =
                            client.publicRootSha256(publicAddress, serverId)

                        override suspend fun save(server: HttpUrl, identity: ServerIdentity?, source: AddressSource, rootCertificate: String?) {
                            container.account.clear()
                            client.connect(server, identity, source, rootCertificate)
                        }
                    },
                    initialAddress = client.server.value?.let(ServerAddress::display).orEmpty(),
                )
            }
            ServerSetupScreen(viewModel, onConnected = { nav.navigate(StartRoute) { popUpTo(0) } })
        }

        composable<SignInRoute> {
            val viewModel = viewModel {
                SignInViewModel(container.deviceName, client::runDeviceSignIn) { container.account.refresh() }
            }
            SignInScreen(
                viewModel,
                onSignedIn = { needsProfile -> nav.navigate(if (needsProfile) ProfilesRoute() else HomeRoute) { popUpTo(0) } },
                onChangeServer = { nav.navigate(ServerSetupRoute) },
            )
        }

        composable<ProfilesRoute> {
            val viewModel = viewModel {
                ProfilePickerViewModel(
                    object : ProfileSteps {
                        override suspend fun load() = container.account.refresh()

                        override suspend fun select(profileId: Long, pin: String?) = container.account.select(profileId, pin)
                    },
                )
            }
            ProfilePickerScreen(viewModel, onChosen = { nav.navigate(HomeRoute) { popUpTo(0) } })
        }

        composable<HomeRoute> {
            val context = LocalContext.current
            val viewModel = viewModel { HomeViewModel(client.api, container.playQueue, PlayerServices.get(context).playback) }
            LifecycleEventEffect(Lifecycle.Event.ON_RESUME) {
                viewModel.onResume()
                refreshAccount()
            }
            Box(Modifier.fillMaxSize()) {
                HomeScreen(viewModel, onNavigate)
                UpdateBanner(updates, Modifier.align(Alignment.BottomEnd).padding(Overscan.padding))
            }
        }

        composable<DetailRoute> { entry ->
            val route = entry.toRoute<DetailRoute>()
            val context = LocalContext.current
            val viewModel = viewModel {
                DetailViewModel(
                    client.api,
                    container.playQueue,
                    route.mediaType,
                    route.id,
                    ServerVersions(context),
                    PlayerServices.get(context).playback,
                )
            }
            LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { viewModel.onResume() }
            DetailScreen(viewModel, onNavigate)
        }

        composable<SearchRoute> {
            val viewModel = viewModel { SearchViewModel(client.api) }
            SearchScreen(viewModel, onNavigate)
        }

        composable<MoviesRoute> { entry ->
            val route = entry.toRoute<MoviesRoute>()
            val viewModel = viewModel {
                val link = BrowseLink(route.genre, route.sort, route.keyword)
                BrowseViewModel(client.api, container.playQueue, container.browseSettings, profile?.id, BrowseSections.MOVIES, link = link)
            }
            LibraryScreen(
                viewModel,
                TopSection.Movies,
                "Movies",
                LucideIcons.Film,
                Noun("movie", "movies"),
                onNavigate,
            )
        }

        composable<ShowsRoute> { entry ->
            val route = entry.toRoute<ShowsRoute>()
            val viewModel = viewModel {
                val link = BrowseLink(route.genre, route.sort, route.keyword)
                BrowseViewModel(client.api, container.playQueue, container.browseSettings, profile?.id, BrowseSections.SHOWS, link = link)
            }
            LibraryScreen(
                viewModel,
                TopSection.Shows,
                "Shows",
                LucideIcons.MonitorPlay,
                Noun("show", "shows"),
                onNavigate,
            )
        }

        composable<MusicRoute> { entry ->
            val route = entry.toRoute<MusicRoute>()
            val albums = viewModel(key = "albums") {
                val link = BrowseLink(sort = route.sort)
                BrowseViewModel(client.api, container.playQueue, container.browseSettings, profile?.id, BrowseSections.ALBUMS, link = link)
            }
            val artists = viewModel { ArtistsViewModel(client.api, container.browseSettings, profile?.id) }
            val playlists = viewModel { PlaylistsViewModel(client.api) }
            MusicScreen(
                albums,
                artists,
                playlists,
                onNavigate,
                onArtist = { nav.navigate(ArtistAlbumsRoute(it.id, it.name)) },
                onPlaylist = { nav.navigate(PlaylistRoute(it)) },
            )
        }

        composable<ArtistAlbumsRoute> { entry ->
            val route = entry.toRoute<ArtistAlbumsRoute>()
            val viewModel = viewModel {
                BrowseViewModel(client.api, container.playQueue, container.browseSettings, profile?.id, BrowseSections.ALBUMS, route.id)
            }
            ArtistAlbumsScreen(viewModel, route.name, onNavigate, onEveryArtist = { nav.popBackStack() })
        }

        composable<PlaylistRoute> { entry ->
            val route = entry.toRoute<PlaylistRoute>()
            val viewModel = viewModel { PlaylistViewModel(client.api, container.playQueue, route.id) }
            PlaylistScreen(viewModel, onNavigate)
        }

        composable<CollectionsRoute> {
            val viewModel = viewModel { CollectionsViewModel(client.api) }
            CollectionsScreen(viewModel, onOpen = { nav.navigate(CollectionRoute(it)) })
        }

        composable<CollectionRoute> { entry ->
            val route = entry.toRoute<CollectionRoute>()
            val viewModel = viewModel { CollectionViewModel(client.api, container.playQueue, route.id) }
            CollectionScreen(viewModel, onNavigate)
        }

        composable<PartiesRoute> {
            val viewModel = viewModel { PartiesViewModel(client.parties) }
            LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { viewModel.load() }
            PartiesScreen(
                viewModel,
                onJoined = { party ->
                    container.playQueue.clear()
                    nav.navigate(PlayerRoute(party.mediaType, party.mediaId, partyId = party.id))
                },
            )
        }

        composable<PersonRoute> { entry ->
            val route = entry.toRoute<PersonRoute>()
            val viewModel = viewModel { PersonViewModel(client.api, route.source, route.id) }
            PersonScreen(viewModel, onNavigate)
        }

        composable<PickerRoute> { entry ->
            val route = entry.toRoute<PickerRoute>()
            val viewModel = viewModel {
                PickerViewModel(client.api, container.playQueue, PickerStart(route.row, route.scope, route.value, route.mediaType))
            }
            PickerScreen(viewModel, onNavigate)
        }

        composable<QuotesRoute> {
            val viewModel = viewModel { QuotesViewModel(client.api, container.recentQuotes, profile?.id) }
            QuotesScreen(viewModel, onNavigate)
        }

        composable<LaterRoute> {
            val viewModel = viewModel { LaterViewModel(client.api) }
            LaterScreen(viewModel, onNavigate)
        }

        composable<ReviewRoute> {
            val viewModel = viewModel { ReviewViewModel(client.api) }
            ReviewScreen(viewModel, onNavigate)
        }

        composable<BookmarksRoute> {
            val viewModel = viewModel { BookmarksViewModel(client.api) }
            BookmarksScreen(viewModel, onNavigate)
        }

        composable<ClipsRoute> {
            val viewModel = viewModel { ClipsViewModel(client.api) }
            ClipsScreen(viewModel, onNavigate)
        }

        composable<ManageProfilesRoute> {
            val viewModel = viewModel { ManageProfilesViewModel(client.api, onChanged = refreshAccount) }
            ManageProfilesScreen(viewModel, onDone = { nav.popBackStack() })
        }

        composable<SettingsRoute> {
            val viewModel = viewModel {
                SettingsViewModel(
                    object : SettingsSteps {
                        override fun connection(): StateFlow<ServerConnection> = client.connection

                        override suspend fun findServer(): FindOutcome = client.findServer()

                        override suspend fun username(): String = client.api.currentUser().username

                        override suspend fun account(): AccountSnapshot = container.account.refresh()

                        override suspend fun signOut() {
                            client.signOut()
                            container.account.clear()
                        }
                    },
                )
            }
            SettingsScreen(
                viewModel,
                appVersion = BuildConfig.VERSION_NAME,
                onChangeServer = { nav.navigate(ServerSetupRoute) },
                onSignedOut = { nav.navigate(SignInRoute) { popUpTo(0) } },
                updates = { UpdateSection(updates) },
            )
        }

        composable<PlayerRoute> { entry ->
            val route = entry.toRoute<PlayerRoute>()
            // Back and an exit the player asks for can both arrive before the route leaves, so
            // only the first pops it and the screen below stays.
            PlayerScreen(route.toRequest(), container.playQueue, onExit = {
                if (nav.currentBackStackEntry?.id == entry.id) nav.popBackStack()
            })
        }
    }
}

fun PlayerRequest.toRoute(): PlayerRoute =
    PlayerRoute(mediaType, mediaId, startPosition?.let { (it * 1000).toLong() }, fileId, partyId, whileDownloading)

fun PlayerRoute.toRequest(): PlayerRequest =
    PlayerRequest(mediaType, mediaId, startPositionMillis?.let { it / 1000.0 }, fileId, partyId, whileDownloading)

private fun NavHostController.openTarget(target: NavTarget, container: AppContainer) {
    when (target) {
        is NavTarget.Play -> {
            if (!target.keepQueue) container.playQueue.clear()
            navigate(target.request.toRoute())
        }

        is NavTarget.Detail -> navigate(DetailRoute(target.mediaType, target.id))

        is NavTarget.Collection -> navigate(CollectionRoute(target.id))

        is NavTarget.Person -> navigate(PersonRoute(target.source, target.id))

        is NavTarget.Section -> openSection(target.section)

        is NavTarget.Browse -> navigate(
            when (target.section) {
                BrowseSections.MOVIES -> MoviesRoute(target.genre, target.keyword, target.sort)
                BrowseSections.SHOWS -> ShowsRoute(target.genre, target.keyword, target.sort)
                else -> MusicRoute(target.sort)
            },
        )

        is NavTarget.Picker -> navigate(PickerRoute(target.row, target.scope, target.value, target.mediaType))
    }
}

/** Opens a top bar section. Sections replace each other above Home, so Back always leads home. */
private fun NavHostController.openSection(section: TopSection) {
    if (section == TopSection.Home) {
        if (!popBackStack(HomeRoute, inclusive = false)) navigate(HomeRoute) { popUpTo(0) }
        return
    }
    val route: Any = when (section) {
        TopSection.Movies -> MoviesRoute()
        TopSection.Shows -> ShowsRoute()
        TopSection.Music -> MusicRoute()
        TopSection.Search -> SearchRoute
        TopSection.Collections -> CollectionsRoute
        TopSection.Parties -> PartiesRoute
        TopSection.Picker -> PickerRoute()
        TopSection.Quotes -> QuotesRoute
        TopSection.Later -> LaterRoute
        TopSection.Review -> ReviewRoute
        TopSection.Bookmarks -> BookmarksRoute
        TopSection.Clips -> ClipsRoute
        TopSection.Profiles -> ManageProfilesRoute
        TopSection.Settings, TopSection.Home -> SettingsRoute
    }
    navigate(route) {
        popUpTo(HomeRoute)
        launchSingleTop = true
    }
}
