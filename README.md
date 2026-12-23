<h1 align="center"><img src="docs/banner.svg" alt="Kinora" width="100%"></h1>

> **AI disclosure.** I build Kinora with the help of Claude Code, an LLM coding assistant. I design every feature, decide the architecture and write portions of the code. Claude Code helps with the implementation, tests and documentation based on my designs. I fully review and test every change before it's merged.

Kinora is a self-hosted manager for movies, TV shows, anime and music. It searches torrent indexers, downloads through qBittorrent behind a VPN, imports finished downloads into your library with consistent names, and keeps Jellyfin up to date.

## Features

- **One library for every media type.** Movies, TV shows, anime and music each get monitoring, a calendar of upcoming releases, requests and a discover page. Metadata comes from TMDB, AniList and Deezer.
- **Media profiles.** Rank resolutions, sources, codecs, HDR formats, audio and editions, set size limits and file types, and choose whether repacks and propers replace an existing release.
- **Downloads behind a VPN.** qBittorrent runs inside the gluetun network namespace, so torrent traffic can only leave through the VPN. Indexer searches go through the same tunnel. The Downloads page shows the tunnel state, the exit location and the forwarded port, and can reconnect the VPN.
- **Release trust.** Every release is checked against its file list before download. Trust templates decide which sources are allowed, and trusted uploaders can be added by hand.
- **Built-in indexers.** YTS, 1337x, Nyaa and ext.to, plus custom indexers.
- **Imports and renaming.** Finished downloads are hardlinked into the library, so seeding continues with no second copy. Each season gets its own folder. Anything that cannot be matched waits in the import queue, and a title matched to the wrong movie, show or anime can be moved to the right one.
- **Seeding rules.** Ratio and time limits, plus an off-peak schedule.
- **Built-in player.** Movies, episodes and music play in the browser with resume across devices. Files the browser can play are sent as they are. Anything else is repackaged or converted on the fly, with HDR tone mapped for SDR screens. Watch mode filters each library by watch state, rating, runtime, age rating and picture, offers a choice of version when a title has several files, and lists extras such as featurettes and deleted scenes on each title's page.
- **Player controls.** Clear dialog, night mode, volume leveling, a 10-band equalizer with saved presets, volume boost, downmix, balance and audio delay, on the web and the TV app. Audio passed through to a receiver or soundbar stays untouched until an option is turned on. Picture brightness, contrast, saturation and aspect modes, frame step, a chapter list, speeds from 0.25x to 3x and full-resolution screenshots. Music has repeat, shuffle, crossfade and a sleep timer. Settings are kept per profile and can be remembered for one show or movie.
- **Transcoding.** Rules convert files after import, run on a separate queue.
- **Jellyfin.** The bundled install sets up Jellyfin on first start, creates one library per root folder and tells Jellyfin to rescan after each import.
- **Accounts and sign-in.** Users, permission groups, two-factor authentication, passkeys, OIDC providers and forward auth. Each user sees their signed-in devices and can sign any of them out. Invite links create an account even while registration is closed, and reset links let someone choose a new password.
- **Backups and updates.** Everything except the media files is backed up every night, keeping the newest copies. A backup can be downloaded as one password-locked file and restored on the same or a new machine. System Status says when a newer release is out.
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

5. Open `https://localhost` and follow the setup wizard to create the admin account and add the TMDB key. Root folders are created on their own, and indexers are added later in Settings.

Secrets such as the database password and signing keys are generated on first start and kept in a Docker volume.

On other devices at home, open `https://kinora.local` or the server's address, such as `https://192.168.1.20`. The first visit shows a certificate warning until the device trusts the server. Settings, Network has a **Trust this server** download with the steps for each device. A domain is optional and set in Settings, Network too.

### Ports

| Port             | Service                                                 |
| ---------------- | ------------------------------------------------------- |
| 80, 443          | Kinora, through Caddy                                   |
| 443/udp          | Kinora over HTTP/3, through Caddy                       |
| 5353/udp         | Kinora discovery on the local network (mDNS)            |
| 8096             | Jellyfin, bundled install only                          |
| 7359/udp         | Jellyfin discovery on the local network                 |
| 8080             | qBittorrent WebUI, bound to localhost                   |
| 8191             | FlareSolverr, bound to localhost                        |
| 5432, 6432, 6379 | PostgreSQL, PgBouncer and Dragonfly, bound to localhost |

### Network

