package com.kinora.tv.core.api

import com.kinora.tv.core.model.AnalysisStart
import com.kinora.tv.core.model.ArtistPage
import com.kinora.tv.core.model.Bookmark
import com.kinora.tv.core.model.BookmarkCreate
import com.kinora.tv.core.model.BookmarkList
import com.kinora.tv.core.model.BrowseFilters
import com.kinora.tv.core.model.BrowseOptions
import com.kinora.tv.core.model.BrowsePage
import com.kinora.tv.core.model.BrowseSummary
import com.kinora.tv.core.model.CatchupList
import com.kinora.tv.core.model.CatchupPlan
import com.kinora.tv.core.model.CatchupSave
import com.kinora.tv.core.model.Clip
import com.kinora.tv.core.model.ClipCreate
import com.kinora.tv.core.model.ClipLinkRequest
import com.kinora.tv.core.model.ClipList
import com.kinora.tv.core.model.ClipPeople
import com.kinora.tv.core.model.ClipShareRequest
import com.kinora.tv.core.model.CollectionCreate
import com.kinora.tv.core.model.CollectionItemRef
import com.kinora.tv.core.model.CurrentUser
import com.kinora.tv.core.model.FrameLinks
import com.kinora.tv.core.model.FrameMoment
import com.kinora.tv.core.model.FrameRequest
import com.kinora.tv.core.model.ItemAnalysis
import com.kinora.tv.core.model.LaterAdd
import com.kinora.tv.core.model.LaterList
import com.kinora.tv.core.model.LaterState
import com.kinora.tv.core.model.ListeningMap
import com.kinora.tv.core.model.MediaInfo
import com.kinora.tv.core.model.MediaRequest
import com.kinora.tv.core.model.MediaRequestCreate
import com.kinora.tv.core.model.PersonPage
import com.kinora.tv.core.model.PickerFilters
import com.kinora.tv.core.model.PickerOptions
import com.kinora.tv.core.model.PickerPage
import com.kinora.tv.core.model.PlaylistAddAnswer
import com.kinora.tv.core.model.PlaylistAlbumAdd
import com.kinora.tv.core.model.PlaylistCreate
import com.kinora.tv.core.model.PlaylistDetail
import com.kinora.tv.core.model.PlaylistList
import com.kinora.tv.core.model.QuoteResults
import com.kinora.tv.core.model.RatingAnswer
import com.kinora.tv.core.model.ReviewShare
import com.kinora.tv.core.model.SelectProfileRequest
import com.kinora.tv.core.model.SeriesMark
import com.kinora.tv.core.model.ShowPreferences
import com.kinora.tv.core.model.SimilarTitles
import com.kinora.tv.core.model.SoundtrackAlbums
import com.kinora.tv.core.model.SoundtrackTitles
import com.kinora.tv.core.model.TitleMoments
import com.kinora.tv.core.model.TrackLyrics
import com.kinora.tv.core.model.ViewerProfile
import com.kinora.tv.core.model.WatchCard
import com.kinora.tv.core.model.WatchCollection
import com.kinora.tv.core.model.WatchCollectionItems
import com.kinora.tv.core.model.WatchCollectionList
import com.kinora.tv.core.model.WatchDetail
import com.kinora.tv.core.model.WatchHome
import com.kinora.tv.core.model.WatchRowPage
import com.kinora.tv.core.model.WatchSearchResults
import com.kinora.tv.core.model.WatchShuffle
import com.kinora.tv.core.model.WatchedMark
import com.kinora.tv.core.model.YearReview
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import okhttp3.HttpUrl
import okhttp3.Request

/** The signed-in routes the TV app uses. The transport adds the access token and refreshes it. */
class KinoraApi(private val transport: ApiTransport) {
    // Account and profiles

    suspend fun currentUser(): CurrentUser = transport.get(transport.url("auth", "me"), CurrentUser.serializer())

    suspend fun profiles(): List<ViewerProfile> = transport.get(transport.url("profiles"), ListSerializer(ViewerProfile.serializer()))

    suspend fun activeProfile(): ViewerProfile = transport.get(transport.url("profiles", "active"), ViewerProfile.serializer())

