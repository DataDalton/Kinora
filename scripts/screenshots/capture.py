"""
Seeds the throwaway stack and captures the README gallery. run.sh starts it in the Playwright
container inside caddy's network namespace, so the stack answers at https://localhost.

Pages are laid out at 2560x1440 and drawn at 1.5x, the way a 4K screen at 150% scaling shows
them, and saved exactly as rendered.

The Watch pages play the synthetic files media.sh writes into the stack's data folder. Some
films and an openly licensed show get those files, three viewer profiles are added, and a few
items are played part way so Continue Watching and Next Up fill.
"""

import json
import os
import re
import shutil
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

from playwright.sync_api import sync_playwright

BASE = "https://localhost"
API = BASE + "/api/v1"
USERNAME = "admin"
PASSWORD = os.environ.get("SHOTS_PASSWORD", "")
OUT = "/gallery"
VIEWPORT = {"width": 2560, "height": 1440}
SCALE = 1.5
TLS = ssl._create_unverified_context()

# Blender Foundation open films on TMDB, licensed CC-BY, so their posters can be shown.
FILM_TMDB_IDS = [10378, 45745, 133701, 9761, 593048, 891761, 1062079, 358332, 457784]
# Public magnets for two of the films. The stack has no internet route, so they stay queued.
MAGNETS = [
    "magnet:?xt=urn:btih:dd8255ecdc7ca55fb0bbf81323d87062db1f6d1c&dn=Big+Buck+Bunny",
    "magnet:?xt=urn:btih:209c8226b299b308beaf2b9cd3fb49212dbd13ec&dn=Tears+of+Steel",
]
# Gallery file name and path. The movie page is the first film added.
PAGES = [
    ("dashboard", "/"),
    ("movies", "/movies"),
    ("movie-detail", "/movies/1"),
    ("calendar", "/calendar"),
    ("downloads", "/downloads"),
    ("settings-system-status-page", "/settings/system-status"),
    ("settings-network", "/settings?section=network"),
]

# Where media.sh leaves the sample files, as the backend sees the stack's data folder.
SEED_FOLDER = "/kinora/torrents/seed"
# How many of the films get the sample file. The rest stay without one, as wanted films.
FILMS_WITH_FILES = 6
# The film that also gets a second version and extras, by its place in FILM_TMDB_IDS.
EXTRAS_FILM = 1
# The lower resolution copy and the short clip media.sh writes. run.sh mounts the stack's data
# folder in the Playwright container at the same path the backend uses.
SEED_VERSION = SEED_FOLDER + "/movie-sd.mkv"
SEED_EXTRA = SEED_FOLDER + "/extra.mkv"
# The extras the film gets, as folder and file name inside the film's folder. The folder names
# are the ones media servers read as extras.
FILM_EXTRAS = [
    ("Featurettes", "Building the World.mkv"),
    ("Featurettes", "The Sound of the Film.mkv"),
    ("Behind The Scenes", "Animating the Lead.mkv"),
    ("Deleted Scenes", "The Market Chase.mkv"),
]
# The show's own extras, and the ones inside its first season folder.
SHOW_EXTRAS = [("Featurettes", "Meet the Crew.mkv")]
SEASON_EXTRAS = [("Behind The Scenes", "Shooting the Pilot.mkv")]
# CSS pixels left above the Extras heading when the page is scrolled to it, the Watch top bar's
# height plus a margin.
TOP_BAR_CLEARANCE = 72
# Pioneer One, a web series released under CC BY-NC-SA, found by name on TMDB.
SHOW_QUERY = "Pioneer One"
# The profile the progress is seeded on is the account's first one, renamed to this.
MAIN_PROFILE = "Alex"
EXTRA_PROFILES = [
    {"name": "Sam", "avatar": "rocket", "color": "#10b981"},
    {"name": "Mia", "avatar": "rabbit", "color": "#f59e0b", "isKids": True, "maxAge": 7},
]
# The capabilities the seeding sessions report, the codecs of the sample files.
SEED_CAPABILITIES = {
    "videoCodecs": ["h264"],
    "audioCodecs": ["aac"],
    "containers": ["mp4"],
    "mse": True,
}
# Seconds into the sample files where the player screenshots are taken. media.sh puts the
# episode's Opening chapter from 20 to 60 and End Credits from 260 to its end.
PLAYER_SECONDS = 257
INTRO_SECONDS = 24
CREDITS_SECONDS = 262


