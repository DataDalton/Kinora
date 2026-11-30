"""
Seeds the throwaway stack and captures the README gallery. run.sh starts it in the Playwright
container inside caddy's network namespace, so the stack answers at https://localhost.

Pages are laid out at 2560x1440 and drawn at 1.5x, the way a 4K screen at 150% scaling shows
them, and saved exactly as rendered.
"""

import json
import os
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

from playwright.sync_api import sync_playwright

BASE = "https://localhost"
API = BASE + "/api/v1"
USERNAME = "admin"
PASSWORD = os.environ["SHOTS_PASSWORD"]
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
]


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


def seed():
    """Creates the admin, finishes setup, and adds the films and torrents."""
    waitFor("the API", lambda: call("GET", "/auth/registration-status")[0] == 200)
    print("API is up", flush=True)

    expectOk("Sign up", *call("POST", "/auth/register", {"username": USERNAME, "password": PASSWORD}))
    status, body = call("POST", "/auth/login", {"username": USERNAME, "password": PASSWORD}, form=True)
    token = expectOk("Sign in", status, body)["access_token"]
    expectOk("Finishing setup", *call("POST", "/setup/complete", token=token))

    for tmdbId in FILM_TMDB_IDS:
        film = {"tmdb_id": tmdbId, "monitored": True, "media_profile_id": 1, "add_sequels": False}
        added = expectOk(f"Adding film {tmdbId}", *call("POST", "/movies/", film, token=token))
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

    # FlareSolverr starts its browser before it answers, so the status page waits for it.
    def flaresolverrHealthy():
        call("POST", "/system/status/refresh", token=token)
        status, body = call("GET", "/system/status/", token=token)
        return status == 200 and body["externalApis"].get("flaresolverr", {}).get("status") == "healthy"

    waitFor("FlareSolverr", flaresolverrHealthy, timeout=300, interval=5)
    print("FlareSolverr is up", flush=True)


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


def save(page, name):
    settle(page)
    page.screenshot(path=f"{OUT}/{name}-dark.png")
    print("Captured", name, flush=True)


def capture():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(
            viewport=VIEWPORT, device_scale_factor=SCALE, ignore_https_errors=True, color_scheme="dark"
        )
        context.add_init_script("try { localStorage.setItem('theme', 'dark'); } catch (e) {}")
        page = context.new_page()

        page.goto(BASE + "/login")
        save(page, "login")
        page.fill("#username", USERNAME)
        page.fill("input[type=password]", PASSWORD)
        page.click("button[type=submit]")
        page.wait_for_url(lambda url: "/login" not in url, timeout=30000)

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

        browser.close()


seed()
capture()