- **At home.** Every device reaches Kinora at `https://kinora.local`, which follows the server when its address changes, or at the server's address. The name is set under Settings, Network, and a second Kinora on the same network becomes `kinora-2.local`. Both use Kinora's own certificate authority. **Trust this server** in Settings, Network downloads its certificate for a device to install once, after which browsers show the padlock with no warning.
- **A domain.** Enter it under Settings, Network, which writes Caddy's configuration, with nothing to edit in the compose file. A domain pointing at your public address gets a Let's Encrypt certificate once TCP 443 reaches the server, and the router forwards it automatically over UPnP when it allows that. A domain pointing at a local address uses Kinora's own certificate, the same as `kinora.local`. The page shows where the domain points, whether port 443 answers and why a certificate could not be issued. Android browsers don't resolve `.local` names reliably, so phones on Android use the address or a domain.
- **Cloudflare (optional).** A Cloudflare API token with the Edit zone DNS permission, saved under Settings, Network, gives the domain a Let's Encrypt certificate through a DNS record wherever it points, and keeps its A record on the server's current address when the address changes.
- **TV app.** The `lan-announcer` service announces Kinora on the local network, so the TV app lists it without typing an address. Once signed in, the TV keeps the server's local addresses and its public address and switches between them on its own. After falling back to the public address it checks for the local one again on a timer, when the network changes and when the app opens, and moves back once nothing is playing. Announcing needs a Linux host. Docker Desktop on Windows and macOS keeps containers off the local network, so there the TV connects by typed address.
- **Encrypted at home too.** The TV reaches the server's local addresses over HTTPS. Caddy issues those certificates from its own certificate authority, and only for addresses Kinora confirms belong to the server. The TV trusts that authority alone for local addresses and `.local` names, which it resolves itself. For a domain it keeps the normal trust and also accepts Kinora's authority once its fingerprint has been checked, so a domain that points at the home network works with Kinora's own certificate. Settings, Network shows the authority's fingerprint. The TV learns the authority from your domain when one is set, from the server when you approve a quick connect code, or by asking you to compare the fingerprint when you type a local address and no domain is set. If a local address ever presents another certificate, the TV treats it as unreachable and moves to the public address. Plain HTTP on port 80 only redirects to HTTPS.
- **Real client addresses.** Kinora never counts the Docker network's own gateway as a local client. Docker Desktop on Windows and macOS hides the real address behind that gateway, and Settings, Network warns when every client it sees comes from it.
- **Fixed address.** Give the server a DHCP reservation on your router, so its local address never changes.
- **Forwarding.** To reach Kinora from outside, forward TCP 443 and UDP 443 (HTTP/3) to the server. Port 80 only redirects to HTTPS, so it can stay closed. With IPv6 there is no NAT, so allow the same ports to the server's IPv6 address in the router's IPv6 firewall. The compose networks carry IPv6, so Kinora sees the real address of IPv6 clients.

### GPU video conversion (optional)

Video converts on the CPU by default. To use a graphics card instead, start the stack with the command for your card in place of the one in step 4. Run only the one that matches your card. Anything the card can't handle falls back to the CPU.

**NVIDIA.** Install the NVIDIA driver and the NVIDIA Container Toolkit first.

```sh
docker compose -f docker-compose.jellyfin.yml -f docker-compose.gpu-nvidia.yml up -d
```

**Intel or AMD.**

```sh
docker compose -f docker-compose.jellyfin.yml -f docker-compose.gpu-intel-amd.yml up -d
```

Use `docker-compose.yml` in place of `docker-compose.jellyfin.yml` when Jellyfin runs elsewhere.

## Screenshots

