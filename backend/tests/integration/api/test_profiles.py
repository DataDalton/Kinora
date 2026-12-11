"""Viewer profiles are created with every account, keep their own watch progress, filter what kids
profiles see by age rating, count daily watch time, and are managed through /profiles with PINs
that are rate limited."""

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import pytest

from app.core.cache import getCacheClient
from app.core.security import get_password_hash
from app.services import profiles, watch_progress
from app.services.certifications import itemAgeRating
from tests.integration.api.librarySupport import insertRow

PASSWORD = "profile owner password"
VIEW_ALL = ["movies.view", "shows.view", "anime.view", "music.view"]
DURATION = 2400.0


@asynccontextmanager
async def clientAs(account, permissions=VIEW_ALL, withSession=True):
    """An httpx client signed in as the account, on its sign-in session unless withSession is False."""
    import httpx

    from app.api.v1.endpoints.auth import get_current_user
    from app.core.permissions import expandPermissions
    from app.main import app
    from app.schemas.user import UserWithPermissions

    now = datetime.now(timezone.utc)
    user = UserWithPermissions(
        id=account["id"],
        username=account["username"],
        is_active=True,
        permissions=sorted(expandPermissions(set(permissions))),
        created_at=now,
        updated_at=now,
    )
    user.sessionId = account["sessionId"] if withSession else None

    async def currentUser():
        return user

    app.dependency_overrides[get_current_user] = currentUser
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://kinora.test/api/v1") as client:
            yield client
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def clearPinFailures(userId):
    client = await getCacheClient()
    keys = [key async for key in client.scan_iter(f"*profile-pin:{userId}:*")]
    if keys:
        await client.delete(*keys)


@pytest.fixture
async def account(pool):
    """An account with a password, a sign-in session and its default profile."""
    from app.core.sessions import createSession

    userId = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('profile-owner', $1, true) RETURNING id",
        get_password_hash(PASSWORD),
    )
    async with pool.acquire() as conn:
        sessionId = await createSession(conn, userId, "Mozilla/5.0 (Windows NT 10.0) Chrome/140.0", "127.0.0.1")
        profileId = await profiles.createDefaultProfile(conn, userId, "profile-owner")
    await clearPinFailures(userId)
    yield {"id": userId, "username": "profile-owner", "sessionId": sessionId, "profileId": profileId}
    await clearPinFailures(userId)
    await pool.execute("DELETE FROM users WHERE id = $1", userId)


async def addProfile(pool, userId, name, **columns):
    names = ["user_id", "name", *columns]
    values = [userId, name, *columns.values()]
    placeholders = ", ".join(f"${index + 1}" for index in range(len(values)))
    return await pool.fetchval(
        f"INSERT INTO viewer_profiles ({', '.join(names)}) VALUES ({placeholders}) RETURNING id", *values
    )


async def chooseProfile(pool, account, profileId):
    await pool.execute("UPDATE user_sessions SET profile_id = $2 WHERE id = $1::uuid", account["sessionId"], profileId)


# Creation paths


@pytest.fixture
async def openRegistration(pool):
    before = await pool.fetchval("SELECT value FROM app_settings WHERE key = 'allow_user_registration'")
    if before is not None:
        await pool.execute("UPDATE app_settings SET value = 'true' WHERE key = 'allow_user_registration'")
    yield
    if before is not None:
        await pool.execute("UPDATE app_settings SET value = $1 WHERE key = 'allow_user_registration'", before)


CREATED_NAMES = ["registered-viewer", "admin-made-viewer", "oidc-viewer", "proxy-viewer"]


@pytest.fixture
async def createdAccounts(pool):
    yield
    await pool.execute("DELETE FROM users WHERE username = ANY($1::text[])", CREATED_NAMES)


async def profileNames(pool, username):
    rows = await pool.fetch(
        "SELECT vp.name FROM viewer_profiles vp JOIN users u ON u.id = vp.user_id WHERE u.username = $1", username
    )
    return [row["name"] for row in rows]


