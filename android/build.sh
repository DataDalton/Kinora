#!/usr/bin/env sh
# Builds the Kinora Android TV app inside Docker, so no local Android SDK is needed.
#
#   ./build.sh                      debug and release APKs, unit tests and lint
#   ./build.sh assembleDebug        any Gradle tasks instead
#
# Release signing reads either of these from the environment:
#   KINORA_SIGNING_PROPERTIES   path of a properties file outside the repository with
#                               storeFile, storePassword, keyAlias and keyPassword
#   KINORA_SIGNING_STORE_FILE, KINORA_SIGNING_STORE_PASSWORD,
#   KINORA_SIGNING_KEY_ALIAS, KINORA_SIGNING_KEY_PASSWORD
# Without them the release APK is left unsigned and the debug APK carries the debug key.
# APKs land in app/build/outputs/apk/debug and app/build/outputs/apk/release.
set -eu

cd "$(dirname "$0")"
IMAGE="kinora-android-build"
GRADLE_VOLUME="kinora-android-gradle"
ANDROID_HOME_VOLUME="kinora-android-home"

tasks="$*"
if [ -z "$tasks" ]; then
    tasks="testDebugUnitTest lintDebug assembleDebug assembleRelease"
fi

# Docker on Windows needs Windows paths for bind mounts, and Git Bash must not rewrite the
# container paths.
hostPath() {
    if command -v cygpath > /dev/null 2>&1; then cygpath -w "$1"; else printf '%s' "$1"; fi
}
export MSYS_NO_PATHCONV=1

docker build --quiet --tag "$IMAGE" . > /dev/null

set -- --rm \
    --volume "$(hostPath "$(pwd)"):/workspace" \
    --volume "$GRADLE_VOLUME:/gradle-home" \
    --volume "$ANDROID_HOME_VOLUME:/android-home"

# A terminal gets Gradle's live progress, CI gets plain lines.
if [ -t 1 ]; then
    set -- "$@" --tty
fi

# On Linux the build runs as the calling user, so the build folders stay theirs.
if [ "$(uname -s)" = "Linux" ]; then
    set -- "$@" --user "$(id -u):$(id -g)"
fi

if [ -n "${KINORA_SIGNING_PROPERTIES:-}" ]; then
    set -- "$@" --volume "$(hostPath "$KINORA_SIGNING_PROPERTIES"):/signing/signing.properties:ro" \
        --env KINORA_SIGNING_PROPERTIES=/signing/signing.properties
fi
if [ -n "${KINORA_SIGNING_STORE_FILE:-}" ]; then
    set -- "$@" --volume "$(hostPath "$KINORA_SIGNING_STORE_FILE"):/signing/release.keystore:ro" \
        --env KINORA_SIGNING_STORE_FILE=/signing/release.keystore \
        --env KINORA_SIGNING_STORE_PASSWORD --env KINORA_SIGNING_KEY_ALIAS --env KINORA_SIGNING_KEY_PASSWORD
fi

# Gradle properties such as -PkinoraVersion=1.2.3 pass through the KINORA_GRADLE_ARGS variable.
# The container holds only this folder and no git history, so the version is read here from
# the newest v tag, with the commits since it and the commit as build metadata.
case " ${KINORA_GRADLE_ARGS:-} " in
*-PkinoraVersion=*) ;;
*)
    described=$(git describe --tags --match 'v[0-9]*' --long 2> /dev/null || true)
    if [ -n "$described" ]; then
        tag=${described%-*-g*}
        rest=${described#"$tag"-}
        count=${rest%%-*}
        sha=${rest#*-g}
        version=${tag#v}
        if [ "$count" != "0" ]; then version="$version+$count.g$sha"; fi
        KINORA_GRADLE_ARGS="${KINORA_GRADLE_ARGS:-} -PkinoraVersion=$version"
    fi
    ;;
esac

# shellcheck disable=SC2086
exec docker run "$@" "$IMAGE" sh ./gradlew --no-daemon ${KINORA_GRADLE_ARGS:-} $tasks
