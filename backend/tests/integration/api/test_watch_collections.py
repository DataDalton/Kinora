"""Watch collections. Manual and smart collections are created, listed, paged, changed and deleted with the
manage permission of what they hold, pins belong to one profile, seasonal collections show only inside their
window, the daily upkeep keeps the system collections, and every rule field matches the right rows in SQL."""

from datetime import date, datetime, timezone

import pytest

from app.services.watch import cards as watchCards
from app.services.watch import collections as watchCollections
from app.services.watch import rules
from tests.integration.api.watchSupport import (
    ACTION,
    DRAMA,
    HORROR,
    PLAY_ALL,
    SAGA_ID,
    VIEW_ALL,
    account,
    library,
    setProgress,
    watchApi,
)

ALL = VIEW_ALL + PLAY_ALL
ADMIN = ["system.admin"]

__all__ = ["account", "library"]


@pytest.fixture
async def cleanup(pool):
    """Deletes the collections a test names in the list it is given."""
    created = []
    yield created
    if created:
        await pool.execute("DELETE FROM collections WHERE id = ANY($1::int[])", created)


async def test_manual_collection_lifecycle(pool, library, account, cleanup):
    async with watchApi(pool, account, ADMIN) as api:
        response = await api.post(
            "/watch/collections",
            json={
                "name": "Wtst Picks",
                "description": "Hand picked",
                "items": [
                    {"mediaType": "show", "id": library["show"]},
                    {"mediaType": "movie", "id": library["movieNew"]},
                    {"mediaType": "album", "id": library["album"]},
                ],
            },
        )
        assert response.status_code == 201, response.text
        created = response.json()
        cleanup.append(created["id"])
        assert created["kind"] == "manual" and created["itemCount"] == 3 and created["canEdit"] is True
        assert created["posterPath"] is not None

        items = (await api.get(f"/watch/collections/{created['id']}/items")).json()
        assert [card["mediaType"] for card in items["items"]] == ["show", "movie", "album"]
        assert items["collection"]["name"] == "Wtst Picks"

        listed = (await api.get("/watch/collections")).json()["collections"]
        entry = next(entry for entry in listed if entry["id"] == created["id"])
        assert entry["itemCount"] == 3 and entry["pinned"] is False and entry["description"] == "Hand picked"

        changed = await api.patch(
            f"/watch/collections/{created['id']}",
            json={"name": "Wtst Picks Two", "items": [{"mediaType": "movie", "id": library["movieThird"]}]},
        )
        assert changed.status_code == 200, changed.text
        assert changed.json()["name"] == "Wtst Picks Two" and changed.json()["itemCount"] == 1

        duplicate = await api.post("/watch/collections", json={"name": "Wtst Picks Two"})
        assert duplicate.status_code == 409
        missing = await api.post(
            "/watch/collections", json={"name": "Wtst Missing", "items": [{"mediaType": "movie", "id": 999999999}]}
        )
        assert missing.status_code == 404
        badRules = await api.post(
            "/watch/collections",
            json={"name": "Wtst Bad", "kind": "smart", "rules": {"conditions": [{"field": "colour", "op": "is"}]}},
        )
        assert badRules.status_code == 400 and "colour" in badRules.json()["detail"]

        assert (await api.delete(f"/watch/collections/{created['id']}")).status_code == 204
        assert (await api.get(f"/watch/collections/{created['id']}/items")).status_code == 404


async def test_smart_collection_matches_live_and_stores_its_matches(pool, library, account, cleanup):
    async with watchApi(pool, account, ADMIN) as api:
        response = await api.post(
            "/watch/collections",
            json={
                "name": "Wtst Smart",
                "kind": "smart",
                "sort": "year",
                "rules": {
                    "match": "all",
                    "conditions": [
                        {"field": "genre", "op": "includes", "value": ACTION},
                        {"field": "mediaType", "op": "is", "value": "movie"},
                    ],
                },
            },
        )
        assert response.status_code == 201, response.text
        smart = response.json()
        cleanup.append(smart["id"])
        items = (await api.get(f"/watch/collections/{smart['id']}/items")).json()["items"]
        assert [card["title"] for card in items] == ["Wtst Epsilon Action", "Wtst Alpha Action", "Wtst Beta Action"]
        stored = await pool.fetch(
            "SELECT media_id FROM collection_items WHERE collection_id = $1 ORDER BY sort_order", smart["id"]
        )
        assert [row["media_id"] for row in stored] == [
            library["movieThird"],
            library["movieNew"],
            library["movieOld"],
            library["movieWanted"],
        ]
        detail = (await api.get(f"/watch/item/movie/{library['movieNew']}")).json()
        assert {"id": smart["id"], "name": "Wtst Smart"} in detail["collections"]
        row = (await api.get(f"/watch/rows/collection:{smart['id']}", params={"limit": 2})).json()
        assert len(row["items"]) == 2 and row["more"] is True

    async with watchApi(pool, account, ALL, profileId=account["kidsId"]) as api:
        kidsItems = (await api.get(f"/watch/collections/{smart['id']}/items")).json()["items"]
        assert [card["title"] for card in kidsItems] == ["Wtst Epsilon Action", "Wtst Alpha Action"]
        listed = (await api.get("/watch/collections")).json()["collections"]
        assert next(entry for entry in listed if entry["id"] == smart["id"])["itemCount"] == 2


