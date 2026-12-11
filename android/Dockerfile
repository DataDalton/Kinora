# Build image for the Kinora Android TV app. Holds a JDK and the Android SDK command line tools
# with the platform and build tools the project compiles against, so no local SDK is needed.
# build.sh and build.ps1 run Gradle inside it with the project mounted at /workspace.
FROM eclipse-temurin:25-jdk-noble@sha256:847485bed395e7159821278f62e75615f5ecb3b963d81f39c0cb768af7d96215

ARG CMDLINE_TOOLS_ZIP=commandlinetools-linux-16111833_latest.zip
ARG CMDLINE_TOOLS_SHA1=e025545c62a8e64c7559119566a569fb1dec5f60
ARG PLATFORM_PACKAGE="platforms;android-37.2"
ARG BUILD_TOOLS_PACKAGE="build-tools;37.0.0"

ENV ANDROID_HOME=/opt/android-sdk \
    ANDROID_SDK_ROOT=/opt/android-sdk \
    GRADLE_USER_HOME=/gradle-home \
    JAVA_TOOL_OPTIONS=-Duser.home=/android-home
ENV PATH=${PATH}:${ANDROID_HOME}/cmdline-tools/latest/bin:${ANDROID_HOME}/platform-tools

RUN apt-get update \
    && apt-get install -y --no-install-recommends unzip curl ca-certificates git \
    && rm -rf /var/lib/apt/lists/*

RUN mkdir -p ${ANDROID_HOME}/cmdline-tools \
    && curl -fsSL -o /tmp/cmdline-tools.zip "https://dl.google.com/android/repository/${CMDLINE_TOOLS_ZIP}" \
    && echo "${CMDLINE_TOOLS_SHA1}  /tmp/cmdline-tools.zip" | sha1sum -c - \
    && unzip -q /tmp/cmdline-tools.zip -d /tmp/cmdline-tools \
    && mv /tmp/cmdline-tools/cmdline-tools ${ANDROID_HOME}/cmdline-tools/latest \
    && rm -rf /tmp/cmdline-tools /tmp/cmdline-tools.zip

RUN yes | sdkmanager --licenses > /dev/null \
    && sdkmanager --install "${PLATFORM_PACKAGE}" "${BUILD_TOOLS_PACKAGE}" "platform-tools" > /dev/null \
    && sdkmanager --list_installed

# The Gradle cache and the Java home folder, which holds the debug signing key in .android, are
# named volumes. A new volume copies these folders, so any user id the build runs as can write them.
RUN mkdir -p /gradle-home /android-home && chmod 1777 /gradle-home /android-home

WORKDIR /workspace
