"""The collection editor's helpers. A rule preview lists what unsaved rules match for the viewer, refuses rules
that cannot be used, and follows the profile filter, and rule value suggestions list stored keywords, studios and
directors of the libraries the viewer sees."""

from tests.integration.api.watchSupport import ACTION, PLAY_ALL, VIEW_ALL, account, library, watchApi

ALL = VIEW_ALL + PLAY_ALL

__all__ = ["account", "library"]


def ours(cards):
    return sorted(card["title"] for card in cards if card["title"].startswith("Wtst"))


async def test_preview_lists_what_the_rules_match(pool, library, account):
    rules = {"match": "all", "conditions": [{"field": "keyword", "op": "includes", "value": ["christmas"]}]}
    async with watchApi(pool, account, ALL) as api:
        response = await api.post("/watch/collections/preview", json={"rules": rules, "sort": "title"})
    assert response.status_code == 200, response.text
    preview = response.json()
    assert ours(preview["items"]) == ["Wtst Alpha Action"]
    assert preview["count"] >= 1 and preview["more"] is False


async def test_preview_matches_any_condition_and_sorts(pool, library, account):
    rules = {
        "match": "any",
        "conditions": [
            {"field": "keyword", "op": "includes", "value": ["halloween"]},
            {"field": "genre", "op": "includes", "value": [ACTION]},
        ],
    }
    async with watchApi(pool, account, ALL) as api:
        preview = (await api.post("/watch/collections/preview", json={"rules": rules, "sort": "title"})).json()
    titles = [card["title"] for card in preview["items"] if card["title"].startswith("Wtst")]
    assert "Wtst Delta Horror" in titles and "Wtst Alpha Action" in titles
    assert titles == sorted(titles, key=str.lower)


async def test_preview_follows_the_kids_profile_filter(pool, library, account):
    rules = {"match": "any", "conditions": [{"field": "keyword", "op": "includes", "value": ["halloween", "heist"]}]}
    async with watchApi(pool, account, ALL, profileId=account["kidsId"]) as api:
        preview = (await api.post("/watch/collections/preview", json={"rules": rules})).json()
    assert ours(preview["items"]) == ["Wtst Alpha Action"]


async def test_preview_refuses_rules_that_cannot_be_used(pool, library, account):
    async with watchApi(pool, account, ALL) as api:
        empty = await api.post("/watch/collections/preview", json={"rules": {"match": "all", "conditions": []}})
        wrongOp = await api.post(
            "/watch/collections/preview",
            json={"rules": {"conditions": [{"field": "genre", "op": "gte", "value": ["x"]}]}},
        )
    assert empty.status_code == 422 and "condition" in empty.json()["detail"]
    assert wrongOp.status_code == 422


async def test_suggestions_list_stored_names(pool, library, account):
    async with watchApi(pool, account, ALL) as api:
        keywords = (await api.get("/watch/collections/suggestions", params={"field": "keyword"})).json()["values"]
        studios = (await api.get("/watch/collections/suggestions", params={"field": "studio"})).json()["values"]
        directors = (await api.get("/watch/collections/suggestions", params={"field": "director"})).json()["values"]
        unknown = await api.get("/watch/collections/suggestions", params={"field": "genre"})
    names = {entry["name"] for entry in keywords}
    assert {"christmas", "heist", "halloween"} <= names
    assert all(entry["count"] >= 1 for entry in keywords)
    assert {"Wtst Studio", "Wtst Animation"} <= {entry["name"] for entry in studios}
    assert "Wtst Director" in {entry["name"] for entry in directors}
    assert unknown.status_code == 422


async def test_suggestions_follow_view_permissions_and_the_profile_filter(pool, library, account):
    async with watchApi(pool, account, ["shows.view", "anime.view"]) as api:
        showsOnly = (await api.get("/watch/collections/suggestions", params={"field": "studio"})).json()["values"]
    async with watchApi(pool, account, ALL, profileId=account["kidsId"]) as api:
        kids = (await api.get("/watch/collections/suggestions", params={"field": "keyword"})).json()["values"]
    assert "Wtst Studio" not in {entry["name"] for entry in showsOnly}
    assert "Wtst Animation" in {entry["name"] for entry in showsOnly}
    kidNames = {entry["name"] for entry in kids}
    assert "heist" in kidNames and "halloween" not in kidNames