async def test_a_profile_rule_is_evaluated_for_the_viewing_profile(pool, library, account, cleanup):
    await setProgress(pool, account["profileId"], "episode", library["episodes"][0], 2500, 2500, watched=True)
    async with watchApi(pool, account, ADMIN) as api:
        smart = (
            await api.post(
                "/watch/collections",
                json={
                    "name": "Wtst Keep Going",
                    "kind": "smart",
                    "rules": {"conditions": [{"field": "unwatchedInStartedSeries", "op": "is", "value": True}]},
                },
            )
        ).json()
        cleanup.append(smart["id"])
        items = (await api.get(f"/watch/collections/{smart['id']}/items")).json()["items"]
        assert [card["id"] for card in items if card["title"].startswith("Wtst")] == [library["show"]]
        listed = (await api.get("/watch/collections")).json()["collections"]
        assert next(entry for entry in listed if entry["id"] == smart["id"])["itemCount"] >= 1
    async with watchApi(pool, account, ADMIN, profileId=account["otherId"]) as api:
        items = (await api.get(f"/watch/collections/{smart['id']}/items")).json()["items"]
        assert [card for card in items if card["title"].startswith("Wtst")] == []
    assert await pool.fetchval("SELECT count(*) FROM collection_items WHERE collection_id = $1", smart["id"]) == 0


async def test_editing_needs_the_manage_permission_of_every_media_type_involved(pool, library, account, cleanup):
    async with watchApi(pool, account, ALL + ["movies.manage"]) as api:
        movies = await api.post(
            "/watch/collections",
            json={"name": "Wtst Movie Picks", "items": [{"mediaType": "movie", "id": library["movieNew"]}]},
        )
        assert movies.status_code == 201, movies.text
        cleanup.append(movies.json()["id"])
        withShow = await api.post(
            "/watch/collections",
            json={"name": "Wtst Mixed", "items": [{"mediaType": "show", "id": library["show"]}]},
        )
        assert withShow.status_code == 403
        genreRule = await api.post(
            "/watch/collections",
            json={
                "name": "Wtst Genre",
                "kind": "smart",
                "rules": {"conditions": [{"field": "genre", "op": "includes", "value": DRAMA}]},
            },
        )
        assert genreRule.status_code == 403
        franchise = await api.post(
            "/watch/collections",
            json={
                "name": "Wtst Franchise",
                "kind": "franchise",
                "rules": {"conditions": [{"field": "tmdbCollection", "op": "is", "value": SAGA_ID}]},
            },
        )
        assert franchise.status_code == 201, franchise.text
        cleanup.append(franchise.json()["id"])
        addShow = await api.patch(
            f"/watch/collections/{movies.json()['id']}", json={"items": [{"mediaType": "show", "id": library["show"]}]}
        )
        assert addShow.status_code == 403
    async with watchApi(pool, account, ALL) as api:
        assert (await api.delete(f"/watch/collections/{movies.json()['id']}")).status_code == 403
        assert (await api.patch(f"/watch/collections/{movies.json()['id']}", json={"name": "X"})).status_code == 403
        listed = (await api.get("/watch/collections")).json()["collections"]
        assert next(entry for entry in listed if entry["id"] == movies.json()["id"])["canEdit"] is False
    systemId = await pool.fetchval(
        "INSERT INTO collections (name, kind, is_system, system_key, rules) VALUES ('Wtst System', 'smart', TRUE, "
        "'wtst-system', $1) RETURNING id",
        {"match": "all", "conditions": [{"field": "genre", "op": "includes", "value": [HORROR]}]},
    )
    cleanup.append(systemId)
    async with watchApi(pool, account, ADMIN) as api:
        assert (await api.patch(f"/watch/collections/{systemId}", json={"name": "Mine"})).status_code == 403
        assert (await api.delete(f"/watch/collections/{systemId}")).status_code == 403


