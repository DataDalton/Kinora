"""GET /media-profiles/options serves the profile editor's option lists from the release vocabulary."""

from app.services import release_vocab


async def test_options_need_a_signed_in_user(anonymousClient):
    response = await anonymousClient.get("/media-profiles/options")
    assert response.status_code == 401


async def test_options_match_the_vocabulary(apiClient):
    response = await apiClient.get("/media-profiles/options")
    assert response.status_code == 200
    body = response.json()
    assert "VP9" in body["codecs"]
    assert "EAC3" in body["audio_codecs"]
    assert "Mono" in body["audio_channels"]


async def test_options_carry_the_profile_defaults_and_choices(apiClient):
    from app.services import media_profile, music_quality, naming_tokens

    body = (await apiClient.get("/media-profiles/options")).json()
    assert body["profile_defaults"] == media_profile.PROFILE_DEFAULTS
    assert body["profile_defaults"]["repack_policy"] == "download"
    assert body["profile_defaults"]["safety_template"] == "trusted"
    assert body["fallback_safety_template"] == "open"
    assert [c["value"] for c in body["profile_choices"]["season_pack_preference"]] == ["prefer", "only", "avoid"]
    assert body["music_quality"] == music_quality.tierOptions()
    assert body["naming_tokens"] == naming_tokens.tokenOptions()


async def test_parse_title_reads_a_pasted_release_name(apiClient):
    response = await apiClient.get("/media-profiles/parse-title", params={"title": "Film.2021.UHD.BluRay.x265-GRP"})
    assert response.status_code == 200
    body = response.json()
    assert body["quality"] == "2160p"
    assert body["source"] == "BLURAY"
    unknown = (await apiClient.get("/media-profiles/parse-title", params={"title": "Some Upload"})).json()
    assert unknown["quality"] is None


async def test_profiles_store_and_validate_the_repack_policy(apiClient):
    created = await apiClient.post("/media-profiles/", json={"name": "Repack policy profile"})
    assert created.status_code == 201, created.text
    profile = created.json()
    try:
        assert profile["repack_policy"] == "download"
        updated = await apiClient.put(f"/media-profiles/{profile['id']}", json={"repack_policy": "ignore"})
        assert updated.status_code == 200, updated.text
        assert updated.json()["repack_policy"] == "ignore"
        refused = await apiClient.put(f"/media-profiles/{profile['id']}", json={"repack_policy": "sometimes"})
        assert refused.status_code == 422
    finally:
        await apiClient.delete(f"/media-profiles/{profile['id']}")


async def test_options_carry_naming_defaults_and_presets(apiClient):
    from app.services import naming_tokens

    body = (await apiClient.get("/media-profiles/options")).json()
    assert body["naming_defaults"] == naming_tokens.NAMING_DEFAULTS
    assert body["naming_presets"]["show"][0]["folder"].endswith("/Season {Season:00}")


async def test_a_profile_created_without_naming_stores_the_defaults(apiClient):
    from app.services import naming_tokens

    created = await apiClient.post("/media-profiles/", json={"name": "Naming defaults profile"})
    assert created.status_code == 201, created.text
    profile = created.json()
    try:
        for column in ("show_folder_format", "anime_folder_format", "movie_naming_format"):
            assert profile[column] == naming_tokens.NAMING_DEFAULTS[column]
    finally:
        await apiClient.delete(f"/media-profiles/{profile['id']}")