    /** Watches as the profile on this sign-in. Throws ApiException 403 for a wrong PIN and 429 after too many. */
    suspend fun selectProfile(profileId: Long, pin: String?): ViewerProfile = transport.post(
        transport.url("profiles", profileId.toString(), "select"),
        SelectProfileRequest.serializer(),
        SelectProfileRequest(pin),
        ViewerProfile.serializer(),
    )

    /** Creates a profile from the editor's fields. Throws ApiException 403 while a kids profile is active. */
    suspend fun createProfile(fields: JsonObject): ViewerProfile = transport.decode(
        transport.execute(Request.Builder().url(transport.url("profiles")).post(jsonOf(fields)).build()),
        ViewerProfile.serializer(),
    )

    /** Changes a profile. A field sent as null is cleared, and a field left out stays as it is. */
    suspend fun updateProfile(profileId: Long, fields: JsonObject): ViewerProfile = transport.decode(
        transport.execute(Request.Builder().url(transport.url("profiles", profileId.toString())).patch(jsonOf(fields)).build()),
        ViewerProfile.serializer(),
    )

    suspend fun deleteProfile(profileId: Long) = delete(transport.url("profiles", profileId.toString()))

    // Watch home, rows and details

    suspend fun home(): WatchHome = transport.get(transport.url("watch", "home"), WatchHome.serializer())

    suspend fun rowPage(rowId: String, offset: Int, limit: Int): WatchRowPage = transport.get(
        transport.url("watch", "rows", rowId, query = mapOf("offset" to "$offset", "limit" to "$limit")),
        WatchRowPage.serializer(),
    )

    suspend fun item(mediaType: String, id: Long): WatchDetail =
        transport.get(transport.url("watch", "item", mediaType, id.toString()), WatchDetail.serializer())

    /** The title, overview, year and images of an item without its episodes, tracks or progress. */
    suspend fun itemSummary(mediaType: String, id: Long): WatchDetail = transport.get(
        transport.url("watch", "item", mediaType, id.toString(), query = mapOf("fields" to "summary")),
        WatchDetail.serializer(),
    )

    /** Library matches, then titles that may be requested. type narrows both to movie, show, anime or music, null searches every type. */
    suspend fun search(query: String, type: String? = null): WatchSearchResults =
        transport.get(transport.url("watch", "search", query = mapOf("q" to query, "type" to type)), WatchSearchResults.serializer())

    /** One playable card for the scope, or null when nothing in it can play. */
    suspend fun random(scope: String, value: String? = null, mediaType: String? = null): WatchCard? = try {
        transport.get(
            transport.url("watch", "random", query = mapOf("scope" to scope, "value" to value, "mediaType" to mediaType)),
            WatchCard.serializer(),
        )
    } catch (error: ApiException) {
        if (error.isNotFound) null else throw error
    }

    suspend fun shuffle(scope: String, value: String? = null, mediaType: String? = null): List<WatchCard> = transport.get(
        transport.url("watch", "shuffle", query = mapOf("scope" to scope, "value" to value, "mediaType" to mediaType)),
        WatchShuffle.serializer(),
    ).items

    /** Titles like the given one, up to twenty. */
    suspend fun similar(mediaType: String, id: Long): List<WatchCard> =
        transport.get(transport.url("watch", "similar", mediaType, id.toString()), SimilarTitles.serializer()).items

    suspend fun person(source: String, id: Long): PersonPage =
        transport.get(transport.url("watch", "people", source, id.toString()), PersonPage.serializer())

    /** Marks a movie or episode watched, or clears it. */
    suspend fun setWatched(mediaType: String, mediaId: Long, watched: Boolean) {
        val body = transport.jsonBody(WatchedMark.serializer(), WatchedMark(mediaType, mediaId, watched))
        transport.send(Request.Builder().url(transport.url("playback", "watched")).post(body).build())
    }

    /** Marks many episodes of a series watched or unwatched. Episodes that have not aired stay as they are. */
    suspend fun setSeriesWatched(mark: SeriesMark) {
        val body = transport.jsonBody(SeriesMark.serializer(), mark)
        transport.send(Request.Builder().url(transport.url("playback", "watched", "series")).post(body).build())
    }

    // Pick something