async def test_pins_belong_to_one_profile_and_need_only_view(pool, library, account, cleanup):
    collectionId = await pool.fetchval(
        "INSERT INTO collections (name, kind) VALUES ('Wtst Pin Me', 'manual') RETURNING id"
    )
    cleanup.append(collectionId)
    await pool.execute(
        "INSERT INTO collection_items (collection_id, media_type, media_id, sort_order) VALUES ($1, 'movie', $2, 1)",
        collectionId,
        library["movieNew"],
    )
    async with watchApi(pool, account, ["movies.view"]) as api:
        assert (await api.post(f"/watch/collections/{collectionId}/pin")).status_code == 204
        assert (await api.post(f"/watch/collections/{collectionId}/pin")).status_code == 204
        listed = (await api.get("/watch/collections")).json()["collections"]
        assert listed[0]["id"] == collectionId and listed[0]["pinned"] is True
        home = (await api.get("/watch/home")).json()
        assert f"collection:{collectionId}" in [row["id"] for row in home["rows"]]
    async with watchApi(pool, account, ["movies.view"], profileId=account["otherId"]) as api:
        listed = (await api.get("/watch/collections")).json()["collections"]
        assert next(entry for entry in listed if entry["id"] == collectionId)["pinned"] is False
        home = (await api.get("/watch/home")).json()
        assert f"collection:{collectionId}" not in [row["id"] for row in home["rows"]]
    async with watchApi(pool, account, ["movies.view"]) as api:
        assert (await api.delete(f"/watch/collections/{collectionId}/pin")).status_code == 204
        listed = (await api.get("/watch/collections")).json()["collections"]
        assert next(entry for entry in listed if entry["id"] == collectionId)["pinned"] is False
        assert (await api.post("/watch/collections/999999999/pin")).status_code == 404


async def test_seasonal_collections_show_only_inside_their_window(pool, library, account, cleanup):
    async with watchApi(pool, account, ADMIN) as api:
        response = await api.post(
            "/watch/collections",
            json={
                "name": "Wtst Winter",
                "kind": "seasonal",
                "seasonalStart": "12-15",
                "seasonalEnd": "01-05",
                "rules": {"conditions": [{"field": "keyword", "op": "includes", "value": "heist"}]},
            },
        )
        assert response.status_code == 201, response.text
        cleanup.append(response.json()["id"])
    rowId = f"collection:{response.json()['id']}"
    for today, inside in ((date(2026, 12, 20), True), (date(2027, 1, 5), True), (date(2026, 6, 1), False)):
        async with watchApi(pool, account, ALL, today=today) as api:
            home = (await api.get("/watch/home")).json()
            listed = (await api.get("/watch/collections")).json()["collections"]
            everything = (await api.get("/watch/collections", params={"all": "true"})).json()["collections"]
        assert (rowId in [row["id"] for row in home["rows"]]) is inside
        assert (response.json()["id"] in [entry["id"] for entry in listed]) is inside
        assert response.json()["id"] in [entry["id"] for entry in everything]


async def test_the_job_runs_when_the_library_files_changed_and_skips_when_they_did_not(pool, library, monkeypatch):
    from app.core.cache import cacheDelete
    from app.tasks import watch_collections as job

    runs = []

    async def countedUpkeep():
        runs.append(1)
        return {"created": 0}

    monkeypatch.setattr(job, "maintainWatchCollections", countedUpkeep)
    await cacheDelete(job.STATE_KEY)
    try:
        assert await job.refreshWatchCollections() == {"created": 0}
        assert (await job.refreshWatchCollections())["status"] == "skipped"
        assert len(runs) == 1

        # A movie gaining a file is a change the collections have to follow.
        await pool.execute(
            "UPDATE movies SET updated_at = NOW() + INTERVAL '1 second' WHERE id = $1", library["movieOld"]
        )
        assert await job.refreshWatchCollections() == {"created": 0}
        assert len(runs) == 2

        # An unchanged library still gets its upkeep once the daily run is due.
        monkeypatch.setattr(job, "FULL_RUN_SECONDS", 0)
        assert await job.refreshWatchCollections() == {"created": 0}
        assert len(runs) == 3
    finally:
        await cacheDelete(job.STATE_KEY)