async def test_every_way_of_creating_an_account_creates_its_default_profile(
    pool, anonymousClient, adminUser, openRegistration, createdAccounts
):
    from app.api.v1.endpoints.auth import get_or_create_user_from_provider
    from tests.integration.api.librarySupport import clientWith

    # The setup wizard creates the first account through the same register route.
    registered = await anonymousClient.post(
        "/auth/register", json={"username": "registered-viewer", "password": PASSWORD}
    )
    assert registered.status_code == 201, registered.text
    assert await profileNames(pool, "registered-viewer") == ["registered-viewer"]

    async with clientWith(adminUser, ["system.users"]) as client:
        created = await client.post("/users/", json={"username": "admin-made-viewer", "password": PASSWORD})
        assert created.status_code in (200, 201), created.text
    assert await profileNames(pool, "admin-made-viewer") == ["admin-made-viewer"]

    async with pool.acquire() as conn:
        _user, isNew = await get_or_create_user_from_provider(conn, "oidc", "Test IdP", "subject-1", "oidc-viewer")
        assert isNew
        _user, isNew = await get_or_create_user_from_provider(
            conn, "forward_auth", "Proxy", "proxy-viewer", "proxy-viewer"
        )
        assert isNew
        _user, isNew = await get_or_create_user_from_provider(conn, "oidc", "Test IdP", "subject-1", "oidc-viewer")
        assert not isNew
    assert await profileNames(pool, "oidc-viewer") == ["oidc-viewer"]
    assert await profileNames(pool, "proxy-viewer") == ["proxy-viewer"]


async def test_an_account_without_profiles_gets_one_on_its_first_request(pool):
    from types import SimpleNamespace

    userId = await pool.fetchval(
        "INSERT INTO users (username, hashed_password, is_active) VALUES ('profileless', NULL, true) RETURNING id"
    )
    try:
        async with pool.acquire() as conn:
            active = await profiles.activeProfile(conn, SimpleNamespace(id=userId, sessionId=None))
        assert active["name"] == "profileless"
        assert active["chosen"] is False
    finally:
        await pool.execute("DELETE FROM users WHERE id = $1", userId)


# Watch progress per profile


async def clearProfileBuffer(profileId):
    client = await getCacheClient()
    keys = [key async for key in client.scan_iter(f"watchprogress:profile-item:{profileId}:*")]
    if keys:
        await client.delete(*keys)
    await client.delete(watch_progress.profileKey(profileId))


async def test_progress_belongs_to_the_profile_that_played(pool, conn, account):
    movieId = await insertRow(pool, "movies", title="Shared Movie", status="wanted", monitored=True, has_file=True)
    second = await addProfile(pool, account["id"], "Second viewer")
    try:
        await watch_progress.recordProgress(account["profileId"], "movie", movieId, 600.0, DURATION)
        ref = watch_progress.itemRef("movie", movieId)
        assert ref in await watch_progress.progressFor(conn, account["profileId"], [("movie", movieId)])
        assert await watch_progress.progressFor(conn, second, [("movie", movieId)]) == {}

        await watch_progress.flushBuffer(conn)
        row = await pool.fetchrow(
            "SELECT user_id, profile_id FROM watch_progress WHERE media_type = 'movie' AND media_id = $1", movieId
        )
        assert (row["user_id"], row["profile_id"]) == (account["id"], account["profileId"])

        await chooseProfile(pool, account, second)
        async with clientAs(account) as client:
            assert (await client.get("/playback/progress", params={"items": ref})).json() == {}
            assert (await client.get("/playback/continue")).json() == []
            marked = await client.post(
                "/playback/watched", json={"mediaType": "movie", "mediaId": movieId, "watched": True}
            )
            assert marked.json()["watched"] is True
        await chooseProfile(pool, account, account["profileId"])
        async with clientAs(account) as client:
            mine = (await client.get("/playback/progress", params={"items": ref})).json()
            assert mine[ref]["position"] == 600.0
            assert mine[ref]["watched"] is False
            assert [item["mediaId"] for item in (await client.get("/playback/continue")).json()] == [movieId]
    finally:
        await clearProfileBuffer(account["profileId"])
        await clearProfileBuffer(second)
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