    suspend fun pickerOptions(): PickerOptions = transport.get(transport.url("watch", "picker", "options"), PickerOptions.serializer())

    suspend fun picker(filters: PickerFilters, offset: Int, limit: Int): PickerPage = transport.get(
        pickerUrl(filters, "picker", mapOf("offset" to "$offset", "limit" to "$limit")),
        PickerPage.serializer(),
    )

    /** Playable cards that fit the filters, one per title. count 1 picks one at random. */
    suspend fun pickerShuffle(filters: PickerFilters, count: Int? = null): List<WatchCard> = transport.get(
        pickerUrl(filters, "shuffle", mapOf("count" to count?.toString())),
        WatchShuffle.serializer(),
    ).items

    /** A quick pick row sends only its row, whose filter the server applies, as the web picker does. */
    private fun pickerUrl(filters: PickerFilters, last: String, extra: Map<String, String?>) = transport.url(
        *(if (last == "picker") arrayOf("watch", "picker") else arrayOf("watch", "picker", last)),
        query = if (filters.row != null) mapOf("row" to filters.row) + extra else mapOf(
            "mediaType" to filters.mediaType,
            "maxMinutes" to filters.maxMinutes.takeIf { it > 0 }?.toString(),
            "genre" to filters.genre,
            "mood" to filters.mood,
            "minRating" to filters.minRating.takeIf { it > 0 }?.toString(),
            "unseen" to if (filters.unseen) "true" else null,
            "collection" to filters.collection?.toString(),
        ) + extra,
        repeated = mapOf("keyword" to if (filters.row != null) emptyList() else filters.keywords),
    )

    // Find a line

    suspend fun quotes(query: String): QuoteResults =
        transport.get(transport.url("watch", "quotes", query = mapOf("q" to query)), QuoteResults.serializer())

    // Up Later and catch-up plans

    suspend fun later(): LaterList = transport.get(transport.url("watch", "later"), LaterList.serializer())

    suspend fun laterListed(mediaType: String, id: Long): Boolean = transport.get(
        transport.url("watch", "later", "state", query = mapOf("mediaType" to mediaType, "id" to id.toString())),
        LaterState.serializer(),
    ).listed

    suspend fun addLater(entry: LaterAdd) {
        transport.send(Request.Builder().url(transport.url("watch", "later")).post(transport.jsonBody(LaterAdd.serializer(), entry)).build())
    }

    /** Takes an item off Continue Watching without marking it watched. Playing it brings it back. */
    suspend fun removeFromContinue(mediaType: String, id: Long) =
        delete(transport.url("playback", "continue", mediaType, id.toString()))

    suspend fun removeLater(mediaType: String, id: Long) =
        delete(transport.url("watch", "later", query = mapOf("mediaType" to mediaType, "id" to id.toString())))

    suspend fun removeLaterEntry(entryId: Long) = delete(transport.url("watch", "later", entryId.toString()))

    suspend fun catchupPlans(): CatchupList = transport.get(transport.url("watch", "catchup"), CatchupList.serializer())

    suspend fun removeCatchupPlan(seriesType: String, seriesId: Long) =
        delete(transport.url("watch", "catchup", seriesType, seriesId.toString()))

    // Year in review

    suspend fun review(year: Int?): YearReview =
        transport.get(transport.url("watch", "review", query = mapOf("year" to year?.toString())), YearReview.serializer())

    suspend fun shareReview(year: Int, shared: Boolean): YearReview = transport.decode(
        transport.execute(
            Request.Builder()
                .url(transport.url("watch", "review", year.toString(), "share"))
                .put(transport.jsonBody(ReviewShare.serializer(), ReviewShare(shared)))
                .build(),
        ),
        YearReview.serializer(),
    )

    // Lyrics

    /** A track's lyrics from an LRC file beside it or its tags. */
    suspend fun trackLyrics(trackId: Long): TrackLyrics = transport.get(
        transport.url("music", "tracks", trackId.toString(), "lyrics"),
        TrackLyrics.serializer(),
    )

    // Bookmarks

    suspend fun recentBookmarks(offset: Int, limit: Int): BookmarkList = transport.get(
        transport.url("playback", "bookmarks", "recent", query = mapOf("offset" to "$offset", "limit" to "$limit")),
        BookmarkList.serializer(),
    )

