"""One home each for qBittorrent states, release title matching, the scheduled job registry, download
statuses, notification click targets and toasts, tag colors, request statuses, media profile defaults
in the migration models, the {Air Date} naming token and stored 2FA backup codes."""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import rename_plan
from app.services.download_clients.base import TorrentState
from app.services.download_clients import qbittorrent

APP_DIR = Path(__file__).resolve().parents[2] / "app"


# qBittorrent states


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("forcedUP", TorrentState.SEEDING),
        ("forcedDL", TorrentState.DOWNLOADING),
        ("metaDL", TorrentState.DOWNLOADING),
        ("forcedMetaDL", TorrentState.DOWNLOADING),
        ("moving", TorrentState.CHECKING),
        ("allocating", TorrentState.CHECKING),
        ("checkingResumeData", TorrentState.CHECKING),
        ("queuedForChecking", TorrentState.CHECKING),
        ("queuedDL", TorrentState.QUEUED),
        ("stoppedUP", TorrentState.PAUSED),
        ("missingFiles", TorrentState.ERROR),
        ("unknown", TorrentState.QUEUED),
        ("", TorrentState.QUEUED),
    ],
)
def test_every_qbittorrent_state_maps_through_one_table(raw, expected):
    assert qbittorrent.stateFromRaw(raw) == expected


def test_a_force_seeding_torrent_parses_as_seeding():
    client = qbittorrent.QBittorrentClient.__new__(qbittorrent.QBittorrentClient)
    info = client._parse_torrent({"hash": "a" * 40, "name": "t", "state": "forcedUP", "progress": 1.0})
    assert info.state == TorrentState.SEEDING
    assert info.raw_state == "forcedUP"


def test_seed_help_reads_its_state_sets_from_the_client_table():
    from app.services.mesh import seedhelp

    assert seedhelp.CHECKING_STATES == qbittorrent.rawStatesFor(TorrentState.CHECKING)
    assert seedhelp.STOPPED_STATES == qbittorrent.rawStatesFor(TorrentState.PAUSED)
    assert seedhelp.BROKEN_STATES == qbittorrent.rawStatesFor(TorrentState.ERROR)
    assert "moving" in seedhelp.CHECKING_STATES


def _torrent(raw, progress, speed=0):
    return SimpleNamespace(raw_state=raw, state=qbittorrent.stateFromRaw(raw), progress=progress, download_speed=speed)


def test_seed_help_counts_an_incomplete_queued_download_as_writing():
    from app.services.mesh import seedhelp

    assert seedhelp._isWriting(_torrent("queuedDL", 0.4)) is True
    assert seedhelp._isWriting(_torrent("queuedUP", 1.0)) is False
    assert seedhelp._isWriting(_torrent("forcedDL", 0.4)) is True
    assert seedhelp._isWriting(_torrent("forcedUP", 1.0)) is False
    assert seedhelp._isWriting(_torrent("moving", 0.4, speed=100)) is False


# Release title matching


class _Profile:
    def get_indexers_for_type(self, mediaType):
        return []


def _release(title):
    return SimpleNamespace(title=title, indexer="YTS", raw_data={})


@pytest.mark.parametrize(
    "title, releaseTitle",
    [
        ("Marvel's The Avengers", "Marvels.The.Avengers.2012.1080p.BluRay.x264"),
        ("Fast & Furious", "Fast.and.Furious.2009.1080p.BluRay.x264"),
        ("10,000 BC", "10000.BC.2008.1080p.BluRay.x264"),
    ],
)
def test_the_feed_matches_titles_the_way_search_does(title, releaseTitle):
    from app.services import release_matching
    from app.tasks import rss_monitor

    year = int(re.search(r"(19|20)\d{2}", releaseTitle).group(0))
    movie = {"title": title, "original_title": None, "release_date": SimpleNamespace(year=year)}
    assert release_matching.titleMatches(releaseTitle, title)
    assert rss_monitor._movieMatches(_release(releaseTitle), movie, _Profile())