|                                                                                                                           |                                                                                                                                             |
| ------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------- |
| ![Dashboard](docs/screenshots/dashboard-dark.png)<br>Dashboard                                                            | ![Movies](docs/screenshots/movies-dark.png)<br>Movie library                                                                                |
| ![Movie detail](docs/screenshots/movie-detail-dark.png)<br>Movie page                                                     | ![Calendar](docs/screenshots/calendar-dark.png)<br>Calendar                                                                                 |
| ![Downloads](docs/screenshots/downloads-dark.png)<br>Downloads and VPN status                                             | ![Media profile](docs/screenshots/media-profile-movies-quality-dark.png)<br>Media profile quality ranking                                   |
| ![System status](docs/screenshots/settings-system-status-page-dark.png)<br>System status                                  | ![Network](docs/screenshots/settings-network-dark.png)<br>Network settings with the server name, public address and local network discovery |
| ![Watch profiles](docs/screenshots/watch-profiles-dark.png)<br>Watch profile picker                                       | ![Watch home](docs/screenshots/watch-home-dark.png)<br>Watch home with Continue Watching                                                    |
| ![Watch movie](docs/screenshots/watch-movie-dark.png)<br>Watch movie page with picture and sound badges                   | ![Watch show](docs/screenshots/watch-show-dark.png)<br>Watch show page with episodes                                                        |
| ![Watch movie menu](docs/screenshots/watch-movie-menu-dark.png)<br>Movie page More menu                                   | ![Watch versions](docs/screenshots/watch-movie-versions-dark.png)<br>Version list for a movie with two files                                |
| ![Watch movie extras](docs/screenshots/watch-movie-extras-dark.png)<br>Featurettes, behind the scenes and deleted scenes  | ![Watch show extras](docs/screenshots/watch-show-extras-dark.png)<br>Show extras with each season's extras under it                         |
| ![Watch movies](docs/screenshots/watch-browse-movies-dark.png)<br>Every movie with the browse banner, Shuffle and filters | ![Watch search](docs/screenshots/watch-search-dark.png)<br>Search with type chips and titles to request                                     |
| ![Watch party guest](docs/screenshots/watch-party-guest-dark.png)<br>Watch party guest page                               | ![Watch party](docs/screenshots/watch-party-dark.png)<br>Watch party host with the party panel                                              |
| ![Player](docs/screenshots/player-dark.png)<br>Player with subtitles                                                      | ![Audio and subtitles](docs/screenshots/player-subtitles-dark.png)<br>Audio and subtitles panel                                             |
| ![Skip intro](docs/screenshots/player-skip-intro-dark.png)<br>Skip intro from the chapter markers                         | ![Up next](docs/screenshots/player-up-next-dark.png)<br>Up next during the credits                                                          |
| ![Listen mode](docs/screenshots/player-listen-dark.png)<br>Listen mode                                                    | ![Playback stats](docs/screenshots/player-stats-dark.png)<br>Playback stats overlay                                                         |
| ![Sign in](docs/screenshots/login-dark.png)<br>Sign in                                                                    |                                                                                                                                             |

### Android TV

The Android TV app draws the same 960 by 540 dp layout on every TV, shown here at 4K.

|                                                                                                             |                                                                                                                          |
| ----------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------ |
| ![TV home](docs/screenshots/tv-home.png)<br>Home on Android TV                                              | ![TV search](docs/screenshots/tv-search.png)<br>Search with type chips                                                   |
| ![TV movie](docs/screenshots/tv-movie.png)<br>Movie page with picture and sound badges and the version list | ![TV movie menu](docs/screenshots/tv-detail-menu.png)<br>Movie page More menu                                            |
| ![TV movies](docs/screenshots/tv-movies.png)<br>Every movie with the browse banner, sort and filters        | ![TV movies filtered](docs/screenshots/tv-movies-filtered.png)<br>Movies filtered by genre, watch state and picture      |
| ![TV show](docs/screenshots/tv-show.png)<br>Show page with episodes                                         | ![TV season extras](docs/screenshots/tv-show-season-extras.png)<br>Season extras below the episodes                      |
| ![TV versions](docs/screenshots/tv-player-versions.png)<br>Picking a version in the player                  | ![TV playback stats](docs/screenshots/tv-player-stats.png)<br>Playback stats overlay                                     |
| ![TV collections](docs/screenshots/tv-collections.png)<br>Collections                                       | ![TV profile menu](docs/screenshots/tv-profile-menu.png)<br>Profile menu with Switch profile, Watch parties and Settings |
| ![TV lyrics](docs/screenshots/tv-player-lyrics.png)<br>Lyrics that follow the song                          | ![TV audio settings](docs/screenshots/tv-player-audio-settings.png)<br>Audio settings with clear dialog and night mode   |
| ![TV equalizer](docs/screenshots/tv-player-equalizer.png)<br>Equalizer presets and bands                    |                                                                                                                          |

Movie posters and stills are from the Blender Foundation open films (CC-BY, © Blender Foundation, studio.blender.org). The Pioneer One artwork is from the Creative Commons series (CC BY-NC-SA). The search page shows the live TMDB and Deezer results for its query, with their artwork as those services serve it. The video playing in the Watch pages is a synthetic gradient and tone the script generates. Shows and anime use the same pages as movies, so they aren't shown separately. Music isn't shown because no openly licensed album covers were available.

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

The gallery above is captured by a script that builds the images from this checkout, runs them in a separate throwaway stack, adds the sample films and torrents, writes synthetic video files for the Watch pages, and saves each page into `docs/screenshots`. It needs Docker and `TMDB_API_KEY`, either set in the shell or in the `.env` file.

```sh
sh scripts/screenshots/run.sh
```

The Android TV images are drawn by the app's screenshot tests, which need only Docker. They land in `android/app/build/outputs/roborazzi`, and the ones the gallery shows are copied from there into `docs/screenshots`.

```sh
cd android && ./build.sh recordRoborazziDebug
```
