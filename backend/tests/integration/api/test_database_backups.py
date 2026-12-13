"""Scheduled database backups, their settings and stored files, and starting a job by hand."""

import os
import zipfile

import pytest

from app.core.config import settings
from app.services import database_backup
from tests.integration.apiSupport import runTask, systemAdminClient  # noqa: F401


@pytest.fixture
def backupFolder(tmp_path, monkeypatch):
    folder = tmp_path / "backups"
    monkeypatch.setattr(settings, "BACKUP_ROOT", str(folder))
    return folder


@pytest.fixture
async def backupSettings(pool):
    yield
    await pool.execute(
        "DELETE FROM app_settings WHERE key = ANY($1)",
        [database_backup.ENABLED_SETTING, database_backup.KEEP_SETTING],
    )


@pytest.fixture
def fakeDump(monkeypatch):
    """pg_dump replaced by a small file, so the tests do not need a dump of the test database."""

    async def writeDump(path):
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("SELECT 1;\n")

    monkeypatch.setattr(database_backup, "dumpDatabase", writeDump)


def storedNames(folder):
    return sorted(name for name in os.listdir(folder) if database_backup.isBackupName(name))


async def test_backup_now_writes_a_complete_zip(systemAdminClient, backupFolder, backupSettings, fakeDump):
    overview = (await systemAdminClient.get("/admin/backups")).json()
    assert overview["enabled"] is True and overview["keep"] == database_backup.DEFAULT_KEEP
    assert overview["backups"] == []

    response = await systemAdminClient.post("/admin/backups")
    assert response.status_code == 201, response.text
    name = response.json()["name"]
    assert storedNames(backupFolder) == [name]
    assert not [n for n in os.listdir(backupFolder) if n.endswith(".partial")]
    with zipfile.ZipFile(backupFolder / name) as archive:
        assert sorted(archive.namelist()) == ["database.sql", "manifest.json", "settings.json"]

    download = await systemAdminClient.get(f"/admin/backups/{name}")
    assert download.status_code == 200 and download.content[:2] == b"PK"
    assert (await systemAdminClient.get("/admin/backups/../../etc/passwd")).status_code == 404
    assert (await systemAdminClient.get("/admin/backups/kinora-backup-1.zip")).status_code == 404

    assert (await systemAdminClient.delete(f"/admin/backups/{name}")).status_code == 204
    assert storedNames(backupFolder) == []


async def test_only_the_kept_count_stays(systemAdminClient, backupFolder, backupSettings, fakeDump):
    backupFolder.mkdir()
    for day in range(1, 6):
        (backupFolder / f"kinora-backup-202601{day:02d}-040000.zip").write_bytes(b"old")
    (backupFolder / "notes.txt").write_text("kept")

    response = await systemAdminClient.put("/admin/backups/settings", json={"keep": 3})
    assert response.status_code == 200, response.text
    assert storedNames(backupFolder) == [f"kinora-backup-202601{day:02d}-040000.zip" for day in (3, 4, 5)]
    assert (backupFolder / "notes.txt").exists(), "files that are not backups are never removed"

    assert (await systemAdminClient.put("/admin/backups/settings", json={"keep": 5})).status_code == 400


async def test_the_daily_job_follows_the_switch(systemAdminClient, backupFolder, backupSettings, fakeDump):
    from app.tasks.database_backup import backup_database

    await systemAdminClient.put("/admin/backups/settings", json={"enabled": False})
    assert runTask(backup_database)["status"] == "skipped"
    assert not backupFolder.exists() or storedNames(backupFolder) == []

    await systemAdminClient.put("/admin/backups/settings", json={"enabled": True})
    assert runTask(backup_database)["status"] == "success"
    assert len(storedNames(backupFolder)) == 1


async def test_a_failed_dump_leaves_no_file(systemAdminClient, backupFolder, backupSettings, monkeypatch):
    async def failingDump(path):
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("partial")
        raise database_backup.BackupError("pg_dump failed: test")

    monkeypatch.setattr(database_backup, "dumpDatabase", failingDump)
    response = await systemAdminClient.post("/admin/backups")
    assert response.status_code == 500 and "pg_dump failed" in response.json()["detail"]
    assert os.listdir(backupFolder) == []


async def test_restoring_a_stored_backup_needs_confirmation(
    systemAdminClient, backupFolder, backupSettings, fakeDump, monkeypatch
):
    restored = []

    async def recordRestore(sql):
        restored.append(sql)

    monkeypatch.setattr(database_backup, "restoreDatabase", recordRestore)
    name = (await systemAdminClient.post("/admin/backups")).json()["name"]
    refused = await systemAdminClient.post(f"/admin/backups/{name}/restore", data={"confirm": "false"})
    assert refused.status_code == 400 and restored == []
    response = await systemAdminClient.post(f"/admin/backups/{name}/restore", data={"confirm": "true"})
    assert response.status_code == 200, response.text
    assert restored == [b"SELECT 1;\n"]


async def test_run_now_starts_a_job_once(systemAdminClient, monkeypatch):
    from app.core.cache import cacheDelete
    from app.tasks import jobs
    from app.tasks.celery_app import celery_app

    sent = []
    monkeypatch.setattr(celery_app, "send_task", lambda task, *args, **kwargs: sent.append(task))
    await cacheDelete("task:run_now:database_backup")
    try:
        response = await systemAdminClient.post("/system/status/tasks/database_backup/run")
        assert response.status_code == 202, response.text
        assert sent == [jobs.JOBS_BY_KEY["database_backup"].task]
        again = await systemAdminClient.post("/system/status/tasks/database_backup/run")
        assert again.status_code == 409 and len(sent) == 1
        assert (await systemAdminClient.post("/system/status/tasks/no_such_job/run")).status_code == 404
    finally:
        await cacheDelete("task:run_now:database_backup")
