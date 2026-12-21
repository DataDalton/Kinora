"""Transcoding endpoints take camelCase requests, store jsonb as objects, and create jobs through one service function."""

import types

import pytest

from app.services import transcoding
from tests.integration.apiSupport import runTask


@pytest.fixture
def queued(monkeypatch):
    """Records encodes queued instead of sending them to a worker."""
    from app.tasks import transcoding as transcodingTasks

    calls = []

    def delay(jobId):
        calls.append(jobId)
        return types.SimpleNamespace(id=f"task-{jobId}")

    monkeypatch.setattr(transcodingTasks.transcode_media_task, "delay", delay)
    return calls


@pytest.fixture
async def cleanup(pool):
    yield
    await pool.execute("DELETE FROM transcoding_jobs")
    await pool.execute("DELETE FROM transcoding_rules")
    await pool.execute("DELETE FROM transcoding_profiles")


async def createProfile(apiClient, **fields):
    response = await apiClient.post("/transcoding/profiles", json={"name": "Test profile", **fields})
    assert response.status_code == 201, response.text
    return response.json()


async def test_options_carry_the_option_table(apiClient):
    response = await apiClient.get("/transcoding/options")
    assert response.status_code == 200
    assert response.json() == transcoding.transcodingOptions()


async def test_a_rule_created_with_the_page_keys_is_stored(apiClient, pool, cleanup):
    profile = await createProfile(apiClient)
    response = await apiClient.post(
        "/transcoding/rules",
        json={
            "name": "Large files",
            "enabled": True,
            "priority": 2,
            "triggerType": "on_import",
            "profileId": profile["id"],
            "outputAction": "new_file",
            "mediaTypes": ["movie", "show"],
            "conditions": {"file_size_gt": 1000},
            "useMediaProfileNaming": True,
        },
    )
    assert response.status_code == 201, response.text
    rule = response.json()
    assert rule["triggerType"] == "on_import"
    assert rule["conditions"] == {"file_size_gt": 1000}
    assert await pool.fetchval("SELECT jsonb_typeof(conditions) FROM transcoding_rules WHERE id = $1", rule["id"]) == (
        "object"
    )

    updated = await apiClient.put(f"/transcoding/rules/{rule['id']}", json={"triggerType": "scheduled"})
    assert updated.status_code == 200
    assert updated.json()["triggerType"] == "scheduled"


async def test_profile_ranges_are_enforced_on_create_and_update(apiClient, cleanup):
    refused = await apiClient.post(
        "/transcoding/profiles", json={"name": "Bad", "videoQualityMode": "crf", "videoQualityValue": 80}
    )
    assert refused.status_code == 422
    profile = await createProfile(apiClient, videoQualityMode="bitrate", videoQualityValue=4000)
    # Switching to CRF while keeping a bitrate sized value would be out of range.
    switched = await apiClient.put(f"/transcoding/profiles/{profile['id']}", json={"videoQualityMode": "crf"})
    assert switched.status_code == 422
    fine = await apiClient.put(
        f"/transcoding/profiles/{profile['id']}", json={"videoQualityMode": "crf", "videoQualityValue": 20}
    )
    assert fine.status_code == 200
    assert fine.json()["videoQualityValue"] == 20


async def test_custom_ffmpeg_args_are_stored_as_an_object(apiClient, pool, cleanup):
    profile = await createProfile(apiClient, customFfmpegArgs={"-threads": 2})
    assert profile["customFfmpegArgs"] == {"-threads": 2}
    kind = await pool.fetchval(
        "SELECT jsonb_typeof(custom_ffmpeg_args) FROM transcoding_profiles WHERE id = $1", profile["id"]
    )
    assert kind == "object"


async def test_a_string_row_written_earlier_reads_as_an_object(apiClient, pool, cleanup):
    profile = await createProfile(apiClient)
    await pool.execute(
        "UPDATE transcoding_profiles SET custom_ffmpeg_args = to_jsonb($1::text) WHERE id = $2",
        '{"-threads": 4}',
        profile["id"],
    )
    response = await apiClient.get(f"/transcoding/profiles/{profile['id']}")
    assert response.status_code == 200
    assert response.json()["customFfmpegArgs"] == {"-threads": 4}


