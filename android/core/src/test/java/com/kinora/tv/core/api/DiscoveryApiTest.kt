package com.kinora.tv.core.api

import com.kinora.tv.core.TestServer
import com.kinora.tv.core.model.PickerFilters
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** The Watch pages beyond the libraries, read from answers recorded against the real server. */
class DiscoveryApiTest {
    private val test = TestServer()
    private val api = test.api

    @After
    fun close() = test.close()

    @Test
    fun pickerReadsOptionsAndAPage() = runBlocking {
        test.fixture("picker_options")
        test.fixture("picker")
        val options = api.pickerOptions()
        assertTrue(options.types.isNotEmpty())
        api.picker(PickerFilters(mediaType = "movie", unseen = true), 0, 2)
        assertEquals("/api/v1/watch/picker/options", test.server.takeRequest().url.encodedPath)
        val url = test.server.takeRequest().url
        assertEquals("/api/v1/watch/picker", url.encodedPath)
        assertEquals("movie", url.queryParameter("mediaType"))
        assertEquals("2", url.queryParameter("limit"))
    }

    @Test
    fun laterListsTheSavedTitleWithItsCard() = runBlocking {
        test.fixture("watch_later")
        test.fixture("watch_later_state")
        val entry = api.later().entries.single()
        assertEquals(entry.mediaId, entry.card?.id)
        assertTrue(api.laterListed("movie", entry.mediaId!!))
        test.server.takeRequest()
        val state = test.server.takeRequest().url
        assertEquals("/api/v1/watch/later/state", state.encodedPath)
        assertEquals("movie", state.queryParameter("mediaType"))
    }

    @Test
    fun catchupAndReviewParse() = runBlocking {
        test.fixture("watch_catchup")
        test.fixture("watch_review")
        api.catchupPlans()
        val review = api.review(null)
        assertTrue(review.year > 0)
        assertEquals("/api/v1/watch/catchup", test.server.takeRequest().url.encodedPath)
        assertEquals("/api/v1/watch/review", test.server.takeRequest().url.encodedPath)
    }

    @Test
    fun recentBookmarksKeepTheNoteAndPosition() = runBlocking {
        test.fixture("bookmarks_recent")
        val bookmark = api.recentBookmarks(0, 50).bookmarks.single()
        assertEquals("Wtst moment", bookmark.note)
        assertEquals(42.0, bookmark.position, 0.0)
        val url = test.server.takeRequest().url
        assertEquals("/api/v1/playback/bookmarks/recent", url.encodedPath)
        assertEquals("50", url.queryParameter("limit"))
    }

    @Test
    fun clipsCarryTheAccountLimit() = runBlocking {
        test.fixture("clips")
        val clips = api.clips()
        assertTrue(clips.canCreate)
        assertTrue(clips.maxSeconds > 0)
    }
}
