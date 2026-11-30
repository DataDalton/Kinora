"""global seeding limits store no limit as null

Revision ID: seed_limits_managed
Revises: yts_sync_state_internal
Create Date: 2026-11-29

Kinora writes its global seeding limits into qBittorrent's own settings, so a stored limit
is either a value or null for no limit. A negative value, once used for qBittorrent's own
setting or for no limit, becomes null.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "seed_limits_managed"
down_revision: Union[str, None] = "yts_sync_state_internal"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COLUMNS = ("seed_ratio_limit", "seed_time_limit", "inactive_seed_time_limit")


def upgrade() -> None:
    for column in COLUMNS:
        op.execute(f"UPDATE download_clients SET {column} = NULL WHERE {column} < 0")


def downgrade() -> None:
    pass
