"""rename download_history.grab_mode to download_mode

Revision ID: download_mode
Revises: profile_repack_policy
Create Date: 2026-11-29

The column says how a release was downloaded (auto, manual or upgrade). Kinora calls this
a download everywhere, so the column and its not null constraint take that name.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "download_mode"
down_revision: Union[str, None] = "profile_repack_policy"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column("download_history", "grab_mode", new_column_name="download_mode")
    op.execute(
        "ALTER TABLE download_history RENAME CONSTRAINT download_history_grab_mode_not_null "
        "TO download_history_download_mode_not_null"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE download_history RENAME CONSTRAINT download_history_download_mode_not_null "
        "TO download_history_grab_mode_not_null"
    )
    op.alter_column("download_history", "download_mode", new_column_name="grab_mode")