async def test_reports_buffered_per_user_move_to_the_default_profile(pool, conn, account):
    movieId = await insertRow(pool, "movies", title="Legacy Buffer", status="wanted", monitored=True, has_file=True)
    client = await getCacheClient()
    legacyKey = f"watchprogress:item:{account['id']}:movie:{movieId}"
    try:
        await client.hset(legacyKey, mapping={"position": "321.0", "duration": "2400.0", "done": "0", "at": "1"})
        await client.sadd(watch_progress.LEGACY_DIRTY_KEY, f"{account['id']}:movie:{movieId}")
        await watch_progress.flushBuffer(conn)
        row = await pool.fetchrow(
            "SELECT profile_id, position_seconds FROM watch_progress WHERE media_type = 'movie' AND media_id = $1",
            movieId,
        )
        assert (row["profile_id"], row["position_seconds"]) == (account["profileId"], 321.0)
        assert not await client.exists(legacyKey)
    finally:
        await client.delete(legacyKey)
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


# Content filter


async def libraryRow(pool, table, **values):
    """A row with the not null columns its table needs, overridden by values."""
    defaults = {
        "movies": {"status": "wanted", "monitored": True, "has_file": False},
        "shows": {"status": "wanted", "monitored": True},
        "anime": {"status": "wanted", "monitored": True, "has_file": False},
        "episodes": {"monitored": True, "has_file": False},
        "anime_episodes": {"monitored": True, "has_file": False},
        "albums": {"status": "wanted", "monitored": True, "has_file": False},
        "tracks": {"monitored": True, "has_file": False},
    }[table]
    return await insertRow(pool, table, **{**defaults, **values})


@pytest.fixture
async def releaseRegion(pool):
    """Sets the release region to DE and puts the previous value back."""
    before = await pool.fetchrow("SELECT value FROM app_settings WHERE key = 'release_region'")
    await pool.execute(
        "INSERT INTO app_settings (key, value, value_type, is_encrypted, category) "
        "VALUES ('release_region', 'DE', 'string', FALSE, 'metadata') "
        "ON CONFLICT (key) DO UPDATE SET value = 'DE'"
    )
    profiles.clearRatingTable()
    yield "DE"
    if before is None:
        await pool.execute("DELETE FROM app_settings WHERE key = 'release_region'")
    else:
        await pool.execute("UPDATE app_settings SET value = $1 WHERE key = 'release_region'", before["value"])
    profiles.clearRatingTable()


MOVIE_CERTIFICATIONS = {
    # The release region wins over a stricter US rating.
    "region-allows": {"DE": "12", "US": "R"},
    # The release region wins over a milder US rating.
    "region-forbids": {"DE": "16", "US": "PG"},
    # Without a release region rating the US rating decides.
    "us-fallback": {"GB": "15", "US": "PG-13"},
    # Without either the lowest known rating decides.
    "lowest-known": {"GB": "PG", "FR": "U"},
    "unknown-only": {"DE": "not a rating"},
    "empty": {},
    "missing": None,
    # A rating for every country is a floor.
    "adult-floor": {"*": "18+", "US": "PG"},
}


async def visibleIds(conn, profile, mediaType, table, ids):
    condition, params = await profiles.profileContentFilter(conn, profile, mediaType, "m", paramStart=2)
    rows = await conn.fetch(f"SELECT m.id FROM {table} m WHERE m.id = ANY($1::int[]) AND {condition}", ids, *params)
    return {row["id"] for row in rows}


async def test_kids_profiles_see_movies_rated_for_their_age_in_the_release_region(pool, conn, releaseRegion):
    ids = {}
    for key, certifications in MOVIE_CERTIFICATIONS.items():
        ids[key] = await libraryRow(pool, "movies", title=f"Rated {key}", certifications=certifications)
    try:
        kids = {"id": 0, "is_kids": True, "max_age": 12}
        visible = await visibleIds(conn, kids, "movie", "movies", list(ids.values()))
        assert {key for key, movieId in ids.items() if movieId in visible} == {"region-allows", "lowest-known"}
        for key, certifications in MOVIE_CERTIFICATIONS.items():
            age = itemAgeRating(certifications, releaseRegion)
            assert (ids[key] in visible) == (age is not None and age <= 12), key

        teen = {"id": 0, "is_kids": True, "max_age": 13}
        assert ids["us-fallback"] in await visibleIds(conn, teen, "movie", "movies", list(ids.values()))
        adult = {"id": 0, "is_kids": False, "max_age": None}
        assert await visibleIds(conn, adult, "movie", "movies", list(ids.values())) == set(ids.values())
        assert await profiles.profileContentFilter(conn, adult, "movie", "m") == ("TRUE", [])
    finally:
        await pool.execute("DELETE FROM movies WHERE id = ANY($1::int[])", list(ids.values()))


