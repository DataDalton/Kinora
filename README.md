<h1 align="center"><img src="docs/banner.svg" alt="Kinora" width="100%"></h1>

> **AI disclosure.** I build Kinora with the help of Claude Code, an LLM coding assistant. I design every feature, decide the architecture and write portions of the code. Claude Code helps with the implementation, tests and documentation based on my designs. I fully review and test every change before it's merged.

Kinora is a self-hosted manager for movies, TV shows, anime and music. It searches torrent indexers, downloads through qBittorrent behind a VPN, imports finished downloads into your library with consistent names, and keeps Jellyfin up to date.

## Features

- **One library for every media type.** Movies, TV shows, anime and music each get monitoring, a calendar of upcoming releases, requests and a discover page. Metadata comes from TMDB, AniList and Deezer.
- **Media profiles.** Rank resolutions, sources, codecs, HDR formats, audio and editions, set size limits and file types, and choose whether repacks and propers replace an existing release.
- **Downloads behind a VPN.** qBittorrent runs inside the gluetun network namespace, so torrent traffic can only leave through the VPN. Indexer searches go through the same tunnel. The Downloads page shows the tunnel state, the exit location and the forwarded port, and can reconnect the VPN.
- **Release trust.** Every release is checked against its file list before download. Trust templates decide which sources are allowed, and trusted uploaders can be added by hand.
- **Built-in indexers.** YTS, 1337x, Nyaa and ext.to, plus custom indexers.
- **Imports and renaming.** Finished downloads are hardlinked into the library, so seeding continues with no second copy. Each season gets its own folder. Anything that cannot be matched waits in the import queue.
- **Seeding rules.** Ratio and time limits, plus an off-peak schedule.
- **Transcoding.** Rules convert files after import, run on a separate queue.
- **Jellyfin.** The bundled install sets up Jellyfin on first start, creates one library per root folder and tells Jellyfin to rescan after each import.
- **Accounts and sign-in.** Users, permission groups, two-factor authentication, passkeys, OIDC providers and forward auth.
- **Notifications.** In-app notifications and browser push notifications, with per-user preferences.
- **Mesh (optional, off by default).** Kinora instances can share facts about torrents, such as malware reports, dead torrents and release details, with private meshes of people you choose or with a global mesh. Torrents from private trackers stay out of the mesh, and mesh traffic goes through the VPN.

## Requirements

- Docker with Docker Compose
- A VPN subscription that gluetun supports, for example AirVPN, Mullvad, ProtonVPN, PIA or NordVPN
- A TMDB API key, which is entered during setup

## Install

1. Download `docker-compose.jellyfin.yml` to bundle Jellyfin, or `docker-compose.yml` if Jellyfin already runs elsewhere.
2. Open the file and fill in the fields marked `REQUIRED` in the gluetun section. These are your VPN provider and its WireGuard or OpenVPN credentials.
3. Optionally change where data is stored. Downloads and the library share one folder, `./kinora` by default, so imports are hardlinks. Set `DATA` to any host path to move it.
4. Start the stack.

    ```sh
    docker compose -f docker-compose.jellyfin.yml up -d
    ```

5. Open `https://localhost` and follow the setup wizard to create the admin account, add the TMDB key and choose root folders.

Secrets such as the database password and signing keys are generated on first start and kept in a Docker volume.

To serve Kinora on a public domain, set `DOMAIN` on the caddy service. Caddy then requests a Let's Encrypt certificate automatically. With the default `localhost`, Caddy uses its own internal certificate authority.

### Ports

| Port             | Service                                                 |
| ---------------- | ------------------------------------------------------- |
| 80, 443          | Kinora, through Caddy                                   |
| 8096             | Jellyfin, bundled install only                          |
| 7359/udp         | Jellyfin discovery on the local network                 |
| 8080             | qBittorrent WebUI, bound to localhost                   |
| 8191             | FlareSolverr, bound to localhost                        |
| 5432, 6432, 6379 | PostgreSQL, PgBouncer and Dragonfly, bound to localhost |

## Screenshots

|                                                                                          |                                                                                                           |
| ---------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| ![Dashboard](docs/screenshots/dashboard-dark.png)<br>Dashboard                           | ![Movies](docs/screenshots/movies-dark.png)<br>Movie library                                              |
| ![Movie detail](docs/screenshots/movie-detail-dark.png)<br>Movie page                    | ![Calendar](docs/screenshots/calendar-dark.png)<br>Calendar                                               |
| ![Downloads](docs/screenshots/downloads-dark.png)<br>Downloads and VPN status            | ![Media profile](docs/screenshots/media-profile-movies-quality-dark.png)<br>Media profile quality ranking |
| ![System status](docs/screenshots/settings-system-status-page-dark.png)<br>System status | ![Sign in](docs/screenshots/login-dark.png)<br>Sign in                                                    |

Movie posters and stills are from the Blender Foundation open films (CC-BY, © Blender Foundation, studio.blender.org). Shows and anime use the same pages as movies, so they aren't shown separately. Music isn't shown because no openly licensed album covers were available.

## Development

`docker-compose.dev.yml` builds the images from source instead of pulling them.

```sh
docker compose -f docker-compose.jellyfin.yml -f docker-compose.dev.yml up -d --build
```

Backend tests run inside the backend container.

```sh
docker exec -w /app -e PYTHONPATH=/app kinora-backend .venv/bin/python -m pytest
```

Frontend tests run from the `frontend` folder.

```sh
npm test
```

The gallery above is captured by a script that builds the images from this checkout, runs them in a separate throwaway stack, adds the sample films and torrents, and saves each page into `docs/screenshots`. It needs Docker and `TMDB_API_KEY`, either set in the shell or in the `.env` file.

```sh
sh scripts/screenshots/run.sh
```
