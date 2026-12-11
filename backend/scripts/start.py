#!/usr/bin/env python3
"""
Startup script that waits for PostgreSQL and runs Alembic migrations before starting the server.
This ensures migrations run once before workers spawn, preventing race conditions.
"""

import asyncio
import os
import subprocess
import sys


async def waitForPostgres(maxRetries: int = 30, delay: float = 1.0) -> None:
    """Wait for PostgreSQL to be ready before running migrations."""
    import asyncpg

    # Prefer an explicit DATABASE_URL, otherwise build the DSN from the connection
    # settings plus the generated password read from the secrets file. A hardcoded
    # default would use the old static password and fail against a freshly generated one.
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        user = os.environ.get("POSTGRES_USER", "kinora")
        host = os.environ.get("POSTGRES_HOST", "postgres")
        port = os.environ.get("POSTGRES_PORT", "5432")
        db = os.environ.get("POSTGRES_DB", "kinora")
        password = os.environ.get("POSTGRES_PASSWORD", "kinora_password")
        pw_file = os.path.join(os.environ.get("KINORA_SECRETS_DIR", "/secrets"), "postgres_password")
        if os.path.isfile(pw_file):
            with open(pw_file) as f:
                password = f.read().strip() or password
        dsn = f"postgresql://{user}:{password}@{host}:{port}/{db}"

    for i in range(maxRetries):
        try:
            conn = await asyncpg.connect(dsn)
            await conn.close()
            print("[INIT] PostgreSQL is ready")
            return
        except Exception:
            print(f"[INIT] Waiting for PostgreSQL... ({i + 1}/{maxRetries})")
            await asyncio.sleep(delay)

    raise RuntimeError("PostgreSQL not available after max retries")


def runMigrations() -> None:
    """Run Alembic migrations."""
    print("[INIT] Running database migrations...")
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        capture_output=True,
        text=True,
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    )

    if result.returncode != 0:
        print(f"[ERROR] Migration failed: {result.stderr}")
        sys.exit(1)

    print("[INIT] Migrations complete")


def granianArguments(arguments: list, environ) -> list:
    """Granian's argv. BACKEND_WORKERS sets the worker count when the arguments don't name one."""
    granianArgs = ["granian"] + list(arguments)
    if "--workers" not in granianArgs:
        granianArgs[1:1] = ["--workers", environ.get("BACKEND_WORKERS", "2")]
    return granianArgs


def main():
    # Wait for PostgreSQL to be ready
    asyncio.run(waitForPostgres())

    # Run Alembic migrations
    runMigrations()

    granianArgs = granianArguments(sys.argv[1:], os.environ)
    print(f"[INIT] Starting server: {' '.join(granianArgs)}")

    # Replace this process with granian from the same virtualenv, so it receives the
    # container's signals directly. The exec drops anything still buffered, so the startup
    # lines are flushed first.
    sys.stdout.flush()
    os.execv(os.path.join(os.path.dirname(sys.executable), "granian"), granianArgs)


if __name__ == "__main__":
    main()