def call(method, path, body=None, token=None, form=False):
    """Sends one API request and returns the status code and the decoded body."""
    headers = {}
    data = None
    if body is not None:
        if form:
            data = urllib.parse.urlencode(body).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(API + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, context=TLS, timeout=60) as response:
            payload = response.read()
            return response.status, json.loads(payload) if payload else None
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode(errors="replace")[:500]


def waitFor(description, check, timeout=600, interval=3):
    """Polls check until it returns a truthy value, failing after timeout seconds."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = check()
            if result:
                return result
        except (OSError, urllib.error.URLError):
            pass
        time.sleep(interval)
    raise SystemExit(f"Timed out waiting for {description}")


def expectOk(label, status, body):
    if status >= 300:
        raise SystemExit(f"{label} failed with {status}: {body}")
    return body


def signIn(username, password):
    status, body = call("POST", "/auth/login", {"username": username, "password": password}, form=True)
    return expectOk(f"Signing in as {username}", status, body)["access_token"]


def seed():
    """Creates the admin, finishes setup, adds the films and torrents, and seeds Watch mode."""
    waitFor("the API", lambda: call("GET", "/auth/registration-status")[0] == 200)
    print("API is up", flush=True)

    expectOk("Sign up", *call("POST", "/auth/register", {"username": USERNAME, "password": PASSWORD}))
    token = signIn(USERNAME, PASSWORD)
    expectOk("Finishing setup", *call("POST", "/setup/complete", token=token))

    filmIds = []
    for tmdbId in FILM_TMDB_IDS:
        film = {"tmdb_id": tmdbId, "monitored": True, "media_profile_id": 1, "add_sequels": False}
        added = expectOk(f"Adding film {tmdbId}", *call("POST", "/movies/", film, token=token))
        filmIds.append(added["id"])
        print("Added", added.get("title"), flush=True)

    # Kinora signs in to qBittorrent and replaces its first-run password before it lists torrents.
    def torrents():
        status, body = call("GET", "/downloads/torrents?fresh=true", token=token)
        return body.get("torrents") if status == 200 and body.get("configured") else None

    waitFor("qBittorrent", lambda: torrents() is not None)
    for magnet in MAGNETS:
        expectOk("Adding a torrent", *call("POST", "/downloads/add", {"url": magnet}, token=token))
    waitFor("the torrents to show", lambda: len(torrents() or []) >= len(MAGNETS))
    print("Added", len(MAGNETS), "torrents", flush=True)

    watch = seedWatch(token, filmIds)

    # FlareSolverr starts its browser before it answers, so the status page waits for it.
    def flaresolverrHealthy():
        call("POST", "/system/status/refresh", token=token)
        status, body = call("GET", "/system/status/", token=token)
        return status == 200 and body["externalApis"].get("flaresolverr", {}).get("status") == "healthy"

    waitFor("FlareSolverr", flaresolverrHealthy, timeout=300, interval=5)
    print("FlareSolverr is up", flush=True)
    return watch


def rootFolder(token, mediaType):
    """The path of the library folder of a media type such as movies or shows."""
    folders = expectOk("Listing root folders", *call("GET", f"/root-folders/?media_type={mediaType}", token=token))
    if not folders:
        raise SystemExit(f"There is no {mediaType} root folder")
    return folders[0]["root_path"]


def scanned(token, folder, mediaType):
    """The scanned file entries of a seed folder, matched or not."""
    body = {"directory_path": folder, "media_type": mediaType, "recursive": True, "skip_samples": False}
    result = expectOk(f"Scanning {folder}", *call("POST", "/library-import/scan", body, token=token))
    entries = result["matched_files"] + result["unmatched_files"]
    return [entry.get("scanned_file", entry) for entry in entries]


def importFiles(token, mediaType, items, rootPath):
    """Copies each scanned file into the library as the given title through the library import."""
    body = {
        "scanned_files": items,
        "media_type": mediaType,
        "root_folder_path": rootPath,
        "copy_mode": "copy",
        "media_profile_id": 1,
        "monitored": False,
    }
    result = expectOk(f"Importing {mediaType} files", *call("POST", "/library-import/import", body, token=token))
    if result["failed_count"]:
        raise SystemExit(f"Some {mediaType} files did not import: {result['failed_items']}")


def playTo(token, mediaType, mediaId, position):
    """Plays an item for a moment and stops at position, the way a viewer leaving it would."""
    body = {"mediaType": mediaType, "mediaId": mediaId, "startPosition": position, "capabilities": SEED_CAPABILITIES}
    session = expectOk(f"Playing {mediaType} {mediaId}", *call("POST", "/playback/sessions", body, token=token))
    sessionId = session["playSessionId"]
    call("POST", f"/playback/sessions/{sessionId}/progress", {"position": position, "paused": True}, token=token)
    call("POST", f"/playback/sessions/{sessionId}/stop", {"position": position}, token=token)


def seedWatch(token, filmIds):
    """Gives films and a show their sample files, adds profiles and plays a few items part way."""
    showId, episodeIds = addSampleFiles(token, filmIds)
    addVersionAndExtras(token, filmIds[EXTRAS_FILM], showId)
    seedViewing(token, filmIds, episodeIds)
    return {"token": token, "filmIds": filmIds, "showId": showId, "episodeIds": episodeIds}


def addSampleFiles(token, filmIds):
    """Imports the sample film for the first films and the episodes for the show. Returns the show's ids."""
    movieRoot = rootFolder(token, "movies")
    showRoot = rootFolder(token, "shows")
    movieFile = next(f for f in scanned(token, SEED_FOLDER, "movie") if f["file_path"].endswith("/movie.mkv"))

    films = []
    for filmId in filmIds[:FILMS_WITH_FILES]:
        film = expectOk("Reading a film", *call("GET", f"/movies/{filmId}", token=token))
        films.append(film)
    importFiles(
        token,
        "movie",
        [
            {
                "tmdb_id": film["tmdb_id"],
                "title": film["title"],
                "release_date": film.get("release_date"),
                "scanned_file": movieFile,
            }
            for film in films
        ],
        movieRoot,
    )
    print("Gave", len(films), "films the sample file", flush=True)

    results = expectOk(
        "Searching for the show",
        *call("GET", "/search/?" + urllib.parse.urlencode({"query": SHOW_QUERY, "media_type": "show"}), token=token),
    )
    found = next((r for r in results if (r.get("title") or "").lower() == SHOW_QUERY.lower()), None)
    if found is None:
        raise SystemExit(f"TMDB has no show named {SHOW_QUERY}")
    showBody = {"title": found["title"], "tmdb_id": found["id"], "monitored": False, "media_profile_id": 1}
    show = expectOk("Adding the show", *call("POST", "/shows/", showBody, token=token))
    showId = show["id"]
    # Reading the season fills its episodes from TMDB, so the import finds their titles.
    call("GET", f"/shows/{showId}/seasons/1/episodes", token=token)
    episodeFiles = sorted(
        (f for f in scanned(token, SEED_FOLDER + "/episodes", "show") if f.get("episode")),
        key=lambda f: f["episode"],
    )
    importFiles(
        token,
        "show",
        [{"tmdb_id": found["id"], "title": found["title"], "scanned_file": f} for f in episodeFiles],
        showRoot,
    )
    season = expectOk("Reading the episodes", *call("GET", f"/shows/{showId}/seasons/1/episodes", token=token))
    ordered = sorted(season["episodes"], key=lambda e: e["episode_number"])
    episodeIds = [e["id"] for e in ordered if e.get("has_file")]
    print("Added", found["title"], "with", len(episodeIds), "episode files", flush=True)
    return showId, episodeIds


