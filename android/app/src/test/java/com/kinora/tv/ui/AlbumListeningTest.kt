package com.kinora.tv.ui

import com.kinora.tv.FakeServer
import com.kinora.tv.MainThreadRule
import com.kinora.tv.RecordedIds.ALBUM
import com.kinora.tv.await
import com.kinora.tv.core.api.KinoraJson
import com.kinora.tv.core.model.PlaylistList
import com.kinora.tv.core.model.PlaylistSummary
import com.kinora.tv.core.model.WatchDetail
import com.kinora.tv.fixture
import com.kinora.tv.player.PlayQueue
import com.kinora.tv.ui.detail.DetailActions
import com.kinora.tv.ui.detail.DetailDialog
import com.kinora.tv.ui.detail.DetailViewModel
import com.kinora.tv.ui.detail.MenuAction
import com.kinora.tv.ui.detail.MenuTarget
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

/** The album page's like, stars and Add to playlist menu, against answers recorded from the server. */
class AlbumListeningTest {
    @get:Rule
    val main = MainThreadRule()
    private val server = FakeServer()

    @After
    fun close() = server.close()

    private fun album() = KinoraJson.decodeFromString(WatchDetail.serializer(), fixture("watch_item_album"))

    private fun body(path: String, method: String): JsonObject =
        Json.parseToJsonElement(server.requestsTo(path).last { it.method == method }.body!!.utf8()).jsonObject

    /** Waits for the next PUT of the album's rating and returns its body. */
    private fun nextRatingChange(viewModel: DetailViewModel, before: Int): JsonObject {
        val path = "/music/ratings/album/$ALBUM"
        viewModel.uiState.await { server.requestsTo(path).size > before && !it.listeningSaving }
        return body(path, "PUT")
    }

    private fun loaded(): DetailViewModel {
        server.onFixture("GET", "/watch/item/album/$ALBUM", "watch_item_album")
        server.onFixture("GET", "/music/listening", "music_listening_album")
        val viewModel = DetailViewModel(server.api, PlayQueue(), "album", ALBUM)
        viewModel.uiState.await { it.detail is LoadState.Ready && it.listening != null }
        return viewModel
    }

    @Test
    fun theMenuOffersAddToPlaylistOnlyWithAPlayableSong() {
        val detail = album()
        assertEquals(listOf("Add to playlist"), DetailActions.albumEntries(detail).map { it.label })
        assertEquals(DetailActions.albumEntries(detail), DetailActions.titleEntries(detail))
        val silent = detail.copy(tracks = detail.tracks.map { it.copy(playable = false) })
        assertTrue(DetailActions.albumEntries(silent).isEmpty())
    }

    @Test
    fun resultTextCountsAddedAndSkippedSongs() {
        assertEquals("Added 2 songs to Mix.", DetailActions.playlistResult("Mix", 2, 0))
        assertEquals("Added 1 song to Mix. 1 song was already there.", DetailActions.playlistResult("Mix", 1, 1))
        assertEquals("Added 0 songs to Mix. 3 songs were already there.", DetailActions.playlistResult("Mix", 0, 3))
        assertEquals("1 song", DetailActions.songCount(1))
        assertEquals("4 songs", DetailActions.songCount(4))
    }

    @Test
    fun onlyManualPlaylistsTheProfileMayChangeAreOffered() {
        val recorded = KinoraJson.decodeFromString(PlaylistList.serializer(), fixture("music_playlists_editable"))
        assertEquals(listOf("Wtst album playlist"), DetailActions.editablePlaylists(recorded).map { it.name })
        val mixed = PlaylistList(
            own = listOf(PlaylistSummary(1, "Mine", canEdit = true), PlaylistSummary(2, "Smart", kind = "smart", canEdit = true)),
            shared = listOf(PlaylistSummary(3, "Read only"), PlaylistSummary(4, "Shared to edit", canEdit = true)),
        )
        assertEquals(listOf("Mine", "Shared to edit"), DetailActions.editablePlaylists(mixed).map { it.name })
    }

    @Test
    fun theStoredLikeAndRatingLoadForTheAlbum() {
        val viewModel = loaded()
        val listening = viewModel.uiState.value.listening!!
        assertFalse(listening.liked)
        assertNull(listening.rating)
        assertEquals(listOf(ALBUM.toString()), server.requestsTo("/music/listening").single().url.queryParameterValues("albumId"))
    }

    @Test
    fun aProfileThatMayNotPlayMusicSeesNoPanel() {
        server.onFixture("GET", "/watch/item/album/$ALBUM", "watch_item_album")
        server.on("GET", "/music/listening", code = 403) { """{"detail":"Not allowed"}""" }
        val viewModel = DetailViewModel(server.api, PlayQueue(), "album", ALBUM)
        viewModel.uiState.await { it.detail is LoadState.Ready }
        viewModel.uiState.await { server.requestsTo("/music/listening").isNotEmpty() }
        assertNull(viewModel.uiState.value.listening)
    }

