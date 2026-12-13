"""Daily database backup, written into the backup folder when scheduled backups are on."""

import time

from app.db import get_pool
from app.services import database_backup
from app.tasks.celery_app import celery_app, runAsync
from app.tasks.jobs import recordTaskRun


@celery_app.task(name="app.tasks.database_backup.backup_database")
def backup_database():
    return runAsync(async_backup_database())


async def async_backup_database():
    startTime = time.time()
    status = "success"
    try:
        pool = await get_pool()
        async with pool.acquire() as conn:
            backupSettings = await database_backup.loadSettings(conn)
            if not backupSettings["enabled"]:
                return {"status": "skipped", "reason": "Scheduled backups are off"}
            created = await database_backup.createBackup(conn, keep=backupSettings["keep"])
        return {"status": "success", **created}
    except Exception as e:
        status = "failed"
        print(f"Database backup failed: {e}")
        return {"status": "error", "message": str(e)}
    finally:
        await recordTaskRun("database_backup", status, startTime)