async def test_daily_upkeep_creates_updates_and_removes_system_collections(pool, library, monkeypatch):
    from app.tasks.watch_collections import maintainWatchCollections

    monkeypatch.setattr(watchCollections, "DECADE_MIN_ITEMS", 2)
    try:
        counts = await maintainWatchCollections()
        assert counts["created"] >= 1
        system = {
            row["system_key"]: dict(row)
            for row in await pool.fetch("SELECT * FROM collections WHERE is_system AND system_key IS NOT NULL")
        }
        saga = system[f"franchise:{SAGA_ID}"]
        assert saga["name"] == "Wtst Saga" and saga["kind"] == "franchise" and saga["tmdb_collection_id"] == SAGA_ID
        sagaItems = await pool.fetch(
            "SELECT media_id FROM collection_items WHERE collection_id = $1 ORDER BY sort_order", saga["id"]
        )
        assert [row["media_id"] for row in sagaItems] == [library["movieNew"], library["movieOld"]]

        async def storedIds(key):
            rows = await pool.fetch(
                "SELECT media_type, media_id FROM collection_items WHERE collection_id = $1", system[key]["id"]
            )
            return {(row["media_type"], row["media_id"]) for row in rows}

        assert "4k-hdr" not in system
        added = await storedIds("added-this-month")
        assert ("movie", library["movieNew"]) in added and ("movie", library["movieOld"]) not in added
        assert ("movie", library["movieNew"]) in await storedIds("seasonal:christmas")
        assert system["seasonal:christmas"]["seasonal_start"] == "12-01"
        assert ("movie", library["movieHorror"]) in await storedIds("seasonal:halloween")
        nineties = await storedIds("decade:1990")
        assert {
            ("movie", library["movieNew"]),
            ("movie", library["movieOld"]),
            ("movie", library["movieThird"]),
        } <= nineties

        # One owned movie keeps the series. It goes once none of its movies has a file.
        await pool.execute("UPDATE movies SET has_file = FALSE WHERE id = $1", library["movieOld"])
        await maintainWatchCollections()
        sagaItems = await pool.fetch(
            "SELECT ci.media_id FROM collection_items ci JOIN collections c ON c.id = ci.collection_id "
            "WHERE c.system_key = $1",
            f"franchise:{SAGA_ID}",
        )
        assert library["movieNew"] in [row["media_id"] for row in sagaItems]
        await pool.execute("UPDATE movies SET has_file = FALSE WHERE id = $1", library["movieNew"])
        again = await maintainWatchCollections()
        assert again["removed"] >= 1
        assert (
            await pool.fetchval("SELECT count(*) FROM collections WHERE system_key = $1", f"franchise:{SAGA_ID}") == 0
        )
    finally:
        await pool.execute(
            "UPDATE movies SET has_file = TRUE WHERE id = ANY($1::int[])", [library["movieOld"], library["movieNew"]]
        )
        await pool.execute("DELETE FROM collections WHERE is_system")


async def test_a_run_while_another_holds_the_upkeep_lock_skips_and_leaves_no_lock(pool, library):
    from datetime import datetime as clock

    async with pool.acquire() as holder, pool.acquire() as runner:
        async with holder.transaction():
            await holder.execute("SELECT pg_advisory_xact_lock(hashtext('watch-collections'))")
            skipped = await watchCollections.maintainSystemCollections(runner, clock.now())
        assert skipped == {"created": 0, "updated": 0, "removed": 0, "skipped": 0, "refreshed": 0}
        try:
            ran = await watchCollections.maintainSystemCollections(runner, clock.now())
            assert ran["refreshed"] >= 1
            # The lock ends with the run's transaction, so another connection takes it at once.
            assert await holder.fetchval("SELECT pg_try_advisory_xact_lock(hashtext('watch-collections'))")
        finally:
            await pool.execute("DELETE FROM collections WHERE is_system")


# Rule fields against the database


async def matches(pool, ruleSet, profileId=None, types=rules.DETAIL_TYPES):
    """The Wtst items a rule set matches, as (mediaType, title)."""
    async with pool.acquire() as conn:
        context = await watchCards.ruleContextFor(conn, datetime.now(timezone.utc).replace(tzinfo=None), profileId)
        validated = rules.validateRules(ruleSet)

        def condition(mediaType, alias, params):
            return rules.compileRules(validated, mediaType, alias, params, context)

        union, params = await watchCards.itemsUnion(conn, None, types, condition, requireMedia=False)
        if union is None:
            return set()
        rows = await conn.fetch(f"SELECT media_type, title FROM ({union}) items WHERE title LIKE 'Wtst%'", *params)
    return {(row["media_type"], row["title"]) for row in rows}