def copyInto(source, folder, entries):
    """Copies source into folder once for each extras folder and file name pair."""
    for subfolder, name in entries:
        target = os.path.join(folder, subfolder)
        os.makedirs(target, exist_ok=True)
        shutil.copyfile(source, os.path.join(target, name))


def addVersionAndExtras(token, filmId, showId):
    """
    Puts the lower resolution copy beside one film's file as a second version, adds extras to that
    film, to the show and to its first season, then rescans both so their extras are indexed.
    """
    film = expectOk("Reading the extras film", *call("GET", f"/movies/{filmId}", token=token))
    filePath = film["file_path"]
    filmFolder = filePath if os.path.isdir(filePath) else os.path.dirname(filePath)
    stem = os.path.splitext(os.path.basename(filePath))[0] if os.path.isfile(filePath) else film["title"]
    shutil.copyfile(SEED_VERSION, os.path.join(filmFolder, f"{stem} - SD.mkv"))
    copyInto(SEED_EXTRA, filmFolder, FILM_EXTRAS)
    expectOk("Rescanning the extras film", *call("POST", f"/movies/{filmId}/rescan", token=token))

    season = expectOk("Reading the episodes", *call("GET", f"/shows/{showId}/seasons/1/episodes", token=token))
    episodePath = next(e["file_path"] for e in season["episodes"] if e.get("file_path"))
    episodeFolder = os.path.dirname(episodePath)
    if re.match(r"^season[\s._-]*\d+$", os.path.basename(episodeFolder), re.IGNORECASE):
        copyInto(SEED_EXTRA, os.path.dirname(episodeFolder), SHOW_EXTRAS)
        copyInto(SEED_EXTRA, episodeFolder, SEASON_EXTRAS)
    else:
        copyInto(SEED_EXTRA, episodeFolder, SHOW_EXTRAS)
    expectOk("Rescanning the show", *call("POST", f"/shows/{showId}/rescan", token=token))
    print("Added a second version and extras to", film["title"], "and extras to the show", flush=True)