    /** The bookmarks of one item, in position order. */
    suspend fun bookmarks(mediaType: String, mediaId: Long): List<Bookmark> = transport.get(
        transport.url("playback", "bookmarks", query = mapOf("mediaType" to mediaType, "mediaId" to mediaId.toString())),
        BookmarkList.serializer(),
    ).bookmarks

    suspend fun addBookmark(bookmark: BookmarkCreate): Bookmark =
        transport.post(transport.url("playback", "bookmarks"), BookmarkCreate.serializer(), bookmark, Bookmark.serializer())

    suspend fun setBookmarkNote(id: Long, note: String?): Bookmark = transport.decode(
        transport.execute(
            Request.Builder()
                .url(transport.url("playback", "bookmarks", id.toString()))
                .patch(jsonOf(JsonObject(mapOf("note" to JsonPrimitive(note)))))
                .build(),
        ),
        Bookmark.serializer(),
    )

    suspend fun deleteBookmark(id: Long) = delete(transport.url("playback", "bookmarks", id.toString()))

    // Clips

    suspend fun clips(): ClipList = transport.get(transport.url("playback", "clips"), ClipList.serializer())

    suspend fun clip(id: Long): Clip = transport.get(transport.url("playback", "clips", id.toString()), Clip.serializer())

    suspend fun clipPeople(): ClipPeople = transport.get(transport.url("playback", "clips", "people"), ClipPeople.serializer())

    suspend fun createClip(clip: ClipCreate): Clip =
        transport.post(transport.url("playback", "clips"), ClipCreate.serializer(), clip, Clip.serializer())

    suspend fun openClipLink(id: Long, hours: Int): Clip = transport.post(
        transport.url("playback", "clips", id.toString(), "link"),
        ClipLinkRequest.serializer(),
        ClipLinkRequest(hours),
        Clip.serializer(),
    )

    suspend fun endClipLink(id: Long): Clip = transport.decode(
        transport.execute(Request.Builder().url(transport.url("playback", "clips", id.toString(), "link")).delete().build()),
        Clip.serializer(),
    )

    suspend fun shareClip(id: Long, userId: Long): Clip = transport.post(
        transport.url("playback", "clips", id.toString(), "shares"),
        ClipShareRequest.serializer(),
        ClipShareRequest(userId),
        Clip.serializer(),
    )

    suspend fun unshareClip(id: Long, userId: Long): Clip = transport.decode(
        transport.execute(
            Request.Builder().url(transport.url("playback", "clips", id.toString(), "shares", userId.toString())).delete().build(),
        ),
        Clip.serializer(),
    )

    suspend fun deleteClip(id: Long) = delete(transport.url("playback", "clips", id.toString()))

    /** Stream links of a frame of each moment, in request order, null where there is no picture. */
    suspend fun frames(moments: List<FrameMoment>): List<String?> =
        transport.post(transport.url("playback", "frames"), FrameRequest.serializer(), FrameRequest(moments), FrameLinks.serializer()).frames

    // Collections

    suspend fun collections(includeOutOfSeason: Boolean = false): List<WatchCollection> = transport.get(
        transport.url("watch", "collections", query = mapOf("all" to if (includeOutOfSeason) "true" else null)),
        WatchCollectionList.serializer(),
    ).collections

    suspend fun collection(id: Long): WatchCollection =
        transport.get(transport.url("watch", "collections", id.toString()), WatchCollection.serializer())

    suspend fun collectionItems(id: Long, offset: Int, limit: Int): WatchCollectionItems = transport.get(
        transport.url(
            "watch",
            "collections",
            id.toString(),
            "items",
            query = mapOf("offset" to "$offset", "limit" to "$limit"),
        ),
        WatchCollectionItems.serializer(),
    )

    /** Pins the collection to the active profile's home, or removes the pin. */
    suspend fun setCollectionPinned(id: Long, pinned: Boolean) {
        val url = transport.url("watch", "collections", id.toString(), "pin")
        val request = if (pinned) {
            Request.Builder().url(url).post(transport.emptyJsonBody()).build()
        } else {
            Request.Builder().url(url).delete().build()
        }
        transport.send(request)
    }

