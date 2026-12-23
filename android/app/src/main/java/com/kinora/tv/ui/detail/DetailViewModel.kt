package com.kinora.tv.ui.detail

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.kinora.tv.core.api.KinoraApi
import com.kinora.tv.core.model.ArrivingList
import com.kinora.tv.core.model.Bookmark
import com.kinora.tv.core.model.BrowseSections
import com.kinora.tv.core.model.CardProgress
import com.kinora.tv.core.model.CatchupPlan
import com.kinora.tv.core.model.ItemAnalysis
import com.kinora.tv.core.model.LaterAdd
import com.kinora.tv.core.model.ListeningState
import com.kinora.tv.core.model.MediaInfo
import com.kinora.tv.core.model.MediaInfoFile
import com.kinora.tv.core.model.MediaTypes
import com.kinora.tv.core.model.PartialReadiness
import com.kinora.tv.core.model.PlaybackVersion
import com.kinora.tv.core.model.PlaybackVersions
import com.kinora.tv.core.model.PlaylistSummary
import com.kinora.tv.core.model.SeriesMark
import com.kinora.tv.core.model.ShowPreferences
import com.kinora.tv.core.model.SoundtrackAlbum
import com.kinora.tv.core.model.SoundtrackTitle
import com.kinora.tv.core.model.TitleMoments
import com.kinora.tv.core.model.WatchCard
import com.kinora.tv.core.model.WatchCollection
import com.kinora.tv.core.model.WatchDetail
import com.kinora.tv.core.model.WatchEpisode
import com.kinora.tv.core.model.WatchExtra
import com.kinora.tv.core.model.WatchTrack
import com.kinora.tv.core.playback.PlaybackApi
import com.kinora.tv.player.PlayQueue
import com.kinora.tv.player.PlayerRequest
import com.kinora.tv.player.QueueEntry
import com.kinora.tv.ui.LoadState
import com.kinora.tv.ui.NavTarget
import com.kinora.tv.ui.cardTarget
import com.kinora.tv.ui.components.TopSection
import com.kinora.tv.ui.describeError
import com.kinora.tv.ui.startQueue
import kotlin.math.floor
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import java.io.IOException

/** Reads and stores the version a movie or episode plays from this TV, see POST /playback/versions. */
interface VersionSource {
    suspend fun versions(mediaType: String, mediaId: Long): PlaybackVersions

    /** Remembers fileId for the profile. Null forgets the choice, so the server picks for the device again. */
    suspend fun choose(mediaType: String, mediaId: Long, fileId: Long?)
}

/**
 * The movie's versions with the one Play starts. fileId is the remembered version, else the
 * server's pick for this TV, and remembered tells whether the profile picked one.
 */
data class VersionChoiceState(
    val versions: List<PlaybackVersion> = emptyList(),
    val fileId: Long? = null,
    val remembered: Boolean = false,
    val saving: Boolean = false,
    val error: String? = null,
)

/** A button of the detail page's main row. */
data class PlayAction(val label: String, val request: PlayerRequest, val resume: Boolean)

/** The dialog a More menu entry opened over the page. */
sealed interface DetailDialog {
    /** Every version of a movie or episode. title names the file, with the episode's code for a series. */
    data class Info(val title: String, val info: LoadState<MediaInfo>) : DetailDialog

    /** The manual collections the account may change, inside holding the ids that hold the title. */
    data class Collections(
        val collections: LoadState<List<WatchCollection>> = LoadState.Loading,
        val inside: Set<Long> = emptySet(),
        val busyId: Long? = null,
        val creating: Boolean = false,
        val error: String? = null,
    ) : DetailDialog

    /** The audio language and subtitle the profile plays the title with. audio and subtitle are the dialog's values. */
    data class Tracks(
        val kind: String,
        val preferences: ShowPreferences? = null,
        val file: MediaInfoFile? = null,
        val loading: Boolean = true,
        val audio: String = DetailActions.PROFILE_CHOICE,
        val subtitle: String = DetailActions.PROFILE_CHOICE,
        val saving: Boolean = false,
        val error: String? = null,
    ) : DetailDialog

    data class Delete(val deleteFiles: Boolean = false, val busy: Boolean = false, val error: String? = null) : DetailDialog

    /** The intro and credits search of a title or episode, queued counting the files waiting. */
    data class Analysis(val title: String, val queued: Int?, val result: LoadState<ItemAnalysis> = LoadState.Loading) : DetailDialog

    /** The versions of one episode, the pick remembered for every episode of the show that has one like it. */
    data class EpisodeVersion(val title: String, val episode: WatchEpisode, val choice: VersionChoiceState) : DetailDialog

    /** The playlists an album's songs can go to. result says what the last add did. */
    data class Playlists(
        val playlists: LoadState<List<PlaylistSummary>> = LoadState.Loading,
        val busy: Boolean = false,
        val result: String? = null,
        val error: String? = null,
    ) : DetailDialog
}