def test_the_feed_has_no_title_matcher_of_its_own():
    from app.services import release_matching
    from app.tasks import rss_monitor

    assert not hasattr(rss_monitor, "_title_matches")
    assert rss_monitor.titleMatches is release_matching.titleMatches


# Scheduled jobs


def test_every_job_has_exactly_one_schedule_kind():
    from app.tasks import jobs

    for job in jobs.JOBS:
        kinds = [job.defaultMinutes is not None, job.dailyAtHour is not None, job.beatSeconds is not None]
        assert kinds.count(True) == 1, job.key


def test_beat_runs_the_dispatcher_and_every_beat_job_from_the_registry():
    from app.tasks import jobs
    from app.tasks.celery_app import celery_app

    schedule = celery_app.conf.beat_schedule
    assert schedule["dispatcher"] == {"task": jobs.DISPATCHER_TASK, "schedule": float(jobs.DISPATCHER_TICK_SECONDS)}
    beatJobs = {job.key: job for job in jobs.JOBS if not job.dispatched}
    assert set(schedule) == set(beatJobs) | {"dispatcher"}
    for key, job in beatJobs.items():
        assert schedule[key] == {"task": job.task, "schedule": job.beatSeconds}


def test_the_registry_lists_the_transcoding_scan_and_the_mesh_jobs():
    from app.tasks import jobs

    assert {"transcoding_scan", "mesh_malware_checks", "mesh_peers", "mesh_partitions"} <= set(jobs.JOBS_BY_KEY)


def test_every_task_that_records_a_run_uses_a_registered_key():
    from app.tasks import jobs

    for path in (APP_DIR / "tasks").glob("*.py"):
        source = path.read_text(encoding="utf-8")
        assert "task:last_run" not in source or path.name == "jobs.py", path.name
        for key in re.findall(r'taskName = "([a-z_]+)"', source) + re.findall(r'recordTaskRun\("([a-z_]+)"', source):
            assert key in jobs.JOBS_BY_KEY, (path.name, key)


def test_interval_parsing_clamps_the_rss_interval_to_what_the_mesh_accepts():
    from app.services.mesh.records import MAX_RSS_MINUTES
    from app.tasks import jobs

    rss = jobs.JOBS_BY_KEY["rss_monitor"]
    upgrade = jobs.JOBS_BY_KEY["upgrade_search"]
    assert jobs.parseMinutes(rss, str(MAX_RSS_MINUTES * 3)) == MAX_RSS_MINUTES
    assert jobs.parseMinutes(upgrade, str(MAX_RSS_MINUTES * 3)) == MAX_RSS_MINUTES * 3
    assert jobs.parseMinutes(rss, "not a number") == rss.defaultMinutes
    assert jobs.parseMinutes(rss, None) == rss.defaultMinutes
    assert jobs.parseMinutes(rss, "0") == 1


def test_next_run_of_a_daily_job_is_the_next_anchor_hour():
    from app.tasks import jobs

    job = jobs.JOBS_BY_KEY["metadata_refresh"]
    hour = job.dailyAtHour
    # Two hours after today's anchor, with a dispatch one hour after it.
    anchor = jobs.dailyBoundary(hour, 10 * jobs.DAY_SECONDS + hour * 3600)
    now = anchor + 2 * 3600
    assert jobs.isDue(job, anchor + 3600, None, now) is False
    assert jobs.nextRun(job, anchor + 3600, None, now) == anchor + jobs.DAY_SECONDS
    assert jobs.isDue(job, anchor - 60, None, now) is True
    assert jobs.nextRun(job, anchor - 60, None, now) == now + jobs.DISPATCHER_TICK_SECONDS


def test_next_run_of_an_interval_job_counts_from_its_last_dispatch():
    from app.tasks import jobs

    job = jobs.JOBS_BY_KEY["rss_monitor"]
    now = 1_000_000.0
    assert jobs.nextRun(job, now - 60, 900, now) == now - 60 + 900
    assert jobs.nextRun(job, now - 1000, 900, now) == now + jobs.DISPATCHER_TICK_SECONDS
    assert jobs.nextRun(job, None, 900, now) == now + jobs.DISPATCHER_TICK_SECONDS


