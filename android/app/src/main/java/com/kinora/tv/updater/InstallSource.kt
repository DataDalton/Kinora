package com.kinora.tv.updater

import android.content.Context
import android.content.pm.PackageManager
import android.os.Build

/**
 * Which app installed Kinora. An app store keeps its own installs up to date, so the in-app
 * updater stays off for them and runs for every other install, such as the Downloader app,
 * a file manager or adb.
 */
object InstallSource {
    /** Installer package names of the stores that update Kinora themselves, with the store's name. */
    val STORES: Map<String, String> = mapOf(
        "com.android.vending" to "Google Play",
        "com.amazon.venezia" to "Amazon Appstore",
    )

    /** The store's name when the installer is a store, or null. */
    fun storeName(installerPackage: String?): String? = installerPackage?.let(STORES::get)

    /** True when the in-app updater may offer updates for an install by this installer. */
    fun updatesAllowed(installerPackage: String?): Boolean = storeName(installerPackage) == null

    /** The package that installed this app, or null when the system does not know, as after adb install. */
    fun installerOf(context: Context): String? = try {
        val packageManager = context.packageManager
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val info = packageManager.getInstallSourceInfo(context.packageName)
            info.installingPackageName ?: info.initiatingPackageName
        } else {
            @Suppress("DEPRECATION")
            packageManager.getInstallerPackageName(context.packageName)
        }
    } catch (_: PackageManager.NameNotFoundException) {
        null
    } catch (_: IllegalArgumentException) {
        null
    }
}