data class DetailState(
    val detail: LoadState<WatchDetail> = LoadState.Loading,
    val seasonIndex: Int = 0,
    val shuffling: Boolean = false,
    val message: String? = null,
    // Titles like this one, for More Like This.
    val similar: List<WatchCard> = emptyList(),
    // Whether the title is on Up Later, null until known.
    val listed: Boolean? = null,
    val busy: Boolean = false,
    // The movie's versions, set when it has two or more.
    val version: VersionChoiceState? = null,
    // The profile's bookmarks and clips of the title.
    val moments: TitleMoments = TitleMoments(),
    // The soundtrack albums of a movie or show, and the titles an album is the soundtrack of.
    val soundtracks: List<SoundtrackAlbum> = emptyList(),
    val soundtrackFor: List<SoundtrackTitle> = emptyList(),
    // The catch-up plan of a series, with the day picked in the planner before it is saved.
    val catchup: CatchupPlan? = null,
    val catchupDay: String? = null,
    val catchupBusy: Boolean = false,
    val catchupError: String? = null,
    // Autoplay and the remembered tracks of a series.
    val preferences: ShowPreferences? = null,
    val preferencesBusy: Boolean = false,
    // The keywords all show once the +N chip was pressed.
    val allKeywords: Boolean = false,
    val menu: MenuTarget? = null,
    val dialog: DetailDialog? = null,
    // An episode whose watched mark is being saved.
    val markingEpisode: Long? = null,
    // The profile's like and rating of an album. Null hides the listening panel, as for a profile that may not play music.
    val listening: ListeningState? = null,
    val listeningSaving: Boolean = false,
)

