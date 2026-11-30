#!/bin/sh
# Recaptures the README gallery into docs/screenshots. Builds the images from this checkout,
# starts a throwaway stack, signs up an admin, adds the sample films and torrents, captures
# every page, then removes the stack and its volumes.
#
# Needs Docker and a TMDB API key, read from TMDB_API_KEY or from the .env at the repository root.
# Run from anywhere with:  sh scripts/screenshots/run.sh
set -eu

# Docker on Windows needs C:/ style paths, which Git Bash prints with pwd -W.
hostPath() { (cd "$1" && { pwd -W 2>/dev/null || pwd; }); }

here=$(hostPath "$(dirname "$0")")
repo=$(hostPath "$here/../..")
work="$here/.work"
project=kinora-shots
playwrightVersion=1.65.2
playwrightImage=mcr.microsoft.com/playwright/python:v$playwrightVersion-noble

tmdbKey=${TMDB_API_KEY:-}
if [ -z "$tmdbKey" ] && [ -f "$repo/.env" ]; then
    tmdbKey=$(sed -n 's/^TMDB_API_KEY=//p' "$repo/.env" | tail -n 1 | tr -d "\"'\r")
fi
if [ -z "$tmdbKey" ]; then
    echo "TMDB_API_KEY is not set and the repository .env has none" >&2
    exit 1
fi

rm -rf "$work"
mkdir -p "$work/data/media" "$work/data/torrents" "$work/gallery"

# The stack reads only this file, so no other value from the repository .env reaches it.
printf 'TMDB_API_KEY=%s\nDATA=%s\n' "$tmdbKey" "$work/data" > "$work/shots.env"

compose() {
    docker compose -p "$project" --project-directory "$repo" --env-file "$work/shots.env" \
        -f "$repo/docker-compose.jellyfin.yml" -f "$here/docker-compose.shots.yml" "$@"
}

cleanup() {
    compose down -v --remove-orphans >/dev/null 2>&1 || true
    rm -rf "$work"
}
trap cleanup EXIT INT TERM

# capture.py waits for the API and qBittorrent, so up returns once the containers start.
compose up -d --build

adminPassword=$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')
caddy=$(compose ps -q caddy)

# Playwright runs inside caddy's network namespace and opens the stack at https://localhost.
# The image ships the browsers, and the Python package of the same version is installed first.
MSYS_NO_PATHCONV=1 docker run --rm --network "container:$caddy" --ipc=host \
    -v "$here:/shots:ro" -v "$work/gallery:/gallery" \
    -e SHOTS_PASSWORD="$adminPassword" \
    "$playwrightImage" sh -c "pip install -q --target /tmp/pylib playwright==$playwrightVersion \
        && PYTHONPATH=/tmp/pylib python3 /shots/capture.py"

cp "$work/gallery"/*.png "$repo/docs/screenshots/"
echo "Saved $(ls "$work/gallery" | wc -l | tr -d ' ') screenshots to docs/screenshots"
