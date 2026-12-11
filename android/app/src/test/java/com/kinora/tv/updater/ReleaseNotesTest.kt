package com.kinora.tv.updater

import org.junit.Assert.assertEquals
import org.junit.Test

class ReleaseNotesTest {
    @Test
    fun stripsGitHubMarkdown() {
        val markdown = "<!-- Release notes generated -->\r\n## What's Changed\r\n* **Player** fixes by @someone in " +
            "[#12](https://github.com/o/r/pull/12)\r\n- `Skip intro` button\r\n\r\n\r\n\r\n**Full Changelog**: v1.0.0...v1.1.0"
        assertEquals(
            "What's Changed\n\u2022 Player fixes by @someone in #12\n\u2022 Skip intro button\n\nFull Changelog: v1.0.0...v1.1.0",
            ReleaseNotes.plain(markdown),
        )
        assertEquals("", ReleaseNotes.plain(null))
    }

    @Test
    fun writesMegabytesWithOneDecimal() {
        assertEquals("41.3 MB", ReleaseNotes.megabytes(41_300_000))
        assertEquals("0.0 MB", ReleaseNotes.megabytes(0))
    }
}
