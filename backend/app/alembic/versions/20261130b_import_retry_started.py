"""download history records when its import began failing

Revision ID: import_retry_started
Revises: oidc_configs_encrypted
Create Date: 2026-11-30

A download whose import keeps failing with a transient error is retried for a bounded time.
The start of that time is stored in its own column, so completed_at only ever holds the time
an import completed.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "import_retry_started"
down_revision: Union[str, None] = "oidc_configs_encrypted"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("download_history", sa.Column("import_retry_started_at", sa.DateTime(), nullable=True))
    # Rows still retrying held the first failure time in completed_at.
    op.execute(
        "UPDATE download_history SET import_retry_started_at = completed_at, completed_at = NULL "
        "WHERE status IN ('processing', 'downloading') AND completed_at IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_column("download_history", "import_retry_started_at")