async def test_a_manual_job_is_created_once_per_file(apiClient, adminUser, pool, queued, cleanup, tmp_path):
    source = tmp_path / "Movie.mp4"
    source.write_bytes(b"video")
    profile = await createProfile(apiClient, container="mkv", hardwareAccelType="nvidia", hardwareAccelDevice=0)

    response = await apiClient.post("/transcoding/jobs", json={"inputPath": str(source), "profileId": profile["id"]})
    assert response.status_code == 201, response.text
    job = response.json()
    assert job["userId"] == adminUser.id
    assert job["status"] == "queued"
    assert job["outputPath"].endswith("Movie_transcoded.mkv")
    assert job["hardwareAccelType"] == "nvidia"
    assert job["profileSnapshot"]["container"] == "mkv"
    assert queued == [job["id"]]
    kind = await pool.fetchval("SELECT jsonb_typeof(profile_snapshot) FROM transcoding_jobs WHERE id = $1", job["id"])
    assert kind == "object"

    again = await apiClient.post("/transcoding/jobs", json={"inputPath": str(source), "profileId": profile["id"]})
    assert again.status_code == 409

    listed = await apiClient.get("/transcoding/jobs")
    assert [j["id"] for j in listed.json()] == [job["id"]]
    assert (await apiClient.get(f"/transcoding/jobs/{job['id']}")).status_code == 200
    assert (await apiClient.delete(f"/transcoding/jobs/{job['id']}")).status_code == 200


async def test_a_rule_job_belongs_to_no_user_and_shows_in_the_list(
    apiClient, pool, queued, cleanup, tmp_path, monkeypatch
):
    from app.tasks import transcoding as transcodingTasks

    source = tmp_path / "Show.mkv"
    source.write_bytes(b"video")
    profile = await createProfile(apiClient, hardwareAccelType="intel", hardwareAccelDevice=0)
    await apiClient.post(
        "/transcoding/rules",
        json={"name": "All", "triggerType": "on_download", "profileId": profile["id"], "mediaTypes": ["movie"]},
    )

    async def mediaInfo(path):
        return {"format": {}, "streams": [{"codec_type": "video", "codec_name": "h264", "height": 1080}]}

    monkeypatch.setattr(transcodingTasks.ffmpeg_service, "get_media_info", mediaInfo)
    runTask(transcodingTasks.check_and_apply_transcoding_rules, 1, "movie", str(source), "on_download")

    row = await pool.fetchrow("SELECT * FROM transcoding_jobs WHERE input_path = $1", str(source))
    assert row is not None
    assert row["user_id"] is None
    assert row["hardware_accel_type"] == "intel"
    listed = await apiClient.get("/transcoding/jobs")
    assert row["id"] in [j["id"] for j in listed.json()]

    # A second check for the same file finds the job and adds none.
    runTask(transcodingTasks.check_and_apply_transcoding_rules, 1, "movie", str(source), "on_download")
    assert await pool.fetchval("SELECT count(*) FROM transcoding_jobs WHERE input_path = $1", str(source)) == 1


async def test_jobs_are_read_a_page_at_a_time(apiClient, adminUser, pool, cleanup):
    created = [
        await pool.fetchval(
            "INSERT INTO transcoding_jobs (user_id, input_path, output_action, use_media_profile_naming, "
            "profile_snapshot, status, created_at) "
            "VALUES ($1, $2, 'keep_both', FALSE, '{}'::jsonb, 'completed', '2026-01-01') RETURNING id",
            adminUser.id,
            f"/media/page/{index}.mkv",
        )
        for index in range(5)
    ]
    newestFirst = created[::-1]

    seen = []
    for offset in (0, 2, 4):
        page = (await apiClient.get("/transcoding/jobs/page", params={"limit": 2, "offset": offset})).json()
        assert page["total"] == 5
        seen += [entry["id"] for entry in page["items"]]
    assert seen == newestFirst
    whole = (await apiClient.get("/transcoding/jobs")).json()
    assert [entry["id"] for entry in whole] == newestFirst
    past = (await apiClient.get("/transcoding/jobs/page", params={"offset": 50})).json()
    assert past == {"items": [], "total": 5}
    assert (await apiClient.get("/transcoding/jobs/page", params={"limit": 0})).status_code == 422
