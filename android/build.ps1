# Builds the Kinora Android TV app inside Docker, so no local Android SDK is needed.
#
#   .\build.ps1                     debug and release APKs, unit tests and lint
#   .\build.ps1 assembleDebug       any Gradle tasks instead
#
# Release signing reads either of these from the environment:
#   KINORA_SIGNING_PROPERTIES   path of a properties file outside the repository with
#                               storeFile, storePassword, keyAlias and keyPassword
#   KINORA_SIGNING_STORE_FILE, KINORA_SIGNING_STORE_PASSWORD,
#   KINORA_SIGNING_KEY_ALIAS, KINORA_SIGNING_KEY_PASSWORD
# Without them the release APK is left unsigned and the debug APK carries the debug key.
# APKs land in app\build\outputs\apk\debug and app\build\outputs\apk\release.
$ErrorActionPreference = "Stop"

$image = "kinora-android-build"
$gradleVolume = "kinora-android-gradle"
$androidHomeVolume = "kinora-android-home"

$tasks = if ($args.Count -gt 0) { $args } else { @("testDebugUnitTest", "lintDebug", "assembleDebug", "assembleRelease") }

Push-Location $PSScriptRoot
try {
    docker build --quiet --tag $image . | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "The build image could not be built." }

    $dockerArgs = @(
        "run", "--rm",
        "--volume", "${PSScriptRoot}:/workspace",
        "--volume", "${gradleVolume}:/gradle-home",
        "--volume", "${androidHomeVolume}:/android-home"
    )

    if ($env:KINORA_SIGNING_PROPERTIES) {
        $dockerArgs += @(
            "--volume", "$($env:KINORA_SIGNING_PROPERTIES):/signing/signing.properties:ro",
            "--env", "KINORA_SIGNING_PROPERTIES=/signing/signing.properties"
        )
    }
    if ($env:KINORA_SIGNING_STORE_FILE) {
        $dockerArgs += @(
            "--volume", "$($env:KINORA_SIGNING_STORE_FILE):/signing/release.keystore:ro",
            "--env", "KINORA_SIGNING_STORE_FILE=/signing/release.keystore",
            "--env", "KINORA_SIGNING_STORE_PASSWORD",
            "--env", "KINORA_SIGNING_KEY_ALIAS",
            "--env", "KINORA_SIGNING_KEY_PASSWORD"
        )
    }

    # Gradle properties such as -PkinoraVersion=1.2.3 pass through the KINORA_GRADLE_ARGS variable.
    $gradleArgs = if ($env:KINORA_GRADLE_ARGS) { $env:KINORA_GRADLE_ARGS -split "\s+" } else { @() }

    # The container holds only this folder and no git history, so the version is read here from
    # the newest v tag, with the commits since it and the commit as build metadata.
    if (-not ($gradleArgs | Where-Object { $_ -like "-PkinoraVersion=*" })) {
        $described = git describe --tags --match "v[0-9]*" --long 2>$null
        if ($LASTEXITCODE -eq 0 -and $described -match '^v?(.+)-(\d+)-g([0-9a-f]+)$') {
            $version = if ($Matches[2] -eq "0") { $Matches[1] } else { "$($Matches[1])+$($Matches[2]).g$($Matches[3])" }
            $gradleArgs += "-PkinoraVersion=$version"
        }
    }

    $dockerArgs += @($image, "sh", "./gradlew", "--no-daemon") + $gradleArgs + $tasks
    docker @dockerArgs
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
