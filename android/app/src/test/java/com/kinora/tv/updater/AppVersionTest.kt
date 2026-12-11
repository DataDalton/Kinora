package com.kinora.tv.updater

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AppVersionTest {
    @Test
    fun parsesPlainTaggedAndShortVersions() {
        assertEquals(AppVersion(1, 2, 3), AppVersion.parse("1.2.3"))
        assertEquals(AppVersion(1, 2, 3), AppVersion.parse("v1.2.3"))
        assertEquals(AppVersion(2, 0, 0), AppVersion.parse("2"))
        assertEquals(AppVersion(2, 1, 0), AppVersion.parse("2.1"))
        assertEquals(AppVersion(1, 0, 0, listOf("beta", "2")), AppVersion.parse("1.0.0-beta.2+build.7"))
    }

    @Test
    fun refusesTextThatIsNoVersion() {
        assertNull(AppVersion.parse(null))
        assertNull(AppVersion.parse(""))
        assertNull(AppVersion.parse("latest"))
        assertNull(AppVersion.parse("1.2.3.4"))
        assertNull(AppVersion.parse("1.2.3-"))
        assertNull(AppVersion.parse("1.2.3-beta..1"))
        assertNull(AppVersion.parse("99999999999.0.0"))
    }

    @Test
    fun comparesNumbersAsNumbers() {
        assertTrue(AppVersion.isNewer("1.10.0", "1.9.9"))
        assertTrue(AppVersion.isNewer("2.0.0", "1.99.99"))
        assertTrue(AppVersion.isNewer("v1.0.1", "1.0.0"))
        assertFalse(AppVersion.isNewer("1.0.0", "1.0.0"))
        assertFalse(AppVersion.isNewer("1.0.0", "v1.0.0"))
        assertFalse(AppVersion.isNewer("0.9.0", "1.0.0"))
    }

    @Test
    fun ordersPreReleasesBelowTheRelease() {
        val ordered = listOf(
            "1.0.0-alpha",
            "1.0.0-alpha.1",
            "1.0.0-alpha.beta",
            "1.0.0-beta",
            "1.0.0-beta.2",
            "1.0.0-beta.11",
            "1.0.0-rc.1",
            "1.0.0",
        ).map { AppVersion.parse(it)!! }
        assertEquals(ordered, ordered.shuffled().sorted())
        assertTrue(AppVersion.isNewer("1.0.0", "1.0.0-rc.1"))
        assertFalse(AppVersion.isNewer("1.0.0-rc.1", "1.0.0"))
    }

    @Test
    fun ignoresBuildMetadata() {
        assertEquals(0, AppVersion.parse("1.0.0+a")!!.compareTo(AppVersion.parse("1.0.0+b")!!))
        assertFalse(AppVersion.isNewer("1.0.0+b", "1.0.0+a"))
    }

    @Test
    fun anUnreadableCandidateIsNeverNewer() {
        assertFalse(AppVersion.isNewer("nightly", "1.0.0"))
        assertFalse(AppVersion.isNewer(null, "1.0.0"))
        // An install whose own version does not parse takes any real release.
        assertTrue(AppVersion.isNewer("1.0.0", "dev"))
    }
}