async def test_a_recorded_run_never_expires(monkeypatch):
    from app.tasks import jobs

    written = {}

    async def fakeSet(key, value, expire=3600):
        written.update(key=key, value=value, expire=expire)
        return True

    monkeypatch.setattr(jobs, "cacheSet", fakeSet)
    await jobs.recordTaskRun("upgrade_search", "success", 0.0)
    assert written["key"] == "task:last_run:upgrade_search"
    assert written["expire"] is None
    assert written["value"]["status"] == "success"


# Download statuses


def test_active_statuses_cover_the_client_and_the_import():
    from app.services import media_status

    assert set(media_status.ACTIVE_DOWNLOAD_STATUSES) == {"pending", "downloading", "processing"}
    assert media_status.ACTIVE_DOWNLOAD_SQL == "('pending', 'downloading', 'processing')"
    assert media_status.IN_CLIENT_SQL == "('pending', 'downloading')"


def test_no_owned_file_repeats_a_download_status_list():
    owned = [
        "tasks/download_monitor.py",
        "tasks/rss_monitor.py",
        "tasks/upgrade_search.py",
        "tasks/wanted_search.py",
        "services/mesh/holds.py",
        "api/v1/endpoints/history.py",
        "api/v1/endpoints/calendar.py",
    ]
    pattern = re.compile(
        r"""\(\s*['"](downloading|pending|processing)['"]\s*,\s*['"](downloading|pending|processing)"""
    )
    for name in owned:
        assert not pattern.search((APP_DIR / name).read_text(encoding="utf-8")), name


# Notifications


def test_a_notification_opens_its_item_then_its_type_page():
    from app.services import notifications

    assert notifications.notificationUrl(notifications.NEW_DOWNLOAD, {"media_type": "album", "media_id": 7}) == (
        "/music/album/7"
    )
    assert notifications.notificationUrl(notifications.VPN_KILLSWITCH, {}) == "/downloads"
    assert notifications.notificationUrl(notifications.VALIDATION_FAILED, None) == "/downloads"
    assert notifications.notificationUrl("mesh_member_joined", {}) == "/notifications"


def test_push_opens_the_url_stored_with_the_notification():
    from app.services import web_push

    payload = web_push.buildPayload(
        {"type": "vpn_killswitch", "url": "/downloads", "title": "VPN kill switch engaged", "data": {}}
    )
    assert payload["url"] == "/downloads"
    assert not hasattr(web_push, "MEDIA_PATHS")


def test_live_notifications_carry_their_toast_policy():
    from app.services import notifications

    assert notifications._serialize({"type": "vpn_killswitch"})["toast"] == {
        "persistent": True,
        "sound": True,
        "media": False,
    }
    assert notifications._serialize({"type": "vpn_restored"})["toast"] is None


def test_push_categories_use_the_notification_type_constants():
    from app.services import notifications, web_push

    assert web_push.categoryForType(notifications.NEW_DOWNLOAD).key == "downloads"
    assert web_push.categoryForType(notifications.INDEXER_UNREACHABLE_PREFIX + "yts").key == "indexers"
    assert web_push.categoryForType(notifications.PORT_DRIFT).key == "vpn"


# Tags, requests and the migration models


def test_tag_color_has_one_home():
    from app.db import models
    from app.schemas.tags import DEFAULT_TAG_COLOR, TagBase

    assert TagBase(name="x").color == DEFAULT_TAG_COLOR
    assert models.tags.c.color.default.arg == DEFAULT_TAG_COLOR


def test_request_counts_include_every_request_status():
    from app.schemas.request import REQUEST_STATUSES, MediaRequestCount

    assert "cancelled" in REQUEST_STATUSES
    assert set(MediaRequestCount.model_fields) == set(REQUEST_STATUSES) | {"total"}


