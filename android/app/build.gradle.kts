import java.util.Properties

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.kotlin.serialization)
    alias(libs.plugins.roborazzi)
}

// Release signing comes from environment variables or a properties file outside the repository,
// never from files in it. Without either, the release APK is built unsigned.
data class ReleaseSigning(val storeFile: File, val storePassword: String, val keyAlias: String, val keyPassword: String)

fun releaseSigning(): ReleaseSigning? {
    val propertiesPath = System.getenv("KINORA_SIGNING_PROPERTIES")
        ?: providers.gradleProperty("kinora.signingProperties").orNull
    if (!propertiesPath.isNullOrBlank()) {
        val file = File(propertiesPath)
        if (file.isFile) {
            val properties = Properties().apply { file.inputStream().use { load(it) } }
            val storePath = properties.getProperty("storeFile")
            if (storePath != null) {
                val store = File(storePath).let { if (it.isAbsolute) it else File(file.parentFile, storePath) }
                return ReleaseSigning(
                    store,
                    properties.getProperty("storePassword").orEmpty(),
                    properties.getProperty("keyAlias").orEmpty(),
                    properties.getProperty("keyPassword").orEmpty(),
                )
            }
        }
    }
    val storeFile = System.getenv("KINORA_SIGNING_STORE_FILE")
    if (storeFile.isNullOrBlank()) return null
    return ReleaseSigning(
        File(storeFile),
        System.getenv("KINORA_SIGNING_STORE_PASSWORD").orEmpty(),
        System.getenv("KINORA_SIGNING_KEY_ALIAS").orEmpty(),
        System.getenv("KINORA_SIGNING_KEY_PASSWORD").orEmpty(),
    )
}

val signing = releaseSigning()
// The version comes from -PkinoraVersion=1.2.3, which CI takes from the git tag. A leading v,
// a pre-release after a dash and build metadata after a plus are allowed. Without the property
// it is read from git the same way, so a build after a tag shows the commits since it. The
// version code packs major, minor and patch so every later release gets a larger code.
fun versionFromGit(): String {
    val described = runCatching {
        providers.exec {
            commandLine("git", "describe", "--tags", "--match", "v[0-9]*", "--long")
            isIgnoreExitValue = true
        }.standardOutput.asText.get().trim()
    }.getOrDefault("")
    val match = Regex("""^v?(.+)-(\d+)-g([0-9a-f]+)$""").matchEntire(described) ?: return "0.0.0+dev"
    val (tag, count, sha) = match.destructured
    return if (count == "0") tag else "$tag+$count.g$sha"
}

val appVersionName = providers.gradleProperty("kinoraVersion").map { it.removePrefix("v") }.getOrElse(versionFromGit())

fun versionCodeOf(version: String): Int {
    val parts = version.substringBefore('+').substringBefore('-').split('.').map { it.toIntOrNull() ?: 0 }
    val (major, minor, patch) = (parts + listOf(0, 0, 0)).take(3)
    require(minor < 1000 && patch < 1000) { "Minor and patch numbers stay below 1000 for the version code" }
    return (major * 1_000_000 + minor * 1_000 + patch).coerceAtLeast(1)
}

val appVersionCode = versionCodeOf(appVersionName)
// Owner and name of the GitHub repository whose releases carry the APK.
val releaseRepository = providers.gradleProperty("kinora.repository").getOrElse("DataDalton/Kinora")

android {
    namespace = "com.kinora.tv"
    compileSdk {
        version = release(37) { minorApiLevel = 2 }
    }
    buildToolsVersion = "37.0.0"

    defaultConfig {
        applicationId = "com.kinora.tv"
        minSdk = 24
        targetSdk = 37
        versionCode = appVersionCode
        versionName = appVersionName
        buildConfigField("String", "RELEASE_REPOSITORY", "\"$releaseRepository\"")
    }

    signingConfigs {
        if (signing != null) {
            create("release") {
                storeFile = signing.storeFile
                storePassword = signing.storePassword
                keyAlias = signing.keyAlias
                keyPassword = signing.keyPassword
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            signingConfig = signingConfigs.findByName("release")
            // TVs and streaming sticks run ARM, including older 32-bit Fire TV sticks. The one
            // universal release APK carries only those, and debug builds keep x86 and x86_64 for
            // the emulator.
            ndk {
                abiFilters += listOf("arm64-v8a", "armeabi-v7a")
            }
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_21
        targetCompatibility = JavaVersion.VERSION_21
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    testOptions {
        unitTests.isReturnDefaultValues = true
        // The screenshot tests draw the screens with Robolectric, which reads the app's resources.
        unitTests.isIncludeAndroidResources = true
    }

    // The view model tests read the same recorded server answers as the core tests.
    sourceSets.getByName("test").resources.directories.add("../core/src/test/resources")

    lint {
        abortOnError = true
    }
}

// CI signs through the Android Gradle Plugin's injected signing properties instead.
if (signing == null && !providers.gradleProperty("android.injected.signing.store.file").isPresent) {
    logger.lifecycle("No release signing key is set, so the release APK is unsigned. The debug APK carries the debug key.")
}

dependencies {
    implementation(project(":core"))

    implementation(platform(libs.compose.bom))
    implementation(libs.compose.ui)
    implementation(libs.compose.foundation)
    implementation(libs.compose.ui.tooling.preview)
    debugImplementation(libs.compose.ui.tooling)
    implementation(libs.tv.material)

    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.navigation.compose)
    implementation(libs.androidx.datastore.preferences)

    implementation(libs.media3.exoplayer)
    implementation(libs.media3.exoplayer.hls)
    implementation(libs.media3.ui)
    implementation(libs.media3.session)
    implementation(libs.media3.datasource.okhttp)
    implementation(libs.media3.extractor)
    implementation(libs.media3.effect)
    // libass and its Kotlin binding, which draw ASS subtitles with the file's own fonts.
    implementation(libs.ass.kt)

    implementation(libs.coil.compose)
    implementation(libs.coil.network.okhttp)

    testImplementation(libs.junit)
    testImplementation(libs.okhttp.mockwebserver)
    testImplementation(libs.kotlinx.coroutines.test)

    // Screenshot tests, which draw the TV screens on the JVM. recordRoborazziDebug saves the images.
    testImplementation(platform(libs.compose.bom))
    testImplementation(libs.compose.ui.test.junit4)
    testImplementation(libs.robolectric)
    testImplementation(libs.roborazzi)
    testImplementation(libs.roborazzi.compose)
    debugImplementation(libs.compose.ui.test.manifest)
}
