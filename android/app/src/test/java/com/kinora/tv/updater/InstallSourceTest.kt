package com.kinora.tv.updater

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class InstallSourceTest {
    @Test
    fun storeInstallsUpdateThroughTheirStore() {
        assertFalse(InstallSource.updatesAllowed("com.android.vending"))
        assertFalse(InstallSource.updatesAllowed("com.amazon.venezia"))
        assertEquals("Google Play", InstallSource.storeName("com.android.vending"))
        assertEquals("Amazon Appstore", InstallSource.storeName("com.amazon.venezia"))
    }

    @Test
    fun everyOtherInstallUsesTheInAppUpdater() {
        // adb install leaves no installer, Downloader and file managers name themselves, and so does Kinora after updating itself.
        listOf(null, "com.esaba.downloader", "com.google.android.packageinstaller", "com.android.shell", "com.kinora.tv").forEach {
            assertTrue("$it", InstallSource.updatesAllowed(it))
            assertNull(InstallSource.storeName(it))
        }
    }
}