def seedViewing(token, filmIds, episodeIds):
    """Queues the media analysis, adds the profiles and plays a few items part way."""
    # Chapter markers and seek bar thumbnails come from the media analysis.
    for filmId in filmIds[:2]:
        call("POST", f"/media-analysis/movie/{filmId}", token=token)
    for episodeId in episodeIds:
        call("POST", f"/media-analysis/episode/{episodeId}", token=token)

    profiles = expectOk("Listing profiles", *call("GET", "/profiles", token=token))
    mainProfileId = profiles[0]["id"]
    rename = {"name": MAIN_PROFILE, "avatar": "star", "color": "#6366f1"}
    expectOk("Renaming the first profile", *call("PATCH", f"/profiles/{mainProfileId}", rename, token=token))
    for profile in EXTRA_PROFILES:
        expectOk(f"Adding profile {profile['name']}", *call("POST", "/profiles", profile, token=token))

    # The first two episodes are watched, so Next Up offers the third. Continue Watching gets two films.
    for episodeId in episodeIds[:2]:
        watched = {"mediaType": "episode", "mediaId": episodeId, "watched": True}
        expectOk("Marking an episode watched", *call("POST", "/playback/watched", watched, token=token))
    expectOk(
        "Marking a film watched",
        *call(
            "POST", "/playback/watched", {"mediaType": "movie", "mediaId": filmIds[3], "watched": True}, token=token
        ),
    )
    playTo(token, "movie", filmIds[0], 240)
    playTo(token, "movie", filmIds[2], 410)

    def continueFilled():
        status, body = call("GET", "/watch/home", token=token)
        if status != 200:
            return False
        ids = {row["id"] for row in body["rows"]}
        return "continue" in ids and "nextup" in ids

    waitFor("Continue Watching and Next Up", continueFilled, timeout=300, interval=5)
    print("Watch home has Continue Watching and Next Up", flush=True)

    def analysed():
        status, body = call("GET", f"/media-analysis/episode/{episodeIds[2]}", token=token)
        return status == 200 and any(f.get("markers") for f in body.get("files", []))

    waitFor("the episode markers", analysed, timeout=600, interval=5)
    print("Episode markers are ready", flush=True)


