"""library import jobs

Revision ID: library_import_jobs
Revises: import_retry_started
Create Date: 2026-12-01

A music library scan or import runs as a background job. Each job keeps its request, its
progress counters, a cancel request flag and its result, so the import window can poll it
and a second import over the same folder can be refused while one is active.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "library_import_jobs"
down_revision: Union[str, None] = "import_retry_started"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "library_import_jobs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(length=30), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="queued"),
        sa.Column("directory_path", sa.String(length=1000), nullable=False),
        sa.Column("request", JSONB(), nullable=True),
        sa.Column("result", JSONB(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("files_total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("files_scanned", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("albums_total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("albums_matched", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("files_imported", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("files_processed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("celery_task_id", sa.String(length=255), nullable=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
    )
    op.create_index("idx_library_import_jobs_status", "library_import_jobs", ["status"])


def downgrade() -> None:
    op.drop_index("idx_library_import_jobs_status", table_name="library_import_jobs")
    op.drop_table("library_import_jobs")
