"""drop unused columns

Revision ID: drop_unused_columns
Revises: account_links
Create Date: 2026-12-23

shows.tvrage_id and collections.search_on_add were created with the first schema and never
read or written since. A collection's added movies follow its monitoring choice instead.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "drop_unused_columns"
down_revision: Union[str, None] = "account_links"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_column("shows", "tvrage_id")
    op.drop_column("collections", "search_on_add")


def downgrade() -> None:
    op.add_column("collections", sa.Column("search_on_add", sa.Boolean(), nullable=True))
    op.add_column("shows", sa.Column("tvrage_id", sa.Integer(), nullable=True))