def rule(field, op, value, match="all"):
    return {"match": match, "conditions": [{"field": field, "op": op, "value": value}]}


async def test_every_rule_field_matches_the_right_rows(pool, library, account):
    await setProgress(pool, account["profileId"], "episode", library["episodes"][0], 2500, 2500, watched=True)
    actionTitles = {
        ("movie", "Wtst Alpha Action"),
        ("movie", "Wtst Beta Action"),
        ("movie", "Wtst Gamma Wanted"),
        ("movie", "Wtst Epsilon Action"),
        ("anime", "Wtst Anime"),
    }
    assert await matches(pool, rule("genre", "includes", ACTION.upper())) == actionTitles
    assert ("movie", "Wtst Alpha Action") not in await matches(pool, rule("genre", "excludes", ACTION))
    assert await matches(pool, rule("keyword", "includes", ["Heist"])) == {("movie", "Wtst Alpha Action")}
    assert await matches(pool, rule("studio", "includes", "wtst animation")) == {("anime", "Wtst Anime")}
    assert await matches(pool, rule("director", "includes", "Wtst Director")) == {("movie", "Wtst Alpha Action")}
    nineties = await matches(pool, rule("decade", "is", 1990))
    assert {
        ("movie", "Wtst Alpha Action"),
        ("movie", "Wtst Beta Action"),
        ("movie", "Wtst Epsilon Action"),
    } <= nineties
    assert ("movie", "Wtst Delta Horror") not in nineties
    assert await matches(pool, rule("year", "is", 2015)) >= {("anime", "Wtst Anime")}
    assert ("album", "Wtst Album Clean") in await matches(pool, rule("year", "gte", 2020))
    assert ("show", "Wtst Show One") in await matches(pool, rule("year", "lte", 2010))
    between = await matches(pool, rule("year", "between", [1994, 1999]))
    assert {("movie", "Wtst Alpha Action"), ("movie", "Wtst Beta Action")} <= between
    assert ("movie", "Wtst Epsilon Action") not in between
    assert ("movie", "Wtst Epsilon Action") in await matches(pool, rule("year", "isNot", 1995))
    assert await matches(pool, rule("resolution", "is", "2160p")) == {("movie", "Wtst Alpha Action")}
    atLeast = await matches(pool, rule("resolution", "gte", "1080p"))
    assert {("movie", "Wtst Beta Action"), ("show", "Wtst Show One"), ("anime", "Wtst Anime")} <= atLeast
    assert ("movie", "Wtst Delta Horror") not in atLeast
    assert ("movie", "Wtst Delta Horror") in await matches(pool, rule("resolution", "lte", "720p"))
    assert await matches(pool, rule("hdr", "is", True)) == {("movie", "Wtst Alpha Action")}
    assert ("movie", "Wtst Beta Action") in await matches(pool, rule("hdr", "is", False))
    recent = await matches(pool, rule("addedWithinDays", "within", 10))
    assert {("movie", "Wtst Alpha Action"), ("show", "Wtst Show One"), ("album", "Wtst Album Clean")} <= recent
    assert ("movie", "Wtst Beta Action") not in recent
    assert {kind for kind, _title in await matches(pool, rule("mediaType", "is", "album"))} == {"album"}
    assert "album" not in {kind for kind, _title in await matches(pool, rule("mediaType", "isNot", "album"))}
    young = await matches(pool, rule("certificationMaxAge", "lte", 12))
    assert {("movie", "Wtst Alpha Action"), ("show", "Wtst Show One"), ("album", "Wtst Album Clean")} <= young
    assert not young & {("movie", "Wtst Beta Action"), ("show", "Wtst Show Mature"), ("album", "Wtst Album Explicit")}
    started = await matches(pool, rule("unwatchedInStartedSeries", "is", True), profileId=account["profileId"])
    assert started == {("show", "Wtst Show One")}
    assert await matches(pool, rule("unwatchedInStartedSeries", "is", True), profileId=account["otherId"]) == set()
    assert await matches(pool, rule("tmdbCollection", "is", SAGA_ID)) == {
        ("movie", "Wtst Alpha Action"),
        ("movie", "Wtst Beta Action"),
    }
    either = await matches(
        pool,
        {
            "match": "any",
            "conditions": [
                {"field": "tmdbCollection", "op": "is", "value": SAGA_ID},
                {"field": "studio", "op": "includes", "value": "Wtst Animation"},
            ],
        },
    )
    assert either == {("movie", "Wtst Alpha Action"), ("movie", "Wtst Beta Action"), ("anime", "Wtst Anime")}