def settle(page):
    """Waits for network quiet, spinners, and text loaders such as "Loading mesh settings..."."""
    try:
        page.wait_for_load_state("networkidle", timeout=10000)
    except Exception:
        pass
    for _ in range(20):
        if page.locator(".animate-spin").filter(visible=True).count() == 0:
            break
        page.wait_for_timeout(500)
    try:
        page.get_by_text(re.compile(r"^Loading")).first.wait_for(state="hidden", timeout=15000)
    except Exception:
        pass
    page.wait_for_timeout(1200)


def save(page, name, folder=OUT):
    settle(page)
    page.screenshot(path=f"{folder}/{name}-dark.png")
    print("Captured", name, flush=True)


def waitForPlayback(page, seconds):
    """Waits until the player's video has played past seconds and its artwork and fonts are in."""
    page.wait_for_function(
        "s => { const v = document.querySelector('video'); return v && v.readyState >= 3 && v.currentTime >= s; }",
        arg=seconds,
        timeout=90000,
    )
    page.wait_for_timeout(1500)


def savePlayer(page, name, folder=OUT):
    """Moves the pointer over the picture so the controls show, then saves at once, before they fade."""
    viewport = page.viewport_size
    page.mouse.move(viewport["width"] / 2, viewport["height"] / 2)
    page.mouse.move(viewport["width"] / 2 + 8, viewport["height"] / 2 + 8)
    # The controls fade in and the subtitles move up above them after that.
    page.wait_for_timeout(900)
    page.screenshot(path=f"{folder}/{name}-dark.png")
    print("Captured", name, flush=True)


def newContext(browser, viewport=VIEWPORT, scale=SCALE):
    context = browser.new_context(
        viewport=viewport, device_scale_factor=scale, ignore_https_errors=True, color_scheme="dark"
    )
    context.add_init_script("try { localStorage.setItem('theme', 'dark'); } catch (e) {}")
    return context


def signInPage(page):
    page.goto(BASE + "/login")
    page.fill("#username", USERNAME)
    page.fill("input[type=password]", PASSWORD)
    page.click("button[type=submit]")
    page.wait_for_url(lambda url: "/login" not in url, timeout=30000)


def scrollToExtras(page):
    """Waits for the detail page's Extras section and scrolls it to just below the top bar."""
    extras = page.locator("section[aria-label=Extras]")
    extras.wait_for(timeout=60000)
    # The top bar is drawn over the page, so a scroll margin leaves the heading just below it.
    extras.evaluate(
        f"e => {{ e.style.scrollMarginTop = '{TOP_BAR_CLEARANCE}px'; e.scrollIntoView({{ block: 'start' }}); }}"
    )
    page.wait_for_timeout(800)


def captureExtrasFilm(page, filmId, folder=OUT):
    """The page of the film with two versions and extras, with its More menu and version list open."""
    # The second version is probed in the background, so the page is reloaded until both are listed.
    version = page.get_by_role("button", name="Version", exact=True)
    for _ in range(20):
        page.goto(f"{BASE}/watch/movie/{filmId}")
        settle(page)
        if version.count():
            break
        page.wait_for_timeout(3000)
    version.wait_for(timeout=30000)

    page.locator("button[aria-label^='More for ']").first.click()
    page.get_by_role("menu").wait_for(timeout=10000)
    save(page, "watch-movie-menu", folder)
    page.keyboard.press("Escape")
    page.get_by_role("menu").wait_for(state="hidden", timeout=10000)

    version.click()
    page.get_by_role("listbox", name="Version").wait_for(timeout=10000)
    save(page, "watch-movie-versions", folder)
    page.keyboard.press("Escape")

    scrollToExtras(page)
    save(page, "watch-movie-extras", folder)