/** The detail page of a movie, show, anime or album. */
class DetailViewModel(
    private val api: KinoraApi,
    private val playQueue: PlayQueue,
    val mediaType: String,
    val id: Long,
    private val versionSource: VersionSource? = null,
    private val playback: PlaybackApi? = null,
) : ViewModel() {
    private val state = MutableStateFlow(DetailState())
    val uiState: StateFlow<DetailState> = state.asStateFlow()
    private val targets = Channel<NavTarget>(Channel.BUFFERED)
    val navigation: Flow<NavTarget> = targets.receiveAsFlow()
    private var analysisJob: Job? = null

    private val series = mediaType == MediaTypes.SHOW || mediaType == MediaTypes.ANIME

    init {
        load()
        loadExtras()
    }

    /** More Like This, Up Later, moments, soundtracks and the series panels, each read once. Any may fail without hiding the page. */
    private fun loadExtras() {
        if (mediaType in VIDEO_TYPES) {
            quietly { api.similar(mediaType, id).let { similar -> state.update { it.copy(similar = similar) } } }
            quietly { api.titleMoments(mediaType, id).let { moments -> state.update { it.copy(moments = moments) } } }
        }
        quietly { api.laterListed(mediaType, id).let { listed -> state.update { it.copy(listed = listed) } } }
        when (mediaType) {
            MediaTypes.MOVIE, MediaTypes.SHOW -> quietly {
                val albums = api.soundtracks(mediaType, id).albums
                state.update { it.copy(soundtracks = albums) }
            }

            MediaTypes.ALBUM -> {
                quietly { api.soundtrackFor(id).titles.let { titles -> state.update { it.copy(soundtrackFor = titles) } } }
                quietly {
                    val stored = api.albumListening(listOf(id)).albums[id.toString()] ?: ListeningState()
                    state.update { it.copy(listening = stored) }
                }
            }
        }
        if (series) {
            quietly { api.catchupPlan(mediaType, id).let { plan -> state.update { it.copy(catchup = plan) } } }
            quietly { api.showPreferences(mediaType, id).let { stored -> state.update { it.copy(preferences = stored) } } }
        }
    }

    private fun quietly(block: suspend () -> Unit) {
        viewModelScope.launch {
            try {
                block()
            } catch (_: IOException) {
                // The section stays hidden.
            }
        }
    }

    /** Adds the title to Up Later, or takes it off. */
    fun toggleLater() {
        val listed = state.value.listed ?: return
        if (state.value.busy) return
        state.update { it.copy(busy = true, message = null) }
        viewModelScope.launch {
            try {
                if (listed) api.removeLater(mediaType, id) else api.addLater(LaterAdd(mediaType, id = id))
                state.update { it.copy(listed = !listed) }
            } catch (error: IOException) {
                state.update { it.copy(message = describeError(error, "Up Later did not change.")) }
            } finally {
                state.update { it.copy(busy = false) }
            }
        }
    }

    /** Marks the movie watched, or clears it, then reads the page again. */
    fun toggleWatched() {
        val detail = readyDetail() ?: return
        if (detail.mediaType != MediaTypes.MOVIE || state.value.busy) return
        val watched = detail.progress?.watched == true
        state.update { it.copy(busy = true, message = null) }
        viewModelScope.launch {
            try {
                api.setWatched(MediaTypes.MOVIE, detail.id, !watched)
                load()
            } catch (error: IOException) {
                state.update { it.copy(message = describeError(error, "That did not change. Try again.")) }
            } finally {
                state.update { it.copy(busy = false) }
            }
        }
    }

    /** Marks one episode watched, or clears it, then reads the page again so the next episode moves on. */
    fun toggleEpisodeWatched(episode: WatchEpisode) {
        if (state.value.markingEpisode != null) return
        val watched = episode.progress?.watched == true
        state.update { it.copy(markingEpisode = episode.id, message = null) }
        viewModelScope.launch {
            try {
                api.setWatched(episode.mediaType, episode.id, !watched)
                reload()
            } catch (error: IOException) {
                state.update { it.copy(message = describeError(error, "That did not change. Try again.")) }
            } finally {
                state.update { it.copy(markingEpisode = null) }
            }
        }
    }

    /** Marks a series, a season or everything up to an episode in one request, then reads the page again. */
    private fun markSeries(mark: SeriesMark) {
        if (state.value.busy) return
        state.update { it.copy(busy = true, message = null) }
        viewModelScope.launch {
            try {
                api.setSeriesWatched(mark)
                reload()
            } catch (error: IOException) {
                state.update { it.copy(message = describeError(error, "That did not change. Try again.")) }
            } finally {
                state.update { it.copy(busy = false) }
            }
        }
    }

    /** The person page of a cast or crew member. Anime credits come from AniList, the rest from TMDB. */
    fun openPerson(personId: Long) = send(NavTarget.Person(if (mediaType == MediaTypes.ANIME) "anilist" else "tmdb", personId))

    fun open(card: WatchCard) {
        cardTarget(card)?.let(::send)
    }

    /** The browse page of movies or shows filtered to one keyword, as the web keyword chips open it. */
    fun openKeyword(keyword: String) =
        send(NavTarget.Browse(if (mediaType == MediaTypes.MOVIE) BrowseSections.MOVIES else BrowseSections.SHOWS, keyword = keyword))

    fun showAllKeywords() = state.update { it.copy(allKeywords = true) }

    /** Plays the bookmarked item from the bookmark's second. */
    fun playBookmark(bookmark: Bookmark) =
        send(NavTarget.Play(PlayerRequest(bookmark.mediaType, bookmark.mediaId, floor(bookmark.position))))

    /** Clips open the Clips page, where they play and share. */
    fun openClips() = send(NavTarget.Section(TopSection.Clips))

    fun openTitle(mediaType: String, id: Long) = send(NavTarget.Detail(mediaType, id))

    private var resumedOnce = false

    /** Reads again each time the screen comes back, such as from the player, so progress is current. */
    fun onResume() {
        if (resumedOnce) load() else resumedOnce = true
    }

    /** Reads the detail. */
    fun load() {
        viewModelScope.launch { reload() }
    }

    private suspend fun reload() {
        val loaded = try {
            LoadState.Ready(api.item(mediaType, id))
        } catch (error: IOException) {
            if (state.value.detail is LoadState.Ready) return
            LoadState.Failed(describeError(error, "This title could not be loaded."))
        }
        state.update { current ->
            val seasonIndex = if (current.detail is LoadState.Ready) {
                current.seasonIndex
            } else {
                startSeason((loaded as? LoadState.Ready)?.value)
            }
            current.copy(detail = loaded, seasonIndex = seasonIndex)
        }
        (loaded as? LoadState.Ready)?.value?.let(::loadVersions)
    }

    /** The version Play starts, read when the movie has several. The page plays the server's pick when this fails. */
    private fun loadVersions(detail: WatchDetail) {
        val source = versionSource ?: return
        if (detail.mediaType != MediaTypes.MOVIE || !detail.playable || detail.versions.size < 2) {
            state.update { it.copy(version = null) }
            return
        }
        state.update { it.copy(version = (it.version ?: VersionChoiceState()).copy(versions = detail.versions)) }
        viewModelScope.launch {
            try {
                val answer = source.versions(MediaTypes.MOVIE, detail.id)
                state.update { current ->
                    current.copy(
                        version = current.version?.copy(
                            fileId = answer.rememberedFileId ?: answer.defaultFileId,
                            remembered = answer.rememberedFileId != null,
                        ),
                    )
                }
            } catch (_: IOException) {
                // Play leaves the choice to the server.
            }
        }
    }

    /** Remembers the picked version for the profile, or forgets it when fileId is null, then reads the pick again. */
    fun chooseVersion(fileId: Long?) {
        val source = versionSource ?: return
        val detail = readyDetail() ?: return
        val current = state.value.version ?: return
        if (current.saving) return
        state.update { it.copy(version = current.copy(fileId = fileId ?: current.fileId, remembered = fileId != null, saving = true, error = null)) }
        viewModelScope.launch {
            try {
                source.choose(MediaTypes.MOVIE, detail.id, fileId)
                if (fileId == null) loadVersions(detail)
            } catch (error: IOException) {
                state.update { it.copy(version = current.copy(error = describeError(error, "The version could not be saved."))) }
            } finally {
                state.update { it.copy(version = it.version?.copy(saving = false)) }
            }
        }
    }

    /** Plays a trailer, featurette or other extra of the title. */
    fun playExtra(extra: WatchExtra) = send(NavTarget.Play(PlayerRequest(MediaTypes.EXTRA, extra.id)))

    fun selectSeason(index: Int) = state.update { it.copy(seasonIndex = index) }

    /** Starts a play button's item, on the chosen version for a movie that has several. */
    fun play(action: PlayAction) {
        val fileId = state.value.version?.fileId?.takeIf { action.request.mediaType == MediaTypes.MOVIE }
        send(NavTarget.Play(if (fileId != null) action.request.copy(fileId = fileId) else action.request))
    }

    /** Plays an episode from its progress. A multi-part episode is one item, and the player opens its next part itself. */
    fun playEpisode(episode: WatchEpisode) {
        if (!episode.playable) return
        val start = startFor(episode.progress)
        send(NavTarget.Play(PlayerRequest(episode.mediaType, episode.id, start)))
    }

    /** Plays the album from the chosen track, with the tracks after it queued. */
    fun playTrack(track: WatchTrack) {
        val detail = readyDetail() ?: return
        val tracks = detail.tracks.filter { it.playable }
        val index = tracks.indexOfFirst { it.id == track.id }
        if (index < 0) return
        queueTracks(tracks.drop(index))
    }

    fun openCollection(id: Long) = send(NavTarget.Collection(id))

    /** Shuffles a series through the server, or the tracks of an album here. */
    fun shuffle() {
        val detail = readyDetail() ?: return
        if (detail.mediaType == MediaTypes.ALBUM) {
            queueTracks(detail.tracks.filter { it.playable }.shuffled())
            return
        }
        if (state.value.shuffling) return
        state.update { it.copy(shuffling = true, message = null) }
        viewModelScope.launch {
            try {
                val target = startQueue(api.shuffle(detail.mediaType, detail.id.toString()), playQueue)
                if (target == null) state.update { it.copy(message = "Nothing here can play yet.") } else send(target)
            } catch (error: IOException) {
                state.update { it.copy(message = describeError(error, "Shuffle did not start. Try again.")) }
            } finally {
                state.update { it.copy(shuffling = false) }
            }
        }
    }

    // Show playback choices

    /** Autoplay for this series. Null follows the profile's setting. */
    fun setAutoplay(autoplay: Boolean?) = savePreferences(JsonObject(mapOf("autoplayNext" to (autoplay?.let(::JsonPrimitive) ?: JsonNull))))

    /** Forgets the audio and subtitle the player remembered for this series. */
    fun forgetTracks() = savePreferences(JsonObject(mapOf("audioLanguage" to JsonNull, "subtitle" to JsonNull)))

    private fun savePreferences(update: JsonObject) {
        if (state.value.preferencesBusy) return
        state.update { it.copy(preferencesBusy = true, message = null) }
        viewModelScope.launch {
            try {
                val stored = api.saveShowPreferences(mediaType, id, update)
                state.update { it.copy(preferences = stored) }
            } catch (error: IOException) {
                state.update { it.copy(message = describeError(error, "The choice was not saved.")) }
            } finally {
                state.update { it.copy(preferencesBusy = false) }
            }
        }
    }

    // Catch-up plan

    fun pickCatchupDay(day: String) = state.update { it.copy(catchupDay = day) }

    /** Saves the plan to finish by the picked day, else by the stored day. */
    fun saveCatchup() {
        val plan = state.value.catchup ?: return
        if (state.value.catchupBusy) return
        val day = state.value.catchupDay ?: plan.targetDate
        state.update { it.copy(catchupBusy = true, catchupError = null) }
        viewModelScope.launch {
            try {
                val saved = api.saveCatchupPlan(mediaType, id, day)
                state.update { it.copy(catchup = saved, catchupDay = null) }
            } catch (error: IOException) {
                state.update { it.copy(catchupError = describeError(error, "The plan did not change.")) }
            } finally {
                state.update { it.copy(catchupBusy = false) }
            }
        }
    }

    fun removeCatchup() {
        if (state.value.catchupBusy) return
        state.update { it.copy(catchupBusy = true, catchupError = null) }
        viewModelScope.launch {
            try {
                api.removeCatchupPlan(mediaType, id)
                val fresh = api.catchupPlan(mediaType, id)
                state.update { it.copy(catchup = fresh, catchupDay = null) }
            } catch (error: IOException) {
                state.update { it.copy(catchupError = describeError(error, "The plan did not change.")) }
            } finally {
                state.update { it.copy(catchupBusy = false) }
            }
        }
    }

    // More menus and their dialogs

    fun openMenu(target: MenuTarget) = state.update { it.copy(menu = target) }

    fun closeMenu() = state.update { it.copy(menu = null) }

    /** The entries of the open menu. */
    fun menuEntries(target: MenuTarget): List<MenuEntry> {
        val detail = readyDetail() ?: return emptyList()
        return when (target) {
            MenuTarget.Title -> DetailActions.titleEntries(detail)
            MenuTarget.Listening -> DetailActions.albumEntries(detail)
            MenuTarget.Season -> detail.seasons.getOrNull(state.value.seasonIndex)?.let { DetailActions.seasonEntries(detail, it) }.orEmpty()
            is MenuTarget.Episode -> DetailActions.episodeEntries(detail, target.episode)
        }
    }

    /** Runs a menu entry. The menu closes first, and dialogs open over the page. */
    fun select(target: MenuTarget, entry: MenuEntry) {
        val detail = readyDetail() ?: return
        state.update { it.copy(menu = null) }
        val episode = (target as? MenuTarget.Episode)?.episode
        when (entry.action) {
            MenuAction.Collections -> openCollections(detail)
            MenuAction.Tracks -> openTracks(detail)
            MenuAction.MediaInfo -> if (episode != null) {
                openInfo(episode.mediaType, episode.id, "${detail.title}, ${DetailActions.episodeLabel(episode)}")
            } else {
                DetailActions.fileTarget(detail)?.let { (type, fileOwner) -> openInfo(type, fileOwner, DetailActions.fileTitle(detail)) }
            }

            MenuAction.Markers -> if (episode != null) {
                startMarkers(episode.mediaType, episode.id, "${detail.title}, ${DetailActions.episodeLabel(episode)}")
            } else {
                startMarkers(detail.mediaType, detail.id, detail.title)
            }

            MenuAction.Delete -> state.update { it.copy(dialog = DetailDialog.Delete()) }
            MenuAction.Watched -> episode?.let(::toggleEpisodeWatched)
            MenuAction.MarkWatched, MenuAction.MarkUnwatched -> entry.mark?.let(::markSeries)
            MenuAction.PlayFromStart -> episode?.let { send(NavTarget.Play(PlayerRequest(it.mediaType, it.id, 0.0))) }
            MenuAction.Version -> episode?.let { openEpisodeVersions(detail, it) }
            MenuAction.Extra -> entry.extra?.let(::playExtra)
            MenuAction.Playlist -> openPlaylists()
        }
    }

    // Album listening

    /** Likes the album, or takes the like back. The heart changes at once and the server's answer settles it. */
    fun toggleLike() {
        val current = state.value.listening ?: return
        if (state.value.listeningSaving) return
        val next = !current.liked
        saveListening(current.copy(liked = next), JsonObject(mapOf("liked" to JsonPrimitive(next))))
    }

    /** Rates the album from 1 to 5 stars. Choosing the current rating again clears it. */
    fun rate(stars: Int) {
        val current = state.value.listening ?: return
        if (state.value.listeningSaving) return
        val clear = current.rating == stars
        val change = if (clear) JsonObject(mapOf("clearRating" to JsonPrimitive(true))) else JsonObject(mapOf("rating" to JsonPrimitive(stars)))
        saveListening(current.copy(rating = if (clear) null else stars), change)
    }

    private fun saveListening(shown: ListeningState, change: JsonObject) {
        val before = state.value.listening
        state.update { it.copy(listening = shown, listeningSaving = true, message = null) }
        viewModelScope.launch {
            try {
                val answer = api.setRating(MediaTypes.ALBUM, id, change)
                state.update { it.copy(listening = it.listening?.copy(liked = answer.liked, rating = answer.rating)) }
            } catch (error: IOException) {
                state.update { it.copy(listening = before, message = describeError(error, "That did not change. Try again.")) }
            } finally {
                state.update { it.copy(listeningSaving = false) }
            }
        }
    }

    private fun openPlaylists() {
        state.update { it.copy(dialog = DetailDialog.Playlists()) }
        viewModelScope.launch {
            val loaded = try {
                LoadState.Ready(DetailActions.editablePlaylists(api.playlists()))
            } catch (error: IOException) {
                LoadState.Failed(describeError(error, "The playlists could not load."))
            }
            updateDialog { dialog -> (dialog as? DetailDialog.Playlists)?.copy(playlists = loaded) ?: dialog }
        }
    }

    /** Adds every song of the album to the playlist, the ones already there skipped. */
    fun addToPlaylist(playlist: PlaylistSummary) {
        val dialog = state.value.dialog as? DetailDialog.Playlists ?: return
        if (dialog.busy) return
        updateDialog { (it as? DetailDialog.Playlists)?.copy(busy = true, error = null) ?: it }
        viewModelScope.launch {
            try {
                val answer = api.addAlbumToPlaylist(playlist.id, id)
                val result = DetailActions.playlistResult(playlist.name, answer.added, answer.skipped)
                updateDialog { current ->
                    if (current !is DetailDialog.Playlists) return@updateDialog current
                    val listed = (current.playlists as? LoadState.Ready)?.value.orEmpty()
                    val counted = listed.map { if (it.id == playlist.id) it.copy(trackCount = it.trackCount + answer.added) else it }
                    current.copy(playlists = LoadState.Ready(counted), result = result)
                }
            } catch (error: IOException) {
                updateDialog { (it as? DetailDialog.Playlists)?.copy(error = describeError(error, "The songs could not be added.")) ?: it }
            } finally {
                updateDialog { (it as? DetailDialog.Playlists)?.copy(busy = false) ?: it }
            }
        }
    }

    /** Makes a private playlist named name and adds the album's songs to it. */
    fun createPlaylist(name: String) {
        val trimmed = name.trim()
        val dialog = state.value.dialog as? DetailDialog.Playlists ?: return
        if (trimmed.isEmpty() || dialog.busy) return
        updateDialog { (it as? DetailDialog.Playlists)?.copy(busy = true, error = null) ?: it }
        viewModelScope.launch {
            try {
                val created = api.createPlaylist(trimmed)
                val answer = api.addAlbumToPlaylist(created.id, id)
                val made = PlaylistSummary(created.id, trimmed, kind = "manual", trackCount = answer.added, canEdit = true)
                updateDialog { current ->
                    if (current !is DetailDialog.Playlists) return@updateDialog current
                    val listed = (current.playlists as? LoadState.Ready)?.value.orEmpty()
                    current.copy(
                        playlists = LoadState.Ready(listOf(made) + listed),
                        result = DetailActions.playlistResult(trimmed, answer.added, answer.skipped),
                    )
                }
            } catch (error: IOException) {
                updateDialog { (it as? DetailDialog.Playlists)?.copy(error = describeError(error, "The playlist could not be made.")) ?: it }
            } finally {
                updateDialog { (it as? DetailDialog.Playlists)?.copy(busy = false) ?: it }
            }
        }
    }

    fun closeDialog() {
        analysisJob?.cancel()
        analysisJob = null
        state.update { it.copy(dialog = null) }
    }

    private fun updateDialog(change: (DetailDialog) -> DetailDialog?) = state.update { current ->
        val dialog = current.dialog ?: return@update current
        current.copy(dialog = change(dialog))
    }

    private fun openInfo(type: String, itemId: Long, title: String) {
        state.update { it.copy(dialog = DetailDialog.Info(title, LoadState.Loading)) }
        viewModelScope.launch {
            val loaded = try {
                LoadState.Ready(api.mediaInfo(type, itemId))
            } catch (error: IOException) {
                LoadState.Failed(describeError(error, "The media info could not load."))
            }
            updateDialog { dialog -> if (dialog is DetailDialog.Info) dialog.copy(info = loaded) else dialog }
        }
    }

    private fun openCollections(detail: WatchDetail) {
        state.update { it.copy(dialog = DetailDialog.Collections(inside = detail.collections.map { ref -> ref.id }.toSet())) }
        viewModelScope.launch {
            val loaded = try {
                LoadState.Ready(api.collections(includeOutOfSeason = true).filter { it.kind == "manual" && it.canEdit && !it.isSystem })
            } catch (error: IOException) {
                LoadState.Failed(describeError(error, "The collections could not load."))
            }
            updateDialog { dialog -> if (dialog is DetailDialog.Collections) dialog.copy(collections = loaded) else dialog }
        }
    }

    /** Puts the title in the collection, or takes it out when it holds it already. */
    fun toggleCollection(collectionId: Long) {
        val dialog = state.value.dialog as? DetailDialog.Collections ?: return
        if (dialog.busyId != null) return
        val holding = collectionId in dialog.inside
        updateDialog { (it as? DetailDialog.Collections)?.copy(busyId = collectionId, error = null) ?: it }
        viewModelScope.launch {
            try {
                if (holding) api.removeFromCollection(collectionId, mediaType, id) else api.addToCollection(collectionId, mediaType, id)
                updateDialog { current ->
                    if (current !is DetailDialog.Collections) return@updateDialog current
                    current.copy(inside = if (holding) current.inside - collectionId else current.inside + collectionId)
                }
                refreshQuietly()
            } catch (error: IOException) {
                updateDialog { (it as? DetailDialog.Collections)?.copy(error = describeError(error, "The collection did not change.")) ?: it }
            } finally {
                updateDialog { (it as? DetailDialog.Collections)?.copy(busyId = null) ?: it }
            }
        }
    }

    /** Makes a manual collection named name that holds the title. */
    fun createCollection(name: String) {
        val trimmed = name.trim()
        val dialog = state.value.dialog as? DetailDialog.Collections ?: return
        if (trimmed.isEmpty() || dialog.creating) return
        updateDialog { (it as? DetailDialog.Collections)?.copy(creating = true, error = null) ?: it }
        viewModelScope.launch {
            try {
                val created = api.createCollection(trimmed, mediaType, id)
                updateDialog { current ->
                    if (current !is DetailDialog.Collections) return@updateDialog current
                    val listed = (current.collections as? LoadState.Ready)?.value.orEmpty()
                    current.copy(collections = LoadState.Ready(listed + created), inside = current.inside + created.id)
                }
                refreshQuietly()
            } catch (error: IOException) {
                updateDialog { (it as? DetailDialog.Collections)?.copy(error = describeError(error, "The collection was not made.")) ?: it }
            } finally {
                updateDialog { (it as? DetailDialog.Collections)?.copy(creating = false) ?: it }
            }
        }
    }

    private fun openTracks(detail: WatchDetail) {
        val (fileType, fileId) = DetailActions.fileTarget(detail) ?: return
        state.update { it.copy(dialog = DetailDialog.Tracks(detail.mediaType)) }
        viewModelScope.launch {
            try {
                val preferences = api.showPreferences(detail.mediaType, detail.id)
                val file = api.mediaInfo(fileType, fileId).files.firstOrNull()
                updateDialog { dialog ->
                    if (dialog !is DetailDialog.Tracks) return@updateDialog dialog
                    dialog.copy(
                        preferences = preferences,
                        file = file,
                        loading = false,
                        audio = DetailActions.storedAudio(preferences),
                        subtitle = DetailActions.storedSubtitle(preferences),
                    )
                }
            } catch (error: IOException) {
                updateDialog { (it as? DetailDialog.Tracks)?.copy(loading = false, error = describeError(error, "The tracks could not load.")) ?: it }
            }
        }
    }

    fun pickAudio(value: String) = updateDialog { (it as? DetailDialog.Tracks)?.copy(audio = value) ?: it }

    fun pickSubtitle(value: String) = updateDialog { (it as? DetailDialog.Tracks)?.copy(subtitle = value) ?: it }

    /** Saves the picked tracks the way the player remembers a pick, then closes the dialog. */
    fun saveTracks() {
        val dialog = state.value.dialog as? DetailDialog.Tracks ?: return
        if (dialog.saving || dialog.loading) return
        updateDialog { (it as? DetailDialog.Tracks)?.copy(saving = true, error = null) ?: it }
        viewModelScope.launch {
            try {
                val stored = api.saveShowPreferences(
                    mediaType,
                    id,
                    DetailActions.trackUpdate(dialog.file, dialog.audio, dialog.subtitle, dialog.preferences),
                )
                state.update { it.copy(dialog = null, preferences = if (series) stored else it.preferences) }
            } catch (error: IOException) {
                updateDialog { (it as? DetailDialog.Tracks)?.copy(saving = false, error = describeError(error, "The tracks were not saved.")) ?: it }
            }
        }
    }

    fun setDeleteFiles(deleteFiles: Boolean) = updateDialog { (it as? DetailDialog.Delete)?.copy(deleteFiles = deleteFiles) ?: it }

    /** Removes the title from the library, and its files when chosen, then goes home. */
    fun confirmDelete() {
        val dialog = state.value.dialog as? DetailDialog.Delete ?: return
        if (dialog.busy) return
        updateDialog { (it as? DetailDialog.Delete)?.copy(busy = true, error = null) ?: it }
        viewModelScope.launch {
            try {
                api.deleteTitle(mediaType, id, dialog.deleteFiles)
                state.update { it.copy(dialog = null) }
                send(NavTarget.Section(TopSection.Home))
            } catch (error: IOException) {
                updateDialog { (it as? DetailDialog.Delete)?.copy(busy = false, error = describeError(error, "The title was not deleted.")) ?: it }
            }
        }
    }

    private fun startMarkers(type: String, itemId: Long, title: String) {
        viewModelScope.launch {
            try {
                val answer = api.analyzeNow(type, itemId)
                state.update { it.copy(dialog = DetailDialog.Analysis(title, answer.files)) }
                analysisJob?.cancel()
                analysisJob = viewModelScope.launch { followAnalysis(type, itemId) }
            } catch (error: IOException) {
                state.update { it.copy(message = describeError(error, "The search for the intro and credits did not start.")) }
            }
        }
    }

    /** Reads the results again while the dialog is open, so markers show as they are found. */
    private suspend fun followAnalysis(type: String, itemId: Long) {
        while (state.value.dialog is DetailDialog.Analysis) {
            val loaded = try {
                LoadState.Ready(api.itemAnalysis(type, itemId))
            } catch (error: IOException) {
                LoadState.Failed(describeError(error, "Failed to load the results."))
            }
            updateDialog { (it as? DetailDialog.Analysis)?.copy(result = loaded) ?: it }
            delay(ANALYSIS_REFRESH_MILLIS)
        }
    }

    private fun openEpisodeVersions(detail: WatchDetail, episode: WatchEpisode) {
        val title = "${detail.title}, ${DetailActions.episodeLabel(episode)}"
        state.update { it.copy(dialog = DetailDialog.EpisodeVersion(title, episode, VersionChoiceState(versions = episode.versions))) }
        val source = versionSource ?: return
        viewModelScope.launch {
            try {
                val answer = source.versions(episode.mediaType, episode.id)
                updateDialog { dialog ->
                    (dialog as? DetailDialog.EpisodeVersion)?.copy(
                        choice = dialog.choice.copy(
                            versions = answer.versions.ifEmpty { episode.versions },
                            fileId = answer.rememberedFileId ?: answer.defaultFileId,
                            remembered = answer.rememberedFileId != null,
                        ),
                    ) ?: dialog
                }
            } catch (_: IOException) {
                // The list shows without a mark, and a pick still saves.
            }
        }
    }

    /** Remembers the episode version for the show, or forgets it when fileId is null. */
    fun chooseEpisodeVersion(fileId: Long?) {
        val source = versionSource ?: return
        val dialog = state.value.dialog as? DetailDialog.EpisodeVersion ?: return
        if (dialog.choice.saving) return
        val episode = dialog.episode
        updateDialog { (it as? DetailDialog.EpisodeVersion)?.copy(choice = it.choice.copy(saving = true, error = null)) ?: it }
        viewModelScope.launch {
            try {
                source.choose(episode.mediaType, episode.id, fileId)
                val answer = source.versions(episode.mediaType, episode.id)
                updateDialog { current ->
                    (current as? DetailDialog.EpisodeVersion)?.copy(
                        choice = current.choice.copy(
                            fileId = answer.rememberedFileId ?: answer.defaultFileId,
                            remembered = answer.rememberedFileId != null,
                            saving = false,
                        ),
                    ) ?: current
                }
            } catch (error: IOException) {
                updateDialog { current ->
                    (current as? DetailDialog.EpisodeVersion)?.copy(
                        choice = current.choice.copy(saving = false, error = describeError(error, "The version could not be saved.")),
                    ) ?: current
                }
            }
        }
    }

    private suspend fun refreshQuietly() {
        try {
            val fresh = api.item(mediaType, id)
            state.update { it.copy(detail = LoadState.Ready(fresh)) }
        } catch (_: IOException) {
            // The page keeps the last read.
        }
    }

    private fun queueTracks(tracks: List<WatchTrack>) {
        val first = tracks.firstOrNull() ?: return
        if (tracks.size > 1) {
            playQueue.set(tracks.map { QueueEntry(MediaTypes.TRACK, it.id, it.title) })
        } else {
            playQueue.clear()
        }
        send(NavTarget.Play(PlayerRequest(MediaTypes.TRACK, first.id), keepQueue = true))
    }

    /** Whether the page shows the downloads of this item still on their way, which needs the playback calls. */
    val showsArriving: Boolean get() = playback != null && mediaType in ARRIVING_TYPES

    /** The downloads of this item still on their way, for the arriving banner. */
    suspend fun arriving(): ArrivingList = playback?.arriving(mediaType, id) ?: ArrivingList()

    /** Asks for the start of a downloading file and reports whether enough of it is there to play. */
    suspend fun preparePartial(mediaType: String, mediaId: Long): PartialReadiness =
        playback?.preparePartial(mediaType, mediaId) ?: PartialReadiness()

    /** Opens the player on an item that is still downloading. */
    fun playWhileDownloading(request: PlayerRequest) = send(NavTarget.Play(request))

    private fun send(target: NavTarget) {
        targets.trySend(target)
    }

    private fun readyDetail(): WatchDetail? = (state.value.detail as? LoadState.Ready)?.value

    companion object {
        private val VIDEO_TYPES = setOf(MediaTypes.MOVIE, MediaTypes.SHOW, MediaTypes.ANIME)
        private val ARRIVING_TYPES = VIDEO_TYPES
        private const val ANALYSIS_REFRESH_MILLIS = 5_000L

        /** The season of the next episode, else the first regular season. */
        fun startSeason(detail: WatchDetail?): Int {
            if (detail == null || detail.seasons.isEmpty()) return 0
            val next = detail.next
            if (next != null) {
                val index = detail.seasons.indexOfFirst { season ->
                    season.episodes.any { it.id == next.id && it.mediaType == next.mediaType }
                }
                if (index >= 0) return index
            }
            return detail.seasons.indexOfFirst { it.seasonNumber > 0 }.coerceAtLeast(0)
        }

        /** Where an item starts. Unfinished progress resumes, a finished item starts over, and the server decides without progress. */
        fun startFor(progress: CardProgress?): Double? = progress?.let { if (it.resumable) it.position else 0.0 }

        /**
         * The play buttons in the web order. A movie plays or resumes, and a series plays or
         * resumes its next episode, or plays again once nothing is left. Play from start follows
         * either only when there is progress.
         */
        fun playActions(detail: WatchDetail): List<PlayAction> {
            if (!detail.playable) return emptyList()
            return when (detail.mediaType) {
                MediaTypes.MOVIE -> {
                    val resumeAt = DetailActions.resumeAt(detail)
                    if (resumeAt != null) {
                        listOf(
                            PlayAction("Resume from ${formatClock(resumeAt)}", PlayerRequest(MediaTypes.MOVIE, detail.id, resumeAt), true),
                            PlayAction("Play from start", PlayerRequest(MediaTypes.MOVIE, detail.id, 0.0), false),
                        )
                    } else {
                        listOf(PlayAction("Play", PlayerRequest(MediaTypes.MOVIE, detail.id, 0.0), false))
                    }
                }

                MediaTypes.SHOW, MediaTypes.ANIME -> {
                    val next = detail.next
                    val again = detail.again
                    if (next != null) {
                        val resume = next.resumePosition > 0
                        val label = if (resume) "Resume ${next.title}" else "Play ${next.title}"
                        val play = PlayAction(label, PlayerRequest(next.mediaType, next.id, next.resumePosition), resume)
                        if (resume) listOf(play, PlayAction("Play from start", PlayerRequest(next.mediaType, next.id, 0.0), false)) else listOf(play)
                    } else if (again != null) {
                        listOf(PlayAction("Play again", PlayerRequest(again.mediaType, again.id, 0.0), false))
                    } else {
                        val first = detail.seasons.flatMap { it.episodes }.firstOrNull { it.playable } ?: return emptyList()
                        listOf(PlayAction("Play", PlayerRequest(first.mediaType, first.id, 0.0), false))
                    }
                }

                else -> emptyList()
            }
        }

        /** Seconds as 1:02:03 or 4:05. */
        fun formatClock(seconds: Double): String {
            val total = seconds.toLong().coerceAtLeast(0)
            val hours = total / 3600
            val minutes = (total % 3600) / 60
            val secs = total % 60
            return if (hours > 0) "%d:%02d:%02d".format(hours, minutes, secs) else "%d:%02d".format(minutes, secs)
        }
    }
}