    @Test
    fun likingAndRatingSendTheChangeAndFollowTheAnswer() {
        val viewModel = loaded()
        server.onFixture("PUT", "/music/ratings/album/$ALBUM", "music_rating_album")
        viewModel.toggleLike()
        assertTrue(nextRatingChange(viewModel, 0)["liked"]!!.jsonPrimitive.boolean)
        val settled = viewModel.uiState.await { !it.listeningSaving && it.listening?.rating == 4 }
        assertTrue(settled.listening!!.liked)

        // Choosing the same rating again clears it.
        server.on("PUT", "/music/ratings/album/$ALBUM") { """{"liked":true,"rating":null}""" }
        viewModel.rate(4)
        assertTrue(nextRatingChange(viewModel, 1)["clearRating"]!!.jsonPrimitive.boolean)
        assertNull(viewModel.uiState.value.listening!!.rating)

        server.onFixture("PUT", "/music/ratings/album/$ALBUM", "music_rating_album")
        viewModel.rate(4)
        assertEquals(4, nextRatingChange(viewModel, 2)["rating"]!!.jsonPrimitive.int)
        assertEquals(4, viewModel.uiState.value.listening!!.rating)
    }

    @Test
    fun aFailedSaveRestoresThePanel() {
        val viewModel = loaded()
        server.on("PUT", "/music/ratings/album/$ALBUM", code = 500) { """{"detail":"Broken"}""" }
        viewModel.toggleLike()
        val after = viewModel.uiState.await { !it.listeningSaving && it.message != null }
        assertFalse(after.listening!!.liked)
    }

    @Test
    fun addToPlaylistSendsTheAlbumAndCountsTheSongs() {
        val viewModel = loaded()
        server.onFixture("GET", "/music/playlists", "music_playlists_editable")
        server.onFixture("POST", "/music/playlists/1/tracks", "music_playlist_add_album")
        val entry = viewModel.menuEntries(MenuTarget.Listening).single()
        assertEquals(MenuAction.Playlist, entry.action)
        viewModel.select(MenuTarget.Listening, entry)
        val open = viewModel.uiState.await { (it.dialog as? DetailDialog.Playlists)?.playlists is LoadState.Ready }
        val playlist = ((open.dialog as DetailDialog.Playlists).playlists as LoadState.Ready).value.single()
        viewModel.addToPlaylist(playlist)
        val done = viewModel.uiState.await { (it.dialog as? DetailDialog.Playlists)?.result != null }.dialog as DetailDialog.Playlists
        assertEquals("Added 2 songs to Wtst album playlist.", done.result)
        assertEquals(2, (done.playlists as LoadState.Ready).value.single().trackCount)
        val sent = body("/music/playlists/1/tracks", "POST")
        assertEquals(ALBUM, sent["albumId"]!!.jsonPrimitive.long)
        assertTrue(sent["skipDuplicates"]!!.jsonPrimitive.boolean)
    }

    @Test
    fun aNewPlaylistIsMadeThenFilledWithTheAlbum() {
        val viewModel = loaded()
        server.on("GET", "/music/playlists") { """{"own":[],"shared":[]}""" }
        // The recorded server answers a new playlist with its detail, written here with only the fields read.
        server.on("POST", "/music/playlists") { """{"id":7,"name":"Road trip","kind":"manual","trackCount":0,"tracks":[]}""" }
        server.onFixture("POST", "/music/playlists/7/tracks", "music_playlist_add_album")
        viewModel.select(MenuTarget.Title, DetailActions.titleEntries(album()).single())
        viewModel.uiState.await { (it.dialog as? DetailDialog.Playlists)?.playlists is LoadState.Ready }
        viewModel.createPlaylist("  Road trip ")
        val done = viewModel.uiState.await { (it.dialog as? DetailDialog.Playlists)?.result != null }.dialog as DetailDialog.Playlists
        val made = body("/music/playlists", "POST")
        assertEquals("Road trip", made["name"]!!.jsonPrimitive.content)
        assertEquals("manual", made["kind"]!!.jsonPrimitive.content)
        assertEquals("private", made["visibility"]!!.jsonPrimitive.content)
        assertEquals(ALBUM, body("/music/playlists/7/tracks", "POST")["albumId"]!!.jsonPrimitive.long)
        assertEquals("Added 2 songs to Road trip.", done.result)
        assertEquals(listOf("Road trip"), (done.playlists as LoadState.Ready).value.map { it.name })
    }
}