    // Library browse pages

    /**
     * One page of every movie, show or album the profile may see, in the order and filters given.
     * Only the filters the section offers are sent. keyword narrows the page to one keyword, as a
     * detail page's keyword chips do.
     */
    suspend fun browsePage(
        section: String,
        sort: String,
        filters: BrowseFilters,
        offset: Int,
        limit: Int,
        artistId: Long? = null,
        keyword: String? = null,
    ): BrowsePage = transport.get(
        transport.url(
            "watch",
            "browse",
            section,
            query = mapOf("sort" to sort) + filters.queryFor(section) + mapOf(
                "artist" to artistId?.toString(),
                "keyword" to keyword,
                "offset" to "$offset",
                "limit" to "$limit",
            ),
            repeated = mapOf("genre" to filters.genres),
        ),
        BrowsePage.serializer(),
    )

    /** The counts and images of a section's banner. */
    suspend fun browseSummary(section: String): BrowseSummary =
        transport.get(transport.url("watch", "browse", section, "summary"), BrowseSummary.serializer())

    suspend fun browseOptions(section: String): BrowseOptions =
        transport.get(transport.url("watch", "browse", section, "options"), BrowseOptions.serializer())

    suspend fun browseArtists(sort: String, genres: List<String>, offset: Int, limit: Int): ArtistPage = transport.get(
        transport.url(
            "watch",
            "browse",
            "artists",
            query = mapOf("sort" to sort, "offset" to "$offset", "limit" to "$limit"),
            repeated = mapOf("genre" to genres),
        ),
        ArtistPage.serializer(),
    )

    // Music playlists

    suspend fun playlists(): PlaylistList = transport.get(transport.url("music", "playlists"), PlaylistList.serializer())

    suspend fun playlist(id: Long): PlaylistDetail =
        transport.get(transport.url("music", "playlists", id.toString()), PlaylistDetail.serializer())

    // Detail page menus and sections

    /** Every version of a movie, episode or anime episode with its container, picture and tracks. */
    suspend fun mediaInfo(mediaType: String, id: Long): MediaInfo =
        transport.get(transport.url("watch", "media-info", mediaType, id.toString()), MediaInfo.serializer())

    /** The profile's bookmarks and the account's clips of a movie, show or anime. */
    suspend fun titleMoments(mediaType: String, id: Long): TitleMoments =
        transport.get(transport.url("watch", "item", mediaType, id.toString(), "moments"), TitleMoments.serializer())

    /** Puts a title at the end of a manual collection. */
    suspend fun addToCollection(collectionId: Long, mediaType: String, id: Long) {
        val body = transport.jsonBody(CollectionItemRef.serializer(), CollectionItemRef(mediaType, id))
        transport.send(Request.Builder().url(transport.url("watch", "collections", collectionId.toString(), "items")).post(body).build())
    }

    suspend fun removeFromCollection(collectionId: Long, mediaType: String, id: Long) =
        delete(transport.url("watch", "collections", collectionId.toString(), "items", mediaType, id.toString()))

    /** Makes a manual collection holding the given title. */
    suspend fun createCollection(name: String, mediaType: String, id: Long): WatchCollection = transport.post(
        transport.url("watch", "collections"),
        CollectionCreate.serializer(),
        CollectionCreate(name, items = listOf(CollectionItemRef(mediaType, id))),
        WatchCollection.serializer(),
    )

    /** Removes a movie, show or anime from the library, and its files from disk when deleteFiles is set. */
    suspend fun deleteTitle(mediaType: String, id: Long, deleteFiles: Boolean) {
        val section = when (mediaType) {
            "movie" -> "movies"
            "anime" -> "anime"
            else -> "shows"
        }
        delete(transport.url(section, id.toString(), "delete", query = mapOf("delete_files" to deleteFiles.toString())))
    }

    /** The autoplay and track choices of a series, found from the series or one episode, or the track choices of a movie. */
    suspend fun showPreferences(kind: String, id: Long): ShowPreferences =
        transport.get(transport.url("playback", "show-preferences", kind, id.toString()), ShowPreferences.serializer())

