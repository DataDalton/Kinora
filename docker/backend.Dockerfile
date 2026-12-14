# FFmpeg from the shared GPL build of FFmpeg's release branch published at
# github.com/BtbN/FFmpeg-Builds, checked against the release's checksum file. Its libraries
# have NVENC, NVDEC and the CUDA filters, VAAPI, QSV, Vulkan with libplacebo, OpenCL and
# zimg. The ffmpeg program is compiled again from the FFmpeg commit that build names, with
# the revert below, and runs against those same libraries. ffprobe is used as published.
FROM debian:trixie-slim AS ffmpeg

ARG FFMPEG_SERIES=9.1
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential pkg-config git curl ca-certificates xz-utils \
    && rm -rf /var/lib/apt/lists/*

# FFmpeg commit 56d9ca69d7f2, "fftools/ffmpeg_dec: free decoder ctx after EOF", is reverted.
# Freeing the decoder when its input ends tears down a VAAPI decode context while the
# filter thread can still be copying a decoded frame out of the GPU, and Intel's media
# driver then crashes. Short inputs hit it most, and the last frames of any file can.
# The build fails if the revert no longer applies, so a newer FFmpeg is checked again.
ARG FFMPEG_REVERTED_COMMIT=56d9ca69d7f229dccee6ad47c67a37f558196fb7

# The program needs only FFmpeg's public API, so it is configured with no codecs, formats
# or external libraries. Those all come from the published libraries it links against.
RUN arch="$(dpkg --print-architecture)" \
    && case "$arch" in \
    amd64) platform="linux64" ;; \
    arm64) platform="linuxarm64" ;; \
    *) echo "No FFmpeg build for $arch" >&2; exit 1 ;; \
    esac \
    && buildName="ffmpeg-n${FFMPEG_SERIES}-latest-${platform}-gpl-shared-${FFMPEG_SERIES}" \
    && releaseUrl="https://github.com/BtbN/FFmpeg-Builds/releases/download/latest" \
    && mkdir /tmp/ffmpeg \
    && cd /tmp/ffmpeg \
    && curl -fsSLO "${releaseUrl}/${buildName}.tar.xz" \
    && curl -fsSLO "${releaseUrl}/checksums.sha256" \
    && grep " ${buildName}.tar.xz\$" checksums.sha256 | sha256sum -c - \
    && tar -xJf "${buildName}.tar.xz" \
    && mv "${buildName}" /opt/ffmpeg \
    && rm -rf /opt/ffmpeg/include /opt/ffmpeg/doc /opt/ffmpeg/lib/pkgconfig \
    && version="$(/opt/ffmpeg/bin/ffmpeg -hide_banner -version | head -1 | cut -d' ' -f3)" \
    && version="${version%-*}" \
    && case "$version" in *-g*) commit="${version##*-g}" ;; *) commit="$version" ;; esac \
    && echo "Building the ffmpeg program from FFmpeg ${version}, commit ${commit}" \
    && git clone --quiet --filter=blob:none --branch "release/${FFMPEG_SERIES}" https://github.com/FFmpeg/FFmpeg.git source \
    && cd source \
    && git checkout --quiet "$commit" \
    && git revert --no-commit "$FFMPEG_REVERTED_COMMIT" \
    && ./configure --disable-everything --disable-autodetect --disable-x86asm --disable-doc \
    --disable-static --enable-shared --disable-ffprobe --disable-ffplay \
    --extra-ldexeflags="-Wl,-rpath,/opt/ffmpeg/lib" \
    && make -j"$(nproc)" ffmpeg \
    && install -m 0755 ffmpeg /opt/ffmpeg/bin/ffmpeg \
    && cd / \
    && rm -rf /tmp/ffmpeg \
    && ldd /opt/ffmpeg/bin/ffmpeg | grep -q "libavcodec.so.* => /opt/ffmpeg/lib/" \
    && /opt/ffmpeg/bin/ffmpeg -hide_banner -version \
    && /opt/ffmpeg/bin/ffmpeg -hide_banner -encoders | grep -q libx265

FROM python:3.15-slim AS base

ENV DEBIAN_FRONTEND=noninteractive

WORKDIR /app

# The PostgreSQL major version the compose files run. pg_dump refuses to dump a server
# newer than itself, so the client comes from PostgreSQL's own repository at this version.
ARG POSTGRES_MAJOR=19

# Install system dependencies, the matching PostgreSQL client, and uv
RUN apt-get update && apt-get install -y \
    gcc \
    wget \
    util-linux \
    gnupg \
    curl \
    ca-certificates \
    && install -d /usr/share/postgresql-common/pgdg \
    && curl -fsSL -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc https://www.postgresql.org/media/keys/ACCC4CF8.asc \
    && . /etc/os-release \
    && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update \
    && apt-get install -y postgresql-client-${POSTGRES_MAJOR} \
    && curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin sh \
    && rm -rf /var/lib/apt/lists/*

# FFmpeg from the ffmpeg stage above. NVIDIA needs only the driver the NVIDIA container
# toolkit injects.
#
# GPU userspace for Intel and AMD: VAAPI drivers and vainfo, Vulkan drivers for libplacebo,
# the OpenCL loader for tonemap_opencl, and the PCI ID database that names each GPU's model. Intel's media and OpenCL drivers exist only for
# amd64, and the non-free media driver adds the encoders Intel leaves out of the free one.
# libmfx-gen1.2 is Intel's oneVPL runtime for Gen12 and newer GPUs. FFmpeg's QSV encoders
# and filters load it at run time, and without it every QSV session fails to open.
#
# The fonts draw text subtitles into screenshots. DejaVu covers Latin, Greek and Cyrillic, and
# Noto CJK covers Chinese, Japanese and Korean.
COPY --from=ffmpeg /opt/ffmpeg /opt/ffmpeg
RUN sed -i 's/^Components: main$/Components: main non-free/' /etc/apt/sources.list.d/debian.sources \
    && case "$(dpkg --print-architecture)" in \
    amd64) intelPackages="intel-media-va-driver-non-free libmfx-gen1.2" ;; \
    *) intelPackages="" ;; \
    esac \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
    vainfo \
    pci.ids \
    mesa-va-drivers \
    mesa-vulkan-drivers \
    libvulkan1 \
    ocl-icd-libopencl1 \
    fonts-dejavu-core \
    fonts-noto-cjk \
    $intelPackages \
    && ln -s /opt/ffmpeg/bin/ffmpeg /usr/local/bin/ffmpeg \
    && ln -s /opt/ffmpeg/bin/ffprobe /usr/local/bin/ffprobe \
    && rm -rf /var/lib/apt/lists/* \
    && ffmpeg -hide_banner -version \
    && ffprobe -hide_banner -version

# Intel's OpenCL runtime for tonemap_opencl on Intel GPUs. Debian's current release does not
# carry it, so the packages come from Intel's compute-runtime release and the graphics
# compiler release it names. amd64 only, since Intel publishes no other architecture.
ARG INTEL_COMPUTE_RUNTIME_VERSION=26.44.40734.8
ARG INTEL_GMMLIB_VERSION=22.10.2
ARG INTEL_IGC_VERSION=2.43.9
ARG INTEL_IGC_BUILD=23453
RUN if [ "$(dpkg --print-architecture)" = "amd64" ]; then \
    runtimeUrl="https://github.com/intel/compute-runtime/releases/download/${INTEL_COMPUTE_RUNTIME_VERSION}" \
    && igcUrl="https://github.com/intel/intel-graphics-compiler/releases/download/v${INTEL_IGC_VERSION}" \
    && mkdir /tmp/intel-opencl \
    && cd /tmp/intel-opencl \
    && curl -fsSLO "${igcUrl}/intel-igc-core-2_${INTEL_IGC_VERSION}+${INTEL_IGC_BUILD}_amd64.deb" \
    && curl -fsSLO "${igcUrl}/intel-igc-opencl-2_${INTEL_IGC_VERSION}+${INTEL_IGC_BUILD}_amd64.deb" \
    && curl -fsSLO "${runtimeUrl}/intel-opencl-icd_${INTEL_COMPUTE_RUNTIME_VERSION}-0_amd64.deb" \
    && curl -fsSLO "${runtimeUrl}/libigdgmm12_${INTEL_GMMLIB_VERSION}_amd64.deb" \
    && apt-get update \
    && apt-get install -y --no-install-recommends ./*.deb \
    && cd / \
    && rm -rf /tmp/intel-opencl /var/lib/apt/lists/*; \
    fi

# The app runs as an unprivileged user. uv lives in /usr/local/bin so any user can run
# it, the environment is never re-synced at runtime (UV_NO_SYNC) because the runtime
# user does not own it, and caches go to /tmp. Compose picks the user id with PUID and
# PGID, and the kinora user covers the default of 1000. The render group exists so
# compose group_add can name it, and the entrypoint adds the group that owns the host's
# render node when the container starts as root.
ENV UV_NO_SYNC=1 \
    UV_CACHE_DIR=/tmp/uv-cache \
    HOME=/home/kinora
RUN groupadd --gid 1000 kinora \
    && useradd --uid 1000 --gid 1000 --groups video --home-dir /home/kinora --create-home --shell /usr/sbin/nologin kinora \
    && chmod 0777 /home/kinora \
    && groupadd -f --system render \
    && usermod -aG render kinora

# Drops root and joins the GPU device groups when the container starts as root.
COPY scripts/entrypoint.sh /usr/local/bin/kinora-entrypoint
RUN sed -i 's/\r$//' /usr/local/bin/kinora-entrypoint && chmod 0755 /usr/local/bin/kinora-entrypoint
ENTRYPOINT ["/usr/local/bin/kinora-entrypoint"]

# Copy dependency files
COPY pyproject.toml uv.lock ./

# Install Python dependencies with uv. The dev compose file sets INSTALL_TEST_TOOLS so its
# containers also hold the test tools from the dev extra and the suite runs inside them.
ARG INSTALL_TEST_TOOLS=false
RUN if [ "$INSTALL_TEST_TOOLS" = "true" ]; then         uv sync --frozen --no-dev --extra dev --no-cache;     else         uv sync --frozen --no-dev --no-cache;     fi

# Development stage
FROM base AS development

# Copy application code
COPY . .

# Start server with reload (init runs before server starts). http=auto serves HTTP/1.1
# for direct browser/curl access and negotiates HTTP/2 when asked. HTTP/2 and HTTP/3 for
# browsers are terminated at the Caddy reverse proxy over TLS, which talks HTTP/1.1 here.
CMD ["uv", "run", "python", "scripts/start.py", "--interface", "asgi", "--host", "0.0.0.0", "--port", "8000", "--reload", "--http", "auto", "app.main:app"]

# Production stage
FROM base AS production

# The release this image is built from, as the git tag without its v. CI passes it, and a
# build without it reports dev.
ARG KINORA_VERSION=dev
ENV APP_VERSION=${KINORA_VERSION}

# Copy application code
COPY . .

USER kinora

# Start server with backpressure handling and worker respawning (init runs before server
# starts). http=auto serves HTTP/1.1 and negotiates HTTP/2 when asked. Browser-facing
# HTTP/2 and HTTP/3 over TLS are terminated at the Caddy reverse proxy, which talks HTTP/1.1 here.
# BACKEND_WORKERS sets the number of worker processes.
CMD ["/app/.venv/bin/python", "scripts/start.py", "--interface", "asgi", "--host", "0.0.0.0", "--port", "8000", "--http", "auto", "--backpressure", "1024", "--respawn-failed-workers", "app.main:app"]
