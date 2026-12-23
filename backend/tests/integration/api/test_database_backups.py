"""Scheduled database backups, their settings and stored files, and starting a job by hand."""

import asyncio
import io
import os
import zipfile

import pytest

from app.core.config import settings
from app.services import backup_file, database_backup, database_restore
from tests.integration.apiSupport import runTask, systemAdminClient  # noqa: F401

PASSWORD = "a long password"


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
        assert sorted(archive.namelist()) == ["database.sql", "manifest.json"]

    for unknown in ("../../etc/passwd", "kinora-backup-1.zip"):
        body = {"password": PASSWORD, "name": unknown}
        assert (await systemAdminClient.post("/admin/backups/download", json=body)).status_code == 404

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


def openDownload(content, tmp_path, password=PASSWORD):
    target = tmp_path / "opened.zip"
    backup_file.decryptFile(io.BytesIO(content), str(target), password)
    with zipfile.ZipFile(target) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


async def test_a_download_is_encrypted_and_holds_the_key(
    systemAdminClient, backupFolder, backupSettings, fakeDump, tmp_path
):
    short = await systemAdminClient.post("/admin/backups/download", json={"password": "short"})
    assert short.status_code == 422

    fresh = await systemAdminClient.post("/admin/backups/download", json={"password": PASSWORD})
    assert fresh.status_code == 200, fresh.text
    assert '.kinora"' in fresh.headers["content-disposition"]
    assert settings.SECRET_KEY.encode() not in fresh.content and b"SELECT 1" not in fresh.content
    opened = openDownload(fresh.content, tmp_path)
    assert opened["database.sql"] == b"SELECT 1;\n" and opened["secret_key"].decode() == settings.SECRET_KEY
    assert not backupFolder.exists() or storedNames(backupFolder) == [], "a download also filled the backup list"
    with pytest.raises(backup_file.BackupFileError):
        openDownload(fresh.content, tmp_path, "another password")

    name = (await systemAdminClient.post("/admin/backups")).json()["name"]
    stored = await systemAdminClient.post("/admin/backups/download", json={"password": PASSWORD, "name": name})
    assert openDownload(stored.content, tmp_path)["database.sql"] == b"SELECT 1;\n"
    with zipfile.ZipFile(backupFolder / name) as archive:
        assert "secret_key" not in archive.namelist(), "the stored backup was changed by downloading it"


@pytest.fixture
async def restores(monkeypatch):
    """Records what would replace the database, and keeps the test process running afterwards."""
    seen = {"replaced": [], "restarts": 0, "error": None}

    async def record(live, backup, onPhase):
        with zipfile.ZipFile(backup.zipPath) as archive:
            seen["replaced"].append((live, archive.read("database.sql"), backup.secretKey))
        await onPhase(database_restore.PHASE_SWITCHING)
        if seen["error"]:
            raise seen["error"]

    async def restart():
        seen["restarts"] += 1

    monkeypatch.setattr(database_restore, "replaceDatabase", record)
    monkeypatch.setattr(database_restore, "restartProcesses", restart)
    yield seen


async def finishRestore(client, response):
    assert response.status_code == 202, response.text
    await asyncio.gather(*list(database_restore._running))
    state = await client.get(f"/admin/backups/restore/{response.json()['id']}")
    assert state.status_code == 200, state.text
    return state.json()


async def test_restoring_the_downloaded_file(
    systemAdminClient, anonymousClient, backupFolder, backupSettings, fakeDump, restores
):
    from app.core.cache import cacheGet, cacheSet

    content = (await systemAdminClient.post("/admin/backups/download", json={"password": PASSWORD})).content
    files = {"file": ("mine.kinora", content)}

    async def ask(files=files, **data):
        return await systemAdminClient.post("/admin/backups/restore", files=files, data=data)

    assert (await ask(password=PASSWORD)).status_code == 400, "ran without confirmation"
    wrong = await ask(password="another password", confirm="true")
    assert wrong.status_code == 400 and "password" in wrong.json()["detail"]
    other = await ask(files={"file": ("dump.sql", b"SELECT 1;")}, password=PASSWORD, confirm="true")
    assert other.status_code == 400 and "not a Kinora backup" in other.json()["detail"]
    assert restores["replaced"] == []

    await cacheSet("a cached page", {"old": True})
    # The progress is read without signing in, since the accounts are replaced meanwhile.
    state = await finishRestore(anonymousClient, await ask(password=PASSWORD, confirm="true"))
    assert state == {"phase": "done", "error": None}
    assert restores["replaced"] == [(settings.POSTGRES_DB, b"SELECT 1;\n", settings.SECRET_KEY)]
    assert restores["restarts"] == 1 and await cacheGet("a cached page") is None
    assert len(storedNames(backupFolder)) == 1, "no backup of the replaced data was kept"
    assert (await anonymousClient.get("/admin/backups/restore/unknown")).status_code == 404


async def test_restoring_a_stored_backup_and_reporting_a_failure(
    systemAdminClient, backupFolder, backupSettings, fakeDump, restores
):
    name = (await systemAdminClient.post("/admin/backups")).json()["name"]
    restores["error"] = database_backup.BackupError("The backup holds no accounts")
    body = {"name": name, "confirm": "true"}
    state = await finishRestore(systemAdminClient, await systemAdminClient.post("/admin/backups/restore", data=body))
    assert state == {"phase": "failed", "error": "The backup holds no accounts"}
    assert restores["restarts"] == 0

    # A failed restore frees the lock, and a stored backup carries no key.
    restores["error"] = None
    state = await finishRestore(systemAdminClient, await systemAdminClient.post("/admin/backups/restore", data=body))
    assert state["phase"] == "done" and restores["replaced"][-1][2] is None

    assert await database_restore._takeLock("another")
    try:
        busy = await systemAdminClient.post("/admin/backups/restore", data=body)
        assert busy.status_code == 400 and "already running" in busy.json()["detail"]
    finally:
        await database_restore._releaseLock()
    missing = {"name": "kinora-backup-20200101-000000.zip", "confirm": "true"}
    assert (await systemAdminClient.post("/admin/backups/restore", data=missing)).status_code == 404


async def test_the_old_exports_are_gone(systemAdminClient):
    for path in ("/admin/export/full", "/admin/export/database", "/admin/export/settings"):
        assert (await systemAdminClient.get(path)).status_code == 404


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