    /** Stores the fields of update. A field sent as null clears the choice, and a field left out keeps it. */
    suspend fun saveShowPreferences(kind: String, id: Long, update: JsonObject): ShowPreferences = transport.decode(
        transport.execute(
            Request.Builder().url(transport.url("playback", "show-preferences", kind, id.toString())).put(jsonOf(update)).build(),
        ),
        ShowPreferences.serializer(),
    )

    /** Starts the intro, credits and thumbnail analysis of a title or episode now. */
    suspend fun analyzeNow(mediaType: String, id: Long): AnalysisStart = transport.decode(
        transport.execute(
            Request.Builder().url(transport.url("media-analysis", mediaType, id.toString())).post(transport.emptyJsonBody()).build(),
        ),
        AnalysisStart.serializer(),
    )

    suspend fun itemAnalysis(mediaType: String, id: Long): ItemAnalysis =
        transport.get(transport.url("media-analysis", mediaType, id.toString()), ItemAnalysis.serializer())

    /** The catch-up plan of a series, which tells whether one is saved and when the next season starts. */
    suspend fun catchupPlan(seriesType: String, seriesId: Long): CatchupPlan =
        transport.get(transport.url("watch", "catchup", seriesType, seriesId.toString()), CatchupPlan.serializer())

    /** Saves a plan to finish the series by targetDate, a YYYY-MM-DD day, or by the premiere when null. */
    suspend fun saveCatchupPlan(seriesType: String, seriesId: Long, targetDate: String?): CatchupPlan = transport.decode(
        transport.execute(
            Request.Builder()
                .url(transport.url("watch", "catchup", seriesType, seriesId.toString()))
                .put(transport.jsonBody(CatchupSave.serializer(), CatchupSave(targetDate)))
                .build(),
        ),
        CatchupPlan.serializer(),
    )

    /** The soundtrack albums of a movie or show. */
    suspend fun soundtracks(mediaType: String, id: Long): SoundtrackAlbums =
        transport.get(transport.url("music", "soundtracks", mediaType, id.toString()), SoundtrackAlbums.serializer())

    /** The movies and shows an album is the soundtrack of. */
    suspend fun soundtrackFor(albumId: Long): SoundtrackTitles =
        transport.get(transport.url("music", "albums", albumId.toString(), "soundtrack-for"), SoundtrackTitles.serializer())

    /** The profile's like, rating and plays of the given albums. */
    suspend fun albumListening(albumIds: List<Long>): ListeningMap = transport.get(
        transport.url("music", "listening", repeated = mapOf("albumId" to albumIds.map(Long::toString))),
        ListeningMap.serializer(),
    )

    /** Likes or unlikes, rates or clears the rating of a track or album, from the fields the change holds. */
    suspend fun setRating(mediaType: String, id: Long, change: JsonObject): RatingAnswer = transport.decode(
        transport.execute(
            Request.Builder()
                .url(transport.url("music", "ratings", mediaType, id.toString()))
                .put(jsonOf(change))
                .build(),
        ),
        RatingAnswer.serializer(),
    )

    /** Makes an empty private manual playlist. */
    suspend fun createPlaylist(name: String): PlaylistDetail = transport.post(
        transport.url("music", "playlists"),
        PlaylistCreate.serializer(),
        PlaylistCreate(name),
        PlaylistDetail.serializer(),
    )

    /** Adds every track of an album to the end of a playlist, skipping the ones already there. */
    suspend fun addAlbumToPlaylist(playlistId: Long, albumId: Long): PlaylistAddAnswer = transport.post(
        transport.url("music", "playlists", playlistId.toString(), "tracks"),
        PlaylistAlbumAdd.serializer(),
        PlaylistAlbumAdd(albumId),
        PlaylistAddAnswer.serializer(),
    )

    // Requests

    suspend fun createRequest(body: MediaRequestCreate): MediaRequest =
        transport.post(transport.url("requests", ""), MediaRequestCreate.serializer(), body, MediaRequest.serializer())

    private suspend fun delete(url: HttpUrl) {
        transport.send(Request.Builder().url(url).delete().build())
    }

    private fun jsonOf(fields: JsonElement) = transport.jsonBody(JsonElement.serializer(), fields)
}
