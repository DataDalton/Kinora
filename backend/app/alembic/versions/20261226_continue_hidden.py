"""continue hidden

Revision ID: continue_hidden
Revises: hot_path_indexes
Create Date: 2026-12-26

watch_progress.continue_hidden_at holds when a profile took an item off Continue Watching. The
item stays off the row until it is played after that time.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "continue_hidden"
down_revision: Union[str, None] = "hot_path_indexes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("watch_progress", sa.Column("continue_hidden_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("watch_progress", "continue_hidden_at")
