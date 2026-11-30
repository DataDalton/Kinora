"""Covers the media profile endpoints, with create, read, update, delete, the naming preview and request validation."""

import pytest

from app.services import file_types, naming_tokens
from tests.integration.apiSupport import insertMovie


@pytest.fixture
async def profileIds(pool):
    """Ids of the profiles a test creates, deleted after it."""
    created = []
    yield created
    if created:
        await pool.execute("DELETE FROM media_profiles WHERE id = ANY($1)", created)


async def createProfile(apiClient, profileIds, **fields):
    response = await apiClient.post("/media-profiles/", json={"name": "Test profile", **fields})
    assert response.status_code == 201, response.text
    body = response.json()
    profileIds.append(body["id"])
    return body


async def test_create_fills_the_defaults_a_new_profile_starts_with(apiClient, profileIds):
    body = await createProfile(apiClient, profileIds)
    assert body["movie_resolutions"] == ["1080p", "720p"]
    assert body["movie_indexers"] == ["1337x", "YTS", "ext.to"]
    assert body["anime_indexers"] == ["Nyaa", "ext.to"]
    assert body["safety_template"] == "trusted"
    assert body["validation_mode"] == "allowlist"
    assert body["movie_allowed_extensions"] == list(file_types.DEFAULT_ALLOWED["movie"])
    assert body["music_allowed_extensions"] == list(file_types.DEFAULT_ALLOWED["music"])
    assert body["forbidden_extensions"] == list(file_types.EXECUTABLE_EXTENSIONS)
    assert body["never_import_extensions"] is None


async def test_create_then_read_back_by_id_and_in_the_list(apiClient, profileIds):
    body = await createProfile(apiClient, profileIds, name="Readable", movie_codecs=["x265", "x264"])
    single = await apiClient.get(f"/media-profiles/{body['id']}")
    assert single.status_code == 200
    assert single.json()["movie_codecs"] == ["x265", "x264"]
    listing = await apiClient.get("/media-profiles/")
    assert listing.status_code == 200
    assert "Readable" in [profile["name"] for profile in listing.json()]


async def test_a_duplicate_name_is_refused(apiClient, profileIds):
    await createProfile(apiClient, profileIds, name="Twice")
    response = await apiClient.post("/media-profiles/", json={"name": "Twice"})
    assert response.status_code == 400
    assert "already exists" in response.json()["detail"]


async def test_an_unknown_safety_template_is_refused(apiClient, profileIds):
    response = await apiClient.post("/media-profiles/", json={"name": "Bad template", "safety_template": "lax"})
    assert response.status_code == 422
    assert "safety_template" in response.json()["detail"][0]["loc"]


@pytest.mark.parametrize(
    "field, value",
    [
        ("languages", ["en", "zz"]),
        ("subtitle_languages", ["notacode"]),
        ("anime_audio_language", "qq"),
        ("release_group_mode", "sometimes"),
        ("regex_mode", "maybe"),
        ("anime_audio_preference", "dub_only"),
        ("search_sort_preference", "loudest"),
        ("season_pack_preference", "sometimes"),
        ("upgrade_replace_policy", "shred_old"),
        ("validation_mode", "vibes"),
        ("validation_failure_action", "explode"),
    ],
)
async def test_invalid_field_values_are_refused_before_anything_is_stored(apiClient, pool, field, value):
    response = await apiClient.post("/media-profiles/", json={"name": f"Invalid {field}", field: value})
    assert response.status_code == 422
    assert await pool.fetchval("SELECT count(*) FROM media_profiles WHERE name = $1", f"Invalid {field}") == 0


async def test_update_changes_only_the_fields_sent(apiClient, profileIds):
    body = await createProfile(apiClient, profileIds, name="Partial", movie_codecs=["HEVC"], min_seeds=4)
    response = await apiClient.put(f"/media-profiles/{body['id']}", json={"min_seeds": 9})
    assert response.status_code == 200
    updated = response.json()
    assert updated["min_seeds"] == 9
    assert updated["movie_codecs"] == ["HEVC"]
    assert updated["name"] == "Partial"


async def test_update_stores_an_explicit_null_for_inherited_seeding_limits(apiClient, profileIds):
    body = await createProfile(apiClient, profileIds, name="Seeding", seed_ratio_limit=2.0)
    assert body["seed_ratio_limit"] == 2.0
    response = await apiClient.put(f"/media-profiles/{body['id']}", json={"seed_ratio_limit": None})
    assert response.status_code == 200
    assert response.json()["seed_ratio_limit"] is None


async def test_update_and_read_of_a_missing_profile_answer_not_found(apiClient):
    assert (await apiClient.get("/media-profiles/999999")).status_code == 404
    assert (await apiClient.put("/media-profiles/999999", json={"min_seeds": 2})).status_code == 404


async def test_update_refuses_an_unknown_safety_template(apiClient, profileIds):
    body = await createProfile(apiClient, profileIds, name="Template update")
    response = await apiClient.put(f"/media-profiles/{body['id']}", json={"safety_template": "anything"})
    assert response.status_code == 422


async def test_delete_removes_an_unused_profile(apiClient, profileIds, pool):
    body = await createProfile(apiClient, profileIds, name="Disposable")
    response = await apiClient.delete(f"/media-profiles/{body['id']}")
    assert response.status_code == 200
    assert await pool.fetchval("SELECT count(*) FROM media_profiles WHERE id = $1", body["id"]) == 0


async def test_delete_refuses_a_profile_a_movie_uses(apiClient, profileIds, pool):
    body = await createProfile(apiClient, profileIds, name="In use")
    movieId = await insertMovie(pool, "Profile user", 987654321, body["id"])
    try:
        response = await apiClient.delete(f"/media-profiles/{body['id']}")
        assert response.status_code == 400
        assert "1 media item" in response.json()["detail"]
    finally:
        await pool.execute("DELETE FROM movies WHERE id = $1", movieId)


async def test_naming_preview_renders_the_sample_item(apiClient):
    folderFormat = naming_tokens.NAMING_DEFAULTS["movie_folder_format"]
    fileFormat = naming_tokens.NAMING_DEFAULTS["movie_naming_format"]
    response = await apiClient.post(
        "/media-profiles/naming-preview",
        json={"media_type": "movie", "folder_format": folderFormat, "naming_format": fileFormat},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["file"].endswith(".mkv")
    assert body["folder"]
    assert body["unknown_tokens"] == []


async def test_naming_preview_lists_unknown_tokens_and_uses_flac_for_music(apiClient):
    response = await apiClient.post(
        "/media-profiles/naming-preview",
        json={
            "media_type": "music",
            "naming_format": "{track:00} - {title} {Not A Token}",
            "folder_format": "{Also Unknown}",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["file"].endswith(".flac")
    assert body["unknown_tokens"] == ["Also Unknown", "Not A Token"]
