"""Profiles keep the player's skip settings and the still watching count, which default to off, off and
three, are set on creation and through PATCH, and refuse being cleared or out of range."""

import pytest

from tests.integration.api.test_profiles import account, clientAs  # noqa: F401


@pytest.fixture(autouse=True)
async def requirePlayerColumns(pool):
    """The columns come with the playback_quality_prefs migration. Before it lands these tests skip."""
    count = await pool.fetchval(
        "SELECT count(*) FROM information_schema.columns WHERE table_name = 'viewer_profiles' "
        "AND column_name IN ('auto_skip_intro', 'auto_skip_credits', 'still_watching_after')"
    )
    if count < 3:
        pytest.skip("viewer_profiles has no player setting columns yet")


async def test_skip_settings_default_off_and_round_trip(pool, account):  # noqa: F811
    async with clientAs(account) as client:
        listed = (await client.get("/profiles")).json()
        assert listed[0]["autoSkipIntro"] is False
        assert listed[0]["autoSkipCredits"] is False
        assert listed[0]["stillWatchingAfter"] == 3

        created = await client.post(
            "/profiles",
            json={"name": "Skipper", "autoSkipIntro": True, "stillWatchingAfter": 0},
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["autoSkipIntro"] is True
        assert body["autoSkipCredits"] is False
        assert body["stillWatchingAfter"] == 0

        changed = await client.patch(
            f"/profiles/{body['id']}",
            json={"autoSkipCredits": True, "stillWatchingAfter": 5, "autoplayNext": False},
        )
        assert changed.status_code == 200, changed.text
        assert changed.json()["autoSkipIntro"] is True
        assert changed.json()["autoSkipCredits"] is True
        assert changed.json()["stillWatchingAfter"] == 5
        assert changed.json()["autoplayNext"] is False

        row = await pool.fetchrow(
            "SELECT auto_skip_intro, auto_skip_credits, still_watching_after FROM viewer_profiles WHERE id = $1",
            body["id"],
        )
        assert dict(row) == {"auto_skip_intro": True, "auto_skip_credits": True, "still_watching_after": 5}

        active = (await client.get("/profiles/active")).json()
        assert "stillWatchingAfter" in active and "autoSkipIntro" in active


async def test_skip_settings_refuse_null_and_out_of_range(pool, account):  # noqa: F811
    async with clientAs(account) as client:
        profileId = account["profileId"]
        assert (await client.patch(f"/profiles/{profileId}", json={"autoSkipIntro": None})).status_code == 422
        assert (await client.patch(f"/profiles/{profileId}", json={"stillWatchingAfter": None})).status_code == 422
        assert (await client.patch(f"/profiles/{profileId}", json={"stillWatchingAfter": -1})).status_code == 422
        assert (await client.patch(f"/profiles/{profileId}", json={"stillWatchingAfter": 21})).status_code == 422
        unchanged = await pool.fetchrow(
            "SELECT auto_skip_intro, still_watching_after FROM viewer_profiles WHERE id = $1", profileId
        )
        assert dict(unchanged) == {"auto_skip_intro": False, "still_watching_after": 3}