async def test_kids_profiles_skip_adult_anime_mature_episodes_and_explicit_music(pool, conn, releaseRegion):
    kids = {"id": 0, "is_kids": True, "max_age": 12}
    mild = await libraryRow(pool, "anime", title="Mild Anime", certifications={"US": "TV-Y7"})
    adultFlag = await libraryRow(pool, "anime", title="Adult Flag", is_adult=True, certifications={"US": "TV-Y7"})
    adultRating = await libraryRow(pool, "anime", title="Adult Rating", certifications={"*": "18+"})
    familyShow = await libraryRow(pool, "shows", title="Family Show", certifications={"US": "TV-G"})
    matureShow = await libraryRow(pool, "shows", title="Mature Show", certifications={"US": "TV-MA"})
    familyEpisode = await libraryRow(pool, "episodes", show_id=familyShow, season_number=1, episode_number=1)
    matureEpisode = await libraryRow(pool, "episodes", show_id=matureShow, season_number=1, episode_number=1)
    mildEpisode = await libraryRow(pool, "anime_episodes", anime_id=mild, episode_number=1)
    adultEpisode = await libraryRow(pool, "anime_episodes", anime_id=adultFlag, episode_number=1)
    cleanAlbum = await libraryRow(pool, "albums", title="Clean Album")
    explicitAlbum = await libraryRow(pool, "albums", title="Explicit Album", explicit_lyrics=True)
    cleanTrack = await libraryRow(pool, "tracks", title="Clean Track", album_id=cleanAlbum)
    # An explicit track marks its album explicit, so it sits on the explicit one.
    explicitTrack = await libraryRow(
        pool, "tracks", title="Explicit Track", album_id=explicitAlbum, explicit_lyrics=True
    )
    try:
        assert await visibleIds(conn, kids, "anime", "anime", [mild, adultFlag, adultRating]) == {mild}
        assert await visibleIds(conn, kids, "show", "shows", [familyShow, matureShow]) == {familyShow}
        assert await visibleIds(conn, kids, "episode", "episodes", [familyEpisode, matureEpisode]) == {familyEpisode}
        assert await visibleIds(conn, kids, "anime_episode", "anime_episodes", [mildEpisode, adultEpisode]) == {
            mildEpisode
        }
        assert await visibleIds(conn, kids, "album", "albums", [cleanAlbum, explicitAlbum]) == {cleanAlbum}
        assert await visibleIds(conn, kids, "track", "tracks", [cleanTrack, explicitTrack]) == {cleanTrack}
        assert await profiles.itemVisible(conn, kids, "episode", familyEpisode)
        assert not await profiles.itemVisible(conn, kids, "track", explicitTrack)
    finally:
        await pool.execute("DELETE FROM tracks WHERE album_id = ANY($1::int[])", [cleanAlbum, explicitAlbum])
        await pool.execute("DELETE FROM albums WHERE id = ANY($1::int[])", [cleanAlbum, explicitAlbum])
        await pool.execute("DELETE FROM episodes WHERE show_id = ANY($1::int[])", [familyShow, matureShow])
        await pool.execute("DELETE FROM shows WHERE id = ANY($1::int[])", [familyShow, matureShow])
        await pool.execute("DELETE FROM anime_episodes WHERE anime_id = ANY($1::int[])", [mild, adultFlag])
        await pool.execute("DELETE FROM anime WHERE id = ANY($1::int[])", [mild, adultFlag, adultRating])


# Watch time and limits