def test_migration_models_read_the_profile_naming_and_tier_defaults():
    from app.db import models
    from app.services.media_profile import PROFILE_DEFAULTS
    from app.services.music_quality import DEFAULT_TIERS
    from app.services.naming_tokens import NAMING_DEFAULTS

    columns = models.mediaProfiles.c
    for key, value in PROFILE_DEFAULTS.items():
        if key not in columns:
            continue
        column = columns[key]
        if column.default is not None:
            assert column.default.arg == value, key
        elif column.server_default is not None:
            expected = ("true" if value else "false") if isinstance(value, bool) else str(value)
            assert column.server_default.arg == expected, key
    for key in ("music_artist_folder_format", "music_track_naming_format", "colon_replacement"):
        assert columns[key].default.arg == NAMING_DEFAULTS[key]
    assert columns["music_quality_tiers"].server_default.arg == "{" + ",".join(DEFAULT_TIERS) + "}"
    assert models.transcodingProfiles.c.is_system.server_default.arg == "false"
    assert models.transcodingJobs.c.progress.server_default.arg == "0"


# Naming and 2FA


def test_the_show_context_fills_the_air_date_token():
    from app.services import naming_tokens

    context = naming_tokens.build_show_context(
        {"title": "Breaking Bad"}, {"season_number": 1, "episode_number": 5, "air_date": "2008-02-24"}, None, None
    )
    assert naming_tokens.render("{Show Title} {Air Date}", context) == "Breaking Bad 2008-02-24"
    tokens = {option["token"] for option in naming_tokens.tokenOptions()["show"]}
    assert "{Air Date}" in tokens


def test_stored_backup_codes_read_the_jsonb_array():
    # The notification_url_and_defaults migration turned every string row into an array.
    from app.core.two_factor import storedBackupCodes

    assert storedBackupCodes(["AB12CD34"]) == ["AB12CD34"]
    assert storedBackupCodes(None) == []


async def test_run_recorded_stores_success_and_failure(monkeypatch):
    from app.tasks import jobs

    recorded = []

    async def record(key, status, startTime):
        recorded.append((key, status))

    monkeypatch.setattr(jobs, "recordTaskRun", record)

    async def works():
        return {"ok": True}

    async def fails():
        raise RuntimeError("broken")

    assert await jobs.runRecorded("mesh_peers", works()) == {"ok": True}
    with pytest.raises(RuntimeError):
        await jobs.runRecorded("mesh_partitions", fails())
    assert recorded == [("mesh_peers", "success"), ("mesh_partitions", "failed")]


def test_rename_plan_fills_the_air_date_token(tmp_path):
    from app.services import naming_tokens, rename_plan

    show = tmp_path / "Example Show"
    show.mkdir()
    (show / "Example.Show.S01E02.1080p.mkv").write_bytes(b"x")
    row = {
        "id": 1,
        "title": "Example Show",
        "file_path": str(show),
        "has_file": True,
        "episode_air_dates": {(1, 2): "2024-03-05"},
    }
    naming = rename_plan.namingFromProfile("show", {"show_naming_format": "{Show Title} - {Air Date}"})
    entries = rename_plan.planRow("show", row, naming, str(tmp_path))
    assert any(e.newPath and e.newPath.endswith("Example Show - 2024-03-05.mkv") for e in entries), entries
    assert "Air Date" in naming_tokens.KNOWN_TOKENS


def test_a_rename_removes_only_the_folders_it_emptied(tmp_path):
    root = tmp_path / "shows"
    emptied = root / "Old Name" / "Season 01"
    kept = root / "Other Show" / "Season 01"
    emptied.mkdir(parents=True)
    kept.mkdir(parents=True)
    (kept / "left.mkv").write_bytes(b"x")
    rename_plan._removeEmptiedFolders([str(emptied / "moved.mkv"), str(kept / "moved.mkv")], [str(root)])
    assert not (root / "Old Name").exists()
    assert (kept / "left.mkv").is_file() and root.is_dir()
