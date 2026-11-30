"""yts sync state moves to the internal settings category

Revision ID: yts_sync_state_internal
Revises: transcoding_rule_media_types
Create Date: 2026-11-29

The YTS catalog crawl keeps its progress in app_settings. Rows in the internal category are
left out of the settings page, so the crawl state is no longer shown as an editable setting.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "yts_sync_state_internal"
down_revision: Union[str, None] = "transcoding_rule_media_types"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("UPDATE app_settings SET category = 'internal' WHERE key = 'yts_sync_state'")


def downgrade() -> None:
    op.execute("UPDATE app_settings SET category = 'system' WHERE key = 'yts_sync_state'")