async def test_watch_time_counts_unpaused_gaps_and_the_daily_limit_applies(pool, conn, account):
    start = datetime(2026, 12, 2, 15, 0, 0)
    session = f"limit-test-{account['profileId']}"
    profileId = account["profileId"]
    client = await getCacheClient()
    dayKey = profiles.watchTimeKey(profileId, start.date().isoformat())
    await client.delete(dayKey, profiles.reportMarkKey(session))
    try:
        assert await profiles.countWatchTime(profileId, session, paused=False, now=start) == 0
        assert await profiles.countWatchTime(profileId, session, False, now=start + timedelta(seconds=30)) == 30
        assert await profiles.countWatchTime(profileId, session, True, now=start + timedelta(seconds=40)) == 40
        # The time after a paused report does not count.
        assert await profiles.countWatchTime(profileId, session, False, now=start + timedelta(seconds=100)) == 40
        # A long silence counts at most MAX_COUNTED_GAP_SECONDS.
        later = start + timedelta(seconds=1000)
        assert await profiles.countWatchTime(profileId, session, False, now=later) == 40 + (
            profiles.MAX_COUNTED_GAP_SECONDS
        )
        assert await profiles.secondsWatchedToday(profileId, now=later) == 40 + profiles.MAX_COUNTED_GAP_SECONDS
        assert await profiles.secondsWatchedToday(profileId, now=start + timedelta(days=1)) == 0

        await pool.execute("UPDATE viewer_profiles SET daily_minutes = 1 WHERE id = $1", profileId)
        profile = await profiles.profileOf(conn, account["id"], profileId)
        reason = await profiles.playbackAllowed(conn, profile, now=later)
        assert reason == "profile-owner has used up today's watch time. It resets at midnight."
        assert await profiles.playbackAllowed(conn, profile, now=start + timedelta(days=1)) is None

        await pool.execute(
            "UPDATE viewer_profiles SET daily_minutes = NULL, bedtime_start = '20:00', bedtime_end = '07:00' "
            "WHERE id = $1",
            profileId,
        )
        profile = await profiles.profileOf(conn, account["id"], profileId)
        assert await profiles.playbackAllowed(conn, profile, now=start) is None
        assert (
            await profiles.playbackAllowed(conn, profile, now=datetime(2026, 12, 2, 21, 30))
            == "It is bedtime for profile-owner. Watching opens again at 07:00."
        )
        assert await profiles.playbackAllowed(conn, profile, now=datetime(2026, 12, 3, 6, 59)) is not None
        assert await profiles.playbackAllowed(conn, profile, now=datetime(2026, 12, 3, 7, 0)) is None
    finally:
        await client.delete(dayKey, profiles.reportMarkKey(session))


# Profile routes


async def test_listing_creating_and_the_active_profile(pool, account):
    async with clientAs(account) as client:
        listed = (await client.get("/profiles")).json()
        assert [(item["name"], item["active"], item["isDefault"], item["hasPin"]) for item in listed] == [
            ("profile-owner", True, True, False)
        ]
        active = (await client.get("/profiles/active")).json()
        assert (active["id"], active["chosen"], active["profileCount"]) == (account["profileId"], False, 1)
        assert active["blockedReason"] is None

        kids = await client.post(
            "/profiles", json={"name": "Little one", "isKids": True, "avatar": "cat", "color": "#22c55e"}
        )
        assert kids.status_code == 201, kids.text
        assert kids.json()["maxAge"] == profiles.DEFAULT_KIDS_MAX_AGE
        assert kids.json()["active"] is False
        assert "pin_hash" not in kids.json() and "pinHash" not in kids.json()

        assert (await client.post("/profiles", json={"name": "little ONE"})).status_code == 400
        assert (await client.post("/profiles", json={"name": "Bad", "avatar": "not-an-icon"})).status_code == 422
        assert (await client.post("/profiles", json={"name": "Bad", "pin": "12"})).status_code == 422
        assert (await client.post("/profiles", json={"name": "Bad", "bedtimeStart": "late"})).status_code == 422

        preferences = await client.post(
            "/profiles", json={"name": "Reader", "audioLanguage": "ger", "subtitleLanguage": "en"}
        )
        assert (preferences.json()["audioLanguage"], preferences.json()["subtitleLanguage"]) == ("de", "en")

        for index in range(profiles.MAX_PROFILES - 3):
            assert (await client.post("/profiles", json={"name": f"Extra {index}"})).status_code == 201
        assert (await client.post("/profiles", json={"name": "One too many"})).status_code == 400

        selected = await client.post(f"/profiles/{kids.json()['id']}/select", json={})
        assert selected.status_code == 200, selected.text
        active = (await client.get("/profiles/active")).json()
        assert (active["id"], active["chosen"], active["isKids"]) == (kids.json()["id"], True, True)
        # A kids profile can't manage profiles while the account has another kind.
        assert (await client.post("/profiles", json={"name": "Sneaky"})).status_code == 403
        assert (await client.patch(f"/profiles/{kids.json()['id']}", json={"dailyMinutes": 600})).status_code == 403