def captureWatch(page, watch, folder=OUT, scale=SCALE):
    """The Watch pages and the player, in a signed-in page with no profile chosen, and a party guest's page."""
    filmIds = watch["filmIds"]
    episodeIds = watch["episodeIds"]

    page.goto(BASE + "/watch")
    page.get_by_text("Who is watching?").wait_for(timeout=30000)
    save(page, "watch-profiles", folder)
    page.get_by_role("button", name=MAIN_PROFILE, exact=True).click()
    page.get_by_text("Continue Watching").first.wait_for(timeout=30000)
    save(page, "watch-home", folder)

    page.goto(f"{BASE}/watch/movie/{filmIds[0]}")
    save(page, "watch-movie", folder)
    captureExtrasFilm(page, filmIds[EXTRAS_FILM], folder)

    page.goto(f"{BASE}/watch/show/{watch['showId']}")
    save(page, "watch-show", folder)
    scrollToExtras(page)
    save(page, "watch-show-extras", folder)
    page.goto(f"{BASE}/watch/movies")
    page.get_by_role("button", name="Sort by").wait_for(timeout=30000)
    save(page, "watch-browse-movies", folder)
    # TMDB lists the three Caminandes shorts, Blender open films the sample library leaves out, so the
    # page offers them to request.
    page.goto(f"{BASE}/watch/search?q=Caminandes")
    page.get_by_label("Not in your library yet").wait_for(timeout=30000)
    save(page, "watch-search", folder)

    # The sample's English subtitles are turned on with the c key, since the audio is English too.
    page.goto(f"{BASE}/play/movie/{filmIds[0]}?t={PLAYER_SECONDS}")
    waitForPlayback(page, PLAYER_SECONDS + 1)
    page.keyboard.press("c")
    page.locator("button[aria-label^='Audio and subtitles'][data-state=on]").wait_for(timeout=30000)
    waitForPlayback(page, PLAYER_SECONDS + 3)
    savePlayer(page, "player", folder)

    # The Audio and subtitles panel, open on the subtitle tracks.
    page.locator("button[aria-label^='Audio and subtitles']").click()
    panel = page.get_by_role("dialog", name="Audio and subtitles")
    panel.wait_for(timeout=30000)
    panel.get_by_role("tab", name="Subtitles", exact=True).click()
    page.wait_for_timeout(600)
    savePlayer(page, "player-subtitles", folder)
    panel.get_by_label("Close audio and subtitles").click()
    panel.wait_for(state="hidden", timeout=10000)

    # The stats overlay, opened from the More menu. The choice is kept, so it is closed again after.
    page.get_by_role("button", name="More", exact=True).click()
    page.get_by_role("menu", name="More").get_by_role("menuitemcheckbox", name=re.compile("^Stats")).click()
    page.get_by_label("Playback stats").wait_for(timeout=30000)
    page.wait_for_timeout(2500)
    savePlayer(page, "player-stats", folder)
    page.keyboard.press("i")
    page.get_by_label("Playback stats").wait_for(state="hidden", timeout=10000)

    page.goto(f"{BASE}/play/episode/{episodeIds[2]}?t={INTRO_SECONDS}")
    waitForPlayback(page, INTRO_SECONDS + 1)
    page.get_by_role("button", name=re.compile("Skip intro", re.I)).wait_for(timeout=30000)
    savePlayer(page, "player-skip-intro", folder)

    page.goto(f"{BASE}/play/episode/{episodeIds[2]}?t={CREDITS_SECONDS}")
    waitForPlayback(page, CREDITS_SECONDS + 1)
    page.get_by_label("Up next").wait_for(timeout=30000)
    savePlayer(page, "player-up-next", folder)

    # Listen mode is kept for the tab, so it is turned on before the player opens and off after.
    page.evaluate("sessionStorage.setItem('kinora.player.listen', '1')")
    page.goto(f"{BASE}/play/movie/{filmIds[2]}?t={PLAYER_SECONDS}")
    waitForPlayback(page, PLAYER_SECONDS + 1)
    savePlayer(page, "player-listen", folder)
    page.evaluate("sessionStorage.removeItem('kinora.player.listen')")

    # The party starts here and the host opens it first, since a guest may join only while the host
    # has the player open and the party ends soon after the host leaves. A party starts paused at the
    # host's position, so the player waits for the picture rather than playback.
    watch["partyId"] = startParty(watch)
    page.goto(f"{BASE}/play/movie/{filmIds[0]}?party={watch['partyId']}")
    page.wait_for_function(
        "() => { const v = document.querySelector('video'); return v && v.readyState >= 2; }", timeout=90000
    )

    # A guest opens the party link in a browser that is not signed in and joins with a name.
    invite = expectOk(
        "Reading the party link", *call("GET", f"/parties/{watch['partyId']}/invite-link", token=watch["token"])
    )
    guestContext = newContext(page.context.browser, page.viewport_size, scale)
    guest = guestContext.new_page()
    guest.goto(BASE + urllib.parse.urlparse(invite["inviteUrl"]).path)
    guest.get_by_placeholder("The others see this").fill("Riley")
    guest.get_by_role("button", name="Join", exact=True).click()
    guest.wait_for_function(
        "() => { const v = document.querySelector('video'); return v && v.readyState >= 2; }", timeout=90000
    )
    savePlayer(guest, "watch-party-guest", folder)

    page.bring_to_front()
    page.get_by_label("Open the party panel").click()
    page.get_by_label("Watch party").wait_for(timeout=30000)
    savePlayer(page, "watch-party", folder)
    guestContext.close()


def startParty(watch):
    """Starts a watch party on the first film that a second account has joined."""
    token = watch["token"]
    groups = expectOk("Listing groups", *call("GET", "/permissions/groups", token=token))
    viewers = [g["id"] for g in groups if g["name"] == "viewer"]
    guestPassword = PASSWORD + "-guest"
    expectOk(
        "Adding a second account",
        *call("POST", "/users/", {"username": "jordan", "password": guestPassword, "groupIds": viewers}, token=token),
    )
    party = expectOk(
        "Starting a watch party",
        *call(
            "POST",
            "/parties",
            {"mediaType": "movie", "mediaId": watch["filmIds"][0], "position": PLAYER_SECONDS},
            token=token,
        ),
    )
    partyId = party.get("party", party)["id"]
    friend = signIn("jordan", guestPassword)
    expectOk("Joining the party", *call("POST", f"/parties/{partyId}/join", {}, token=friend))
    return partyId


def capture(watch):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = newContext(browser)
        page = context.new_page()

        page.goto(BASE + "/login")
        save(page, "login")
        signInPage(page)

        for name, path in PAGES:
            page.goto(BASE + path)
            save(page, name)

        # The first profile's editor, open on the movie quality ranking.
        page.goto(BASE + "/media-profiles")
        settle(page)
        page.get_by_role("button", name="Edit").first.click()
        page.wait_for_timeout(1000)
        form = page.locator("form").first
        form.get_by_role("button", name="Movies", exact=True).first.click()
        page.wait_for_timeout(400)
        form.get_by_role("button", name="Quality", exact=True).last.click()
        save(page, "media-profile-movies-quality")

        captureWatch(page, watch)

        browser.close()


if __name__ == "__main__":
    capture(seed())