async def test_a_pin_protects_selecting_and_wrong_pins_are_rate_limited(pool, account):
    async with clientAs(account) as client:
        guarded = (await client.post("/profiles", json={"name": "Parent", "pin": "4321"})).json()
        assert guarded["hasPin"] is True
        url = f"/profiles/{guarded['id']}/select"
        assert (await client.post(url, json={})).status_code == 403
        assert (await client.post(url, json={"pin": "0000"})).status_code == 403
        selected = await client.post(url, json={"pin": "4321"})
        assert selected.status_code == 200
        assert selected.json()["active"] is True
        assert (
            await pool.fetchval("SELECT profile_id FROM user_sessions WHERE id = $1::uuid", account["sessionId"])
            == guarded["id"]
        )

        for _attempt in range(profiles.PIN_FAILURE_LIMIT - 1):
            assert (await client.post(url, json={"pin": "9999"})).status_code == 403
        locked = await client.post(url, json={"pin": "9999"})
        assert locked.status_code == 429
        assert int(locked.headers["Retry-After"]) > 0
        assert (await client.post(url, json={"pin": "4321"})).status_code == 429


async def test_changing_or_removing_a_pin_needs_the_current_pin_or_the_password(pool, account):
    async with clientAs(account) as client:
        target = (await client.post("/profiles", json={"name": "Guarded"})).json()
        url = f"/profiles/{target['id']}"
        # Setting a first PIN needs nothing more.
        assert (await client.patch(url, json={"pin": "1111"})).json()["hasPin"] is True
        assert (await client.patch(url, json={"pin": "2222"})).status_code == 403
        assert (await client.patch(url, json={"pin": "2222", "currentPin": "9999"})).status_code == 403
        assert (await client.patch(url, json={"pin": "2222", "password": "wrong password"})).status_code == 403
        changed = await client.patch(url, json={"pin": "2222", "currentPin": "1111"})
        assert changed.status_code == 200
        assert (await client.post(f"{url}/select", json={"pin": "2222"})).status_code == 200
        removed = await client.patch(url, json={"pin": None, "password": PASSWORD})
        assert removed.status_code == 200
        assert removed.json()["hasPin"] is False
        # Other fields change without a PIN.
        renamed = await client.patch(url, json={"name": "Renamed", "bedtimeStart": "19:30", "bedtimeEnd": "06:45"})
        assert (renamed.json()["name"], renamed.json()["bedtimeStart"], renamed.json()["bedtimeEnd"]) == (
            "Renamed",
            "19:30",
            "06:45",
        )


async def test_the_last_profile_can_not_be_deleted(pool, account):
    async with clientAs(account) as client:
        other = (await client.post("/profiles", json={"name": "Temporary"})).json()
        assert (await client.delete(f"/profiles/{other['id']}")).status_code == 204
        assert (await client.delete(f"/profiles/{account['profileId']}")).status_code == 400
        assert [item["id"] for item in (await client.get("/profiles")).json()] == [account["profileId"]]


async def test_profiles_of_another_account_are_out_of_reach(pool, account, adminUser):
    foreign = await profiles.createDefaultProfile(pool, adminUser.id, "test-admin")
    async with clientAs(account) as client:
        assert (await client.patch(f"/profiles/{foreign}", json={"name": "Mine now"})).status_code == 404
        assert (await client.post(f"/profiles/{foreign}/select", json={})).status_code == 404
        assert (await client.delete(f"/profiles/{foreign}")).status_code == 404


async def test_a_sign_in_without_a_session_watches_as_the_default_profile(pool, account):
    second = await addProfile(pool, account["id"], "Chosen elsewhere")
    await chooseProfile(pool, account, second)
    async with clientAs(account, withSession=False) as client:
        active = (await client.get("/profiles/active")).json()
        assert (active["id"], active["chosen"]) == (account["profileId"], False)
        assert (await client.post(f"/profiles/{second}/select", json={})).status_code == 400
